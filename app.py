import sys
from pathlib import Path

import streamlit as st

# Allow imports from the code folder.
sys.path.insert(
    0, str(Path(__file__).resolve().parent / "code")
)

from db import get_connection
from search_queries import exact_project_lookup, semantic_search, get_report_details
from embed_chunks import embed_query

st.set_page_config(
    page_title="PJM Report Explorer",
    layout="wide"
)

st.title("PJM Interconnection Report Explorer")

st.sidebar.header("Project Filters")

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

    st.text(
        report["full_text"] or "Report text unavailable."
    )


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
                        conn, query_embedding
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
                        conn, lookup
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
