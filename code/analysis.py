"""Reproducible analysis of PJM network upgrades and project outcomes.

GitHub Issue #9: Analysis + Charts.

The findings come from the rule-based reader (upgrade_queries.reinforcement_status),
which reads each report's System Reinforcements section, "None" included. It is the
same reader behind the dashboard's Network Upgrade Findings. Per project, an answer
is True if any report says True, None if any is unclear, otherwise False. The
embedding tags (cosine distance below a threshold) are a sensitivity check: vector
search cannot tell "no upgrades are required" from "upgrades are required", and the
tags move with the threshold.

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


# Groups of projects in the findings, by what the rule-based reader found.
# A project can be in more than one group.
FINDING_GROUPS = {
    "share": "Pays a share of an upgrade an earlier project caused",
    "any_upgrade": "Lists any upgrade (caused or share)",
    "caused": "Caused an upgrade itself",
    "all": "All projects with a report",
    "no_upgrades": "No upgrades at all",
}

FINISHED_OUTCOMES = ["Withdrawn", "Operational"]

SIZE_BANDS = ["0-50 MW", "50-100 MW", "100-250 MW", "250-500 MW", "500+ MW"]

# Subgroup comparisons need at least this many finished projects on each side.
MIN_SUBGROUP_PROJECTS = 20


def parse_args():
    """Parse and return the command-line options (threshold, output dir, flags)."""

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
        parser.error("Cosine distance threshold must be between 0 and 2.")

    return args


def score_category(conn, category, query_embeddings):
    """Return each project's closest reinforcement chunk to a category's query
    embeddings, as dict rows with distance and similarity."""

    if category not in UPGRADE_CATEGORIES:
        raise ValueError(f"Unknown category: {category}")

    if not query_embeddings:
        raise ValueError("Category embeddings cannot be empty.")

    if any(len(vector) != EMBEDDING_DIMS for vector in query_embeddings):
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
            str([float(value) for value in vector]) for vector in query_embeddings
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
    """Embed each category's query sentences and score all projects; return a
    DataFrame of project-category scores."""

    all_results = []

    for category, sentences in UPGRADE_CATEGORIES.items():

        label = CATEGORY_LABELS.get(category, category)

        print(f"Scoring category: {label}")

        query_embeddings = embed_texts(sentences, task=QUERY_TASK)

        results = score_category(conn, category, query_embeddings)

        all_results.extend(results)

        print(f"  Projects scored: {len(results):,}")

    scores = pd.DataFrame(all_results)

    if scores.empty:
        print("Warning: No eligible project scores found.")
        return scores

    scores["category_label"] = scores["category"].map(CATEGORY_LABELS)

    scores = scores.sort_values(["category", "distance", "queue_id"]).reset_index(
        drop=True
    )

    print(f"Total project-category scores: {len(scores):,}")
    print(f"Unique projects scored: {scores['queue_id'].nunique():,}")

    return scores


def add_any_upgrade(scores):
    """Return the scores plus one "any_upgrade" row per project, using its smallest
    distance across categories."""

    base = scores[scores["category"].isin(UPGRADE_CATEGORIES)].copy()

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

    metadata_columns = [column for column in metadata_columns if column in base.columns]

    metadata = base[metadata_columns].drop_duplicates("queue_id")

    combined = base.groupby("queue_id", as_index=False).agg(
        distance=("distance", "min"),
        scored_categories=("distance", "count"),
    )

    combined = metadata.merge(combined, on="queue_id", validate="one_to_one")

    combined["category"] = "any_upgrade"
    combined["category_label"] = "Any Upgrade"
    combined["similarity"] = 1 - combined["distance"]

    return pd.concat([base, combined], ignore_index=True)


def tag_projects(scores, threshold=DEFAULT_DISTANCE_THRESHOLD):
    """Return a copy of scores with tagged = distance < threshold (NA if unscored)."""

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
    """Return a copy with q_status mapped to a standard "outcome" label."""

    results = scores.copy()

    status = results["q_status"].astype("string").str.strip().str.lower()

    status_mapping = {
        "withdrawn": "Withdrawn",
        "operational": "Operational",
        "in service": "Operational",
        "active": "Active",
        "suspended": "Suspended",
    }

    results["outcome"] = status.map(status_mapping).fillna("Other / Unknown")

    return results


def summarize_outcomes(scores, threshold=DEFAULT_DISTANCE_THRESHOLD):
    """Tag projects at a distance threshold; return scored and tagged counts and the
    tagged rate per category and outcome."""

    tagged = classify_outcomes(tag_projects(scores, threshold))

    summary = (
        tagged.groupby(["category", "outcome"], observed=True)
        .agg(
            total_projects=("queue_id", "nunique"),
            scored_projects=("distance", "count"),
            tagged_projects=("tagged", "sum"),
        )
        .reset_index()
    )

    summary["unscored_projects"] = (
        summary["total_projects"] - summary["scored_projects"]
    )

    summary["tagged_rate"] = summary["tagged_projects"] / summary[
        "scored_projects"
    ].replace(0, np.nan)

    summary["tagged_pct"] = summary["tagged_rate"] * 100

    summary["threshold"] = threshold

    return summary


def compare_outcomes(summary):
    """Return withdrawal rates of tagged vs. untagged finished projects, one row per
    category and threshold of an outcome summary."""

    comparisons = []

    for (category, threshold), subset in summary.groupby(
        ["category", "threshold"], observed=True
    ):

        counts = subset.set_index("outcome")

        def get_count(outcome, column):
            """Return the count in column for an outcome, or 0 if it is absent."""
            if outcome not in counts.index:
                return 0
            return int(counts.loc[outcome, column])

        withdrawn_scored = get_count("Withdrawn", "scored_projects")

        operational_scored = get_count("Operational", "scored_projects")

        withdrawn_tagged = get_count("Withdrawn", "tagged_projects")

        operational_tagged = get_count("Operational", "tagged_projects")

        withdrawn_untagged = withdrawn_scored - withdrawn_tagged

        operational_untagged = operational_scored - operational_tagged

        tagged_total = withdrawn_tagged + operational_tagged

        untagged_total = withdrawn_untagged + operational_untagged

        tagged_rate = withdrawn_tagged / tagged_total if tagged_total > 0 else np.nan

        untagged_rate = (
            withdrawn_untagged / untagged_total if untagged_total > 0 else np.nan
        )

        comparisons.append(
            {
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
                "difference_pp": (tagged_rate - untagged_rate) * 100,
            }
        )

    return pd.DataFrame(comparisons)


def sensitivity_analysis(scores, selected_threshold=None):
    """Return outcome summaries for each sensitivity threshold plus the selected one."""

    thresholds = set(DISTANCE_THRESHOLDS)

    if selected_threshold is not None:
        thresholds.add(selected_threshold)

    summaries = [
        summarize_outcomes(scores, threshold) for threshold in sorted(thresholds)
    ]

    return pd.concat(summaries, ignore_index=True)


def prepare_subgroups(scores):
    """Return a copy with fuel_type, size_band, and queue_cohort columns added."""

    results = scores.copy()

    results["fuel_type"] = (
        results["type_clean"]
        .astype("string")
        .str.strip()
        .replace("", pd.NA)
        .fillna("Unknown")
    )

    mw = pd.to_numeric(results["mw_1"], errors="coerce")

    results["size_band"] = (
        pd.cut(
            mw.where(mw >= 0),
            bins=[0, 50, 100, 250, 500, np.inf],
            labels=SIZE_BANDS,
            include_lowest=True,
        )
        .astype("string")
        .fillna("Unknown")
    )

    year = pd.to_numeric(results["q_year"], errors="coerce")

    results["queue_cohort"] = (
        pd.cut(
            year,
            bins=[-np.inf, 2009, 2014, 2019, 2024, np.inf],
            labels=[
                "Before 2010",
                "2010-2014",
                "2015-2019",
                "2020-2024",
                "2025 onward",
            ],
        )
        .astype("string")
        .fillna("Unknown")
    )

    return results


def summarize_subgroups(scores, threshold=DEFAULT_DISTANCE_THRESHOLD):
    """Return outcome summaries within each fuel type, size band, and queue cohort."""

    prepared = prepare_subgroups(scores)
    summaries = []

    subgroup_columns = [
        "fuel_type",
        "size_band",
        "queue_cohort",
    ]

    for column in subgroup_columns:

        for group, subset in prepared.groupby(column, observed=True):

            summary = summarize_outcomes(subset, threshold)

            summary["subgroup_type"] = column
            summary["subgroup"] = group

            summaries.append(summary)

    return pd.concat(summaries, ignore_index=True)


def compare_subgroups(summary):
    """Return tagged vs. untagged withdrawal rates within each subgroup."""

    comparisons = []

    for (group_type, group), subset in summary.groupby(
        ["subgroup_type", "subgroup"], observed=True
    ):

        comparison = compare_outcomes(subset)

        comparison["subgroup_type"] = group_type
        comparison["subgroup"] = group

        comparisons.append(comparison)

    return pd.concat(comparisons, ignore_index=True)


def run_logistic_regression(scores, threshold=DEFAULT_DISTANCE_THRESHOLD):
    """Regress withdrawal on each category's embedding tag with size, fuel and year
    controls; return one row of estimates per category."""

    import statsmodels.formula.api as smf

    results = prepare_subgroups(scores)

    results = classify_outcomes(tag_projects(results, threshold))

    results = results[results["outcome"].isin(["Withdrawn", "Operational"])].copy()

    results["withdrawn"] = (results["outcome"] == "Withdrawn").astype(int)

    estimates = []

    for category, subset in results.groupby("category", observed=True):

        subset = subset.dropna(subset=["tagged", "mw_1", "q_year"]).copy()

        subset["mw"] = pd.to_numeric(subset["mw_1"], errors="coerce")

        subset["year"] = pd.to_numeric(subset["q_year"], errors="coerce")

        subset = subset.dropna(subset=["mw", "year"])

        subset = subset[(subset["mw"] >= 0) & (subset["fuel_type"] != "Unknown")].copy()

        subset["tagged"] = subset["tagged"].astype(int)

        subset["log_mw"] = np.log1p(subset["mw"])

        if subset["withdrawn"].nunique() < 2 or subset["tagged"].nunique() < 2:
            print(f"Skipping {category}: insufficient variation.")
            continue

        try:
            model = smf.logit(
                formula=("withdrawn ~ tagged + log_mw " "+ C(fuel_type) + year"),
                data=subset,
            ).fit(disp=False, maxiter=200)

            if not model.mle_retvals.get("converged", False):
                print(f"Skipping {category}: model did not converge.")
                continue

            confidence = model.conf_int().loc["tagged"]

            estimates.append(
                {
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
                }
            )

        except Exception as error:
            print(f"Regression failed for {category}: {error}")

    return pd.DataFrame(estimates)


def create_charts(
    overall,
    sensitivity,
    subgroups,
    output_dir,
    validation=None,
    findings_summary=None,
    findings_comparison=None,
):
    """Save the findings charts and the embedding-tag sensitivity charts as HTML
    files in output_dir."""

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if findings_summary is not None:
        create_findings_charts(findings_summary, findings_comparison, output_dir)

    # Chart 1: Withdrawal rates by embedding tag (sensitivity check).
    comparison = compare_outcomes(overall)

    comparison["category_label"] = comparison["category"].map(CATEGORY_LABELS)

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

    chart_data["classification"] = chart_data["classification"].map(
        {
            "tagged_withdrawal_pct": "Tagged",
            "untagged_withdrawal_pct": "Untagged",
        }
    )

    chart_data["group_projects"] = np.where(
        chart_data["classification"].eq("Tagged"),
        chart_data["tagged_total"],
        chart_data["untagged_total"],
    )

    fig1 = (
        alt.Chart(
            chart_data,
            title="Sensitivity Check: Withdrawal Rates by Embedding Tag",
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

    fig1.save(str(output_dir / "withdrawal_rates.html"))

    # Chart 2: Sensitivity of withdrawal rate differences.
    sensitivity_comparison = compare_outcomes(sensitivity)

    sensitivity_comparison["category_label"] = sensitivity_comparison["category"].map(
        CATEGORY_LABELS
    )

    sensitivity_comparison = sensitivity_comparison.sort_values("threshold")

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

    selected = pd.DataFrame(
        {
            "threshold": [float(overall["threshold"].iloc[0])],
            "label": ["Selected threshold"],
        }
    )

    selected_line = (
        alt.Chart(selected).mark_rule(strokeDash=[2, 2]).encode(x="threshold:Q")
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

    fig2 = (difference_lines + zero_line + selected_line + selected_label).properties(
        title="Withdrawal Rate Differences Across Distance Thresholds",
    )

    fig2.save(str(output_dir / "threshold_sensitivity.html"))

    # Chart 3: Rule-based reinforcement validation.
    if validation is not None and not validation.empty:

        validation = validation.copy()

        validation["category_label"] = validation["category"].map(CATEGORY_LABELS)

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

        fig3.save(str(output_dir / "rule_based_validation.html"))

    print("Generated updated analysis charts.")


def create_findings_charts(findings_summary, findings_comparison, output_dir):
    """Save the rule-based findings charts (overall and by subgroup) to output_dir."""

    # Findings chart 1: withdrawal rate by what the report says.
    summary = findings_summary.copy()

    summary["label"] = (
        summary["withdrawal_pct"].round().astype(int).astype(str)
        + "% of "
        + summary["finished_projects"].map("{:,}".format)
    )

    bars = (
        alt.Chart(
            summary,
            title=alt.Title(
                "Withdrawal Rate by What the Study Report Says",
                subtitle="Finished projects (withdrawn or operational)",
            ),
        )
        .mark_bar(color="#2563EB")
        .encode(
            y=alt.Y(
                "group_label:N",
                title=None,
                sort=list(FINDING_GROUPS.values()),
                axis=alt.Axis(labelLimit=400),
            ),
            x=alt.X(
                "withdrawal_pct:Q",
                title="Withdrawal Rate (%)",
                scale=alt.Scale(domain=[0, 100]),
            ),
            tooltip=[
                alt.Tooltip("group_label:N", title="Group"),
                alt.Tooltip("finished_projects:Q", title="Finished projects"),
                alt.Tooltip("withdrawn:Q", title="Withdrawn"),
                alt.Tooltip(
                    "withdrawal_pct:Q", title="Withdrawal Rate (%)", format=".1f"
                ),
            ],
        )
    )

    labels = bars.mark_text(align="left", dx=4).encode(text="label:N")

    (bars + labels).properties(width=420).save(
        str(output_dir / "findings_withdrawal_rates.html")
    )

    # Findings chart 2: upgrade vs. no-upgrade within subgroups.
    subgroup_titles = {
        "fuel_type": "Fuel Type",
        "size_band": "Project Size",
        "queue_cohort": "Queue Period",
    }

    comparison = findings_comparison[
        findings_comparison["subgroup_type"].isin(subgroup_titles)
        & findings_comparison["enough_projects"]
    ].copy()

    comparison["subgroup_title"] = comparison["subgroup_type"].map(subgroup_titles)

    chart_data = comparison.melt(
        id_vars=[
            "subgroup_title",
            "subgroup",
            "upgrades_finished",
            "no_upgrades_finished",
            "difference_pp",
        ],
        value_vars=["upgrades_withdrawal_pct", "no_upgrades_withdrawal_pct"],
        var_name="report_says",
        value_name="withdrawal_pct",
    )

    chart_data["report_says"] = chart_data["report_says"].map(
        {
            "upgrades_withdrawal_pct": "Lists an upgrade",
            "no_upgrades_withdrawal_pct": "No upgrades",
        }
    )

    chart_data["finished_projects"] = np.where(
        chart_data["report_says"].eq("Lists an upgrade"),
        chart_data["upgrades_finished"],
        chart_data["no_upgrades_finished"],
    )

    fig = (
        alt.Chart(chart_data)
        .mark_bar()
        .encode(
            x=alt.X(
                "subgroup:N",
                title=None,
                sort=SIZE_BANDS,
                axis=alt.Axis(labelAngle=-30),
            ),
            y=alt.Y(
                "withdrawal_pct:Q",
                title="Withdrawal Rate (%)",
                scale=alt.Scale(domain=[0, 100]),
            ),
            color=alt.Color(
                "report_says:N",
                title="Report",
                scale=alt.Scale(
                    domain=["Lists an upgrade", "No upgrades"],
                    range=["#D97706", "#2563EB"],
                ),
            ),
            xOffset="report_says:N",
            tooltip=[
                alt.Tooltip("subgroup:N", title="Group"),
                alt.Tooltip("report_says:N", title="Report"),
                alt.Tooltip(
                    "withdrawal_pct:Q", title="Withdrawal Rate (%)", format=".1f"
                ),
                alt.Tooltip("finished_projects:Q", title="Finished projects"),
                alt.Tooltip("difference_pp:Q", title="Gap (pp)", format=".1f"),
            ],
        )
        .properties(width=alt.Step(20), height=220)
        .facet(
            column=alt.Column(
                "subgroup_title:N",
                title=None,
                sort=list(subgroup_titles.values()),
            )
        )
        .resolve_scale(x="independent")
        .properties(
            title=alt.Title(
                "Withdrawal Rate Within Subgroups",
                subtitle=(
                    "Finished projects; groups with fewer than "
                    f"{MIN_SUBGROUP_PROJECTS} projects on either side are left out"
                ),
            )
        )
    )

    fig.save(str(output_dir / "findings_by_subgroup.html"))


def get_report_projects(conn):
    """Return a DataFrame of projects with at least one processed report."""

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
    """Return one row per report project and category, with its score if it has one."""

    if projects.empty:
        raise ValueError("No projects with processed reports found.")

    categories = pd.DataFrame({"category": list(UPGRADE_CATEGORIES)})

    population = projects.merge(categories, how="cross")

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
        scores, on=["queue_id", "category"], how="left", validate="one_to_one"
    )

    completed["distance"] = pd.to_numeric(completed["distance"], errors="coerce")

    completed["category_label"] = completed["category"].map(CATEGORY_LABELS)

    return completed


def export_artifacts(scores, findings, threshold, output_dir, include_logit=False):
    """Build the findings and sensitivity tables and charts; save the CSVs, charts
    and analysis_metadata.json to output_dir."""

    import json

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    findings_summary = summarize_findings(findings)

    findings_comparison = compare_findings_by_subgroup(findings)

    scores = add_any_upgrade(scores)

    tagged = classify_outcomes(tag_projects(scores, threshold))

    overall = summarize_outcomes(scores, threshold)

    comparison = compare_outcomes(overall)

    sensitivity = sensitivity_analysis(scores, selected_threshold=threshold)

    subgroup_summary = summarize_subgroups(scores, threshold)

    subgroup_comparison = compare_subgroups(subgroup_summary)

    tables = {
        "findings_projects.csv": findings,
        "findings_summary.csv": findings_summary,
        "findings_comparison.csv": findings_comparison,
        "project_scores.csv": tagged,
        "outcome_summary.csv": overall,
        "outcome_comparison.csv": comparison,
        "threshold_sensitivity.csv": sensitivity,
        "subgroup_summary.csv": subgroup_summary,
        "subgroup_comparison.csv": subgroup_comparison,
    }

    if "rule_based_status" in scores.columns:
        tables["rule_based_validation.csv"] = validate_thresholds(
            scores, selected_threshold=threshold
        )

    tables["withdrawal_sensitivity.csv"] = compare_outcomes(sensitivity)

    if include_logit:
        tables["findings_regression.csv"] = run_findings_regression(findings)
        tables["logistic_regression.csv"] = run_logistic_regression(scores, threshold)

    for filename, frame in tables.items():
        frame.to_csv(output_dir / filename, index=False)

        print(f"Saved {filename}: {len(frame):,} rows")

    create_charts(
        overall,
        sensitivity,
        subgroup_comparison,
        output_dir,
        validation=tables.get("rule_based_validation.csv"),
        findings_summary=findings_summary,
        findings_comparison=findings_comparison,
    )

    metadata = {
        "embedding_model": EMBEDDING_MODEL,
        "embedding_dimensions": EMBEDDING_DIMS,
        "query_task": QUERY_TASK,
        "selected_threshold": threshold,
        "sensitivity_thresholds": sorted(set(DISTANCE_THRESHOLDS) | {threshold}),
        "minimum_search_words": MIN_SEARCH_WORDS,
        "reinforcement_heading_pattern": (REINFORCEMENT_HEADING_PATTERN),
        "category_queries": UPGRADE_CATEGORIES,
        "classification_rule": "distance < threshold",
        "prevalence_denominator": "determinate classifications",
        "primary_outcome": "withdrawal among withdrawn and operational projects",
        "primary_comparison": (
            "withdrawal rates of projects whose report lists any upgrade versus"
            " projects whose report says there are none (rule-based reader)"
        ),
        "embedding_tags": "sensitivity check against the rule-based reader",
        "any_upgrade_definition": "tagged in at least one upgrade category",
        "threshold_status": "provisional",
        "rule_based_validation": "general reinforcement status, not category-specific ground truth",
        "unique_projects": int(scores["queue_id"].nunique()),
        "project_category_rows": len(scores),
        "scored_rows": int(scores["distance"].notna().sum()),
        "unscored_rows": int(scores["distance"].isna().sum()),
        "raw_status_values": sorted(scores["q_status"].dropna().astype(str).unique()),
        "logistic_regression_requested": include_logit,
    }

    with open(output_dir / "analysis_metadata.json", "w", encoding="utf-8") as file:
        json.dump(metadata, file, indent=4)

    print("Saved analysis_metadata.json")
    print(f"Analysis artifacts saved to {output_dir}")


def combine_report_findings(values):
    """Combine one project's per-report answers into True, False, or None."""

    if True in values:
        return True

    if not values or None in values:
        return None

    return False


