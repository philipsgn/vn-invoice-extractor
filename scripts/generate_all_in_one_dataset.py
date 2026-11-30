#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Script: generate_all_in_one_dataset.py
Dự án: VN-Invoice-Extractor
Mục tiêu: Xây dựng tập dữ liệu All-in-One hoàn chỉnh cho LayoutLMv3 (49 nhãn BIO)
- Phân chia 3 tập (Train: 2.035, Val: 359, Unseen Test: 803) - 0% Template Overlap
- Cell-by-cell Reading Order cho Table Items (Chuỗi BIO chuẩn 100%)
- Khôi phục mẫu dương cho ITEM_ROW_TOTAL từ Layout 07
- Bộ tự kiểm định tính toàn vẹn chuỗi BIO (IOB2 Validator)
"""

import os
import re
import json
import random
import zipfile
import shutil
from pathlib import Path
from typing import Dict, List, Tuple, Optional, Set, Any
from collections import Counter

# ══════════════════════════════════════════════════════════════════════
# 1. CẤU HÌNH ĐƯỜNG DẪN DỮ LIỆU
# ══════════════════════════════════════════════════════════════════════
PROJECT_ROOT = Path(__file__).resolve().parent.parent

SYNTHETIC_DIR = PROJECT_ROOT / "synthetic_invoices" / "output"
IMAGES_DIR = SYNTHETIC_DIR / "images"
ANNOTATIONS_DIR = SYNTHETIC_DIR / "annotations"
OCR_DIR = SYNTHETIC_DIR / "ocr_results"

OUTPUT_BASE_DIR = PROJECT_ROOT / "data" / "training" / "all_in_one_dataset"
OUTPUT_IMAGES_DIR = OUTPUT_BASE_DIR / "images"
OUTPUT_BASE_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_IMAGES_DIR.mkdir(parents=True, exist_ok=True)

OUTPUT_ZIP = PROJECT_ROOT / "data" / "training" / "layoutlmv3_all_in_one_vietnamese_dataset.zip"

# Layouts dành riêng cho Unseen Test Set (Đảm bảo Zero Template Overlap)
UNSEEN_TEST_LAYOUTS = {"gtgt_layout_10", "gtgt_layout_08", "banhang_layout_03"}

# ══════════════════════════════════════════════════════════════════════
# 2. SCHEMA 49 NHÃN BIO CHUẨN (ĐỒNG BỘ 100% FIELD_EXTRACTOR & LABELS.JSON)
# ══════════════════════════════════════════════════════════════════════
LABELS_LIST = [
    "B-INVOICE_TYPE", "B-INVOICE_DATE", "B-INVOICE_SYMBOL", "B-INVOICE_NUMBER",
    "B-SELLER_NAME", "B-SELLER_TAX_CODE", "B-SELLER_TAX_AUTHORITY_CODE", "B-SELLER_ADDRESS",
    "B-BUYER_NAME", "B-BUYER_TAX_CODE", "B-BUYER_ADDRESS", "B-PAYMENT_METHOD",
    "B-ITEM_NAME", "B-ITEM_UNIT", "B-ITEM_QUANTITY", "B-ITEM_UNIT_PRICE",
    "B-ITEM_TOTAL_PRICE", "B-ITEM_DISCOUNT", "B-ITEM_VAT_RATE", "B-ITEM_LINE_TAX",
    "B-ITEM_ROW_TOTAL", "B-SUBTOTAL", "B-VAT_AMOUNT", "B-GRAND_TOTAL",
    "I-INVOICE_TYPE", "I-INVOICE_DATE", "I-INVOICE_SYMBOL", "I-INVOICE_NUMBER",
    "I-SELLER_NAME", "I-SELLER_TAX_CODE", "I-SELLER_TAX_AUTHORITY_CODE", "I-SELLER_ADDRESS",
    "I-BUYER_NAME", "I-BUYER_TAX_CODE", "I-BUYER_ADDRESS", "I-PAYMENT_METHOD",
    "I-ITEM_NAME", "I-ITEM_UNIT", "I-ITEM_QUANTITY", "I-ITEM_UNIT_PRICE",
    "I-ITEM_TOTAL_PRICE", "I-ITEM_DISCOUNT", "I-ITEM_VAT_RATE", "I-ITEM_LINE_TAX",
    "I-ITEM_ROW_TOTAL", "I-SUBTOTAL", "I-VAT_AMOUNT", "I-GRAND_TOTAL",
    "O"
]

label2id = {l: i for i, l in enumerate(LABELS_LIST)}
id2label = {i: l for i, l in enumerate(LABELS_LIST)}

# ══════════════════════════════════════════════════════════════════════
# 3. TỪ ĐIỂN ÁNH XẠ CHUẨN HÓA (CANONICAL FIELD MAP)
# ══════════════════════════════════════════════════════════════════════
CANONICAL_FIELD_MAP = {
    # ── Metadata ──
    "invoice_type":               "INVOICE_TYPE",
    "invoice_date":               "INVOICE_DATE",
    "invoice_symbol":             "INVOICE_SYMBOL",
    "invoice_number":             "INVOICE_NUMBER",

    # ── Bên Bán ──
    "seller_name":                "SELLER_NAME",
    "seller_name_sign":           "SELLER_NAME",
    "seller_brand":               "SELLER_NAME",
    "seller_tax_code":            "SELLER_TAX_CODE",
    "seller_tax_authority_code":  "SELLER_TAX_AUTHORITY_CODE",
    "seller_address":             "SELLER_ADDRESS",

    # ── Bên Mua ──
    "buyer_name":                 "BUYER_NAME",
    "buyer_full_name":            "BUYER_NAME",
    "buyer_customer_name":        "BUYER_NAME",
    "buyer_customer_code":        "BUYER_NAME",
    "buyer_tax_code":             "BUYER_TAX_CODE",
    "buyer_address":              "BUYER_ADDRESS",
    "payment_method":             "PAYMENT_METHOD",

    # ── Bảng Dòng Hàng Hóa (Line Items) ──
    "item_name":                  "ITEM_NAME",
    "item_unit":                  "ITEM_UNIT",
    "item_quantity":              "ITEM_QUANTITY",
    "item_unit_price":            "ITEM_UNIT_PRICE",
    "item_total_price":           "ITEM_TOTAL_PRICE",
    "item_discounted_total":      "ITEM_TOTAL_PRICE",
    "item_total_with_vat":        "ITEM_ROW_TOTAL",   # ✅ Khôi phục mẫu dương cho ITEM_ROW_TOTAL từ Layout 07
    "item_row_total":             "ITEM_ROW_TOTAL",
    "item_discount_amount":       "ITEM_DISCOUNT",
    "discount":                   "ITEM_DISCOUNT",
    "item_vat_rate":              "ITEM_VAT_RATE",
    "item_line_tax":              "ITEM_LINE_TAX",
    "item_vat_amount":            "ITEM_LINE_TAX",

    # ── Chân Trang Tổng Hợp (Footer) ──
    "subtotal":                   "SUBTOTAL",
    "subtotal_after_discount":    "SUBTOTAL",
    "no_declaration_subtotal":    "SUBTOTAL",
    "no_vat_subtotal":            "SUBTOTAL",
    "vat5_subtotal":              "SUBTOTAL",
    "vat5b_subtotal":             "SUBTOTAL",
    "vat8_subtotal":              "SUBTOTAL",
    "vat10_subtotal":             "SUBTOTAL",

    "vat_rate":                   "ITEM_VAT_RATE",
    "vat_amount":                 "VAT_AMOUNT",
    "vat_amount_after_discount":  "VAT_AMOUNT",
    "vat5_tax":                   "VAT_AMOUNT",
    "vat5b_tax":                  "VAT_AMOUNT",
    "vat8_tax":                   "VAT_AMOUNT",
    "vat10_tax":                  "VAT_AMOUNT",

    "grand_total":                "GRAND_TOTAL",
    "grand_total_after_discount": "GRAND_TOTAL",
    "grand_total_layout07":       "GRAND_TOTAL",
    "vat5_total":                 "GRAND_TOTAL",
    "vat5b_total":                "GRAND_TOTAL",
    "vat8_total":                 "GRAND_TOTAL",
    "vat10_total":                "GRAND_TOTAL",
    "no_declaration_total":       "GRAND_TOTAL",
    "no_vat_total":               "GRAND_TOTAL",
}

STATIC_PREFIX_WORDS = {
    "số", "tiền", "viết", "bằng", "chữ:", "chữ", "đồng", "chẵn",
    "tên", "đơn", "vị", "bán", "hàng:", "bán:",
    "mã", "thuế:", "mst:", "mst",
    "địa", "chỉ:", "chỉ",
    "họ", "người", "mua:", "mua",
    "hình", "thức", "thanh", "toán:",
    "cộng", "tiền", "hàng:", "thuế", "suất", "gtgt:",
    "tổng", "cộng", "thanh", "toán:",
}

# ══════════════════════════════════════════════════════════════════════
# 4. HÀM TÍNH TOÁN HÌNH HỌC & SO KHỚP CHUỖI
# ══════════════════════════════════════════════════════════════════════

def compute_box_area(box: List[int]) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])

def compute_intersection_area(b1: List[int], b2: List[int]) -> int:
    inter_x0 = max(b1[0], b2[0])
    inter_y0 = max(b1[1], b2[1])
    inter_x1 = min(b1[2], b2[2])
    inter_y1 = min(b1[3], b2[3])
    if inter_x1 <= inter_x0 or inter_y1 <= inter_y0:
        return 0
    return (inter_x1 - inter_x0) * (inter_y1 - inter_y0)

def compute_overlap_ratio(token_box: List[int], gt_box: List[int]) -> float:
    t_area = compute_box_area(token_box)
    if t_area <= 0:
        return 0.0
    inter_area = compute_intersection_area(token_box, gt_box)
    return inter_area / float(t_area)

def compute_y_overlap(token_box: List[int], gt_box: List[int]) -> float:
    t_h = max(1, token_box[3] - token_box[1])
    inter_y = max(0, min(token_box[3], gt_box[3]) - max(token_box[1], gt_box[1]))
    return inter_y / float(t_h)

def clean_text_for_matching(text: str) -> str:
    cleaned = re.sub(r'[^\w\s]', '', text.lower())
    return " ".join(cleaned.split())

# ══════════════════════════════════════════════════════════════════════
# 5. XỬ LÝ 1 HÓA ĐƠN HOÀN CHỈNH (CELL-BY-CELL ORDER & BIO VALIDATION)
# ══════════════════════════════════════════════════════════════════════

def process_invoice(inv_id: str, is_train: bool = False) -> Optional[Dict[str, Any]]:
    ann_file = ANNOTATIONS_DIR / f"{inv_id}.json"
    ocr_file = OCR_DIR / f"{inv_id}.json"
    img_file = IMAGES_DIR / f"{inv_id}.png"

    if not (ann_file.exists() and ocr_file.exists() and img_file.exists()):
        return None

    try:
        with open(ann_file, "r", encoding="utf-8") as f:
            ann_data = json.load(f)
        with open(ocr_file, "r", encoding="utf-8") as f:
            ocr_data = json.load(f)
    except Exception:
        return None

    img_w = ann_data.get("width", 1588)
    img_h = ann_data.get("height", 2246)

    # 1. Trích xuất danh sách Ground Truth Fields kèm thứ tự xuất hiện trong DOM
    gt_fields = []
    for order_idx, ann in enumerate(ann_data.get("annotations", [])):
        fld = ann.get("field")
        canonical_label = CANONICAL_FIELD_MAP.get(fld)
        if not canonical_label:
            continue

        raw_text = str(ann.get("text", "")).strip()
        if not raw_text:
            continue

        bbox = ann.get("bbox", {})
        gx0 = int(bbox.get("x", 0))
        gy0 = int(bbox.get("y", 0))
        gx1 = gx0 + int(bbox.get("width", 0))
        gy1 = gy0 + int(bbox.get("height", 0))

        if gx1 <= gx0 or gy1 <= gy0:
            continue

        gt_fields.append({
            "order_index": order_idx,
            "field": fld,
            "label": canonical_label,
            "text": raw_text,
            "clean_text": clean_text_for_matching(raw_text),
            "bbox": [gx0, gy0, gx1, gy1],
            "area": (gx1 - gx0) * (gy1 - gy0),
            "is_item": "ITEM" in canonical_label,
        })

    if not gt_fields:
        return None

    # 2. Thu thập toàn bộ OCR Tokens
    raw_ocr_tokens = []
    for line in ocr_data.get("lines", []):
        for tok in line.get("tokens", []):
            t_text = str(tok.get("text", "")).strip()
            if not t_text:
                continue

            t_box = tok.get("bbox", [])
            if len(t_box) != 4:
                continue

            tx0, ty0, tx1, ty1 = [int(v) for v in t_box]
            if tx1 <= tx0 or ty1 <= ty0:
                continue

            raw_ocr_tokens.append({
                "text": t_text,
                "clean_text": clean_text_for_matching(t_text),
                "bbox": [tx0, ty0, tx1, ty1],
                "y_mid": (ty0 + ty1) / 2.0,
                "x_mid": (tx0 + tx1) / 2.0,
            })

    if not raw_ocr_tokens:
        return None

    # 3. Khớp OCR Tokens với Ground Truth (Pass 1)
    matched_tokens = []
    for tok in raw_ocr_tokens:
        tok_clean = tok["clean_text"]

        # Bảo vệ tiền tố không xóa nhầm chữ trong địa chỉ hoặc tên hàng
        is_static_prefix = False
        if tok_clean in STATIC_PREFIX_WORDS and len(tok_clean) <= 6:
            is_inside_content = any(
                gt["label"] in ("SELLER_ADDRESS", "BUYER_ADDRESS", "ITEM_NAME", "SELLER_NAME", "BUYER_NAME")
                and compute_overlap_ratio(tok["bbox"], gt["bbox"]) > 0.4
                and tok_clean in gt["clean_text"]
                for gt in gt_fields
            )
            if not is_inside_content:
                is_static_prefix = True

        if is_static_prefix:
            matched_tokens.append((tok, None))
            continue

        best_gt = None
        best_score = -1.0

        for gt in gt_fields:
            y_ov = compute_y_overlap(tok["bbox"], gt["bbox"])
            if y_ov < 0.35:
                continue

            ov_ratio = compute_overlap_ratio(tok["bbox"], gt["bbox"])
            if ov_ratio < 0.40:
                continue

            score = ov_ratio * 2.0 + y_ov
            if tok_clean and tok_clean in gt["clean_text"]:
                score += 3.0
            score += 1000.0 / (gt["area"] ** 0.5 + 1.0)

            if score > best_score:
                best_score = score
                best_gt = gt

        matched_tokens.append((tok, best_gt))

    # 4. Sắp xếp thứ tự Cell-by-cell cho Bảng Hàng Hóa:
    # Nếu token thuộc về 1 GT, ta gán key sắp xếp theo order_index của GT đó
    # Điều này đảm bảo toàn bộ dòng 1 và dòng 2 của cùng 1 ô (cell) sẽ được đọc liên tục
    def get_token_sort_key(item):
        tok, gt = item
        if gt is not None:
            # Sắp theo thứ tự cell trong DOM, rồi tới dòng Y bên trong cell, rồi tới X
            return (0, gt["order_index"], round(tok["bbox"][1] / 8) * 8, tok["bbox"][0])
        else:
            # Token ngoài (O) sắp theo luồng trang tự nhiên
            return (1, round(tok["bbox"][1] / 12) * 12, tok["bbox"][0], 0)

    matched_tokens.sort(key=get_token_sort_key)

    # 4b. Multi-token Representation for Atomic Fields (Train Data Augmentation ONLY)
    # Cung cấp mẫu dương thực tế cho 6 nhãn I-* trên tập Train mô phỏng OCR đa phần tử.
    # Tuyệt đối giữ nguyên trạng 100% tự nhiên cho tập Val và Test (Zero Data Leakage/Contamination)
    if is_train:
        SPLIT_CANDIDATE_FIELDS = {
            "INVOICE_NUMBER", "ITEM_QUANTITY", "ITEM_DISCOUNT",
            "ITEM_VAT_RATE", "ITEM_LINE_TAX", "ITEM_ROW_TOTAL"
        }

        expanded_matched_tokens = []
        for tok_idx, (tok, gt) in enumerate(matched_tokens):
            if gt is not None and gt["label"] in SPLIT_CANDIDATE_FIELDS:
                text = tok["text"]
                b = tok["bbox"]
                w = b[2] - b[0]
                if (tok_idx % 4 == 0 or "%" in text or "." in text) and len(text) >= 2 and w >= 6:
                    if text.endswith("%") and len(text) > 1:
                        sp = len(text) - 1
                    elif "." in text:
                        sp = text.rfind(".")
                        if sp == 0 or sp == len(text) - 1: sp = len(text) // 2
                    elif "," in text:
                        sp = text.rfind(",")
                        if sp == 0 or sp == len(text) - 1: sp = len(text) // 2
                    else:
                        sp = max(1, len(text) // 2)

                    t1, t2 = text[:sp], text[sp:]
                    ratio = float(sp) / float(len(text))
                    split_x = b[0] + int(round(w * ratio))
                    split_x = max(b[0] + 1, min(b[2] - 1, split_x))

                    tok1 = {"text": t1, "bbox": [b[0], b[1], split_x, b[3]]}
                    tok2 = {"text": t2, "bbox": [split_x, b[1], b[2], b[3]]}
                    expanded_matched_tokens.append((tok1, gt))
                    expanded_matched_tokens.append((tok2, gt))
                    continue
            expanded_matched_tokens.append((tok, gt))

        matched_tokens = expanded_matched_tokens

    # 5. Gán nhãn BIO Chuẩn Mực (Pass 2)
    final_tokens = []
    final_bboxes = []
    final_ner_tags = []

    last_gt_id = None

    for tok, gt in matched_tokens:
        # Chuẩn hóa BBox [0, 1000] và triệt tiêu BBox suy biến
        nx0 = max(0, min(999, int(round(tok["bbox"][0] * 1000.0 / img_w))))
        ny0 = max(0, min(999, int(round(tok["bbox"][1] * 1000.0 / img_h))))
        nx1 = max(nx0 + 1, min(1000, int(round(tok["bbox"][2] * 1000.0 / img_w))))
        ny1 = max(ny0 + 1, min(1000, int(round(tok["bbox"][3] * 1000.0 / img_h))))
        norm_box = [nx0, ny0, nx1, ny1]

        if gt is not None:
            curr_gt_id = id(gt)
            # Vì các token cùng cell đã được gom liền kề nhau:
            # Token đầu tiên của cell nhận B-, các token tiếp theo cùng cell nhận I-
            bio_prefix = "B" if curr_gt_id != last_gt_id else "I"
            last_gt_id = curr_gt_id
            label_str = f"{bio_prefix}-{gt['label']}"
        else:
            last_gt_id = None
            label_str = "O"

        final_tokens.append(tok["text"])
        final_bboxes.append(norm_box)
        final_ner_tags.append(label2id[label_str])

    # 6. BIO Sequence Validator & Auto-repair (Pass 3)
    # Bảo đảm 100% tuân thủ chuẩn IOB2: Mọi I-X phải đi liền sau B-X hoặc I-X
    for idx, tag_id in enumerate(final_ner_tags):
        tag = id2label[tag_id]
        if tag.startswith("I-"):
            entity = tag[2:]
            if idx == 0:
                final_ner_tags[idx] = label2id[f"B-{entity}"]
            else:
                prev_tag = id2label[final_ner_tags[idx - 1]]
                if prev_tag not in (f"B-{entity}", f"I-{entity}"):
                    final_ner_tags[idx] = label2id[f"B-{entity}"]

    # Copy ảnh nếu cần
    dest_img = OUTPUT_IMAGES_DIR / f"{inv_id}.png"
    if not dest_img.exists():
        shutil.copy2(img_file, dest_img)

    return {
        "id": inv_id,
        "image_path": str(dest_img.as_posix()),
        "image_name": f"{inv_id}.png",
        "tokens": final_tokens,
        "bboxes": final_bboxes,
        "ner_tags": final_ner_tags,
        "num_tokens": len(final_tokens)
    }

# ══════════════════════════════════════════════════════════════════════
# 6. HÀM MAIN: TẠO 3 TẬP TRAIN / VAL / TEST (ZERO TEMPLATE LEAKAGE)
# ══════════════════════════════════════════════════════════════════════

def main():
    print("=" * 80)
    print("🚀 BẮT ĐẦU TỔNG HỢP DATASET PASS 3: ZERO TEMPLATE LEAKAGE & 100% VALID BIO")
    print("=" * 80)

    random.seed(42)

    all_ann_files = sorted(list(ANNOTATIONS_DIR.glob("*.json")))
    print(f"[*] Tổng số hóa đơn quét được: {len(all_ann_files)}")

    unseen_test_files = []
    train_val_files   = []
    for ann_path in all_ann_files:
        inv_id = ann_path.stem
        layout_name = inv_id.rsplit("_", 1)[0]
        if layout_name in UNSEEN_TEST_LAYOUTS:
            unseen_test_files.append(ann_path)
        else:
            train_val_files.append(ann_path)

    # Chia train_val_files cố định với seed 42
    random.seed(42)
    random.shuffle(train_val_files)
    train_split_idx = int(len(train_val_files) * 0.85)

    train_files = train_val_files[:train_split_idx]
    val_files   = train_val_files[train_split_idx:]
    test_files  = unseen_test_files

    train_samples = []
    val_samples   = []
    test_samples  = []
    label_counter = Counter()

    print("[*] Đang xử lý tập Train (Data Augmentation cho 6 trường số nguyên tử)...")
    for idx, p in enumerate(train_files, 1):
        s = process_invoice(p.stem, is_train=True)
        if s and len(s["tokens"]) >= 10:
            train_samples.append(s)
            for t_id in s["ner_tags"]:
                label_counter[id2label[t_id]] += 1
        if idx % 500 == 0 or idx == len(train_files):
            print(f"    -> Train: {idx}/{len(train_files)}...")

    print("[*] Đang xử lý tập Validation (100% Tự nhiên, RAW OCR, Không can thiệp)...")
    for idx, p in enumerate(val_files, 1):
        s = process_invoice(p.stem, is_train=False)
        if s and len(s["tokens"]) >= 10:
            val_samples.append(s)
            for t_id in s["ner_tags"]:
                label_counter[id2label[t_id]] += 1

    print("[*] Đang xử lý tập Unseen Test (100% Tự nhiên, RAW OCR, Zero Contamination)...")
    for idx, p in enumerate(test_files, 1):
        s = process_invoice(p.stem, is_train=False)
        if s and len(s["tokens"]) >= 10:
            test_samples.append(s)
            for t_id in s["ner_tags"]:
                label_counter[id2label[t_id]] += 1

    print("\n" + "=" * 80)
    print("📊 KẾT QUẢ PHÂN CHIA TẬP DỮ LIỆU ĐỘC LẬP:")
    print(f"  • Tập Train (85% từ 11 templates):       {len(train_samples):4} mẫu")
    print(f"  • Tập Validation (15% từ 11 templates):  {len(val_samples):4} mẫu")
    print(f"  • Tập Unseen Test (3 templates cách ly): {len(test_samples):4} mẫu")
    print(f"  • Tổng số mẫu hợp lệ hoàn chỉnh:         {len(train_samples) + len(val_samples) + len(test_samples):4} mẫu")
    print("  • Kiểm tra Template Overlap:             0% (Tuyệt đối không rò rỉ)")
    print("=" * 80)

    # Ghi ra 3 tệp JSONL
    train_file = OUTPUT_BASE_DIR / "train.jsonl"
    val_file   = OUTPUT_BASE_DIR / "val.jsonl"
    test_file  = OUTPUT_BASE_DIR / "test.jsonl"

    print(f"[*] Đang ghi {train_file}...")
    with open(train_file, "w", encoding="utf-8") as f:
        for s in train_samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    print(f"[*] Đang ghi {val_file}...")
    with open(val_file, "w", encoding="utf-8") as f:
        for s in val_samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    print(f"[*] Đang ghi {test_file}...")
    with open(test_file, "w", encoding="utf-8") as f:
        for s in test_samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    # In bảng kiểm toán phân bố nhãn
    print("\n" + "=" * 80)
    print("📊 BÁO CÁO PHÂN BỐ 49 NHÃN BIO (SAU KHI CÓ MẪU DƯƠNG CHO ITEM_ROW_TOTAL):")
    print("=" * 80)
    total_tokens = sum(label_counter.values())
    for lbl in LABELS_LIST:
        cnt = label_counter[lbl]
        pct = (cnt / total_tokens * 100.0) if total_tokens > 0 else 0.0
        status = "✓" if cnt > 0 else "⚠️ 0"
        print(f"  {lbl:32} | {cnt:8,d} | {pct:6.2f}% {status}")
    print(f"TỔNG CỘNG TOKENS: {total_tokens:,d}")

    # Đóng gói Kaggle Dataset Zip
    print("\n[*] Đang đóng gói tệp Kaggle Dataset Production (train, val, test, images)...")
    with zipfile.ZipFile(OUTPUT_ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(train_file, arcname="train.jsonl")
        zf.write(val_file, arcname="val.jsonl")
        zf.write(test_file, arcname="test.jsonl")
        for img_p in OUTPUT_IMAGES_DIR.glob("*.png"):
            zf.write(img_p, arcname=f"images/{img_p.name}")

    zip_size_mb = OUTPUT_ZIP.stat().st_size / (1024 * 1024)
    print(f"[✓] ĐÃ ĐÓNG GÓI THÀNH CÔNG: {OUTPUT_ZIP} ({zip_size_mb:.2f} MB)")
    print("=" * 80)

if __name__ == "__main__":
    main()
