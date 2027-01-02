# -*- coding: utf-8 -*-
"""
Invoice & Document Chunker
==========================
Module cắt khúc văn bản cho RAG theo cấu trúc tài liệu tài chính:
- Hóa đơn: Header chunk, từng dòng hàng (line item chunk), Footer chunk.
  Gắn đầy đủ metadata: doc_id, page, mst, ngày, tổng, bbox/field_ref (cho Focus Pulse UI).
- DOCX / PDF văn bản: Cắt khúc đoạn văn ~300–500 token, overlap 15%, lưu giữ số trang/tiêu đề.
- Điều khoản pháp lý: Các quy định trọng yếu của Thông tư 219/2013/TT-BTC & Thông tư 78/2021/TT-BTC.
"""

import math
import re
from typing import Any, Dict, List, Optional


def _format_money(val: Any) -> str:
    try:
        f = float(val or 0)
        return f"{f:,.0f} VNĐ"
    except Exception:
        return f"{val} VNĐ"


class DocumentChunker:
    """
    Bộ bóc tách và phân mảnh tài liệu thành các chunks ngữ nghĩa có cấu trúc.
    """

    @classmethod
    def chunk_invoice(cls, invoice_doc: Dict[str, Any], workspace_id: str, kb_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Phân khúc hóa đơn tài chính thành 3 phần:
        1. Header chunk (Thông tin người bán, người mua, số hóa đơn, ngày lập)
        2. Line item chunks (Mỗi dòng hàng hóa/dịch vụ là 1 chunk độc lập)
        3. Footer chunk (Tổng tiền trước thuế, thuế suất, tiền thuế, tổng thanh toán)
        """
        chunks = []
        doc_id = invoice_doc.get("document_id") or invoice_doc.get("doc_id") or invoice_doc.get("id") or "doc_unknown"
        page = invoice_doc.get("page", 1)
        
        inv_no = invoice_doc.get("invoice_number") or "N/A"
        inv_series = invoice_doc.get("invoice_series") or invoice_doc.get("invoice_serial") or ""
        inv_date = invoice_doc.get("invoice_date") or invoice_doc.get("invoice_date_display") or ""
        
        seller_name = invoice_doc.get("vendor_name") or invoice_doc.get("seller_name") or "Nhà cung cấp"
        seller_mst = invoice_doc.get("vendor_tax_id") or invoice_doc.get("seller_mst") or ""
        seller_addr = invoice_doc.get("vendor_address") or ""
        
        buyer_name = invoice_doc.get("buyer_name") or ""
        buyer_mst = invoice_doc.get("buyer_tax_id") or ""
        buyer_addr = invoice_doc.get("buyer_address") or ""
        
        net_amt = invoice_doc.get("net_amount") or invoice_doc.get("total_amount_before_tax") or 0.0
        vat_amt = invoice_doc.get("vat_amount") or 0.0
        raw_vat_rate = str(invoice_doc.get("vat_rate") or "").strip()
        line_items = invoice_doc.get("line_items") or []
        if not raw_vat_rate:
            item_rates = {str(it.get("vat_rate") or "").strip() for it in line_items if str(it.get("vat_rate") or "").strip()}
            if len(item_rates) == 1:
                raw_vat_rate = next(iter(item_rates))
            elif float(net_amt or 0.0) > 0 and float(vat_amt or 0.0) > 0:
                pct = round((float(vat_amt) / float(net_amt)) * 100)
                if pct in (5, 8, 10):
                    raw_vat_rate = f"{pct}%"
        vat_rate = raw_vat_rate or "Chưa xác định"
        total_amt = invoice_doc.get("total_amount") or (float(net_amt) + float(vat_amt))
        total_words = invoice_doc.get("total_in_words") or ""
        payment_method = invoice_doc.get("payment_method") or "TM/CK"
        raw_rec_status = str(invoice_doc.get("reconcile_status") or "unmatched").strip().lower()
        rec_status_vi = {
            "unmatched": "Chưa đối soát",
            "matched": "Đã khớp sao kê",
            "manual_matched": "Khớp thủ công",
            "suggested": "Gợi ý khớp",
            "ignored": "Bỏ qua",
        }.get(raw_rec_status, raw_rec_status)
        rec_status = rec_status_vi

        # ── 1. HEADER CHUNK ──
        header_text = (
            f"HÓA ĐƠN GIÁ TRỊ GIA TĂNG (GTGT): Số #{inv_no}, Ký hiệu: {inv_series}, Ngày lập: {inv_date}.\n"
            f"BÊN BÁN (NGƯỜI BÁN): {seller_name}, MST: {seller_mst}, Địa chỉ: {seller_addr}.\n"
            f"BÊN MUA (NGƯỜI MUA): {buyer_name}, MST: {buyer_mst}, Địa chỉ: {buyer_addr}.\n"
            f"Phương thức thanh toán: {payment_method}."
        )
        chunks.append({
            "id": f"chk_{doc_id}_hdr",
            "workspace_id": workspace_id,
            "kb_id": kb_id,
            "document_id": doc_id,
            "chunk_type": "header",
            "title": f"Thông tin chung HĐ #{inv_no} - {seller_name}",
            "content": header_text,
            "metadata": {
                "doc_id": doc_id,
                "invoice_number": inv_no,
                "page": page,
                "mst": seller_mst,
                "ngày": inv_date,
                "tổng": float(total_amt),
                "field_ref": "invoice_number",
                "vendor_name": seller_name,
                "buyer_name": buyer_name,
            }
        })

        # ── 2. LINE ITEM CHUNKS ──
        for idx, item in enumerate(line_items, start=1):
            line_no = item.get("line_no") or idx
            item_name = item.get("description") or item.get("name") or f"Mặt hàng {line_no}"
            unit = item.get("unit") or ""
            qty = item.get("quantity") or 1
            u_price = item.get("unit_price") or 0
            item_total = item.get("total_amount") or item.get("total_before_tax") or (float(qty) * float(u_price))
            item_vat_r = str(item.get("vat_rate") or "").strip() or vat_rate
            item_vat_a = item.get("vat_amount") or 0

            line_text = (
                f"DÒNG HÀNG #{line_no} trong HĐ #{inv_no} (Ngày {inv_date}, Người bán: {seller_name}):\n"
                f"- Tên mặt hàng/dịch vụ: {item_name}\n"
                f"- Đơn vị tính: {unit}, Số lượng: {qty}, Đơn giá: {_format_money(u_price)}\n"
                f"- Thành tiền chưa thuế: {_format_money(item_total)}, Thuế suất: {item_vat_r}, Tiền thuế: {_format_money(item_vat_a)}."
            )
            chunks.append({
                "id": f"chk_{doc_id}_li_{line_no}",
                "workspace_id": workspace_id,
                "kb_id": kb_id,
                "document_id": doc_id,
                "chunk_type": "line_item",
                "title": f"Mặt hàng #{line_no}: {item_name} (HĐ #{inv_no})",
                "content": line_text,
                "metadata": {
                    "doc_id": doc_id,
                    "invoice_number": inv_no,
                    "page": page,
                    "mst": seller_mst,
                    "ngày": inv_date,
                    "tổng": float(item_total),
                    "line_no": line_no,
                    "item_name": item_name,
                    "field_ref": f"line_item_{line_no}",
                }
            })

        # ── 3. FOOTER CHUNK ──
        footer_text = (
            f"TỔNG KẾT TÀI CHÍNH & THUẾ HÓA ĐƠN #{inv_no} (Ngày {inv_date}):\n"
            f"- Tổng tiền trước thuế (Cộng tiền hàng): {_format_money(net_amt)}\n"
            f"- Thuế suất GTGT: {vat_rate}, Tiền thuế GTGT: {_format_money(vat_amt)}\n"
            f"- TỔNG CỘNG TIỀN THANH TOÁN: {_format_money(total_amt)}\n"
            f"- Số tiền viết bằng chữ: {total_words or 'N/A'}.\n"
            f"- Đơn vị cung ứng: {seller_name} (MST: {seller_mst}).\n"
            f"- Trạng thái đối soát ngân hàng: {rec_status}."
        )
        chunks.append({
            "id": f"chk_{doc_id}_ftr",
            "workspace_id": workspace_id,
            "kb_id": kb_id,
            "document_id": doc_id,
            "chunk_type": "footer",
            "title": f"Tổng kết giá trị HĐ #{inv_no} ({_format_money(total_amt)})",
            "content": footer_text,
            "metadata": {
                "doc_id": doc_id,
                "invoice_number": inv_no,
                "page": page,
                "mst": seller_mst,
                "ngày": inv_date,
                "tổng": float(total_amt),
                "field_ref": "total_amount",
                "net_amount": float(net_amt),
                "vat_amount": float(vat_amt),
            }
        })

        return chunks

    @classmethod
    def chunk_text_document(
        cls,
        text: str,
        document_id: str,
        title: str,
        workspace_id: str,
        kb_id: Optional[str] = None,
        page_no: int = 1,
        chunk_size_words: int = 250,
        overlap_pct: float = 0.15,
    ) -> List[Dict[str, Any]]:
        """
        Cắt khúc văn bản thường (DOCX, PDF scan/digital văn bản tri thức):
        - Đoạn ~300–500 token (~200–350 từ tiếng Việt)
        - Overlap 15% để bảo toàn mạch ngữ nghĩa giữa các đoạn
        - Giữ lại tiêu đề và số trang
        """
        words = text.split()
        if not words:
            return []

        step = max(1, int(chunk_size_words * (1.0 - overlap_pct)))
        chunks = []
        chunk_idx = 1

        for i in range(0, len(words), step):
            chunk_words = words[i : i + chunk_size_words]
            chunk_content = " ".join(chunk_words)
            chunk_title = f"{title} (Đoạn {chunk_idx}, Trang {page_no})"

            chunks.append({
                "id": f"chk_{document_id}_p{page_no}_{chunk_idx}",
                "workspace_id": workspace_id,
                "kb_id": kb_id,
                "document_id": document_id,
                "chunk_type": "text_passage",
                "title": chunk_title,
                "content": chunk_content,
                "metadata": {
                    "doc_id": document_id,
                    "title": title,
                    "page": page_no,
                    "chunk_index": chunk_idx,
                    "field_ref": f"passage_{chunk_idx}",
                }
            })
            chunk_idx += 1
            if i + chunk_size_words >= len(words):
                break

        return chunks

    @classmethod
    def get_statutory_legal_chunks(cls, workspace_id: str, kb_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Các điều khoản pháp luật thuế Việt Nam chuẩn mực (Thông tư 219/2013 & Thông tư 78/2021).
        """
        return [
            {
                "id": f"legal_tt219_d15_{workspace_id}",
                "workspace_id": workspace_id,
                "kb_id": kb_id,
                "document_id": None,
                "chunk_type": "legal_clause",
                "title": "Thông tư 219/2013/TT-BTC - Điều 15: Điều kiện khấu trừ thuế GTGT đầu vào từ 20 triệu",
                "content": (
                    "Điều 15 Thông tư số 219/2013/TT-BTC (sửa đổi bổ sung bởi Thông tư 26/2015/TT-BTC):\n"
                    "Có chứng từ thanh toán không dùng tiền mặt đối với hàng hóa, dịch vụ mua vào "
                    "(bao gồm cả hàng hóa nhập khẩu) từ hai mươi triệu đồng (20.000.000 VNĐ) trở lên đã có thuế GTGT.\n"
                    "Chứng từ thanh toán không dùng tiền mặt bao gồm: Chứng từ thanh toán qua ngân hàng (Ủy nhiệm chi - UNC), "
                    "chuyển khoản từ tài khoản của bên mua sang tài khoản của bên bán mở tại các tổ chức cung ứng dịch vụ thanh toán.\n"
                    "Quy định GTGT lịch sử. Xác định riêng điều kiện chi phí được trừ TNDN."
                ),
                "metadata": {
                    "doc_id": "doc_tt219_2013",
                    "law_code": "TT219_D15",
                    "threshold_amount": 20000000,
                    "effective_from": "2014-01-01",
                    "effective_to": "2025-07-01",
                    "topic": "Ngưỡng 20 triệu thanh toán qua ngân hàng",
                    "field_ref": "legal_tt219_d15"
                }
            },
            {
                "id": f"legal_tt219_d4_k13_{workspace_id}",
                "workspace_id": workspace_id,
                "kb_id": None,
                "document_id": None,
                "chunk_type": "legal_clause",
                "title": "Thông tư 219/2013/TT-BTC - Khoản 13 Điều 4: Đối tượng không chịu thuế GTGT (Giáo dục, Đào tạo)",
                "content": (
                    "Khoản 13 Điều 4 Thông tư số 219/2013/TT-BTC quy định đối tượng không chịu thuế GTGT:\n"
                    "Dạy học, dạy nghề theo quy định của pháp luật bao gồm cả dạy ngoại ngữ, tin học; "
                    "dạy múa, hát, hội họa, nhạc, kịch, xiếc, thể dục, thể thao; nuôi dạy trẻ và dạy các nghề khác "
                    "nhằm đào tạo, bồi dưỡng nâng cao trình độ văn hóa, kiến thức chuyên môn kỹ thuật.\n"
                    "Trường hợp các cơ sở giáo dục, đào tạo thu học phí hoặc dịch vụ đào tạo thì hóa đơn áp dụng "
                    "chế độ không chịu thuế (KCT) trong phạm vi điều khoản. Số thuế bằng 0 chưa xác định được chế độ."
                ),
                "metadata": {
                    "doc_id": "doc_tt219_2013",
                    "law_code": "TT219_D4_K13",
                    "effective_from": "2014-01-01",
                    "effective_to": "2025-07-01",
                    "topic": "Học phí và đào tạo giáo dục không chịu thuế GTGT",
                    "field_ref": "legal_tt219_d4_k13"
                }
            },
            {
                "id": f"legal_tt78_d9_{workspace_id}",
                "workspace_id": workspace_id,
                "kb_id": None,
                "document_id": None,
                "chunk_type": "legal_clause",
                "title": "Thông tư 78/2021/TT-BTC - Điều 9: Xử lý hóa đơn điện tử có sai sót",
                "content": (
                    "Điều 9 Thông tư số 78/2021/TT-BTC hướng dẫn xử lý hóa đơn điện tử có sai sót:\n"
                    "1. Trường hợp sai sót về tên, địa chỉ của người mua nhưng không sai mã số thuế, các nội dung khác không sai sót "
                    "thì người bán gửi thông báo mẫu 04/SS-HĐĐT cho cơ quan thuế và không phải lập lại hóa đơn.\n"
                    "2. Trường hợp có sai sót về mã số thuế, số tiền ghi trên hóa đơn, sai về thuế suất, tiền thuế hoặc hàng hóa ghi trên hóa đơn "
                    "không đúng quy cách, chất lượng thì có thể lựa chọn một trong hai cách:\n"
                    "  - Cách 1: Người bán lập hóa đơn điện tử điều chỉnh hóa đơn đã lập có sai sót.\n"
                    "  - Cách 2: Người bán lập hóa đơn điện tử mới thay thế cho hóa đơn điện tử có sai sót."
                ),
                "metadata": {
                    "doc_id": "doc_tt78_2021",
                    "law_code": "TT78_D9",
                    "effective_from": "2022-07-01",
                    "effective_to": "2026-07-01",
                    "topic": "Xử lý hóa đơn điện tử sai sót trước 01/07/2026 (Điều chỉnh / Thay thế)",
                    "field_ref": "legal_tt78_d9"
                }
            },
            {
                "id": f"legal_luat48_nd181_tt69_5m_{workspace_id}",
                "workspace_id": workspace_id,
                "kb_id": None,
                "document_id": None,
                "chunk_type": "legal_clause",
                "title": "Luật Thuế GTGT 48/2024/QH15, Điều 26 NĐ 181/2025/NĐ-CP & TT 69/2025/TT-BTC (Từ 01/07/2025): Ngưỡng 5 triệu VNĐ & Cộng dồn cùng ngày",
                "content": (
                    "Từ ngày 01/07/2025, theo Luật Thuế GTGT số 48/2024/QH15, Điều 26 Nghị định 181/2025/NĐ-CP và Thông tư 69/2025/TT-BTC:\n"
                    "1. Cơ sở kinh doanh phải có chứng từ thanh toán không dùng tiền mặt đối với hàng hóa, dịch vụ mua vào (bao gồm cả hàng hóa nhập khẩu) "
                    "có giá trị từ 05 triệu đồng trở lên ĐÃ BAO GỒM THUẾ GTGT.\n"
                    "2. Quy tắc cộng dồn: Nếu cùng một người mua (trong workspace) mua nhiều lần trong cùng một ngày của cùng một người bán (cùng MST), "
                    "mỗi hóa đơn dưới 5 triệu đồng nhưng tổng giá trị thanh toán trong ngày từ 05 triệu đồng trở lên thì vẫn bắt buộc phải có chứng từ thanh toán không dùng tiền mặt.\n"
                    "3. Chứng từ nộp tiền mặt trực tiếp vào tài khoản ngân hàng của bên bán KHÔNG được công nhận là thanh toán không dùng tiền mặt."
                ),
                "metadata": {
                    "doc_id": "doc_luat48_nd181_2025",
                    "law_code": "LUAT48_ND181_D26",
                    "threshold_amount": 5000000,
                    "effective_from": "2025-07-01",
                    "effective_to": "2026-06-20",
                    "topic": "Ngưỡng 5 triệu VNĐ khấu trừ thuế GTGT từ 01/07/2025 và cộng dồn cùng ngày",
                    "field_ref": "legal_luat48_nd181_tt69_5m"
                }
            },
            {
                "id": f"legal_luat48_kct_vs_0pct_{workspace_id}",
                "workspace_id": workspace_id,
                "kb_id": None,
                "document_id": None,
                "chunk_type": "legal_clause",
                "title": "Luật Thuế GTGT 48/2024/QH15 (Khoản 13 Điều 5 & Điều 9): Phân biệt Không chịu thuế (KCT) và Thuế suất 0%",
                "content": (
                    "Pháp luật thuế GTGT tách biệt rõ hai chế độ pháp lý khác nhau:\n"
                    "- Đối tượng KHÔNG CHỊU THUẾ (KCT): Hoạt động dạy học, dạy nghề, đào tạo thuộc diện không chịu thuế GTGT theo Khoản 13 Điều 5 Luật 48/2024/QH15 "
                    "(giai đoạn trước 01/07/2025 áp dụng Khoản 13 Điều 4 Thông tư 219/2013/TT-BTC). Hóa đơn KCT không kê khai thuế suất 0% và không được khấu trừ/hoàn thuế GTGT đầu vào tương ứng.\n"
                    "- Thuế suất 0%: Áp dụng cho hàng hóa, dịch vụ xuất khẩu đủ điều kiện tại Điều 9 Luật 48/2024/QH15 và được khấu trừ/hoàn thuế GTGT đầu vào."
                ),
                "metadata": {
                    "doc_id": "doc_luat48_2024",
                    "law_code": "LUAT48_KCT_VS_0PCT",
                    "effective_from": "2025-07-01",
                    "effective_to": None,
                    "topic": "Phân biệt Không chịu thuế (KCT) giáo dục và thuế suất 0% xuất khẩu",
                    "field_ref": "legal_luat48_kct_vs_0pct"
                }
            },
            {
                "id": f"legal_nd144_2026_deferred_{workspace_id}",
                "workspace_id": workspace_id,
                "kb_id": None,
                "document_id": None,
                "chunk_type": "legal_clause",
                "title": "Nghị định 144/2026/NĐ-CP (Điều 4, từ 20/06/2026): Thanh toán trả chậm, trả góp cho ngưỡng 5 triệu VNĐ",
                "content": (
                    "Từ ngày 20/06/2026, Điều 4 Nghị định 144/2026/NĐ-CP hướng dẫn bổ sung trường hợp mua hàng hóa, dịch vụ theo phương thức trả chậm, trả góp "
                    "từ 05 triệu đồng trở lên: Khi chưa đến hạn thanh toán ghi trên hợp đồng/phụ lục, doanh nghiệp tạm được kê khai khấu trừ dựa trên hợp đồng trả chậm; "
                    "nếu đến thời điểm thanh toán theo hợp đồng mà vẫn chưa có chứng từ thanh toán không dùng tiền mặt thì phải điều chỉnh giảm số thuế GTGT đã khấu trừ."
                ),
                "metadata": {
                    "doc_id": "doc_nd144_2026",
                    "law_code": "ND144_2026_D4",
                    "threshold_amount": 5000000,
                    "effective_from": "2026-06-20",
                    "effective_to": None,
                    "topic": "Quy định trả chậm trả góp theo NĐ 144/2026/NĐ-CP",
                    "field_ref": "legal_nd144_2026_deferred"
                }
            },
            {
                "id": f"legal_nd320_tt20_cit_5m_{workspace_id}",
                "workspace_id": workspace_id,
                "kb_id": None,
                "document_id": None,
                "chunk_type": "legal_clause",
                "title": "Luật Thuế TNDN 67/2025/QH15, Nghị định 320/2025/NĐ-CP & TT 20/2026/TT-BTC (Từ 15/12/2025): Ngưỡng 5 triệu VNĐ chi phí được trừ TNDN",
                "content": (
                    "Thuế Thu nhập Doanh nghiệp (TNDN) có mốc hiệu lực riêng từ ngày 15/12/2025 theo Nghị định 320/2025/NĐ-CP (hướng dẫn Luật 67/2025/QH15) và Thông tư 20/2026/TT-BTC:\n"
                    "- Giao dịch phát sinh trước ngày 15/12/2025 áp dụng ngưỡng 20 triệu đồng.\n"
                    "- Giao dịch phát sinh từ ngày 15/12/2025 trở đi áp dụng ngưỡng 05 triệu đồng (tính theo hóa đơn hoặc cộng dồn mua cùng ngày của cùng một người bán) "
                    "phải có chứng từ thanh toán không dùng tiền mặt mới được tính vào chi phí được trừ khi xác định thu nhập chịu thuế TNDN."
                ),
                "metadata": {
                    "doc_id": "doc_nd320_tt20_2026",
                    "law_code": "ND320_TT20_CIT_5M",
                    "threshold_amount": 5000000,
                    "effective_from": "2025-12-15",
                    "effective_to": None,
                    "topic": "Ngưỡng 5 triệu VNĐ chi phí được trừ thuế TNDN từ 15/12/2025",
                    "field_ref": "legal_nd320_tt20_cit_5m"
                }
            },
            {
                "id": f"legal_luat108_nd254_tt91_einvoice_{workspace_id}",
                "workspace_id": workspace_id,
                "kb_id": None,
                "document_id": None,
                "chunk_type": "legal_clause",
                "title": "Luật Quản lý thuế 108/2025/QH15, Nghị định 254/2026/NĐ-CP & TT 91/2026/TT-BTC (Từ 01/07/2026): Quy định Hóa đơn điện tử mới",
                "content": (
                    "Chế độ hóa đơn điện tử được chia theo mốc ngày lập hóa đơn:\n"
                    "- Trước 01/07/2026: Áp dụng Nghị định 123/2020/NĐ-CP, Nghị định 70/2025/NĐ-CP và Thông tư 78/2021/TT-BTC.\n"
                    "- Từ 01/07/2026 trở đi: Áp dụng Luật Quản lý thuế 108/2025/QH15, Nghị định 254/2026/NĐ-CP và Thông tư 91/2026/TT-BTC."
                ),
                "metadata": {
                    "doc_id": "doc_nd254_tt91_2026",
                    "law_code": "ND254_TT91_EINVOICE",
                    "effective_from": "2026-07-01",
                    "effective_to": None,
                    "topic": "Chế độ hóa đơn điện tử NĐ 254/2026 & TT 91/2026 từ 01/07/2026",
                    "field_ref": "legal_luat108_nd254_tt91_einvoice"
                }
            }
        ]
