# -*- coding: utf-8 -*-
"""
RQ3 User Study Schedule Generator & Paired Triage Analyzer (SP27AI28).
======================================================================
1. `generate-schedule`: Builds a balanced Latin-square assignment (`AB` / `BA`)
   using disjoint `test` scenarios from `WorkplaceFactBench-VN` so no participant
   ever sees the same scenario or `source_family` twice.
2. `analyze`: Computes paired Control vs Treatment deltas (triage time, missed
   contradiction rate, false alarm rate) and inter-annotator Cohen's Kappa.
"""
import argparse
import json
import math
import random
import re
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET = PROJECT_ROOT / "data" / "benchmarks" / "workplace_factbench_vn" / "scenarios.jsonl"


def _load_test_scenarios(path: Path) -> List[Dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if obj.get("split") == "test":
            rows.append(obj)
    return rows


def _partition_score(sets: Dict[str, List[Dict[str, Any]]]) -> Tuple[int, int]:
    """Scores verdict-count imbalance across Set_X and Set_Y (smaller is better)."""
    counts_x = Counter(c["gold_verdict"] for s in sets["Set_X"] for c in s.get("gold_claims", []))
    counts_y = Counter(c["gold_verdict"] for s in sets["Set_Y"] for c in s.get("gold_claims", []))
    diffs = [abs(counts_x[v] - counts_y[v]) for v in ("Contradicted", "Supported", "Unverified")]
    return (sum(diffs), max(diffs))


def _select_sets_balanced(
    families_by_domain: Dict[str, Dict[str, List[Dict[str, Any]]]],
    scenarios_per_set: int,
    design_seed: int,
) -> Dict[str, List[Dict[str, Any]]]:
    """Selects disjoint-family Set_X/Set_Y matched by domain quota and balanced by verdict counts."""
    names = ("Set_X", "Set_Y")
    domain_options: List[List[Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]] = []
    base, extra = divmod(scenarios_per_set, len(families_by_domain))
    rng = random.Random(design_seed)
    for i, (domain, family_map) in enumerate(sorted(families_by_domain.items())):
        quota = base + int(i < extra)
        if not quota:
            continue
        families = list(family_map.values())
        candidates: List[Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]] = []
        seen_pairs = set()
        for mask in range(1, (1 << len(families)) - 1):
            pools: Tuple[List[Dict[str, Any]], List[Dict[str, Any]]] = ([], [])
            for j, family in enumerate(families):
                pools[(mask >> j) & 1].extend(family)
            if min(len(pools[0]), len(pools[1])) >= quota:
                for _ in range(8):
                    sx = rng.sample(pools[0], quota)
                    sy = rng.sample(pools[1], quota)
                    key = (tuple(sorted(s["scenario_id"] for s in sx)), tuple(sorted(s["scenario_id"] for s in sy)))
                    if key not in seen_pairs:
                        seen_pairs.add(key)
                        candidates.append((sx, sy))
        if not candidates:
            raise ValueError(f"Cannot select {quota} scenarios per set from disjoint families in {domain}.")
        domain_options.append(candidates)

    best_sets: Optional[Dict[str, List[Dict[str, Any]]]] = None
    best_score: Optional[Tuple[int, int]] = None
    # Deterministic coordinate/greedy beam across domains keeps selection fast and balanced.
    beam: List[Tuple[Tuple[int, int], Dict[str, List[Dict[str, Any]]]]] = [
        ((0, 0), {"Set_X": [], "Set_Y": []})
    ]
    for opts in domain_options:
        next_beam: List[Tuple[Tuple[int, int], Dict[str, List[Dict[str, Any]]]]] = []
        for _, cur in beam:
            for sx, sy in opts:
                merged = {"Set_X": cur["Set_X"] + sx, "Set_Y": cur["Set_Y"] + sy}
                next_beam.append((_partition_score(merged), merged))
        next_beam.sort(key=lambda item: (item[0], [s["scenario_id"] for s in item[1]["Set_X"]]))
        beam = next_beam[:24]
    if beam:
        best_score, best_sets = beam[0]
    assert best_sets is not None and best_score is not None
    for selection in best_sets.values():
        rng.shuffle(selection)
    return best_sets


