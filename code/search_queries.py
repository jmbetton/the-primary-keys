"""Database search functions for the Streamlit dashboard."""

from psycopg.rows import dict_row
from upgrade_filters import flag_upgrade_passage
from embed_chunks import EMBEDDING_MODEL

HNSW_SETTINGS_SQL = (
    "SET LOCAL hnsw.iterative_scan = relaxed_order",
    "SET LOCAL hnsw.ef_search = 400",
)


def configure_vector_search(cursor):
    """Apply the team's HNSW search settings to a cursor; return nothing."""
    for setting in HNSW_SETTINGS_SQL:
        cursor.execute(setting)


def escape_search_term(term):
    """Return the term with backslashes and LIKE wildcards (%, _) escaped."""

    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def exact_project_lookup(
    conn, search_term, limit=50, fuel_types=None, statuses=None, queue_ids=None
):
    """Find processed reports whose queue ID, substation or project name contains
    the term; return up to limit rows, exact queue-ID matches first."""

    search_term = search_term.strip()

    if not search_term or limit <= 0:
        return []

    pattern = "%" + escape_search_term(search_term) + "%"

    query = """
        SELECT
            p.q_id AS queue_id,
            p.project_name,
            p.poi_name,
            p.type_clean,
            p.q_status,
            p.state,
            p.county,
            p.mw_1,
            d.document_id,
            d.file_name,
            d.source_url

        FROM projects AS p

        JOIN documents AS d
            ON p.q_id = d.queue_id

        WHERE (
            p.q_id ILIKE %(pattern)s
            OR p.poi_name ILIKE %(pattern)s
            OR p.project_name ILIKE %(pattern)s
        )
        AND d.status = 'processed'
              AND (
                  %(fuel_types)s::text[] IS NULL
                  OR p.type_clean = ANY(%(fuel_types)s::text[])
              )
              AND (
                  %(statuses)s::text[] IS NULL
                  OR p.q_status = ANY(%(statuses)s::text[])
              )
              AND (
                  %(queue_ids)s::text[] IS NULL
                  OR p.q_id = ANY(%(queue_ids)s::text[])
              )

        ORDER BY
            CASE
                WHEN LOWER(p.q_id) = LOWER(%(search_term)s)
                THEN 0
                ELSE 1
            END,
            p.q_id,
            d.document_id

        LIMIT %(limit)s;
    """

    parameters = {
        "pattern": pattern,
        "search_term": search_term,
        "limit": limit,
        "fuel_types": fuel_types or None,
        "statuses": statuses or None,
        "queue_ids": queue_ids or None,
    }

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        return cursor.fetchall()


def semantic_search(
    conn, query_embedding, limit=20, fuel_types=None, statuses=None, queue_ids=None
):
    """Find each project's passage closest to a 768-number query embedding;
    return up to limit rows (one per project), most similar first."""

    if limit <= 0:
        return []

    if len(query_embedding) != 768:
        raise ValueError("Expected a 768-dimensional embedding")

    query = """
        WITH candidate_chunks AS MATERIALIZED (
            SELECT
                d.queue_id,
                d.document_id,
                d.file_name,
                d.source_url,
                p.project_name,
                p.poi_name,
                p.type_clean,
                p.q_status,
                p.state,
                p.county,
                p.mw_1,
                c.chunk_id,
                c.chunk_text,
                c.section_heading,
                c.page_start,
                c.page_end,
                c.char_start,
                c.char_end,
                c.embedding <=> %(embedding)s::vector AS distance

            FROM chunks AS c

            JOIN documents AS d
                ON c.document_id = d.document_id

            JOIN projects AS p
                ON d.queue_id = p.q_id

            WHERE c.is_boilerplate = FALSE
              AND c.word_count >= 15
              AND c.embedding IS NOT NULL
              AND c.embedding_model = %(model)s
              AND d.status = 'processed'
              AND (
                  %(fuel_types)s::text[] IS NULL
                  OR p.type_clean = ANY(%(fuel_types)s::text[])
              )
              AND (
                  %(statuses)s::text[] IS NULL
                  OR p.q_status = ANY(%(statuses)s::text[])
              )
              AND (
                  %(queue_ids)s::text[] IS NULL
                  OR p.q_id = ANY(%(queue_ids)s::text[])
              )

            ORDER BY c.embedding <=> %(embedding)s::vector

            LIMIT %(candidate_limit)s
        ),

        best_matches AS (
            SELECT DISTINCT ON (queue_id)
                candidate_chunks.*
            FROM candidate_chunks
            ORDER BY queue_id, distance ASC, chunk_id
        )

        SELECT
            best_matches.*,
            1 - distance AS similarity

        FROM best_matches

        ORDER BY distance ASC, queue_id

        LIMIT %(limit)s;
    """

    parameters = {
        "embedding": str(list(query_embedding)),
        "model": EMBEDDING_MODEL,
        "limit": limit,
        "candidate_limit": max(limit * 20, 400),
        "fuel_types": fuel_types or None,
        "statuses": statuses or None,
        "queue_ids": queue_ids or None,
    }

    with conn.cursor(row_factory=dict_row) as cursor:
        configure_vector_search(cursor)
        cursor.execute(query, parameters)
        return cursor.fetchall()


