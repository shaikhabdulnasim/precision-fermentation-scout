import unittest
from unittest.mock import patch

from app import pubmed


class FakeResponse:
    def __init__(self, *, payload=None, content=b""):
        self.payload = payload
        self.content = content

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = 0

    def get(self, *args, **kwargs):
        self.calls += 1
        return next(self.responses)

    def close(self):
        pass


class PubMedPhaseOneTests(unittest.TestCase):
    def setUp(self):
        pubmed._cache.clear()

    def test_query_prioritizes_title_and_keeps_relevant_synonyms(self):
        query = pubmed.build_search_query("  beta-lactoglobulin ")
        self.assertIn('"beta-lactoglobulin"[Title/Abstract]', query)
        self.assertIn('"precision fermentation"[Title/Abstract]', query)
        self.assertIn('yield[Title/Abstract]', query)

    def test_empty_protein_is_rejected(self):
        with self.assertRaises(ValueError):
            pubmed.build_search_query("  ")

    def test_search_deduplicates_ids_and_caches_success(self):
        session = FakeSession([
            FakeResponse(payload={"esearchresult": {"idlist": ["12", "12", "13"]}})
        ])
        with patch.object(pubmed, "_session", return_value=session):
            first = pubmed.search_papers("test query", 5)
            second = pubmed.search_papers("test query", 5)
        self.assertEqual(first, ["12", "13"])
        self.assertEqual(second, first)
        self.assertEqual(session.calls, 1)

    def test_fetch_deduplicates_input_and_rejects_non_numeric_ids(self):
        session = FakeSession([FakeResponse(content=b"<PubmedArticleSet />")])
        with patch.object(pubmed, "_session", return_value=session):
            self.assertEqual(pubmed.fetch_papers(["12", "12"]), [])
        self.assertEqual(session.calls, 1)
        with self.assertRaises(ValueError):
            pubmed.fetch_papers(["12&api_key=secret"])


if __name__ == "__main__":
    unittest.main()