def generate_schedule(
    num_participants: int,
    scenarios_per_set: int,
    dataset_path: Path = DEFAULT_DATASET,
    *,
    balance_verdicts: bool = False,
    iaa_fraction: float = 0.2,
) -> Dict[str, Any]:
    if num_participants < 2 or num_participants % 2 != 0:
        raise ValueError("num_participants must be an even integer >= 2 for balanced AB/BA counterbalancing.")
    if scenarios_per_set < 1:
        raise ValueError("scenarios_per_set must be positive.")
    if not 0.0 <= iaa_fraction <= 1.0:
        raise ValueError("iaa_fraction must be between 0.0 and 1.0.")
    test_scenarios = _load_test_scenarios(dataset_path)
    if len(test_scenarios) < scenarios_per_set * 2:
        raise ValueError(f"Need at least {scenarios_per_set * 2} test scenarios, found {len(test_scenarios)}.")

    if len({s["scenario_id"] for s in test_scenarios}) != len(test_scenarios):
        raise ValueError("Test dataset contains duplicate scenario IDs.")
    families_by_domain = {}
    family_domains = {}
    for sc in test_scenarios:
        domain = sc["domain"]
        family = sc["source_family"]
        if family_domains.setdefault(family, domain) != domain:
            raise ValueError(f"Source family belongs to multiple domains: {family}")
        families_by_domain.setdefault(domain, {}).setdefault(family, []).append(sc)
    design_seed = 20261129
    rng = random.Random(design_seed)
    names = ("Set_X", "Set_Y")
    if balance_verdicts:
        sets = _select_sets_balanced(families_by_domain, scenarios_per_set, design_seed)
    else:
        sets = {name: [] for name in names}
        base, extra = divmod(scenarios_per_set, len(families_by_domain))
        for i, (domain, family_map) in enumerate(sorted(families_by_domain.items())):
            quota = base + int(i < extra)
            if not quota:
                continue
            families = list(family_map.values())
            # Each domain contributes the same number of scenarios to both sets.
            for mask in range(1, (1 << len(families)) - 1):
                pools = ([], [])
                for j, family in enumerate(families):
                    pools[(mask >> j) & 1].extend(family)
                if min(map(len, pools)) >= quota:
                    for name, pool in zip(names, pools):
                        sets[name].extend(rng.sample(pool, quota))
                    break
            else:
                raise ValueError(f"Cannot select {quota} scenarios per set from disjoint families in {domain}.")
        for selection in sets.values():
            rng.shuffle(selection)
    x_families, y_families = ({s["source_family"] for s in sets[name]} for name in names)
    scenario_ids = {name: [s["scenario_id"] for s in sets[name]] for name in names}

    # Explicit IAA overlap subset (split cleanly across Set_X and Set_Y for double-coding Cohen's Kappa)
    iaa_per_set = max(1, math.ceil(scenarios_per_set * iaa_fraction)) if iaa_fraction > 0 else 0
    iaa_scenario_ids = sorted(scenario_ids["Set_X"][:iaa_per_set] + scenario_ids["Set_Y"][:iaa_per_set])

    # Balance order and which set is assigned to control. Shuffle group allocation by participant.
    groups = (("AB", "Set_X"), ("BA", "Set_Y"), ("AB", "Set_Y"), ("BA", "Set_X"))
    allocated = [groups[i % len(groups)] for i in range(num_participants)]
    rng.shuffle(allocated)
    assignments = []
    for idx, (order, control_set) in enumerate(allocated, start=1):
        treatment_set = "Set_Y" if control_set == "Set_X" else "Set_X"
        control = {"condition": "control_manual", "set": control_set, "scenario_ids": scenario_ids[control_set]}
        treatment = {"condition": "treatment_workslop_guard", "set": treatment_set, "scenario_ids": scenario_ids[treatment_set]}
        first, second = (control, treatment) if order == "AB" else (treatment, control)
        assignments.append({"participant_id": f"P{idx:02d}", "order": order, "block_1": first, "block_2": second})

    return {
        "protocol": "RQ3_within_subject_latin_square",
        "num_participants": num_participants,
        "scenarios_per_set": scenarios_per_set,
        "design_seed": design_seed,
        "balance_verdicts": balance_verdicts,
        "set_domains": {name: dict(Counter(s["domain"] for s in rows)) for name, rows in sets.items()},
        "set_verdicts": {
            name: dict(Counter(c["gold_verdict"] for s in rows for c in s["gold_claims"]))
            for name, rows in sets.items()
        },
        "iaa_scenario_ids": iaa_scenario_ids,
        "scenario_overlap_count": len(set(scenario_ids["Set_X"]) & set(scenario_ids["Set_Y"])),
        "set_x_families": sorted(x_families),
        "set_y_families": sorted(y_families),
        "family_overlap_count": len(x_families & y_families),
        "assignments": assignments,
    }