def get_report_details(conn, document_id):
    """Return one processed report's full text and project details, or None."""

    query = """
        SELECT
            d.document_id,
            d.queue_id,
            d.file_name,
            d.source_url,
            d.full_text,
            d.page_count,
            d.file_format,
            p.project_name,
            p.poi_name,
            p.type_clean,
            p.q_status,
            p.state,
            p.county,
            p.mw_1,
            p.q_year,
            p.developer

        FROM documents AS d

        JOIN projects AS p
            ON d.queue_id = p.q_id

        WHERE d.document_id = %(document_id)s
          AND d.status = 'processed';
    """

    parameters = {"document_id": document_id}

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        return cursor.fetchone()


def get_filter_options(conn):
    """Return the dashboard's filter choices (fuel types, statuses, queue IDs)."""

    queries = {
        "fuel_types": """
            SELECT DISTINCT type_clean
            FROM projects
            WHERE type_clean IS NOT NULL
            ORDER BY type_clean;
        """,
        "statuses": """
            SELECT DISTINCT q_status
            FROM projects
            WHERE q_status IS NOT NULL
            ORDER BY q_status;
        """,
        "queue_ids": """
            SELECT DISTINCT q_id
            FROM projects
            ORDER BY q_id;
        """,
    }

    options = {}

    with conn.cursor() as cursor:
        for filter_name, query in queries.items():
            cursor.execute(query)

            options[filter_name] = [row[0] for row in cursor.fetchall()]

    return options


def get_reinforcement_findings(conn, fuel_types=None, statuses=None, queue_ids=None):
    """Read each project's reports for upgrades it caused or shares in; return one
    dict per project with "caused" and "share" set to True, False or None."""

    from upgrade_queries import reinforcement_status

    query = """
        SELECT
            d.queue_id,
            d.full_text,
            p.project_name,
            p.type_clean,
            p.q_status

        FROM documents AS d

        JOIN projects AS p
            ON d.queue_id = p.q_id

        WHERE d.status = 'processed'
          AND d.full_text IS NOT NULL
          AND (
              %(fuel_types)s::text[] IS NULL
              OR p.type_clean = ANY(%(fuel_types)s::text[])
          )
          AND (
              %(statuses)s::text[] IS NULL
              OR p.q_status = ANY(%(statuses)s::text[])
          )
          AND (
              %(queue_ids)s::text[] IS NULL
              OR p.q_id = ANY(%(queue_ids)s::text[])
          )

        ORDER BY d.queue_id;
    """

    parameters = {
        "fuel_types": fuel_types or None,
        "statuses": statuses or None,
        "queue_ids": queue_ids or None,
    }

    projects = {}

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)

        for row in cursor:
            findings = reinforcement_status(row["queue_id"], row["full_text"])

            queue_id = row["queue_id"]

            if queue_id not in projects:
                projects[queue_id] = {
                    "queue_id": queue_id,
                    "project_name": row["project_name"],
                    "fuel_type": row["type_clean"],
                    "status": row["q_status"],
                    "caused": [],
                    "share": [],
                }

            projects[queue_id]["caused"].append(findings["caused"])

            projects[queue_id]["share"].append(findings["share"])

    for project in projects.values():
        for key in ("caused", "share"):
            values = project[key]

            if True in values:
                project[key] = True
            elif not values or None in values:
                project[key] = None
            else:
                project[key] = False

    return list(projects.values())


