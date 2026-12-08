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
            st.bar_chart(chart_data)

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
