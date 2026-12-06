-- Schema for the PJM System Impact Study pipeline.
--
-- projects  <-  documents  <-  chunks
--   one row per PJM queue project (LBNL data)
--   one row per report file
--   one row per chunk of a report's text, with its embedding
--
-- Run on an empty database:  psql -v ON_ERROR_STOP=1 -f sql/schema.sql
-- Safe to run again: every statement uses IF NOT EXISTS. It does not change
-- tables that already exist, so a changed column needs its own ALTER TABLE.
-- The HNSW vector index is built after the embeddings are loaded (issue #6).

-- Hide the "already exists, skipping" notices on reruns; errors still show.
SET client_min_messages = warning;

CREATE EXTENSION IF NOT EXISTS vector;


-- PJM rows of the LBNL "Queued Up" data. Loaded by code/load_queue.py.
CREATE TABLE IF NOT EXISTS projects (
    q_id            text PRIMARY KEY,  -- PJM queue position, e.g. AD2-038
    q_status        text NOT NULL,     -- active / operational / suspended / withdrawn
    q_date          date,              -- date the project entered the queue
    wd_date         date,              -- withdrawal date
    on_date         date,              -- in-service date
    ia_date         date,              -- interconnection agreement date
    ia_phase_clean  text,              -- furthest study / agreement phase reached
    state           text,
    county          text,
    poi_name        text,              -- point of interconnection (substation or line)
    project_name    text,
    type_clean      text,              -- fuel / technology
    mw_1            numeric,           -- capacity in MW
    q_year          integer,
    developer       text
);


-- One row per report file. Written by the process job (code/process_reports.py).
CREATE TABLE IF NOT EXISTS documents (
    document_id           serial PRIMARY KEY,
    queue_id              text NOT NULL REFERENCES projects (q_id),
    file_name             text NOT NULL UNIQUE,  -- e.g. ad2038_imp.pdf

    -- where the file came from and where it is stored
    source_url            text,
    storage_uri           text,                  -- local path or gs://...
    file_format           text,                  -- pdf or htm

    -- file metadata
    file_bytes            bigint,
    content_md5           text,                  -- compared to detect revised reports
    source_last_modified  timestamptz,           -- PJM's Last-Modified header
    pdf_metadata          jsonb,                 -- title, author, dates from PyMuPDF
    page_count            integer,

    -- processing results
    ocr_pages             integer[],             -- pages read with Tesseract
    full_text             text,                  -- shown in the dashboard
    extractor_version     text,
    status                text CHECK (status IN ('processed', 'failed')),
    error                 text,
    processed_at          timestamptz
);

-- For "which projects have a report" (projects LEFT JOIN documents).
CREATE INDEX IF NOT EXISTS documents_queue_id_idx ON documents (queue_id);


-- One row per chunk of a report. Deleting a document deletes its chunks.
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id         bigserial PRIMARY KEY,
    document_id      integer NOT NULL
                         REFERENCES documents (document_id) ON DELETE CASCADE,
    chunk_index      integer NOT NULL,        -- order within the report

    -- where the chunk sits in the report
    section_heading  text,
    page_start       integer,
    page_end         integer,
    char_start       integer,                 -- offsets into documents.full_text
    char_end         integer,

    chunk_text       text NOT NULL,
    chunker_version  text,
    is_boilerplate   boolean NOT NULL DEFAULT false,
    -- Searches skip very short chunks ("Short Circuit: None") with
    -- WHERE NOT is_boilerplate AND word_count >= 15 (threshold set in #8).
    word_count       integer,

    -- vector search
    embedding_model  text,
    embedding        vector(768),

    -- keyword search, filled in by Postgres
    search_text      tsvector
                         GENERATED ALWAYS AS (to_tsvector('english', chunk_text)) STORED,

    -- Also serves as the b-tree index on document_id (its first column).
    UNIQUE (document_id, chunk_index)
);

-- Adds word_count to a chunks table created before it was in the schema.
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS word_count integer;

CREATE INDEX IF NOT EXISTS chunks_search_text_idx ON chunks USING gin (search_text);
