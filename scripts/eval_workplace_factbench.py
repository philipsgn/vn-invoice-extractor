# -*- coding: utf-8 -*-
"""
WorkplaceFactBench-VN mini Evaluator CLI (MVP 2B / ADR-031).
==============================================================
Runs reference-grounded Workslop Guard verification strictly offline on an
isolated temporary SQLite database (never mutates production `data/app.db` or
`data/storage`) and reports RQ1 (verdict + localization quality) and RQ2
(wall latency, automated review-write latency, and sampled peak RSS).

Usage:
    python scripts/eval_workplace_factbench.py --split all --output eval_all.json
"""
import argparse
import gc
import hashlib
import json
import math
import os
import random
import re
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "inference" / "web_app") not in sys.path:
    sys.path.insert(1, str(PROJECT_ROOT / "inference" / "web_app"))

import psutil
import src.database as db_mod
import src.services.storage as storage_mod
from src.verification.workslop_service import WorkslopVerificationService

DEFAULT_DATASET_DIR = PROJECT_ROOT / "data" / "benchmarks" / "workplace_factbench_vn_mini"
VERDICTS = ("Supported", "Contradicted", "Unverified")
_EVALUATION_LOCK = threading.Lock()
_OFFLINE_ENV = {
    "PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION": "python",
    "OMP_NUM_THREADS": "2",
    "MKL_NUM_THREADS": "2",
    "OPENBLAS_NUM_THREADS": "2",
    "NUMEXPR_NUM_THREADS": "2",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "GEMINI_API_KEY": "",
}


def _offline_evaluation(evaluator):
    @wraps(evaluator)
    def run(*args, **kwargs):
        with _EVALUATION_LOCK, patch.dict(os.environ, _OFFLINE_ENV):
            return evaluator(*args, **kwargs)

    return run


def _rss_mb() -> float:
    return psutil.Process().memory_info().rss / (1024.0 * 1024.0)


def _normalize_text(text: str) -> str:
    return " ".join(str(text or "").strip().rstrip(".").lower().split())


def _resolve_dataset_paths(dataset_arg: Optional[str]) -> Tuple[Path, Path]:
    target = Path(dataset_arg).expanduser() if dataset_arg else DEFAULT_DATASET_DIR
    if not target.exists():
        raise FileNotFoundError(f"Dataset path not found: {target}")

    if target.is_dir():
        manifest_path = target / "manifest.json"
        if not manifest_path.is_file():
            manifest_path = target / "dataset.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Missing manifest.json / dataset.json in {target}")
        base_dir = target
    else:
        manifest_path = target
        base_dir = target.parent

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sc_rel = manifest.get("scenarios_file") or "scenarios.jsonl"
    scenarios_path = Path(sc_rel)
    if not scenarios_path.is_absolute():
        scenarios_path = base_dir / sc_rel
    if not scenarios_path.is_file():
        raise FileNotFoundError(f"Missing scenarios file: {scenarios_path}")
    return manifest_path, scenarios_path


