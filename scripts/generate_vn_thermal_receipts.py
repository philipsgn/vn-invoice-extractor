"""Generate deterministic Vietnamese thermal receipts for the training split.

All amounts are integer VND. A discount applies once to the entire item line.
The printed line total is already net of the discount shown underneath it.
There is no further receipt discount.
"""

import argparse
import hashlib
import json
import math
import random
import unicodedata
from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


DEFAULT_DIR = Path("data/research_corpus/multidomain_v2/synthetic_vn_thermal")
MANIFEST = "train_synthetic.jsonl"
BRANDS = {
    "minimart_twoline": ("MINIMART AN XANH", "MINI MART NẮNG MAI", "CHỢ NHỎ BÌNH AN"),
    "convenience_circlek_gs25": ("CIRCLE K DEMO Q1", "GS25 SÀI GÒN", "TIỆM 24H AN PHÚ"),
    "supermarket_winmart_bhx": ("WINMART+ PHÚ MỸ", "BÁCH HÓA XANH TÂN BÌNH", "SIÊU THỊ VIỆT AN"),
    "cafe_fnb": ("HIGHLANDS-STYLE CAFE", "TRÀ SỮA MÂY NHỎ", "CÀ PHÊ & BÁNH MỘC"),
    "pharmacy_retail": ("PHARMACITY DEMO", "NHÀ THUỐC AN LÀNH", "DƯỢC PHẨM TÂM VIỆT"),
    "small_eatery_pos": ("QUÁN PHỞ GIA TRUYỀN", "CƠM NHÀ BẾP VIỆT", "QUÁN NGON HẺM NHỎ"),
}
TEMPLATES = tuple(BRANDS)
STREETS = ("đường Hoa Sứ", "đường Số 8", "đường Bờ Tre", "đường Mùa Xuân")

# Description, selling unit and price per unit.
GROCERY = (
    ("Sữa tươi ít đường 180ml", "Hộp", 8500), ("Nước suối 500ml", "Chai", 6000),
    ("Mì tôm chua cay", "Gói", 4500), ("Bánh mì trứng", "Cái", 18000),
    ("Cà phê sữa lon", "Lon", 14000), ("Trà xanh chanh 455ml", "Chai", 12000),
    ("Khăn giấy bỏ túi", "Gói", 6500), ("Sữa chua có đường", "Lốc", 26000),
    ("Bánh gạo vị phô mai", "Gói", 19500), ("Nước cam ép 1L", "Hộp", 36000),
    ("Xúc xích ăn liền", "Gói", 22000), ("Kẹo bạc hà", "Gói", 9500),
    ("Trứng gà 6 quả", "Hộp", 21000), ("Snack khoai tây", "Gói", 11500),
)
CATALOGS = {
    "supermarket_winmart_bhx": GROCERY + (
        ("Gạo thơm ST25 5kg", "Túi", 165000), ("Rau muống 300g", "Túi", 12500),
        ("Dầu ăn 1L", "Chai", 49000), ("Nước giặt 2.4kg", "Túi", 129000),
    ),
    "cafe_fnb": (
        ("Phin sữa đá", "Ly", 29000), ("Trà đào cam sả", "Ly", 45000),
        ("Trà sữa ô long", "Ly", 39000), ("Bạc xỉu", "Ly", 35000),
        ("Bánh sừng bò", "Cái", 25000), ("Bánh phô mai", "Miếng", 32000),
        ("Cà phê muối", "Ly", 36000), ("Trà sen vàng", "Ly", 49000),
    ),
    "pharmacy_retail": (
        ("Vitamin C 500mg", "Vỉ", 12000), ("Nước muối 0,9%", "Chai", 9500),
        ("Khẩu trang y tế", "Hộp", 35000), ("Băng cá nhân", "Hộp", 18000),
        ("Điện giải vị cam", "Gói", 5500), ("Dầu khuynh diệp", "Chai", 42000),
        ("Viên ngậm thảo dược", "Vỉ", 15000), ("Gạc vô trùng", "Gói", 8000),
    ),
    "small_eatery_pos": (
        ("Phở bò tái", "Tô", 50000), ("Phở gà", "Tô", 45000),
        ("Cơm sườn bì", "Đĩa", 48000), ("Bún thịt nướng", "Tô", 40000),
        ("Quẩy giòn", "Đĩa", 10000), ("Trà đá", "Ly", 3000),
        ("Trứng ốp la", "Phần", 8000), ("Nước chanh", "Ly", 15000),
    ),
}