def search_upgrade_category(
    conn, query_embeddings, limit=50, fuel_types=None, statuses=None, queue_ids=None
):
    """Find each project's reinforcement-section passage closest to any category
    embedding; return up to limit rows with similarity and review flags."""

    from upgrade_queries import REINFORCEMENT_HEADING_PATTERN, MIN_SEARCH_WORDS

    if limit <= 0:
        return []

    if not query_embeddings:
        return []

    if any(len(vector) != 768 for vector in query_embeddings):
        raise ValueError("Expected 768-dimensional embeddings")

    query = """
        WITH query_vectors AS MATERIALIZED (
            SELECT embedding
            FROM unnest(
                %(embeddings)s::text[]::vector[]
            ) AS q(embedding)
        ),

        candidate_chunks AS MATERIALIZED (
            SELECT DISTINCT candidate.chunk_id

            FROM query_vectors AS q

            CROSS JOIN LATERAL (
                SELECT c.chunk_id

                FROM chunks AS c

                JOIN documents AS d
                    ON c.document_id = d.document_id

                JOIN projects AS p
                    ON d.queue_id = p.q_id

                WHERE c.is_boilerplate = FALSE
                  AND c.embedding IS NOT NULL
                  AND c.embedding_model = %(model)s
                  AND c.word_count >= %(min_words)s
                  AND d.status = 'processed'
                  AND c.section_heading ILIKE %(heading)s

                  AND (
                      %(fuel_types)s::text[] IS NULL
                      OR p.type_clean = ANY(%(fuel_types)s::text[])
                  )

                  AND (
                      %(statuses)s::text[] IS NULL
                      OR p.q_status = ANY(%(statuses)s::text[])
                  )

                  AND (
                      %(queue_ids)s::text[] IS NULL
                      OR p.q_id = ANY(%(queue_ids)s::text[])
                  )

                ORDER BY c.embedding <=> q.embedding

                LIMIT %(candidate_limit)s

            ) AS candidate
        ),

        best_matches AS (
            SELECT DISTINCT ON (d.queue_id)
                d.queue_id,
                d.document_id,
                d.file_name,
                d.source_url,
                p.project_name,
                p.poi_name,
                p.type_clean,
                p.q_status,
                p.mw_1,
                c.chunk_text,
                c.section_heading,
                c.char_start,
                c.char_end,
                (
                    SELECT MIN(c.embedding <=> q.embedding)
                    FROM query_vectors AS q
                ) AS distance

            FROM chunks AS c

            JOIN candidate_chunks AS candidates
                ON c.chunk_id = candidates.chunk_id

            JOIN documents AS d
                ON c.document_id = d.document_id

            JOIN projects AS p
                ON d.queue_id = p.q_id

            WHERE c.is_boilerplate = FALSE
              AND c.embedding IS NOT NULL
              AND c.embedding_model = %(model)s
              AND c.word_count >= %(min_words)s
              AND d.status = 'processed'
              AND c.section_heading ILIKE %(heading)s
              AND (
                  %(fuel_types)s::text[] IS NULL
                  OR p.type_clean = ANY(%(fuel_types)s::text[])
              )
              AND (
                  %(statuses)s::text[] IS NULL
                  OR p.q_status = ANY(%(statuses)s::text[])
              )
              AND (
                  %(queue_ids)s::text[] IS NULL
                  OR p.q_id = ANY(%(queue_ids)s::text[])
              )

            ORDER BY
                d.queue_id,
                distance ASC,
                c.chunk_id
        )

        SELECT
            best_matches.*,
            1 - distance AS similarity

        FROM best_matches

        ORDER BY distance ASC, queue_id

        LIMIT %(limit)s;
    """

    parameters = {
        "embeddings": [
            str([float(value) for value in vector]) for vector in query_embeddings
        ],
        "min_words": MIN_SEARCH_WORDS,
        "model": EMBEDDING_MODEL,
        "heading": REINFORCEMENT_HEADING_PATTERN,
        "fuel_types": fuel_types or None,
        "statuses": statuses or None,
        "queue_ids": queue_ids or None,
        "limit": limit,
        "candidate_limit": max(limit * 20, 400),
    }

    with conn.cursor(row_factory=dict_row) as cursor:
        configure_vector_search(cursor)
        cursor.execute(query, parameters)
        results = cursor.fetchall()

    for result in results:
        result["review_flags"] = flag_upgrade_passage(result.get("chunk_text"))

    return results


