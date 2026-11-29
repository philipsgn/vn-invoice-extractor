# -*- coding: utf-8 -*-
"""
Regression & End-to-End Tests for RQ3 Held-Out v2.2 Hybrid Pilot Pack.
========================================================================
Runs strictly against isolated `tmp_path` directories and SQLite databases
(never mutating production `data/app.db` or `data/storage/`).
"""
import json
import os
import sys
from collections import Counter
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import eval_rq3_user_study as rq3_eval  # noqa: E402
import prepare_rq3_pilot_pack as rq3_pack  # noqa: E402
import src.database as db_mod  # noqa: E402

HELDOUT_DATASET = PROJECT_ROOT / "data" / "benchmarks" / "workplace_factbench_vn_heldout" / "scenarios.jsonl"


def test_heldout_v22_balanced_schedule_and_iaa():
    sched = rq3_eval.generate_schedule(
        8,
        8,
        HELDOUT_DATASET,
        balance_verdicts=True,
        iaa_fraction=0.2,
    )
    assert sched["family_overlap_count"] == 0
    assert sched["scenario_overlap_count"] == 0
    assert sched["set_domains"]["Set_X"] == sched["set_domains"]["Set_Y"]
    assert len(sched["set_domains"]["Set_X"]) == 7
    assert sched["set_verdicts"]["Set_X"] == sched["set_verdicts"]["Set_Y"]
    assert len(sched["iaa_scenario_ids"]) >= 4

    groups = Counter(
        (a["order"], a["block_1"]["set"] if a["block_1"]["condition"] == "control_manual" else a["block_2"]["set"])
        for a in sched["assignments"]
    )
    assert len(groups) == 4 and set(groups.values()) == {2}


