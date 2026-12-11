"""Open the Postgres connection every script uses, with settings from .env (or the
Cloud Run job's settings). Check the connection with:  python code/db.py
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
    """Open and return a Postgres connection from the DB_* settings; pass
    register_vector_type=False before the vector extension exists."""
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