def compute_cohens_kappa(labels_a: List[str], labels_b: List[str]) -> Optional[float]:
    """Computes unweighted multi-class Cohen's Kappa for inter-annotator agreement."""
    if len(labels_a) != len(labels_b) or not labels_a:
        raise ValueError("Annotation lists must be non-empty and equal length.")
    n = len(labels_a)
    classes = sorted(set(labels_a) | set(labels_b))
    p_o = sum(1 for a, b in zip(labels_a, labels_b) if a == b) / n
    p_e = sum((labels_a.count(c) / n) * (labels_b.count(c) / n) for c in classes)
    if abs(1.0 - p_e) < 1e-12:
        return None
    return round((p_o - p_e) / (1.0 - p_e), 6)


def _wilcoxon_signed_rank(deltas: List[float]) -> Optional[Dict[str, Any]]:
    """Computes pure-Python two-sided Wilcoxon signed-rank summary (W+ / W- / z / approx p)."""
    nonzero = [d for d in deltas if abs(d) > 1e-12]
    n = len(nonzero)
    if n < 2:
        return None
    ranked = sorted(enumerate(nonzero), key=lambda item: abs(item[1]))
    ranks = [0.0] * n
    i = 0
    tie_adj = 0.0
    while i < n:
        j = i + 1
        while j < n and abs(abs(ranked[j][1]) - abs(ranked[i][1])) <= 1e-12:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[ranked[k][0]] = avg_rank
        t = j - i
        if t > 1:
            tie_adj += t * (t * t - 1)
        i = j
    w_pos = sum(r for r, d in zip(ranks, nonzero) if d > 0)
    w_neg = sum(r for r, d in zip(ranks, nonzero) if d < 0)
    w_stat = min(w_pos, w_neg)
    mean_w = n * (n + 1) / 4.0
    var_w = (n * (n + 1) * (2 * n + 1) - tie_adj / 2.0) / 24.0
    if var_w <= 0:
        return {"n_nonzero": n, "w_stat": round(w_stat, 4), "z": 0.0, "p_approx": 1.0}
    z = (w_stat - mean_w) / math.sqrt(var_w)
    p_approx = math.erfc(abs(z) / math.sqrt(2.0))
    return {"n_nonzero": n, "w_stat": round(w_stat, 4), "z": round(z, 4), "p_approx": round(min(1.0, max(0.0, p_approx)), 6)}


