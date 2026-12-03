"""Streamlit UI for PubMed retrieval and evidence validation."""

import importlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st

from extractor import extract_evidence, sanitize_exception
from relevance import classify_relevance
import pubmed as pubmed_api

# Streamlit may keep a module loaded across script reruns. Reload when this
# process has an older pubmed module but the mounted source was updated.
if not hasattr(pubmed_api, "retrieve_open_access_full_text"):
    pubmed_api = importlib.reload(pubmed_api)

build_search_query = pubmed_api.build_search_query
fetch_papers = pubmed_api.fetch_papers
search_papers = pubmed_api.search_papers
retrieve_open_access_full_text = getattr(pubmed_api, "retrieve_open_access_full_text", None)
get_api_stats = getattr(pubmed_api, "get_api_stats", lambda reset=False: {})
if retrieve_open_access_full_text is None:
    def retrieve_open_access_full_text(_pmid):
        return {"status": "unavailable", "reason": "Restart the app to enable the updated Europe PMC retrieval module."}


def _needs_full_text(abstract):
    volumetric_measurement = re.search(
        r"\b(?:mg|g|ug|microg|mcg)\s*/\s*(?:l|ml)\b", abstract, re.I
    )
    scale = re.search(
        r"\b(?:\d+(?:\.\d+)?\s*(?:ml|l|liter|litre)|fermenter|bioreactor)\b",
        abstract,
        re.I,
    )
    return not volumetric_measurement or not scale


st.set_page_config(page_title="Precision Fermentation Scout", page_icon="🔬", layout="wide")
st.title("Precision Fermentation Scout")
st.caption("Scientific literature retrieval and evidence validation")
st.markdown("[NCBI policies and disclaimers](https://www.ncbi.nlm.nih.gov/home/about/policies/)")

protein = st.text_input("Enter target protein", value="beta-lactoglobulin")
limit = st.slider("Maximum number of papers", min_value=5, max_value=30, value=10)

previous_result = st.session_state.get("result")
if previous_result and previous_result.get("protein", "").strip().casefold() != protein.strip().casefold():
    st.session_state.pop("result", None)
    st.session_state.pop("extracted_evidence", None)

