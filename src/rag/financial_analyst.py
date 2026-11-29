# -*- coding: utf-8 -*-
"""
financial_analyst.py
======================================================
VNExtract 2-Level Natural-Language Data Analyst Engine.
Generates clear, plain-Vietnamese executive summaries for accountants & directors
across invoices, XML HDDT, contracts, bank vouchers, warehouse slips, and tax docs.
======================================================
"""
import json
import re
from datetime import datetime
from typing import Dict, Any, List, Optional


def _format_currency(val) -> str:
    try:
        f = float(val or 0)
        return f"{f:,.0f} đ".replace(",", ".")
    except (ValueError, TypeError):
        return f"{val} đ"


def _unwrap_val(obj, default=""):
    if isinstance(obj, dict) and "value" in obj:
        return obj["value"] if obj["value"] is not None else default
    return obj if obj is not None else default


def _is_post_july_2025(date_str: str) -> bool:
    if not date_str:
        return True
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            dt = datetime.strptime(str(date_str).strip()[:10], fmt)
            return dt >= datetime(2025, 7, 1)
        except ValueError:
            continue
    return True


def classify_expense_category(line_items: List[Dict[str, Any]], raw_text: str = "") -> str:
    parts = []
    for it in (line_items or []):
        if isinstance(it, dict):
            parts.append(str(_unwrap_val(it.get("item_name") or it.get("description") or it.get("name"), "")))
    all_text = (" ".join(parts) + " " + (raw_text or "")).lower()

    if any(k in all_text for k in ["học phí", "đào tạo", "khóa học", "giáo dục", "học kỳ", "tuition"]):
        return "Chi phí Đào tạo & Giáo dục"
    if any(k in all_text for k in ["tiếp khách", "ăn uống", "nhà hàng", "coffee", "ẩm thực", "chocolate", "chả lụa"]):
        return "Chi phí Tiếp khách, Thực phẩm & Hội nghị"
    if any(k in all_text for k in ["phần mềm", "hosting", "cloud", "license", "máy tính", "máy chiếu", "dây mạng", "router", "domain"]):
        return "Chi phí Công nghệ, Hạ tầng IT & Thiết bị"
    if any(k in all_text for k in ["văn phòng phẩm", "giấy in", "bút", "mực in", "bìa lá", "phong bì", "đục lỗ"]):
        return "Chi phí Văn phòng phẩm & Vật tư"
    if any(k in all_text for k in ["xăng", "vé xe", "vé máy bay", "taxi", "grab", "công tác", "logistics", "vận chuyển"]):
        return "Chi phí Vận chuyển & Công tác phí"
    if any(k in all_text for k in ["thuê nhà", "mặt bằng", "văn phòng", "kho bãi"]):
        return "Chi phí Thuê mặt bằng"
    if any(k in all_text for k in ["thép", "xi măng", "sơn nội thất", "ống nước", "dây cáp"]):
        return "Chi phí Vật tư Xây dựng & Sản xuất"
    return "Chi phí Hàng hóa & Dịch vụ Doanh nghiệp"


