"""Backlog run: load the queue data, fetch the reports, process them.

1. load_queue.py: the PJM rows of the LBNL data -> projects
2. fetch_reports.py (job 1): new or changed PJM reports -> storage
3. process_reports.py (job 2): new or changed files in storage -> documents + chunks

Every step only does what is missing, so the pipeline can be stopped and run again
at any point. Run sql/schema.sql once on an empty database first.

    python code/pipeline.py             # the full backlog
    python code/pipeline.py --limit 20  # 20 reports, for testing
"""

import argparse
import time

import fetch_reports
import load_queue
import process_reports


def run(limit=None):
    """Run the three steps in order (fetching and processing up to limit reports)
    and print how long each took."""
    steps = [
        ("load queue data", load_queue.main),
        ("fetch reports", lambda: fetch_reports.run(limit)),
        ("process reports", lambda: process_reports.run(limit)),
    ]
    for name, step in steps:
        print(f"== {name}")
        start = time.perf_counter()
        step()
        print(f"== {name}: done in {time.perf_counter() - start:,.0f} s\n")


def main():
    """Read --limit from the command line and run the pipeline."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, help="fetch and process only N reports")
    args = parser.parse_args()
    run(args.limit)


if __name__ == "__main__":
    main()