if st.button("Search scientific literature"):
    st.session_state.pop("result", None)
    st.session_state.pop("extracted_evidence", None)
    if not protein.strip():
        st.error("Please enter a protein name.")
    else:
        query = build_search_query(protein)
        get_api_stats(reset=True)
        retrieval_started = time.perf_counter()
        try:
            with st.spinner("Searching PubMed..."):
                paper_ids = search_papers(query, limit)
                papers = fetch_papers(paper_ids)
            retrieval_stats = get_api_stats(reset=True)
            result = {
                "protein": protein.strip(),
                "query": query,
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "retrieval_seconds": time.perf_counter() - retrieval_started,
                "retrieval_api_stats": retrieval_stats,
                "papers": papers,
            }
            Path("data").mkdir(exist_ok=True)
            Path("data/papers.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
            st.session_state["result"] = result
        except Exception as error:
            get_api_stats(reset=True)
            st.error("Literature retrieval failed. Check your connection and PubMed configuration, then try again.")

if "result" in st.session_state:
    dataset = st.session_state["result"]
    papers = dataset["papers"]
    st.subheader("Retrieved literature")
    st.caption(f"Actual PubMed query: `{dataset['query']}`")
    col1, col2, col3 = st.columns(3)
    col1.metric("Papers retrieved", len(papers))
    col2.metric("Abstracts available", sum(bool(paper.get("abstract")) for paper in papers))
    col3.metric("Abstracts missing", sum(not paper.get("abstract") for paper in papers))
    with st.expander("PubMed retrieval diagnostics"):
        st.write("Seconds:", round(dataset.get("retrieval_seconds", 0.0), 3))
        st.json(dataset.get("retrieval_api_stats", {}))
    for paper in papers:
        with st.expander(paper.get("title") or f"PMID {paper['pmid']}"):
            st.write("PMID:", paper["pmid"])
            st.write(paper.get("abstract") or "Abstract not available.")
            st.markdown(f"[Read source paper]({paper['url']})")

    extraction_limit = st.slider(
        "Number of papers to analyse", min_value=1,
        max_value=min(30, max(1, len(papers))), value=min(10, max(1, len(papers))),
    )
    if st.button("Screen and extract evidence"):
        results = []
        seen = {}
        progress = st.progress(0)
        run_started = time.perf_counter()

        for index, paper in enumerate(papers[:extraction_limit]):
            paper_started = time.perf_counter()
            screening_started = time.perf_counter()
            screening = classify_relevance(paper, dataset["protein"])
            screening_seconds = time.perf_counter() - screening_started
            pmid = str(paper.get("pmid", ""))
            if pmid in seen:
                duplicate = json.loads(json.dumps(seen[pmid]))
                duplicate["status"] = "duplicate_skipped"
                duplicate["llm_calls"] = 0
                duplicate["api_calls"] = {"europe_pmc": 0, "groq": 0}
                duplicate["usage"] = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
                results.append(duplicate)
                progress.progress((index + 1) / min(extraction_limit, len(papers)))
                continue

            working_paper = dict(paper)
            full_text_result = {"api_stats": {}, "cache_hit": False}
            full_text_note = None
            full_text_seconds = 0.0
            if screening["classification"] in {"relevant", "partial"} and _needs_full_text(paper.get("abstract") or ""):
                full_text_started = time.perf_counter()
                try:
                    full_text_result = retrieve_open_access_full_text(pmid)
                    if full_text_result.get("status") == "retrieved":
                        working_paper.update(full_text_result)
                        working_paper["evidence_source"] = "Europe PMC open-access full text"
                    else:
                        full_text_note = full_text_result.get("reason")
                except Exception as error:
                    full_text_note = sanitize_exception(error)
                full_text_seconds = time.perf_counter() - full_text_started

            try:
                evidence = extract_evidence(working_paper, dataset["protein"], screening=screening)
            except Exception as error:
                evidence = {
                    "pmid": pmid,
                    "title": paper.get("title"),
                    "url": paper.get("url"),
                    "classification": screening["classification"],
                    "relevance_reason": screening["reason"],
                    "production_host": {"value": None, "quote": None},
                    "protein_origin": {"value": None, "quote": None},
                    "experimental_cell_model": {"value": None, "quote": None},
                    "titer": {"original_value": None, "original_unit": None, "value_g_l": None, "quote": None},
                    "scale": {"value": None, "quote": None},
                    "other_measurements": [],
                    "validation_flags": [],
                    "missing_reasons": [],
                    "limitations": [],
                    "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
                    "raw_model_output": None,
                    "error_detail": sanitize_exception(error),
                    "status": "failed",
                    "llm_calls": 0,
                    "api_calls": {"groq": 0, "europe_pmc": 0},
                    "diagnostics": {"llm_attempts": 0, "retry_attempts": 0, "validation_rejection_reasons": []},
                }
            if full_text_note:
                evidence.setdefault("limitations", []).append(full_text_note)

            diagnostics = evidence.setdefault("diagnostics", {})
            stage_seconds = diagnostics.setdefault("stage_seconds", {})
            stage_seconds["screening"] = screening_seconds
            stage_seconds["full_text_retrieval"] = full_text_seconds
            stage_seconds["abstract_extraction"] = stage_seconds.get("llm", 0.0)
            stage_seconds["total"] = time.perf_counter() - paper_started
            ePMC = full_text_result.get("api_stats", {}).get("europe_pmc", {})
            evidence["full_text_cache_hit"] = bool(full_text_result.get("cache_hit"))
            evidence["api_calls"] = {"europe_pmc": ePMC.get("calls", 0), "groq": evidence.get("llm_calls", 0)}
            evidence["api_attempts"] = {
                "europe_pmc": ePMC.get("attempts", 0),
                "europe_pmc_unknown": ePMC.get("attempts_unknown", 0),
                "groq": diagnostics.get("llm_attempts", 0),
            }
            evidence["retry_attempts"] = {"europe_pmc": ePMC.get("retries", 0), "groq": diagnostics.get("retry_attempts", 0)}
            evidence["api_seconds"] = {"europe_pmc": ePMC.get("seconds", 0.0)}
            seen[pmid] = evidence
            results.append(evidence)
            progress.progress((index + 1) / min(extraction_limit, len(papers)))

        output = {
            "protein": dataset["protein"],
            "query": dataset["query"],
            "elapsed_seconds": time.perf_counter() - run_started,
            "retrieval_seconds": dataset.get("retrieval_seconds", 0.0),
            "retrieval_api_stats": dataset.get("retrieval_api_stats", {}),
            "results": results,
        }
        output["stage_seconds"] = {
            stage: sum(item.get("diagnostics", {}).get("stage_seconds", {}).get(stage, 0.0) for item in results)
            for stage in ("screening", "full_text_retrieval", "source_selection", "abstract_extraction", "validation")
        }
        st.session_state["extracted_evidence"] = output
        Path("data/evidence.json").write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")

if "extracted_evidence" in st.session_state:
    output = st.session_state["extracted_evidence"]
    results = output["results"]
    counts = {key: sum(item.get("classification") == key for item in results) for key in ("relevant", "irrelevant", "partial", "uncertain")}
    valid_hosts = sorted({item.get("production_host", {}).get("value") for item in results if item.get("production_host", {}).get("value")})
    usable_titers = [item for item in results if item.get("titer", {}).get("value_g_l") is not None]
    total_tokens = sum(item.get("usage", {}).get("total_tokens", 0) for item in results)

    st.subheader("Screening and validated evidence")
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Processed", len(results))
    c2.metric("Relevant", counts["relevant"])
    c3.metric("Partial", counts["partial"])
    c4.metric("Uncertain", counts["uncertain"])
    c5.metric("Irrelevant", counts["irrelevant"])
    c6.metric("Usable titer values", len(usable_titers))
    st.write("Validated production hosts:", ", ".join(valid_hosts) if valid_hosts else "None validated")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Processing time", f"{output['elapsed_seconds']:.2f} seconds")
    c2.metric("Tokens consumed", total_tokens)
    c3.metric("Failed extractions", sum(item.get("status") == "failed" for item in results))
    c4.metric("Papers needing review", sum(item.get("status") == "needs_review" for item in results))
    st.write("Stage time totals (seconds):", output.get("stage_seconds", {}))

    rows = []
    for item in results:
        titer = item.get("titer") or {}
        rows.append({
            "PMID": item.get("pmid"), "Relevance": item.get("classification"),
            "Reason": item.get("relevance_reason"),
            "Host": (item.get("production_host") or {}).get("value") or "Not validated",
            "Titer (g/L)": titer.get("value_g_l"), "Status": item.get("status"),
            "LLM calls": item.get("llm_calls", 0),
            "API calls": item.get("api_calls", {}),
            "Seconds": item.get("diagnostics", {}).get("stage_seconds", {}).get("total", 0.0),
            "Tokens": item.get("usage", {}).get("total_tokens", 0),
        })
    st.dataframe(rows, use_container_width=True)
    for item in results:
        with st.expander(f"PMID {item.get('pmid')}: {item.get('title', '')}"):
            st.markdown(f"[Open source]({item.get('source_url') or item.get('url')})")
            st.write("Relevance:", item.get("classification"), "—", item.get("relevance_reason"))
            st.write("Evidence source:", item.get("evidence_source", "PubMed title and abstract"))
            st.write("Production host:", item.get("production_host"))
            st.write("Protein origin:", item.get("protein_origin"))
            st.write("Experimental cell model:", item.get("experimental_cell_model"))
            st.write("Titer:", item.get("titer"))
            st.write("Scale:", item.get("scale"))
            st.write("Other measurements:", item.get("other_measurements", []))
            st.write("Raw structured model output:", item.get("raw_model_output"))
            st.write("Validation rejection reasons:", item.get("diagnostics", {}).get("validation_rejection_reasons", item.get("validation_flags", [])))
            st.write("Error detail:", item.get("error_detail"))
            st.write("Limitations:", item.get("limitations", []))
            st.write("Stage timings:", item.get("diagnostics", {}).get("stage_seconds", {}))
            st.write("API calls / attempts / retries:", item.get("api_calls"), item.get("api_attempts"), item.get("retry_attempts"))
