"""Job 2: turn report files in storage into documents and embedded chunks.

Compares each file in storage (storage.py) with its documents row and does only
the work that is needed:
- new file, a different MD5 (PJM revised the report), a newer extractor or
  chunker, or a failed earlier attempt: extract -> chunk -> embed
- different embedding model: re-embed the existing chunks
- otherwise: skip

Each file is one transaction (its documents row and all its chunks), and calls to
Vertex AI happen before the transaction opens. A file that fails is marked
status = 'failed' with the error, and the job moves on to the next one. After the
files, the boilerplate flag is recomputed and the HNSW index is created if needed.

Runs once locally for the backlog (through pipeline.py), then daily on Cloud Run.
A second run with nothing new does nothing.

    python code/process_reports.py             # every file in storage
    python code/process_reports.py --limit 20  # first 20 files, for testing
"""

import argparse
import os
from collections import Counter
from email.utils import parsedate_to_datetime

import numpy as np
from psycopg.types.json import Jsonb

import chunk_text
import embed_chunks
import extract_text
import storage
from db import get_connection

FULL = "extract, chunk, embed"
REEMBED = "re-embed"

DOCUMENT_STATE_SQL = """
SELECT
    d.file_name,
    d.document_id,
    d.content_md5,
    d.extractor_version,
    d.status,
    max(c.chunker_version) AS chunker_version,
    max(c.embedding_model) AS embedding_model,
    count(c.chunk_id) AS chunk_count
FROM documents AS d
LEFT JOIN chunks AS c USING (document_id)
GROUP BY d.document_id
"""

UPSERT_DOCUMENT_SQL = """
INSERT INTO documents (
    queue_id, file_name, source_url, storage_uri, file_format, file_bytes,
    content_md5, source_last_modified, pdf_metadata, page_count, ocr_pages,
    full_text, extractor_version, status, error, processed_at
)
VALUES (
    %(queue_id)s, %(file_name)s, %(source_url)s, %(storage_uri)s, %(file_format)s,
    %(file_bytes)s, %(content_md5)s, %(source_last_modified)s, %(pdf_metadata)s,
    %(page_count)s, %(ocr_pages)s, %(full_text)s, %(extractor_version)s,
    'processed', NULL, now()
)
ON CONFLICT (file_name) DO UPDATE SET
    queue_id = EXCLUDED.queue_id,
    source_url = EXCLUDED.source_url,
    storage_uri = EXCLUDED.storage_uri,
    file_format = EXCLUDED.file_format,
    file_bytes = EXCLUDED.file_bytes,
    content_md5 = EXCLUDED.content_md5,
    source_last_modified = EXCLUDED.source_last_modified,
    pdf_metadata = EXCLUDED.pdf_metadata,
    page_count = EXCLUDED.page_count,
    ocr_pages = EXCLUDED.ocr_pages,
    full_text = EXCLUDED.full_text,
    extractor_version = EXCLUDED.extractor_version,
    status = 'processed',
    error = NULL,
    processed_at = now()
RETURNING document_id
"""

MARK_FAILED_SQL = """
INSERT INTO documents (queue_id, file_name, content_md5, status, error, processed_at)
VALUES (%(queue_id)s, %(file_name)s, %(content_md5)s, 'failed', %(error)s, now())
ON CONFLICT (file_name) DO UPDATE SET
    status = 'failed',
    error = EXCLUDED.error,
    processed_at = now()
"""

DELETE_CHUNKS_SQL = "DELETE FROM chunks WHERE document_id = %(document_id)s"

INSERT_CHUNK_SQL = """
INSERT INTO chunks (
    document_id, chunk_index, section_heading, page_start, page_end, char_start,
    char_end, chunk_text, chunker_version, word_count, embedding_model, embedding
)
VALUES (
    %(document_id)s, %(chunk_index)s, %(section_heading)s, %(page_start)s,
    %(page_end)s, %(char_start)s, %(char_end)s, %(chunk_text)s, %(chunker_version)s,
    %(word_count)s, %(embedding_model)s, %(embedding)s
)
"""

SELECT_CHUNKS_SQL = """
SELECT chunk_id, section_heading, chunk_text
FROM chunks
WHERE document_id = %(document_id)s
ORDER BY chunk_index
"""

UPDATE_EMBEDDING_SQL = """
UPDATE chunks
SET embedding = %(embedding)s, embedding_model = %(embedding_model)s
WHERE chunk_id = %(chunk_id)s
"""

TOUCH_DOCUMENT_SQL = """
UPDATE documents SET processed_at = now() WHERE document_id = %(document_id)s
"""


def read_document_states(connection):
    """Return {file_name: row} with each document's MD5, versions and chunk count."""
    with connection.cursor() as cursor:
        cursor.execute(DOCUMENT_STATE_SQL)
        columns = [column.name for column in cursor.description]
        return {row[0]: dict(zip(columns, row)) for row in cursor.fetchall()}


def plan_work(state, md5):
    """Decide what a file needs: FULL, REEMBED, or None (up to date).

    state is the file's row from read_document_states(), or None if it has none.
    A newer chunker means FULL: re-extracting takes about 2 seconds a report and
    keeps the page numbers, which documents.full_text alone cannot give back.
    """
    if state is None or state["status"] != "processed":
        return FULL
    if state["content_md5"] != md5:
        return FULL
    if state["extractor_version"] != extract_text.EXTRACTOR_VERSION:
        return FULL
    if state["chunk_count"] == 0:
        return None  # nothing to chunk (an empty report); nothing to redo
    if state["chunker_version"] != chunk_text.CHUNKER_VERSION:
        return FULL
    if state["embedding_model"] != embed_chunks.EMBEDDING_MODEL:
        return REEMBED
    return None


