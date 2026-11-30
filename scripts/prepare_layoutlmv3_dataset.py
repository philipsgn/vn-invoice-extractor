#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Script: prepare_layoutlmv3_dataset.py
Dự án: VN-Invoice-Extractor
Mục tiêu: Tạo bộ dữ liệu huấn luyện All-in-One cho LayoutLMv3 với 49 nhãn BIO chuẩn.
Sinh ảnh hóa đơn điện tử tổng hợp, tính tọa độ BBox [0, 1000] và gán nhãn BIO chính xác,
đóng gói thành tệp .zip sẵn sàng upload lên Kaggle Dataset.
"""

import os
import json
import random
import zipfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

DATA_DIR = Path("data/training/layoutlmv3_data")
IMAGES_DIR = DATA_DIR / "images"
DATA_DIR.mkdir(parents=True, exist_ok=True)
IMAGES_DIR.mkdir(parents=True, exist_ok=True)

OUTPUT_ZIP = Path("data/training/layoutlmv3_vietnamese_invoice_dataset.zip")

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

SELLERS = [
    ("CÔNG TY CỔ PHẦN CÔNG NGHỆ THÔNG TIN FPT", "0101248141", "Số 10 Phố Phạm Văn Bạch, Cầu Giấy, Hà Nội"),
    ("CÔNG TY TNHH PHẦN MỀM FPT SOFTWARE", "0101778899", "Khu Công nghệ cao Hòa Lạc, Thạch Thất, Hà Nội"),
    ("CÔNG TY TNHH THƯƠNG MẠI & DỊCH VỤ AN KHANG", "0309876543", "Tầng 5, Tòa nhà Vincom Center, Quận 1, TP.HCM"),
    ("CÔNG TY CỔ PHẦN THIẾT BỊ VĂN PHÒNG MINH ĐỨC", "0401239876", "124 Đường Nguyễn Trãi, Thanh Xuân, Hà Nội"),
    ("TỔNG CÔNG TY VIỄN THÔNG VIETTEL", "0100109106", "Số 1 Giang Văn Minh, Ba Đình, Hà Nội"),
    ("CÔNG TY CỔ PHẦN BÁN LẺ KỸ THUẬT SỐ FPT", "0105777650", "261-263 Khánh Hội, Phường 2, Quận 4, TP.HCM"),
]

BUYERS = [
    ("CÔNG TY CỔ PHẦN ĐẦU TƯ VÀ THƯƠNG MẠI ĐẠI VIỆT", "0301112233", "Số 45 Đường Pasteur, Bến Nghé, Quận 1, TP.HCM"),
    ("CÔNG TY TNHH GIẢI PHÁP SỐ THIÊN NAM", "0108889999", "Tầng 8 Tòa nhà Landmark 72, Nam Từ Liêm, Hà Nội"),
    ("CÔNG TY CỔ PHẦN XÂY DỰNG VÀ ĐẦU TƯ HÒA BÌNH", "0301234567", "235 Võ Thị Sáu, Phường 7, Quận 3, TP.HCM"),
    ("TRƯỜNG ĐẠI HỌC CÔNG NGHỆ THÔNG TIN ĐHQG-HCM", "0304567890", "Khu phố 6, Linh Trung, TP. Thủ Đức, TP.HCM"),
]

ITEMS = [
    ("Máy tính xách tay Dell Latitude", "Cái", [1, 2, 5], 18500000),
    ("Màn hình máy tính Dell 24 inch IPS", "Chiếc", [2, 4, 10], 3600000),
    ("Bàn phím cơ không dây Logitech MX", "Cái", [3, 5, 12], 2200000),
    ("Chuột quang không dây Silent", "Cái", [5, 10, 20], 450000),
    ("Dịch vụ bảo trì hệ thống máy chủ", "Gói", [1, 1], 15000000),
    ("Bộ phát Wifi Mesh công nghiệp", "Bộ", [2, 3], 4800000),
    ("Giấy in A4 Double A 70gsm", "Ram", [10, 20, 50], 75000),
    ("Cáp mạng Cat6 UTP 305m", "Thùng", [1, 2], 2100000),
    ("Ổ cứng SSD Samsung 1TB NVMe", "Chiếc", [2, 5], 2450000),
]

def generate_invoice(idx: int):
    # Kích thước ảnh chuẩn 1000 x 1400 px
    w, h = 1000, 1400
    img = Image.new("RGB", (w, h), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    try:
        font = ImageFont.truetype("arial.ttf", 16)
        font_title = ImageFont.truetype("arialbd.ttf", 24)
        font_header = ImageFont.truetype("arialbd.ttf", 17)
        font_bold = ImageFont.truetype("arialbd.ttf", 15)
        font_small = ImageFont.truetype("arial.ttf", 14)
    except Exception:
        font = ImageFont.load_default()
        font_title = font
        font_header = font
        font_bold = font
        font_small = font

    tokens = []
    bboxes = []
    ner_tags = []

    def add_token(text: str, x0: int, y0: int, x1: int, y1: int, label: str):
        # Scale to [0, 1000]
        bx0 = int(min(max(x0 * 1000 / w, 0), 1000))
        by0 = int(min(max(y0 * 1000 / h, 0), 1000))
        bx1 = int(min(max(x1 * 1000 / w, 0), 1000))
        by1 = int(min(max(y1 * 1000 / h, 0), 1000))
        if bx1 <= bx0: bx1 = bx0 + 1
        if by1 <= by0: by1 = by0 + 1

        tokens.append(text)
        bboxes.append([bx0, by0, bx1, by1])
        ner_tags.append(label2id.get(label, label2id["O"]))

    def draw_and_tag(text: str, start_x: int, start_y: int, b_label: str, i_label: str, fnt=font, color=(0, 0, 0)):
        words = text.split()
        cur_x = start_x
        for i, word in enumerate(words):
            bbox = fnt.getbbox(word)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            draw.text((cur_x, start_y), word, fill=color, font=fnt)
            lbl = b_label if i == 0 else i_label
            add_token(word, cur_x, start_y, cur_x + tw, start_y + th, lbl)
            cur_x += tw + 6

    # 1. Vẽ Viền Khung Hóa đơn
    draw.rectangle([(20, 20), (w - 20, h - 20)], outline=(180, 180, 180), width=2)

    # 2. Tiêu đề Hóa Đơn
    draw_and_tag("HÓA ĐƠN GIÁ TRỊ GIA TĂNG", 320, 45, "B-INVOICE_TYPE", "I-INVOICE_TYPE", fnt=font_title, color=(20, 50, 130))

    # Ký hiệu & Số hóa đơn
    inv_num = f"{random.randint(1000000, 9999999)}"
    inv_symbol = random.choice(["1C26TAA", "1C26TBB", "2C26TMM"])
    inv_date = f"{random.randint(1, 28):02d}/{random.randint(1, 12):02d}/2026"

    draw.text((w - 250, 50), "Ký hiệu:", fill=(80, 80, 80), font=font_small)
    draw_and_tag(inv_symbol, w - 180, 50, "B-INVOICE_SYMBOL", "I-INVOICE_SYMBOL", fnt=font_bold)

    draw.text((w - 250, 75), "Số HĐ:", fill=(80, 80, 80), font=font_small)
    draw_and_tag(inv_num, w - 180, 75, "B-INVOICE_NUMBER", "I-INVOICE_NUMBER", fnt=font_bold, color=(180, 20, 20))

    date_str = f"Ngày {inv_date}"
    draw_and_tag(date_str, 420, 85, "B-INVOICE_DATE", "I-INVOICE_DATE", fnt=font_small)

    # Đường kẻ ngang ngăn cách
    draw.line([(30, 120), (w - 30, 120)], fill=(200, 200, 200), width=1)

    # 3. Thông tin Bên Bán (Seller)
    seller_name, seller_tax, seller_addr = random.choice(SELLERS)
    draw_and_tag(seller_name, 50, 135, "B-SELLER_NAME", "I-SELLER_NAME", fnt=font_header, color=(0, 40, 100))

    draw.text((50, 168), "Mã số thuế:", fill=(80, 80, 80), font=font)
    draw_and_tag(seller_tax, 150, 168, "B-SELLER_TAX_CODE", "I-SELLER_TAX_CODE", fnt=font_bold)

    draw.text((50, 195), "Địa chỉ:", fill=(80, 80, 80), font=font)
    draw_and_tag(seller_addr, 120, 195, "B-SELLER_ADDRESS", "I-SELLER_ADDRESS", fnt=font_small)

    draw.line([(30, 230), (w - 30, 230)], fill=(200, 200, 200), width=1)

    # 4. Thông tin Bên Mua (Buyer)
    buyer_name, buyer_tax, buyer_addr = random.choice(BUYERS)
    draw.text((50, 245), "Đơn vị mua:", fill=(80, 80, 80), font=font)
    draw_and_tag(buyer_name, 150, 245, "B-BUYER_NAME", "I-BUYER_NAME", fnt=font_bold)

    draw.text((50, 275), "Mã số thuế:", fill=(80, 80, 80), font=font)
    draw_and_tag(buyer_tax, 150, 275, "B-BUYER_TAX_CODE", "I-BUYER_TAX_CODE", fnt=font_bold)

    draw.text((50, 305), "Địa chỉ:", fill=(80, 80, 80), font=font)
    draw_and_tag(buyer_addr, 120, 305, "B-BUYER_ADDRESS", "I-BUYER_ADDRESS", fnt=font_small)

    draw.text((50, 335), "Hình thức TT:", fill=(80, 80, 80), font=font)
    pay_method = random.choice(["Chuyển khoản (TM/CK)", "Chuyển khoản ngân hàng", "Tiền mặt"])
    draw_and_tag(pay_method, 160, 335, "B-PAYMENT_METHOD", "I-PAYMENT_METHOD", fnt=font)

    # 5. Bảng Hàng Hóa Dịch Vụ
    table_top = 380
    draw.rectangle([(40, table_top), (w - 40, table_top + 35)], fill=(240, 245, 250), outline=(180, 180, 180))

    headers = [("STT", 50), ("Tên hàng hóa, dịch vụ", 120), ("ĐVT", 450), ("Số lượng", 530), ("Đơn giá", 640), ("Thành tiền", 790)]
    for hname, hx in headers:
        draw.text((hx, table_top + 8), hname, fill=(0, 0, 0), font=font_bold)

    cur_y = table_top + 45
    subtotal = 0
    num_items = random.randint(2, 5)
    selected_items = random.sample(ITEMS, num_items)

    for row_idx, (iname, iunit, qlist, iprice) in enumerate(selected_items, 1):
        iqty = random.choice(qlist)
        itotal = iqty * iprice
        subtotal += itotal

        draw.text((55, cur_y), str(row_idx), fill=(50, 50, 50), font=font)
        draw_and_tag(iname, 120, cur_y, "B-ITEM_NAME", "I-ITEM_NAME", fnt=font)
        draw_and_tag(iunit, 455, cur_y, "B-ITEM_UNIT", "I-ITEM_UNIT", fnt=font)
        draw_and_tag(f"{iqty:,}", 545, cur_y, "B-ITEM_QUANTITY", "I-ITEM_QUANTITY", fnt=font)
        draw_and_tag(f"{iprice:,}", 645, cur_y, "B-ITEM_UNIT_PRICE", "I-ITEM_UNIT_PRICE", fnt=font)
        draw_and_tag(f"{itotal:,}", 795, cur_y, "B-ITEM_TOTAL_PRICE", "I-ITEM_TOTAL_PRICE", fnt=font_bold)

        draw.line([(40, cur_y + 30), (w - 40, cur_y + 30)], fill=(230, 230, 230), width=1)
        cur_y += 38

    # 6. Footer (Tổng tiền & Thuế GTGT)
    vat_rate = random.choice([8, 10])
    vat_amount = int(subtotal * vat_rate / 100)
    grand_total = subtotal + vat_amount

    footer_y = max(cur_y + 30, 750)
    draw.line([(40, footer_y), (w - 40, footer_y)], fill=(180, 180, 180), width=2)

    draw.text((450, footer_y + 15), "Cộng tiền hàng:", fill=(50, 50, 50), font=font_bold)
    draw_and_tag(f"{subtotal:,}", 750, footer_y + 15, "B-SUBTOTAL", "I-SUBTOTAL", fnt=font_bold)

    draw.text((450, footer_y + 45), f"Thuế suất GTGT {vat_rate}%:", fill=(50, 50, 50), font=font)
    draw.text((450, footer_y + 70), "Tiền thuế GTGT:", fill=(50, 50, 50), font=font_bold)
    draw_and_tag(f"{vat_amount:,}", 750, footer_y + 70, "B-VAT_AMOUNT", "I-VAT_AMOUNT", fnt=font_bold)

    draw.line([(450, footer_y + 100), (w - 40, footer_y + 100)], fill=(200, 200, 200), width=1)

    draw.text((450, footer_y + 115), "TỔNG CỘNG THANH TOÁN:", fill=(180, 20, 20), font=font_title)
    draw_and_tag(f"{grand_total:,}", 750, footer_y + 118, "B-GRAND_TOTAL", "I-GRAND_TOTAL", fnt=font_title, color=(180, 20, 20))

    # Chữ ký số
    draw.rectangle([(w - 320, footer_y + 180), (w - 60, footer_y + 260)], outline=(0, 150, 0), width=1)
    draw.text((w - 305, footer_y + 190), "ĐÃ KÝ BỞI: " + seller_name[:20], fill=(0, 120, 0), font=font_small)
    draw.text((w - 305, footer_y + 215), f"Ngày ký: {inv_date}", fill=(0, 120, 0), font=font_small)

    img_filename = f"inv_{idx:04d}.png"
    img_path = IMAGES_DIR / img_filename
    img.save(img_path, format="PNG")

    return {
        "id": f"inv_{idx:04d}",
        "image_path": str(img_path.as_posix()),
        "image_name": img_filename,
        "tokens": tokens,
        "bboxes": bboxes,
        "ner_tags": ner_tags,
    }

def main():
    print("[*] Đang khởi tạo tập dữ liệu huấn luyện LayoutLMv3 All-in-One (49 nhãn BIO)...")
    TOTAL_INVOICES = 120
    dataset = []

    for i in range(TOTAL_INVOICES):
        example = generate_invoice(i)
        dataset.append(example)
        if (i + 1) % 20 == 0:
            print(f"    -> Đã tạo {i + 1}/{TOTAL_INVOICES} hóa đơn mẫu")

    # Chia train (85%) và test (15%)
    random.seed(42)
    random.shuffle(dataset)
    split_idx = int(len(dataset) * 0.85)
    train_data = dataset[:split_idx]
    test_data = dataset[split_idx:]

    train_path = DATA_DIR / "train.jsonl"
    test_path = DATA_DIR / "test.jsonl"

    with open(train_path, "w", encoding="utf-8") as f:
        for ex in train_data:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")

    with open(test_path, "w", encoding="utf-8") as f:
        for ex in test_data:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")

    print(f"[+] Train dataset: {len(train_data)} mẫu ({train_path})")
    print(f"[+] Test dataset:  {len(test_data)} mẫu ({test_path})")

    # Đóng gói zip toàn bộ thư mục layoutlmv3_data
    print(f"[*] Đang nén toàn bộ thành tệp Kaggle Dataset: {OUTPUT_ZIP}...")
    with zipfile.ZipFile(OUTPUT_ZIP, "w", zipfile.ZIP_DEFLATED) as zipf:
        for root, _, files in os.walk(DATA_DIR):
            for file in files:
                file_path = Path(root) / file
                arcname = file_path.relative_to(DATA_DIR.parent)
                zipf.write(file_path, arcname=arcname)

    zip_size_mb = os.path.getsize(OUTPUT_ZIP) / (1024 * 1024)
    print(f"[✓] Đóng gói thành công! Dung lượng tệp zip: {zip_size_mb:.2f} MB")
    print(f"[✓] Đường dẫn tệp sẵn sàng upload Kaggle: {OUTPUT_ZIP.resolve()}")

if __name__ == "__main__":
    main()
