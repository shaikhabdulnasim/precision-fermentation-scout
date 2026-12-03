
import os
import time
import threading
from copy import deepcopy
from functools import wraps
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import xml.etree.ElementTree as ET
import re

BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EUROPE_PMC_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest"
CACHE_TTL_SECONDS = 900
_cache = {}
_cache_lock = threading.Lock()
_api_stats = threading.local()
PROTEIN_SYNONYMS = {
    "beta-lactoglobulin": [
        "beta-lactoglobulin", "beta lactoglobulin", "beta-lactoglobulins",
        "β-lactoglobulin", "β lactoglobulin", "β-lactoglobulins",
        "b-lactoglobulin", "BLG", "β-LG", "b-LG",
    ],
}


def _cached(ttl=CACHE_TTL_SECONDS):
    """Cache successful results briefly; never cache API failures."""
    def decorate(function):
        @wraps(function)
        def wrapped(*args):
            normalized = tuple(
                tuple(value) if isinstance(value, list) else value
                for value in args
            )
            key = (function.__name__, normalized)
            now = time.monotonic()
            with _cache_lock:
                entry = _cache.get(key)
                if entry and now - entry[0] < ttl:
                    result = deepcopy(entry[1])
                    if function.__name__ == "retrieve_open_access_full_text" and isinstance(result, dict):
                        result["cache_hit"] = True
                        result["api_stats"] = {"calls": 0, "attempts": 0, "retries": 0, "seconds": 0.0}
                    return result
            result = function(*args)
            if function.__name__ == "retrieve_open_access_full_text" and isinstance(result, dict):
                result.setdefault("cache_hit", False)
            with _cache_lock:
                expired = [
                    cached_key for cached_key, value in _cache.items()
                    if now - value[0] >= ttl
                ]
                for cached_key in expired:
                    _cache.pop(cached_key, None)
                if len(_cache) >= 128:
                    _cache.pop(next(iter(_cache)))
                _cache[key] = (now, deepcopy(result))
            return result
        return wrapped
    return decorate