def _load_dataset(manifest_path: Path, scenarios_path: Path, split: str) -> Tuple[Dict[str, Any], str, List[Dict[str, Any]]]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_bytes = scenarios_path.read_bytes()
    actual_hash = hashlib.sha256(raw_bytes).hexdigest()
    expected_hash = str(manifest.get("dataset_hash") or "").strip()
    if actual_hash != expected_hash:
        raise ValueError(f"Dataset hash mismatch: manifest={expected_hash}, actual={actual_hash}")

    all_scenarios: List[Dict[str, Any]] = []
    for idx, line in enumerate(raw_bytes.decode("utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        obj = json.loads(stripped)
        if not isinstance(obj, dict):
            raise ValueError(f"Line {idx} in {scenarios_path} is not a JSON object")
        all_scenarios.append(obj)

    families = {"dev": set(), "test": set()}
    labels = {"dev": set(), "test": set()}
    for sc in all_scenarios:
        group = sc.get("split")
        family = sc.get("source_family")
        if group not in families or not isinstance(family, str) or not family.strip():
            raise ValueError(f"Invalid split/source_family in {sc.get('scenario_id')}")
        families[group].add(family)
        refs = sc.get("reference_documents") or []
        if not refs or any(type(ref.get("source_version")) is not int or ref["source_version"] < 1 for ref in refs):
            raise ValueError(f"Missing positive source_version in {sc.get('scenario_id')}")
        labels[group].update(claim["gold_verdict"] for claim in sc.get("gold_claims", []))
    if families["dev"] & families["test"]:
        raise ValueError("source_family overlaps between dev and test")
    if any(found != set(VERDICTS) for found in labels.values()):
        raise ValueError("Each split must cover exactly the three benchmark verdicts")

    if split == "all":
        selected = all_scenarios
    else:
        selected = [sc for sc in all_scenarios if sc.get("split") == split]
    if not selected:
        raise ValueError(f"No scenarios matched split='{split}' in {scenarios_path}")
    return manifest, actual_hash, selected


def _seed_benchmark_scenario(ws_id: str, sc: Dict[str, Any]) -> Tuple[str, List[str], str]:
    ref_ids: List[str] = []
    for rdoc in sc.get("reference_documents") or []:
        doc_id = str(rdoc["doc_id"])
        target_ver = max(1, int(rdoc.get("source_version") or 1))
        doc_type = str(rdoc.get("doc_type") or "docx_knowledge")
        filename = str(rdoc.get("filename") or f"{doc_id}.json")
        invoice_type = str(rdoc.get("invoice_type") or "TAI_LIEU_NOI_BO")
        invoice_date = str(rdoc.get("invoice_date") or "2026-03-31")
        raw_json = rdoc.get("content") if isinstance(rdoc.get("content"), dict) else {}
        net_amt = float(rdoc.get("net_amount") or 0.0)
        vat_amt = float(rdoc.get("vat_amount") or 0.0)
        total_amt = float(rdoc.get("total_amount") or 0.0)
        line_items = rdoc.get("line_items") or []

        with db_mod.get_db_cursor(commit=True) as cur:
            cur.execute(
                """
                INSERT INTO documents (
                    id, workspace_id, filename, file_path, file_size,
                    mime_type, file_hash, doc_type, page_count, status
                ) VALUES (?, ?, ?, '', 0, 'application/json', ?, ?, 1, 'needs_review')
                """,
                (
                    doc_id,
                    ws_id,
                    filename,
                    hashlib.sha256(f"{ws_id}:{doc_id}".encode("utf-8")).hexdigest(),
                    doc_type,
                ),
            )
            current_ext_id = ""
            for ver in range(1, target_ver + 1):
                is_cur = 1 if ver == target_ver else 0
                ext_id = f"ext_{uuid.uuid4().hex[:10]}"
                if is_cur:
                    current_ext_id = ext_id
                ver_raw = raw_json if is_cur else {"paragraphs": [f"Phiên bản nháp v{ver} chưa phát hành chính thức."]}
                cur.execute(
                    """
                    INSERT INTO extractions (
                        id, document_id, version, is_current, engine, invoice_type,
                        invoice_date, vendor_name, vendor_tax_id,
                        net_amount, vat_amount, total_amount, raw_json
                    ) VALUES (?, ?, ?, ?, 'factbench_seed', ?, ?, '', '', ?, ?, ?, ?)
                    """,
                    (
                        ext_id,
                        doc_id,
                        ver,
                        is_cur,
                        invoice_type,
                        invoice_date,
                        net_amt if is_cur else 0.0,
                        vat_amt if is_cur else 0.0,
                        total_amt if is_cur else 0.0,
                        json.dumps(ver_raw, ensure_ascii=False),
                    ),
                )
            for idx, it in enumerate(line_items, start=1):
                cur.execute(
                    """
                    INSERT INTO line_items (
                        id, extraction_id, line_no, description, unit,
                        quantity, unit_price, total_amount, vat_amount
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"li_{uuid.uuid4().hex[:8]}",
                        current_ext_id,
                        it.get("line_no", idx),
                        it["description"],
                        it.get("unit", "Goi"),
                        float(it.get("quantity", 1.0)),
                        float(it.get("unit_price", it.get("total_amount", 0.0))),
                        float(it.get("total_amount", 0.0)),
                        float(it.get("vat_amount", 0.0)),
                    ),
                )
        ref_ids.append(doc_id)

    draft_obj = sc.get("draft_document") or {}
    draft_doc_id = str(draft_obj["doc_id"])
    draft_text = str(draft_obj.get("text") or draft_obj.get("content", {}).get("full_text", ""))
    draft_ext_id = f"ext_{uuid.uuid4().hex[:10]}"
    with db_mod.get_db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO documents (
                id, workspace_id, filename, file_path, file_size,
                mime_type, file_hash, doc_type, page_count, status
            ) VALUES (?, ?, ?, '', 0, 'application/pdf', ?, 'pdf_knowledge', 1, 'needs_review')
            """,
            (
                draft_doc_id,
                ws_id,
                f"{draft_doc_id}.pdf",
                hashlib.sha256(f"{ws_id}:{draft_doc_id}".encode("utf-8")).hexdigest(),
            ),
        )
        cur.execute(
            """
            INSERT INTO extractions (
                id, document_id, version, is_current, engine, invoice_type,
                invoice_date, raw_json
            ) VALUES (?, ?, 1, 1, 'factbench_seed', 'TAI_LIEU_NOI_BO', '2026-03-31', ?)
            """,
            (draft_ext_id, draft_doc_id, json.dumps({"full_text": draft_text}, ensure_ascii=False)),
        )

    return draft_doc_id, ref_ids, draft_text


def _align_claims(gold_claims, pred_claims):
    remaining = list(pred_claims)
    aligned = []
    for gc in gold_claims:
        g_norm = _normalize_text(gc.get("claim_text", ""))
        matched: Optional[Dict[str, Any]] = None
        for p_idx, pc in enumerate(remaining):
            if _normalize_text(pc.get("claim_text", "")) == g_norm:
                matched = remaining.pop(p_idx)
                break
        aligned.append((gc, matched))
    return aligned + [(None, pred) for pred in remaining]


def _is_localized_match(gold: Dict[str, Any], pred: Optional[Dict[str, Any]]) -> bool:
    gold_doc = gold.get("gold_source_doc_id")
    gold_kind = gold.get("gold_locator_kind")
    if pred is None:
        return False
    evs = pred.get("evidences") or []
    if not gold_doc:
        # Unverified (INSUFFICIENT_EVIDENCE): expected empty or non-misattributed primary
        return len(evs) == 0 and pred.get("verdict") == "Unverified"
    for ev in evs:
        ev_doc = ev.get("source_document_id") or ev.get("document_id")
        if ev_doc != gold_doc:
            continue
        loc = ev.get("locator") or {}
        if not gold_kind or loc.get("kind") == gold_kind:
            return True
    return False


def _compute_rq1(records) -> Dict[str, Any]:
    total = len(records)
    per_verdict: Dict[str, Dict[str, Any]] = {}
    total_tp = 0
    total_pred = 0
    total_gold = 0
    loc_hits = 0

    for v in VERDICTS:
        support = sum(1 for g, _ in records if (g or {}).get("gold_verdict") == v)
        tp = sum(1 for g, p in records if (g or {}).get("gold_verdict") == v and (p or {}).get("verdict") == v)
        fp = sum(1 for g, p in records if (g or {}).get("gold_verdict") != v and (p or {}).get("verdict") == v)
        total_tp += tp
        total_pred += tp + fp
        total_gold += support
        precision = (tp / (tp + fp)) if (tp + fp) > 0 else 0.0
        recall = (tp / support) if support > 0 else 0.0
        f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        accuracy = (tp / support) if support > 0 else 0.0
        per_verdict[v] = {
            "accuracy": round(accuracy, 6),
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
            "support": support,
        }

    loc_total = 0
    for g, p in records:
        if g and g.get("gold_source_doc_id"):
            loc_total += 1
            if _is_localized_match(g, p):
                loc_hits += 1

    overall_accuracy = round((total_tp / total) if total > 0 else 0.0, 6)
    macro_f1 = round(sum(per_verdict[v]["f1"] for v in VERDICTS) / 3.0, 6)

    # Error breakdown by gold_reason_code + Selective NLI routing rate
    err_stats: Dict[str, Dict[str, Any]] = {}
    nli_candidates = 0
    for g, p in records:
        if p and p.get("verdict") == "Unverified" and p.get("normalized_value") is None:
            nli_candidates += 1
        if not g:
            continue
        rc = str(g.get("gold_reason_code") or "OTHER")
        bucket = err_stats.setdefault(rc, {"support": 0, "correct": 0, "accuracy": 0.0})
        bucket["support"] += 1
        if (p or {}).get("verdict") == g["gold_verdict"]:
            bucket["correct"] += 1
    for rc, b in err_stats.items():
        b["accuracy"] = round(b["correct"] / b["support"], 6) if b["support"] > 0 else 0.0

    return {
        "overall_accuracy": overall_accuracy,
        "macro_f1": macro_f1,
        "micro_f1": round(2 * total_tp / (total_gold + total_pred), 6) if total_gold + total_pred else 0.0,
        "localization_accuracy": round((loc_hits / loc_total) if loc_total > 0 else 0.0, 6),
        "per_verdict": per_verdict,
        "error_breakdown": err_stats,
        "ambiguous_nli_candidate_rate": round((nli_candidates / total) if total > 0 else 0.0, 6),
    }


def _compute_doc_level_metrics(scenario_pairs: List[Tuple[Dict[str, Any], List[Tuple[Any, Any]]]]) -> Dict[str, Any]:
    """Document-level workslop detection F1 (whether draft contains >=1 Contradicted claim)."""
    tp = fp = fn = tn = 0
    for sc, aligned in scenario_pairs:
        gold_dirty = any((g or {}).get("gold_verdict") == "Contradicted" for g, _ in aligned if g)
        pred_dirty = any((p or {}).get("verdict") == "Contradicted" for _, p in aligned if p)
        if gold_dirty and pred_dirty:
            tp += 1
        elif not gold_dirty and pred_dirty:
            fp += 1
        elif gold_dirty and not pred_dirty:
            fn += 1
        else:
            tn += 1
    prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return {
        "precision": round(prec, 6),
        "recall": round(rec, 6),
        "f1": round(f1, 6),
        "support_workslop_docs": tp + fn,
    }


def _bootstrap_ci(
    scenario_pairs: List[Tuple[Dict[str, Any], List[Tuple[Any, Any]]]],
    n_resamples: int,
    seed: int,
) -> Dict[str, Any]:
    if n_resamples <= 0 or not scenario_pairs:
        return {}
    rng = random.Random(seed)
    n = len(scenario_pairs)
    macro_f1_vals = []
    acc_vals = []
    loc_vals = []
    for _ in range(n_resamples):
        sample_records = []
        for _idx in range(n):
            _, aligned = scenario_pairs[rng.randrange(n)]
            sample_records.extend(aligned)
        rq = _compute_rq1(sample_records)
        macro_f1_vals.append(rq["macro_f1"])
        acc_vals.append(rq["overall_accuracy"])
        loc_vals.append(rq["localization_accuracy"])

    def _pct_bounds(vals: List[float]) -> List[float]:
        s = sorted(vals)
        lo = s[max(0, int(0.025 * len(s)))]
        hi = s[min(len(s) - 1, int(0.975 * len(s)))]
        return [round(lo, 6), round(hi, 6)]

    return {
        "resamples": n_resamples,
        "macro_f1_ci95": _pct_bounds(macro_f1_vals),
        "overall_accuracy_ci95": _pct_bounds(acc_vals),
        "localization_accuracy_ci95": _pct_bounds(loc_vals),
    }


@_offline_evaluation
def evaluate(
    split: str,
    dataset_arg: Optional[str],
    *,
    ablation: str = "full",
    retrieval: str = "bm25",
    selective_nli: bool = False,
    ignore_ram_guard: bool = False,
    bootstrap: int = 0,
) -> Dict[str, Any]:
    manifest_path, scenarios_path = _resolve_dataset_paths(dataset_arg)
    manifest, actual_hash, selected_scenarios = _load_dataset(manifest_path, scenarios_path, split)

    orig_db_path = db_mod.DB_PATH
    orig_db_env = os.environ.get("VN_INVOICE_DB_PATH")
    orig_storage_dir = storage_mod.BASE_STORAGE_DIR

    peak_rss_mb = _rss_mb()
    stop_evt = threading.Event()

    def _sample_rss() -> None:
        nonlocal peak_rss_mb
        while not stop_evt.wait(0.005):
            cur_rss = _rss_mb()
            if cur_rss > peak_rss_mb:
                peak_rss_mb = cur_rss

    sampler = threading.Thread(target=_sample_rss, daemon=True)

    import src.verification.claim_extractor as ce_mod
    import src.verification.evidence_store as ev_mod
    import src.verification.numeric_table_checker as ntc_mod
    import src.verification.workslop_service as ws_mod

    orig_parse = ev_mod.parse_vn_numeric_with_unit
    orig_ce_parse = ce_mod.parse_vn_numeric_with_unit
    orig_ntc_parse = ntc_mod.parse_vn_numeric_with_unit
    orig_ws_parse = ws_mod.parse_vn_numeric_with_unit
    orig_units_compat = ntc_mod._units_compatible
    orig_num_align = ntc_mod.numeric_alignment
    orig_ev_search = ev_mod.EvidenceStore.search
    orig_search_descriptor = ev_mod.EvidenceStore.__dict__["search"]
    orig_avail_ram = ws_mod._get_available_ram_mb
    owned_embedder = None
    prior_embedder = None
    torch_threads = None
    nli_status = "no_candidate" if selective_nli else "not_requested"
    nli_calls = 0
    nli_upgraded = 0
    nli_elapsed_ms = 0.0

    sampler.start()
    try:
        if retrieval in ("native_rrf", "e5_rrf"):
            from src.rag.embedder import LocalCPUEmbedder

            if retrieval == "e5_rrf":
                prior_embedder = LocalCPUEmbedder._instance
                owned_embedder = LocalCPUEmbedder()
                LocalCPUEmbedder._instance = owned_embedder
        if ignore_ram_guard and (retrieval == "e5_rrf" or selective_nli):
            ws_mod._get_available_ram_mb = lambda: 4096.0
        if ablation == "no_unit_norm":
            def _ablated_parse(raw_val: Any):
                return orig_parse(raw_val, normalize_units=False)

            ev_mod.parse_vn_numeric_with_unit = _ablated_parse
            ce_mod.parse_vn_numeric_with_unit = _ablated_parse
            ntc_mod.parse_vn_numeric_with_unit = _ablated_parse
            ws_mod.parse_vn_numeric_with_unit = _ablated_parse
            ntc_mod._units_compatible = lambda _c, _e: (True, "")
        elif ablation == "no_table_align":
            # Ablate entity/header/column/period table alignment (keep coarse lexical match only)
            def _ablated_align(claim: Dict[str, Any], evidence: Dict[str, Any]) -> bool:
                if evidence.get("unit_type") == "table_row":
                    return False
                c_toks = {t.lower() for t in re.findall(r"[0-9a-zA-ZÀ-ỹ]+", str(claim.get("claim_text") or "")) if len(t) >= 3}
                e_toks = {t.lower() for t in re.findall(r"[0-9a-zA-ZÀ-ỹ]+", f"{evidence.get('header_path') or ''} {evidence.get('text_content') or ''}") if len(t) >= 3}
                return bool(c_toks & e_toks)

            ntc_mod.numeric_alignment = _ablated_align

        if retrieval == "native_rrf":
            # Offline RRF combining BM25 with LocalCPUEmbedder's deterministic 384D Dense Semantic Projector
            import numpy as np

            projector = LocalCPUEmbedder()

            def _native_rrf_search(workspace_id, reference_manifest, query, top_k=8, use_embedding_rrf=False, claim=None):
                hits, _mode = orig_ev_search(workspace_id, reference_manifest, query, top_k=max(top_k * 2, 16), use_embedding_rrf=False, claim=claim)
                if not hits:
                    return hits, "fts5_bm25+native_rrf"
                q_vec = projector._dense_semantic_project([query])[0]
                p_vecs = projector._dense_semantic_project([f"{h.get('header_path', '')} {h.get('text_content', '')}" for h in hits])
                sims = np.dot(p_vecs, q_vec)
                emb_order = sorted(range(len(hits)), key=lambda i: float(sims[i]), reverse=True)
                emb_rank = {hits[idx]["id"]: r for r, idx in enumerate(emb_order, start=1)}
                rrf_k = 60.0
                reranked = []
                for b_rank, h in enumerate(hits, start=1):
                    hc = dict(h)
                    e_r = emb_rank.get(hc["id"], len(hits) + 1)
                    hc["score"] = round((1.0 / (rrf_k + b_rank)) + (1.0 / (rrf_k + e_r)), 6)
                    hc["retrieval_method"] = "fts5_bm25+native_rrf"
                    reranked.append(hc)
                reranked.sort(key=lambda x: x["score"], reverse=True)
                budget = len(hits) if claim and claim.get("normalized_value") is not None else top_k
                return ev_mod.EvidenceStore._ranked(reranked, budget), "fts5_bm25+native_rrf"

            ev_mod.EvidenceStore.search = classmethod(lambda cls, *a, **kw: _native_rrf_search(*a, **kw))

        with tempfile.TemporaryDirectory(prefix="vn_factbench_eval_") as tmp_dir:
            try:
                tmp_root = Path(tmp_dir)
                tmp_db = tmp_root / "factbench.db"
                tmp_storage = tmp_root / "storage"
                tmp_storage.mkdir(parents=True, exist_ok=True)

                db_mod.reset_connection()
                db_mod.DB_PATH = tmp_db
                os.environ["VN_INVOICE_DB_PATH"] = str(tmp_db)
                storage_mod.BASE_STORAGE_DIR = tmp_storage
                db_mod.run_migrations()

                bench_uid = f"usr_{uuid.uuid4().hex[:8]}"
                ws_id = f"ws_{uuid.uuid4().hex[:8]}"
                with db_mod.get_db_cursor(commit=True) as cur:
                    cur.execute(
                        "INSERT INTO users (id, email, password_hash, full_name, role) VALUES (?, ?, 'h', 'FactBench Evaluator', 'accountant')",
                        (bench_uid, f"{bench_uid}@vnextract.local"),
                    )
                    cur.execute(
                        "INSERT INTO workspaces (id, name, slug, owner_id) VALUES (?, ?, ?, ?)",
                        (ws_id, f"FactBench-{split}", ws_id, bench_uid),
                    )

                all_claim_pairs = []
                scenario_pairs = []
                scenario_latencies_ms: List[float] = []
                scenario_reports: List[Dict[str, Any]] = []
                triage_elapsed_ms = 0.0
                nli_queue = []

                for sc in selected_scenarios:
                    draft_doc_id, ref_ids, draft_text = _seed_benchmark_scenario(ws_id, sc)

                    t0 = time.perf_counter()
                    run_res = WorkslopVerificationService.run_verification(
                        ws_id,
                        draft_doc_id,
                        ref_ids,
                        created_by=bench_uid,
                        draft_text_override=draft_text,
                        use_embedding_rrf=(retrieval == "e5_rrf"),
                        use_selective_nli=False,
                        force_rerun=(ablation != "full" or retrieval != "bm25"),
                    )
                    mode = run_res["retrieval_mode"]
                    if retrieval == "native_rrf":
                        if mode != "fts5_bm25+native_rrf":
                            raise RuntimeError(f"Scenario {sc['scenario_id']} used {mode}, expected fts5_bm25+native_rrf")
                    elif retrieval == "e5_rrf":
                        if set(mode.split(",")) - {"fts5_bm25+e5_rrf", "fts5_bm25"}:
                            raise RuntimeError(f"Scenario {sc['scenario_id']} used unexpected mode {mode}")
                    else:
                        if mode != "fts5_bm25":
                            raise RuntimeError(f"Scenario {sc['scenario_id']} used {mode}, expected fts5_bm25")
                    actual_versions = {r["document_id"]: r["source_version"] for r in run_res["reference_manifest"]}
                    expected_versions = {r["doc_id"]: r["source_version"] for r in sc["reference_documents"]}
                    if actual_versions != expected_versions:
                        raise RuntimeError(f"Source version drift in {sc['scenario_id']}")
                    sc_ms = max(0.01, (time.perf_counter() - t0) * 1000.0)
                    scenario_latencies_ms.append(sc_ms)

                    pred_claims = run_res.get("claims") or []
                    if selective_nli:
                        for pc in pred_claims:
                            if pc.get("verdict") == "Unverified" and pc.get("normalized_value") is None:
                                nli_queue.append((pc, actual_versions))

                    t_tri0 = time.perf_counter()
                    triaged = 0
                    for pc in pred_claims:
                        if pc.get("verdict") in ("Contradicted", "Unverified"):
                            target_status = "needs_edit" if pc["verdict"] == "Contradicted" else "dismissed"
                            WorkslopVerificationService.submit_claim_review(
                                ws_id,
                                pc["id"],
                                review_status=target_status,
                                review_note="FactBench triage timing probe",
                                reviewed_by=bench_uid,
                            )
                            triaged += 1
                    if triaged == 0 and pred_claims:
                        WorkslopVerificationService.submit_claim_review(
                            ws_id,
                            pred_claims[0]["id"],
                            review_status="confirmed",
                            review_note="FactBench triage timing probe",
                            reviewed_by=bench_uid,
                        )
                    triage_elapsed_ms += max(0.005, (time.perf_counter() - t_tri0) * 1000.0)

                    aligned = _align_claims(sc.get("gold_claims") or [], pred_claims)
                    all_claim_pairs.extend(aligned)
                    scenario_pairs.append((sc, aligned))
                    sc_correct = sum(1 for g, p in aligned if g and (p or {}).get("verdict") == g["gold_verdict"])

                    scenario_reports.append({
                        "scenario_id": sc["scenario_id"],
                        "split": sc["split"],
                        "source_family": sc["source_family"],
                        "domain": sc.get("domain", ""),
                        "run_id": run_res.get("run_id") or run_res["id"],
                        "retrieval_mode": mode,
                        "reference_manifest": run_res.get("reference_manifest", []),
                        "gold_claims_count": len(sc.get("gold_claims") or []),
                        "predicted_claims_count": len(pred_claims),
                        "correct_claims": sc_correct,
                        "latency_ms": round(sc_ms, 3),
                    })

                # Release E5 embedder before loading Selective NLI sequentially to fit Core i3 RAM
                if owned_embedder is not None:
                    if owned_embedder._hf_model is not None:
                        import torch
                        torch_threads = torch.get_num_threads()
                    LocalCPUEmbedder._instance = prior_embedder
                    owned_embedder.unload()
                    owned_embedder = None

                if selective_nli and nli_queue and ws_mod._get_available_ram_mb() < ws_mod.NLI_MIN_FREE_RAM_MB:
                    nli_status = "ram_guard_triggered"
                elif selective_nli and nli_queue:
                    import torch
                    torch.set_num_threads(2)
                    torch_threads = torch.get_num_threads()
                    from transformers import AutoModelForSequenceClassification, AutoTokenizer
                    from src.jobs.queue import inference_lock

                    nli_name = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"
                    t_nli0 = time.perf_counter()
                    nli_status = "no_grounded_premise"
                    nli_tok = nli_mod = None
                    with inference_lock:
                        try:
                            nli_tok = AutoTokenizer.from_pretrained(nli_name, local_files_only=True)
                            nli_mod = AutoModelForSequenceClassification.from_pretrained(nli_name, local_files_only=True)
                            nli_mod.eval()
                            id2l = {int(k): str(v).lower() for k, v in nli_mod.config.id2label.items()}
                            for pc, reference_versions in nli_queue:
                                premise_evs = [
                                    ev for ev in pc.get("evidences") or []
                                    if reference_versions.get(ev["source_document_id"]) == ev["source_version"]
                                    and ev.get("locator", {}).get("kind")
                                    and str(ev.get("excerpt") or "").strip()
                                ]
                                if not premise_evs:
                                    continue
                                nli_status = "ran"
                                nli_calls += 1
                                best_ent = 0.0
                                best_con = 0.0
                                with torch.inference_mode():
                                    for pev in premise_evs[:3]:
                                        prem = pev["excerpt"].strip()
                                        enc = nli_tok(prem, pc["claim_text"], truncation=True, max_length=256, return_tensors="pt")
                                        probs = torch.softmax(nli_mod(**enc).logits[0], dim=-1).tolist()
                                        scores = {id2l[idx]: probs[idx] for idx in range(len(probs))}
                                        ent_p = float(scores.get("entailment", 0.0))
                                        con_p = float(scores.get("contradiction", 0.0))
                                        if ent_p > best_ent:
                                            best_ent = ent_p
                                            ent_evidence = pev
                                        if con_p > best_con:
                                            best_con = con_p
                                            con_evidence = pev
                                if best_con >= 0.70 and best_con > best_ent:
                                    pc["verdict"] = "Contradicted"
                                    pc["reason_code"] = "SELECTIVE_NLI_CONTRADICTED"
                                    pc["evidences"] = [dict(con_evidence, relation="contradicts")]
                                    nli_upgraded += 1
                                elif best_ent >= 0.70 and best_ent > best_con:
                                    pc["verdict"] = "Supported"
                                    pc["reason_code"] = "SELECTIVE_NLI_ENTAILED"
                                    pc["evidences"] = [dict(ent_evidence, relation="supports")]
                                    nli_upgraded += 1
                        finally:
                            del nli_mod, nli_tok
                            gc.collect()
                    nli_elapsed_ms = round((time.perf_counter() - t_nli0) * 1000.0, 3)

                    # Recompute scenario-level correct counts after Selective NLI
                    for sr, (_sc_obj, aligned) in zip(scenario_reports, scenario_pairs):
                        sr["correct_claims"] = sum(1 for g, p in aligned if g and (p or {}).get("verdict") == g["gold_verdict"])
            finally:
                db_mod.reset_connection()

    finally:
        ev_mod.parse_vn_numeric_with_unit = orig_parse
        ce_mod.parse_vn_numeric_with_unit = orig_ce_parse
        ntc_mod.parse_vn_numeric_with_unit = orig_ntc_parse
        ws_mod.parse_vn_numeric_with_unit = orig_ws_parse
        ntc_mod._units_compatible = orig_units_compat
        ntc_mod.numeric_alignment = orig_num_align
        ev_mod.EvidenceStore.search = orig_search_descriptor
        ws_mod._get_available_ram_mb = orig_avail_ram
        if owned_embedder is not None:
            LocalCPUEmbedder._instance = prior_embedder
            owned_embedder.unload()
        stop_evt.set()
        sampler.join()
        peak_rss_mb = max(peak_rss_mb, _rss_mb())
        db_mod.reset_connection()
        db_mod.DB_PATH = orig_db_path
        if orig_db_env is None:
            os.environ.pop("VN_INVOICE_DB_PATH", None)
        else:
            os.environ["VN_INVOICE_DB_PATH"] = orig_db_env
        storage_mod.BASE_STORAGE_DIR = orig_storage_dir

    total_ms = sum(scenario_latencies_ms)
    mean_ms = total_ms / len(scenario_latencies_ms)
    sorted_lat = sorted(scenario_latencies_ms)
    p95_idx = min(len(sorted_lat) - 1, max(0, math.ceil(0.95 * len(sorted_lat)) - 1))
    p95_ms = sorted_lat[p95_idx]

    rq1_data = _compute_rq1(all_claim_pairs)
    rq1_data["document_level"] = _compute_doc_level_metrics(scenario_pairs)
    if bootstrap > 0:
        rq1_data["bootstrap_ci_95"] = _bootstrap_ci(scenario_pairs, bootstrap, int(manifest.get("seed") or 20261129))

    mode_counts = Counter(scenario["retrieval_mode"] for scenario in scenario_reports)
    mode_label = ",".join(sorted({mode for key in mode_counts for mode in key.split(",")}))
    return {
        "dataset_version": str(manifest.get("dataset_version") or "workplace_factbench_vn_mini_v1.0"),
        "dataset_hash": actual_hash,
        "seed": int(manifest.get("seed") or 0),
        "split": split,
        "ablation": ablation,
        "retrieval_config": retrieval,
        "total_scenarios": len(selected_scenarios),
        "total_claims": sum(g is not None for g, _ in all_claim_pairs),
        "extra_predictions": sum(g is None for g, _ in all_claim_pairs),
        "missing_predictions": sum(p is None for _, p in all_claim_pairs),
        "use_embedding_rrf": bool(retrieval != "bm25"),
        "use_selective_nli": bool(selective_nli),
        "retrieval_mode": mode_label,
        "scenario_retrieval_mode_counts": dict(mode_counts),
        "runtime": {
            **({"torch_num_threads": torch_threads} if torch_threads is not None else {}),
            "omp_num_threads": os.environ.get("OMP_NUM_THREADS", "2"),
            "offline_only": True,
            "ram_guard_bypassed": bool(ignore_ram_guard and (retrieval == "e5_rrf" or selective_nli)),
        },
        "rq1": rq1_data,
        "rq2": {
            "total_verification_ms": round(total_ms, 3),
            "mean_verification_ms_per_scenario": round(mean_ms, 3),
            "p95_verification_ms": round(p95_ms, 3),
            "review_triage_ms": round(triage_elapsed_ms, 3),
            "nli_calls": nli_calls,
            "nli_status": nli_status,
            "nli_upgraded_claims": nli_upgraded,
            "nli_elapsed_ms": nli_elapsed_ms,
            "experimental_mean_ms_per_scenario": round((total_ms + nli_elapsed_ms) / len(scenario_latencies_ms), 3),
            "peak_rss_mb": round(peak_rss_mb, 2),
        },
        "scenarios": scenario_reports,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Workslop Guard on WorkplaceFactBench-VN (offline CPU).")
    parser.add_argument("--split", choices=("dev", "test", "all"), default="all", help="Dataset split to evaluate.")
    parser.add_argument("--dataset", default=None, help="Path to dataset directory or manifest JSON.")
    parser.add_argument("--ablation", choices=("full", "no_unit_norm", "no_table_align"), default="full", help="RQ2 ablation setting.")
    parser.add_argument("--retrieval", choices=("bm25", "native_rrf", "e5_rrf"), default="bm25", help="Offline retrieval mode.")
    parser.add_argument("--selective-nli", action="store_true", help="Run offline mDeBERTa NLI on ambiguous text claims.")
    parser.add_argument("--ignore-ram-guard", action="store_true", help="Allow sequential offline E5/NLI evaluation below 1200MB free RAM.")
    parser.add_argument("--bootstrap", type=int, default=0, help="Bootstrap resamples for 95% CI (e.g., 1000).")
    parser.add_argument("--output", default=None, help="Optional JSON output file path.")
    args = parser.parse_args(argv)

    try:
        report = evaluate(
            args.split,
            args.dataset,
            ablation=args.ablation,
            retrieval=args.retrieval,
            selective_nli=args.selective_nli,
            ignore_ram_guard=args.ignore_ram_guard,
            bootstrap=args.bootstrap,
        )
    except Exception as exc:
        print(f"[ERROR] FactBench evaluation failed: {exc}", file=sys.stderr)
        return 2

    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