def score_upgrade_corpus(
    conn, query_embeddings, fuel_types=None, statuses=None, queue_ids=None
):
    """Score every eligible report by its reinforcement passage closest to the
    category embeddings (exact search); return one row per report with flags."""

    from upgrade_queries import REINFORCEMENT_HEADING_PATTERN, MIN_SEARCH_WORDS

    if not query_embeddings:
        return []

    if any(len(vector) != 768 for vector in query_embeddings):
        raise ValueError("Expected 768-dimensional embeddings")

    query = """
        WITH scored_chunks AS MATERIALIZED (

            SELECT
                d.queue_id,
                d.document_id,
                d.file_name,
                d.source_url,
                p.project_name,
                p.poi_name,
                p.type_clean,
                p.q_status,
                p.mw_1,
                c.chunk_id,
                c.chunk_text,
                c.section_heading,
                c.char_start,
                c.char_end,
                (
                    SELECT MIN(c.embedding <=> q.embedding)
                    FROM unnest(
                        %(embeddings)s::text[]::vector[]
                    ) AS q(embedding)
                ) AS distance

            FROM chunks AS c

            JOIN documents AS d
                ON c.document_id = d.document_id

            JOIN projects AS p
                ON d.queue_id = p.q_id

            WHERE c.is_boilerplate = FALSE
              AND c.embedding IS NOT NULL
              AND c.embedding_model = %(model)s
              AND c.word_count >= %(min_words)s
              AND d.status = 'processed'
              AND c.section_heading ILIKE %(heading)s

              AND (
                  %(fuel_types)s::text[] IS NULL
                  OR p.type_clean = ANY(%(fuel_types)s::text[])
              )

              AND (
                  %(statuses)s::text[] IS NULL
                  OR p.q_status = ANY(%(statuses)s::text[])
              )

              AND (
                  %(queue_ids)s::text[] IS NULL
                  OR p.q_id = ANY(%(queue_ids)s::text[])
              )
        ),

        best_reports AS (

            SELECT DISTINCT ON (document_id)
                scored_chunks.*

            FROM scored_chunks

            WHERE distance IS NOT NULL

            ORDER BY
                document_id,
                distance ASC,
                chunk_id
        )

        SELECT
            best_reports.*,
            1 - distance AS similarity

        FROM best_reports

        ORDER BY
            distance ASC,
            document_id;
    """

    parameters = {
        "embeddings": [
            str([float(value) for value in vector]) for vector in query_embeddings
        ],
        "min_words": MIN_SEARCH_WORDS,
        "model": EMBEDDING_MODEL,
        "heading": REINFORCEMENT_HEADING_PATTERN,
        "fuel_types": fuel_types or None,
        "statuses": statuses or None,
        "queue_ids": queue_ids or None,
    }

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        results = cursor.fetchall()

    for result in results:
        result["similarity"] = float(result["similarity"])

        result["review_flags"] = flag_upgrade_passage(result.get("chunk_text"))

    return results


def aggregate_project_scores(report_results):
    """Keep each project's best-scoring report; return one row per project with
    its report and flagged-report counts, most similar first."""

    grouped = {}

    for report in report_results:

        queue_id = report["queue_id"]
        similarity = float(report["similarity"])

        if queue_id not in grouped:
            grouped[queue_id] = {
                "best_report": report,
                "report_count": 0,
                "flagged_report_count": 0,
            }

        project = grouped[queue_id]

        project["report_count"] += 1

        if report.get("review_flags"):
            project["flagged_report_count"] += 1

        current_best = project["best_report"]

        if similarity > float(current_best["similarity"]) or (
            similarity == float(current_best["similarity"])
            and report["document_id"] < current_best["document_id"]
        ):
            project["best_report"] = report

    results = []

    for queue_id, project in grouped.items():

        result = dict(project["best_report"])

        result["report_count"] = project["report_count"]

        result["flagged_report_count"] = project["flagged_report_count"]

        results.append(result)

    results.sort(key=lambda result: (-float(result["similarity"]), result["queue_id"]))

    return results


