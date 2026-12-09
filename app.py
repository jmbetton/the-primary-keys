import html
import sys
from pathlib import Path

import streamlit as st

# Allow imports from the code folder.
sys.path.insert(
    0, str(Path(__file__).resolve().parent / "code")
)

from db import get_connection
from search_queries import (
    exact_project_lookup,
    semantic_search,
    get_report_details,
    get_filter_options
)
from embed_chunks import embed_query, embed_texts, QUERY_TASK
from similar_reports import get_similar_reports

st.set_page_config(
    page_title="PJM Report Explorer",
    layout="wide"
)

st.title("PJM Interconnection Report Explorer")

st.sidebar.header("Project Filters")


@st.cache_data(ttl=300, show_spinner=False)
def load_filter_options():
    with get_connection() as conn:
        return get_filter_options(conn)


try:
    filter_options = load_filter_options()

except Exception:
    filter_options = {
        "fuel_types": [],
        "statuses": [],
        "queue_ids": []
    }
    st.sidebar.warning("Database filter options unavailable.")


def reset_filters():
    st.session_state["fuel_filter"] = []
    st.session_state["status_filter"] = []
    st.session_state["queue_filter"] = []
    st.session_state.pop("search_results", None)


st.sidebar.button(
    "Reset Filters",
    on_click=reset_filters
)

selected_fuels = st.sidebar.multiselect(
    "Fuel Type",
    filter_options["fuel_types"],
    key="fuel_filter"
)

selected_statuses = st.sidebar.multiselect(
    "Project Status",
    filter_options["statuses"],
    key="status_filter"
)

selected_queues = st.sidebar.multiselect(
    "Queue ID",
    filter_options["queue_ids"],
    key="queue_filter"
)

active_filters = {
    "fuel_types": selected_fuels,
    "statuses": selected_statuses,
    "queue_ids": selected_queues
}

st.sidebar.caption(
    "Filters apply when you run a search."
)

# Cache query embeddings.
@st.cache_data(show_spinner=False)
def cached_query_embedding(query):
    return embed_query(query)


# Report review popup.
@st.dialog("Report Review", width="large")
def show_report(result):

    try:
        with get_connection() as conn:
            report = get_report_details(
                conn, result["document_id"]
            )

    except Exception as error:
        st.error(f"Unable to retrieve report: {error}")
        return

    if not report:
        st.warning("Report not found.")
        return

    st.subheader(
        report["project_name"] or "Unnamed Project"
    )

    st.write("Queue ID:", report["queue_id"])
    st.write("Substation:", report["poi_name"])
    st.write("Fuel Type:", report["type_clean"])
    st.write("Status:", report["q_status"])
    st.write("State:", report["state"])
    st.write("County:", report["county"])
    st.write("Capacity (MW):", report["mw_1"])
    st.write("Developer:", report["developer"])

    if report["source_url"]:
        st.link_button(
            "Open Original PJM Report",
            report["source_url"]
        )

    st.divider()
    st.subheader("Full Report")

    full_text = report["full_text"] or "Report text unavailable."

    char_start = result.get("char_start")
    char_end = result.get("char_end")

    if (
        char_start is not None
        and char_end is not None
        and 0 <= char_start < char_end <= len(full_text)
    ):
        before = html.escape(full_text[:char_start])
        matched = html.escape(full_text[char_start:char_end])
        after = html.escape(full_text[char_end:])

        highlighted_text = (
            before
            + '<mark style="background-color: #fff176; color: black;">'
            + matched
            + "</mark>"
            + after
        )

        st.markdown(
            '<div style="white-space: pre-wrap; '
            'overflow-wrap: anywhere;">'
            + highlighted_text
            + "</div>",
            unsafe_allow_html=True
        )

    else:
        st.text(full_text)

    st.divider()
    st.subheader("Similar Reports")

    try:
        with st.spinner("Finding similar reports..."):
            with get_connection() as conn:
                similar_reports = get_similar_reports(
                    conn,
                    report["document_id"],
                    limit=5,
                    neighbors=20
                )

                if not similar_reports:
                    st.info("No similar reports found.")

                for index, similar in enumerate(
                    similar_reports, start=1
                ):
                    details = get_report_details(
                        conn, similar["document_id"]
                    )

                    if not details:
                        continue

                    with st.container(border=True):
                        st.markdown(
                            f"**{index}. {details['queue_id']} — "
                            f"{details['project_name'] or 'Unnamed project'}**"
                        )

                        st.write(
                            "Substation:", details["poi_name"]
                        )

                        st.write(
                            f"Similarity score: "
                            f"{similar['similarity_score']:.3f}"
                        )

                        st.write(
                            f"Matching coverage: "
                            f"{similar['coverage']:.1%}"
                        )

                        st.write(
                            "Matched chunks:",
                            similar["matched_chunks"]
                        )

                        if details["source_url"]:
                            st.link_button(
                                "Open PJM Report",
                                details["source_url"]
                            )

    except Exception as error:
        st.error(f"Unable to retrieve similar reports: {error}")


