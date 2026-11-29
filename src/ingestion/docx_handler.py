# -*- coding: utf-8 -*-
"""
DOCX Handler - Extracts text paragraphs and structured tables from DOCX files
for regulatory and compliance knowledge ingestion (Knowledge-Base branch).
Does NOT force financial invoice schema onto prose documents.
"""
import io
from typing import Dict, Any, List

class DocxHandler:
    @staticmethod
    def parse_docx(file_bytes: bytes) -> Dict[str, Any]:
        """
        Parses DOCX bytes into paragraphs and table structures.
        """
        try:
            import docx
            doc = docx.Document(io.BytesIO(file_bytes))
        except ImportError:
            raise RuntimeError("Thư viện 'python-docx' chưa được cài đặt.")
        except Exception as e:
            raise ValueError(f"Không thể đọc file DOCX: {e}")

        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        
        tables_data = []
        for table_idx, table in enumerate(doc.tables):
            table_rows = []
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    table_rows.append(cells)
            if table_rows:
                tables_data.append({
                    "table_index": table_idx + 1,
                    "rows_count": len(table_rows),
                    "rows": table_rows
                })

        full_text = "\n\n".join(paragraphs)

        return {
            "document_type": "docx_knowledge",
            "paragraphs_count": len(paragraphs),
            "tables_count": len(tables_data),
            "paragraphs": paragraphs,
            "tables": tables_data,
            "full_text": full_text
        }
