import sys
from pathlib import Path

import streamlit as st

# Allow imports from the code folder.
sys.path.insert(
    0, str(Path(__file__).resolve().parent / "code")
)

from db import get_connection
from search_queries import exact_project_lookup

st.set_page_config(
    page_title="PJM Report Explorer",
    layout="wide"
)

st.title("PJM Interconnection Report Explorer")

st.sidebar.header("Project Filters")

# Semantic search interface.
st.subheader("Semantic Report Search")

query = st.text_input("Search reports")

if st.button("Search Reports"):
    st.info("Semantic search integration coming soon.")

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

            st.markdown(
                f"**{result['queue_id']} — "
                f"{result['project_name'] or 'Unnamed project'}**"
            )

            st.write("Substation:", result["poi_name"])
            st.write("Fuel Type:", result["type_clean"])
            st.write("Status:", result["q_status"])
            st.write("Capacity (MW):", result["mw_1"])

            if result["source_url"]:
                st.link_button(
                    "Original PJM Report",
                    result["source_url"]
                )

elif "search_results" in st.session_state:
    st.info("No matching reports found.")
