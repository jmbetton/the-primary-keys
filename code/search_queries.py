"""Database search functions for the Streamlit dashboard."""

from psycopg.rows import dict_row


def escape_search_term(term):
    """Escape special characters used by PostgreSQL LIKE."""

    return (
        term.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
    )


def exact_project_lookup(conn, search_term, limit=50):
    """Search by queue ID, substation, or project name."""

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
        "limit": limit
    }

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        return cursor.fetchall()
