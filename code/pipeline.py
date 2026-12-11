"""Backlog run: load the queue data, fetch the reports, process them.

Each step skips work already done. Run sql/schema.sql first, then:
    python code/pipeline.py [--limit 20]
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
