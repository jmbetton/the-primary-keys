"""Database connection shared by every script.

Settings come from environment variables: from the .env file at the repo root when
running locally, or from the job's settings on Cloud Run (where there is no .env).

DB_HOST can be:
- a host name or IP: "localhost" for the Docker database, "127.0.0.1" through the
  Cloud SQL Auth Proxy, "host.docker.internal" from inside a container
- a Cloud SQL socket folder on Cloud Run: "/cloudsql/PROJECT:REGION:INSTANCE"
  (psycopg treats any value starting with "/" as a socket folder)

Run this file to check the connection:  python code/db.py
"""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from pgvector.psycopg import register_vector

# Look for .env at the repo root, whatever folder the script is run from.
# Variables already set (e.g. on Cloud Run) are not overridden.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

REQUIRED_SETTINGS = ["DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD"]


def get_connection(register_vector_type=True):
    """Open a connection to Postgres using the DB_* settings.

    Set register_vector_type=False before the vector extension exists (for example
    when running sql/schema.sql on an empty database): registering the pgvector
    type fails until CREATE EXTENSION vector has run.
    """
    missing = [name for name in REQUIRED_SETTINGS if not os.getenv(name)]
    if missing:
        raise RuntimeError(f"Missing database settings in .env: {', '.join(missing)}")

    connection = psycopg.connect(
        host=os.getenv("DB_HOST"),
        port=int(os.getenv("DB_PORT") or 5432),
        dbname=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        connect_timeout=10,
    )
    if register_vector_type:
        register_vector(connection)
    return connection


if __name__ == "__main__":
    with get_connection(register_vector_type=False) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user, version()")
            database, user, version = cursor.fetchone()
            cursor.execute(
                "SELECT extversion FROM pg_extension WHERE extname = %(name)s",
                {"name": "vector"},
            )
            row = cursor.fetchone()
    print(f"Connected to {database} as {user}")
    print(version.split(",")[0])
    print(f"pgvector: {row[0] if row else 'not installed (run sql/schema.sql)'}")
