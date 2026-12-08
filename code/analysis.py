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



def score_category(conn, category, query_embeddings):
    """Return each project's best reinforcement chunk for a category."""

    if category not in UPGRADE_CATEGORIES:
        raise ValueError(f"Unknown category: {category}")

    if not query_embeddings:
        raise ValueError("Category embeddings cannot be empty.")

    if any(
        len(vector) != EMBEDDING_DIMS
        for vector in query_embeddings
    ):
        raise ValueError("Unexpected embedding dimensions.")

    distance_terms = [
        f"c.embedding <=> %(embedding_{i})s::vector"
        for i in range(len(query_embeddings))
    ]

    distance_expression = (
        "LEAST(" + ", ".join(distance_terms) + ")"
    )

    query = f"""
        WITH scored_chunks AS MATERIALIZED (
            SELECT
                d.queue_id,
                d.document_id,
                d.file_name,
                d.source_url,
                p.project_name,
                p.q_status,
                p.type_clean,
                p.mw_1,
                p.q_year,
                c.chunk_id,
                c.section_heading,
                c.chunk_text,
                {distance_expression} AS distance
            FROM chunks AS c
            JOIN documents AS d
                ON c.document_id = d.document_id
            JOIN projects AS p
                ON d.queue_id = p.q_id
            WHERE NOT c.is_boilerplate
                AND c.word_count >= %(min_words)s
                AND c.embedding IS NOT NULL
                AND c.embedding_model = %(model)s
                AND d.status = 'processed'
                AND c.section_heading ILIKE %(heading)s
        ),
        best_projects AS (
            SELECT DISTINCT ON (queue_id)
                *
            FROM scored_chunks
            WHERE distance BETWEEN 0 AND 2
            ORDER BY
                queue_id,
                distance ASC,
                document_id,
                chunk_id
        )
        SELECT
            best_projects.*,
            1 - distance AS similarity
        FROM best_projects
        ORDER BY distance ASC, queue_id;
    """

    parameters = {
        "min_words": MIN_SEARCH_WORDS,
        "model": EMBEDDING_MODEL,
        "heading": REINFORCEMENT_HEADING_PATTERN,
    }

    for i, vector in enumerate(query_embeddings):
        parameters[f"embedding_{i}"] = str(
            [float(value) for value in vector]
        )

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        results = cursor.fetchall()

    for result in results:
        result["category"] = category
        result["distance"] = float(result["distance"])
        result["similarity"] = float(result["similarity"])

    return results



def score_all_categories(conn):
    """Score all upgrade categories across eligible PJM projects."""

    all_results = []

    for category, sentences in UPGRADE_CATEGORIES.items():

        label = CATEGORY_LABELS.get(category, category)

        print(f"Scoring category: {label}")

        query_embeddings = embed_texts(
            sentences,
            task=QUERY_TASK
        )

        results = score_category(
            conn,
            category,
            query_embeddings
        )

        all_results.extend(results)

        print(f"  Projects scored: {len(results):,}")

    scores = pd.DataFrame(all_results)

    if scores.empty:
        print("Warning: No eligible project scores found.")
        return scores

    scores["category_label"] = scores["category"].map(
        CATEGORY_LABELS
    )

    scores = scores.sort_values(
        ["category", "distance", "queue_id"]
    ).reset_index(drop=True)

    print(f"Total project-category scores: {len(scores):,}")
    print(f"Unique projects scored: {scores['queue_id'].nunique():,}")

    return scores



def tag_projects(scores, threshold=DEFAULT_DISTANCE_THRESHOLD):
    """Tag project-category matches below the distance threshold."""

    if not 0 <= threshold <= 2:
        raise ValueError("Threshold must be between 0 and 2.")

    tagged = scores.copy()

    tagged["threshold"] = threshold

    tagged["tagged"] = (
        tagged["distance"]
        .lt(threshold)
        .where(tagged["distance"].notna())
        .astype("boolean")
    )

    return tagged


def classify_outcomes(scores):
    """Standardize project outcome labels."""

    results = scores.copy()

    status = (
        results["q_status"]
        .astype("string")
        .str.strip()
        .str.lower()
    )

    status_mapping = {
        "withdrawn": "Withdrawn",
        "operational": "Operational",
        "in service": "Operational",
        "active": "Active",
        "suspended": "Suspended",
    }

    results["outcome"] = (
        status.map(status_mapping).fillna("Other / Unknown")
    )

    return results


def summarize_outcomes(scores, threshold=DEFAULT_DISTANCE_THRESHOLD):
    """Calculate category prevalence by project outcome."""

    tagged = classify_outcomes(
        tag_projects(scores, threshold)
    )

    summary = (
        tagged.groupby(
            ["category", "outcome"],
            observed=True
        )
        .agg(
            total_projects=("queue_id", "nunique"),
            scored_projects=("distance", "count"),
            tagged_projects=("tagged", "sum"),
        )
        .reset_index()
    )

    summary["unscored_projects"] = (
        summary["total_projects"]
        - summary["scored_projects"]
    )

    summary["tagged_rate"] = (
        summary["tagged_projects"]
        / summary["scored_projects"].replace(0, np.nan)
    )

    summary["tagged_pct"] = (
        summary["tagged_rate"] * 100
    )

    summary["threshold"] = threshold

    return summary


