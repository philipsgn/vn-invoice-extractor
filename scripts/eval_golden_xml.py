# -*- coding: utf-8 -*-
"""
Reproducible Evaluation CLI for VNExtract XML TT78 Deterministic Parser & Rule Pack 2026 (Fixture Proof Only).

Usage:
    python scripts/eval_golden_xml.py
"""

import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree as ET

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.rules.rule_pack import evaluate_vat_input_non_cash, evaluate_vat_treatment
from src.services.hddt_xml_parser import HDDTXMLParser

GOLDEN_DIR = PROJECT_ROOT / "data" / "samples" / "golden_test_set"
MANIFEST_PATH = GOLDEN_DIR / "expected_golden.json"
TRACKED_FIELDS = (
    "invoice_number",
    "seller_mst",
    "invoice_date",
    "total_amount_before_tax",
    "vat_amount",
    "total_amount",
)


def _extract_raw_tsuat(xml_bytes: bytes) -> Optional[str]:
    try:
        root = ET.fromstring(xml_bytes.decode("utf-8", errors="replace"))
        for el in root.iter():
            local = el.tag.split("}")[-1] if "}" in el.tag else el.tag
            if local == "TSuat" and el.text and el.text.strip():
                return el.text.strip()
    except Exception:
        return None
    return None


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def run_eval(manifest_path: Path = MANIFEST_PATH) -> Dict[str, Any]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    samples = data.get("samples", [])
    parser = HDDTXMLParser()

    field_hits = {f: 0 for f in TRACKED_FIELDS}
    rule_hits = 0
    sha_hits = 0
    latencies_ms: List[float] = []
    details: List[Dict[str, Any]] = []

    for item in samples:
        xml_path = manifest_path.parent / item["file"]
        xml_bytes = xml_path.read_bytes().replace(b"\r\n", b"\n")
        actual_sha256 = hashlib.sha256(xml_bytes).hexdigest()
        expected_sha256 = item.get("sha256")
        sha_ok = (expected_sha256 is None) or (actual_sha256 == expected_sha256)
        if sha_ok:
            sha_hits += 1

        t0 = time.perf_counter()
        inv = parser.parse_file(str(xml_path))
        rule_res = evaluate_vat_input_non_cash(
            inv.total_amount,
            inv.invoice_date,
            has_valid_non_cash_proof=bool(item.get("has_valid_non_cash_proof", False)),
            is_cash_deposit_excluded=bool(item.get("is_cash_deposit_excluded", False)),
            is_deferred_payment=bool(item.get("is_deferred_payment", False)),
            payment_due_date=item.get("payment_due_date"),
            evaluation_date=item.get("evaluation_date"),
        )
        raw_tsuat = _extract_raw_tsuat(xml_bytes)
        items_desc = " ".join(li.name for li in inv.line_items)
        vat_treat_res = evaluate_vat_treatment(
            inv.vat_amount,
            raw_tsuat if raw_tsuat is not None else inv.vat_rate,
            inv.seller_name or "",
            items_desc,
            inv.invoice_date,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        latencies_ms.append(elapsed_ms)

        expected_fields = item["expected_fields"]
        mismatches = {}
        for f in TRACKED_FIELDS:
            actual_val = getattr(inv, f, None)
            exp_val = expected_fields.get(f)
            if isinstance(exp_val, float):
                matched = actual_val is not None and abs(float(actual_val) - exp_val) < 1e-6
            else:
                matched = actual_val == exp_val
            if matched:
                field_hits[f] += 1
            else:
                mismatches[f] = {"expected": exp_val, "actual": actual_val}

        actual_rule = rule_res.get("status")
        expected_rule = item.get("expected_vat_non_cash_status")
        expected_trigger = item.get("expected_trigger")
        expected_version = item.get("expected_rule_version")
        expected_vat_treat = item.get("expected_vat_treatment")

        status_ok = actual_rule == expected_rule
        trigger_ok = (expected_trigger is None) or (rule_res.get("trigger") == expected_trigger)
        version_ok = (expected_version is None) or (rule_res.get("version") == expected_version)
        vat_treat_ok = (
            (expected_vat_treat is None)
            or (vat_treat_res.get("vat_treatment") == expected_vat_treat)
        )
        rule_ok = status_ok and trigger_ok and version_ok and vat_treat_ok
        if rule_ok:
            rule_hits += 1

        details.append({
            "file": item["file"],
            "sha256_matched": sha_ok,
            "latency_ms": elapsed_ms,
            "mismatches": mismatches,
            "rule_status": actual_rule,
            "rule_trigger": rule_res.get("trigger"),
            "rule_version": rule_res.get("version"),
            "vat_treatment": vat_treat_res.get("vat_treatment"),
            "rule_matched": rule_ok,
        })

    n = len(samples)
    field_exact_match = {
        f: round(field_hits[f] / n, 4) if n else 0.0 for f in TRACKED_FIELDS
    }
    overall_field_acc = (
        round(sum(field_hits.values()) / (n * len(TRACKED_FIELDS)), 4) if n else 0.0
    )
    rule_acc = round(rule_hits / n, 4) if n else 0.0
    sha_acc = round(sha_hits / n, 4) if n else 0.0

    return {
        "dataset": data.get("dataset"),
        "version": data.get("version"),
        "source": data.get("source"),
        "scope": "xml_tt78_parser_and_rule_pack_fixture_proof_only",
        "latency_note": f"n={n} synthetic fixture smoke-test only, not SLA",
        "sample_count": n,
        "sha256_integrity_rate": sha_acc,
        "field_exact_match": field_exact_match,
        "overall_field_exact_match": overall_field_acc,
        "rule_verdict_accuracy": rule_acc,
        "latency_ms": {
            "p50": _percentile(latencies_ms, 50),
            "p95": _percentile(latencies_ms, 95),
        },
        "details": details,
        "all_passed": sha_acc == 1.0 and overall_field_acc == 1.0 and rule_acc == 1.0 and n > 0,
    }


if __name__ == "__main__":
    report = run_eval()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["all_passed"] else 1)
