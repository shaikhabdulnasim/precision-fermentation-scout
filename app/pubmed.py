
import os
import time
import requests
import xml.etree.ElementTree as ET

BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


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

    response = requests.get(
        f"{BASE_URL}/esearch.fcgi",
        params=params,
        timeout=30
    )

    response.raise_for_status()

    result = response.json()

    return result["esearchresult"]["idlist"]


def fetch_papers(paper_ids):

    if not paper_ids:
        return []

    params = get_parameters()

    params.update({
        "id": ",".join(paper_ids),
        "retmode": "xml"
    })

    time.sleep(0.4)

    response = requests.get(
        f"{BASE_URL}/efetch.fcgi",
        params=params,
        timeout=30
    )

    response.raise_for_status()

    root = ET.fromstring(response.content)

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

        papers.append({
            "pmid": pmid,
            "title": title,
            "abstract": abstract or None,
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        })

    return papers