def normalized_brand(name):
    text = unicodedata.normalize("NFKD", name.casefold().replace("đ", "d"))
    return "".join(c for c in text if c.isalnum())


def make_sale(rng, template, index):
    when = datetime(2024, 1, 1) + timedelta(
        days=rng.randrange(1096), hours=rng.randrange(6, 23), minutes=rng.randrange(60)
    )
    catalog = CATALOGS.get(template, GROCERY)
    count = rng.randint(5, 10) if template == "supermarket_winmart_bhx" else rng.randint(2, 6)
    products = rng.sample(catalog, count)
    if template == "cafe_fnb":
        # Keep a drink first so its preparation note always has a clear parent.
        if not any(unit == "Ly" for _, unit, _ in products):
            products[0] = rng.choice([p for p in catalog if p[1] == "Ly"])
        products.sort(key=lambda p: p[1] != "Ly")
    items = []
    for name, _, price in products:
        quantity = rng.choice((1, 1, 1, 2, 2, 3))
        gross = quantity * price
        discount = 0
        if rng.random() < 0.23:
            # Round promotions to 500 VND so cash change is practical.
            discount = max(1, (rng.choice((5, 10, 15, 20)) * gross + 25000) // 50000) * 500
        items.append({
            "description": name, "quantity": quantity, "unit_price": price,
            "discount": discount, "total": gross - discount,
        })
    fields = {
        "seller_name": rng.choice(BRANDS[template]),
        "invoice_date": when.date().isoformat(),
        "invoice_number": None,
        "receipt_id": f"{rng.choice(('GD', 'POS', 'HD', 'BL'))}{when:%y%m%d}-{index + 1:05d}",
        "total_amount": sum(item["total"] for item in items),
    }
    return fields, items, [unit for _, unit, _ in products], when


FONT_DIR = Path("C:/Windows/Fonts")


@lru_cache(maxsize=128)
def font(face, size):
    for name in (face, "arial", "tahoma", "consola", "times"):
        path = FONT_DIR / (name + ".ttf")
        if not path.is_file():
            continue
        try:
            return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC), True
        except OSError:
            continue
    return ImageFont.load_default(), False


def ascii_text(text):
    text = text.replace("Đ", "D").replace("đ", "d")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


