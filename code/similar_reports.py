from collections import defaultdict
from search_queries import configure_vector_search
from embed_chunks import EMBEDDING_MODEL


def rank_similar_reports(matches, total_source_chunks, limit=5):
    """Rank reports by their passage matches to a source report of total_source_chunks
    passages (average similarity x coverage); return the top `limit`, best first."""

    if total_source_chunks <= 0:
        return []

    best_matches = {}

    # Keep the best similarity for each source chunk
    # and candidate document.
    for match in matches:
        key = (match["source_chunk_id"], match["document_id"])

        similarity = match["similarity"]

        if key not in best_matches:
            best_matches[key] = similarity
        else:
            best_matches[key] = max(best_matches[key], similarity)

    # Group matching chunks by document.
    grouped = defaultdict(list)

    for (_, document_id), similarity in best_matches.items():
        grouped[document_id].append(similarity)

    results = []

    # Calculate document similarity scores.
    for document_id, similarities in grouped.items():

        matched_chunks = len(similarities)

        average_similarity = sum(similarities) / matched_chunks

        coverage = matched_chunks / total_source_chunks

        similarity_score = average_similarity * coverage

        results.append(
            {
                "document_id": document_id,
                "matched_chunks": matched_chunks,
                "average_similarity": average_similarity,
                "coverage": coverage,
                "similarity_score": similarity_score,
            }
        )

    # Rank reports from highest to lowest similarity.
    results.sort(key=lambda item: item["similarity_score"], reverse=True)

    return results[:limit]


def get_similar_reports(conn, document_id, limit=5, neighbors=20):
    """Find the `neighbors` closest passages in other reports for each passage of a
    report; return the top `limit` similar reports, best first."""

    if limit <= 0 or neighbors <= 0:
        return []

    count_query = """
        SELECT COUNT(*)
        FROM chunks
        WHERE document_id = %(document_id)s
          AND is_boilerplate = FALSE
          AND word_count >= 15
          AND embedding IS NOT NULL
          AND embedding_model = %(model)s;
    """

    similarity_query = """
        WITH source_chunks AS (
            SELECT chunk_id, embedding
            FROM chunks
            WHERE document_id = %(document_id)s
              AND is_boilerplate = FALSE
          AND word_count >= 15
              AND embedding IS NOT NULL
          AND embedding_model = %(model)s
        )
        SELECT
            source.chunk_id AS source_chunk_id,
            neighbor.document_id,
            1 - neighbor.distance AS similarity
        FROM source_chunks AS source
        CROSS JOIN LATERAL (
            SELECT
                candidate.document_id,
                candidate.embedding <=> source.embedding AS distance
            FROM chunks AS candidate
            WHERE candidate.document_id <> %(document_id)s
              AND candidate.is_boilerplate = FALSE
              AND candidate.word_count >= 15
              AND candidate.embedding IS NOT NULL
              AND candidate.embedding_model = %(model)s
            ORDER BY candidate.embedding <=> source.embedding
            LIMIT %(neighbors)s
        ) AS neighbor;
    """

    parameters = {
        "document_id": document_id,
        "neighbors": neighbors,
        "model": EMBEDDING_MODEL,
    }

    with conn.cursor() as cursor:
        cursor.execute(count_query, parameters)
        total_source_chunks = cursor.fetchone()[0]

        if total_source_chunks == 0:
            return []

        configure_vector_search(cursor)
        cursor.execute(similarity_query, parameters)
        rows = cursor.fetchall()

    matches = []

    for row in rows:
        matches.append(
            {
                "source_chunk_id": row[0],
                "document_id": row[1],
                "similarity": float(row[2]),
            }
        )

    return rank_similar_reports(matches, total_source_chunks, limit)
