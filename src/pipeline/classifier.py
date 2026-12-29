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
        "tax code",
        "invoice no",
        "vat amount",
        "grand total",
    )

    @classmethod
    def _score_invoice_parts(cls, text: str) -> Tuple[int, int]:
        low = (text or "").lower()
        strong_hits = sum(1 for sig in cls.STRONG_INVOICE_SIGNALS if sig in low)
        supporting_hits = sum(1 for sig in cls.SUPPORTING_INVOICE_SIGNALS if sig in low)
        return strong_hits, supporting_hits

    @classmethod
    def score_invoice_signals(cls, text: str) -> int:
        strong_hits, supporting_hits = cls._score_invoice_parts(text)
        return strong_hits * 2 + supporting_hits

    NON_INVOICE_DOC_MARKERS = (
        "quotation",
        "quote",
        "báo giá",
        "bao gia",
        "proforma",
        "proposal",
        "purchase order",
        "đơn đặt hàng",
        "don dat hang",
        "estimate",
        "hợp đồng",
        "hop dong",
    )

    @classmethod
    def classify_pdf_text_domain(cls, text: str, filename: str = "") -> str:
        """
        Content-Aware Document Gate for digital PDFs:
        - Strong invoice signals + supporting fields -> invoice_pdf_digital
        - Matches 5 enterprise categories -> enterprise_pdf
        - General non-invoice text (JD, policy, report, quotation without strong invoice header) -> pdf_knowledge
        """
        low = (text or "").lower()
        strong_hits, supporting_hits = cls._score_invoice_parts(low)
        inv_score = strong_hits * 2 + supporting_hits
        if (strong_hits >= 1 and inv_score >= 3) or ("invoice no" in low and supporting_hits >= 3):
            return "invoice_pdf_digital"

        try:
            from src.extractors.enterprise_doc_extractor import EnterpriseDocExtractor
            ent_cat = EnterpriseDocExtractor.detect_category(text, filename)
            if ent_cat:
                return "enterprise_pdf"
        except Exception:
            pass

        if strong_hits >= 1:
            return "invoice_pdf_digital"

        has_non_invoice_marker = any(m in low for m in cls.NON_INVOICE_DOC_MARKERS) or any(
            m in (filename or "").lower() for m in cls.NON_INVOICE_DOC_MARKERS
        )
        if inv_score >= 2 and not has_non_invoice_marker:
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