def embed_chunks_of(chunks):
    """Embed chunk dicts from chunk_text.chunk_pages() and return the vectors."""
    texts = [chunk_text.embedding_text(chunk) for chunk in chunks]
    return embed_chunks.embed_texts(texts, embed_chunks.DOCUMENT_TASK)


def insert_chunks(cursor, document_id, chunks, vectors):
    """Insert a document's chunks with their vectors."""
    rows = [
        {
            **chunk,
            "document_id": document_id,
            "embedding_model": embed_chunks.EMBEDDING_MODEL,
            "embedding": np.array(vector),
        }
        for chunk, vector in zip(chunks, vectors)
    ]
    cursor.executemany(INSERT_CHUNK_SQL, rows)


def parse_http_date(value):
    """Turn an HTTP date such as PJM's Last-Modified into a datetime, or None."""
    return parsedate_to_datetime(value) if value else None


def process_full(connection, file_name, metadata):
    """Extract, chunk and embed one file, then write it in one transaction.

    Returns the number of chunks written.
    """
    file_bytes = storage.read_file(file_name)
    file_format = file_name.rsplit(".", 1)[-1].lower()
    pages, info = extract_text.extract_pages(file_bytes, file_format)
    full_text, chunks = chunk_text.chunk_pages(pages)
    vectors = embed_chunks_of(chunks)

    document = {
        "queue_id": metadata["queue_id"],
        "file_name": file_name,
        "source_url": metadata.get("source_url"),
        "storage_uri": f"{os.getenv('REPORTS_LOCATION').rstrip('/')}/{file_name}",
        "file_format": file_format,
        "file_bytes": len(file_bytes),
        "content_md5": metadata["md5"],
        "source_last_modified": parse_http_date(metadata.get("source_last_modified")),
        "pdf_metadata": Jsonb(info["pdf_metadata"]) if info["pdf_metadata"] else None,
        "page_count": info["page_count"],
        "ocr_pages": info["ocr_pages"],
        "full_text": full_text,
        "extractor_version": info["extractor_version"],
    }
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute(UPSERT_DOCUMENT_SQL, document)
        (document_id,) = cursor.fetchone()
        cursor.execute(DELETE_CHUNKS_SQL, {"document_id": document_id})
        insert_chunks(cursor, document_id, chunks, vectors)
    return len(chunks)


def process_reembed(connection, document_id):
    """Re-embed a document's existing chunks with the current model.

    Returns the number of chunks updated.
    """
    with connection.cursor() as cursor:
        cursor.execute(SELECT_CHUNKS_SQL, {"document_id": document_id})
        rows = cursor.fetchall()
    chunks = [
        {"section_heading": heading, "chunk_text": text} for _, heading, text in rows
    ]
    vectors = embed_chunks_of(chunks)
    updates = [
        {
            "chunk_id": chunk_id,
            "embedding": np.array(vector),
            "embedding_model": embed_chunks.EMBEDDING_MODEL,
        }
        for (chunk_id, _, _), vector in zip(rows, vectors)
    ]
    with connection.transaction(), connection.cursor() as cursor:
        cursor.executemany(UPDATE_EMBEDDING_SQL, updates)
        cursor.execute(TOUCH_DOCUMENT_SQL, {"document_id": document_id})
    return len(rows)


def mark_failed(connection, file_name, metadata, error):
    """Record a failed file so it is retried on the next run."""
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute(
            MARK_FAILED_SQL,
            {
                "queue_id": metadata["queue_id"],
                "file_name": file_name,
                "content_md5": metadata["md5"],
                "error": f"{type(error).__name__}: {error}"[:2000],
            },
        )


def process_file(connection, file_name, metadata, state):
    """Do whatever one file needs. Returns (work, chunk_count); work is None if
    the file was already up to date."""
    work = plan_work(state, metadata["md5"])
    if work == FULL:
        return work, process_full(connection, file_name, metadata)
    if work == REEMBED:
        return work, process_reembed(connection, state["document_id"])
    return None, 0


def run(limit=None):
    """Process the files in storage (the first `limit` files, if given)."""
    file_names = storage.list_files()
    if limit:
        file_names = file_names[:limit]
    counts = Counter()
    chunks_written = 0

    with get_connection() as connection:
        # Autocommit, so each "with connection.transaction()" block below is its own
        # transaction (one per file) instead of a savepoint in one long transaction.
        connection.autocommit = True
        states = read_document_states(connection)
        for file_name in file_names:
            metadata = storage.get_metadata(file_name)
            if not metadata or not metadata.get("queue_id"):
                counts["skipped: no fetch metadata"] += 1
                continue
            try:
                work, chunk_count = process_file(
                    connection, file_name, metadata, states.get(file_name)
                )
            # One bad file must not stop the job. Its transaction was rolled back;
            # it is marked failed and retried on the next run.
            except Exception as error:
                mark_failed(connection, file_name, metadata, error)
                counts["failed"] += 1
                print(f"  failed: {file_name}: {type(error).__name__}: {error}")
                continue
            counts[work or "up to date"] += 1
            chunks_written += chunk_count
            if work:
                print(f"  {work}: {file_name} ({chunk_count} chunks)")

        if chunks_written:
            chunk_text.flag_boilerplate(connection)
        embed_chunks.create_vector_index(connection)

    print(f"Processed {len(file_names):,} files, {chunks_written:,} chunks written:")
    for outcome, count in sorted(counts.items()):
        print(f"  {outcome:>28}: {count:,}")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, help="only look at the first N files")
    args = parser.parse_args()
    run(args.limit)


if __name__ == "__main__":
    main()