def analyze_paired_logs(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Computes paired differences (Treatment - Control) across participants.
    Expected record keys: participant_id, condition ('control' | 'treatment'),
    triage_time_sec, missed_errors, total_errors, false_alarms, total_supported,
    and optional nav_clicks / nasa_tlx.
    """
    by_p: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for row in records:
        pid = row["participant_id"]
        cond = {"control_manual": "control", "treatment_workslop_guard": "treatment"}.get(row["condition"], row["condition"])
        by_p.setdefault(pid, {"control": [], "treatment": []})
        if cond not in ("control", "treatment"):
            raise ValueError(f"Unknown condition: {cond}")
        by_p[pid][cond].append(row)

    paired_time_deltas = []
    ctrl_times = []
    trt_times = []
    paired_misses = []
    paired_false_alarms = []
    paired_nav_clicks: List[Tuple[float, float]] = []
    paired_nasa_tlx: List[Tuple[float, float]] = []

    def rate(rows, numerator, denominator):
        counts = []
        for row in rows:
            if row.get(numerator) is None or row.get(denominator) is None:
                return None
            num, denom = float(row[numerator]), float(row[denominator])
            if not math.isfinite(num) or not math.isfinite(denom) or not 0 <= num <= denom:
                raise ValueError(f"Invalid {numerator}/{denominator} counts.")
            counts.append((num, denom))
        total = sum(denom for _, denom in counts)
        return sum(num for num, _ in counts) / total if total else None

    def optional_mean(rows, field):
        vals = [float(r[field]) for r in rows if r.get(field) is not None and math.isfinite(float(r[field]))]
        return statistics.mean(vals) if vals else None

    for grp in by_p.values():
        if not grp["control"] or not grp["treatment"]:
            continue
        c_time = statistics.mean(float(r["triage_time_sec"]) for r in grp["control"])
        t_time = statistics.mean(float(r["triage_time_sec"]) for r in grp["treatment"])
        if not all(math.isfinite(t) and t >= 0 for t in (c_time, t_time)):
            raise ValueError("Triage times must be finite and nonnegative.")
        ctrl_times.append(c_time)
        trt_times.append(t_time)
        paired_time_deltas.append(t_time - c_time)
        for num, den, pairs in (
            ("missed_errors", "total_errors", paired_misses),
            ("false_alarms", "total_supported", paired_false_alarms),
        ):
            control = rate(grp["control"], num, den)
            treatment = rate(grp["treatment"], num, den)
            if control is not None and treatment is not None:
                pairs.append((control, treatment))
        for field, pairs in (("nav_clicks", paired_nav_clicks), ("nasa_tlx", paired_nasa_tlx)):
            c_val = optional_mean(grp["control"], field)
            t_val = optional_mean(grp["treatment"], field)
            if c_val is not None and t_val is not None:
                pairs.append((c_val, t_val))

    if not paired_time_deltas:
        raise ValueError("No complete paired participant records found.")

    mean_ctrl_t = statistics.mean(ctrl_times)
    mean_trt_t = statistics.mean(trt_times)
    speedup_pct = ((mean_ctrl_t - mean_trt_t) / mean_ctrl_t * 100.0) if mean_ctrl_t > 0 else 0.0

    def summarize_rates(pairs):
        if not pairs:
            return None, None, None
        return (
            round(statistics.mean(c for c, _ in pairs), 4),
            round(statistics.mean(t for _, t in pairs), 4),
            round(statistics.mean(t - c for c, t in pairs), 4),
        )

    ctrl_miss, trt_miss, miss_delta = summarize_rates(paired_misses)
    ctrl_false, trt_false, false_delta = summarize_rates(paired_false_alarms)
    ctrl_nav, trt_nav, nav_delta = summarize_rates(paired_nav_clicks)
    ctrl_tlx, trt_tlx, tlx_delta = summarize_rates(paired_nasa_tlx)
    return {
        "paired_participants": len(paired_time_deltas),
        "control_mean_sec": round(mean_ctrl_t, 3),
        "treatment_mean_sec": round(mean_trt_t, 3),
        "mean_paired_time_delta_sec": round(statistics.mean(paired_time_deltas), 3),
        "time_reduction_pct": round(speedup_pct, 2),
        "paired_missed_participants": len(paired_misses),
        "control_missed_error_rate": ctrl_miss,
        "treatment_missed_error_rate": trt_miss,
        "mean_paired_missed_delta": miss_delta,
        "paired_false_alarm_participants": len(paired_false_alarms),
        "control_false_alarm_rate": ctrl_false,
        "treatment_false_alarm_rate": trt_false,
        "mean_paired_false_alarm_delta": false_delta,
        "paired_nav_clicks_participants": len(paired_nav_clicks),
        "control_mean_nav_clicks": ctrl_nav,
        "treatment_mean_nav_clicks": trt_nav,
        "mean_paired_nav_clicks_delta": nav_delta,
        "paired_nasa_tlx_participants": len(paired_nasa_tlx),
        "control_mean_nasa_tlx": ctrl_tlx,
        "treatment_mean_nasa_tlx": trt_tlx,
        "mean_paired_nasa_tlx_delta": tlx_delta,
        "wilcoxon_signed_rank": {
            "triage_time_sec": _wilcoxon_signed_rank(paired_time_deltas),
            "missed_error_rate": _wilcoxon_signed_rank([t - c for c, t in paired_misses]),
            "false_alarm_rate": _wilcoxon_signed_rank([t - c for c, t in paired_false_alarms]),
            "nasa_tlx": _wilcoxon_signed_rank([t - c for c, t in paired_nasa_tlx]),
        },
    }


_HUMAN_VERDICT_TAG_RE = re.compile(r"\[HUMAN_VERDICT:(Supported|Contradicted|Unverified)\]")


def _parse_verdict_from_note(note: Any) -> str:
    m = _HUMAN_VERDICT_TAG_RE.search(str(note or ""))
    return m.group(1) if m else ""


def _resolve_human_verdict(
    claim_sub: Dict[str, Any],
    *,
    db_row: Optional[Dict[str, Any]] = None,
    system_verdict: Optional[str] = None,
    strict: bool = True,
    context_label: str = "",
) -> str:
    """
    Normalizes explicit Control label or Treatment inspector verdict/review_note into 3-way verdict.
    When `db_row` is available (Treatment with pilot_db), checks DB `review_status` FIRST so a claim
    still at `'pending'` in DB cannot bypass `strict=True` via tag or JSON claims.
    """
    effective_row = db_row if db_row else claim_sub
    rs = str(effective_row.get("review_status") or "").strip().lower()
    if strict and rs == "pending":
        raise ValueError(
            f"Treatment claim still has review_status='pending' ({context_label or 'unknown'}): "
            f"cannot accept verdict before review completion."
        )

    hv = str(claim_sub.get("human_verdict") or "").strip()
    if hv in ("Supported", "Contradicted", "Unverified"):
        return hv
    note_hv = _parse_verdict_from_note(effective_row.get("review_note"))
    if note_hv in ("Supported", "Contradicted", "Unverified"):
        return note_hv
    sys_v = str(effective_row.get("system_verdict") or system_verdict or "").strip()
    if rs == "dismissed":
        return "Supported"
    if rs == "needs_edit":
        if strict:
            raise ValueError(
                f"Ambiguous Treatment 'needs_edit' without explicit 3-class human_verdict / "
                f"[HUMAN_VERDICT:...] tag ({context_label or 'unknown'})."
            )
        return "Contradicted" if sys_v in ("Supported", "") else sys_v
    if rs == "confirmed":
        if sys_v in ("Supported", "Contradicted", "Unverified"):
            return sys_v
    if strict:
        raise ValueError(
            f"Incomplete/unreviewed claim ({context_label or 'unknown'}): "
            f"review_status={rs or 'missing'!r}, human_verdict={hv or 'missing'!r}."
        )
    return "Unverified"


def _extract_nasa_tlx_mean(sub: Dict[str, Any]) -> Optional[float]:
    if sub.get("nasa_tlx_mean") is not None:
        return round(float(sub["nasa_tlx_mean"]), 4)
    scores = sub.get("nasa_tlx_scores")
    if isinstance(scores, dict) and scores:
        vals = [float(v) for v in scores.values() if v is not None and math.isfinite(float(v))]
        if vals:
            return round(statistics.mean(vals), 4)
    return None


def _norm_claim_text(text: Any) -> str:
    return " ".join(str(text or "").strip().lower().split())


def _load_db_treatment_reviews(db_path: Path) -> Tuple[Dict[Tuple[str, str, int], Dict[str, Any]], Dict[Tuple[str, str, str], Dict[str, Any]]]:
    """
    Reads Treatment claim rows from an isolated pilot SQLite database (including pending rows).
    Maps 1-based DB `ordinal` -> 0-based claim index (`ordinal - 1` when run starts at >= 1) AND
    indexes by normalized `claim_text` to prevent ordinal off-by-one misalignment.
    """
    import sqlite3

    by_idx: Dict[Tuple[str, str, int], Dict[str, Any]] = {}
    by_text: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    if not db_path.is_file():
        return by_idx, by_text
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT vr.workspace_id, d.filename, dc.ordinal, dc.claim_text, dc.verdict AS system_verdict,
                   dc.review_status, dc.review_note, dc.reviewed_by, dc.reviewed_at
            FROM document_claims dc
            JOIN verification_runs vr ON vr.id = dc.run_id AND vr.workspace_id = dc.workspace_id
            JOIN documents d ON d.id = vr.draft_document_id AND d.workspace_id = vr.workspace_id
            ORDER BY vr.workspace_id ASC, d.filename ASC, dc.ordinal ASC
            """
        ).fetchall()
        grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for r in rows:
            reviewer = str(r["reviewed_by"] or "")
            pid = reviewer.upper() if reviewer.upper().startswith("P") else ""
            if not pid:
                for part in str(r["workspace_id"]).split("_"):
                    if len(part) == 3 and part.lower().startswith("p") and part[1:].isdigit():
                        pid = part.upper()
                        break
            stem = Path(str(r["filename"])).stem
            if pid:
                grouped.setdefault((pid, stem), []).append(dict(r))
        for (pid, stem), group_rows in grouped.items():
            min_ord = min(int(item["ordinal"]) for item in group_rows)
            offset = 1 if min_ord >= 1 else 0
            for item in group_rows:
                idx0 = int(item["ordinal"]) - offset
                by_idx[(pid, stem, idx0)] = item
                nt = _norm_claim_text(item.get("claim_text"))
                if nt:
                    by_text[(pid, stem, nt)] = item
    finally:
        conn.close()
    return by_idx, by_text


