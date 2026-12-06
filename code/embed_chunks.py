"""Turn chunk text into vectors with Vertex AI and index them in Postgres.

embed_texts() sends texts to the Vertex AI embedding model (gemini-embedding-001 by
default) in batches and returns one vector per text. Report chunks are embedded as
documents and search queries as queries, which the model treats differently.
create_vector_index() builds the HNSW index that makes vector search fast.

Settings come from .env: GCP_PROJECT_ID, GCP_LOCATION, EMBEDDING_MODEL and
EMBEDDING_DIMS. Authentication uses Application Default Credentials (run
`gcloud auth application-default login` once); no key files.

Swapping the embedding model means changing EMBEDDING_MODEL (and EMBEDDING_DIMS if
the size changes). Each chunk row records the model that made its vector, so only
rows from the old model need to be redone.
"""

import functools
import os

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

load_dotenv()

GCP_PROJECT_ID = os.getenv("GCP_PROJECT_ID")
GCP_LOCATION = os.getenv("GCP_LOCATION", "us-central1")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001")
EMBEDDING_DIMS = int(os.getenv("EMBEDDING_DIMS", "768"))

DOCUMENT_TASK = "RETRIEVAL_DOCUMENT"
QUERY_TASK = "RETRIEVAL_QUERY"

BATCH_SIZE = 100  # texts per request; 200 chunks (~96,000 tokens) also worked
RETRY_ATTEMPTS = 6
RETRY_STATUS_CODES = [429, 500, 502, 503, 504]  # rate limits and server errors
TOO_LONG_MESSAGE = "longer than the maximum number of tokens"  # Vertex's 400 error

CREATE_VECTOR_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw
ON chunks USING hnsw (embedding vector_cosine_ops)
"""


@functools.cache
def get_client():
    """Return one Vertex AI client for the whole run.

    The client retries rate-limit and server errors itself, waiting longer after
    each failed attempt.
    """
    retry_options = types.HttpRetryOptions(
        attempts=RETRY_ATTEMPTS,
        http_status_codes=RETRY_STATUS_CODES,
    )
    return genai.Client(
        vertexai=True,
        project=GCP_PROJECT_ID,
        location=GCP_LOCATION,
        http_options=types.HttpOptions(retry_options=retry_options),
    )


def request_embeddings(texts, task, auto_truncate):
    """Send one batch of texts to Vertex AI and return the vectors in order.

    With auto_truncate=False, Vertex rejects the batch if any text is over the
    model's token limit (2,048 tokens for gemini-embedding-001) instead of cutting
    it silently.
    """
    config = types.EmbedContentConfig(
        task_type=task,
        output_dimensionality=EMBEDDING_DIMS,
        auto_truncate=auto_truncate,
    )
    response = get_client().models.embed_content(
        model=EMBEDDING_MODEL,
        contents=texts,
        config=config,
    )
    return [embedding.values for embedding in response.embeddings]


def embed_texts(texts, task):
    """Embed a list of texts and return one vector (a list of floats) per text.

    task is DOCUMENT_TASK for report chunks or QUERY_TASK for search queries. The
    vectors come back in the same order as the texts.

    Truncation check: each batch is first sent with truncation off. If Vertex says
    a text is too long, its message (which texts, how many tokens) is printed as a
    warning and the batch is sent again with truncation on, so the run continues
    and the too-long chunks can be found and fixed in the chunker later.
    """
    vectors = []
    for start in range(0, len(texts), BATCH_SIZE):
        batch = texts[start : start + BATCH_SIZE]
        try:
            batch_vectors = request_embeddings(batch, task, auto_truncate=False)
        except errors.ClientError as error:
            if TOO_LONG_MESSAGE not in str(error.message):
                raise
            print(
                f"Warning: texts {start} to {start + len(batch) - 1} include text "
                f"over the token limit, so it was cut. Vertex said: {error.message}"
            )
            batch_vectors = request_embeddings(batch, task, auto_truncate=True)
        vectors.extend(batch_vectors)
    return vectors


def embed_query(query):
    """Embed one search query, for the dashboard and the analysis."""
    return embed_texts([query], QUERY_TASK)[0]


def create_vector_index(connection):
    """Build the HNSW index on chunks.embedding if it does not exist yet.

    Run it after the backlog is loaded: building the index once over all rows is
    faster than updating it row by row. It uses cosine distance, the same distance
    the searches use (the <=> operator).
    """
    with connection.cursor() as cursor:
        cursor.execute(CREATE_VECTOR_INDEX_SQL)
    connection.commit()
