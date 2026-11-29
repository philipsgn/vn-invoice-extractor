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


def generate_schedule(
    num_participants: int,
    scenarios_per_set: int,
    dataset_path: Path = DEFAULT_DATASET,
) -> Dict[str, Any]:
    if num_participants < 2 or num_participants % 2 != 0:
        raise ValueError("num_participants must be an even integer >= 2 for balanced AB/BA counterbalancing.")
    if scenarios_per_set < 1:
        raise ValueError("scenarios_per_set must be positive.")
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
        "set_domains": {name: dict(Counter(s["domain"] for s in rows)) for name, rows in sets.items()},
        "set_verdicts": {
            name: dict(Counter(c["gold_verdict"] for s in rows for c in s["gold_claims"]))
            for name, rows in sets.items()
        },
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


def analyze_paired_logs(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Computes paired differences (Treatment - Control) across participants.
    Expected record keys: participant_id, condition ('control' | 'treatment'),
    triage_time_sec, missed_errors, total_errors, false_alarms, total_supported.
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
    parser = argparse.ArgumentParser(description="RQ3 User Study Schedule & Paired Analysis Tool.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sched = sub.add_parser("generate-schedule", help="Generate balanced AB/BA Latin-square schedule.")
    p_sched.add_argument("--participants", type=int, default=8)
    p_sched.add_argument("--scenarios-per-set", type=int, default=8)
    p_sched.add_argument("--dataset", default=str(DEFAULT_DATASET))
    p_sched.add_argument("--output", default=None)

    p_ana = sub.add_parser("analyze", help="Analyze paired Control vs Treatment logs and Cohen's Kappa.")
    p_ana.add_argument("--input", default=None, help="JSON file containing logs and optional kappa labels.")
    p_ana.add_argument("--dry-run", action="store_true", help="Verify statistical pipeline on synthetic fixture.")

    args = parser.parse_args(argv)
    if args.cmd == "generate-schedule":
        out = generate_schedule(args.participants, args.scenarios_per_set, Path(args.dataset))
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

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
