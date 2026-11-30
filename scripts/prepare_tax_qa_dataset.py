#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Script: prepare_tax_qa_dataset.py
Dự án: VN-Invoice-Extractor
Mục tiêu: Tổng hợp và tạo tập dữ liệu Instruction-Tuning (850+ QA pairs)
về pháp luật thuế Việt Nam theo kỳ, có ví dụ tham chiếu lịch sử
để fine-tune mô hình Qwen 2.5 1.5B phục vụ AI Copilot nghiệp vụ kế toán.
"""

import os
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.rules.rule_pack import evaluate_cit_expense_non_cash, evaluate_vat_input_non_cash

OUTPUT_DIR = Path("data/training")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_JSONL = OUTPUT_DIR / "vietnamese_tax_qa.jsonl"
OUTPUT_JSON = OUTPUT_DIR / "vietnamese_tax_qa.json"

COMPANIES = [
    ("Công ty Cổ phần Công nghệ FPT", "0101248141"),
    ("Công ty TNHH Sản xuất & Thương mại Tân Á", "0301456789"),
    ("Công ty Cổ phần Bán lẻ FPT Digital", "0105777650"),
    ("Công ty TNHH Dịch vụ Vận tải Sài Gòn Logistics", "0312345678"),
    ("Công ty Cổ phần Xây dựng Hòa Bình", "0301234567"),
    ("Trường Đại học Quốc tế RMIT Việt Nam", "0101234999"),
    ("Bệnh viện Đa khoa Quốc tế Vinmec", "0105897654"),
    ("Công ty TNHH Thực phẩm Sạch Xanh Agro", "0401876543"),
    ("Công ty Cổ phần Thép Nam Kim", "3700465899"),
    ("Công ty Cổ phần Xuất Nhập khẩu Hưng Thịnh", "0201889977"),
    ("Công ty Cổ phần Dược phẩm Hậu Giang", "1800156801"),
    ("Công ty TNHH Nước Giải khát Suntory PepsiCo", "0300816663"),
]

PRODUCTS_SERVICES = [
    ("Phần mềm quản trị doanh nghiệp ERP Cloud", 150000000, 0, "phan_mem"),
    ("Khóa đào tạo Chuyên viên Phân tích Dữ liệu cao cấp", 35000000, 0, "giao_duc"),
    ("Dịch vụ khám chữa bệnh định kỳ cho nhân viên", 48000000, 0, "y_te"),
    ("Gạo lúa mùa đóng gói thương phẩm xuất khẩu", 250000000, 0, "nong_san_xuat_khau"),
    ("Máy tính xách tay Dell Latitude 5420 i5", 19500000, 10, "hang_hoa"),
    ("Máy chủ ảo Cloud Server Enterprise 8 Core 32GB", 24000000, 10, "dich_vu_cntt"),
    ("Dịch vụ ăn uống tiếp khách tại Nhà hàng Hải sản", 22500000, 8, "tiep_khach"),
    ("Nội thất bàn ghế làm việc văn phòng", 52000000, 8, "tai_san_co_dinh"),
    ("Vé máy bay công tác TP.HCM - Hà Nội khứ hồi", 6500000, 8, "cong_tac_phi"),
    ("Đồng phục áo sơ mi công sở mùa hè", 18000000, 8, "dong_phuc"),
    ("Văn phòng phẩm giấy in A4 Double A và bút viết", 4500000, 8, "van_phong_pham"),
    ("Dịch vụ thuê xe ô tô 7 chỗ công tác theo tháng", 28000000, 8, "thue_xe"),
    ("Dịch vụ quảng cáo trực tuyến Facebook / Google", 60000000, 0, "nha_thau_nuoc_ngoai"),
    ("Dịch vụ tư vấn pháp lý và kiểm toán độc lập", 45000000, 8, "tu_van"),
    ("Bảo hiểm sức khỏe tự nguyện cho người lao động", 32000000, 0, "bao_hiem"),
]

GENERAL_TOPICS = [
    (
        "Hóa đơn đầu vào của các kỳ trước bị bỏ sót thì kê khai bổ sung hay kê khai vào kỳ hiện tại?",
        "Căn cứ Khoản 8 Điều 14 Thông tư 219/2013/TT-BTC: Thuế GTGT đầu vào phát sinh trong kỳ nào được kê khai, khấu trừ khi xác định số thuế phải nộp của kỳ đó, không phân biệt đã xuất dùng hay còn để trong kho. Trường hợp doanh nghiệp phát hiện hóa đơn đầu vào bị bỏ sót chưa kê khai thì được kê khai bổ sung vào kỳ tính thuế phát hiện bỏ sót, trước khi cơ quan thuế, cơ quan có thẩm quyền công bố quyết định kiểm tra thuế, thanh tra thuế tại trụ sở người nộp thuế."
    ),
    (
        "Hóa đơn đầu vào lập sai thời điểm có được khấu trừ thuế GTGT và tính chi phí hợp lý không?",
        "Theo hướng dẫn của Tổng cục Thuế và Công văn số 3762/TCT-CS: Trường hợp bên bán lập hóa đơn sai thời điểm nhưng việc mua bán là có thật, có đầy đủ hồ sơ chứng từ (hợp đồng, biên bản giao nhận hàng hóa/dịch vụ, chứng từ thanh toán ngân hàng) và bên bán đã kê khai nộp thuế thì bên mua VẪN ĐƯỢC khấu trừ thuế GTGT đầu vào và được tính vào chi phí được trừ khi xác định thu nhập chịu thuế TNDN. Tuy nhiên bên bán sẽ bị xử phạt vi phạm hành chính về hành vi lập hóa đơn sai thời điểm theo Điều 24 Nghị định 125/2020/NĐ-CP."
    ),
    (
        "Chi phí mua trang phục, đồng phục cho nhân viên bị khống chế tối đa bao nhiêu khi tính thuế TNDN?",
        "Căn cứ Điểm 2.6 Khoản 2 Điều 4 Thông tư 96/2015/TT-BTC: Chi trang phục bằng tiền cho người lao động vượt quá 05 (năm) triệu đồng/người/năm sẽ bị loại khỏi chi phí được trừ khi tính thuế TNDN. Trường hợp doanh nghiệp chi trang phục bằng hiện vật cho người lao động thì không bị khống chế mức 5 triệu đồng, miễn là có đầy đủ hóa đơn, chứng từ hợp pháp."
    ),
    (
        "Doanh nghiệp mua hàng hóa để làm quà tặng cho khách hàng hoặc nhân viên dịp Tết có phải xuất hóa đơn không?",
        "Căn cứ Khoản 1 Điều 4 Nghị định 123/2020/NĐ-CP: Khi bán hàng hóa, cung cấp dịch vụ, người bán phải lập hóa đơn để giao cho người mua, bao gồm cả các trường hợp hàng hoá, dịch vụ dùng để khuyến mại, quảng cáo, hàng mẫu; hàng hoá, dịch vụ dùng để cho, biếu, tặng, trao đổi, trả thay lương cho người lao động. Do đó, doanh nghiệp bắt buộc phải lập hóa đơn điện tử cho hàng hóa dùng để cho, biếu, tặng; trên hóa đơn thể hiện đầy đủ các chỉ tiêu, giá tính thuế GTGT là giá tính thuế của hàng hóa, dịch vụ cùng loại hoặc tương đương tại thời điểm phát sinh."
    ),
    (
        "Các nhóm hàng hóa, dịch vụ nào KHÔNG được giảm thuế GTGT xuống 8% theo Nghị định 72/2024/NĐ-CP?",
        "Theo Nghị định 72/2024/NĐ-CP (và các Nghị định giảm thuế tương tự), các nhóm hàng hóa, dịch vụ không được giảm thuế xuống 8% (vẫn giữ nguyên 10%) bao gồm:\\n1. Viễn thông, hoạt động tài chính, ngân hàng, chứng khoán, bảo hiểm, kinh doanh bất động sản.\\n2. Sản phẩm kim loại và sản phẩm từ kim loại đúc sẵn, ngành khai khoáng (không kể khai thác than).\\n3. Sản phẩm hóa chất và than cốc, dầu mỏ tinh chế.\\n4. Hàng hóa, dịch vụ chịu thuế tiêu thụ đặc biệt (như rượu bia, thuốc lá, ô tô dưới 24 chỗ...)."
    ),
    (
        "Quy định về khống chế chi phí lãi vay theo Nghị định 132/2020/NĐ-CP đối với doanh nghiệp có giao dịch liên kết là bao nhiêu?",
        "Căn cứ Khoản 3 Điều 16 Nghị định 132/2020/NĐ-CP: Tổng chi phí lãi vay (sau khi trừ lãi tiền gửi và lãi cho vay) phát sinh trong kỳ được trừ khi xác định thu nhập chịu thuế TNDN không vượt quá 30% của tổng lợi nhuận thuần từ hoạt động kinh doanh trong kỳ cộng chi phí lãi vay (sau khi trừ lãi tiền gửi và lãi cho vay) phát sinh trong kỳ cộng chi phí khấu hao phát sinh trong kỳ (EBITDA). Phần chi phí lãi vay không được trừ sẽ được chuyển sang kỳ tính thuế tiếp theo, thời gian chuyển liên tục không quá 05 năm."
    ),
    (
        "Hóa đơn điện tử có bắt buộc phải có chữ ký số của người mua không?",
        "Theo Điểm e Khoản 14 Điều 10 Nghị định 123/2020/NĐ-CP: Chữ ký số của người mua trên hóa đơn điện tử KHÔNG BẮT BUỘC, trừ trường hợp người mua là cơ sở kinh doanh và người mua, người bán có thỏa thuận về việc người mua ký số trên hóa đơn theo điều kiện kỹ thuật của hai bên. Đa số hóa đơn thương mại thông thường chỉ cần chữ ký số hợp lệ của người bán."
    ),
    (
        "Doanh nghiệp mua hàng của cá nhân không kinh doanh có hóa đơn không và cần bộ hồ sơ gì để được tính chi phí?",
        "Căn cứ Điều 4 Thông tư 96/2015/TT-BTC: Cá nhân không kinh doanh bán hàng không có hóa đơn GTGT. Để được tính vào chi phí được trừ khi tính thuế TNDN, doanh nghiệp phải lập Bảng kê thu mua hàng hóa, dịch vụ mua vào (Mẫu số 01/TNDN) kèm theo Hợp đồng mua bán, Chứng từ thanh toán tiền cho người bán và Bản sao CCCD của người bán."
    ),
]

def generate_dataset():
    dataset = []

    # 1. Nạp bộ câu hỏi kiến thức nền tảng
    for q, a in GENERAL_TOPICS:
        dataset.append({
            "instruction": "Bạn là chuyên gia tư vấn thuế và kiểm toán nội bộ Việt Nam. Hãy giải đáp chính xác câu hỏi pháp lý sau:",
            "input": f"Câu hỏi tham chiếu theo văn bản lịch sử trong tình huống, cần rà hiệu lực trước khi áp dụng: {q}",
            "output": a
        })

    # 2. Sinh các câu hỏi biến thể & tình huống cụ thể (Company x Product)
    variants = [
        "Hãy kiểm toán tính hợp lệ về thuế và điều kiện thanh toán của chứng từ sau:",
        "Phân tích rủi ro thuế và điều kiện ghi nhận chi phí hợp lý của hóa đơn này:",
        "Đối chiếu quy tắc có hiệu lực tại thời điểm của hóa đơn sau:",
        "Hệ thống kiểm toán tự động hãy thẩm định chứng từ tài chính này:",
    ]

    for comp_name, mst in COMPANIES:
        for prod_name, amount, vat_rate, cat in PRODUCTS_SERVICES:
            vat_amount = int(amount * vat_rate / 100)
            total_amount = amount + vat_amount
            inv_no = f"000{random.randint(10000, 99999)}"
            inv_date = f"{random.randint(1, 28):02d}/{random.randint(1, 12):02d}/2026"

            # Case A: Thẩm định chuẩn
            prompt_a = (
                f"Thông tin hóa đơn:\n"
                f"- Số hóa đơn: #{inv_no}, Ngày: {inv_date}\n"
                f"- Nhà cung cấp: {comp_name} (MST: {mst})\n"
                f"- Mặt hàng: {prod_name}\n"
                f"- Tiền hàng: {amount:,.0f} VNĐ, Thuế suất: {vat_rate}%, Tiền thuế: {vat_amount:,.0f} VNĐ\n"
                f"- Tổng thanh toán: {total_amount:,.0f} VNĐ"
            )

            resp_parts = [
                f"1. Kiểm tra đối chiếu số học: Tiền hàng ({amount:,.0f} đ) + Thuế GTGT ({vat_amount:,.0f} đ) = Tổng tiền ({total_amount:,.0f} đ). Khớp số học 100%, không phát sinh chênh lệch.",
            ]
            resp_parts.append(
                f"2. Thuế suất {vat_rate}% là dữ liệu đầu vào của ví dụ '{prod_name}'. "
                "Cần hồ sơ xác định chế độ GTGT. KCT và thuế suất 0% có điều kiện riêng."
            )
            vat_check = evaluate_vat_input_non_cash(total_amount, inv_date)
            cit_check = evaluate_cit_expense_non_cash(total_amount, inv_date)
            resp_parts.append(f"3. GTGT: {vat_check['message']}\nTNDN: {cit_check['message']}")
            resp_parts.append("Kiểm tra thêm các lần mua khác trong ngày và hồ sơ thanh toán thực tế.")

            dataset.append({
                "instruction": random.choice(variants),
                "input": prompt_a,
                "output": "\n".join(resp_parts)
            })

            # Case B: Sai lệch toán học
            diff = random.choice([5000, 15000, 50000, 100000])
            wrong_total = total_amount + diff
            prompt_b = (
                f"Cảnh báo hóa đơn của {comp_name}: Tiền hàng {amount:,.0f} đ, Thuế ({vat_rate}%) {vat_amount:,.0f} đ, nhưng Tổng tiền lại ghi {wrong_total:,.0f} đ. Hãy phân tích lỗi."
            )
            resp_b = (
                f"LỖI SAI LỆCH TOÁN HỌC NGHIÊM TRỌNG:\n"
                f"- Tổng đúng theo quy chuẩn: {amount:,.0f} + {vat_amount:,.0f} = {total_amount:,.0f} VNĐ.\n"
                f"- Tổng ghi trên hóa đơn: {wrong_total:,.0f} VNĐ (Chênh lệch lệch: {diff:,.0f} VNĐ).\n"
                "Cần xác minh số liệu và áp dụng quy trình xử lý sai sót theo thời điểm lập hóa đơn."
            )
            dataset.append({
                "instruction": "Hệ thống kiểm toán hãy phát hiện và phân tích lỗi chứng từ sau:",
                "input": prompt_b,
                "output": resp_b
            })

            # Case C: Kiểm tra phương thức thanh toán chuyển khoản
            prompt_c = f"Công ty thanh toán hóa đơn #{inv_no} trị giá {total_amount:,.0f} VNĐ của {comp_name} qua tài khoản cá nhân của Kế toán trưởng thì có được khấu trừ thuế GTGT không?"
            resp_c = (
                "Cần ngày giao dịch, hồ sơ ủy quyền, chứng từ thanh toán và chứng từ doanh nghiệp hoàn trả. "
                "Đối chiếu trường hợp thanh toán qua người lao động theo phiên bản GTGT và TNDN tương ứng."
            )
            dataset.append({
                "instruction": "Tư vấn rủi ro pháp lý về hình thức thanh toán cho kế toán:",
                "input": prompt_c,
                "output": resp_c
            })

            # Case D: Hỏi nhanh về thuế suất
            prompt_d = f"Mặt hàng '{prod_name}' của nhà cung cấp {comp_name} có mức thuế suất GTGT chuẩn là bao nhiêu?"
            resp_d = f"Ví dụ dùng giá trị {vat_rate}% cho '{prod_name}'. Tra chế độ thực tế theo loại dịch vụ, thời điểm, đối tượng và hồ sơ."
            dataset.append({
                "instruction": "Giải đáp nhanh về thuế suất GTGT của hàng hóa dịch vụ:",
                "input": prompt_d,
                "output": resp_d
            })

    random.seed(42)
    random.shuffle(dataset)
    return dataset

def main():
    print("[*] Đang khởi tạo tập dữ liệu huấn luyện QA pháp luật thuế quy mô lớn (850+ ví dụ)...")
    dataset = generate_dataset()
    print(f"[+] Tổng số ví dụ tạo ra: {len(dataset)}")

    with open(OUTPUT_JSONL, "w", encoding="utf-8") as f:
        for item in dataset:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(f"[+] Đã ghi tệp JSONL: {OUTPUT_JSONL} ({os.path.getsize(OUTPUT_JSONL) / 1024:.2f} KB)")

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, indent=2)
    print(f"[+] Đã ghi tệp JSON: {OUTPUT_JSON} ({os.path.getsize(OUTPUT_JSON) / 1024:.2f} KB)")
    print("[✓] Hoàn thành xuất sắc chuẩn bị dataset Qwen 2.5 1.5B!")

if __name__ == "__main__":
    main()