def classify_rule_based_reports(reports):
    """Read each report with the rule-based reader; return one row per project with
    rule_caused, rule_share, rule_based_status and rule_report_count."""

    projects = {}

    for report in reports:
        status = reinforcement_status(report["queue_id"], report["full_text"] or "")

        project = projects.setdefault(
            report["queue_id"],
            {"caused": [], "share": []},
        )

        project["caused"].append(status.get("caused"))
        project["share"].append(status.get("share"))

    records = []

    for queue_id, project in projects.items():
        caused = combine_report_findings(project["caused"])
        share = combine_report_findings(project["share"])

        if caused is True or share is True:
            classification = "Upgrades"
        elif caused is False and share is False:
            classification = "No upgrades"
        else:
            classification = "Unclear"

        records.append(
            {
                "queue_id": queue_id,
                "rule_caused": caused,
                "rule_share": share,
                "rule_based_status": classification,
                "rule_report_count": len(project["caused"]),
            }
        )

    return pd.DataFrame(
        records,
        columns=[
            "queue_id",
            "rule_caused",
            "rule_share",
            "rule_based_status",
            "rule_report_count",
        ],
    )


def get_rule_based_classifications(conn):
    """Fetch processed report texts; return their per-project rule-based findings."""

    query = """
        SELECT
            queue_id,
            document_id,
            full_text
        FROM documents
        WHERE status = 'processed'
            AND full_text IS NOT NULL
        ORDER BY queue_id, document_id;
    """

    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query)
        reports = cursor.fetchall()

    return classify_rule_based_reports(reports)


