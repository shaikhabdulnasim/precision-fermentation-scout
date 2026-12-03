import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import pubmed
from app.extractor import extract_evidence, _extraction_cache
from app.relevance import classify_relevance
from app.validator import validate_evidence


CASES = json.loads(Path(__file__).with_name("fixtures").joinpath("development_cases.json").read_text(encoding="utf-8"))


def model_result(case):
    if case["pmid"] == "38163711":
        titer = {
            "value": "72", "unit": "wt%", "metric": "titer", "context": "crude sample",
            "quote": "Protein content of the crude sample increased from 26 to 72 wt%.",
        }
        other = [{
            "metric": "crude_sample_protein_content", "value": "26 to 72", "unit": "wt%",
            "context": "purification sample composition", "quote": "Protein content of the crude sample increased from 26 to 72 wt%.",
        }]
    else:
        quote = "Both proteins were obtained in the culture medium at the concentration of 200 microg/ml."
        titer = {
            "value": "200", "unit": "microg/ml", "metric": "concentration",
            "context": "culture medium before purification", "quote": quote,
        }
        other = [{"metric": "culture_medium_concentration", "value": "200", "unit": "microg/ml", "context": "before purification", "quote": quote}]
    return {
        "classification": "irrelevant",  # Deterministic screening must override model drift.
        "relevance_reason": "model supplied reason",
        "production_host": {"value": "Pichia pastoris", "quote": "Using β-lactoglobulin secreted from Pichia pastoris as an example." if case["pmid"] == "38163711" else "Both lipocalins were expressed in Pichia pastoris."},
        "protein_origin": (
            {"value": "bovine and porcine", "quote": case["title"]}
            if case["pmid"] == "15063625" else None
        ),
        "experimental_cell_model": None,
        "titer": titer,
        "scale": None,
        "other_measurements": other,
        "limitations": [],
    }


