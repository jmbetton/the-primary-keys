"""Job 1: download PJM System Impact Study reports that are new or changed.

1. Download PJM's queue list (PlanningQueues.xml), which has each project's System
   Impact Study link.
2. Keep projects in queues FIRST_QUEUE-LAST_QUEUE that are in our projects table and
   whose link is a standard report in PJM's impact_studies folder.
3. For each report, send a HEAD request. Download it (GET) only when storage doesn't
   have it, or PJM's Last-Modified date is newer than the stored copy's.
4. Save it through storage.py with its source URL, Last-Modified date and queue ID.

Runs once locally for the backlog, then weekly on Cloud Run. A second run with
nothing new on PJM's site downloads nothing.

    python code/fetch_reports.py             # every report
    python code/fetch_reports.py --limit 20  # first 20, for testing
"""

import argparse
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from email.utils import parsedate_to_datetime

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import storage
from db import get_connection

QUEUE_XML_URL = (
    "https://www.pjm.com/pjmfiles/media/planning/queues-data/PlanningQueues.xml"
)
REPORT_URL = re.compile(
    r"^https://www\.pjm\.com/pjmfiles/pub/planning/project-queues/impact_studies/"
    r"(?P<file_name>[A-Za-z0-9_.-]+\.(?:pdf|htm|html))$",
    re.IGNORECASE,
)
FIRST_QUEUE = "W1"
LAST_QUEUE = "AG1"
PAUSE_SECONDS = 0.5  # between requests to PJM's site
TIMEOUT_SECONDS = 60
USER_AGENT = "the-primary-keys/1.0 (PJM report fetcher; python-requests)"

# Content types PJM sends for each kind of report.
EXPECTED_CONTENT = {
    ".pdf": "application/pdf",
    ".htm": "text/html",
    ".html": "text/html",
}


def make_session():
    """Return an HTTP session that retries temporary errors (timeouts, 429, 5xx)."""
    retry = Retry(
        total=4,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["HEAD", "GET"],
    )
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def queue_key(queue):
    """Return a sort key for a queue name (W1 < Z2 < AA1 < AG1), or None if not one."""
    match = re.fullmatch(r"([A-Z]+)(\d+)", queue)
    if not match:
        return None
    letters, number = match.groups()
    return len(letters), letters, int(number)


def in_queue_range(q_id):
    """Return True if a queue ID like "AD2-038" is in FIRST_QUEUE-LAST_QUEUE."""
    key = queue_key(q_id.split("-")[0])
    return key is not None and queue_key(FIRST_QUEUE) <= key <= queue_key(LAST_QUEUE)