def _session():
    retry = Retry(
        total=3,
        connect=3,
        read=3,
        status=3,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def build_search_query(protein):
    """Build a broad production-focused query without requiring fermentation terms."""
    name = " ".join(protein.strip().split()).replace('"', "")
    if not name:
        raise ValueError("Protein name cannot be empty.")
    normalized = name.casefold().replace("β", "beta").replace(" ", "-")
    aliases = [name, name.replace("-", " ")]
    for canonical, known_aliases in PROTEIN_SYNONYMS.items():
        canonical_key = canonical.casefold().replace("β", "beta").replace(" ", "-")
        alias_keys = {
            alias.casefold().replace("β", "beta").replace(" ", "-")
            for alias in known_aliases
        }
        if normalized == canonical_key or normalized in alias_keys:
            aliases = known_aliases
            break
    transliterated = name
    for greek, latin in (("α", "alpha"), ("β", "beta"), ("γ", "gamma"), ("κ", "kappa")):
        transliterated = transliterated.replace(greek, latin).replace(greek.upper(), latin.title())
    aliases.extend([transliterated, transliterated.replace("-", " ")])
    aliases = list(dict.fromkeys(aliases))
    protein_terms = list(dict.fromkeys(
        f'"{alias}"[Title/Abstract]' for alias in aliases
    ))
    production_terms = (
        'recombinant[Title/Abstract] OR heterologous[Title/Abstract] OR '
        '"precision fermentation"[Title/Abstract] OR microbial[Title/Abstract] OR '
        'yeast[Title/Abstract] OR bacterial[Title/Abstract] OR fungal[Title/Abstract] OR '
        'express*[Title/Abstract] OR produc*[Title/Abstract] OR '
        'secret*[Title/Abstract] OR ferment*[Title/Abstract] OR '
        'bioreactor[Title/Abstract] OR fed-batch[Title/Abstract] OR '
        'culture[Title/Abstract] OR yield[Title/Abstract] OR titer[Title/Abstract]'
    )
    return (
        f'({" OR ".join(protein_terms)}) AND ({production_terms})'
    )


def _request(url, params=None):
    session = _session()
    started = time.perf_counter()
    try:
        response = session.get(url, params=params, timeout=30)
        response.raise_for_status()
        retry_history = getattr(getattr(getattr(response, "raw", None), "retries", None), "history", ())
        attempts = 1 + len(retry_history)
        response._scout_attempts = attempts
        response._scout_seconds = time.perf_counter() - started
        _record_api("europe_pmc" if "europepmc" in url else "pubmed", attempts, response._scout_seconds)
        return response
    except requests.RequestException as error:
        response = getattr(error, "response", None)
        retry_history = getattr(getattr(getattr(response, "raw", None), "retries", None), "history", ())
        attempts = 1 + len(retry_history) if response is not None else None
        _record_api("europe_pmc" if "europepmc" in url else "pubmed", attempts, time.perf_counter() - started)
        raise
    finally:
        session.close()


def _record_api(service, attempts, seconds):
    stats = getattr(_api_stats, "data", None)
    if stats is None:
        stats = _api_stats.data = {}
    item = stats.setdefault(service, {"calls": 0, "attempts": 0, "attempts_unknown": 0, "retries": 0, "seconds": 0.0})
    item["calls"] += 1
    item["seconds"] += seconds
    if attempts is None:
        item["attempts_unknown"] += 1
    else:
        item["attempts"] += attempts
        item["retries"] += max(0, attempts - 1)


def get_api_stats(reset=False):
    stats = deepcopy(getattr(_api_stats, "data", {}))
    if reset:
        _api_stats.data = {}
    return stats


@_cached()
def retrieve_open_access_full_text(pmid):
    """Retrieve Europe PMC full text only when OA status and a recognized license permit it."""
    if not str(pmid).isdigit():
        raise ValueError("PubMed IDs must contain digits only.")
    api_before = get_api_stats()
    try:
        metadata_response = _request(
            f"{EUROPE_PMC_URL}/search",
            {"query": f"EXT_ID:{pmid} AND SRC:MED", "format": "json", "resultType": "core"},
        )
        records = metadata_response.json().get("resultList", {}).get("result", [])
        record = next((item for item in records if str(item.get("pmid")) == str(pmid)), None)
        if not record or record.get("isOpenAccess") != "Y":
            return {"status": "unavailable", "reason": "No eligible open-access full text is listed.", "api_stats": _api_delta(api_before)}
        license_name = (record.get("license") or "").strip()
        normalized_license = re.sub(r"[^a-z0-9]+", " ", license_name.casefold()).strip()
        normalized_license = re.sub(r"\s+\d+(?:\s+\d+)?$", "", normalized_license)
        allowed_license = normalized_license in {
            "cc0", "cc by", "cc by sa", "cc by nd", "cc by nc",
            "cc by nc sa", "cc by nc nd",
        }
        pmcid = record.get("pmcid")
        if not allowed_license or not pmcid:
            return {
                "status": "unavailable",
                "reason": "Open-access full text was not retrieved because its license is missing or not recognized.",
                "api_stats": _api_delta(api_before),
            }
        full_response = _request(f"{EUROPE_PMC_URL}/{pmcid}/fullTextXML")
        root = ET.fromstring(full_response.content)
        paragraphs = [
            " ".join("".join(node.itertext()).split())
            for node in root.iter()
            if node.tag.rsplit("}", 1)[-1] in {"p", "abstract"}
        ]
        text = "\n".join(dict.fromkeys(part for part in paragraphs if part))
        if not text:
            return {"status": "unavailable", "reason": "Eligible article had no readable full text.", "api_stats": _api_delta(api_before)}
        return {
            "status": "retrieved",
            "full_text": text,
            "pmcid": pmcid,
            "license": license_name,
            "source_url": f"https://europepmc.org/articles/{pmcid}",
            "api_stats": _api_delta(api_before),
        }
    except (requests.RequestException, ValueError, KeyError, TypeError, ET.ParseError):
        return {"status": "unavailable", "reason": "Europe PMC full text could not be retrieved.", "api_stats": _api_delta(api_before)}


def _api_delta(before):
    after = get_api_stats()
    delta = {}
    for service, values in after.items():
        previous = before.get(service, {})
        delta[service] = {
            key: values.get(key, 0) - previous.get(key, 0)
            for key in ("calls", "attempts", "attempts_unknown", "retries", "seconds")
        }
    return delta


def get_parameters():
    params = {
        "db": "pubmed",
        "tool": "precision_fermentation_scout",
        "email": os.getenv("NCBI_EMAIL", "")
    }

    api_key = os.getenv("NCBI_API_KEY")

    if api_key:
        params["api_key"] = api_key

    return params


@_cached()
def search_papers(query, limit=30):

    if not query.strip():
        raise ValueError("Search query cannot be empty.")

    if not 1 <= limit <= 100:
        raise ValueError("Limit must be between 1 and 100.")

    params = get_parameters()

    params.update({
        "term": query,
        "retmax": limit,
        "retmode": "json",
        "sort": "relevance"
    })

    try:
        response = _request(f"{BASE_URL}/esearch.fcgi", params=params)
        result = response.json()
        return list(dict.fromkeys(result["esearchresult"]["idlist"]))
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        raise RuntimeError("PubMed search failed. Check connectivity and try again.") from error


@_cached()
def fetch_papers(paper_ids):

    paper_ids = tuple(dict.fromkeys(str(pmid) for pmid in paper_ids))

    if not paper_ids:
        return []

    if any(not pmid.isdigit() for pmid in paper_ids):
        raise ValueError("PubMed IDs must contain digits only.")

    params = get_parameters()

    params.update({
        "id": ",".join(paper_ids),
        "retmode": "xml"
    })

    time.sleep(0.4)

    try:
        response = _request(f"{BASE_URL}/efetch.fcgi", params=params)
        root = ET.fromstring(response.content)
    except (requests.RequestException, ET.ParseError) as error:
        raise RuntimeError("PubMed article retrieval failed. Try again shortly.") from error

    papers = []

    for article in root.findall(".//PubmedArticle"):

        pmid = article.findtext(".//PMID", default="")

        title_element = article.find(".//ArticleTitle")

        title = (
            "".join(title_element.itertext())
            if title_element is not None
            else ""
        )

        abstract_parts = []

        for element in article.findall(
            ".//Article/Abstract/AbstractText"
        ):
            label = element.get("Label", "")
            text = "".join(element.itertext())

            if label:
                text = f"{label}: {text}"

            abstract_parts.append(text)

        abstract = "\n".join(abstract_parts)

        if not pmid or any(paper["pmid"] == pmid for paper in papers):
            continue
        papers.append({
            "pmid": pmid,
            "title": title,
            "abstract": abstract or None,
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        })

    return papers
