from extractor import extract_evidence
import time
import json
from pathlib import Path
from datetime import datetime, timezone

import streamlit as st

from pubmed import search_papers, fetch_papers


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

if st.button("Search scientific literature"):

    if not protein.strip():

        st.error("Please enter a protein name.")

    else:

        query = (
    f'("{protein.strip()}"[Title/Abstract]) AND '
    '('
    'recombinant[Title/Abstract] OR '
    'heterologous[Title/Abstract] OR '
    '"precision fermentation"[Title/Abstract]'
    ') AND ('
    'production[Title/Abstract] OR '
    'expression[Title/Abstract] OR '
    'secretion[Title/Abstract] OR '
    'bioreactor[Title/Abstract] OR '
    'titer[Title/Abstract]'
    ')'
)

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

        except Exception as error:

            st.error(f"Literature retrieval failed: {error}")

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

            except Exception as error:

                results.append({
                    "pmid": paper["pmid"],
                    "title": paper["title"],
                    "status": "failed",
                    "error": str(error)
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