def get_corpus_denominators(conn, fuel_types=None, statuses=None, queue_ids=None):
    """Return counts of processed reports, reports with reinforcement sections,
    and eligible (searchable) reports and projects."""

    from upgrade_queries import REINFORCEMENT_HEADING_PATTERN, MIN_SEARCH_WORDS

    query = """
        WITH processed_reports AS MATERIALIZED (

            SELECT
                d.document_id,
                d.queue_id

            FROM documents AS d

            JOIN projects AS p
                ON d.queue_id = p.q_id

            WHERE d.status = 'processed'

              AND (
                  %(fuel_types)s::text[] IS NULL
                  OR p.type_clean = ANY(%(fuel_types)s::text[])
              )

              AND (
                  %(statuses)s::text[] IS NULL
                  OR p.q_status = ANY(%(statuses)s::text[])
              )

              AND (
                  %(queue_ids)s::text[] IS NULL
                  OR p.q_id = ANY(%(queue_ids)s::text[])
              )
        ),

        reinforcement_reports AS MATERIALIZED (

            SELECT DISTINCT
                r.document_id,
                r.queue_id

            FROM processed_reports AS r

            JOIN chunks AS c
                ON r.document_id = c.document_id

            WHERE c.section_heading ILIKE %(heading)s
        ),

        eligible_reports AS MATERIALIZED (

            SELECT DISTINCT
                r.document_id,
                r.queue_id

            FROM reinforcement_reports AS r

            JOIN chunks AS c
                ON r.document_id = c.document_id

            WHERE c.section_heading ILIKE %(heading)s
              AND c.is_boilerplate = FALSE
              AND c.word_count >= %(min_words)s
              AND c.embedding IS NOT NULL
              AND c.embedding_model = %(model)s
        )

        SELECT
            (
                SELECT COUNT(*)
                FROM processed_reports
            ) AS processed_reports,

            (
                SELECT COUNT(*)
                FROM reinforcement_reports
            ) AS reinforcement_reports,

            (
                SELECT COUNT(*)
                FROM eligible_reports
            ) AS eligible_reports,

            (
                SELECT COUNT(DISTINCT queue_id)
                FROM eligible_reports
            ) AS eligible_projects;
    """

    parameters = {
        "heading": REINFORCEMENT_HEADING_PATTERN,
        "min_words": MIN_SEARCH_WORDS,
        "model": EMBEDDING_MODEL,
        "fuel_types": fuel_types or None,
        "statuses": statuses or None,
        "queue_ids": queue_ids or None,
    }

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        result = cursor.fetchone()

    return dict(result)


def calculate_cutoff_sensitivity(
    scored_results, cutoffs=(0.70, 0.75, 0.80, 0.85, 0.90)
):
    """Count matching and flagged results at each similarity cutoff; return one
    dict of counts and rates per cutoff."""

    cutoffs = sorted(set(float(cutoff) for cutoff in cutoffs))

    if any(not -1.0 <= cutoff <= 1.0 for cutoff in cutoffs):
        raise ValueError("Cosine similarity cutoffs must be between -1 and 1.")

    total_scored = len(scored_results)

    sensitivity_results = []

    for cutoff in cutoffs:

        matches = [
            result for result in scored_results if float(result["similarity"]) >= cutoff
        ]

        matching_count = len(matches)

        flagged_count = sum(bool(result.get("review_flags")) for result in matches)

        unflagged_count = matching_count - flagged_count

        below_cutoff = total_scored - matching_count

        matching_rate = matching_count / total_scored * 100 if total_scored else None

        unflagged_matching_rate = (
            unflagged_count / total_scored * 100 if total_scored else None
        )

        flagged_rate = flagged_count / matching_count * 100 if matching_count else None

        sensitivity_results.append(
            {
                "cutoff": cutoff,
                "total_scored": total_scored,
                "matching_count": matching_count,
                "below_cutoff": below_cutoff,
                "flagged_count": flagged_count,
                "unflagged_count": unflagged_count,
                "matching_rate": matching_rate,
                "unflagged_matching_rate": unflagged_matching_rate,
                "flagged_rate": flagged_rate,
            }
        )

    return sensitivity_results
