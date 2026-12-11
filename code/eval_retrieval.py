"""Check how often search finds the right report and passage for labeled queries.

Reads a CSV of labeled queries (data/eval_queries.csv by default). Each row has a
query, its kind ("paraphrase" or "named"), the queue IDs of the reports that answer
it, optionally a short quote ("evidence") from the answer passage (several quotes
are separated by "|"), and optionally a fuel type ("fuel", as in projects.type_clean).
A query with a fuel type searches only projects of that type, as a dashboard user
would by setting the fuel filter.

Before scoring, every report whose full text contains one of a query's quotes is
added to its answers, so standard paragraphs that appear in many reports are not
counted as misses. (A report that says the same thing in other words is not found
this way; check misses by hand.)

Each query is run two ways over the chunks table:
- vector search: the query's embedding, nearest chunks by cosine distance
- keyword search: Postgres full-text search on chunks.search_text, matching any of
  the query's words and ranked by ts_rank_cd (requiring every word, as
  websearch_to_tsquery does, finds nothing for most natural-language queries)

Both skip boilerplate and chunks under --min-words words, as the dashboard does.
A search scores two ways:
- right report: one of the top K chunks comes from an answer report
- right passage: such a chunk also contains the start of one of the quotes
recall@K is the share of queries with a hit; queries without quotes are left out of
the passage score.

Run:  python code/eval_retrieval.py [--labels FILE] [--k 5] [--min-words 15]
                                     [--no-fuel-filter]
"""

import argparse
import csv
import re
from pathlib import Path

import numpy as np

from db import get_connection
from embed_chunks import EMBEDDING_MODEL, embed_query
from upgrade_queries import MIN_SEARCH_WORDS

LABELS_PATH = Path(__file__).resolve().parent.parent / "data" / "eval_queries.csv"
DEFAULT_K = 5
EVIDENCE_WORDS = 8  # a passage matches if it contains this many words of a quote

VECTOR_SQL = """
SELECT d.queue_id, c.section_heading, c.chunk_text
FROM chunks AS c
JOIN documents AS d USING (document_id)
JOIN projects AS p ON p.q_id = d.queue_id
WHERE NOT c.is_boilerplate
  AND c.word_count >= %(min_words)s
  AND c.embedding_model = %(model)s
  AND (%(fuel)s::text IS NULL OR p.type_clean = %(fuel)s)
ORDER BY c.embedding <=> %(query_vector)s
LIMIT %(k)s
"""

# The HNSW index is approximate: it looks at hnsw.ef_search candidate chunks (40 by
# default) and the WHERE filters above run on those. Iterative scan (pgvector 0.8+)
# keeps reading the index until k rows pass the filters, so a search never comes
# back empty. At the default of 40 the index missed many answers that exact search
# finds; at 400 its recall is close to exact search, at about 4 ms a query instead
# of 130 ms (measured on the full corpus).
HNSW_SETTINGS_SQL = [
    "SET hnsw.iterative_scan = relaxed_order",
    "SET hnsw.ef_search = 400",
]

KEYWORD_SQL = """
WITH query AS (
    SELECT replace(plainto_tsquery('english', %(query)s)::text, '&', '|')::tsquery
        AS terms
)
SELECT d.queue_id, c.section_heading, c.chunk_text
FROM chunks AS c
JOIN documents AS d USING (document_id)
JOIN projects AS p ON p.q_id = d.queue_id
CROSS JOIN query
WHERE NOT c.is_boilerplate
  AND c.word_count >= %(min_words)s
  AND (%(fuel)s::text IS NULL OR p.type_clean = %(fuel)s)
  AND c.search_text @@ query.terms
ORDER BY ts_rank_cd(c.search_text, query.terms) DESC
LIMIT %(k)s
"""

# Same normalization as normalize() below, so quotes match regardless of case,
# punctuation, line breaks or page layout.
REPORTS_WITH_TEXT_SQL = """
SELECT queue_id
FROM documents
WHERE position(%(text)s IN regexp_replace(lower(full_text), '[^a-z0-9%%$.]+', ' ', 'g'))
    > 0
"""


def normalize(text):
    """Return text lowercased, only letters, digits, %, $ and dots, single-spaced."""
    return " ".join(re.sub(r"[^a-z0-9%$.]+", " ", text.lower()).split())


def read_labels(path=LABELS_PATH):
    """Read the labeled-queries CSV; return a list of rows with queue_ids as a set,
    evidence as normalized quote starts, and fuel or None."""
    with open(path, encoding="utf-8", newline="") as file:
        labels = []
        for row in csv.DictReader(file):
            row["queue_ids"] = {
                queue_id.strip()
                for queue_id in row["queue_ids"].split(";")
                if queue_id.strip()
            }
            row["evidence"] = [
                " ".join(normalize(quote).split()[:EVIDENCE_WORDS])
                for quote in (row.get("evidence") or "").split("|")
                if normalize(quote)
            ]
            row["fuel"] = (row.get("fuel") or "").strip() or None
            labels.append(row)
    return labels