class Paper:
    """Lay out rows in measured cells, then trim unused paper before photography."""

    def __init__(self, rng, width):
        self.image = Image.new("L", (width, 1800), rng.randint(242, 255))
        self.draw = ImageDraw.Draw(self.image)
        self.ink = rng.randint(34, 90)
        self.face, self.bold = rng.choice((("arial", "arialbd"), ("tahoma", "tahomabd"),
                                           ("consola", "arialbd")))
        self.size = rng.choice((16, 17)) if width < 420 else rng.choice((17, 18, 19))
        self.margin = rng.randint(11, 16)
        self.width = width - 2 * self.margin
        self.y = rng.randint(14, 22)

    def row(self, *cells, widths=(100,), face=None, delta=0, center=False, wrap=None):
        """Widths are percentages. Negative widths align numbers to the right."""
        x = self.margin
        size = self.size + delta
        height = size + 6
        for col, (value, percent) in enumerate(zip(cells, widths, strict=True)):
            width = round(self.width * abs(percent) / 100)
            text = str(value)
            # Wrap long product names before reducing them to fine print.
            if col == wrap:
                style, unicode_ok = font(face or self.face, 14)
                if not unicode_ok:
                    text = ascii_text(text)
                if style.getlength(text) > width - 4 and " " in text:
                    split = min((i for i, c in enumerate(text) if c == " "),
                                key=lambda i: abs(2 * i - len(text)))
                    text = text[:split] + "\n" + text[split + 1:]
                    height = 2 * size + 9
            for px in range(size, 8, -1):
                style, unicode_ok = font(face or self.face, px)
                if not unicode_ok:
                    text = ascii_text(text)
                left, top, right, bottom = self.draw.textbbox((0, 0), text, font=style, spacing=1)
                if right - left <= width - 4:
                    break
            gap = width - (right - left)
            offset = gap // 2 if center else gap - 2 if percent < 0 else 2
            line_height = 2 * size + 3 if "\n" in text else size
            self.draw.text((x + offset - left, self.y + (line_height - bottom - top) // 2 + 2),
                           text, font=style, fill=self.ink, spacing=1)
            x += width
        self.y += height

    def rule(self, solid=False):
        self.y += 4
        end = self.margin + self.width
        if solid:
            self.draw.line((self.margin, self.y, end, self.y), self.ink, 2)
        else:
            for x in range(self.margin, end - 4, 8):
                self.draw.line((x, self.y, x + 4, self.y), self.ink)
        self.y += 6

    def finish(self):
        return self.image.crop((0, 0, self.image.width, self.y + 16))


def render(rng, template, fields, items, units, when):
    wide = template == "supermarket_winmart_bhx"
    width = rng.choice((448, 464, 480)) if wide else rng.choice((360, 376, 392, 448))
    paper = Paper(rng, width)
    row = paper.row
    sep = rng.choice((",", ".", " "))

    def money(amount):
        return f"{amount:,}".replace(",", sep)

    stamp = when.strftime(rng.choice(("%d/%m/%Y", "%d/%m/%Y-%H:%M", "%d-%m-%y %H:%M",
                                      "Ngày %d tháng %m năm %Y")))
    receipt = fields["receipt_id"]
    operator = f"Thu ngân: NV{rng.randint(1, 32):02d}"
    branch = f"{rng.randint(1, 250)} {rng.choice(STREETS)}, TP.HCM"
    mini = template == "minimart_twoline"
    cafe = template == "cafe_fnb"
    pharmacy = template == "pharmacy_retail"
    eatery = template == "small_eatery_pos"
    row(fields["seller_name"], face=paper.bold, delta=7, center=True)
    if mini:
        row(branch, center=True, delta=-1)
        row("PHIẾU TÍNH TIỀN", center=True, face=paper.bold, delta=2)
    elif wide:
        row(f"Siêu thị {rng.randint(10, 99)} - {branch}", center=True)
        paper.rule(solid=True)
        row("HÓA ĐƠN BÁN HÀNG", center=True, face=paper.bold, delta=3)
        row(f"{rng.choice(('MÃ HĐ', 'SỐ BILL'))}: {receipt}", face="consola")
        row(stamp, operator, widths=(64, -36))
    elif cafe or eatery:
        row(branch, center=True, face="times", delta=1)
        paper.rule()
        row("PHIẾU THANH TOÁN" if cafe else "HÓA ĐƠN TÍNH TIỀN", face=paper.bold,
            center=True, delta=3)
        row(f"Bàn: {rng.choice('ABC')}{rng.randint(1, 18):02d}", operator, widths=(40, -60))
        row(f"Số phiếu: {receipt}")
        row(stamp, f"{when:%H:%M}" if ":" not in stamp else "", widths=(78, -22))
    elif pharmacy:
        row("QUẦY DƯỢC - BÁN LẺ", center=True, delta=1)
        row(branch, center=True, delta=-1)
        paper.rule(solid=True)
        row(f"Số phiếu: {receipt}", face=paper.bold)
        row(stamp)
    else:
        row(f"Mã CH: SG{rng.randint(100, 999)}", center=True, face="consola")
        row(branch, center=True)
        row("HÓA ĐƠN BÁN LẺ", center=True, face=paper.bold, delta=4)
        row(f"Số GD: {receipt}")
        row(stamp, f"Máy: {rng.randint(1, 6):02d}", widths=(76, -24))

    paper.rule()
    if mini:
        row("Mã vạch / Tên hàng", face=paper.bold)
        columns = (-14, -18, -31, -37)
        headings = ("SL", "ĐVT", "Đơn giá", "Thành tiền")
    elif wide:
        columns = (34, -10, -25, -31)
        headings = ("Mã hàng", "SL", "Đơn giá", "Thành tiền")
    elif pharmacy:
        columns = (33, -12, -9, -22, -24)
        headings = ("Tên hàng", "ĐVT", "SL", "Đơn giá", "T.tiền")
    elif eatery:
        columns = (10, 34, -10, -22, -24)
        headings = ("STT", "Tên món", "SL", "ĐG", "TT")
    else:
        columns = (42, -10, -23, -25)
        headings = ("Món" if cafe else "Sản phẩm", "SL", "Đơn giá", "T.tiền")
    row(*headings, widths=columns, face=paper.bold, delta=-1)
    paper.rule(solid=wide or eatery)
    for n, (item, unit) in enumerate(zip(items, units, strict=True), 1):
        name, qty = item["description"], item["quantity"]
        price, net = money(item["unit_price"]), money(item["total"])
        if mini or wide:
            barcode = f"893{rng.randrange(10**10):010d}"
            if mini:
                row(barcode, name, widths=(38, 62))
                row(qty, unit, price, net, widths=columns)
            else:
                row(name, face=paper.bold, delta=-1)
                row(barcode, qty, price, net, widths=columns, face="consola", delta=-1)
        elif pharmacy:
            row(name, unit, qty, price, net, widths=columns, wrap=0)
        elif eatery:
            row(f"{n:02d}", name, qty, price, net, widths=columns, wrap=1)
        else:
            row(name, qty, price, net, widths=columns, wrap=0)
        if item["discount"]:
            row("    Giảm giá / CK", "-" + money(item["discount"]), widths=(65, -35), delta=-2)
        if cafe and unit == "Ly":
            row("    + " + rng.choice(("Ít đá", "50% đường", "Không đá", "Đá riêng", "Ít ngọt")),
                face="times", delta=-1)

    paper.rule(solid=True)
    total = fields["total_amount"]
    step = rng.choice((10000, 20000, 50000, 100000))
    paid = ((total + step - 1) // step) * step
    suffix = " đ" if sep == " " else ""
    row("TỔNG CỘNG" if eatery or wide else "THANH TOÁN", money(total) + suffix,
        widths=(55, -45), face=paper.bold, delta=4)
    row("Tiền khách đưa", money(paid) + suffix, widths=(56, -44))
    row("Tiền thừa", money(paid - total) + suffix, widths=(56, -44))
    paper.rule()
    if mini:
        row(f"Số GD: {receipt}", f"Ngày: {when:%d/%m/%Y-%H:%M}", widths=(49, -51), delta=-2)
    elif wide:
        row("Giá bán đã bao gồm VAT", center=True)
        row("Điểm thành viên tích lũy", total // 10000, widths=(80, -20))
    elif pharmacy:
        row(operator, f"Giờ in: {when:%H:%M}", widths=(56, -44))
        row("Vui lòng giữ phiếu khi đổi hàng", center=True, delta=-1)
    row("Cảm ơn quý khách và hẹn gặp lại!", center=True, face="times", delta=1)
    return paper.finish()


def photograph(rng, paper):
    """Use only the seeded RNG, including for speckle noise."""
    w, h = paper.size
    crease = rng.uniform(0.18, 0.82)
    shade = Image.new("L", (w, 1))
    shade.putdata([round(8 * x / w + 11 * math.exp(-((x / w - crease) / 0.035) ** 2))
                   for x in range(w)])
    paper = ImageChops.subtract(paper, shade.resize((w, h)))
    noise = Image.new("L", (w, h))
    ImageDraw.Draw(noise).point([(rng.randrange(w), rng.randrange(h)) for _ in range(w * h // 450)],
                                fill=rng.randint(15, 38))
    paper = ImageChops.subtract(paper, noise)
    angle = rng.uniform(-2.5, 2.5)
    paper = paper.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor=paper.getpixel((0, 0)))
    paper = paper.filter(ImageFilter.GaussianBlur(rng.uniform(0.2, 0.7)))
    if rng.random() >= 0.4:
        return paper.convert("RGB")

    mask = Image.new("L", (w, h), 255).rotate(angle, Image.Resampling.BILINEAR, expand=True)
    pad = min(rng.randint(12, 24), (540 - paper.width) // 2)
    surface = rng.choice(("#ad957a", "#8b8076", "#b7babc", "#65686a", "#b7aa94"))
    desk = Image.new("RGB", (paper.width + 2 * pad, paper.height + 40), surface)
    shadow = Image.new("L", desk.size)
    shadow.paste(mask, (pad + 3, 25))
    desk.paste("#403b36", mask=shadow.filter(ImageFilter.GaussianBlur(6)))
    desk.paste(paper, (pad, 20), mask)
    return desk


def fingerprint(path):
    """Match Node 1.1's row-major, left-pixel-greater dHash on the saved JPEG."""
    with Image.open(path) as image:
        gray = image.convert("L").resize((9, 8))
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (gray.getpixel((x, y)) > gray.getpixel((x + 1, y)))
    return hashlib.sha256(path.read_bytes()).hexdigest(), f"{bits:016x}"


def generate(output, count, seed):
    (output / "images").mkdir(parents=True, exist_ok=True)
    counts = Counter()
    with (output / MANIFEST).open("w", encoding="utf-8", newline="\n") as stream:
        for index in range(count):
            rng = random.Random(f"{seed}:{index}")
            template = TEMPLATES[index % len(TEMPLATES)]
            fields, items, units, when = make_sale(rng, template, index)
            paper = render(rng, template, fields, items, units, when)
            uid = f"syn_vn_{index:05d}"
            relative = f"images/{uid}.jpg"
            path = output / relative
            photograph(rng, paper).save(path, "JPEG", quality=rng.randint(88, 94))
            sha, dhash = fingerprint(path)
            row = {
                "id": uid, "image_path": relative, "doc_cohort": "vn_synthetic_thermal",
                "source_family": "synthetic_vn_thermal",
                "merchant_key": "syn_vn:" + normalized_brand(fields["seller_name"]),
                "sha256": sha, "dhash64": dhash, "split": "train", "fields": fields,
                "line_items": items, "label_origin": "synthetic_vn_thermal",
            }
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            counts[template] += 1
    return counts


def verify(output, count, seed, counts):
    """Check persisted rows and fully decode each image in a separate pass."""
    rows = unreadable = mismatches = non_train = 0
    with (output / MANIFEST).open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            rows += 1
            non_train += record["split"] != "train"
            items = record["line_items"]
            lines_ok = all(item["quantity"] * item["unit_price"] - item["discount"] == item["total"]
                           for item in items)
            total_ok = sum(item["total"] for item in items) == record["fields"]["total_amount"]
            mismatches += not (items and lines_ok and total_ok)
            try:
                with Image.open(output / record["image_path"]) as image:
                    image.load()
                    unreadable += not (image.format == "JPEG" and image.mode == "RGB"
                                       and 360 <= image.width <= 540 and image.height > 0)
            except (OSError, ValueError):
                unreadable += 1
    return {
        "count": rows, "seed": seed, "unreadable_images": unreadable,
        "math_mismatches": mismatches, "non_train_rows": non_train, "template_counts": counts,
        "all_checks_passed": rows == count == sum(counts.values())
        and not (unreadable or mismatches or non_train),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()
    if args.count < 0:
        parser.error("--count must be nonnegative")
    counts = generate(args.output_dir, args.count, args.seed)
    report = verify(args.output_dir, args.count, args.seed, counts)
    summary = json.dumps(report, ensure_ascii=False, indent=2)
    (args.output_dir / "synthetic_audit.json").write_text(summary + "\n", encoding="utf-8", newline="\n")
    print(summary)
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
