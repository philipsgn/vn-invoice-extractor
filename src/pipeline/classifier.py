# -*- coding: utf-8 -*-
"""
Document Classifier - Content-Aware Document Gate based on extension, text density,
and Vietnamese enterprise/invoice domain signals.

Categories:
1. invoice_image: png, jpg, jpeg
2. invoice_pdf_scan: pdf with low text density (< 30 words per page average)
3. invoice_pdf_digital: digital pdf with clear Vietnamese invoice signals
4. enterprise_pdf: digital pdf matching non-invoice enterprise docs (Hợp đồng, BCTC, UNC, Kho, Thuế/Lương)
5. pdf_knowledge: digital pdf general text/knowledge document (JD, báo cáo nội bộ, quy chế, công văn)
6. spreadsheet: xlsx, xls, csv
7. docx_knowledge: docx
8. invoice_xml_hddt: xml (TT78)
"""
from typing import Tuple


class DocumentClassifier:
    STRONG_INVOICE_SIGNALS = (
        "hóa đơn giá trị gia tăng",
        "hoa don gia tri gia tang",
        "hóa đơn bán hàng",
        "hoa don ban hang",
        "hóa đơn điện tử",
        "hoa don dien tu",
        "vat invoice",
        "sales invoice",
        "mã của cơ quan thuế",
        "ma cua co quan thue",
    )

    SUPPORTING_INVOICE_SIGNALS = (
        "mẫu số",
        "mau so",
        "ký hiệu",
        "ky hieu",
        "mã số thuế",
        "ma so thue",
        "mst:",
        "đơn vị bán hàng",
        "don vi ban hang",
        "người mua hàng",
        "nguoi mua hang",
        "cộng tiền hàng",
        "cong tien hang",
        "tiền thuế gtgt",
        "tien thue gtgt",
        "thuế suất",
        "thue suat",
        "tổng cộng tiền thanh toán",
        "tong cong tien thanh toan",
        "hình thức thanh toán",
        "hinh thuc thanh toan",
        "thành tiền",
        "đơn giá",
    )

    @classmethod
    def score_invoice_signals(cls, text: str) -> int:
        low = (text or "").lower()
        score = 0
        for sig in cls.STRONG_INVOICE_SIGNALS:
            if sig in low:
                score += 2
        for sig in cls.SUPPORTING_INVOICE_SIGNALS:
            if sig in low:
                score += 1
        return score

    @classmethod
    def classify_pdf_text_domain(cls, text: str, filename: str = "") -> str:
        """
        Content-Aware Document Gate for digital PDFs:
        - Clear invoice signals (score >= 3) -> invoice_pdf_digital
        - Matches 5 enterprise categories -> enterprise_pdf
        - General non-invoice text (JD, policy, report) -> pdf_knowledge
        """
        inv_score = cls.score_invoice_signals(text)
        if inv_score >= 3:
            return "invoice_pdf_digital"

        try:
            from src.extractors.enterprise_doc_extractor import EnterpriseDocExtractor
            ent_cat = EnterpriseDocExtractor.detect_category(text, filename)
            if ent_cat:
                return "enterprise_pdf"
        except Exception:
            pass

        if inv_score >= 2:
            return "invoice_pdf_digital"

        return "pdf_knowledge"

    @classmethod
    def classify(cls, filename: str, file_bytes: bytes) -> Tuple[str, int]:
        """
        Classifies document and returns (doc_type, page_count).
        """
        ext = filename.rsplit(".", 1)[-1].lower().strip() if "." in filename else ""

        if ext in ("png", "jpg", "jpeg", "tiff", "bmp"):
            return "invoice_image", 1

        if ext in ("xlsx", "xls", "csv"):
            return "spreadsheet", 1

        if ext == "xml":
            return "invoice_xml_hddt", 1

        if ext == "docx":
            return "docx_knowledge", 1

        if ext == "pdf":
            try:
                import fitz  # PyMuPDF
                doc = fitz.open(stream=file_bytes, filetype="pdf")
                page_count = len(doc)
                if page_count == 0:
                    doc.close()
                    return "invoice_pdf_scan", 1

                total_words = 0
                sample_chunks = []
                for idx, page in enumerate(doc):
                    text = page.get_text("text") or ""
                    words = text.split()
                    total_words += len(words)
                    if idx < 3 and text.strip():
                        sample_chunks.append(text)

                avg_words = total_words / max(page_count, 1)
                doc.close()

                # If text density is less than 30 words per page, it is a scanned image wrapped in PDF
                if avg_words < 30:
                    return "invoice_pdf_scan", page_count

                sample_text = "\n".join(sample_chunks)
                return cls.classify_pdf_text_domain(sample_text, filename), page_count
            except Exception:
                return "invoice_pdf_scan", 1

        return "invoice_image", 1