def add_reports_with_evidence(connection, labels):
    """Add to each label's answers every report whose full text contains one of
    its quotes; return the number of answers added."""
    added = 0
    with connection.cursor() as cursor:
        for label in labels:
            for quote in label["evidence"]:
                cursor.execute(REPORTS_WITH_TEXT_SQL, {"text": quote})
                for (queue_id,) in cursor.fetchall():
                    if queue_id not in label["queue_ids"]:
                        label["queue_ids"].add(queue_id)
                        added += 1
    return added


def vector_search(connection, query, k, min_words, fuel=None):
    """Return the top k (queue_id, heading, chunk_text) rows by embedding distance,
    only from projects of that fuel type if fuel is given."""
    parameters = {
        "query_vector": np.array(embed_query(query)),
        "model": EMBEDDING_MODEL,
        "min_words": min_words,
        "fuel": fuel,
        "k": k,
    }
    with connection.cursor() as cursor:
        for setting in HNSW_SETTINGS_SQL:
            cursor.execute(setting)
        cursor.execute(VECTOR_SQL, parameters)
        return cursor.fetchall()


def keyword_search(connection, query, k, min_words, fuel=None):
    """Return the top k (queue_id, heading, chunk_text) rows by full-text rank,
    only from projects of that fuel type if fuel is given."""
    parameters = {"query": query, "min_words": min_words, "fuel": fuel, "k": k}
    with connection.cursor() as cursor:
        cursor.execute(KEYWORD_SQL, parameters)
        return cursor.fetchall()


def is_right_report(result, label):
    """Return True if a search result comes from one of the label's answer reports."""
    queue_id, _heading, _chunk_text = result
    return queue_id in label["queue_ids"]


def is_right_passage(result, label):
    """Return True if a result is from an answer report and contains a quote's start."""
    if not is_right_report(result, label):
        return False
    chunk_text = normalize(result[2])
    return any(quote in chunk_text for quote in label["evidence"])


def first_rank(results, label, check):
    """Return the rank (1 = top) of the first result that passes check, or None."""
    for rank, result in enumerate(results, start=1):
        if check(result, label):
            return rank
    return None


def recall(ranks):
    """Return the share of ranks that are hits (None is a miss), or None if empty."""
    if not ranks:
        return None
    return sum(rank is not None for rank in ranks) / len(ranks)


def show(rank):
    """Return a rank as text for the tables, or "–" for a miss."""
    return str(rank) if rank else "–"


def show_share(share):
    """Return a recall share as a percent for the tables, or "n/a" for None."""
    return "n/a" if share is None else f"{share:.0%}"


def main():
    """Run both searches for every labeled query; print rank and recall@K tables."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", type=Path, default=LABELS_PATH)
    parser.add_argument("--k", type=int, default=DEFAULT_K)
    parser.add_argument("--min-words", type=int, default=MIN_SEARCH_WORDS)
    parser.add_argument(
        "--no-fuel-filter",
        action="store_true",
        help="ignore the labels' fuel column and search every project",
    )
    args = parser.parse_args()

    labels = read_labels(args.labels)
    rows = []
    with get_connection() as connection:
        added = add_reports_with_evidence(connection, labels)
        for label in labels:
            query = label["query"]
            fuel = None if args.no_fuel_filter else label["fuel"]
            searches = {
                "vector": vector_search(
                    connection, query, args.k, args.min_words, fuel
                ),
                "keyword": keyword_search(
                    connection, query, args.k, args.min_words, fuel
                ),
            }
            row = {"label": label}
            for method, results in searches.items():
                row[f"{method}_report"] = first_rank(results, label, is_right_report)
                row[f"{method}_passage"] = first_rank(results, label, is_right_passage)
            rows.append(row)

    print(
        f"{args.labels.name}: {len(labels)} queries, {added} answers added from quotes"
    )
    print(f"\nRank of the first right report / right passage in the top {args.k}:\n")
    print("| Query | Kind | Vector | Keyword |")
    print("|---|---|---|---|")
    for row in rows:
        label = row["label"]
        vector = f"{show(row['vector_report'])} / {show(row['vector_passage'])}"
        keyword = f"{show(row['keyword_report'])} / {show(row['keyword_passage'])}"
        print(f"| {label['query']} | {label['kind']} | {vector} | {keyword} |")

    print(f"\nrecall@{args.k} (chunks under {args.min_words} words skipped):\n")
    print(
        "| Queries | Count | Vector: report | Vector: passage "
        "| Keyword: report | Keyword: passage |"
    )
    print("|---|---|---|---|---|---|")
    kinds = sorted({row["label"]["kind"] for row in rows})
    for kind in ["all"] + kinds:
        group = [row for row in rows if kind == "all" or row["label"]["kind"] == kind]
        with_quotes = [row for row in group if row["label"]["evidence"]]
        cells = [
            show_share(recall([row["vector_report"] for row in group])),
            show_share(recall([row["vector_passage"] for row in with_quotes])),
            show_share(recall([row["keyword_report"] for row in group])),
            show_share(recall([row["keyword_passage"] for row in with_quotes])),
        ]
        print(f"| {kind} | {len(group)} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
