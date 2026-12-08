"""Canonical invoice dates without discarding unparseable source evidence."""
from datetime import date, datetime
import json
from typing import Any, Dict


def normalize_invoice_date(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    if not isinstance(value, str):
        return value
    text = value.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    # Do not guess a valid date for missing/invalid evidence.
    return value


def normalize_extraction_date(extraction: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(extraction)
    raw = result.get("invoice_date")
    normalized = normalize_invoice_date(raw)
    if raw != normalized:
        raw_json = result.get("raw_json") or "{}"
        try:
            source = json.loads(raw_json)
        except (ValueError, TypeError):
            source = {"source_raw_json": raw_json}
        if not isinstance(source, dict):
            source = {"source_raw_json": source}
        source["invoice_date_provenance"] = {"raw": raw, "normalized": normalized}
        result["raw_json"] = json.dumps(source, ensure_ascii=False, default=str)
        result["invoice_date"] = normalized
    return result
