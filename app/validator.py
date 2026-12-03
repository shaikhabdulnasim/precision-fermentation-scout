"""Deterministic schema, quotation, host, scale, and concentration validation."""

import math
import re

CLASSIFICATIONS = {"relevant", "partial", "irrelevant", "uncertain"}
CELL_MODEL_TERMS = (
    "caco-2", "caco2", "cho cell", "hek293", "hela", "mcf-7",
    "human colon carcinoma", "epithelial cell line", "mammalian cell line",
    "bovine", "porcine", "cattle", "cow", "human",
)
TITER_METRICS = {"titer", "culture_medium_concentration", "fermentation_broth_concentration", "secreted_titer"}
UNIT_TO_G_L = {
    "g/l": 1.0, "g/liter": 1.0, "g/litre": 1.0,
    "mg/l": 0.001, "mg/liter": 0.001, "mg/litre": 0.001,
    "ug/l": 0.000001,
    "ug/ml": 0.001,
    "mg/ml": 1.0, "g/ml": 1000.0,
}
_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


def _plain(value):
    return " ".join(str(value or "").split())


def _quote_is_supported(quote, source_text):
    return bool(quote and quote in source_text)


def _numeric(value):
    if isinstance(value, bool) or value is None:
        return None
    match = _NUMBER.search(str(value))
    if not match:
        return None
    try:
        number = float(match.group())
        return number if math.isfinite(number) else None
    except ValueError:
        return None


def _unit_key(unit):
    value = _plain(unit).casefold().replace("μ", "u").replace("µ", "u")
    value = value.replace("micrograms", "ug").replace("microgram", "ug").replace("microg", "ug").replace("mcg", "ug")
    return re.sub(r"\s+", "", value)


def _quote_has_measurement(quote, value, unit):
    quote_number = _numeric(quote)
    if quote_number is None or value is None or not math.isclose(quote_number, value, rel_tol=1e-9, abs_tol=1e-12):
        return False
    normalized_quote = _unit_key(quote)
    return bool(unit and unit in normalized_quote)


def _host_is_cell_model(host, quote):
    context = f"{host or ''} {quote or ''}".casefold()
    return any(term in context for term in CELL_MODEL_TERMS)