def generate_financial_audit_report(invoice_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Produces both structured audit flags and a plain-Vietnamese Data Analyst narrative
    ('executive_summary') suitable for accountants and executives.
    """
    if (
        invoice_data.get("document_type") in ("docx_knowledge", "pdf_knowledge")
        or invoice_data.get("doc_category") in ("docx_knowledge", "pdf_knowledge")
        or str(invoice_data.get("invoice_type", "")).upper() == "TAI_LIEU_NOI_BO"
    ):
        raw = invoice_data.get("raw_json") or {}
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                raw = {}
        raw = raw if isinstance(raw, dict) else {}
        paragraphs = raw.get("paragraphs") or []
        tables = raw.get("tables") or []
        page_count = int(raw.get("page_count") or 0)
        text = str(raw.get("full_text") or " ".join(str(p) for p in paragraphs)).strip()
        preview = " ".join(text.split())[:280]
        title = str(invoice_data.get("filename") or "Tài liệu nội bộ")
        scope_part = f"{page_count} trang, {len(paragraphs)} đoạn văn" if page_count > 0 else f"{len(paragraphs)} đoạn văn và {len(tables)} bảng biểu"
        summary = (
            f"Tài liệu tri thức “{title}” gồm {scope_part}. "
            + (f"Nội dung chính: {preview}" if preview else "Tài liệu chưa có đoạn văn bản để tóm tắt.")
        )
        return {
            "document_type": invoice_data.get("document_type") or "docx_knowledge",
            "page_count": page_count,
            "paragraphs_count": len(paragraphs),
            "tables_count": len(tables),
            "audit_flags": [],
            "recommendations": [],
            "risk_level": "NOT_APPLICABLE",
            "risk_score": 0.0,
            "executive_summary": summary,
        }

    inv_obj = invoice_data.get("invoice") or {}
    seller_obj = invoice_data.get("seller") or {}
    buyer_obj = invoice_data.get("buyer") or {}

    invoice_no = str(_unwrap_val(invoice_data.get("invoice_number") or inv_obj.get("number"), "") or "").strip()
    invoice_date = str(_unwrap_val(invoice_data.get("invoice_date") or inv_obj.get("date"), "") or "").strip()
    inv_type = str(_unwrap_val(invoice_data.get("invoice_type") or inv_obj.get("type"), "HOA_DON_GTGT") or "HOA_DON_GTGT").upper()

    seller_name = str(_unwrap_val(invoice_data.get("vendor_name") or seller_obj.get("name"), "") or "Chưa rõ đối tác").strip()
    seller_tax = str(_unwrap_val(invoice_data.get("vendor_tax_id") or seller_obj.get("tax_code"), "") or "").strip()
    buyer_name = str(_unwrap_val(invoice_data.get("buyer_name") or buyer_obj.get("name"), "") or "").strip()

    def _to_f(v):
        try:
            return float(_unwrap_val(v, 0.0) or 0.0)
        except (ValueError, TypeError):
            return 0.0

    total = _to_f(invoice_data.get("total_amount") or inv_obj.get("total_amount"))
    net = _to_f(invoice_data.get("net_amount") or inv_obj.get("subtotal"))
    vat = _to_f(invoice_data.get("vat_amount") or inv_obj.get("vat_amount"))
    line_items = invoice_data.get("line_items") or invoice_data.get("items") or []
    n_items = len(line_items)

    category = classify_expense_category(line_items, f"{seller_name} {invoice_data.get('filename', '')}")

    audit_flags = []
    recommendations = []
    risk_level = "LOW"
    risk_score = 0.10

    is_invoice_like = inv_type in ("HOA_DON_GTGT", "HOA_DON_BAN_HANG", "HOA_DON_XML", "GTGT", "BAN_HANG")

    from src.rules.rule_pack import evaluate_vat_input_non_cash
    has_bank_proof = bool(
        invoice_data.get("bank_payment_confirmed")
        or invoice_data.get("non_cash_verified")
    )
    pm_lower = str(invoice_data.get("payment_method") or "").lower()
    is_cash_dep = ("nop tien mat" in pm_lower) or ("nộp tiền mặt" in pm_lower)
    rule_eval = (invoice_data.get("rule_evaluation") or evaluate_vat_input_non_cash(
        total_amount=total,
        invoice_date=invoice_date or None,
        has_valid_non_cash_proof=has_bank_proof,
        is_cash_deposit_excluded=is_cash_dep,
    )) if is_invoice_like else {
        "rule_id": "VAT_INPUT_NON_CASH",
        "version": None,
        "legal_basis": "Chứng từ không thuộc nhóm hóa đơn GTGT/bán hàng",
        "threshold_vnd": None,
        "status": "PASS",
        "requires_non_cash": False,
        "non_cash_verified": True,
        "message": "",
    }
    law_ref = rule_eval.get("legal_basis") or "Luật 48/2024/QH15, NĐ 181/2025/NĐ-CP & TT 69/2025/TT-BTC"
    threshold_vnd = rule_eval.get("threshold_vnd")
    requires_non_cash = bool(rule_eval.get("requires_non_cash"))

    if is_invoice_like and rule_eval.get("status") == "NEEDS_REVIEW":
        audit_flags.append({
            "type": "REGULATORY_COMPLIANCE",
            "severity": "WARNING",
            "title": "Thiếu ngày lập để xác định phiên bản ngưỡng không dùng tiền mặt",
            "detail": rule_eval.get("message") or "Cần kiểm tra ngày và dữ liệu hóa đơn để áp dụng đúng quy tắc."
        })
        recommendations.append("Bổ sung/xác minh ngày lập hóa đơn để xác định đúng phiên bản luật áp dụng (không suy đoán theo ngày máy).")
    elif is_invoice_like and requires_non_cash and not rule_eval.get("non_cash_verified"):
        thresh_txt = f"{int(threshold_vnd // 1_000_000)} triệu" if threshold_vnd else "ngưỡng quy định"
        audit_flags.append({
            "type": "REGULATORY_COMPLIANCE",
            "severity": "WARNING",
            "title": f"Yêu cầu chứng từ thanh toán không dùng tiền mặt (>= {thresh_txt})",
            "detail": rule_eval.get("message") or f"Giá trị {_format_currency(total)} đạt ngưỡng {thresh_txt} bắt buộc có chứng từ thanh toán không dùng tiền mặt theo {law_ref}."
        })
        recommendations.append(f"Bổ sung Ủy nhiệm chi / chứng từ thanh toán không dùng tiền mặt hợp lệ theo {law_ref} để đủ điều kiện khấu trừ thuế.")

    math_diff = abs((net + vat) - total) if (net > 0 or vat > 0) and total > 0 else 0.0
    if is_invoice_like and math_diff > 1000:
        audit_flags.append({
            "type": "MATH_ANOMALY",
            "severity": "WARNING",
            "title": "Chênh lệch đối chiếu số học",
            "detail": f"Tổng tiền cộng dòng ({_format_currency(net + vat)}) lệch {_format_currency(math_diff)} so với tổng thanh toán ({_format_currency(total)})."
        })
        risk_level = "MEDIUM" if math_diff < total * 0.15 else "HIGH"
        risk_score = 0.55 if risk_level == "MEDIUM" else 0.85
        recommendations.append("Kiểm tra lại đơn giá/thuế suất từng dòng hàng hoặc hóa đơn gốc trước khi hạch toán.")

    missing_fields = []
    if not invoice_date:
        missing_fields.append("ngày lập")
    if is_invoice_like and not seller_tax:
        missing_fields.append("mã số thuế bên bán")
    if not seller_name or "Cần đối chiếu" in seller_name:
        missing_fields.append("tên đơn vị phát hành")

    if missing_fields:
        audit_flags.append({
            "type": "DOCUMENT_INTEGRITY",
            "severity": "WARNING",
            "title": "Thông tin cần soát xét thêm",
            "detail": f"Chưa nhận diện đủ {', '.join(missing_fields)}."
        })
        if risk_level == "LOW":
            risk_level = "MEDIUM"
            risk_score = 0.40

    # Build plain-Vietnamese Data Analyst Narrative by document type
    date_phrase = f" ngày {invoice_date}" if invoice_date else ""
    no_phrase = f" #{invoice_no}" if invoice_no else ""
    mst_phrase = f" (MST {seller_tax})" if seller_tax else ""

    if inv_type == "BAO_CAO_TAI_CHINH":
        raw_obj = invoice_data.get("raw_json") or {}
        if isinstance(raw_obj, str):
            try:
                raw_obj = json.loads(raw_obj)
            except (TypeError, ValueError):
                raw_obj = {}
        raw_obj = raw_obj if isinstance(raw_obj, dict) else {}
        report_kind = raw_obj.get("report_kind") or "Báo cáo Tài chính"
        metrics_parts = []
        if float(raw_obj.get("total_assets") or 0) > 0:
            metrics_parts.append(f"Tổng tài sản {_format_currency(raw_obj['total_assets'])}")
        if float(raw_obj.get("revenue") or 0) > 0:
            metrics_parts.append(f"Doanh thu thuần {_format_currency(raw_obj['revenue'])}")
        if float(raw_obj.get("net_profit") or 0) > 0:
            metrics_parts.append(f"Lợi nhuận sau thuế {_format_currency(raw_obj['net_profit'])}")
        metrics_phrase = f" — ghi nhận {', '.join(metrics_parts)}" if metrics_parts else (f" với giá trị chỉ tiêu chính {_format_currency(total)}" if total > 0 else "")
        executive_summary = (
            f"{report_kind}{date_phrase} của {seller_name}{mst_phrase}{metrics_phrase}. "
            "Không thuộc phạm vi kiểm toán thuế GTGT; kế toán và ban giám đốc có thể dùng Trợ lý AI để đối chiếu chỉ tiêu giữa các kỳ."
        )
        audit_flags = []
        risk_level = "LOW"
        risk_score = 0.05
    elif inv_type == "HOP_DONG_BAO_GIA":
        executive_summary = (
            f"Hợp đồng / Báo giá{no_phrase}{date_phrase} với đối tác {seller_name}{mst_phrase}"
            + (f", tổng giá trị cam kết {_format_currency(total)}." if total > 0 else ".")
            + " Cần lưu theo dõi tiến độ nghiệm thu và đối chiếu hóa đơn khi thanh toán."
        )
    elif inv_type == "UY_NHIEM_CHI":
        executive_summary = (
            f"Chứng từ ngân hàng / Ủy nhiệm chi{no_phrase}{date_phrase} chuyển khoản cho {seller_name} với số tiền {_format_currency(total)}. "
            "Hợp lệ làm căn cứ thanh toán không dùng tiền mặt khi đối soát công nợ & khấu trừ thuế."
        )
    elif inv_type in ("PHIEU_KHO", "PHIEU_THU_CHI"):
        kind_lbl = "Phiếu nhập/xuất kho" if inv_type == "PHIEU_KHO" else "Phiếu thu/chi nội bộ"
        executive_summary = (
            f"{kind_lbl}{no_phrase}{date_phrase} liên quan đến {seller_name}, giá trị ghi nhận {_format_currency(total)}. "
            "Sẵn sàng đối chiếu sổ quỹ / thẻ kho theo chế độ kế toán TT 200/133."
        )
    elif inv_type == "THUE_TNCN_LUONG":
        executive_summary = (
            f"Chứng từ Thuế TNCN / Bảng lương{date_phrase} do {seller_name}{mst_phrase} chi trả"
            + (f" cho {buyer_name}" if buyer_name else "")
            + f", tổng giá trị {_format_currency(total)} (thuế khấu trừ {_format_currency(vat)})."
        )
    elif inv_type == "BANG_KE_EXCEL":
        executive_summary = (
            f"Bảng kê dữ liệu Excel gồm {n_items} dòng chi tiết với tổng giá trị {_format_currency(total)}. "
            "Có thể dùng trực tiếp để đối soát hóa đơn đầu vào hoặc kiểm tra giao dịch ngân hàng."
        )
    else:
        doc_lbl = "Hóa đơn GTGT điện tử (XML)" if inv_type == "HOA_DON_XML" else (
            "Hóa đơn bán hàng" if "BAN_HANG" in inv_type else "Hóa đơn GTGT"
        )
        items_phrase = f", gồm {n_items} mặt hàng thuộc nhóm {category.lower()}" if n_items > 0 else ""
        vat_phrase = f" (trong đó VAT {_format_currency(vat)})" if vat > 0 else ""

        if math_diff <= 1000 and not missing_fields:
            if requires_non_cash and not rule_eval.get("non_cash_verified"):
                thresh_txt = f"{int(threshold_vnd // 1_000_000)} triệu VNĐ" if threshold_vnd else "ngưỡng pháp lý"
                conclusion = (
                    f"Số liệu chi tiết khớp chính xác; cần bổ sung chứng từ thanh toán không dùng tiền mặt do giá trị đạt ngưỡng {thresh_txt} ({law_ref})."
                )
            elif requires_non_cash and rule_eval.get("non_cash_verified"):
                conclusion = f"Số học khớp 100%, đã xác minh chứng từ thanh toán không dùng tiền mặt theo {law_ref}, đủ điều kiện khấu trừ."
            else:
                conclusion = f"Số học khớp 100% và đầy đủ thông tin pháp lý theo {law_ref}, đủ điều kiện duyệt hạch toán ngay."
        elif math_diff > 1000:
            conclusion = f"Phát hiện chênh lệch {_format_currency(math_diff)} giữa tổng dòng hàng và tổng thanh toán — đề nghị kế toán mở Inspector kiểm tra lại trước khi duyệt."
        else:
            conclusion = f"Đề nghị kế toán rà soát bổ sung {', '.join(missing_fields)} trên bản gốc trước khi phê duyệt."

        executive_summary = (
            f"{doc_lbl}{no_phrase}{date_phrase} từ {seller_name}{mst_phrase}{items_phrase}, "
            f"tổng thanh toán {_format_currency(total)}{vat_phrase}. {conclusion}"
        )

    return {
        "invoice_number": invoice_no or "N/A",
        "expense_category": category,
        "requires_non_cash": requires_non_cash,
        "threshold_vnd": threshold_vnd,
        "rule_version": rule_eval.get("version"),
        "legal_basis": law_ref,
        "non_cash_status": rule_eval.get("status"),
        "risk_level": risk_level,
        "risk_score": risk_score,
        "audit_flags": audit_flags,
        "recommendations": recommendations,
        "executive_summary": executive_summary,
    }


def generate_workspace_narrative(docs: List[Dict[str, Any]]) -> str:
    """
    Generates a single plain-Vietnamese Data Analyst summary sentence for the entire Workspace
    using Regulation-Aware Rule Pack 2026.
    """
    from src.rules.rule_pack import evaluate_vat_input_non_cash

    knowledge_docs = [
        d for d in docs
        if d.get("doc_type") in ("docx_knowledge", "pdf_knowledge")
        or d.get("document_type") in ("docx_knowledge", "pdf_knowledge")
        or str(d.get("invoice_type", "")).upper() == "TAI_LIEU_NOI_BO"
    ]
    docs = [d for d in docs if d not in knowledge_docs]
    if not docs and knowledge_docs:
        return (
            f"Không gian làm việc có {len(knowledge_docs)} tài liệu tri thức nội bộ. "
            "Nội dung được lưu để tra cứu qua Trợ lý AI và không được cộng vào tổng giá trị hóa đơn."
        )
    if not docs:
        return "Không gian làm việc hiện chưa có chứng từ nào. Hãy tải lên hóa đơn, hợp đồng, ủy nhiệm chi hoặc bảng kê Excel để VNExtract phân tích tự động."

    total_docs = len(docs)
    approved = sum(1 for d in docs if d.get("status") in ("approved", "exported"))
    needs_review = sum(1 for d in docs if d.get("status") in ("needs_review", "extracted"))
    non_cash_required_count = 0
    missing_date_count = 0
    for d in docs:
        inv_type = str(d.get("invoice_type") or "HOA_DON_GTGT").upper()
        if inv_type in ("BAO_CAO_TAI_CHINH", "HOP_DONG_BAO_GIA", "UY_NHIEM_CHI", "PHIEU_KHO", "PHIEU_THU_CHI", "BANG_KE_EXCEL", "THUE_TNCN_LUONG"):
            continue
        res = d.get("rule_evaluation") or evaluate_vat_input_non_cash(
            total_amount=d.get("total_amount") or 0,
            invoice_date=d.get("invoice_date"),
            has_valid_non_cash_proof=bool(d.get("bank_payment_confirmed")),
        )
        if res.get("status") == "NEEDS_REVIEW":
            missing_date_count += 1
        elif res.get("requires_non_cash") and not res.get("non_cash_verified"):
            non_cash_required_count += 1

    total_value = sum(float(d.get("total_amount") or 0) for d in docs)

    parts = [
        f"Tổng hợp {total_docs} chứng từ với tổng giá trị {_format_currency(total_value)} ({approved} đã duyệt, {needs_review} chờ soát xét)."
    ]
    if non_cash_required_count > 0:
        parts.append(
            f"Lưu ý có {non_cash_required_count} chứng từ đạt ngưỡng bắt buộc thanh toán không dùng tiền mặt theo ngày hóa đơn "
            f"(20tr trước 01/07/2025; 5tr từ 01/07/2025) cần bổ sung chứng từ chuyển khoản."
        )
    if missing_date_count > 0:
        parts.append(f"Có {missing_date_count} chứng từ thiếu ngày lập cần rà soát để xác định đúng phiên bản luật.")
    if non_cash_required_count == 0 and missing_date_count == 0:
        if approved == total_docs:
            parts.append("Toàn bộ hồ sơ trong kỳ đều đã đạt chuẩn và sẵn sàng xuất MISA SME.NET 2024.")
        else:
            parts.append("Kế toán có thể bấm vào từng chứng từ bên dưới để xem nhận định chi tiết hoặc phê duyệt nhanh.")

    return " ".join(parts)