def prepare_findings(projects, rules):
    """Return one row per report project with its outcome, rule-based answers and
    subgroup columns."""

    findings = projects.merge(rules, on="queue_id", how="left", validate="one_to_one")

    findings["rule_based_status"] = findings["rule_based_status"].fillna("Unclear")

    findings["rule_report_count"] = findings["rule_report_count"].fillna(0).astype(int)

    for column in ["rule_caused", "rule_share"]:
        findings[column] = findings[column].astype("boolean")

    return prepare_subgroups(classify_outcomes(findings))


def in_finding_group(findings, group):
    """Return a True/False mask of the projects in one FINDING_GROUPS group."""

    if group == "share":
        return findings["rule_share"].fillna(False).astype(bool)

    if group == "caused":
        return findings["rule_caused"].fillna(False).astype(bool)

    if group == "any_upgrade":
        return findings["rule_based_status"].eq("Upgrades")

    if group == "no_upgrades":
        return findings["rule_based_status"].eq("No upgrades")

    return pd.Series(True, index=findings.index)


def summarize_findings(findings):
    """Return the withdrawal rate of finished projects in each FINDING_GROUPS group."""

    finished = findings[findings["outcome"].isin(FINISHED_OUTCOMES)]

    rows = []

    for group, label in FINDING_GROUPS.items():
        subset = finished[in_finding_group(finished, group)]

        total = len(subset)
        withdrawn = int(subset["outcome"].eq("Withdrawn").sum())

        rows.append(
            {
                "group": group,
                "group_label": label,
                "finished_projects": total,
                "withdrawn": withdrawn,
                "operational": total - withdrawn,
                "withdrawal_pct": 100 * withdrawn / total if total else np.nan,
            }
        )

    return pd.DataFrame(rows)


