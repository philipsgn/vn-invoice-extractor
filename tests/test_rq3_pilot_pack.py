# -*- coding: utf-8 -*-
"""
Regression & End-to-End Tests for RQ3 Held-Out v2.2 Hybrid Pilot Pack.
========================================================================
Runs strictly against isolated `tmp_path` directories, CAS storage, and SQLite
databases (never mutating production `data/app.db` or `data/storage/`).
"""
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
sys.path.insert(0, str(PROJECT_ROOT / "inference" / "web_app"))

import eval_rq3_user_study as rq3_eval  # noqa: E402
import prepare_rq3_pilot_pack as rq3_pack  # noqa: E402
import src.database as db_mod  # noqa: E402
import src.services.storage as storage_mod  # noqa: E402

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


def test_seed_db_safety_guards(tmp_path):
    prod_db = PROJECT_ROOT / "data" / "app.db"
    with pytest.raises(ValueError, match="production database"):
        rq3_pack._assert_safe_seed_db_path(prod_db, overwrite_db=True)

    existing = tmp_path / "already_here.db"
    existing.write_bytes(b"sqlite-placeholder")
    with pytest.raises(FileExistsError, match="--overwrite-db"):
        rq3_pack._assert_safe_seed_db_path(existing, overwrite_db=False)