# Semantic search interface.
st.subheader("Semantic Report Search")

query = st.text_input("Search reports")

if st.button("Search Reports"):
    if not query.strip():
        st.warning("Please enter a search query.")
    else:
        try:
            with st.spinner("Searching reports..."):
                query_embedding = cached_query_embedding(
                    query.strip()
                )

                with get_connection() as conn:
                    results = semantic_search(
                        conn, query_embedding, **active_filters
                    )

                st.session_state["search_results"] = results

        except Exception as error:
            st.session_state.pop("search_results", None)
            st.error(f"Semantic search failed: {error}")

# Exact project lookup interface.
st.subheader("Exact Project Lookup")

lookup = st.text_input(
    "Queue ID, Substation, or Project Name"
)

if st.button("Find Project"):

    if not lookup.strip():
        st.warning("Please enter a search term.")

    else:
        try:
            with st.spinner("Searching projects..."):

                with get_connection() as conn:
                    results = exact_project_lookup(
                        conn, lookup, **active_filters
                    )

                st.session_state["search_results"] = results

        except Exception as error:
            st.session_state["search_results"] = []
            st.error(f"Search failed: {error}")

st.divider()
st.subheader("Search Results")

results = st.session_state.get("search_results", [])

if results:

    st.write(f"Found {len(results)} matching reports.")

    for result in results:

        with st.container(border=True):

            if st.button(
                f"{result['queue_id']} — "
                f"{result['project_name'] or 'Unnamed project'}",
                type="tertiary",
                key=f"report_{result['document_id']}"
            ):
                show_report(result)

            st.write("Substation:", result["poi_name"])
            st.write("Fuel Type:", result["type_clean"])
            st.write("Status:", result["q_status"])
            st.write("Capacity (MW):", result["mw_1"])

            if "similarity" in result:
                st.write(
                    f"Cosine similarity: {result['similarity']:.3f}"
                )

            if result.get("chunk_text"):
                st.markdown("**Best Matching Passage**")
                st.write(result["chunk_text"])

            if result["source_url"]:
                st.link_button(
                    "Original PJM Report",
                    result["source_url"]
                )

elif "search_results" in st.session_state:
    st.info("No matching reports found.")


# Network reinforcement findings.
from search_queries import get_reinforcement_findings


@st.cache_data(ttl=300, show_spinner=False)
def load_reinforcement_findings(filters):
    with get_connection() as conn:
        return get_reinforcement_findings(
            conn, **filters
        )


st.divider()
st.header("Network Upgrade Findings")

st.caption(
    "Analyze network reinforcement requirements "
    "across projects using the selected filters."
)

if st.button("Generate Findings"):
    try:
        with st.spinner("Analyzing report findings..."):
            findings = load_reinforcement_findings(
                active_filters
            )

        st.session_state["reinforcement_findings"] = findings

    except Exception as error:
        st.session_state.pop(
            "reinforcement_findings", None
        )
        st.error(f"Unable to generate findings: {error}")


