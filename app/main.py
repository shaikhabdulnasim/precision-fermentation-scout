import time
import json
from pathlib import Path
from datetime import datetime, timezone

import streamlit as st

from extractor import extract_evidence
from pubmed import build_search_query, search_papers, fetch_papers


st.set_page_config(
    page_title="Precision Fermentation Scout",
    page_icon="🔬",
    layout="wide"
)

st.title("Precision Fermentation Scout")

st.caption("Phase 1: Scientific Literature Retrieval")

st.markdown(
    "[NCBI policies and disclaimers]"
    "(https://www.ncbi.nlm.nih.gov/home/about/policies/)"
)

protein = st.text_input(
    "Enter target protein",
    value="beta-lactoglobulin"
)

limit = st.slider(
    "Maximum number of papers",
    min_value=5,
    max_value=30,
    value=10
)

# A changed target makes the prior search and extraction stale.
previous_result = st.session_state.get("result")
if previous_result and previous_result.get("protein", "").strip().casefold() != protein.strip().casefold():
    st.session_state.pop("result", None)
    st.session_state.pop("extracted_evidence", None)

if st.button("Search scientific literature"):

    # Do not keep showing old evidence while a new search is attempted.
    st.session_state.pop("result", None)
    st.session_state.pop("extracted_evidence", None)

    if not protein.strip():

        st.error("Please enter a protein name.")

    else:

        query = build_search_query(protein)

        st.write("Search query:", query)

        try:

            with st.spinner("Searching PubMed..."):

                paper_ids = search_papers(query, limit)

                papers = fetch_papers(paper_ids)

            if not papers:

                st.warning("No matching papers found.")

            else:

                output = {
                    "protein": protein,
                    "query": query,
                    "retrieved_at": datetime.now(
                        timezone.utc
                    ).isoformat(),
                    "papers": papers
                }

                data_path = Path("data")

                data_path.mkdir(exist_ok=True)

                with open(
                    data_path / "papers.json",
                    "w",
                    encoding="utf-8"
                ) as file:

                    json.dump(
                        output,
                        file,
                        indent=4,
                        ensure_ascii=False
                    )

                st.session_state["result"] = output

        except Exception:
            # Requests exceptions can include the full URL, including an API key.
            st.error("Literature retrieval failed. Check your connection and PubMed configuration, then try again.")

if "result" in st.session_state:

    result = st.session_state["result"]

    papers = result["papers"]

    col1, col2, col3 = st.columns(3)

    col1.metric("Retrieved papers", len(papers))

    col2.metric(
        "With abstracts",
        sum(bool(p["abstract"]) for p in papers)
    )

    col3.metric(
        "Missing abstracts",
        sum(not p["abstract"] for p in papers)
    )

    for paper in papers:

        with st.expander(paper["title"]):

            st.write("PMID:", paper["pmid"])

            st.write(
                paper["abstract"] or "Abstract not available."
            )

            st.markdown(
                f"[Read source paper]({paper['url']})"
            )

    st.success("Research data saved to data/papers.json")


if "result" in st.session_state:

    st.divider()

    st.header("AI Scientific Evidence Extraction")

    extraction_limit = st.slider(
        "Number of papers to analyse",
        min_value=1,
        max_value=10,
        value=3
    )

    if st.button("Extract scientific evidence"):

        dataset = st.session_state["result"]

        papers = dataset["papers"][:extraction_limit]

        results = []

        progress = st.progress(0)

        start_time = time.perf_counter()

        for index, paper in enumerate(papers):

            try:

                evidence = extract_evidence(
                    paper,
                    dataset["protein"]
                )

                results.append(evidence)

            except Exception:

                results.append({
                    "pmid": paper["pmid"],
                    "title": paper["title"],
                    "status": "failed",
                    "error": "Extraction failed. Check the LLM configuration and try again."
                })

            progress.progress(
                (index + 1) / len(papers)
            )

        elapsed = time.perf_counter() - start_time

        st.session_state["extracted_evidence"] = {
            "protein": dataset["protein"],
            "elapsed_seconds": elapsed,
            "results": results
        }

        with open(
            "data/evidence.json",
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                st.session_state["extracted_evidence"],
                file,
                indent=4
            )


if "extracted_evidence" in st.session_state:

    output = st.session_state["extracted_evidence"]

    results = output["results"]

    total_tokens = sum(
        item.get("usage", {}).get("total_tokens", 0)
        for item in results
    )

    col1, col2, col3 = st.columns(3)

    col1.metric("Papers processed", len(results))

    col2.metric(
        "Processing time",
        f"{output['elapsed_seconds']:.2f} seconds"
    )

    col3.metric("Total tokens", total_tokens)

    # st.dataframe([
    #     {
    #         "PMID": item.get("pmid"),
    #         "Host": item.get("host"),
    #         "Titer (g/L)": item.get("titer_g_l"),
    #         "Scale": item.get("scale"),
    #         "Relevant": item.get("relevant"),
    #         "Status": item.get("status", "extracted")
    #     }
    #     for item in results
    # ])

    st.dataframe([
    {
        "PMID": item.get("pmid"),
        "Host": item.get("host") or "Not stated",
        "Titer (g/L)": (
            item["titer_g_l"]
            if item.get("titer_g_l") is not None
            else "Not stated"
        ),
        "Scale": item.get("scale") or "Not stated",
        "Relevance": (
            "Relevant"
            if item.get("relevant") is True
            else "Not relevant"
            if item.get("relevant") is False
            else "Unknown"
        ),
        "Status": item.get("status", "extracted")
    }
    for item in results
])

    for evidence in results:

        with st.expander(
            evidence.get("title", evidence["pmid"])
        ):

            st.json(evidence)