class ScientificReliabilityTests(unittest.TestCase):
    def setUp(self):
        pubmed._cache.clear()
        _extraction_cache.clear()

    def test_synonyms_and_greek_variants_are_in_the_query(self):
        query = pubmed.build_search_query("BLG")
        self.assertIn('"β-LG"[Title/Abstract]', query)
        self.assertIn('"beta-lactoglobulin"[Title/Abstract]', query)
        self.assertIn("express*", query)
        self.assertNotIn("bioreactor[Title/Abstract]) AND", query)

    def test_deterministic_screening_blocks_human_or_animal_models_as_hosts(self):
        paper = {"title": "beta-lactoglobulin digestion", "abstract": "Caco-2 human colon carcinoma cells were used in digestion and allergy assays."}
        result = classify_relevance(paper, "beta-lactoglobulin")
        self.assertEqual(result["classification"], "irrelevant")

    def test_regression_cases_validate_only_source_supported_fields(self):
        for case in (CASES[0], CASES[1]):
            with self.subTest(pmid=case["pmid"]):
                screen = classify_relevance(case, "beta-lactoglobulin")
                self.assertEqual(screen["classification"], case["expected_classification"])
                validated = validate_evidence(model_result(case), {**case, "source_text": case["title"] + "\n" + case["abstract"]}, "beta-lactoglobulin")
                self.assertIn(validated["production_host"]["value"], (None, "Pichia pastoris"))
                if case["pmid"] == "38163711":
                    self.assertIsNone(validated["titer"]["value_g_l"])
                    self.assertEqual(validated["other_measurements"][0]["unit"], "wt%")
                if case["pmid"] == "15063625":
                    self.assertEqual(validated["protein_origin"]["value"], "bovine and porcine")
                    self.assertEqual(validated["titer"]["original_value"], "200")
                    self.assertTrue(validated["titer"]["value_g_l"] is None or validated["titer"]["value_g_l"] > 0)

    def test_two_failed_development_pmids_are_screened_out_before_extraction(self):
        for case in CASES[2:]:
            with self.subTest(pmid=case["pmid"]):
                result = classify_relevance(case, "beta-lactoglobulin")
                self.assertEqual(result["classification"], "irrelevant")

    def test_irrelevant_paper_skips_the_llm(self):
        case = CASES[2]
        with patch("app.extractor._client", side_effect=AssertionError("LLM must be skipped")):
            result = extract_evidence(case, "beta-lactoglobulin")
        self.assertEqual(result["status"], "screened_out")
        self.assertEqual(result["llm_calls"], 0)

    def test_purified_sample_percentage_is_not_titer(self):
        case = CASES[0]
        result = validate_evidence(model_result(case), {**case, "source_text": case["abstract"]}, "beta-lactoglobulin")
        self.assertIsNone(result["titer"]["value_g_l"])
        self.assertTrue(any("purification" in flag.lower() or "unit" in flag.lower() for flag in result["validation_flags"]))

    def test_unquoted_and_mismatched_titer_is_rejected(self):
        case = CASES[1]
        raw = model_result(case)
        raw["titer"]["value"] = "300"
        result = validate_evidence(raw, {**case, "source_text": case["abstract"]}, "beta-lactoglobulin")
        self.assertIsNone(result["titer"]["value_g_l"])
        self.assertTrue(result["validation_flags"])

    def test_bovine_and_caco2_are_not_validated_as_fermentation_hosts(self):
        case = CASES[1]
        raw = model_result(case)
        raw["production_host"] = {"value": "bovine", "quote": "bovine beta-lactoglobulin"}
        result = validate_evidence(raw, {**case, "source_text": case["abstract"] + " bovine beta-lactoglobulin"}, "beta-lactoglobulin")
        self.assertIsNone(result["production_host"]["value"])
        raw["production_host"] = {"value": "Caco-2 human colon carcinoma cells", "quote": "Caco-2 human colon carcinoma cells"}
        result = validate_evidence(raw, {**case, "source_text": case["abstract"] + " Caco-2 human colon carcinoma cells"}, "beta-lactoglobulin")
        self.assertIsNone(result["production_host"]["value"])

    def test_repeated_identical_extraction_uses_deterministic_settings_and_screen(self):
        case = CASES[1]
        content = json.dumps(model_result(case))
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, total_tokens=20),
        )
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=unittest.mock.Mock(side_effect=[response, response]))))
        with patch("app.extractor._client", return_value=client), patch.dict(os.environ, {"LLM_MODEL": "test-model"}):
            first = extract_evidence(case, "beta-lactoglobulin", use_cache=False)
            second = extract_evidence(case, "beta-lactoglobulin", use_cache=False)
        self.assertEqual(first["production_host"], second["production_host"])
        self.assertEqual(first["titer"], second["titer"])
        self.assertEqual(first["classification"], "relevant")
        self.assertEqual(client.chat.completions.create.call_args.kwargs["temperature"], 0)
        self.assertEqual(client.chat.completions.create.call_count, 2)

    def test_repeated_pipeline_extraction_uses_cache(self):
        case = CASES[0]
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(model_result(case))))],
            usage=SimpleNamespace(prompt_tokens=5, completion_tokens=5, total_tokens=10),
        )
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=unittest.mock.Mock(return_value=response))))
        with patch("app.extractor._client", return_value=client), patch.dict(os.environ, {"LLM_MODEL": "test-model"}):
            first = extract_evidence(case, "beta-lactoglobulin")
            second = extract_evidence(case, "beta-lactoglobulin")
        self.assertFalse(first["diagnostics"]["cache_hit"])
        self.assertTrue(second["diagnostics"]["cache_hit"])
        self.assertEqual(second["usage"]["total_tokens"], 0)
        self.assertEqual(client.chat.completions.create.call_count, 1)

    def test_fixed_development_pair_replays_after_changes_with_mocked_model(self):
        responses = [
            SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(model_result(case))))],
                usage=SimpleNamespace(prompt_tokens=5, completion_tokens=5, total_tokens=10),
            )
            for case in (CASES[1], CASES[0])
        ]
        completion = unittest.mock.Mock(side_effect=responses)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=completion)))
        with patch("app.extractor._client", return_value=client), patch.dict(os.environ, {"LLM_MODEL": "test-model"}):
            outputs = [
                extract_evidence(case, "beta-lactoglobulin", use_cache=False)
                for case in (CASES[1], CASES[0])
            ]
        self.assertEqual([item["pmid"] for item in outputs], ["15063625", "38163711"])
        self.assertTrue(all(item["llm_calls"] == 1 for item in outputs))
        self.assertEqual(completion.call_count, 2)

    def test_llm_failure_is_recorded_with_bounded_retry_and_redacted_detail(self):
        case = CASES[1]
        completion = unittest.mock.Mock(side_effect=[TimeoutError("gsk_do_not_show_this"), TimeoutError("gsk_do_not_show_this")])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=completion)))
        with patch("app.extractor._client", return_value=client), patch("app.extractor.time.sleep"), patch.dict(os.environ, {"LLM_MODEL": "test-model"}):
            result = extract_evidence(case, "beta-lactoglobulin", use_cache=False)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["diagnostics"]["llm_attempts"], 2)
        self.assertEqual(result["diagnostics"]["retry_attempts"], 1)
        self.assertNotIn("gsk_do_not_show_this", result["error_detail"])

    def test_europe_pmc_full_text_requires_eligible_license(self):
        metadata = SimpleNamespace(json=lambda: {"resultList": {"result": [{"pmid": "10", "pmcid": "PMC10", "isOpenAccess": "Y", "license": "CC BY-NC 4.0"}]}})
        xml = SimpleNamespace(content=b"<article><body><p>Recombinant protein in culture.</p></body></article>")
        with patch("app.pubmed._request", side_effect=[metadata, xml]) as request:
            result = pubmed.retrieve_open_access_full_text("10")
        self.assertEqual(result["status"], "retrieved")
        self.assertEqual(result["license"], "CC BY-NC 4.0")
        self.assertEqual(request.call_count, 2)
        cached = pubmed.retrieve_open_access_full_text("10")
        self.assertTrue(cached["cache_hit"])
        self.assertEqual(cached["api_stats"]["calls"], 0)

        pubmed._cache.clear()
        refused = SimpleNamespace(json=lambda: {"resultList": {"result": [{"pmid": "10", "pmcid": "PMC10", "isOpenAccess": "Y", "license": ""}]}})
        with patch("app.pubmed._request", return_value=refused) as request:
            result = pubmed.retrieve_open_access_full_text("10")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(request.call_count, 1)


if __name__ == "__main__":
    unittest.main()