findings = st.session_state.get(
    "reinforcement_findings", []
)

if findings:
    import pandas as pd

    st.metric("Total Projects Analyzed", len(findings))

    chart_columns = st.columns(2)

    for column, key, title in [
        (
            chart_columns[0],
            "caused",
            "Projects Causing Network Upgrades"
        ),
        (
            chart_columns[1],
            "share",
            "Projects Sharing Upgrade Costs"
        )
    ]:
        counts = {
            "Yes": sum(
                item[key] is True for item in findings
            ),
            "No": sum(
                item[key] is False for item in findings
            ),
            "Unclear": sum(
                item[key] is None for item in findings
            )
        }

        chart_data = pd.DataFrame(
            list(counts.items()),
            columns=["Classification", "Projects"]
        ).set_index("Classification")

        with column:
            st.subheader(title)
            import altair as alt

            chart = alt.Chart(
                chart_data.reset_index()
            ).mark_bar().encode(
                x=alt.X(
                    "Classification:N",
                    sort=["Yes", "No", "Unclear"],
                    axis=alt.Axis(labelAngle=0)
                ),
                y=alt.Y("Projects:Q"),
                tooltip=["Classification", "Projects"]
            )

            st.altair_chart(
                chart,
                use_container_width=True
            )

    st.caption(
        "Unclear findings require additional manual review."
    )

elif "reinforcement_findings" in st.session_state:
    st.info("No projects matched the selected filters.")


# Network upgrade category search.
from upgrade_queries import UPGRADE_CATEGORIES
from search_queries import search_upgrade_category


@st.cache_data(show_spinner=False)
def cached_category_embeddings(sentences):
    return embed_texts(list(sentences), task=QUERY_TASK)



CATEGORY_LABELS = {
    "line_rebuild": "Transmission Line Rebuild",
    "transformer_substation": "Transformer / Substation",
    "breaker": "Circuit Breakers",
    "terminal_equipment": "Terminal Equipment"
}


st.divider()
st.header("Network Upgrade Category Search")

st.caption(
    "Explore relevant passages from network "
    "reinforcement sections by upgrade category."
)

selected_category = st.selectbox(
    "Select Upgrade Category",
    options=list(UPGRADE_CATEGORIES.keys()),
    format_func=lambda category: CATEGORY_LABELS[category]
)

category_limit = st.slider(
    "Maximum Matching Projects",
    min_value=5,
    max_value=50,
    value=20,
    step=5
)

minimum_similarity = st.slider(
    "Minimum Cosine Similarity",
    min_value=0.0,
    max_value=1.0,
    value=0.0,
    step=0.01,
    format="%.2f"
)

st.caption(
    "The similarity cutoff filters retrieved results "
    "without running another database search."
)

if st.button("Search Upgrade Category"):
    try:
        with st.spinner("Searching reinforcement sections..."):

            category_embeddings = cached_category_embeddings(
                tuple(UPGRADE_CATEGORIES[selected_category])
            )

            with get_connection() as conn:
                category_results = search_upgrade_category(
                    conn,
                    category_embeddings,
                    limit=category_limit,
                    **active_filters
                )

            st.session_state["category_results"] = category_results
            st.session_state["searched_category"] = selected_category

    except Exception as error:
        st.session_state.pop("category_results", None)
        st.error(f"Upgrade category search failed: {error}")


raw_category_results = st.session_state.get(
    "category_results", []
)

category_results = [
    result
    for result in raw_category_results
    if float(result["similarity"]) >= minimum_similarity
]