def test_prepare_pilot_pack_seed_pdf_preview_and_strict_zero_error_scoring(tmp_path):
    orig_db_path = db_mod.DB_PATH
    orig_storage_dir = storage_mod.BASE_STORAGE_DIR
    orig_env_db = os.environ.get("VN_INVOICE_DB_PATH")
    orig_env_storage = os.environ.get("VN_STORAGE_DIR")
    pilot_dir = tmp_path / "pilot_pack"
    pilot_db = tmp_path / "pilot_rq3.db"
    pilot_storage = tmp_path / "pilot_storage"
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
            storage_dir=pilot_storage,
        )
        assert summary["dataset_version"] == "workplace_factbench_vn_heldout_v2.2"
        assert summary["control_packets"] == 8
        assert summary["treatment_guides"] == 8
        assert pilot_db.is_file()
        assert pilot_storage.is_dir()

        # Verify zero leaked truth tokens and standardized nav_click instrumentation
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
            assert "PKT_" in ctrl_html
            for tok in leaked_tokens:
                assert tok not in ctrl_html, f"Leaked {tok} in {pid}_control.html"
            # Verdict radios must never increment nav_clicks
            for radio_tag in re.findall(r"<input[^>]+type=['\"]radio['\"][^>]+name=['\"]v_[^>]+>", ctrl_html):
                assert "onclick" not in radio_tag.lower()
            assert "toggleSourceDoc" in ctrl_html
            # Treatment guide keeps nav_clicks readonly & auto-synced and NEVER leaks passwords
            assert "readonly" in trt_html and "rq3_nav_clicks_" in trt_html
            assert f"Pilot{pid}@" not in trt_html
            assert "PilotAdmin@" not in trt_html
            assert f"/workspaces/ws_rq3_{pid.lower()}_treatment/documents/" in trt_html
            assert "?run_id=" in trt_html
        creds = json.loads((pilot_dir / "pilot_credentials_organizer.json").read_text(encoding="utf-8"))
        assert creds["participants"]["P01"]["email"] == "p01@vnextract.pilot.vn"

        # Verify real PDF previews return HTTP 200 image/png from seeded isolated storage
        os.environ["VN_INVOICE_DB_PATH"] = str(pilot_db)
        os.environ["VN_STORAGE_DIR"] = str(pilot_storage)
        db_mod.reset_connection()
        db_mod.DB_PATH = pilot_db
        storage_mod.BASE_STORAGE_DIR = pilot_storage

        conn = sqlite3.connect(str(pilot_db))
        conn.row_factory = sqlite3.Row
        try:
            pdf_row = conn.execute(
                "SELECT id, workspace_id FROM documents WHERE doc_type = 'pdf_invoice' LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        assert pdf_row is not None
        uid_owner = pdf_row["workspace_id"].split("_")[2].upper()  # P0x

        import app as web_app_mod
        with web_app_mod.app.test_client() as client:
            resp = client.get(
                f"/api/v1/workspaces/{pdf_row['workspace_id']}/documents/{pdf_row['id']}/preview?page=0",
                headers={"X-User-ID": uid_owner},
            )
            assert resp.status_code == 200, f"Unexpected status {resp.status_code}: {resp.data[:200]!r}"
            assert resp.mimetype == "image/png"
            assert resp.data.startswith(b"\x89PNG")

        manifest = json.loads((pilot_dir / "pilot_manifest_organizer.json").read_text(encoding="utf-8"))
        sched = json.loads((pilot_dir / "rq3_schedule.json").read_text(encoding="utf-8"))

        # Strict mode must reject incomplete / pending Treatment submissions cleanly
        first_assign = sched["assignments"][0]
        p1 = first_assign["participant_id"]
        trt_b1 = first_assign["block_1"] if first_assign["block_1"]["condition"] == "treatment_workslop_guard" else first_assign["block_2"]
        pending_file = tmp_path / "pending_only.json"
        pending_file.write_text(
            json.dumps(
                {
                    "participant_id": p1,
                    "condition": "treatment_workslop_guard",
                    "scenario_reviews": [
                        {"scenario_id": manifest["scenarios"][sid]["packet_code"], "triage_time_sec": 45.0, "nav_clicks": 3, "claims": []}
                        for sid in trt_b1["scenario_ids"]
                    ],
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="review_status='pending'"):
            rq3_eval.score_pilot_submissions(
                pilot_dir / "pilot_manifest_organizer.json",
                [pending_file],
                pilot_db_path=pilot_db,
                strict_complete=True,
            )

        # Verify HTTP same-origin serving WITH strict participant-bound auth (no public leak / cross-user access)
        os.environ["VN_RQ3_PILOT_DIR"] = str(pilot_dir)
        try:
            with web_app_mod.app.test_client() as client:
                # 1. Unauthenticated request must NOT return 200 (redirects to /login)
                orig_testing = web_app_mod.app.testing
                web_app_mod.app.testing = False
                web_app_mod.app.config["TESTING"] = False
                try:
                    r_unauth = client.get(f"/pilot/rq3/treatment/{p1}")
                    assert r_unauth.status_code == 302 and "/login" in r_unauth.headers.get("Location", "")
                finally:
                    web_app_mod.app.testing = orig_testing
                    web_app_mod.app.config["TESTING"] = orig_testing

                # 2. P01 cannot open P02's packet (403 FORBIDDEN even under test headers!)
                other_p = sched["assignments"][1]["participant_id"]
                assert client.get(f"/pilot/rq3/treatment/{other_p}", headers={"X-User-ID": p1}).status_code == 403

                # 3. Assigned P01 & facilitator admin can open packet (relative links, zero hardcoded localhost)
                r_trt = client.get(f"/pilot/rq3/treatment/{p1}", headers={"X-User-ID": p1})
                assert r_trt.status_code == 200
                trt_body = r_trt.get_data(as_text=True)
                assert "href='/workspaces/" in trt_body
                assert "http://127.0.0.1:5000/workspaces/" not in trt_body
                assert client.get(f"/pilot/rq3/treatment/{other_p}", headers={"X-User-ID": "usr_rq3_admin"}).status_code == 200
                assert client.get(f"/pilot/rq3/control/{p1}", headers={"X-User-ID": p1}).status_code == 200
                assert client.get("/pilot/rq3/treatment/invalid", headers={"X-User-ID": p1}).status_code == 404
        finally:
            os.environ.pop("VN_RQ3_PILOT_DIR", None)

        # Record 3-class human verdicts via DB claim_reviews (using [HUMAN_VERDICT:...] tag even when sys_v != gold)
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
                claims_out = [
                    {
                        "ordinal": idx,
                        "human_verdict": (
                            "Supported"
                            if (idx == 0 and g["gold_verdict"] == "Contradicted" and p_idx % 2 == 1)
                            else g["gold_verdict"]
                        ),
                    }
                    for idx, g in enumerate(gold_claims)
                ]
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

            # Submit exact 3-class human verdicts via review_note tag [HUMAN_VERDICT:...]
            trt_reviews = []
            runs = WorkslopVerificationService.list_runs(ws_id)
            assert len(runs) == 8
            for r_meta in runs:
                full_run = WorkslopVerificationService.get_run(ws_id, r_meta["id"])
                sid = next(s for s in trt_blk["scenario_ids"] if s in str(full_run["draft_document_id"]))
                pkt = manifest["scenarios"][sid]["packet_code"]
                gold_claims = manifest["scenarios"][sid]["gold_claims"]
                assert [int(c["ordinal"]) for c in full_run["claims"]] == [1, 2, 3]
                for claim_row in full_run["claims"]:
                    idx0 = int(claim_row["ordinal"]) - 1
                    gv = gold_claims[idx0]["gold_verdict"]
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
                        review_note=f"[HUMAN_VERDICT:{gv}] Accurate 3-class triage",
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

        # Partial batch (only 1/8 participants submitted) MUST fail strict_complete=True
        partial_pair = sorted(p for p in sub_dir.glob("P01_*.json"))
        with pytest.raises(ValueError, match="Incomplete pilot batch"):
            rq3_eval.score_pilot_submissions(
                pilot_dir / "pilot_manifest_organizer.json",
                partial_pair,
                pilot_db_path=pilot_db,
                strict_complete=True,
            )
        partial_ok = rq3_eval.score_pilot_submissions(
            pilot_dir / "pilot_manifest_organizer.json",
            partial_pair,
            pilot_db_path=pilot_db,
            strict_complete=False,
        )
        assert partial_ok["batch_complete"] is False
        assert partial_ok["submitted_reviews"] == 16 and partial_ok["missing_reviews_count"] == 112

        # Ambiguous needs_edit without [HUMAN_VERDICT:...] MUST fail strict_complete=True
        sub_files = sorted(sub_dir.glob("*.json"))
        scored = rq3_eval.score_pilot_submissions(
            pilot_dir / "pilot_manifest_organizer.json",
            sub_files,
            pilot_db_path=pilot_db,
            strict_complete=True,
        )
        assert scored["batch_complete"] is True
        assert scored["submitted_reviews"] == 128 and scored["missing_reviews_count"] == 0
        ps = scored["paired_summary"]
        assert ps["paired_participants"] == 8
        assert ps["treatment_missed_error_rate"] == 0.0
        assert ps["treatment_false_alarm_rate"] == 0.0
        # Verify ALL 192 Treatment claim judgments (not just 168/192) match 3-class gold!
        for lg in scored["logs"]:
            if lg["condition"] == "treatment_workslop_guard":
                assert lg["missed_errors"] == 0 and lg["false_alarms"] == 0
        assert ps["control_missed_error_rate"] > 0.0
        assert ps["time_reduction_pct"] > 40.0
        assert ps["paired_nav_clicks_participants"] == 8
        assert ps["mean_paired_nav_clicks_delta"] < 0
        assert ps["paired_nasa_tlx_participants"] == 8
        assert ps["mean_paired_nasa_tlx_delta"] == pytest.approx(-2.6667, abs=0.01)
        assert ps["wilcoxon_signed_rank"]["triage_time_sec"]["p_approx"] < 0.05
        assert scored["within_control_iaa"]["claims_paired"] == 12
        assert scored["within_treatment_iaa"]["claims_paired"] == 12
        assert scored["within_treatment_iaa"]["cohens_kappa"] == 1.0
        assert scored["cross_condition_iaa"]["claims_paired"] == 12

        # Out-of-schedule extra submission (129 vs 128, e.g. scenario from P01's Treatment submitted under P01 Control) MUST fail strict_complete=True
        trt_only_blk = sched["assignments"][0]["block_1"] if sched["assignments"][0]["block_1"]["condition"] == "treatment_workslop_guard" else sched["assignments"][0]["block_2"]
        extra_sid = trt_only_blk["scenario_ids"][0]
        extra_file = tmp_path / "extra_out_of_schedule.json"
        extra_file.write_text(
            json.dumps(
                {
                    "participant_id": p1,
                    "condition": "control_manual",
                    "scenario_reviews": [
                        {
                            "scenario_id": manifest["scenarios"][extra_sid]["packet_code"],
                            "triage_time_sec": 60.0,
                            "nav_clicks": 2,
                            "claims": [
                                {"ordinal": idx, "human_verdict": g["gold_verdict"]}
                                for idx, g in enumerate(manifest["scenarios"][extra_sid]["gold_claims"])
                            ],
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="Unexpected out-of-schedule scenario reviews"):
            rq3_eval.score_pilot_submissions(
                pilot_dir / "pilot_manifest_organizer.json",
                sub_files + [extra_file],
                pilot_db_path=pilot_db,
                strict_complete=True,
            )
        extra_allow = rq3_eval.score_pilot_submissions(
            pilot_dir / "pilot_manifest_organizer.json",
            sub_files + [extra_file],
            pilot_db_path=pilot_db,
            strict_complete=False,
        )
        assert extra_allow["batch_complete"] is False and extra_allow["extra_reviews_count"] == 1

        # Claim STILL `pending` in DB even WITH `[HUMAN_VERDICT:...]` tag + JSON entry MUST fail strict_complete=True
        with sqlite3.connect(str(pilot_db)) as conn:
            conn.execute(
                "UPDATE document_claims SET review_status = 'pending', review_note = '[HUMAN_VERDICT:Contradicted] Tag left pending' "
                "WHERE id = (SELECT id FROM document_claims WHERE verdict = 'Unverified' LIMIT 1)"
            )
            conn.commit()
        with pytest.raises(ValueError, match="still has review_status='pending'"):
            rq3_eval.score_pilot_submissions(
                pilot_dir / "pilot_manifest_organizer.json",
                sub_files,
                pilot_db_path=pilot_db,
                strict_complete=True,
            )

        # Ambiguous `needs_edit` WITHOUT `[HUMAN_VERDICT:...]` MUST raise ValueError in strict_complete=True
        with sqlite3.connect(str(pilot_db)) as conn:
            conn.execute(
                "UPDATE document_claims SET review_status = 'needs_edit', review_note = 'Ambiguous note without tag' "
                "WHERE id = (SELECT id FROM document_claims WHERE verdict = 'Unverified' LIMIT 1)"
            )
            conn.commit()
        with pytest.raises(ValueError, match="Ambiguous Treatment 'needs_edit'"):
            rq3_eval.score_pilot_submissions(
                pilot_dir / "pilot_manifest_organizer.json",
                sub_files,
                pilot_db_path=pilot_db,
                strict_complete=True,
            )

        # Even if JSON Treatment files carry full 3-class claims, strict mode MUST fail on:
        # (a) non-existent --pilot-db path, (b) omitted --pilot-db, (c) DB missing 1/192 claim rows
        full_json_sub_dir = tmp_path / "full_json_subs"
        full_json_sub_dir.mkdir()
        for f in sub_files:
            data = json.loads(f.read_text(encoding="utf-8"))
            if data["condition"] == "treatment_workslop_guard":
                for sr in data["scenario_reviews"]:
                    sid = manifest["packet_code_to_scenario"][sr["scenario_id"]]
                    sr["claims"] = [
                        {"ordinal": i, "human_verdict": g["gold_verdict"]}
                        for i, g in enumerate(manifest["scenarios"][sid]["gold_claims"])
                    ]
            (full_json_sub_dir / f.name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        full_json_files = sorted(full_json_sub_dir.glob("*.json"))

        # (a) Non-existent --pilot-db MUST raise FileNotFoundError (and non-zero CLI exit)
        missing_db = tmp_path / "does_not_exist.db"
        with pytest.raises(FileNotFoundError, match="does not exist"):
            rq3_eval.score_pilot_submissions(
                pilot_dir / "pilot_manifest_organizer.json",
                full_json_files,
                pilot_db_path=missing_db,
                strict_complete=True,
            )
        assert rq3_eval.main([
            "score-pilot",
            "--manifest", str(pilot_dir / "pilot_manifest_organizer.json"),
            "--submissions-dir", str(full_json_sub_dir),
            "--pilot-db", str(missing_db),
        ]) == 2

        # (b) Omitted --pilot-db MUST raise ValueError in strict_complete=True
        with pytest.raises(ValueError, match="requires --pilot-db"):
            rq3_eval.score_pilot_submissions(
                pilot_dir / "pilot_manifest_organizer.json",
                full_json_files,
                pilot_db_path=None,
                strict_complete=True,
            )

        # (c) DB missing 1/192 claim record MUST raise ValueError in strict_complete=True (no JSON fallback)
        with sqlite3.connect(str(pilot_db)) as conn:
            conn.execute("UPDATE document_claims SET review_status = 'confirmed', review_note = '[HUMAN_VERDICT:Supported]' WHERE review_status != 'confirmed'")
            conn.execute("DELETE FROM document_claims WHERE id = (SELECT id FROM document_claims LIMIT 1)")
            conn.commit()
        with pytest.raises(ValueError, match="Missing Treatment claim record in pilot DB"):
            rq3_eval.score_pilot_submissions(
                pilot_dir / "pilot_manifest_organizer.json",
                full_json_files,
                pilot_db_path=pilot_db,
                strict_complete=True,
            )
        allow_missing_row = rq3_eval.score_pilot_submissions(
            pilot_dir / "pilot_manifest_organizer.json",
            full_json_files,
            pilot_db_path=pilot_db,
            strict_complete=False,
        )
        assert allow_missing_row["batch_complete"] is False
        assert allow_missing_row["db_missing_treatment_claims"] == 1
    finally:
        db_mod.reset_connection()
        db_mod.DB_PATH = orig_db_path
        storage_mod.BASE_STORAGE_DIR = orig_storage_dir
        if orig_env_db is None:
            os.environ.pop("VN_INVOICE_DB_PATH", None)
        else:
            os.environ["VN_INVOICE_DB_PATH"] = orig_env_db
        if orig_env_storage is None:
            os.environ.pop("VN_STORAGE_DIR", None)
        else:
            os.environ["VN_STORAGE_DIR"] = orig_env_storage