def compare_outcomes(summary):
    """Compare withdrawn and operational category prevalence."""

    comparison = summary[
        summary["outcome"].isin(
            ["Withdrawn", "Operational"]
        )
    ].copy()

    rates = comparison.pivot(
        index=["category", "threshold"],
        columns="outcome",
        values="tagged_pct"
    ).reset_index()

    rates = rates.reindex(
        columns=[
            "category",
            "threshold",
            "Withdrawn",
            "Operational"
        ]
    )

    rates = rates.rename(columns={
        "Withdrawn": "withdrawn_pct",
        "Operational": "operational_pct",
    })

    rates["difference_pp"] = (
        rates["withdrawn_pct"]
        - rates["operational_pct"]
    )

    return rates


def sensitivity_analysis(scores, selected_threshold=None):
    """Compare outcome prevalence across distance thresholds."""

    thresholds = set(DISTANCE_THRESHOLDS)

    if selected_threshold is not None:
        thresholds.add(selected_threshold)

    summaries = [
        summarize_outcomes(scores, threshold)
        for threshold in sorted(thresholds)
    ]

    return pd.concat(
        summaries,
        ignore_index=True
    )



def prepare_subgroups(scores):
    """Create fuel, project size, and queue cohort groups."""

    results = scores.copy()

    results["fuel_type"] = (
        results["type_clean"]
        .astype("string")
        .str.strip()
        .replace("", pd.NA)
        .fillna("Unknown")
    )

    mw = pd.to_numeric(
        results["mw_1"],
        errors="coerce"
    )

    results["size_band"] = pd.cut(
        mw.where(mw >= 0),
        bins=[0, 50, 100, 250, 500, np.inf],
        labels=[
            "0-50 MW",
            "50-100 MW",
            "100-250 MW",
            "250-500 MW",
            "500+ MW",
        ],
        include_lowest=True
    ).astype("string").fillna("Unknown")

    year = pd.to_numeric(
        results["q_year"],
        errors="coerce"
    )

    results["queue_cohort"] = pd.cut(
        year,
        bins=[-np.inf, 2009, 2014, 2019, 2024, np.inf],
        labels=[
            "Before 2010",
            "2010-2014",
            "2015-2019",
            "2020-2024",
            "2025 onward",
        ]
    ).astype("string").fillna("Unknown")

    return results


def summarize_subgroups(
    scores,
    threshold=DEFAULT_DISTANCE_THRESHOLD
):
    """Calculate upgrade prevalence within project subgroups."""

    prepared = prepare_subgroups(scores)
    summaries = []

    subgroup_columns = [
        "fuel_type",
        "size_band",
        "queue_cohort",
    ]

    for column in subgroup_columns:

        for group, subset in prepared.groupby(
            column,
            observed=True
        ):

            summary = summarize_outcomes(
                subset,
                threshold
            )

            summary["subgroup_type"] = column
            summary["subgroup"] = group

            summaries.append(summary)

    return pd.concat(
        summaries,
        ignore_index=True
    )


def compare_subgroups(summary):
    """Compare withdrawn and operational projects within groups."""

    comparisons = []

    for (group_type, group), subset in summary.groupby(
        ["subgroup_type", "subgroup"],
        observed=True
    ):

        comparison = compare_outcomes(subset)

        comparison["subgroup_type"] = group_type
        comparison["subgroup"] = group

        comparisons.append(comparison)

    return pd.concat(
        comparisons,
        ignore_index=True
    )


def run_logistic_regression(
    scores,
    threshold=DEFAULT_DISTANCE_THRESHOLD
):
    """Estimate withdrawal associations for each upgrade category."""

    import statsmodels.formula.api as smf

    results = prepare_subgroups(scores)

    results = classify_outcomes(
        tag_projects(results, threshold)
    )

    results = results[
        results["outcome"].isin(
            ["Withdrawn", "Operational"]
        )
    ].copy()

    results["withdrawn"] = (
        results["outcome"] == "Withdrawn"
    ).astype(int)

    estimates = []

    for category, subset in results.groupby(
        "category",
        observed=True
    ):

        subset = subset.dropna(
            subset=["tagged", "mw_1", "q_year"]
        ).copy()

        subset["mw"] = pd.to_numeric(
            subset["mw_1"],
            errors="coerce"
        )

        subset["year"] = pd.to_numeric(
            subset["q_year"],
            errors="coerce"
        )

        subset = subset.dropna(
            subset=["mw", "year"]
        )

        subset = subset[
            (subset["mw"] >= 0)
            & (subset["fuel_type"] != "Unknown")
        ].copy()

        subset["tagged"] = subset["tagged"].astype(int)

        subset["log_mw"] = np.log1p(subset["mw"])

        if (
            subset["withdrawn"].nunique() < 2
            or subset["tagged"].nunique() < 2
        ):
            print(f"Skipping {category}: insufficient variation.")
            continue

        try:
            model = smf.logit(
                formula=(
                    "withdrawn ~ tagged + log_mw "
                    "+ C(fuel_type) + year"
                ),
                data=subset
            ).fit(disp=False, maxiter=200)

            if not model.mle_retvals.get("converged", False):
                print(f"Skipping {category}: model did not converge.")
                continue

            confidence = model.conf_int().loc["tagged"]

            estimates.append({
                "category": category,
                "threshold": threshold,
                "observations": int(model.nobs),
                "coefficient": model.params["tagged"],
                "standard_error": model.bse["tagged"],
                "odds_ratio": np.exp(model.params["tagged"]),
                "p_value": model.pvalues["tagged"],
                "ci_lower": np.exp(confidence.iloc[0]),
                "ci_upper": np.exp(confidence.iloc[1]),
                "pseudo_r_squared": model.prsquared,
            })

        except Exception as error:
            print(f"Regression failed for {category}: {error}")

    return pd.DataFrame(estimates)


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