if raw_category_results:
    cutoff_col1, cutoff_col2, cutoff_col3 = st.columns(3)

    cutoff_col1.metric(
        "Total Retrieved",
        len(raw_category_results)
    )

    cutoff_col2.metric(
        "Meeting Cutoff",
        len(category_results)
    )

    cutoff_col3.metric(
        "Below Cutoff",
        len(raw_category_results) - len(category_results)
    )

    st.caption(
        f"Current similarity cutoff: {minimum_similarity:.2f}. "
        "Counts apply only to retrieved projects, "
        "not the entire database."
    )

if category_results:

    searched_category = st.session_state["searched_category"]

    st.subheader(CATEGORY_LABELS[searched_category])

    flagged_count = sum(
        bool(result.get("review_flags"))
        for result in category_results
    )

    unflagged_count = len(category_results) - flagged_count

    flagged_percentage = (
        flagged_count / len(category_results) * 100
    )

    col1, col2, col3, col4 = st.columns(4)

    col1.metric("Displayed Projects", len(category_results))
    col2.metric("Flagged for Review", flagged_count)
    col3.metric("Unflagged Projects", unflagged_count)
    col4.metric("Flagged Percentage", f"{flagged_percentage:.1f}%")

    st.caption(
        "Flags identify potential false positives. "
        "Unflagged results are not confirmed upgrade requirements."
    )

    import pandas as pd

    category_chart = pd.DataFrame([
        {
            "Queue ID": result["queue_id"],
            "Cosine Similarity": float(result["similarity"])
        }
        for result in category_results
    ])

    st.bar_chart(
        category_chart.set_index("Queue ID")
    )

    st.caption(
        "Similarity scores measure retrieval relevance, "
        "not confirmed upgrade requirements."
    )

    for result in category_results:

        with st.container(border=True):

            if st.button(
                f"{result['queue_id']} — "
                f"{result['project_name'] or 'Unnamed project'}",
                type="tertiary",
                key=f"category_report_{result['document_id']}"
            ):
                show_report(result)

            st.write("Substation:", result["poi_name"])
            st.write("Fuel Type:", result["type_clean"])
            st.write("Status:", result["q_status"])

            st.write(
                f"Cosine similarity: "
                f"{result['similarity']:.3f}"
            )

            review_flags = result.get("review_flags", [])

            flag_labels = {
                "template_note": "Potential generic template language",
                "flowgates_table": "Contains Flowgates Addressed content",
                "no_upgrades_statement": "Contains a no-upgrades statement"
            }

            if review_flags:
                st.warning(
                    "Manual review recommended: "
                    + "; ".join(
                        flag_labels.get(flag, flag)
                        for flag in review_flags
                    )
                )

            st.markdown("**Matching Reinforcement Passage**")
            st.write(result["chunk_text"])

            if result["source_url"]:
                st.link_button(
                    "Original PJM Report",
                    result["source_url"]
                )

elif raw_category_results:
    st.info(
        "No retrieved projects meet the selected similarity cutoff. "
        "Try lowering the minimum similarity."
    )

elif "category_results" in st.session_state:
    st.info("No matching reinforcement passages found.")


# Corpus-wide upgrade research analysis.
from search_queries import (
    score_upgrade_corpus,
    aggregate_project_scores,
    get_corpus_denominators,
    calculate_cutoff_sensitivity
)


@st.cache_data(ttl=600, show_spinner=False)
def load_corpus_analysis(category, sentences, filters):
    """Retrieve corpus scores and research denominators."""

    category_embeddings = cached_category_embeddings(
        tuple(sentences)
    )

    with get_connection() as conn:

        denominators = get_corpus_denominators(
            conn,
            **filters
        )

        report_results = score_upgrade_corpus(
            conn,
            category_embeddings,
            **filters
        )

    project_results = aggregate_project_scores(
        report_results
    )

    return {
        "category": category,
        "denominators": denominators,
        "report_results": report_results,
        "project_results": project_results
    }


st.divider()

st.header("Corpus-Wide Upgrade Analysis")

st.caption(
    "Analyze all eligible network reinforcement reports "
    "and evaluate findings across multiple similarity cutoffs."
)

