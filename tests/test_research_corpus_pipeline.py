# -*- coding: utf-8 -*-
"""Unit tests for Phase R1 research corpus layout verification & zero-leakage splitting."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from scripts.research.verify_corpus_layout import (
    LAYOUT_REJECTED,
    LAYOUT_RETAIL,
    LAYOUT_SALES_EINVOICE,
    LAYOUT_VAT_B2B,
    build_zero_leakage_splits,
    classify_invoice_layout,
    compute_dhash,
    hamming_distance,
    validate_image_quality,
)


def test_classify_invoice_layout_b2b_vat():
    txt = (
        "HÓA ĐƠN GIÁ TRỊ GIA TĂNG Ký hiệu: 1C24TSS Số: 00161142 "
        "Mã số thuế: 0312479363 Cộng tiền hàng: 38.718.182 Tiền thuế GTGT 10%: 3.871.818 "
        "Tổng cộng tiền thanh toán: 42.590.000"
    )
    cohort, signals = classify_invoice_layout(txt)
    assert cohort == LAYOUT_VAT_B2B
    assert "gtgt_title" in signals
    assert "tax_code" in signals

    # DThai/mcocr structured gt_parse keys without full title
    cohort2, signals2 = classify_invoice_layout(
        "sohoadon 00161142 kyhieuhoadon 1C24TSS MST 0312479363 TongTienAVAT 42590000",
        metadata={"source_hint": LAYOUT_VAT_B2B},
    )
    assert cohort2 == LAYOUT_VAT_B2B
    assert len(signals2) >= 2


def test_classify_invoice_layout_retail_receipt():
    txt = (
        "MINIMART ANAN Chợ Sủi Phú Thị Gia Lâm HÓA ĐƠN BÁN HÀNG "
        "Tên hàng SL ĐVT Đơn giá Thành tiền Tổng cộng: 74,000 Tiền mặt: 100,000 Tiền trả lại: 26,000"
    )
    cohort, signals = classify_invoice_layout(txt)
    assert cohort == LAYOUT_RETAIL
    assert "retail_title" in signals

    # POS receipt mentioning MST should NOT be misclassified as B2B VAT
    pos_txt = (
        "Feel Coffee Express Thu ngân: CA03 Bán: Mạng Về - 01 MST: 0311223344 "
        "Số hoá đơn: 1662 Tổng tiền thanh toán: 22.000 Tiền khách đưa: 50.000 Tiền thối lại: 28.000 Wifi: abc"
    )
    cohort_pos, _ = classify_invoice_layout(pos_txt)
    assert cohort_pos == LAYOUT_RETAIL


def test_classify_invoice_layout_rejects_noise_and_faker():
    assert classify_invoice_layout("hello")[0] == LAYOUT_REJECTED
    assert classify_invoice_layout(
        "CĂN CƯỚC CÔNG DÂN Cộng hòa xã hội chủ nghĩa Việt Nam Độc lập tự do hạnh phúc Số 079099001234"
    )[0] == LAYOUT_REJECTED
    assert classify_invoice_layout(
        "Bùi và đối tác Công ty TNHH MTV 30 Số, Jane Số, Quận JaneThị xã, Hà Giang, Hungary MST 0102030405"
    )[0] == LAYOUT_REJECTED
    assert classify_invoice_layout(
        "Đây là một đoạn văn bản báo chí rất dài không hề chứa bất kỳ trường hóa đơn hay thanh toán nào."
    )[0] == LAYOUT_REJECTED
    # Rendered LaTeX bullet fakes (like Shin056) must be rejected
    assert classify_invoice_layout(
        "\\item Tên cửa hàng: Saigon Co.op \\item Tổng tiền thanh toán: 14.000,00"
    )[0] == LAYOUT_REJECTED


def test_validate_image_quality(tmp_path: Path):
    # Tiny image rejected
    tiny = tmp_path / "tiny.jpg"
    Image.new("RGB", (100, 100), (200, 200, 200)).save(tiny)
    ok, info = validate_image_quality(tiny)
    assert not ok and info["reason"] == "resolution_too_low"

    # Blank white image rejected
    blank = tmp_path / "blank.jpg"
    Image.new("RGB", (500, 700), (255, 255, 255)).save(blank)
    ok, info = validate_image_quality(blank)
    assert not ok and info["reason"] == "blank_or_low_contrast"

    # Valid patterned invoice-like image accepted
    good = tmp_path / "good.jpg"
    im = Image.new("RGB", (600, 800), (248, 248, 248))
    draw = ImageDraw.Draw(im)
    for y in range(40, 760, 40):
        draw.rectangle([40, y, 560, y + 18], fill=(30, 30, 30))
    im.save(good)
    ok, info = validate_image_quality(good)
    assert ok and len(info["dhash"]) == 16 and info["pixel_std"] > 10


def test_dhash_and_zero_leakage_splits():
    # Identical content at different resolutions should have very small Hamming distance
    base = Image.new("RGB", (400, 600), (255, 255, 255))
    draw = ImageDraw.Draw(base)
    draw.rectangle([20, 20, 380, 120], fill=(10, 10, 10))
    draw.rectangle([40, 200, 220, 400], fill=(80, 80, 80))
    draw.rectangle([260, 450, 380, 560], fill=(20, 20, 20))
    resized = base.resize((300, 450))
    h1 = compute_dhash(base)
    h2 = compute_dhash(resized)
    assert hamming_distance(h1, h2) <= 4

    # Build synthetic records with:
    # - 1 exact SHA dup (richer bbox record must win)
    # - 1 near-duplicate pair (must share source_family_id and never cross splits)
    # - 10 distinct families across 2 cohorts
    records = []
    for i in range(10):
        # Craft distinct 64-bit dHashes spaced far apart (> 16 bits)
        dh = f"{(0x0000000000000000 ^ (0xFFFF << ((i % 4) * 16)) ^ (i * 0x0F0F0F0F)):016x}"
        records.append({
            "id": f"ret_{i}",
            "sha256": f"{i + 1:064x}",
            "dhash": dh,
            "layout_cohort": LAYOUT_RETAIL,
            "source_repo": "repo_a",
            "has_bbox": False,
            "width": 600,
            "height": 800,
        })
    # Exact duplicate of ret_0 WITH bbox=True -> should replace ret_0
    records.append({
        "id": "ret_0_bbox",
        "sha256": f"{1:064x}",
        "dhash": records[0]["dhash"],
        "layout_cohort": LAYOUT_RETAIL,
        "source_repo": "repo_bbox",
        "has_bbox": True,
        "width": 600,
        "height": 800,
    })
    # Near-duplicate of ret_1 (1 bit flipped in dHash)
    near_dh = f"{(int(records[1]['dhash'], 16) ^ 1):016x}"
    records.append({
        "id": "ret_1_near",
        "sha256": f"{99:064x}",
        "dhash": near_dh,
        "layout_cohort": LAYOUT_RETAIL,
        "source_repo": "repo_b",
        "has_bbox": False,
        "width": 600,
        "height": 800,
    })
    # Add 5 B2B VAT records with widely separated hashes
    for j in range(5):
        dh_b2b = f"{(0xF0F00F0FA5A55A5A ^ (0xFF00FF << (j * 8))):016x}"
        records.append({
            "id": f"b2b_{j}",
            "sha256": f"{200 + j:064x}",
            "dhash": dh_b2b,
            "layout_cohort": LAYOUT_VAT_B2B,
            "source_repo": "repo_b2b",
            "has_bbox": False,
            "width": 1000,
            "height": 1400,
        })
    # Add rejected record that must be excluded
    records.append({
        "id": "bad_1",
        "sha256": f"{999:064x}",
        "dhash": "0" * 16,
        "layout_cohort": LAYOUT_REJECTED,
    })

    out = build_zero_leakage_splits(records, seed=42)
    audit = out["audit"]
    assert audit["rejected_in_split_gate"] == 1
    assert audit["exact_duplicates_removed"] == 1
    assert audit["sha256_cross_split_overlap"] == 0
    assert audit["source_family_cross_split_overlap"] == 0
    assert audit["near_duplicate_members_grouped"] >= 1

    # Verify ret_0_bbox won exact dedup and ret_1 / ret_1_near share the exact same family & split
    all_rows = [r for rows in out["splits"].values() for r in rows]
    by_id = {r["id"]: r for r in all_rows}
    assert "ret_0_bbox" in by_id and "ret_0" not in by_id
    assert by_id["ret_1"]["source_family_id"] == by_id["ret_1_near"]["source_family_id"]
    for sp, rows in out["splits"].items():
        ids = {r["id"] for r in rows}
        assert ("ret_1" in ids) == ("ret_1_near" in ids), f"Near-dup leaked across split {sp}"
    # Both cohorts present in sealed_test
    assert out["audit"]["split_cohort_counts"]["sealed_test"].get(LAYOUT_VAT_B2B, 0) >= 1
    assert out["audit"]["split_cohort_counts"]["sealed_test"].get(LAYOUT_RETAIL, 0) >= 1

    # Determinism check
    out2 = build_zero_leakage_splits(records, seed=42)
    assert out["audit"] == out2["audit"]


def test_gate_r1_regressions_chaining_pos_mixed_cohort_path_and_empty(tmp_path: Path):
    import pytest
    from scripts.research.collect_public_vn_invoices import _safe_corpus_image_path
    from scripts.research.verify_corpus_layout import verify_and_write_corpus

    # P1-01: Co.opMart / Co.opFood POS receipt mentioning MST + VAT must stay vn_retail_receipt
    coop_pos = (
        "Co.opMart XA LO HA NOI Ma so thue: 0305767459 PHIEU TINH TIEN "
        "Co gia tri xuat Hoa don GTGT trong ngay Quay: 08 Nhan vien: Kieu Diem So HD: 04036 "
        "Bao gom thue GTGT 5%: 4,152.18 Tong so tien thanh toan: 87,196.00 "
        "THONG TIN KHACH HANG THAN THIET"
    )
    assert classify_invoice_layout(coop_pos)[0] == LAYOUT_RETAIL

    # P1-01 Round 2: dthai_m_train_0129 (CỬA HÀNG NĂM OANH sausage receipt with phone number + Cộng tiền hàng)
    nam_oanh = (
        "Tên cửa hàng | CỬA HÀNG NĂM OANH | Địa chỉ | Thôn Phú Thủy, Gia Lâm | "
        "Số điện thoại | 0869322496 - 02438765210 | Số hóa đơn | SON55346 | "
        "Cộng tiền hàng | 9,000 | Xúc xích"
    )
    assert classify_invoice_layout(nam_oanh)[0] == LAYOUT_RETAIL

    # Round 2 taxonomy separation: TT78 2C24... is formal sales invoice, NOT GTGT VAT invoice
    sales_einv = "sohoadon | 00000168 | kyhieuhoadon | 2C24TAA | MST | 3401189661 | TongTienAVAT | 2057580"
    assert classify_invoice_layout(sales_einv)[0] == LAYOUT_SALES_EINVOICE
    vat_einv = "sohoadon | 00000229 | kyhieuhoadon | 1C24TYL | MST | 4201626883 | TongTienAVAT | 1628000"
    assert classify_invoice_layout(vat_einv)[0] == LAYOUT_VAT_B2B

    # Round 2/3 P2: Missing, malformed, or non-string dhash fails closed with ValueError
    for bad_dh in ("", None, 1234567890123456, "zzzz000000000000"):
        with pytest.raises(ValueError, match="dhash"):
            build_zero_leakage_splits([{
                "id": "bad_dhash",
                "sha256": f"{1:064x}",
                "dhash": bad_dh,
                "layout_cohort": LAYOUT_RETAIL,
            }])

    # P0-01: Chained near-duplicates (A~B dist 2, B~C dist 2, A~C dist 4) stay in ONE family
    # and yield cross_split_near_dup_pairs == 0; also test >12 chained members with zero cap leak!
    chain_recs = []
    base_h = 0x123456789ABCDEF0
    for idx in range(15):
        # Flip 2 consecutive bits per step (adjacent distance == 2, total chain > 12)
        dh = base_h
        for b in range(idx):
            dh ^= (1 << (b % 64))
        chain_recs.append({
            "id": f"chain_{idx}",
            "sha256": f"{500 + idx:064x}",
            "dhash": f"{dh:016x}",
            "layout_cohort": LAYOUT_RETAIL,
            "source_repo": "chain_repo",
            "has_bbox": False,
            "width": 600,
            "height": 800,
        })
    # Add 5 well-separated retail families so sealed_test is populated
    for k in range(5):
        chain_recs.append({
            "id": f"sep_{k}",
            "sha256": f"{700 + k:064x}",
            "dhash": f"{(0xFFFF00000000FFFF ^ (0x0F0F0F0F0000 << (k * 4))):016x}",
            "layout_cohort": LAYOUT_RETAIL,
            "source_repo": "sep_repo",
            "has_bbox": False,
            "width": 600,
            "height": 800,
        })
    # P1-02: Add 1 B2B record perceptually identical to chain_0 -> mixed family MUST preserve
    # each record's own layout_cohort AND route the mixed family strictly to train!
    chain_recs.append({
        "id": "chain_0_b2b",
        "sha256": f"{888:064x}",
        "dhash": f"{base_h:016x}",
        "layout_cohort": LAYOUT_VAT_B2B,
        "source_repo": "b2b_repo",
        "has_bbox": False,
        "width": 1000,
        "height": 1400,
    })
    res_chain = build_zero_leakage_splits(chain_recs, seed=7)
    assert res_chain["audit"]["cross_split_near_dup_pairs"] == 0
    assert res_chain["audit"]["mixed_cohort_families"] == 1
    assert res_chain["audit"]["clustering_policy"] == "union_find_connected_components"
    train_ids = {r["id"] for r in res_chain["splits"]["train"]}
    test_ids = {r["id"] for r in res_chain["splits"]["sealed_test"]}
    for idx in range(15):
        assert f"chain_{idx}" in train_ids
        assert f"chain_{idx}" not in test_ids
    assert "chain_0_b2b" in train_ids
    by_id = {r["id"]: r for rows in res_chain["splits"].values() for r in rows}
    assert by_id["chain_0"]["layout_cohort"] == LAYOUT_RETAIL
    assert by_id["chain_0_b2b"]["layout_cohort"] == LAYOUT_VAT_B2B
    assert by_id["chain_0"]["mixed_cohort_family"] is True

    # P2-01: Path traversal rejected by _safe_corpus_image_path
    out_dir = tmp_path / "mcocr_bbox"
    out_dir.mkdir()
    assert _safe_corpus_image_path(out_dir, "../escape.jpg") is None
    assert _safe_corpus_image_path(out_dir, "sub/file.jpg") is None
    assert _safe_corpus_image_path(out_dir, "..\\evil.jpg") is None
    assert _safe_corpus_image_path(out_dir, "valid_receipt.jpg") == (out_dir / "valid_receipt.jpg").resolve()

    # P2-02: Missing or empty raw_accepted.jsonl fails closed without writing artifacts
    empty_dir = tmp_path / "empty_corpus"
    empty_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        verify_and_write_corpus(empty_dir)
    (empty_dir / "raw_accepted.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        verify_and_write_corpus(empty_dir)
    assert not (empty_dir / "corpus_audit_report.json").exists()