def test_prepare_pilot_pack_seed_and_score_end_to_end(tmp_path):
    orig_db_path = db_mod.DB_PATH
    orig_env_db = os.environ.get("VN_INVOICE_DB_PATH")
    pilot_dir = tmp_path / "pilot_pack"
    pilot_db = tmp_path / "pilot_rq3.db"
    sub_dir = pilot_dir / "submissions"

    try:
        summary = rq3_pack.prepare_pilot_pack(
            pilot_dir,
            HELDOUT_DATASET,
            num_participants=8,
            scenarios_per_set=8,
            balance_verdicts=True,
            iaa_fraction=0.2,
            seed_db_path=pilot_db,
        )
        assert summary["dataset_version"] == "workplace_factbench_vn_heldout_v2.2"
        assert summary["control_packets"] == 8
        assert summary["treatment_guides"] == 8
        assert pilot_db.is_file()

        # Verify zero leaked truth tokens across all Control A HTML packets
        leaked_tokens = (
            "gold_verdict",
            "gold_reason",
            "MATCH_EXACT",
            "NUMERIC_MISMATCH",
            "INSUFFICIENT_EVIDENCE",
            "CONFLICTING_EVIDENCE",
            "ho2_test_",
        )
        for p_idx in range(1, 9):
            pid = f"P{p_idx:02d}"
            ctrl_html = (pilot_dir / "control_packets" / f"{pid}_control.html").read_text(encoding="utf-8")
            trt_html = (pilot_dir / "treatment_packets" / f"{pid}_treatment.html").read_text(encoding="utf-8")
            assert f"PKT_" in ctrl_html
            for tok in leaked_tokens:
                assert tok not in ctrl_html, f"Leaked {tok} in {pid}_control.html"
            assert f"/workspaces/ws_rq3_{pid.lower()}_treatment/documents/" in trt_html
            assert "?run_id=" in trt_html

        manifest = json.loads((pilot_dir / "pilot_manifest_organizer.json").read_text(encoding="utf-8"))
        sched = json.loads((pilot_dir / "rq3_schedule.json").read_text(encoding="utf-8"))

        # Record real Treatment claim reviews inside isolated pilot DB + Control submissions
        from src.verification.workslop_service import WorkslopVerificationService

        for p_idx, assign in enumerate(sched["assignments"], start=1):
            pid = assign["participant_id"]
            ctrl_blk = assign["block_1"] if assign["block_1"]["condition"] == "control_manual" else assign["block_2"]
            trt_blk = assign["block_1"] if assign["block_1"]["condition"] == "treatment_workslop_guard" else assign["block_2"]
            ws_id = f"ws_rq3_{pid.lower()}_treatment"

            ctrl_reviews = []
            for sid in ctrl_blk["scenario_ids"]:
                pkt = manifest["scenarios"][sid]["packet_code"]
                gold_claims = manifest["scenarios"][sid]["gold_claims"]
                claims_out = []
                for idx, g in enumerate(gold_claims):
                    # Introduce realistic occasional misses in Control
                    hv = "Supported" if (idx == 0 and g["gold_verdict"] == "Contradicted" and p_idx % 2 == 1) else g["gold_verdict"]
                    claims_out.append({"ordinal": idx, "human_verdict": hv})
                ctrl_reviews.append(
                    {
                        "scenario_id": pkt,
                        "triage_time_sec": 115.0 + p_idx * 3.0,
                        "nav_clicks": 11 + p_idx,
                        "claims": claims_out,
                    }
                )
            (sub_dir / f"{pid}_control.json").write_text(
                json.dumps(
                    {
                        "participant_id": pid,
                        "condition": "control_manual",
                        "scenario_reviews": ctrl_reviews,
                        "nasa_tlx_scores": {"mental": 5, "physical": 4, "temporal": 5, "performance": 4, "effort": 5, "frustration": 5},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            # Treatment: submit reviews directly via WorkslopVerificationService into pilot_db + export timing JSON
            trt_reviews = []
            runs = WorkslopVerificationService.list_runs(ws_id)
            assert len(runs) == 8
            for r_meta in runs:
                full_run = WorkslopVerificationService.get_run(ws_id, r_meta["id"])
                sid = next(s for s in trt_blk["scenario_ids"] if s in str(full_run["draft_document_id"]))
                pkt = manifest["scenarios"][sid]["packet_code"]
                gold_claims = manifest["scenarios"][sid]["gold_claims"]
                for idx, claim_row in enumerate(full_run["claims"]):
                    gv = gold_claims[idx]["gold_verdict"]
                    sys_v = claim_row["verdict"]
                    if gv == sys_v:
                        status = "confirmed"
                    elif gv == "Supported":
                        status = "dismissed"
                    else:
                        status = "needs_edit"
                    WorkslopVerificationService.submit_claim_review(
                        ws_id,
                        claim_row["id"],
                        review_status=status,
                        review_note="Pilot DB review",
                        reviewed_by=pid,
                    )
                trt_reviews.append(
                    {
                        "scenario_id": pkt,
                        "triage_time_sec": 52.0 + p_idx * 1.5,
                        "nav_clicks": 4 + (p_idx % 3),
                        "claims": [],
                    }
                )
            (sub_dir / f"{pid}_treatment.json").write_text(
                json.dumps(
                    {
                        "participant_id": pid,
                        "condition": "treatment_workslop_guard",
                        "scenario_reviews": trt_reviews,
                        "nasa_tlx_scores": {"mental": 2, "physical": 2, "temporal": 2, "performance": 2, "effort": 2, "frustration": 2},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

        sub_files = sorted(sub_dir.glob("*.json"))
        scored = rq3_eval.score_pilot_submissions(
            pilot_dir / "pilot_manifest_organizer.json",
            sub_files,
            pilot_db_path=pilot_db,
        )
        ps = scored["paired_summary"]
        assert ps["paired_participants"] == 8
        assert ps["time_reduction_pct"] > 40.0
        assert ps["paired_nav_clicks_participants"] == 8
        assert ps["mean_paired_nav_clicks_delta"] < 0
        assert ps["paired_nasa_tlx_participants"] == 8
        assert ps["mean_paired_nasa_tlx_delta"] == pytest.approx(-2.6667, abs=0.01)
        assert ps["wilcoxon_signed_rank"]["triage_time_sec"]["p_approx"] < 0.05
        assert scored["iaa_claims_paired"] > 0
        assert scored["iaa_cohens_kappa"] is not None
    finally:
        db_mod.reset_connection()
        db_mod.DB_PATH = orig_db_path
        if orig_env_db is None:
            os.environ.pop("VN_INVOICE_DB_PATH", None)
        else:
            os.environ["VN_INVOICE_DB_PATH"] = orig_env_db
