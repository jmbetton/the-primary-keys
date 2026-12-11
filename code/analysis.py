"""Reproducible analysis of PJM network upgrades and project outcomes.

GitHub Issue #9: Analysis + Charts.

Run from the repository root:
    python code/analysis.py
"""

import argparse
from pathlib import Path

import altair as alt
import pandas as pd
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
    reinforcement_status,
)


# Repository paths
REPO_ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS_DIR = REPO_ROOT / "artifacts"


# Exploratory cosine distance thresholds.
# Final thresholds require manual passage validation.
DEFAULT_DISTANCE_THRESHOLD = 0.29

DISTANCE_THRESHOLDS = (
    0.260,
    0.265,
    0.270,
    0.275,
    0.280,
    0.285,
    0.290,
    0.295,
    0.300,
    0.305,
    0.310,
    0.315,
    0.320,
)


CATEGORY_LABELS = {
    "any_upgrade": "Any Upgrade",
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


    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Display configuration without connecting to the database.",
    )

    parser.add_argument(
        "--logit",
        action="store_true",
        help="Include optional logistic regression.",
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

    query = """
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
                (
                    SELECT MIN(c.embedding <=> q.embedding)
                    FROM unnest(
                        %(embeddings)s::text[]::vector[]
                    ) AS q(embedding)
                ) AS distance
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
        "embeddings": [
            str([float(value) for value in vector])
            for vector in query_embeddings
        ],
    }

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




def add_any_upgrade(scores):
    """Add one combined upgrade score per project."""

    base = scores[
        scores["category"].isin(UPGRADE_CATEGORIES)
    ].copy()

    if base.duplicated(["queue_id", "category"]).any():
        raise ValueError("Duplicate project-category scores.")

    metadata_columns = [
        "queue_id",
        "project_name",
        "q_status",
        "type_clean",
        "mw_1",
        "q_year",
        "rule_based_status",
        "rule_report_count",
    ]

    metadata_columns = [
        column for column in metadata_columns
        if column in base.columns
    ]

    metadata = base[
        metadata_columns
    ].drop_duplicates("queue_id")

    combined = (
        base.groupby("queue_id", as_index=False)
        .agg(
            distance=("distance", "min"),
            scored_categories=("distance", "count"),
        )
    )

    combined = metadata.merge(
        combined,
        on="queue_id",
        validate="one_to_one"
    )

    combined["category"] = "any_upgrade"
    combined["category_label"] = "Any Upgrade"
    combined["similarity"] = 1 - combined["distance"]

    return pd.concat(
        [base, combined],
        ignore_index=True
    )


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
    """Compare withdrawal rates among tagged and untagged projects."""

    comparisons = []

    for (category, threshold), subset in summary.groupby(
        ["category", "threshold"],
        observed=True
    ):

        counts = subset.set_index("outcome")

        def get_count(outcome, column):
            if outcome not in counts.index:
                return 0
            return int(counts.loc[outcome, column])

        withdrawn_scored = get_count(
            "Withdrawn", "scored_projects"
        )

        operational_scored = get_count(
            "Operational", "scored_projects"
        )

        withdrawn_tagged = get_count(
            "Withdrawn", "tagged_projects"
        )

        operational_tagged = get_count(
            "Operational", "tagged_projects"
        )

        withdrawn_untagged = (
            withdrawn_scored - withdrawn_tagged
        )

        operational_untagged = (
            operational_scored - operational_tagged
        )

        tagged_total = (
            withdrawn_tagged + operational_tagged
        )

        untagged_total = (
            withdrawn_untagged + operational_untagged
        )

        tagged_rate = (
            withdrawn_tagged / tagged_total
            if tagged_total > 0 else np.nan
        )

        untagged_rate = (
            withdrawn_untagged / untagged_total
            if untagged_total > 0 else np.nan
        )

        comparisons.append({
            "category": category,
            "threshold": threshold,
            "withdrawn_tagged": withdrawn_tagged,
            "operational_tagged": operational_tagged,
            "withdrawn_untagged": withdrawn_untagged,
            "operational_untagged": operational_untagged,
            "tagged_total": tagged_total,
            "untagged_total": untagged_total,
            "tagged_withdrawal_pct": tagged_rate * 100,
            "untagged_withdrawal_pct": untagged_rate * 100,
            "difference_pp": (
                tagged_rate - untagged_rate
            ) * 100,
        })

    return pd.DataFrame(comparisons)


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



def create_charts(
    overall,
    sensitivity,
    subgroups,
    output_dir,
    validation=None,
):
    """Generate charts addressing the withdrawal research question."""

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Chart 1: Withdrawal rates.
    comparison = compare_outcomes(overall)

    comparison["category_label"] = (
        comparison["category"].map(CATEGORY_LABELS)
    )

    chart_data = comparison.melt(
        id_vars=[
            "category",
            "category_label",
            "tagged_total",
            "untagged_total",
        ],
        value_vars=[
            "tagged_withdrawal_pct",
            "untagged_withdrawal_pct",
        ],
        var_name="classification",
        value_name="withdrawal_pct",
    )

    chart_data["classification"] = (
        chart_data["classification"].map({
            "tagged_withdrawal_pct": "Tagged",
            "untagged_withdrawal_pct": "Untagged",
        })
    )

    chart_data["group_projects"] = np.where(
        chart_data["classification"].eq("Tagged"),
        chart_data["tagged_total"],
        chart_data["untagged_total"],
    )

    fig1 = (
        alt.Chart(
            chart_data,
            title="Withdrawal Rates by Upgrade Classification",
        )
        .mark_bar()
        .encode(
            x=alt.X(
                "category_label:N",
                title="Upgrade Category",
                sort=list(CATEGORY_LABELS.values()),
            ),
            y=alt.Y(
                "withdrawal_pct:Q",
                title="Withdrawal Rate (%)",
                scale=alt.Scale(domain=[0, 100]),
            ),
            color=alt.Color(
                "classification:N",
                title="Embedding Classification",
                scale=alt.Scale(
                    domain=["Tagged", "Untagged"],
                    range=["#D97706", "#2563EB"],
                ),
            ),
            xOffset="classification:N",
            tooltip=[
                alt.Tooltip("category_label:N", title="Upgrade Category"),
                alt.Tooltip("classification:N", title="Embedding Classification"),
                alt.Tooltip("withdrawal_pct:Q", title="Withdrawal Rate (%)"),
                alt.Tooltip("group_projects:Q", title="Projects in Group"),
            ],
        )
    )

    fig1.save(
        str(output_dir / "withdrawal_rates.html")
    )

    # Chart 2: Sensitivity of withdrawal rate differences.
    sensitivity_comparison = compare_outcomes(sensitivity)

    sensitivity_comparison["category_label"] = (
        sensitivity_comparison["category"].map(CATEGORY_LABELS)
    )

    sensitivity_comparison = (
        sensitivity_comparison.sort_values("threshold")
    )

    difference_lines = (
        alt.Chart(sensitivity_comparison)
        .mark_line(point=True)
        .encode(
            x=alt.X(
                "threshold:Q",
                title="Cosine Distance Threshold",
                scale=alt.Scale(zero=False),
            ),
            y=alt.Y(
                "difference_pp:Q",
                title="Withdrawal Rate Difference (pp)",
            ),
            color=alt.Color("category_label:N", title="Upgrade Category"),
            tooltip=[
                alt.Tooltip("category_label:N", title="Upgrade Category"),
                alt.Tooltip("threshold:Q", title="Cosine Distance Threshold"),
                alt.Tooltip(
                    "difference_pp:Q",
                    title="Withdrawal Rate Difference (pp)",
                ),
                "tagged_withdrawal_pct:Q",
                "untagged_withdrawal_pct:Q",
                "tagged_total:Q",
                "untagged_total:Q",
            ],
        )
    )

    zero_line = (
        alt.Chart(pd.DataFrame({"y": [0]}))
        .mark_rule(color="gray", strokeDash=[6, 4])
        .encode(y="y:Q")
    )

    selected = pd.DataFrame({
        "threshold": [float(overall["threshold"].iloc[0])],
        "label": ["Selected threshold"],
    })

    selected_line = (
        alt.Chart(selected)
        .mark_rule(strokeDash=[2, 2])
        .encode(x="threshold:Q")
    )

    selected_label = (
        alt.Chart(selected)
        .mark_text(align="left", dx=4, dy=-4, baseline="bottom")
        .encode(
            x="threshold:Q",
            y=alt.value(0),
            text="label:N",
        )
    )

    fig2 = (
        difference_lines
        + zero_line
        + selected_line
        + selected_label
    ).properties(
        title="Withdrawal Rate Differences Across Distance Thresholds",
    )

    fig2.save(
        str(output_dir / "threshold_sensitivity.html")
    )

    # Chart 3: Rule-based reinforcement validation.
    if validation is not None and not validation.empty:

        validation = validation.copy()

        validation["category_label"] = (
            validation["category"].map(CATEGORY_LABELS)
        )

        validation = validation.sort_values("threshold")

        fig3 = (
            alt.Chart(validation)
            .mark_line(point=True)
            .encode(
                x=alt.X(
                    "threshold:Q",
                    title="Cosine Distance Threshold",
                    scale=alt.Scale(zero=False),
                ),
                y=alt.Y(
                    "tagged_pct:Q",
                    title="Tagged Projects (%)",
                    scale=alt.Scale(domain=[0, 100]),
                ),
                color=alt.Color(
                    "rule_based_status:N",
                    title="Rule-Based Status",
                    scale=alt.Scale(
                        domain=["Upgrades", "No upgrades", "Unclear"],
                        range=["#16A34A", "#D97706", "#64748B"],
                    ),
                ),
                tooltip=[
                    alt.Tooltip("rule_based_status:N", title="Rule-Based Status"),
                    alt.Tooltip("threshold:Q", title="Cosine Distance Threshold"),
                    alt.Tooltip("tagged_pct:Q", title="Tagged Projects (%)"),
                    "total_projects:Q",
                    "scored_projects:Q",
                    "tagged_projects:Q",
                    "unscored_projects:Q",
                ],
            )
            .properties(width=320, height=220)
            .facet(
                facet=alt.Facet("category_label:N", title="Upgrade Category"),
                columns=2,
            )
            .properties(
                title="Embedding Tags vs. Rule-Based Reinforcement Findings",
            )
        )

        fig3.save(
            str(output_dir / "rule_based_validation.html")
        )

    print("Generated updated analysis charts.")


def get_report_projects(conn):
    """Retrieve all projects with at least one processed report."""

    query = """
        SELECT
            p.q_id AS queue_id,
            p.project_name,
            p.q_status,
            p.type_clean,
            p.mw_1,
            p.q_year
        FROM projects AS p
        WHERE EXISTS (
            SELECT 1
            FROM documents AS d
            WHERE d.queue_id = p.q_id
                AND d.status = 'processed'
        )
        ORDER BY p.q_id;
    """

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query)
        rows = cursor.fetchall()

    return pd.DataFrame(rows)


def complete_project_population(projects, scores):
    """Retain all report projects, including unscored projects."""

    if projects.empty:
        raise ValueError("No projects with processed reports found.")

    categories = pd.DataFrame({
        "category": list(UPGRADE_CATEGORIES)
    })

    population = projects.merge(
        categories,
        how="cross"
    )

    score_columns = [
        "queue_id",
        "category",
        "document_id",
        "file_name",
        "source_url",
        "chunk_id",
        "section_heading",
        "chunk_text",
        "distance",
        "similarity",
    ]

    scores = scores.reindex(columns=score_columns)

    completed = population.merge(
        scores,
        on=["queue_id", "category"],
        how="left",
        validate="one_to_one"
    )

    completed["distance"] = pd.to_numeric(
        completed["distance"],
        errors="coerce"
    )

    completed["category_label"] = (
        completed["category"].map(CATEGORY_LABELS)
    )

    return completed



def export_artifacts(
    scores,
    threshold,
    output_dir,
    include_logit=False
):
    """Generate reproducible analysis tables and charts."""

    import json

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    scores = add_any_upgrade(scores)

    tagged = classify_outcomes(
        tag_projects(scores, threshold)
    )

    overall = summarize_outcomes(scores, threshold)

    comparison = compare_outcomes(overall)

    sensitivity = sensitivity_analysis(
        scores,
        selected_threshold=threshold
    )

    subgroup_summary = summarize_subgroups(
        scores,
        threshold
    )

    subgroup_comparison = compare_subgroups(
        subgroup_summary
    )

    tables = {
        "project_scores.csv": tagged,
        "outcome_summary.csv": overall,
        "outcome_comparison.csv": comparison,
        "threshold_sensitivity.csv": sensitivity,
        "subgroup_summary.csv": subgroup_summary,
        "subgroup_comparison.csv": subgroup_comparison,
    }

    if "rule_based_status" in scores.columns:
        tables["rule_based_validation.csv"] = validate_thresholds(
            scores,
            selected_threshold=threshold
        )

    tables["withdrawal_sensitivity.csv"] = (
        compare_outcomes(sensitivity)
    )

    if include_logit:
        tables["logistic_regression.csv"] = (
            run_logistic_regression(scores, threshold)
        )

    for filename, frame in tables.items():
        frame.to_csv(
            output_dir / filename,
            index=False
        )

        print(f"Saved {filename}: {len(frame):,} rows")

    create_charts(
        overall,
        sensitivity,
        subgroup_comparison,
        output_dir,
        validation=tables.get("rule_based_validation.csv"),
    )

    metadata = {
        "embedding_model": EMBEDDING_MODEL,
        "embedding_dimensions": EMBEDDING_DIMS,
        "query_task": QUERY_TASK,
        "selected_threshold": threshold,
        "sensitivity_thresholds": sorted(
            set(DISTANCE_THRESHOLDS) | {threshold}
        ),
        "minimum_search_words": MIN_SEARCH_WORDS,
        "reinforcement_heading_pattern": (
            REINFORCEMENT_HEADING_PATTERN
        ),
        "category_queries": UPGRADE_CATEGORIES,
        "classification_rule": "distance < threshold",
        "prevalence_denominator": "determinate classifications",
        "primary_outcome": "withdrawal among withdrawn and operational projects",
        "primary_comparison": "tagged versus untagged withdrawal rates",
        "any_upgrade_definition": "tagged in at least one upgrade category",
        "threshold_status": "provisional",
        "rule_based_validation": "general reinforcement status, not category-specific ground truth",
        "unique_projects": int(
            scores["queue_id"].nunique()
        ),
        "project_category_rows": len(scores),
        "scored_rows": int(
            scores["distance"].notna().sum()
        ),
        "unscored_rows": int(
            scores["distance"].isna().sum()
        ),
        "raw_status_values": sorted(
            scores["q_status"].dropna().astype(str).unique()
        ),
        "logistic_regression_requested": include_logit,
    }

    with open(
        output_dir / "analysis_metadata.json",
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(metadata, file, indent=4)

    print("Saved analysis_metadata.json")
    print(f"Analysis artifacts saved to {output_dir}")



def classify_rule_based_reports(reports):
    """Aggregate rule-based reinforcement findings by project."""

    records = []

    for report in reports:
        status = reinforcement_status(
            report["queue_id"],
            report["full_text"] or ""
        )

        caused = status.get("caused")
        share = status.get("share")

        if caused is True or share is True:
            classification = "Upgrades"
        elif caused is False and share is False:
            classification = "No upgrades"
        else:
            classification = "Unclear"

        records.append({
            "queue_id": report["queue_id"],
            "report_rule_status": classification,
        })

    if not records:
        return pd.DataFrame(columns=[
            "queue_id",
            "rule_based_status",
            "rule_report_count",
        ])

    reports_df = pd.DataFrame(records)

    def aggregate_status(values):
        if values.eq("Upgrades").any():
            return "Upgrades"

        if values.eq("No upgrades").all():
            return "No upgrades"

        return "Unclear"

    return (
        reports_df.groupby("queue_id", as_index=False)
        .agg(
            rule_based_status=(
                "report_rule_status",
                aggregate_status
            ),
            rule_report_count=(
                "report_rule_status",
                "size"
            ),
        )
    )


def get_rule_based_classifications(conn):
    """Read processed reports and classify reinforcement requirements."""

    query = """
        SELECT
            queue_id,
            document_id,
            full_text
        FROM documents
        WHERE status = 'processed'
        ORDER BY queue_id, document_id;
    """

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query)
        reports = cursor.fetchall()

    return classify_rule_based_reports(reports)



def validate_thresholds(scores, selected_threshold=None):
    """Compare embedding tags with rule-based reinforcement findings."""

    thresholds = set(DISTANCE_THRESHOLDS)

    if selected_threshold is not None:
        thresholds.add(selected_threshold)

    results = []

    for threshold in sorted(thresholds):
        tagged = tag_projects(scores, threshold)

        summary = (
            tagged.groupby(
                ["category", "rule_based_status"],
                observed=True
            )
            .agg(
                total_projects=("queue_id", "nunique"),
                scored_projects=("tagged", "count"),
                tagged_projects=("tagged", "sum"),
                median_distance=("distance", "median"),
            )
            .reset_index()
        )

        summary["unscored_projects"] = (
            summary["total_projects"]
            - summary["scored_projects"]
        )

        summary["tagged_pct"] = (
            100 * summary["tagged_projects"]
            / summary["scored_projects"].replace(0, np.nan)
        )

        summary["threshold"] = threshold

        results.append(summary)

    return pd.concat(results, ignore_index=True)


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


    if args.dry_run:
        print("\nDry run completed. No database connection made.")
        return

    print("\nConnecting to Cloud SQL...")

    with get_connection() as conn:

        projects = get_report_projects(conn)

        print(
            f"Projects with processed reports: "
            f"{len(projects):,}"
        )

        scores = score_all_categories(conn)

        scores = complete_project_population(
            projects,
            scores
        )


        print("Classifying reinforcement sections...")
        rules = get_rule_based_classifications(conn)

    scores = scores.merge(
        rules,
        on="queue_id",
        how="left",
        validate="many_to_one"
    )

    scores["rule_based_status"] = (
        scores["rule_based_status"].fillna("Unclear")
    )

    scores["rule_report_count"] = (
        scores["rule_report_count"].fillna(0).astype(int)
    )

    export_artifacts(
        scores,
        args.threshold,
        args.output_dir,
        include_logit=args.logit
    )

    print("\nAnalysis completed successfully.")



if __name__ == "__main__":
    main()
