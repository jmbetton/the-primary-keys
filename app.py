import streamlit as st

st.set_page_config(
    page_title="PJM Report Explorer",
    layout="wide"
)

st.title("PJM Interconnection Report Explorer")

st.sidebar.header("Project Filters")

st.subheader("Semantic Report Search")
query = st.text_input("Search reports")
st.button("Search Reports")

st.subheader("Exact Project Lookup")
lookup = st.text_input("Queue ID, Substation, or Project Name")
st.button("Find Project")

st.divider()
st.subheader("Search Results")