def two_proportion_test(withdrawn_a, total_a, withdrawn_b, total_b):
    """Return the gap in withdrawal rates (points) and its pooled-error z statistic."""

    if total_a == 0 or total_b == 0:
        return np.nan, np.nan

    rate_a = withdrawn_a / total_a
    rate_b = withdrawn_b / total_b

    pooled = (withdrawn_a + withdrawn_b) / (total_a + total_b)

    standard_error = np.sqrt(pooled * (1 - pooled) * (1 / total_a + 1 / total_b))

    if standard_error == 0:
        return (rate_a - rate_b) * 100, np.nan

    return (rate_a - rate_b) * 100, (rate_a - rate_b) / standard_error


def compare_upgrade_groups(finished):
    """Return withdrawal counts, rates, gap and z for finished projects whose report
    lists an upgrade vs. says none."""

    upgrades = finished[in_finding_group(finished, "any_upgrade")]
    no_upgrades = finished[in_finding_group(finished, "no_upgrades")]

    upgrades_total = len(upgrades)
    upgrades_withdrawn = int(upgrades["outcome"].eq("Withdrawn").sum())

    none_total = len(no_upgrades)
    none_withdrawn = int(no_upgrades["outcome"].eq("Withdrawn").sum())

    difference_pp, z_statistic = two_proportion_test(
        upgrades_withdrawn, upgrades_total, none_withdrawn, none_total
    )

    return {
        "upgrades_finished": upgrades_total,
        "upgrades_withdrawn": upgrades_withdrawn,
        "upgrades_withdrawal_pct": (
            100 * upgrades_withdrawn / upgrades_total if upgrades_total else np.nan
        ),
        "no_upgrades_finished": none_total,
        "no_upgrades_withdrawn": none_withdrawn,
        "no_upgrades_withdrawal_pct": (
            100 * none_withdrawn / none_total if none_total else np.nan
        ),
        "difference_pp": difference_pp,
        "z_statistic": z_statistic,
    }


