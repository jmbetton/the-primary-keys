"""Reproducible analysis of PJM network upgrades and project outcomes.

GitHub Issue #9: Analysis + Charts.

Run from the repository root:
    python code/analysis.py
"""

import argparse
from pathlib import Path

import pandas as pd
import plotly.express as px
import numpy as np

from psycopg.rows import dict_row

from db import get_connection

from embed_chunks import (
    embed_texts,
    QUERY_TASK,
    EMBEDDING_MODEL,
    EMBEDDING_DIMS,
)

from upgrade_queries import (
    UPGRADE_CATEGORIES,
    MIN_SEARCH_WORDS,
    REINFORCEMENT_HEADING_PATTERN,
)


# Repository paths
REPO_ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS_DIR = REPO_ROOT / "artifacts"


# Exploratory cosine distance thresholds.
# Final thresholds require manual passage validation.
DEFAULT_DISTANCE_THRESHOLD = 0.20

DISTANCE_THRESHOLDS = (
    0.10,
    0.15,
    0.20,
    0.25,
    0.30,
)


CATEGORY_LABELS = {
    "line_rebuild": "Transmission Line Rebuild",
    "transformer_substation": "Transformer / Substation",
    "breaker": "Circuit Breakers",
    "terminal_equipment": "Terminal Equipment",
}


def parse_args():
    """Parse command-line analysis settings."""

    parser = argparse.ArgumentParser(
        description="Analyze PJM network upgrades and project outcomes."
    )

    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_DISTANCE_THRESHOLD,
        help="Cosine distance threshold for category tagging.",
    )

    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ARTIFACTS_DIR,
        help="Directory for analysis results and charts.",
    )

    args = parser.parse_args()

    if not 0 <= args.threshold <= 2:
        parser.error(
            "Cosine distance threshold must be between 0 and 2."
        )

    return args


def main():
    """Run the reproducible analysis pipeline."""

    args = parse_args()

    print("PJM Network Upgrade Analysis")
    print("=" * 50)

    print(f"Embedding model: {EMBEDDING_MODEL}")
    print(f"Embedding dimensions: {EMBEDDING_DIMS}")
    print(f"Distance threshold: {args.threshold:.2f}")
    print(f"Sensitivity thresholds: {DISTANCE_THRESHOLDS}")
    print(f"Output directory: {args.output_dir}")

    print("\nUpgrade categories:")

    for category, sentences in UPGRADE_CATEGORIES.items():

        print(
            f"  {CATEGORY_LABELS.get(category, category)}: "
            f"{len(sentences)} query sentences"
        )

    print("\nAnalysis framework initialized.")


if __name__ == "__main__":
    main()
