"""Load the PJM rows of the LBNL queue data into the projects table.

Reads data/grid-queue-data.csv, keeps rows where entity == "PJM", turns dates and
numbers into proper types, and upserts them: new queue IDs are inserted and existing
ones are updated. Rows are never deleted, so reports already linked to a project
(documents, chunks) are untouched and the script is safe to rerun at any time.

Run sql/schema.sql first, then:  python code/load_queue.py
"""

import csv
from datetime import datetime
from pathlib import Path

from db import get_connection

CSV_PATH = Path(__file__).resolve().parent.parent / "data" / "grid-queue-data.csv"
ENTITY = "PJM"

DATE_COLUMNS = ["q_date", "wd_date", "on_date", "ia_date"]
TEXT_COLUMNS = [
    "q_id",
    "q_status",
    "state",
    "county",
    "poi_name",
    "project_name",
    "type_clean",
    "developer",
]

UPSERT_SQL = """
INSERT INTO projects (
    q_id, q_status, q_date, wd_date, on_date, ia_date, ia_phase_clean,
    state, county, poi_name, project_name, type_clean, mw_1, q_year, developer
)
VALUES (
    %(q_id)s, %(q_status)s, %(q_date)s, %(wd_date)s, %(on_date)s, %(ia_date)s,
    %(ia_phase_clean)s, %(state)s, %(county)s, %(poi_name)s, %(project_name)s,
    %(type_clean)s, %(mw_1)s, %(q_year)s, %(developer)s
)
ON CONFLICT (q_id) DO UPDATE SET
    q_status = EXCLUDED.q_status,
    q_date = EXCLUDED.q_date,
    wd_date = EXCLUDED.wd_date,
    on_date = EXCLUDED.on_date,
    ia_date = EXCLUDED.ia_date,
    ia_phase_clean = EXCLUDED.ia_phase_clean,
    state = EXCLUDED.state,
    county = EXCLUDED.county,
    poi_name = EXCLUDED.poi_name,
    project_name = EXCLUDED.project_name,
    type_clean = EXCLUDED.type_clean,
    mw_1 = EXCLUDED.mw_1,
    q_year = EXCLUDED.q_year,
    developer = EXCLUDED.developer
"""


def parse_date(value):
    """Turn "4/1/97" into a date. Two-digit years 69-99 are 1900s, 00-68 are 2000s."""
    return datetime.strptime(value, "%m/%d/%y").date() if value else None


def parse_number(value, convert):
    """Turn "720" or "12.5" into a number with convert (int or float); blank is None."""
    return convert(value) if value else None


def clean_row(row):
    """Return one CSV row as a dict of projects columns, with blanks as None."""
    cleaned = {column: row[column] or None for column in TEXT_COLUMNS}
    cleaned["ia_phase_clean"] = row["IA_phase_clean"] or None  # capitalized in the CSV
    for column in DATE_COLUMNS:
        cleaned[column] = parse_date(row[column])
    cleaned["mw_1"] = parse_number(row["mw_1"], float)
    cleaned["q_year"] = parse_number(row["q_year"], int)
    return cleaned


def read_projects(csv_path=CSV_PATH):
    """Read the CSV and return the cleaned PJM rows as a list of dicts."""
    # The file starts with a byte-order mark; utf-8-sig removes it from "q_id".
    with open(csv_path, encoding="utf-8-sig", newline="") as file:
        return [
            clean_row(row) for row in csv.DictReader(file) if row["entity"] == ENTITY
        ]


def load_projects(connection, projects):
    """Upsert the projects in one transaction and return the table's row count."""
    with connection.cursor() as cursor:
        cursor.executemany(UPSERT_SQL, projects)
        cursor.execute("SELECT count(*) FROM projects")
        (count,) = cursor.fetchone()
    connection.commit()
    return count


def main():
    """Load the CSV's PJM rows into the projects table and print the row counts."""
    projects = read_projects()
    print(f"Read {len(projects):,} {ENTITY} rows from {CSV_PATH.name}")
    with get_connection() as connection:
        count = load_projects(connection, projects)
    print(f"projects table now has {count:,} rows")


if __name__ == "__main__":
    main()