corpus_category = st.selectbox(
    "Select Research Category",
    options=list(UPGRADE_CATEGORIES.keys()),
    format_func=lambda category: CATEGORY_LABELS.get(
        category, category
    ),
    key="corpus_category"
)

analysis_level = st.radio(
    "Unit of Analysis",
    options=["Report Level", "Project Level"],
    horizontal=True,
    key="corpus_analysis_level"
)

st.caption(
    "Report-level analysis counts individual documents. "
    "Project-level analysis counts unique queue IDs."
)

st.info(
    "Corpus-wide analysis uses exact similarity scoring "
    "rather than a limited nearest-neighbor search. "
    "This operation may take longer."
)

if st.button(
    "Run Corpus-Wide Analysis",
    key="run_corpus_analysis"
):

    try:

        with st.spinner(
            "Scoring eligible reinforcement reports..."
        ):

            corpus_analysis = load_corpus_analysis(
                corpus_category,
                tuple(UPGRADE_CATEGORIES[corpus_category]),
                active_filters
            )

            st.session_state["corpus_analysis"] = corpus_analysis

            st.session_state["corpus_analysis_filters"] = {
                key: list(value)
                for key, value in active_filters.items()
            }

    except Exception as error:

        st.session_state.pop("corpus_analysis", None)
        st.session_state.pop("corpus_analysis_filters", None)

        st.error(f"Corpus-wide analysis failed: {error}")


corpus_analysis = st.session_state.get("corpus_analysis")