def score_pilot_submissions(
    manifest_path: Path,
    submissions: List[Path],
    pilot_db_path: Optional[Path] = None,
    *,
    strict_complete: bool = True,
) -> Dict[str, Any]:
    """
    Scores Control JSON submissions and Treatment JSON/DB inspector reviews against
    `pilot_manifest_organizer.json`, computing paired metrics + condition-specific Cohen's Kappa.
    """
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    truth_by_id: Dict[str, Dict[str, Any]] = manifest["scenarios"]
    packet_to_scenario: Dict[str, str] = manifest.get("packet_code_to_scenario", {})
    iaa_ids = set(manifest.get("iaa_scenario_ids", []))
    if pilot_db_path is not None:
        if not pilot_db_path.is_file():
            raise FileNotFoundError(f"Specified pilot DB does not exist: {pilot_db_path}")
        db_by_idx, db_by_text = _load_db_treatment_reviews(pilot_db_path)
    else:
        db_by_idx, db_by_text = {}, {}

    parsed_logs: List[Dict[str, Any]] = []
    iaa_votes_by_cond: Dict[str, Dict[Tuple[str, int], List[Tuple[str, str]]]] = {
        "control": {},
        "treatment": {},
    }
    seen_pairs: Dict[Tuple[str, str, str], Path] = {}
    db_missing_treatment_claims = 0

    for sub_path in submissions:
        sub = json.loads(sub_path.read_text(encoding="utf-8"))
        pid = str(sub["participant_id"]).upper()
        raw_cond = str(sub["condition"])
        norm_cond = {"control_manual": "control", "treatment_workslop_guard": "treatment"}.get(raw_cond, raw_cond)
        if norm_cond not in ("control", "treatment"):
            raise ValueError(f"Unknown condition {raw_cond!r} in {sub_path}")
        if strict_complete and norm_cond == "treatment" and pilot_db_path is None:
            raise ValueError(
                f"Strict Treatment scoring requires --pilot-db with DB claim review evidence ({sub_path})."
            )
        tlx_mean = _extract_nasa_tlx_mean(sub)
        for item in sub.get("scenario_reviews", []):
            raw_sid = str(item.get("scenario_id") or "")
            sid = packet_to_scenario.get(raw_sid, raw_sid)
            if sid not in truth_by_id:
                raise ValueError(f"Unknown scenario/packet id in submission {sub_path}: {raw_sid}")
            pair_key = (pid, norm_cond, sid)
            if pair_key in seen_pairs:
                raise ValueError(f"Duplicate review entry for {pair_key} in {sub_path} and {seen_pairs[pair_key]}")
            seen_pairs[pair_key] = sub_path

            gold_claims = truth_by_id[sid]["gold_claims"]
            claim_list = item.get("claims", [])
            claim_map = {int(c["ordinal"]): c for c in claim_list if c.get("ordinal") is not None}
            claim_by_text = {_norm_claim_text(c.get("claim_text")): c for c in claim_list if c.get("claim_text")}
            missed = 0
            total_err = 0
            false_alm = 0
            total_sup = 0
            for idx, gold in enumerate(gold_claims):
                norm_gt = _norm_claim_text(gold.get("claim_text"))
                db_row = None
                if norm_cond == "treatment" and pilot_db_path is not None:
                    db_row = db_by_text.get((pid, sid, norm_gt)) or db_by_idx.get((pid, sid, idx))
                    if db_row is None:
                        db_missing_treatment_claims += 1
                        if strict_complete:
                            raise ValueError(
                                f"Missing Treatment claim record in pilot DB ({pid}/{sid}#claim{idx}): "
                                f"DB coverage is required in strict mode."
                            )
                c_sub = (
                    claim_by_text.get(norm_gt)
                    or claim_map.get(idx)
                    or db_row
                    or {}
                )
                verdict = _resolve_human_verdict(
                    c_sub,
                    db_row=db_row,
                    system_verdict=(db_row or c_sub).get("system_verdict"),
                    strict=strict_complete,
                    context_label=f"{pid}/{norm_cond}/{sid}#claim{idx}",
                )
                gold_v = gold["gold_verdict"]
                if gold_v in ("Contradicted", "Unverified"):
                    total_err += 1
                    if verdict == "Supported":
                        missed += 1
                elif gold_v == "Supported":
                    total_sup += 1
                    if verdict in ("Contradicted", "Unverified"):
                        false_alm += 1
                if sid in iaa_ids:
                    iaa_votes_by_cond[norm_cond].setdefault((sid, idx), []).append((pid, verdict))
            parsed_logs.append(
                {
                    "participant_id": pid,
                    "condition": raw_cond,
                    "scenario_id": sid,
                    "triage_time_sec": float(item["triage_time_sec"]),
                    "missed_errors": missed,
                    "total_errors": total_err,
                    "false_alarms": false_alm,
                    "total_supported": total_sup,
                    "nav_clicks": item.get("nav_clicks"),
                    "nasa_tlx": tlx_mean,
                }
            )

    def _pairwise_kappa(vote_map: Dict[Tuple[str, int], List[Tuple[str, str]]]) -> Tuple[Optional[float], int]:
        a_list: List[str] = []
        b_list: List[str] = []
        for key in sorted(vote_map):
            votes = sorted(vote_map[key], key=lambda pair: pair[0])
            if len(votes) >= 2:
                a_list.append(votes[0][1])
                b_list.append(votes[1][1])
        if not a_list:
            return None, 0
        return compute_cohens_kappa(a_list, b_list), len(a_list)

    ctrl_kappa, ctrl_pairs = _pairwise_kappa(iaa_votes_by_cond["control"])
    trt_kappa, trt_pairs = _pairwise_kappa(iaa_votes_by_cond["treatment"])

    cross_a: List[str] = []
    cross_b: List[str] = []
    for key in sorted(set(iaa_votes_by_cond["control"]) & set(iaa_votes_by_cond["treatment"])):
        cv = sorted(iaa_votes_by_cond["control"][key], key=lambda p: p[0])[0][1]
        tv = sorted(iaa_votes_by_cond["treatment"][key], key=lambda p: p[0])[0][1]
        cross_a.append(cv)
        cross_b.append(tv)
    cross_kappa = compute_cohens_kappa(cross_a, cross_b) if cross_a else None

    summary = analyze_paired_logs(parsed_logs)

    # Check batch completeness against manifest expected_assignments (or sibling rq3_schedule.json)
    expected_pairs = set()
    expected_map = manifest.get("expected_assignments")
    if isinstance(expected_map, dict):
        for exp_pid, conds in expected_map.items():
            for exp_cond, sids in (conds or {}).items():
                for sid in sids or []:
                    expected_pairs.add((str(exp_pid).upper(), str(exp_cond), str(sid)))
    else:
        sched_path = manifest_path.parent / "rq3_schedule.json"
        if sched_path.is_file():
            sched = json.loads(sched_path.read_text(encoding="utf-8"))
            for a in sched.get("assignments", []):
                exp_pid = str(a["participant_id"]).upper()
                for blk in (a["block_1"], a["block_2"]):
                    exp_cond = {"control_manual": "control", "treatment_workslop_guard": "treatment"}.get(
                        blk["condition"], blk["condition"]
                    )
                    for sid in blk["scenario_ids"]:
                        expected_pairs.add((exp_pid, exp_cond, str(sid)))

    submitted_pairs = set(seen_pairs.keys())
    missing_pairs = sorted(expected_pairs - submitted_pairs)
    extra_pairs = sorted(submitted_pairs - expected_pairs) if expected_pairs else []
    if strict_complete and expected_pairs and missing_pairs:
        sample = ", ".join(f"{p}/{c}/{s}" for p, c, s in missing_pairs[:4])
        raise ValueError(
            f"Incomplete pilot batch: missing {len(missing_pairs)}/{len(expected_pairs)} expected "
            f"scenario reviews (e.g., {sample})."
        )
    if strict_complete and expected_pairs and extra_pairs:
        sample = ", ".join(f"{p}/{c}/{s}" for p, c, s in extra_pairs[:4])
        raise ValueError(
            f"Unexpected out-of-schedule scenario reviews: {len(extra_pairs)} extra "
            f"entry(ies) outside schedule (e.g., {sample})."
        )

    return {
        "mode": "empirical_pilot_scored",
        "dataset_version": manifest.get("dataset_version"),
        "dataset_hash": manifest.get("dataset_hash"),
        "strict_complete": strict_complete,
        "batch_complete": ((len(missing_pairs) == 0 and len(extra_pairs) == 0 and db_missing_treatment_claims == 0) if expected_pairs else (db_missing_treatment_claims == 0)),
        "expected_reviews": len(expected_pairs) if expected_pairs else len(submitted_pairs),
        "submitted_reviews": len(submitted_pairs),
        "missing_reviews_count": len(missing_pairs),
        "extra_reviews_count": len(extra_pairs),
        "db_missing_treatment_claims": db_missing_treatment_claims,
        "logs": parsed_logs,
        "paired_summary": summary,
        "iaa_scope": "within_condition_paired (first two sorted reviewers per IAA scenario within same condition)",
        "iaa_claims_paired": ctrl_pairs,
        "iaa_cohens_kappa": ctrl_kappa,
        "within_control_iaa": {"claims_paired": ctrl_pairs, "cohens_kappa": ctrl_kappa},
        "within_treatment_iaa": {"claims_paired": trt_pairs, "cohens_kappa": trt_kappa},
        "cross_condition_iaa": {"claims_paired": len(cross_a), "cohens_kappa": cross_kappa},
    }


