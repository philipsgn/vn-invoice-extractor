"""Generate the offline, train-only Wave 2 Vietnamese invoice corpus.

Runtime dependencies: Pillow and NumPy, plus Playwright with local Chromium
for JPEG generation. --dry-run-smoke exercises the data and HTML without a
browser. --smoke N writes only when an explicit --output-dir is supplied.
An output directory must be new or empty. Reproducibility assumes the same
Python libraries, Chromium build, and installed fonts.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from html import escape
from io import BytesIO
import json
import os
from pathlib import Path
import random
import re
import sys
from tempfile import TemporaryDirectory
import unicodedata
from typing import TypedDict


for variable in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[variable] = "2"

import numpy as np
from PIL import Image, ImageChops, ImageFilter, ImageOps


CORPUS = Path(__file__).resolve().parents[1] / "data/research_corpus/multidomain_v2"
OUTPUT = CORPUS / "photoreal_v3"
MANIFEST = "photoreal_v3.jsonl"
AUDIT = "photoreal_v3_audit.json"
ORIGIN = "synthetic_vn_photoreal_v3"
B2B = "vn_synthetic_photoreal_b2b"
RETAIL = "vn_synthetic_photoreal_retail"
SCHEMA = ("id", "image_path", "doc_cohort", "source_family", "merchant_key", "sha256",
          "dhash64", "fields", "line_items", "label_origin", "split")
FIELD_KEYS = {"seller_name", "invoice_date", "invoice_number", "receipt_id", "total_amount"}
LINE_KEYS = {"description", "quantity", "unit_price", "discount", "total"}


class LineItem(TypedDict):
    description: str
    quantity: int | float
    unit_price: int
    discount: int
    total: int


@dataclass(frozen=True)
class Layout:
    name: str
    count: int
    catalog: str
    sellers: tuple[str, ...]

    @property
    def b2b(self) -> bool:
        return self.catalog == "wholesale"

    @property
    def cohort(self) -> str:
        return B2B if self.b2b else RETAIL


LAYOUTS = (
    Layout("misa_vat", 40, "wholesale", ("CÔNG TY TNHH VĂN PHÒNG PHẨM MÂY SỚM", "CÔNG TY CỔ PHẦN THIẾT BỊ TRE NGỌC")),
    Layout("viettel_sinvoice", 40, "wholesale", ("CÔNG TY TNHH THƯƠNG MẠI BẾN THƯ", "CÔNG TY TNHH PHÂN PHỐI VIỄN LÂM")),
    Layout("vnpt_vat", 40, "wholesale", ("CÔNG TY CỔ PHẦN GIẢI PHÁP HẢI LƯU", "CÔNG TY TNHH VẬT TƯ TÂN TRÚC")),
    Layout("bkav_vat", 40, "wholesale", ("CÔNG TY TNHH DỊCH VỤ THIÊN HÀNH", "CÔNG TY TNHH THƯƠNG MẠI TRÚC ĐĂNG")),
    Layout("fpt_sales_einvoice", 40, "wholesale", ("HỘ KINH DOANH GIẤY IN HỒNG THẢO", "HỘ KINH DOANH TẠP HÓA THẢO LƯU")),
    Layout("winmart_style", 28, "grocery", ("SIÊU THỊ XANH SAO MAI", "SIÊU THỊ MỘC MIÊN MART")),
    Layout("bachhoaxanh_style", 28, "produce", ("BÁCH HÓA VƯỜN SỚM", "THỰC PHẨM XANH BẾN MỘC")),
    Layout("coopmart_style", 28, "grocery", ("SIÊU THỊ AN DIỆP", "SIÊU THỊ TRÚC LAM GIANG")),
    Layout("circlek_style", 28, "convenience", ("CỬA HÀNG GÓC PHỐ 24H", "TIỆM TIỆN LỢI SAO ĐÊM")),
    Layout("gs25_style", 28, "convenience", ("MINI MART LỘC VŨ", "CỬA HÀNG TIỆN LỢI MÂY BẠC")),
    Layout("highlands_style", 26, "cafe", ("CÀ PHÊ ĐỒI MƠ", "CÀ PHÊ ĐÁ HỔ PHÁCH")),
    Layout("phuclong_style", 26, "tea", ("TRÀ MỘC LƯU", "TRÀ & CÀ PHÊ HIÊN NGỌC")),
    Layout("compact_cafe_style", 26, "cafe", ("CÀPHÊ NẮNG HIÊN", "CÀ PHÊ NẮNGHIÊN", "CÀ PHÊ NẮNG HIÊN")),
    Layout("pos_eatery_style", 26, "eatery", ("BẾP GẠCH SON", "QUÁN CƠM BẾN NẮNG")),
    Layout("pharmacity_style", 26, "pharmacy", ("NHÀ THUỐC AN MỘC PHARMA", "NHÀ THUỐC BẢO DIỆP")),
    Layout("longchau_style", 26, "pharmacy", ("NHÀ THUỐC LAM ANH", "DƯỢC PHẨM NGỌC DIÊN")),
    Layout("bookstore_style", 26, "books", ("NHÀ SÁCH BÚT LÁ", "NHÀ SÁCH MÂY GIẤY")),
    Layout("fuel_receipt_style", 26, "fuel", ("CỬA HÀNG XĂNG DẦU SUỐI HẠ", "TRẠM NHIÊN LIỆU AN HÒA PHONG")),
    Layout("parking_pos_style", 26, "parking", ("BÃI XE HIÊN NAM", "BÃI GIỮ XE SÂN GẠCH")),
    Layout("clinic_bill_style", 26, "clinic", ("PHÒNG KHÁM ĐA KHOA HÒA DIỆP", "NHA KHOA TRÚC MÂY")),
)

# Descriptions, units, and prices are shared only where the product mix fits.
CATALOGS = {
    "wholesale": (("Giấy in A4 định lượng 80 gsm", "Ram", 72000), ("Bìa còng A4 7 cm", "Cái", 58000),
                  ("Mực in laser đen 85A", "Hộp", 395000), ("Bút bi xanh 0,5 mm", "Hộp", 92000),
                  ("Nhãn in mã vạch 35 × 22 mm", "Cuộn", 87000), ("Kẹp hồ sơ 32 mm", "Hộp", 36000),
                  ("Màng bọc đóng gói 50 cm", "Cuộn", 112000), ("Bàn phím USB có dây", "Cái", 285000),
                  ("Giấy ghi chú 76 × 76 mm", "Tập", 18000)),
    "grocery": (("Sữa tươi ít đường 180 ml", "Hộp", 8500), ("Gạo thơm túi 5 kg", "Túi", 149000),
                ("Dầu đậu nành 1 lít", "Chai", 46000), ("Trứng gà tươi", "Vỉ", 32000),
                ("Bánh quy bơ 150 g", "Gói", 27000), ("Nước mắm nhĩ 500 ml", "Chai", 43000),
                ("Giấy vệ sinh cuộn lớn", "Lốc", 38500), ("Mì gạo sợi nhỏ", "Gói", 18500),
                ("Nước rửa chén chanh", "Túi", 34000), ("Sữa chua có đường", "Lốc", 24500),
                ("Bánh mì nguyên cám", "Túi", 29000), ("Bột giặt hương sả", "Túi", 68000)),
    "produce": (("Cà chua bi", "kg", 49000), ("Cam sành", "kg", 32000), ("Cải thìa", "kg", 28000),
                ("Đậu que Đà Lạt", "kg", 41000), ("Khoai lang mật", "kg", 29500), ("Dưa leo", "kg", 24500),
                ("Ức gà phi lê", "kg", 89000), ("Đậu hũ non", "Hộp", 11000), ("Bún tươi", "Gói", 13500)),
    "convenience": (("Cơm nắm cá ngừ", "Cái", 24000), ("Nước khoáng 500 ml", "Chai", 8500),
                    ("Trà đào đóng chai", "Chai", 17000), ("Bánh mì xúc xích", "Cái", 28000),
                    ("Mì ly vị bò", "Ly", 19500), ("Kem vani ốc quế", "Cây", 16000),
                    ("Sữa chua uống dâu", "Chai", 12500), ("Khoai tây lát rong biển", "Gói", 22000)),
    "cafe": (("Cà phê sữa đá", "Ly", 35000), ("Bạc xỉu", "Ly", 39000), ("Americano đá", "Ly", 45000),
             ("Cà phê muối", "Ly", 47000), ("Latte nóng", "Ly", 49000), ("Bánh chuối", "Miếng", 28000),
             ("Croissant bơ", "Cái", 32000)),
    "tea": (("Trà ô long sen", "Ly", 49000), ("Trà đào cam sả", "Ly", 45000),
            ("Hồng trà sữa", "Ly", 52000), ("Lục trà nhài", "Ly", 39000), ("Trà vải", "Ly", 48000),
            ("Thạch lá dứa", "Phần", 8000), ("Bánh bông lan", "Miếng", 32000)),
    "eatery": (("Cơm sườn nướng", "Phần", 59000), ("Bún bò tô nhỏ", "Tô", 55000),
               ("Gỏi cuốn tôm", "Cuốn", 15000), ("Canh chua cá", "Tô", 78000),
               ("Rau luộc kho quẹt", "Đĩa", 47000), ("Trứng ốp la", "Phần", 12000),
               ("Trà đá", "Ly", 5000)),
    "pharmacy": (("Vitamin C 500 mg", "Hộp", 67000), ("Viên ngậm thảo mộc", "Vỉ", 17000),
                 ("Kẽm 10 mg", "Viên", 2500), ("Dung dịch muối 0,9%", "Chai", 12000),
                 ("Khẩu trang y tế", "Hộp", 49000), ("Băng gạc vô trùng", "Gói", 11500),
                 ("Viên sủi vitamin tổng hợp", "Ống", 58000), ("Que thử đường huyết", "Hộp", 235000)),
    "books": (("Sổ lò xo gáy kép A5", "Cuốn", 42000), ("Vở ô ly 96 trang", "Cuốn", 12500),
              ("Tập đọc Cánh diều mùa hạ", "Cuốn", 68000), ("Bút chì gỗ 2B", "Cây", 6500),
              ("Từ điển tiếng Việt bỏ túi", "Cuốn", 97000), ("Bộ màu nước 12 ô", "Bộ", 83000),
              ("Bìa nhựa nút A4", "Cái", 5500), ("Thước nhựa 20 cm", "Cái", 7000)),
    "fuel": (("Xăng RON 95-III", "lít", 22400), ("Xăng E5 RON 92-II", "lít", 21200),
             ("Dầu DO 0,05S", "lít", 19600)),
    "parking": (("Phí gửi xe máy theo lượt", "Lượt", 5000), ("Phí giữ ô tô theo lượt", "Lượt", 25000)),
    "clinic": (("Khám tổng quát", "Lần", 160000), ("Tư vấn răng miệng", "Lần", 130000),
               ("Chụp phim quanh chóp", "Phim", 120000), ("Đo huyết áp và mạch", "Lần", 35000),
               ("Lấy cao răng", "Lần", 240000), ("Thử đường huyết nhanh", "Lần", 60000)),
}


@dataclass(frozen=True)
class Sale:
    index: int
    layout: Layout
    seller: str
    when: datetime
    invoice_number: str
    receipt_id: str | None
    date_format: int
    money_format: int
    address: str
    lines: list[LineItem]
    units: list[str]
    vat_rate: int
    subtotal: int
    vat_amount: int
    total: int
    detail_seed: int

    @property
    def image_id(self) -> str:
        return f"syn_v3_{self.index:05d}"

    @property
    def merchant_key(self) -> str:
        return "syn_v3:" + normalized_name(self.seller)

    def money(self, amount: int) -> str:
        if self.money_format == 3:
            return str(amount)
        grouped = f"{amount:,}"
        if self.money_format != 1:
            grouped = grouped.replace(",", ".")
        return grouped + (" đ" if self.money_format == 2 else "")

    def display_date(self) -> str:
        if self.date_format == 3:
            return self.when.strftime("Ngày %d tháng %m năm %Y")
        separator = ("/", "-", ".")[self.date_format]
        return self.when.strftime(f"%d{separator}%m{separator}%Y")

    def fields(self) -> dict:
        return {"seller_name": self.seller, "invoice_date": self.when.date().isoformat(),
                "invoice_number": self.invoice_number, "receipt_id": self.receipt_id,
                "total_amount": self.total}


def normalized_name(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold().replace("đ", "d"))
    return "".join(char for char in folded if char.isalnum())


def merchant_forms(value: str) -> set[str]:
    # Corpus keys may prefix the identity with a source-family namespace.
    return {normalized_name(part) for part in (value, value.rsplit(":", 1)[-1])} - {""}


@dataclass(frozen=True)
class Holdouts:
    sha: set[str]
    dhash: set[int]
    merchants: set[str]

    def near_image(self, dhash: str) -> bool:
        candidate = int(dhash, 16)
        return any((candidate ^ other).bit_count() <= 4 for other in self.dhash)


def load_holdouts(corpus: Path) -> Holdouts:
    holdouts = Holdouts(set(), set(), set())
    for name in ("val.jsonl", "sealed_test_v2.jsonl"):
        rows = 0
        with (corpus / name).open(encoding="utf-8-sig") as stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    exact, perceptual = row["sha256"], row["dhash64"]
                    if not re.fullmatch(r"[0-9a-fA-F]{64}", exact) or not re.fullmatch(r"[0-9a-fA-F]{16}", perceptual):
                        raise ValueError("invalid SHA-256 or dHash64")
                    holdouts.sha.add(exact.lower())
                    holdouts.dhash.add(int(perceptual, 16))
                    for identity in (row.get("merchant_key"), row.get("seller_name"),
                                     (row.get("fields") or {}).get("seller_name")):
                        if identity is not None:
                            holdouts.merchants.update(merchant_forms(identity))
                except (KeyError, AttributeError, TypeError, ValueError) as exc:
                    raise ValueError(f"{name}:{line_number}: invalid holdout row ({exc})") from exc
                rows += 1
        if not rows:
            raise ValueError(f"Empty leakage reference: {name}")
    return holdouts


def select_seller(layout: Layout, occurrence: int, holdouts: Holdouts) -> str:
    base = layout.sellers[occurrence % len(layout.sellers)]
    for variant in range(100):
        name = base if variant == 0 else f"{base} CHI NHÁNH {variant:02d}"
        identities = merchant_forms(name) | merchant_forms("syn_v3:" + normalized_name(name))
        if identities.isdisjoint(holdouts.merchants):
            return name
    raise ValueError(f"Could not assign a holdout-safe merchant for {layout.name}")


def schedule(count: int):
    # Cover both cohorts in the first two smoke rows, then cover every layout
    # before taking a second sample of any layout.
    order = (LAYOUTS[0], LAYOUTS[5], *LAYOUTS[1:5], *LAYOUTS[6:])
    emitted = 0
    for occurrence in range(max(layout.count for layout in order)):
        for layout in order:
            if occurrence < layout.count:
                yield layout, occurrence
                emitted += 1
                if emitted == count:
                    return


def make_sale(index: int, layout: Layout, occurrence: int, seed: int, holdouts: Holdouts) -> Sale:
    rng = random.Random(f"sale:{seed}:{index}")
    layout_index = LAYOUTS.index(layout)
    seller = select_seller(layout, occurrence, holdouts)
    first_day = datetime(2023, 1, 1)
    last_day = datetime(2026, 7, 1) if layout.b2b else datetime(2027, 1, 1)
    when = first_day + timedelta(days=rng.randrange((last_day - first_day).days), hours=rng.randrange(7, 22),
                                            minutes=rng.randrange(60), seconds=rng.randrange(60))
    code = f"{index:05d}"
    receipt_id = None
    if layout.b2b:
        invoice = f"{rng.randrange(1, 9)}0{code}"
    else:
        if (occurrence + layout_index % 2) % 4 == 0:
            receipt_id = f"GD{rng.randrange(10, 99)}{code}"
        if layout.name == "circlek_style":
            prefix = ("H: ", "#")[occurrence % 2]
            invoice = prefix + f"{rng.randrange(100, 999)}{code}"
        else:
            prefix = {"fuel": "XD", "parking": "VX", "clinic": "PK"}.get(layout.catalog, "HD")
            invoice = f"{prefix}{when:%y%m}-{code}"
    address = rng.choice(("Đường Hoa Sứ, TP. Hồ Chí Minh", "Đường Hoàng Văn Thụ, Đà Nẵng",
                          "Đường Nguyễn Du, Hà Nội", "Đường Trần Bình Trọng, Cần Thơ"))
    address = f"{rng.randrange(8, 196)} {address}"
    catalog = CATALOGS[layout.catalog]
    limits = {"wholesale": (3, 8), "grocery": (5, 10), "produce": (4, 8), "fuel": (1, 1),
              "parking": (1, 1), "clinic": (2, 4)}
    limits_for_layout = (1, 3) if layout.name == "compact_cafe_style" else limits.get(layout.catalog, (2, 5))
    products = rng.sample(catalog, rng.randint(*limits_for_layout))
    lines: list[LineItem] = []
    units = []
    for line_index, (product, unit, price) in enumerate(products):
        if unit == "kg":
            hundredths = rng.choice((25, 50, 75, 125, 150, 175, 225, 250))
        elif unit == "lít":
            hundredths = rng.choice((250, 375, 475, 625, 775, 1125, 1250, 1875, 2375))
        elif layout.b2b:
            hundredths = 100 * rng.randint(2, 55)
            price += rng.randrange(-3, 5) * 1000
        elif layout.catalog in {"clinic", "parking"}:
            hundredths = 100
        else:
            hundredths = 100 * rng.choice((1, 1, 1, 2, 2, 3))
        if unit == "Ly" and layout.catalog in {"cafe", "tea"} and layout.name != "compact_cafe_style":
            size = rng.choice(("S", "M", "L"))
            product += f" ({size})"
            price += {"S": 0, "M": 5000, "L": 10000}[size]
        gross, remainder = divmod(hundredths * price, 100)
        if remainder:
            raise ValueError(f"Non-integral amount for {product}")
        promotion = layout.catalog in {"wholesale", "grocery", "produce", "books", "convenience"}
        featured = layout.catalog in {"produce", "books"} and line_index == 0
        discount = rng.choice((1000, 2000, 3000)) if promotion and (featured or rng.random() < 0.22) else 0
        # Fractional samples use quarter units so JSON float consumers also
        # get an exact product without a decimal rounding convention.
        quantity = hundredths // 100 if hundredths % 100 == 0 else hundredths / 100
        lines.append({"description": product, "quantity": quantity, "unit_price": price,
                      "discount": discount, "total": gross - discount})
        units.append(unit)
    vat_rate = (5, 8, 10)[occurrence % 3] if layout.b2b and layout.name != "fpt_sales_einvoice" else 0
    subtotal = sum(item["total"] for item in lines)
    vat_amount, remainder = divmod(subtotal * vat_rate, 100)
    if remainder:
        raise ValueError(f"Non-integral VAT for {invoice}")
    return Sale(index, layout, seller, when, invoice, receipt_id, (occurrence + layout_index) % 4,
                (3 * occurrence + layout_index // 2) % 4, address, lines, units, vat_rate,
                subtotal, vat_amount, subtotal + vat_amount, rng.getrandbits(64))


CSS = """
* { box-sizing:border-box } html, body { padding:0; margin:0; background:transparent }
article { display:flow-root; background:#fffcf4; color:#222; overflow-wrap:break-word; font-variant-numeric:tabular-nums }
h1,h2,p { margin:0 } table { border-collapse:collapse; width:100% } .num { text-align:right; white-space:nowrap }
svg { display:block; flex:none } .muted { color:#54545a } .center { text-align:center }
.b2b { width:968px; padding:21px; background:#fff; font:15px/1.42 Arial,'Segoe UI',sans-serif; --accent:#163858 }
.frame { padding:26px; border:1px solid var(--accent) }
.business-head { display:flex; align-items:flex-start; justify-content:space-between; gap:24px }
.caption { font-size:13px; color:var(--accent); letter-spacing:.04em }
.b2b h1 { color:var(--accent); font-size:32px; line-height:1.16; margin:6px 0 }
.doc-meta { text-align:right; white-space:nowrap; line-height:1.65 }
.doc-meta strong { color:var(--accent); font-size:21px }
.parties { display:grid; grid-template-columns:1fr 1fr; gap:18px; margin:23px 0 18px }
.party { padding:11px 13px; background:#f4f6f8; min-width:0 }
.party h2 { font-size:15px; margin:3px 0 }
.mst { display:inline-flex; align-items:center; gap:2px; font-weight:bold; letter-spacing:.07em }
.goods th,.goods td { padding:8px 7px; border:1px solid #b8c2ce }
.goods th { background:#edf2f7; color:var(--accent); font-size:14px }
.goods th:nth-child(2) { width:35% } .goods td:nth-child(2) { text-align:left }
.totals { width:auto; min-width:325px; margin:14px 0 10px auto }
.totals th,.totals td { padding:4px 8px; border-bottom:1px solid #ccd3d9 }
.totals th { text-align:left; font-weight:normal }
.totals .grand { font-size:20px; color:var(--accent); font-weight:bold }
.words { padding:9px 0; border-block:1px solid #d0d6db }
.business-foot { margin-top:16px; display:flex; justify-content:space-between; align-items:center; gap:14px }
.signature { color:#a32127; border:1px solid #a32127; padding:8px 11px; font-size:13px; max-width:420px }
.misa_vat { --accent:#174e92 } .misa_vat .frame { border:3px solid var(--accent) }
.misa_vat .business-head { border-bottom:2px solid #5590ca; padding-bottom:12px }
.misa_vat .signature b { display:block } .misa_vat .business-foot { align-items:flex-end }
.viettel_sinvoice { --accent:#00625d } .viettel_sinvoice .frame { padding-top:18px }
.viettel_sinvoice .business-head { background:#08726c; color:white; padding:13px 17px }
.viettel_sinvoice h1,.viettel_sinvoice .business-head .caption,.viettel_sinvoice .doc-meta strong { color:white }
.viettel_sinvoice .goods th,.viettel_sinvoice .goods td { border-style:dotted; border-color:#6b8c88 }
.viettel_sinvoice .party { background:#edf8f3 }
.vnpt_vat { --accent:#162949; font:17px/1.36 'Times New Roman',serif }
.vnpt_vat .frame { border:5px double var(--accent); padding:24px 27px }
.vnpt_vat .business-head { display:block; text-align:center }
.vnpt_vat .doc-meta { text-align:center } .vnpt_vat .doc-meta p { display:inline; margin:0 10px }
.vnpt_vat .parties { display:block; margin:12px 0 } .vnpt_vat .party { background:transparent; border-bottom:1px solid #8e9aad; padding:7px 0 }
.vnpt_vat .party h2 { display:inline; font-size:17px } .vnpt_vat .mst span { border:1px solid #68809e; padding:0 3px }
.vnpt_vat .goods th { background:#e8ebf0 } .vnpt_vat .words { font-style:italic }
.bkav_vat { --accent:#33445a; font-family:'Segoe UI',Arial,sans-serif }
.bkav_vat .frame { border:0; border-top:9px solid #c75815; padding:23px 21px }
.bkav_vat .caption { color:#9a431a } .bkav_vat .goods th,.bkav_vat .goods td { border-width:0 0 1px }
.bkav_vat .goods th { background:#edf0f3 } .bkav_vat .party { border-left:3px solid #c75815 }
.bkav_vat .totals { background:#f9f2eb } .bkav_vat .words { border-top:0 }
.fpt_sales_einvoice { --accent:#0b6144 } .fpt_sales_einvoice .frame { border:2px solid #277d61 }
.fpt_sales_einvoice .business-head { display:block; border-bottom:3px solid #277d61; padding-bottom:10px }
.fpt_sales_einvoice .doc-meta { display:flex; gap:29px; text-align:left }
.fpt_sales_einvoice .party,.fpt_sales_einvoice .goods th { background:#e7f4eb }
.fpt_sales_einvoice .totals { width:100%; background:#e7f4eb }
.retail { --ink:#252324; --accent:var(--ink); width:410px; padding:19px 19px 23px; color:var(--ink);
          font:17px/1.31 Consolas,'Courier New',monospace }
.retail h1 { font-size:23px; line-height:1.13; margin:0 0 6px; color:var(--accent) }
.retail h2 { font-size:19px; line-height:1.18; margin:10px 0 4px }
.top { text-align:center; margin-bottom:9px } .address,.fine,.subline { font-size:14px }
.retail-meta { padding:7px 0; border-block:1px dashed #666 }
.retail-meta p { margin:2px 0 } .meta-row { display:flex; flex-wrap:wrap; gap:3px 12px; justify-content:space-between }
.sales th { text-align:left; font-size:14px; border-bottom:1px dashed #666; padding:5px 0 }
.sales th.num { text-align:right } .sales td { padding:4px 0; vertical-align:top }
.sales td:first-child { padding-right:9px } .sales .subline td { padding-top:0; padding-bottom:5px }
.sales .item-extra { color:#494545 }
.retail-totals { margin-top:6px; padding:6px 0; border-top:1px dashed #666 }
.retail-totals .total { font-weight:bold; font-size:22px }
.end { padding-top:6px; text-align:center } .end svg { margin:7px auto 1px }
.winmart_style { width:388px; font-size:16px } .winmart_style .top { padding-top:5px }
.winmart_style .sales .item-extra { padding-left:8px }
.bachhoaxanh_style { --accent:#235736; --ink:#253c27; width:415px }
.bachhoaxanh_style .top { border:2px solid #235736; padding:10px 6px }
.bachhoaxanh_style .sales th { color:#235736 } .bachhoaxanh_style .retail-totals { border-top:2px solid #235736 }
.coopmart_style { width:440px; padding-inline:16px; font:15px/1.22 'Courier New',monospace }
.coopmart_style .sales td { padding-top:3px; padding-bottom:3px } .coopmart_style .top { text-align:left }
.coopmart_style .top h2 { text-align:center; margin-top:12px }
.circlek_style { width:363px; padding-inline:16px; font-family:Arial,'Segoe UI',sans-serif }
.circlek_style .top { text-align:left; border-left:5px solid #84332b; padding-left:9px }
.circlek_style .total { background:#2b2626; color:#fff; padding:6px }
.gs25_style { --accent:#11596d; width:410px; font-family:'Segoe UI',Arial,sans-serif }
.gs25_style .top { text-align:left; border-top:4px solid #11596d; padding:8px 0 1px }
.gs25_style .total { border-block:1px solid #206477; margin-block:4px; padding-block:4px }
.highlands_style { --accent:#713927; width:409px; background:#fff7ea }
.highlands_style .top h1 { font:700 29px/1.08 'Times New Roman','Segoe UI',serif }
.highlands_style .top h2 { border-top:2px solid #99644b; padding-top:7px }
.phuclong_style { --accent:#275748; width:396px; font-family:Tahoma,Arial,sans-serif }
.phuclong_style .top { border-bottom:3px double #527269; padding-bottom:7px }
.phuclong_style .retail-meta { border-top:0; padding-top:0 }
.compact_cafe_style { width:325px; padding:14px; font:15px/1.24 Consolas,monospace }
.compact_cafe_style h1 { font-size:20px } .compact_cafe_style h2 { font-size:16px; margin-top:5px }
.compact_cafe_style .retail-meta { border-block-style:dotted } .compact_cafe_style .total { font-size:18px }
.pos_eatery_style { width:453px; font-family:Arial,'Segoe UI',sans-serif }
.pos_eatery_style .top { text-align:left } .pos_eatery_style .retail-meta { border:1px solid #5a5a5a; padding:5px 8px }
.pos_eatery_style .total { padding:6px 0; border-bottom:3px double #555 }
.pharmacity_style { --accent:#245764; width:432px; font:16px/1.32 Tahoma,Arial,sans-serif }
.pharmacity_style .top { text-align:left } .pharmacity_style .top h2 { background:#e8f1f0; padding:6px }
.pharmacity_style .sales { border-bottom:1px solid #53696b }
.longchau_style { --accent:#164876; width:456px; font:17px/1.3 'Segoe UI',Arial,sans-serif }
.longchau_style .top h1 { background:#164876; color:white; padding:9px 5px }
.longchau_style .sales th { background:#edf3f9 } .longchau_style .retail-meta { border-top:0 }
.bookstore_style { width:442px; font-family:'Courier New',monospace }
.bookstore_style .top { border:3px double #403a48; padding:6px }
.bookstore_style .sales .item-extra { font-style:italic }
.fuel_receipt_style { width:394px; font-family:Consolas,monospace }
.fuel_receipt_style .top h2 { letter-spacing:.06em } .fuel_receipt_style .retail-meta { border-block:2px solid #404040 }
.fuel_receipt_style .sales th { border:0 } .fuel_receipt_style .total { border:1px solid #444; padding:5px }
.parking_pos_style { width:322px; padding:17px 14px; font:16px/1.25 'Courier New',monospace }
.parking_pos_style h1 { font-size:20px } .parking_pos_style .end { border-top:1px dashed #777 }
.parking_pos_style .retail-meta strong { font-size:18px }
.clinic_bill_style { --accent:#233f62; width:538px; font:18px/1.3 'Times New Roman',serif }
.clinic_bill_style .top { border:3px double #46617c; padding:10px }
.clinic_bill_style .retail-meta { border:0 } .clinic_bill_style .sales th { border:1px solid #697888; padding:4px }
.clinic_bill_style .sales td { border-bottom:1px solid #acb3bc }
.clinic_bill_style .retail-totals { background:#edf1f4; padding:8px }
"""

# Fixed, scannable QR pointing at a reserved .invalid domain. Render the module
# matrix directly as SVG and retain its four-module quiet zone.
QR_ROWS = (
    "1fda17f 1047441 1754d5d 175bd5d 1759f5d 1048c41 1fd557f 000b100 1e5259d "
    "14ba5a2 0b53490 0eb0a4c 0ad9cf7 0e95ef1 0be0c16 17023f1 18db9ff 0017b15 "
    "1fc9557 1045313 17421fb 175e8df 175bad6 1058a14 1fdbcbf"
).split()
QR_PATH = "".join(f"M{x + 4} {y + 4}h1v1h-1z" for y, row in enumerate(QR_ROWS)
                  for x in range(25) if int(row, 16) & (1 << (24 - x)))
QR = ('<svg width="76" height="76" viewBox="0 0 33 33" shape-rendering="crispEdges" aria-hidden="true">'
      f'<path fill="#fff" d="M0 0h33v33H0z"/><path fill="#202020" d="{QR_PATH}"/></svg>')
STAMP = ('<svg width="94" height="67" viewBox="0 0 94 67" aria-label="Dấu GTGT mẫu">'
         '<g fill="none" stroke="#a32127" transform="rotate(-8 47 33)">'
         '<ellipse cx="47" cy="33" rx="43" ry="25"/><ellipse cx="47" cy="33" rx="39" ry="21"/>'
         '<text x="47" y="30" fill="#a32127" text-anchor="middle" font-size="13">GTGT</text>'
         '<text x="47" y="44" fill="#a32127" text-anchor="middle" font-size="10">BẢN MẪU</text></g></svg>')
CODE39 = dict(zip("0123456789*", ("nnnwwnwnn", "wnnwnnnnw", "nnwwnnnnw", "wnwwnnnnn",
                                 "nnnwwnnnw", "wnnwwnnnn", "nnwwwnnnn", "nnnwnnwnw",
                                 "wnnwnnwnn", "nnwwnnwnn", "nwnnwnwnn")))


def barcode(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    bars = []
    x = 10
    for symbol in f"*{digits}*":
        for position, element in enumerate(CODE39[symbol]):
            width = 3 if element == "w" else 1
            if position % 2 == 0:
                bars.append(f'<rect x="{x}" width="{width}" height="31"/>')
            x += width
        x += 1
    return (f'<svg width="{x + 9}" height="31" viewBox="0 0 {x + 9} 31" aria-hidden="true" '
            f'shape-rendering="crispEdges">{"".join(bars)}</svg>')


def amount_in_words(amount: int) -> str:
    digits = ("không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín")
    parts = []
    for scale in ("", "nghìn", "triệu", "tỷ"):
        amount, group = divmod(amount, 1000)
        if group:
            hundreds, remainder = divmod(group, 100)
            tens, ones = divmod(remainder, 10)
            triplet = []
            if hundreds or amount:
                triplet.extend((digits[hundreds], "trăm"))
            if tens > 1:
                triplet.extend((digits[tens], "mươi"))
            elif tens == 1:
                triplet.append("mười")
            elif ones and triplet:
                triplet.append("lẻ")
            if ones:
                unit = {1: "mốt", 5: "lăm"}.get(ones, digits[ones]) if tens > 1 else digits[ones]
                triplet.append("lăm" if tens == 1 and ones == 5 else unit)
            if scale:
                triplet.append(scale)
            parts.insert(0, " ".join(triplet))
    return (" ".join(parts) or "không").capitalize() + " đồng chẵn"


def quantity_text(value: int | float, sale: Sale) -> str:
    text = str(value)
    return text if sale.money_format == 1 else text.replace(".", ",")


def b2b_html(sale: Sale, rng: random.Random) -> str:
    layout = sale.layout.name
    sales_invoice = layout == "fpt_sales_einvoice"
    title = "HÓA ĐƠN BÁN HÀNG" if sales_invoice else "HÓA ĐƠN GIÁ TRỊ GIA TĂNG"
    symbol = f"{2 if sales_invoice else 1}C{sale.when:%y}T{rng.choice(('MA', 'TB', 'SV', 'HD'))}"
    buyer = rng.choice(("CÔNG TY TNHH NỘI THẤT MÂY NGÂN", "CÔNG TY TNHH IN ẤN HẢI TRÚC",
                        "CÔNG TY CỔ PHẦN VẬN TẢI DIỆP GIANG"))
    seller_tax = f"{rng.choice(('01', '03', '04'))}{rng.randrange(10000000, 99999999):08d}"
    buyer_tax = f"{rng.choice(('01', '03', '04'))}{rng.randrange(10000000, 99999999):08d}"
    if sale.index % 2 == 0:
        seller_tax += f"-{rng.randrange(1, 80):03d}"
    else:
        buyer_tax += f"-{rng.randrange(1, 80):03d}"

    def tax_markup(value: str) -> str:
        if layout == "vnpt_vat":
            return ''.join(f"<span>{char}</span>" if char.isdigit() else char for char in value)
        return value

    def party(label: str, name: str, tax: str, address: str) -> str:
        return (f'<section class="party"><b class="caption">{label}</b> <h2>{escape(name)}</h2>'
                f'<p>MST: <span class="mst">{tax_markup(tax)}</span></p><p>Địa chỉ: {escape(address)}</p></section>')

    rows = []
    for index, (item, unit) in enumerate(zip(sale.lines, sale.units), 1):
        rows.append(f'<tr><td class="center">{index}</td><td>{escape(item["description"])}</td>'
                    f'<td class="center">{unit}</td><td class="num">{quantity_text(item["quantity"], sale)}</td>'
                    f'<td class="num">{sale.money(item["unit_price"])}</td><td class="num">{sale.money(item["discount"])}</td>'
                    f'<td class="num">{sale.money(item["total"])}</td></tr>')
    lookup = f"{rng.randrange(1000, 9999)}VN{sale.index:05d}"
    signature = '<div class="signature"><b>✓ ĐÃ KÝ ĐIỆN TỬ</b><p>Chữ ký số minh họa của người bán</p></div>'
    footer = {
        "misa_vat": f"{QR}{signature}",
        "viettel_sinvoice": f"<p>Tra cứu: tracuu.example.invalid<br>Mã tra cứu: <b>{lookup}</b></p>{STAMP}",
        "vnpt_vat": "<p>Người mua hàng<br>(Ký, ghi rõ họ tên)</p><p>Người bán hàng<br>(Ký điện tử)</p>",
        "bkav_vat": f"<p>Mã kiểm tra: <b>{lookup}</b><br>Đơn vị tiền tệ: VND</p>{signature}",
        "fpt_sales_einvoice": "<p>Đã nhận đủ tiền hàng</p><p>Đại diện bên bán<br>(Ký, ghi rõ họ tên)</p>",
    }[layout]
    return f"""
    <div class="frame"><header class="business-head"><div>
      <p class="caption">MẪU HÓA ĐƠN ĐIỆN TỬ · TT78/2021/TT-BTC</p>
      <h1>{title}</h1><p class="invoice-date">{sale.display_date()}</p></div>
      <div class="doc-meta"><p>Ký hiệu: <b>{symbol}</b></p>
        <p>Số hóa đơn: <strong>{escape(sale.invoice_number)}</strong></p></div>
    </header><div class="parties">
      {party('ĐƠN VỊ BÁN HÀNG', sale.seller, seller_tax, sale.address)}
      {party('ĐƠN VỊ MUA HÀNG', buyer, buyer_tax, '18 Đường Bình An, TP. Hồ Chí Minh')}
    </div><p>Hình thức thanh toán: Chuyển khoản &nbsp; · &nbsp; Đơn vị tiền tệ: VND</p>
    <table class="goods"><thead><tr><th>STT</th><th>Tên hàng hóa, dịch vụ</th><th>ĐVT</th>
      <th class="num">SL</th><th class="num">Đơn giá</th><th class="num">Chiết khấu</th>
      <th class="num">Thành tiền</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
    <table class="totals"><tbody>
      <tr><th>Cộng tiền hàng</th><td class="num" data-amount="subtotal">{sale.money(sale.subtotal)}</td></tr>
      <tr><th>Thuế suất GTGT</th><td class="num" data-amount="rate">{sale.vat_rate}%</td></tr>
      <tr><th>Tiền thuế GTGT</th><td class="num" data-amount="vat">{sale.money(sale.vat_amount)}</td></tr>
      <tr><th>Tổng cộng thanh toán</th><td class="num grand" data-amount="total">{sale.money(sale.total)}</td></tr>
    </tbody></table><p class="words">Số tiền bằng chữ: <b>{amount_in_words(sale.total)}</b></p>
    <footer class="business-foot">{footer}</footer></div>"""


def retail_html(sale: Sale, rng: random.Random) -> str:
    layout = sale.layout.name
    register = rng.randrange(1, 9)
    operator = rng.choice(("Lan", "Thảo", "Minh", "Ngọc", "Duyên"))
    payment = rng.choice(("Tiền mặt", "MoMo", "VNPay"))
    branch = rng.randrange(1, 9)
    member = rng.randrange(100000, 999999)
    ticket = sale.index % 1000
    title, details, footer = {
        "winmart_style": ("HÓA ĐƠN THANH TOÁN", f"Quầy {register:02d} · NV {operator}",
                          f"Thẻ thành viên: {member}<br>Điểm tích lũy: {rng.randrange(1, 75)}"),
        "bachhoaxanh_style": ("PHIẾU TÍNH TIỀN", f"Cửa hàng {branch:02d} · Thu ngân: {operator}",
                             "Khuyến mãi đã trừ vào thành tiền"),
        "coopmart_style": ("HÓA ĐƠN BÁN LẺ", f"POS: POS{register:02d} · Thu ngân: TN{register:03d} {operator}",
                          f"Thẻ khách hàng: {member}"),
        "circlek_style": ("HÓA ĐƠN BÁN HÀNG", f"Ca {register % 3 + 1} · Máy {register:02d}", "Quét mã để tra cứu"),
        "gs25_style": ("BIÊN LAI THANH TOÁN", f"Cửa hàng {branch:02d} · POS {register:02d}",
                       "Giá bán đã bao gồm thuế GTGT"),
        "highlands_style": ("PHIẾU THANH TOÁN", f"Đơn hàng: {ticket:03d} · Nhân viên: {operator}",
                            "Vui lòng nhận đồ uống tại quầy"),
        "phuclong_style": ("PHIẾU TÍNH TIỀN", f"Đơn {ticket:04d} · Quầy đồ uống", "Hotline mẫu: 0000 0812"),
        "compact_cafe_style": ("TÍNH TIỀN", f"Tại quầy · Đơn {ticket:03d}", "Cảm ơn quý khách!"),
        "pos_eatery_style": ("HÓA ĐƠN TÍNH TIỀN", f"Bàn 04 · Thu ngân: {operator}", "Giờ phục vụ: 07:00 – 22:00"),
        "pharmacity_style": ("PHIẾU BÁN THUỐC", f"Quầy {register:02d} · Dược sĩ: {operator}",
                             f"Tham chiếu đơn: RX-{sale.index:05d}"),
        "longchau_style": ("HÓA ĐƠN NHÀ THUỐC", f"Mã bệnh nhân: BN-{sale.index:05d} · Quầy {register:02d}",
                           "Giữ lại hóa đơn khi cần đối chiếu"),
        "bookstore_style": ("HÓA ĐƠN NHÀ SÁCH", f"Quầy sách {register:02d} · Thu ngân: {operator}", "Cảm ơn quý khách"),
        "fuel_receipt_style": ("PHIẾU BÁN XĂNG DẦU", f"Trụ bơm: {register:02d} · Vòi: {branch:02d}",
                               "Đơn giá theo lít"),
        "parking_pos_style": ("VÉ XE / BIÊN LAI", f"Vé: VX{sale.index:05d} · Biển số: 59X1-{member % 100000:05d}",
                              "Vui lòng giữ vé đến khi ra bãi"),
        "clinic_bill_style": ("PHIẾU THU DỊCH VỤ", f"Bác sĩ: BS. {operator} · Mã hồ sơ: HS{sale.index:05d}",
                              "Người thu tiền (ký, ghi rõ họ tên)"),
    }[layout]
    multiline = layout in {"winmart_style", "bachhoaxanh_style", "highlands_style", "pharmacity_style",
                           "bookstore_style", "fuel_receipt_style"}
    rows = []
    for index, (item, unit) in enumerate(zip(sale.lines, sale.units), 1):
        item_name = escape(item["description"])
        qty = quantity_text(item["quantity"], sale)
        price, total = sale.money(item["unit_price"]), sale.money(item["total"])
        discount = sale.money(item["discount"])
        detail = f"{qty} {unit} × {price}"
        item_code = f"{sale.index:05d}{index:02d}"
        if layout == "winmart_style":
            detail = f"{item_code} · {detail}"
        elif layout == "highlands_style" and unit == "Ly":
            detail += " · " + rng.choice(("Ít đá", "Ít ngọt", "Đá riêng"))
        elif layout == "pharmacity_style":
            detail += f" · Lô L{item_code}"
        elif layout == "bookstore_style":
            if item["description"].startswith(("Tập đọc", "Từ điển")):
                isbn = f"9786049{item_code[-5:]}"
                check = -sum(int(digit) * (1, 3)[pos % 2] for pos, digit in enumerate(isbn)) % 10
                detail = f"ISBN {isbn}{check}<br>{detail}"
            else:
                detail = f"SKU {item_code} · {detail}"
        show_details = multiline or (layout == "phuclong_style" and index % 2 == 0) or item["discount"] > 0
        if item["discount"] and show_details:
            detail += f" · KM −{discount}"
        if show_details:
            rows.append(f'<tr><td colspan="2">{item_name}</td><td class="num"><b>{total}</b></td></tr>'
                        f'<tr class="subline"><td colspan="3" class="item-extra">{detail}</td></tr>')
        else:
            unit_price = f"<br><span class='subline'>{price}/{unit}</span>"
            rows.append(f'<tr><td>{item_name}{unit_price}</td><td class="num">{qty}</td>'
                        f'<td class="num">{total}</td></tr>')
    secondary_id = f"<p>Mã giao dịch: <b>{sale.receipt_id}</b></p>" if sale.receipt_id else ""
    discounts = sum(item["discount"] for item in sale.lines)
    summary = ""
    if discounts:
        summary = (f'<p class="meta-row"><span>Tạm tính</span><span>{sale.money(sale.subtotal + discounts)}</span></p>'
                   f'<p class="meta-row"><span>Giảm giá</span><span>−{sale.money(discounts)}</span></p>')
    graphic = ""
    if layout in {"winmart_style", "coopmart_style"}:
        graphic = barcode(sale.invoice_number)
    elif layout == "circlek_style":
        graphic = QR
    return f"""
    <header class="top"><h1>{escape(sale.seller)}</h1><p class="address">{escape(sale.address)}</p><h2>{title}</h2></header>
    <div class="retail-meta"><p class="meta-row"><span class="invoice-date">{sale.display_date()}</span>
      <span>{sale.when:%H:%M:%S}</span></p><p>Số hóa đơn: <strong>{escape(sale.invoice_number)}</strong></p>
      {secondary_id}<p>{details}</p></div>
    <table class="sales"><thead><tr><th>{'Dịch vụ' if sale.layout.catalog in {'clinic', 'parking'} else 'Mặt hàng'}</th>
      <th class="num">{' ' if multiline else 'SL'}</th><th class="num">Thành tiền</th></tr></thead>
      <tbody>{''.join(rows)}</tbody></table>
    <div class="retail-totals">{summary}<p class="meta-row total"><span>TỔNG CỘNG</span>
      <span data-amount="total">{sale.money(sale.total)}</span></p>
      <p class="fine">Thanh toán: {payment}</p></div>
    <footer class="end fine">{graphic}{footer}</footer>"""


def document_html(sale: Sale) -> str:
    rng = random.Random(sale.detail_seed)
    body = b2b_html(sale, rng) if sale.layout.b2b else retail_html(sale, rng)
    kind = "b2b" if sale.layout.b2b else "retail"
    return ('<!doctype html><html lang="vi"><head><meta charset="utf-8">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
            f'<style>{CSS}</style></head><body><article class="{kind} {sale.layout.name}">{body}</article></body></html>')


def load_backgrounds(corpus: Path) -> list[Image.Image]:
    paths = sorted((corpus / "photoreal_backgrounds").glob("bg_*.jpg"))
    if [path.name for path in paths] != [f"bg_{index:02d}.jpg" for index in range(1, 9)]:
        raise ValueError("Expected background files bg_01.jpg through bg_08.jpg")
    backgrounds = []
    for path in paths:
        with Image.open(path) as image:
            if image.format != "JPEG" or image.size != (864, 1152):
                raise ValueError(f"Expected an 864×1152 JPEG background: {path}")
            backgrounds.append(ImageOps.exif_transpose(image).convert("RGB"))
    return backgrounds


def paper_finish(paper: Image.Image, rng: random.Random, retail: bool) -> Image.Image:
    # Lighting is low-frequency. Build a small mask and let Pillow apply it
    # without copying the full paper into several floating-point arrays.
    x = np.linspace(-1, 1, 64, dtype=np.float32)[None, :]
    y = np.linspace(-1, 1, 96, dtype=np.float32)[:, None]
    lighting = rng.uniform(0.95, 1.02) + x * rng.uniform(-0.07, 0.07) + y * rng.uniform(-0.07, 0.07)
    rgb = paper.convert("RGB")
    tint = (1.0, 1.0, 1.0)
    if retail:
        tint = (1.0, rng.uniform(0.97, 1.0), rng.uniform(0.93, 0.99))
        if rng.random() < 0.35:
            # Stronger fading in a broad, soft band, while retaining contrast.
            band = np.exp(-((x - rng.uniform(-0.8, 0.8)) / rng.uniform(0.2, 0.55)) ** 2)
            fade = rng.uniform(0.08, 0.15) + band * rng.uniform(0.025, 0.07)
            fade_mask = Image.fromarray((255 * fade).astype(np.uint8)).resize(paper.size, Image.Resampling.BILINEAR)
            rgb.paste((250, 250, 250), mask=fade_mask)
        if rng.random() < 0.66:
            fold = y + x * rng.uniform(-0.18, 0.18) - rng.uniform(-0.6, 0.6)
            lighting += (np.exp(-((fold - 0.016) / 0.016) ** 2) * 0.025
                         - np.exp(-((fold + 0.012) / 0.024) ** 2) * 0.04)
    ramp = np.clip(lighting[..., None] * np.array(tint) * 255, 0, 255).astype(np.uint8)
    light_mask = Image.fromarray(ramp).resize(paper.size, Image.Resampling.BILINEAR)
    finished = ImageChops.multiply(rgb, light_mask)
    finished.putalpha(paper.getchannel("A"))
    return finished


def warp_paper(paper: Image.Image, left: int, top: int, rng: random.Random) -> tuple[Image.Image, tuple[int, int]]:
    width, height = paper.size
    margin = 34
    # Solve the inverse mapping PIL expects, using a small ROI around the paper.
    source = ((0, 0), (width, 0), (width, height), (0, height))
    angle = rng.uniform(-0.033, 0.033)
    x_wobble, y_wobble = min(14, width * 0.024), min(12, height * 0.021)
    target = [(margin + x - angle * (y - height / 2) + rng.uniform(-x_wobble, x_wobble),
               margin + y + angle * (x - width / 2) + rng.uniform(-y_wobble, y_wobble)) for x, y in source]
    matrix, values = [], []
    for (u, v), (x, y) in zip(source, target):
        matrix.extend(((x, y, 1, 0, 0, 0, -u * x, -u * y), (0, 0, 0, x, y, 1, -v * x, -v * y)))
        values.extend((u, v))
    inverse = np.linalg.solve(matrix, values)
    warped = paper.transform((width + 2 * margin, height + 2 * margin), Image.Transform.PERSPECTIVE,
                             inverse, resample=Image.Resampling.BICUBIC)
    return warped, (left - margin, top - margin)


def camera_jpeg(paper: Image.Image, sale: Sale, backgrounds: list[Image.Image], rng: random.Random) -> bytes:
    width, height = paper.size
    if sale.layout.b2b:
        canvas_width = rng.randrange(1080, 1191)
        canvas_height = height + rng.randrange(120, 207)
    else:
        canvas_width = width + rng.randrange(140, 258)
        canvas_height = max(445, height + rng.randrange(114, 210))
    left = (canvas_width - width) // 2 + rng.randint(-24, 24)
    top = (canvas_height - height) // 2 + rng.randint(-21, 21)
    background = rng.choice(backgrounds)
    canvas = ImageOps.fit(background, (canvas_width, canvas_height), Image.Resampling.BICUBIC,
                          centering=(rng.uniform(0.15, 0.85), rng.uniform(0.15, 0.85)))
    finished = paper_finish(paper, rng, retail=not sale.layout.b2b)
    if rng.random() < 0.84:
        finished, (left, top) = warp_paper(finished, left, top, rng)
    alpha = finished.getchannel("A")
    padding = 24
    shadow = ImageOps.expand(alpha, border=padding, fill=0)
    shadow = shadow.filter(ImageFilter.GaussianBlur(rng.uniform(5.0, 9.0))).point([i * 85 // 255 for i in range(256)])
    shadow_left, shadow_top = left + 4 - padding, top + 7 - padding
    canvas.paste((40, 33, 30), (shadow_left, shadow_top, shadow_left + shadow.width, shadow_top + shadow.height), shadow)
    canvas.paste(finished, (left, top), alpha)
    if rng.random() < 0.30:
        canvas = canvas.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 0.85)))
    # Reuse a short, low-amplitude sensor-noise tile to limit peak memory.
    noise_rng = np.random.default_rng(rng.getrandbits(64))
    grain = Image.fromarray((noise_rng.normal(128, rng.uniform(0.45, 1.25), (128, 128, 3))).round().astype(np.uint8))
    noise = Image.new("RGB", canvas.size)
    for y in range(0, canvas_height, 128):
        for x in range(0, canvas_width, 128):
            noise.paste(grain, (x, y))
    canvas = ImageChops.add(canvas, noise, offset=-128)
    stream = BytesIO()
    canvas.save(stream, format="JPEG", quality=rng.randint(68, 92), subsampling=0)
    return stream.getvalue()


def fingerprint(content: bytes) -> tuple[str, str]:
    with Image.open(BytesIO(content)) as image:
        if image.format != "JPEG":
            raise ValueError("Expected JPEG bytes")
        gray = image.convert("L").resize((9, 8), Image.Resampling.BICUBIC)
    # Match the corpus builder: row-major, left-pixel-greater dHash.
    pixels = list(gray.getdata())
    bits = 0
    for y in range(8):
        for x in range(8):
            offset = y * 9 + x
            bits = (bits << 1) | (pixels[offset] > pixels[offset + 1])
    return sha256(content).hexdigest(), f"{bits:016x}"


def math_valid(fields: dict, lines: list[LineItem], sale: Sale) -> bool:
    if not lines or len(lines) != len(sale.units) or type(fields["total_amount"]) is not int:
        return False
    for line in lines:
        if set(line) != LINE_KEYS or not isinstance(line["description"], str) or not line["description"].strip():
            return False
        if type(line["quantity"]) not in (int, float) or line["quantity"] <= 0:
            return False
        if any(type(line[key]) is not int or line[key] < 0 for key in ("unit_price", "discount", "total")):
            return False
        if Decimal(str(line["quantity"])) * line["unit_price"] - line["discount"] != line["total"]:
            return False
    subtotal = sum(line["total"] for line in lines)
    return (subtotal == sale.subtotal and sale.vat_amount * 100 == subtotal * sale.vat_rate
            and subtotal + sale.vat_amount == fields["total_amount"])


def audit_records(sales: list[Sale], rows: list[dict], stage: Path | None, holdouts: Holdouts,
                  rejected_images: int) -> dict:
    counts = Counter(row["source_family"].removeprefix("syn_v3_") for row in rows)
    cohorts = Counter(row["doc_cohort"] for row in rows)
    report = {
        "counts_by_template": dict(sorted(counts.items())), "counts_by_cohort": dict(sorted(cohorts.items())),
        "unreadable_images": 0, "math_mismatches": 0, "iso_date_count": 0, "non_iso_date_count": 0,
        "invoice_number_populated": 0, "sha256_overlap_with_val_or_sealed": 0,
        "dhash_overlap_with_val_or_sealed": 0, "merchant_overlap_with_val_or_sealed": 0,
        "schema_mismatches": 0, "image_hash_mismatches": 0, "receipt_id_populated": 0,
        "rejected_image_candidates": rejected_images,
        "images_verified": stage is not None,
    }
    exact_seen: set[str] = set()
    for row, sale in zip(rows, sales):
        fields = row["fields"]
        if (tuple(row) != SCHEMA or set(fields) != FIELD_KEYS or fields != sale.fields()
                or row["id"] != sale.image_id or row["doc_cohort"] != sale.layout.cohort
                or row["source_family"] != "syn_v3_" + sale.layout.name or row["split"] != "train"
                or row["label_origin"] != ORIGIN or row["merchant_key"] != sale.merchant_key
                or sale.layout.b2b and fields["receipt_id"] is not None):
            report["schema_mismatches"] += 1
        try:
            iso = date.fromisoformat(fields["invoice_date"]).isoformat() == fields["invoice_date"]
        except (TypeError, ValueError):
            iso = False
        report["iso_date_count" if iso else "non_iso_date_count"] += 1
        report["invoice_number_populated"] += bool(fields["invoice_number"].strip())
        report["receipt_id_populated"] += fields["receipt_id"] is not None
        report["math_mismatches"] += not math_valid(fields, row["line_items"], sale)
        names = merchant_forms(row["merchant_key"]) | merchant_forms(fields["seller_name"])
        report["merchant_overlap_with_val_or_sealed"] += bool(names & holdouts.merchants)
        if stage is not None:
            try:
                exact, perceptual = fingerprint((stage / "images" / f"{sale.image_id}.jpg").read_bytes())
            except (OSError, ValueError):
                report["unreadable_images"] += 1
                continue
            report["image_hash_mismatches"] += (exact, perceptual) != (row["sha256"], row["dhash64"]) or exact in exact_seen
            exact_seen.add(exact)
            report["sha256_overlap_with_val_or_sealed"] += exact in holdouts.sha
            report["dhash_overlap_with_val_or_sealed"] += holdouts.near_image(perceptual)
    errors = ("unreadable_images", "math_mismatches", "non_iso_date_count", "sha256_overlap_with_val_or_sealed",
              "dhash_overlap_with_val_or_sealed", "merchant_overlap_with_val_or_sealed", "schema_mismatches", "image_hash_mismatches")
    report["all_checks_passed"] = (not any(report[key] for key in errors)
                                   and len(rows) == len(sales) == report["invoice_number_populated"]
                                   and counts == Counter(sale.layout.name for sale in sales)
                                   and (stage is None or len(exact_seen) == len(rows)))
    return report


def make_record(sale: Sale, prefix: Path, exact: str = "", perceptual: str = "") -> dict:
    return {"id": sale.image_id, "image_path": (prefix / "images" / f"{sale.image_id}.jpg").as_posix(),
            "doc_cohort": sale.layout.cohort, "source_family": "syn_v3_" + sale.layout.name,
            "merchant_key": sale.merchant_key, "sha256": exact, "dhash64": perceptual,
            "fields": sale.fields(), "line_items": sale.lines, "label_origin": ORIGIN, "split": "train"}


def template_valid(sale: Sale, html: str) -> bool:
    # Check the labeled values actually occur in their visual positions, even
    # when the browser is deliberately disabled.
    required = (escape(sale.seller), f'<strong>{escape(sale.invoice_number)}</strong>',
                f'class="invoice-date">{sale.display_date()}</',
                f'data-amount="total">{sale.money(sale.total)}</td' if sale.layout.b2b
                else f'data-amount="total">{sale.money(sale.total)}</span')
    if sale.layout.b2b:
        required += (f'data-amount="subtotal">{sale.money(sale.subtotal)}</td>',
                     f'data-amount="rate">{sale.vat_rate}%</td>', f'data-amount="vat">{sale.money(sale.vat_amount)}</td>')
    return all(value in html for value in required) and all(escape(line["description"]) in html for line in sale.lines)


def render_dataset(stage: Path, prefix: Path, sales: list[Sale], backgrounds: list[Image.Image],
                   holdouts: Holdouts, seed: int) -> tuple[list[dict], int]:
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is required for JPEG rendering. Use --dry-run-smoke for a browser-free check.") from exc
    rows = []
    seen: set[str] = set()
    rejected = 0
    (stage / "images").mkdir()
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Error as exc:
            raise RuntimeError(f"Could not launch local Chromium. Use --dry-run-smoke to verify the templates.\n{exc}") from exc
        with browser:
            page = browser.new_page(viewport={"width": 1200, "height": 1400}, device_scale_factor=1,
                                    offline=True, service_workers="block")
            sheet = page.locator("article")
            for sale in sales:
                html = document_html(sale)
                if not template_valid(sale, html):
                    raise ValueError(f"Template content mismatch: {sale.image_id}")
                try:
                    page.set_content(html, wait_until="load", timeout=10000)
                    screenshot = sheet.screenshot(omit_background=True, timeout=10000)
                except Error as exc:
                    raise RuntimeError(f"Chromium rendering failed for {sale.image_id}: {exc}") from exc
                with Image.open(BytesIO(screenshot)) as image:
                    paper = image.convert("RGBA")
                for attempt in range(16):
                    rng = random.Random(f"camera:{seed}:{sale.index}:{attempt}")
                    jpeg = camera_jpeg(paper, sale, backgrounds, rng)
                    exact, perceptual = fingerprint(jpeg)
                    if exact not in holdouts.sha and exact not in seen and not holdouts.near_image(perceptual):
                        break
                    rejected += 1
                else:
                    raise ValueError(f"Failed to find a leakage-free capture for {sale.image_id} after 16 attempts")
                (stage / "images" / f"{sale.image_id}.jpg").write_bytes(jpeg)
                seen.add(exact)
                rows.append(make_record(sale, prefix, exact, perceptual))
    return rows, rejected


def run(args: argparse.Namespace) -> dict:
    holdouts = load_holdouts(CORPUS)
    backgrounds = load_backgrounds(CORPUS)
    count = args.count
    if args.smoke is not None:
        count = args.smoke
    elif args.dry_run_smoke:
        count = min(count, 20)
    sales = [make_sale(index, layout, occurrence, args.seed, holdouts)
             for index, (layout, occurrence) in enumerate(schedule(count), 1)]
    if args.dry_run_smoke:
        rows = [make_record(sale, Path(OUTPUT.name)) for sale in sales]
        report = audit_records(sales, rows, None, holdouts, 0)
        report["template_mismatches"] = sum(not template_valid(sale, document_html(sale)) for sale in sales)
        report["all_checks_passed"] &= report["template_mismatches"] == 0
        return report

    # A default smoke run verifies physical JPEGs and cleans them up. Explicit
    # destinations support inspecting smoke artifacts alongside the full set.
    output = args.output_dir or (OUTPUT if args.smoke is None else None)
    if output is not None:
        output = output.absolute()
        if output.is_symlink() or output.exists() and (not output.is_dir() or any(output.iterdir())):
            raise ValueError(f"Output directory must be new or empty: {output}")
        prefix = Path(os.path.relpath(output, CORPUS))
        output.parent.mkdir(parents=True, exist_ok=True)
    else:
        prefix = Path(OUTPUT.name)
    with TemporaryDirectory(prefix=".photoreal-v3-", dir=output.parent if output else CORPUS) as scratch:
        stage = Path(scratch) / "dataset"
        stage.mkdir()
        rows, rejected = render_dataset(stage, prefix, sales, backgrounds, holdouts, args.seed)
        manifest = stage / MANIFEST
        with manifest.open("w", encoding="utf-8", newline="\n") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        with manifest.open(encoding="utf-8") as stream:
            persisted = [json.loads(line) for line in stream]
        report = audit_records(sales, persisted, stage, holdouts, rejected)
        if persisted != rows or len(sales) != count:
            report["all_checks_passed"] = False
        (stage / AUDIT).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if output is not None and report["all_checks_passed"]:
            if output.is_dir():
                output.rmdir()  # Fails if another writer has populated the directory.
            stage.rename(output)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--count", type=int, default=600, help="sample count for normal generation (default: 600)")
    parser.add_argument("--seed", type=int, default=2026, help="generation seed (default: 2026)")
    parser.add_argument("--output-dir", type=Path, help=f"new or empty destination (default: {OUTPUT})")
    parser.add_argument("--smoke", type=int, metavar="N", help="render N samples; the first 20 cover all layouts")
    parser.add_argument("--dry-run-smoke", action="store_true", help="audit local inputs, labels and HTML; skip Chromium and writes")
    args = parser.parse_args()
    limit = sum(layout.count for layout in LAYOUTS)
    if not 1 <= args.count <= limit or args.smoke is not None and not 1 <= args.smoke <= limit:
        parser.error(f"--count and --smoke must be between 1 and {limit}")
    try:
        report = run(args)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Generation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