if corpus_analysis is not None:

    analyzed_category = corpus_analysis["category"]

    if (
        analyzed_category != corpus_category
        or st.session_state.get("corpus_analysis_filters")
        != active_filters
    ):

        st.warning(
            "The category or project filters have changed. "
            "Run the analysis again to update the findings."
        )

    else:

        st.subheader(
            CATEGORY_LABELS.get(
                analyzed_category,
                analyzed_category
            )
        )

        if analysis_level == "Report Level":

            corpus_results = corpus_analysis["report_results"]

        else:

            corpus_results = corpus_analysis["project_results"]

        st.success(
            f"Analysis complete: "
            f"{len(corpus_results):,} scored observations."
        )


        st.subheader("Research Population")

        denominators = corpus_analysis["denominators"]

        denominator_col1, denominator_col2, \
        denominator_col3, denominator_col4 = st.columns(4)

        denominator_col1.metric(
            "Processed Reports",
            f"{denominators['processed_reports']:,}"
        )

        denominator_col2.metric(
            "Reinforcement Reports",
            f"{denominators['reinforcement_reports']:,}"
        )

        denominator_col3.metric(
            "Eligible Reports",
            f"{denominators['eligible_reports']:,}"
        )

        denominator_col4.metric(
            "Eligible Projects",
            f"{denominators['eligible_projects']:,}"
        )

        reinforcement_count = denominators[
            "reinforcement_reports"
        ]

        eligible_count = denominators["eligible_reports"]

        eligibility_rate = (
            eligible_count / reinforcement_count * 100
            if reinforcement_count else None
        )

        if eligibility_rate is not None:

            st.caption(
                f"{eligibility_rate:.1f}% of reports with "
                "detected reinforcement sections contain "
                "eligible embedded passages."
            )

        excluded_reports = (
            reinforcement_count - eligible_count
        )

        if excluded_reports > 0:

            st.info(
                f"{excluded_reports:,} reinforcement reports "
                "do not contain eligible embedded passages "
                "and are excluded from semantic scoring."
            )

        expected_count = (
            denominators["eligible_reports"]
            if analysis_level == "Report Level"
            else denominators["eligible_projects"]
        )

        actual_count = len(corpus_results)

        if actual_count != expected_count:

            st.warning(
                f"Population discrepancy: "
                f"{expected_count:,} eligible observations "
                f"but {actual_count:,} successfully scored. "
                "Sensitivity calculations will use the "
                "successfully scored population."
            )

        st.caption(
            "Reinforcement sections are identified using "
            "stored chunk headings. Eligibility does not "
            "establish whether an upgrade is required."
        )

        st.subheader("Similarity Score Summary")

        st.caption(
            f"Current unit of analysis: {analysis_level}"
        )

        if corpus_results:

            from statistics import mean, median

            scores = [
                float(result["similarity"])
                for result in corpus_results
            ]

            flagged_observations = sum(
                bool(result.get("review_flags"))
                for result in corpus_results
            )

            unflagged_observations = (
                len(corpus_results) - flagged_observations
            )

            score_col1, score_col2, \
            score_col3, score_col4 = st.columns(4)

            score_col1.metric(
                "Mean Similarity",
                f"{mean(scores):.3f}"
            )

            score_col2.metric(
                "Median Similarity",
                f"{median(scores):.3f}"
            )

            score_col3.metric(
                "Minimum Similarity",
                f"{min(scores):.3f}"
            )

            score_col4.metric(
                "Maximum Similarity",
                f"{max(scores):.3f}"
            )

            review_col1, review_col2, \
            review_col3 = st.columns(3)

            review_col1.metric(
                "Scored Observations",
                f"{len(corpus_results):,}"
            )

            review_col2.metric(
                "Flagged Observations",
                f"{flagged_observations:,}"
            )

            review_col3.metric(
                "Unflagged Observations",
                f"{unflagged_observations:,}"
            )

            if analysis_level == "Project Level":

                st.caption(
                    "Each project is represented by its "
                    "highest-scoring report. Review flags "
                    "refer to that report's selected passage."
                )

            else:

                st.caption(
                    "Each report is represented by its "
                    "highest-scoring reinforcement passage."
                )

        else:

            st.info(
                "No successfully scored observations "
                "are available for this analysis."
            )

        st.divider()

        st.subheader("Cutoff Sensitivity Analysis")

        st.caption(
            "Evaluate how matching counts and rates change "
            "across different cosine similarity thresholds."
        )

        selected_cutoffs = st.multiselect(
            "Select Similarity Cutoffs",
            options=[
                round(i / 100, 2)
                for i in range(0, 101)
            ],
            default=[0.70, 0.75, 0.80, 0.85, 0.90],
            format_func=lambda cutoff: f"{cutoff:.2f}",
            key="corpus_sensitivity_cutoffs"
        )

        if not selected_cutoffs:

            st.warning(
                "Select at least one similarity cutoff."
            )

        elif corpus_results:

            import pandas as pd

            sensitivity_results = (
                calculate_cutoff_sensitivity(
                    corpus_results,
                    cutoffs=selected_cutoffs
                )
            )

            sensitivity_df = pd.DataFrame(
                sensitivity_results
            )

            display_df = sensitivity_df.rename(
                columns={
                    "cutoff": "Cutoff",
                    "total_scored": "Total Scored",
                    "matching_count": "Matches",
                    "below_cutoff": "Below Cutoff",
                    "flagged_count": "Flagged Matches",
                    "unflagged_count": "Unflagged Matches",
                    "matching_rate": "Matching Rate (%)",
                    "unflagged_matching_rate":
                        "Unflagged Matching Rate (%)",
                    "flagged_rate": "Flagged Rate (%)"
                }
            )

            st.dataframe(
                display_df,
                hide_index=True,
                use_container_width=True,
                column_config={
                    "Cutoff": st.column_config.NumberColumn(
                        format="%.2f"
                    ),
                    "Matching Rate (%)":
                        st.column_config.NumberColumn(
                            format="%.2f%%"
                        ),
                    "Unflagged Matching Rate (%)":
                        st.column_config.NumberColumn(
                            format="%.2f%%"
                        ),
                    "Flagged Rate (%)":
                        st.column_config.NumberColumn(
                            format="%.2f%%"
                        )
                }
            )

            st.caption(
                f"Matching rates use all "
                f"{len(corpus_results):,} successfully "
                "scored observations as the denominator. "
                "Flagged rates use matching observations "
                "at each cutoff as the denominator."
            )

            st.caption(
                "These cutoffs are exploratory. "
                "Manual passage review is required "
                "before selecting a final threshold."
            )

        else:

            st.info(
                "No scored observations are available "
                "for cutoff sensitivity analysis."
            )

        if selected_cutoffs and corpus_results:

            st.subheader("Sensitivity Analysis Charts")

            chart_df = sensitivity_df.copy()

            chart_df = chart_df.set_index("cutoff")

            chart_df.index.name = "Similarity Cutoff"

            st.markdown("**Matching Counts by Cutoff**")

            count_chart = chart_df[
                [
                    "matching_count",
                    "flagged_count",
                    "unflagged_count"
                ]
            ].rename(
                columns={
                    "matching_count": "All Matches",
                    "flagged_count": "Flagged Matches",
                    "unflagged_count": "Unflagged Matches"
                }
            )

            st.line_chart(count_chart)

            st.caption(
                "Higher similarity cutoffs cannot increase "
                "the number of matching observations."
            )

            st.markdown("**Matching Rates by Cutoff**")

            rate_chart = chart_df[
                [
                    "matching_rate",
                    "unflagged_matching_rate"
                ]
            ].rename(
                columns={
                    "matching_rate": "All Matches (%)",
                    "unflagged_matching_rate":
                        "Unflagged Matches (%)"
                }
            )

            st.line_chart(rate_chart)

            st.caption(
                "Both matching rates use the successfully "
                "scored population as their denominator."
            )

            st.markdown("**Flagged Rate by Cutoff**")

            flagged_chart = chart_df[
                ["flagged_rate"]
            ].rename(
                columns={
                    "flagged_rate": "Flagged Matches (%)"
                }
            )

            if flagged_chart.notna().any().any():

                st.line_chart(flagged_chart)

            else:

                st.info(
                    "No matching observations are available "
                    "for calculating flagged rates."
                )

            st.caption(
                "Flagged rates measure the proportion of "
                "matching observations requiring review. "
                "They are not confirmed false-positive rates."
            )

        st.divider()

        st.subheader("Export Results for Manual Review")

        st.caption(
            "Download scored passages to evaluate retrieval "
            "quality and identify potential false positives."
        )

        if corpus_results:

            import pandas as pd

            export_cutoff = st.slider(
                "Minimum Similarity for Export",
                min_value=-1.0,
                max_value=1.0,
                value=0.0,
                step=0.01,
                key="corpus_export_cutoff"
            )

            export_scope = st.radio(
                "Review Scope",
                options=[
                    "All Matching Observations",
                    "Flagged Observations Only",
                    "Unflagged Observations Only"
                ],
                key="corpus_export_scope"
            )

            export_results = [
                result
                for result in corpus_results
                if float(result["similarity"]) >= export_cutoff
            ]

            if export_scope == "Flagged Observations Only":

                export_results = [
                    result
                    for result in export_results
                    if result.get("review_flags")
                ]

            elif export_scope == "Unflagged Observations Only":

                export_results = [
                    result
                    for result in export_results
                    if not result.get("review_flags")
                ]

            export_rows = []

            for result in export_results:

                export_rows.append({
                    "category": analyzed_category,
                    "analysis_level": analysis_level,
                    "queue_id": result["queue_id"],
                    "document_id": result["document_id"],
                    "chunk_id": result.get("chunk_id"),
                    "project_name": result.get("project_name"),
                    "fuel_type": result.get("type_clean"),
                    "project_status": result.get("q_status"),
                    "similarity": float(result["similarity"]),
                    "review_flags": "; ".join(
                        result.get("review_flags") or []
                    ),
                    "section_heading": result.get(
                        "section_heading"
                    ),
                    "matching_passage": result.get("chunk_text"),
                    "source_url": result.get("source_url"),
                    "manual_classification": "",
                    "reviewer_notes": ""
                })

            st.metric(
                "Observations Available for Export",
                f"{len(export_rows):,}"
            )

            if export_rows:

                export_df = pd.DataFrame(export_rows)

                export_df = export_df.sort_values(
                    "similarity",
                    ascending=False
                )

                csv_data = export_df.to_csv(
                    index=False
                ).encode("utf-8-sig")

                st.download_button(
                    label="Download Passage Review CSV",
                    data=csv_data,
                    file_name=(
                        f"pjm_{analyzed_category}_"
                        f"{analysis_level.lower().replace(' ', '_')}"
                        f"_review.csv"
                    ),
                    mime="text/csv",
                    key="download_corpus_review"
                )

            else:

                st.info(
                    "No observations meet the selected "
                    "export criteria."
                )

            if selected_cutoffs:

                sensitivity_csv = sensitivity_df.to_csv(
                    index=False
                ).encode("utf-8-sig")

                st.download_button(
                    label="Download Sensitivity Analysis CSV",
                    data=sensitivity_csv,
                    file_name=(
                        f"pjm_{analyzed_category}_"
                        f"{analysis_level.lower().replace(' ', '_')}"
                        f"_sensitivity.csv"
                    ),
                    mime="text/csv",
                    key="download_corpus_sensitivity"
                )

        st.divider()

        st.subheader("Rule-Based Benchmark Comparison")

        benchmark_matches = 393
        benchmark_population = 2200

        benchmark_rate = (
            benchmark_matches / benchmark_population * 100
        )

        benchmark_col1, benchmark_col2, \
        benchmark_col3 = st.columns(3)

        benchmark_col1.metric(
            "Rule-Based Upgrade Reports",
            f"{benchmark_matches:,}"
        )

        benchmark_col2.metric(
            "Approximate Benchmark Population",
            f"{benchmark_population:,}"
        )

        benchmark_col3.metric(
            "Approximate Rule-Based Rate",
            f"{benchmark_rate:.2f}%"
        )

        st.caption(
            "Preliminary benchmark supplied by the research "
            "team. It represents clear upgrades across "
            "reinforcement reports, not a specific category."
        )

        if analysis_level != "Report Level":

            st.info(
                "Switch to Report Level to view the "
                "report-level benchmark context."
            )

        elif any(active_filters.values()):

            st.info(
                "The benchmark represents the broader "
                "research population. Remove project filters "
                "to view the unfiltered comparison context."
            )

        elif selected_cutoffs and corpus_results:

            benchmark_df = sensitivity_df[
                [
                    "cutoff",
                    "matching_count",
                    "matching_rate",
                    "unflagged_matching_rate"
                ]
            ].copy()

            benchmark_df["rule_based_rate"] = benchmark_rate

            benchmark_df = benchmark_df.rename(
                columns={
                    "cutoff": "Similarity Cutoff",
                    "matching_count": "Semantic Matches",
                    "matching_rate": "Semantic Match Rate (%)",
                    "unflagged_matching_rate":
                        "Unflagged Match Rate (%)",
                    "rule_based_rate":
                        "Overall Rule-Based Rate (%)"
                }
            )

            st.dataframe(
                benchmark_df,
                hide_index=True,
                use_container_width=True
            )

            st.line_chart(
                benchmark_df.set_index("Similarity Cutoff")[
                    [
                        "Semantic Match Rate (%)",
                        "Unflagged Match Rate (%)",
                        "Overall Rule-Based Rate (%)"
                    ]
                ]
            )

            st.warning(
                "This benchmark is contextual only. "
                "Category-specific semantic matches and "
                "overall rule-based upgrade findings measure "
                "different outcomes and may use different "
                "report populations."
            )

        st.caption(
            "Do not select a similarity cutoff solely "
            "because its matching rate is close to the "
            "rule-based benchmark. Threshold selection "
            "requires manual passage validation."
        )