def _sample_dry_run_logs() -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
    # Synthetic pilot simulation records strictly labeled as dry-run validation data
    logs = []
    for idx, (ct, tt, cm, tm) in enumerate([
        (118.0, 54.0, 2, 0),
        (132.0, 61.0, 3, 1),
        (109.0, 49.0, 2, 0),
        (124.0, 58.0, 2, 0),
        (140.0, 66.0, 3, 1),
        (115.0, 52.0, 1, 0),
    ], start=1):
        pid = f"SIM_P{idx:02d}"
        logs.append({"participant_id": pid, "condition": "control_manual", "triage_time_sec": ct, "missed_errors": cm, "total_errors": 12, "false_alarms": 1, "total_supported": 10})
        logs.append({"participant_id": pid, "condition": "treatment_workslop_guard", "triage_time_sec": tt, "missed_errors": tm, "total_errors": 12, "false_alarms": 0, "total_supported": 10})
    ann_a = ["Supported", "Contradicted", "Unverified", "Supported", "Contradicted", "Supported", "Unverified", "Contradicted", "Supported", "Supported"]
    ann_b = ["Supported", "Contradicted", "Unverified", "Supported", "Contradicted", "Supported", "Supported", "Contradicted", "Supported", "Supported"]
    return logs, ann_a, ann_b


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="RQ3 User Study Schedule, Scorer & Paired Analysis Tool.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sched = sub.add_parser("generate-schedule", help="Generate balanced AB/BA Latin-square schedule.")
    p_sched.add_argument("--participants", type=int, default=8)
    p_sched.add_argument("--scenarios-per-set", type=int, default=8)
    p_sched.add_argument("--dataset", default=str(DEFAULT_DATASET))
    p_sched.add_argument("--balance-verdicts", action="store_true", help="Minimize verdict imbalance between Set_X and Set_Y.")
    p_sched.add_argument("--iaa-fraction", type=float, default=0.2, help="Fraction of scenarios tagged for IAA double-coding.")
    p_sched.add_argument("--output", default=None)

    p_ana = sub.add_parser("analyze", help="Analyze paired Control vs Treatment logs and Cohen's Kappa.")
    p_ana.add_argument("--input", default=None, help="JSON file containing logs and optional kappa labels.")
    p_ana.add_argument("--dry-run", action="store_true", help="Verify statistical pipeline on synthetic fixture.")

    p_score = sub.add_parser("score-pilot", help="Score Control/Treatment JSON submissions (+ optional pilot DB) against organizer gold.")
    p_score.add_argument("--manifest", required=True, help="Path to pilot_manifest_organizer.json")
    p_score.add_argument("--submissions-dir", required=True, help="Directory with participant submission JSON files.")
    p_score.add_argument("--pilot-db", default=None, help="Optional isolated SQLite DB containing Treatment claim reviews.")
    p_score.add_argument("--allow-incomplete", action="store_true", help="Allow pending/missing claim decisions (defaults to strict check).")
    p_score.add_argument("--output", default=None, help="Optional path to write scored summary JSON.")

    args = parser.parse_args(argv)
    if args.cmd == "generate-schedule":
        out = generate_schedule(
            args.participants,
            args.scenarios_per_set,
            Path(args.dataset),
            balance_verdicts=args.balance_verdicts,
            iaa_fraction=args.iaa_fraction,
        )
        payload = json.dumps(out, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            Path(args.output).write_text(payload, encoding="utf-8")
        else:
            print(payload)
        return 0

    if args.cmd == "analyze":
        if args.dry_run:
            logs, a, b = _sample_dry_run_logs()
            out = {"mode": "dry_run_synthetic", "paired_summary": analyze_paired_logs(logs), "iaa_cohens_kappa": compute_cohens_kappa(a, b)}
        else:
            if not args.input:
                print("[ERROR] Supply --input or --dry-run", file=sys.stderr)
                return 2
            data = json.loads(Path(args.input).read_text(encoding="utf-8"))
            out = {"mode": "empirical", "paired_summary": analyze_paired_logs(data["logs"])}
            if data.get("ann_a") and data.get("ann_b"):
                out["iaa_cohens_kappa"] = compute_cohens_kappa(data["ann_a"], data["ann_b"])
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "score-pilot":
        sub_dir = Path(args.submissions_dir)
        sub_files = sorted(p for p in sub_dir.glob("*.json") if p.is_file())
        if not sub_files:
            print(f"[ERROR] No submission *.json files found in {sub_dir}", file=sys.stderr)
            return 2
        try:
            out = score_pilot_submissions(
                Path(args.manifest),
                sub_files,
                Path(args.pilot_db) if args.pilot_db else None,
                strict_complete=not args.allow_incomplete,
            )
        except (FileNotFoundError, ValueError) as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2
        payload = json.dumps(out, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            Path(args.output).write_text(payload, encoding="utf-8")
        print(payload)
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
