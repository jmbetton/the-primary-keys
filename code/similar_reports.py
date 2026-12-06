from collections import defaultdict


def rank_similar_reports(matches, total_source_chunks, limit=5):

    if total_source_chunks <= 0:
        return []

    best_matches = {}

    # Keep the best similarity for each source chunk
    # and candidate document.
    for match in matches:
        key = (
            match["source_chunk_id"],
            match["document_id"]
        )

        similarity = match["similarity"]

        if key not in best_matches:
            best_matches[key] = similarity
        else:
            best_matches[key] = max(
                best_matches[key],
                similarity
            )

    # Group matching chunks by document.
    grouped = defaultdict(list)

    for (_, document_id), similarity in best_matches.items():
        grouped[document_id].append(similarity)

    results = []

    # Calculate document similarity scores.
    for document_id, similarities in grouped.items():

        matched_chunks = len(similarities)

        average_similarity = (
            sum(similarities) / matched_chunks
        )

        coverage = (
            matched_chunks / total_source_chunks
        )

        similarity_score = average_similarity * coverage

        results.append({
            "document_id": document_id,
            "matched_chunks": matched_chunks,
            "average_similarity": average_similarity,
            "coverage": coverage,
            "similarity_score": similarity_score
        })

    # Rank reports from highest to lowest similarity.
    results.sort(
        key=lambda item: item["similarity_score"],
        reverse=True
    )

    return results[:limit]
