
import os
import time
import threading
from copy import deepcopy
from functools import wraps
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import xml.etree.ElementTree as ET

BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CACHE_TTL_SECONDS = 900
_cache = {}
_cache_lock = threading.Lock()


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
                    return deepcopy(entry[1])
            result = function(*args)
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
    """Favor exact title matches while retaining useful abstract matches."""
    name = " ".join(protein.strip().split()).replace('"', "")
    if not name:
        raise ValueError("Protein name cannot be empty.")
    term = f'"{name}"'
    return (
        f'({term}[Title] OR {term}[Title/Abstract]) AND '
        '(recombinant[Title/Abstract] OR heterologous[Title/Abstract] OR '
        '"precision fermentation"[Title/Abstract] OR fermentation[Title/Abstract]) AND '
        '(production[Title/Abstract] OR expression[Title/Abstract] OR '
        'secretion[Title/Abstract] OR bioreactor[Title/Abstract] OR '
        'titer[Title/Abstract] OR yield[Title/Abstract])'
    )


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
        session = _session()
        response = session.get(f"{BASE_URL}/esearch.fcgi", params=params, timeout=30)
        response.raise_for_status()
        result = response.json()
        return list(dict.fromkeys(result["esearchresult"]["idlist"]))
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        raise RuntimeError("PubMed search failed. Check connectivity and try again.") from error
    finally:
        if "session" in locals():
            session.close()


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
        session = _session()
        response = session.get(f"{BASE_URL}/efetch.fcgi", params=params, timeout=30)
        response.raise_for_status()
        root = ET.fromstring(response.content)
    except (requests.RequestException, ET.ParseError) as error:
        raise RuntimeError("PubMed article retrieval failed. Try again shortly.") from error
    finally:
        if "session" in locals():
            session.close()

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