def validate_evidence(raw, paper, target_protein):
    """Return a stable result object and explicit flags; never trust model conversions."""
    source_text = paper.get("source_text") or paper.get("full_text") or paper.get("abstract") or ""
    flags = []
    if not isinstance(raw, dict):
        raw = {}
        flags.append("Model output was not a JSON object.")
    required_fields = {
        "classification", "relevance_reason", "production_host", "protein_origin",
        "experimental_cell_model", "titer", "scale", "other_measurements", "limitations",
    }
    missing_fields = required_fields - set(raw)
    if missing_fields:
        flags.append("Model JSON omitted required schema fields: " + ", ".join(sorted(missing_fields)) + ".")

    classification = raw.get("classification")
    if not isinstance(classification, str) or classification not in CLASSIFICATIONS:
        classification = "uncertain"
        flags.append("Invalid or missing relevance classification.")

    def quoted_field(field, label):
        item = raw.get(field)
        if item is None:
            return {"value": None, "quote": None}
        if not isinstance(item, dict):
            flags.append(f"{label} did not match the required object schema.")
            return {"value": None, "quote": None}
        value = _plain(item.get("value")) or None
        quote = _plain(item.get("quote")) or None
        if value and not _quote_is_supported(quote, source_text):
            flags.append(f"{label} was omitted because its quotation was not found verbatim in the supplied source.")
            return {"value": None, "quote": None}
        return {"value": value, "quote": quote}

    production_host = quoted_field("production_host", "Production host")
    if production_host["value"] and _host_is_cell_model(production_host["value"], production_host["quote"]):
        flags.append("A cell line or experimental model was reported as the production host; it was rejected as a fermentation host.")
        production_host = {"value": None, "quote": None}
    elif production_host["value"] and not re.search(
        r"\b(express(?:ed|ion)?|produc(?:ed|tion)?|secret(?:ed|ion)?|ferment(?:ed|ation)?)\b",
        production_host["quote"] or "", re.I,
    ):
        flags.append("The host quotation does not link the organism to production or expression; host was left unvalidated.")
        production_host = {"value": None, "quote": None}

    protein_origin = quoted_field("protein_origin", "Protein origin")
    cell_model = quoted_field("experimental_cell_model", "Experimental cell model")
    scale = quoted_field("scale", "Scale")
    titer_input = raw.get("titer")
    titer = {
        "original_value": None, "original_unit": None, "value_g_l": None,
        "metric": None, "context": None, "quote": None,
    }
    if titer_input is not None:
        if not isinstance(titer_input, dict):
            flags.append("Titer did not match the required object schema.")
        else:
            value = _numeric(titer_input.get("value"))
            unit = _plain(titer_input.get("unit")) or None
            metric = _plain(titer_input.get("metric")).casefold()
            context = _plain(titer_input.get("context")) or None
            quote = _plain(titer_input.get("quote")) or None
            unit_key = _unit_key(unit)
            multiplier = UNIT_TO_G_L.get(unit_key)
            quote_ok = _quote_is_supported(quote, source_text)
            measurement_quote_ok = _quote_has_measurement(quote or "", value, unit_key)
            metric_was_normalized = False
            if metric in {"concentration", "protein concentration"} and re.search(
                r"\b(culture medium|culture broth|fermentation broth|culture supernatant)\b",
                quote or "", re.I,
            ):
                metric = "culture_medium_concentration"
                metric_was_normalized = True
            if value is None or value < 0:
                flags.append("Titer candidate had no valid non-negative numeric value.")
            elif not quote_ok:
                flags.append("Titer candidate was rejected because its quotation was not found verbatim in the supplied source.")
            elif not measurement_quote_ok:
                flags.append("Titer candidate was rejected because its quoted text does not support the reported value and unit.")
            elif metric not in TITER_METRICS:
                flags.append("A concentration, yield, or productivity was not counted as titer because its metric type is not an allowed broth titer.")
            elif multiplier is None:
                flags.append("Titer unit is unsupported for deterministic conversion.")
            elif re.search(r"\b(purified|purification|crude sample|protein content|wt ?%)\b", quote, re.I):
                flags.append("A purification or sample-composition concentration was rejected as fermentation titer.")
            elif not re.search(r"\b(culture medium|culture broth|fermentation broth|fermenter|secreted|culture supernatant)\b", quote, re.I):
                flags.append("Titer candidate lacks explicit culture or fermentation context in its supporting quotation.")
            else:
                titer = {
                    "original_value": _plain(titer_input.get("value")),
                    "original_unit": unit,
                    "value_g_l": round(value * multiplier, 9),
                    "metric": metric,
                    "model_metric": _plain(titer_input.get("metric")) or None,
                    "context": context,
                    "quote": quote,
                    "metric_normalized_from_source_context": metric_was_normalized,
                }

    other_measurements = raw.get("other_measurements") or []
    validated_measurements = []
    if not isinstance(other_measurements, list):
        flags.append("Other measurements did not match the required list schema.")
        other_measurements = []
    for measurement in other_measurements:
        if not isinstance(measurement, dict):
            flags.append("An invalid measurement entry was omitted.")
            continue
        quote = _plain(measurement.get("quote")) or None
        if not _quote_is_supported(quote, source_text):
            flags.append("A measurement was omitted because its quotation was not found verbatim in the supplied source.")
            continue
        validated_measurements.append({
            "metric": _plain(measurement.get("metric")) or "unspecified",
            "value": _plain(measurement.get("value")) or None,
            "unit": _plain(measurement.get("unit")) or None,
            "context": _plain(measurement.get("context")) or None,
            "quote": quote,
        })

    if len(validated_measurements) > 1:
        comparable = {(m["metric"], m["value"], m["unit"]) for m in validated_measurements}
        if len(comparable) > 1:
            flags.append("Multiple reported measurements need human review to confirm their contexts and comparability.")

    result = {
        "pmid": str(paper.get("pmid", "")),
        "title": paper.get("title", ""),
        "url": paper.get("url", ""),
        "classification": classification,
        "relevance_reason": _plain(raw.get("relevance_reason")) or "No model explanation was provided.",
        "target_protein": target_protein,
        "production_host": production_host,
        "protein_origin": protein_origin,
        "experimental_cell_model": cell_model,
        "titer": titer,
        "scale": scale,
        "other_measurements": validated_measurements,
        "limitations": raw.get("limitations") if isinstance(raw.get("limitations"), list) else [],
        "validation_flags": list(dict.fromkeys(flags)),
        "missing_reasons": [],
        "evidence_source": paper.get("evidence_source", "PubMed abstract"),
        "source_url": paper.get("source_url", paper.get("url", "")),
        "license": paper.get("license"),
        "status": "validated" if not flags else "needs_review",
    }
    if classification != "irrelevant":
        if not production_host["value"]:
            result["missing_reasons"].append("No microbial production host was validated from a supporting quotation.")
        if titer["value_g_l"] is None:
            result["missing_reasons"].append("No supported target-protein concentration in culture or fermentation broth was validated as titer.")
        if not scale["value"]:
            result["missing_reasons"].append("The fermentation scale or working volume was not stated in the supplied evidence.")
    return result