def read_report_links(session):
    """Download PJM's queue list and return {queue ID: System Impact Study URL}."""
    response = session.get(QUEUE_XML_URL, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    root = ET.fromstring(response.content)
    links = {}
    for project in root.iter("Project"):
        q_id = (project.findtext("ProjectNumber") or "").strip()
        url = (project.findtext("SystemImpactStudy") or "").strip()
        if q_id and url:
            links[q_id] = url
    return links


def read_queue_ids():
    """Return the projects table's queue IDs within the queue range, in queue order."""
    with get_connection(register_vector_type=False) as connection:
        rows = connection.execute("SELECT q_id FROM projects").fetchall()
    q_ids = [q_id for (q_id,) in rows if in_queue_range(q_id)]
    return sorted(q_ids, key=lambda q_id: (queue_key(q_id.split("-")[0]), q_id))


def plan_downloads(q_ids, links):
    """Match queue IDs to report links; return (q_id, url, file_name) reports and
    counts of projects with no link, a non-standard link or a shared file."""
    counts = Counter()
    by_file = {}
    for q_id in q_ids:
        match = REPORT_URL.match(links.get(q_id, ""))
        if q_id not in links:
            counts["no link"] += 1
        elif not match:
            counts["non-standard link"] += 1
        else:
            by_file.setdefault(match["file_name"], []).append((q_id, links[q_id]))

    reports = []
    for file_name, claims in by_file.items():
        # A few files are linked from two projects (AC2-083 and AC2-084 both link
        # ac2084_imp.pdf). A file belongs to one document, so keep the project whose
        # ID matches the file name, else the first.
        own_slug = file_name.lower().split("_")[0]
        claims.sort(key=lambda claim: claim[0].lower().replace("-", "") != own_slug)
        q_id, url = claims[0]
        reports.append((q_id, url, file_name))
        for other_q_id, _ in claims[1:]:
            counts["shared file"] += 1
            print(f"  {other_q_id}: links to {file_name}, which belongs to {q_id}")
    return reports, counts


def last_modified(response):
    """Return a response's Last-Modified header as a datetime, or None."""
    value = response.headers.get("Last-Modified")
    return parsedate_to_datetime(value) if value else None


def needs_download(stored, remote_modified):
    """Compare stored metadata with PJM's Last-Modified date; return "new",
    "changed" or None (stored copy is current)."""
    if stored is None:
        return "new"
    stored_value = stored.get("source_last_modified")
    if remote_modified is None or not stored_value:
        return None
    if remote_modified > parsedate_to_datetime(stored_value):
        return "changed"
    return None


def check_content(file_name, response):
    """Raise ValueError if a response is not the expected report (e.g. error page)."""
    suffix = "." + file_name.rsplit(".", 1)[-1].lower()
    content_type = response.headers.get("Content-Type", "").split(";")[0].strip()
    if content_type != EXPECTED_CONTENT[suffix]:
        raise ValueError(f"expected {EXPECTED_CONTENT[suffix]}, got {content_type!r}")
    if suffix == ".pdf" and not response.content.startswith(b"%PDF"):
        raise ValueError("response is not a PDF")


def fetch_report(session, q_id, url, file_name):
    """Check one report with a HEAD request and download it if new or changed;
    return the outcome ("new", "changed", "unchanged" or "missing on PJM")."""
    head = session.head(url, allow_redirects=True, timeout=TIMEOUT_SECONDS)
    if head.status_code == 404:
        return "missing on PJM"
    head.raise_for_status()

    reason = needs_download(storage.get_metadata(file_name), last_modified(head))
    if reason is None:
        return "unchanged"

    time.sleep(PAUSE_SECONDS)
    response = session.get(url, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    check_content(file_name, response)
    storage.write_file(
        file_name,
        response.content,
        {
            "queue_id": q_id,
            "source_url": response.url,
            "source_last_modified": response.headers.get("Last-Modified", ""),
            "etag": response.headers.get("ETag", ""),
        },
    )
    return reason


def run(limit=None):
    """Check the reports (the first limit, if given), download what is needed and
    print a summary of outcomes."""
    session = make_session()
    links = read_report_links(session)
    q_ids = read_queue_ids()
    reports, counts = plan_downloads(q_ids, links)
    if limit:
        reports = reports[:limit]
    print(
        f"{len(q_ids):,} projects in queues {FIRST_QUEUE}-{LAST_QUEUE}; "
        f"checking {len(reports):,} reports"
    )

    for number, (q_id, url, file_name) in enumerate(reports, start=1):
        try:
            outcome = fetch_report(session, q_id, url, file_name)
        except (requests.RequestException, ValueError) as error:
            outcome = "failed"
            print(f"  {q_id} {file_name}: {error}")
        counts[outcome] += 1
        if outcome in ("new", "changed"):
            print(f"  {outcome}: {q_id} {file_name}")
        if number % 100 == 0:
            print(f"  ... {number:,}/{len(reports):,} checked")
        time.sleep(PAUSE_SECONDS)

    print("Summary:")
    for outcome in [
        "new",
        "changed",
        "unchanged",
        "missing on PJM",
        "failed",
        "no link",
        "non-standard link",
        "shared file",
    ]:
        print(f"  {outcome:>18}: {counts[outcome]:,}")


def main():
    """Read --limit from the command line and run the fetch."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, help="only check the first N reports")
    args = parser.parse_args()
    run(args.limit)


if __name__ == "__main__":
    main()
