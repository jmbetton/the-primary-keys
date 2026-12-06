"""Check how often search finds the right report for hand-labeled queries.

Reads data/eval_queries.csv: one row per query, with the queue IDs of the reports
that answer it and, optionally, part of the section heading the answer is in. Each
query is run two ways over the chunks table:
- vector search: the query's embedding, nearest chunks by cosine distance
- keyword search: Postgres full-text search on chunks.search_text, matching any of
  the query's words and ranked by ts_rank_cd (requiring every word, as
  websearch_to_tsquery does, finds nothing for most natural-language queries)

A query is a hit when one of the top K chunks comes from a labeled report (and from
a matching section, if the label names one). recall@K is the share of queries that
are hits. Both searches skip boilerplate and chunks under --min-words words, as the
dashboard does.

Run:  python code/eval_retrieval.py [--k 5] [--min-words 15] [--labels FILE]
"""

import argparse
import csv
from pathlib import Path

import numpy as np

from db import get_connection
from embed_chunks import EMBEDDING_MODEL, embed_query
from upgrade_queries import MIN_SEARCH_WORDS

LABELS_PATH = Path(__file__).resolve().parent.parent / "data" / "eval_queries.csv"
DEFAULT_K = 5

VECTOR_SQL = """
SELECT d.queue_id, c.section_heading
FROM chunks AS c
JOIN documents AS d USING (document_id)
WHERE NOT c.is_boilerplate
  AND c.word_count >= %(min_words)s
  AND c.embedding_model = %(model)s
ORDER BY c.embedding <=> %(query_vector)s
LIMIT %(k)s
"""

KEYWORD_SQL = """
WITH query AS (
    SELECT replace(plainto_tsquery('english', %(query)s)::text, '&', '|')::tsquery
        AS terms
)
SELECT d.queue_id, c.section_heading
FROM chunks AS c
JOIN documents AS d USING (document_id)
CROSS JOIN query
WHERE NOT c.is_boilerplate
  AND c.word_count >= %(min_words)s
  AND c.search_text @@ query.terms
ORDER BY ts_rank_cd(c.search_text, query.terms) DESC
LIMIT %(k)s
"""


def read_labels(path=LABELS_PATH):
    """Read the labeled queries.

    Columns: query, kind ("paraphrase" or "named"), queue_ids (separated by ";"),
    section (optional part of the heading, e.g. "system reinforcements"), notes.
    """
    with open(path, encoding="utf-8", newline="") as file:
        labels = []
        for row in csv.DictReader(file):
            row["queue_ids"] = {
                queue_id.strip()
                for queue_id in row["queue_ids"].split(";")
                if queue_id.strip()
            }
            row["section"] = row["section"].strip().lower()
            labels.append(row)
    return labels


def vector_search(connection, query, k, min_words):
    """Return the top k (queue_id, section_heading) pairs by embedding distance."""
    parameters = {
        "query_vector": np.array(embed_query(query)),
        "model": EMBEDDING_MODEL,
        "min_words": min_words,
        "k": k,
    }
    with connection.cursor() as cursor:
        cursor.execute(VECTOR_SQL, parameters)
        return cursor.fetchall()


def keyword_search(connection, query, k, min_words):
    """Return the top k (queue_id, section_heading) pairs by full-text rank."""
    parameters = {"query": query, "min_words": min_words, "k": k}
    with connection.cursor() as cursor:
        cursor.execute(KEYWORD_SQL, parameters)
        return cursor.fetchall()


def first_hit_rank(results, label):
    """Return the rank (1 = top) of the first correct result, or None if none is."""
    for rank, (queue_id, heading) in enumerate(results, start=1):
        if queue_id not in label["queue_ids"]:
            continue
        if label["section"] and label["section"] not in (heading or "").lower():
            continue
        return rank
    return None


def recall(ranks):
    """Share of queries with a correct result in the top K."""
    if not ranks:
        return 0.0
    return sum(rank is not None for rank in ranks) / len(ranks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--k", type=int, default=DEFAULT_K)
    parser.add_argument("--min-words", type=int, default=MIN_SEARCH_WORDS)
    parser.add_argument("--labels", type=Path, default=LABELS_PATH)
    args = parser.parse_args()

    labels = read_labels(args.labels)
    results = []
    with get_connection() as connection:
        for label in labels:
            query = label["query"]
            vector_rank = first_hit_rank(
                vector_search(connection, query, args.k, args.min_words), label
            )
            keyword_rank = first_hit_rank(
                keyword_search(connection, query, args.k, args.min_words), label
            )
            results.append((label, vector_rank, keyword_rank))

    print(f"Per query (rank of the first correct result in the top {args.k}):\n")
    print("| Query | Kind | Vector | Keyword |")
    print("|---|---|---|---|")
    for label, vector_rank, keyword_rank in results:
        print(
            f"| {label['query']} | {label['kind']} "
            f"| {vector_rank or '–'} | {keyword_rank or '–'} |"
        )

    print(f"\nrecall@{args.k} (chunks under {args.min_words} words skipped):\n")
    print("| Queries | Count | Vector search | Keyword search |")
    print("|---|---|---|---|")
    kinds = sorted({label["kind"] for label in labels})
    for kind in ["all"] + kinds:
        rows = [row for row in results if kind == "all" or row[0]["kind"] == kind]
        vector_recall = recall([row[1] for row in rows])
        keyword_recall = recall([row[2] for row in rows])
        print(f"| {kind} | {len(rows)} | {vector_recall:.0%} | {keyword_recall:.0%} |")


if __name__ == "__main__":
    main()