def compare_findings_by_subgroup(findings):
    """Return the upgrade vs. no-upgrade comparison overall and per subgroup, with
    enough_projects flagging groups with enough on both sides."""

    finished = findings[findings["outcome"].isin(FINISHED_OUTCOMES)]

    rows = [
        {
            "subgroup_type": "all",
            "subgroup": "All projects",
            **compare_upgrade_groups(finished),
        }
    ]

    for column in ["fuel_type", "size_band", "queue_cohort"]:
        for group, subset in finished.groupby(column, observed=True):
            rows.append(
                {
                    "subgroup_type": column,
                    "subgroup": group,
                    **compare_upgrade_groups(subset),
                }
            )

    comparison = pd.DataFrame(rows)

    comparison["enough_projects"] = comparison["upgrades_finished"].ge(
        MIN_SUBGROUP_PROJECTS
    ) & comparison["no_upgrades_finished"].ge(MIN_SUBGROUP_PROJECTS)

    return comparison


def run_findings_regression(findings):
    """Regress withdrawal on the report listing an upgrade with size, fuel and year
    controls; return a one-row table of estimates."""

    import statsmodels.formula.api as smf

    data = findings[
        findings["outcome"].isin(FINISHED_OUTCOMES)
        & findings["rule_based_status"].isin(["Upgrades", "No upgrades"])
    ].copy()

    data["withdrawn"] = data["outcome"].eq("Withdrawn").astype(int)
    data["upgrade"] = data["rule_based_status"].eq("Upgrades").astype(int)
    data["mw"] = pd.to_numeric(data["mw_1"], errors="coerce")
    data["year"] = pd.to_numeric(data["q_year"], errors="coerce")

    data = data.dropna(subset=["mw", "year"])
    data = data[(data["mw"] >= 0) & (data["fuel_type"] != "Unknown")].copy()
    data["log_mw"] = np.log1p(data["mw"])

    # Fuel types with few projects (Offshore Wind: 16, all withdrawn) have no
    # finite estimate, so the model cannot converge. Pool them into "Other".
    fuel_counts = data["fuel_type"].value_counts()
    small_fuels = fuel_counts[fuel_counts < MIN_SUBGROUP_PROJECTS].index
    data["fuel_type"] = data["fuel_type"].where(
        ~data["fuel_type"].isin(small_fuels), "Other"
    )

    model = smf.logit(
        formula="withdrawn ~ upgrade + log_mw + C(fuel_type) + year",
        data=data,
    ).fit(disp=False, maxiter=200)

    confidence = model.conf_int().loc["upgrade"]

    return pd.DataFrame(
        [
            {
                "observations": int(model.nobs),
                "converged": bool(model.mle_retvals.get("converged", False)),
                "coefficient": model.params["upgrade"],
                "standard_error": model.bse["upgrade"],
                "odds_ratio": np.exp(model.params["upgrade"]),
                "ci_lower": np.exp(confidence.iloc[0]),
                "ci_upper": np.exp(confidence.iloc[1]),
                "p_value": model.pvalues["upgrade"],
                "pseudo_r_squared": model.prsquared,
            }
        ]
    )


def validate_thresholds(scores, selected_threshold=None):
    """Return tag rates by category and rule-based status at each threshold."""

    thresholds = set(DISTANCE_THRESHOLDS)

    if selected_threshold is not None:
        thresholds.add(selected_threshold)

    results = []

    for threshold in sorted(thresholds):
        tagged = tag_projects(scores, threshold)

        summary = (
            tagged.groupby(["category", "rule_based_status"], observed=True)
            .agg(
                total_projects=("queue_id", "nunique"),
                scored_projects=("tagged", "count"),
                tagged_projects=("tagged", "sum"),
                median_distance=("distance", "median"),
            )
            .reset_index()
        )

        summary["unscored_projects"] = (
            summary["total_projects"] - summary["scored_projects"]
        )

        summary["tagged_pct"] = (
            100
            * summary["tagged_projects"]
            / summary["scored_projects"].replace(0, np.nan)
        )

        summary["threshold"] = threshold

        results.append(summary)

    return pd.concat(results, ignore_index=True)


def print_findings(findings):
    """Print the headline findings table and the upgrade vs. no-upgrade gap."""

    summary = summarize_findings(findings)

    print("\nFindings (finished projects, rule-based reader):")

    for row in summary.itertuples():
        print(
            f"  {row.group_label}: {row.withdrawn:,} of "
            f"{row.finished_projects:,} withdrew ({row.withdrawal_pct:.0f}%)"
        )

    finished = findings[findings["outcome"].isin(FINISHED_OUTCOMES)]

    gap = compare_upgrade_groups(finished)

    print(
        f"  Gap, any upgrade vs. none: {gap['difference_pp']:.1f} points"
        f" (z = {gap['z_statistic']:.1f})\n"
    )


def main():
    """Run the analysis: query the database, print findings, and save artifacts."""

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

        print(f"Projects with processed reports: " f"{len(projects):,}")

        scores = score_all_categories(conn)

        scores = complete_project_population(projects, scores)

        print("Classifying reinforcement sections...")
        rules = get_rule_based_classifications(conn)

    findings = prepare_findings(projects, rules)

    print_findings(findings)

    scores = scores.merge(
        rules[["queue_id", "rule_based_status", "rule_report_count"]],
        on="queue_id",
        how="left",
        validate="many_to_one",
    )

    scores["rule_based_status"] = scores["rule_based_status"].fillna("Unclear")

    scores["rule_report_count"] = scores["rule_report_count"].fillna(0).astype(int)

    export_artifacts(
        scores,
        findings,
        args.threshold,
        args.output_dir,
        include_logit=args.logit,
    )

    print("\nAnalysis completed successfully.")


if __name__ == "__main__":
    main()
