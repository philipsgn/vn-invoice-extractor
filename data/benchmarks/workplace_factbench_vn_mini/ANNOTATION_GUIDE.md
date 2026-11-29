# WorkplaceFactBench-VN mini — Hướng dẫn Gán nhãn & Quy chuẩn Dữ liệu (v1.0)

**WorkplaceFactBench-VN mini** là bộ benchmark tổng hợp (synthetic) đại diện cho bài toán kiểm chứng dữ liệu doanh nghiệp tiếng Việt (SP27AI28 — ADR-031), phục vụ đánh giá **RQ1 (Verdict Accuracy, Macro-F1, Micro-F1, Evidence Localization)** và **RQ2 (Latency, Review Triage Time, Peak RSS trên CPU mục tiêu)**.

---

## 1. Quy tắc Phân chia Split & Chống Rò rỉ (`source_family`)

- Tập dữ liệu gồm hai phân tập `dev` và `test`.
- Mỗi kịch bản (`scenario`) bắt buộc khai báo trường `source_family` phản ánh nguồn dữ liệu/mẫu chứng từ gốc.
- **Bất biến**: Tập hợp `source_family` giữa `dev` và `test` **không được giao nhau** (`dev_families ∩ test_families = ∅`). Điều này đảm bảo kết quả kiểm thử trên `test` không bị rò rỉ cấu trúc bảng hoặc cụm từ từ `dev`.

---

## 2. Nhãn Phán quyết 3 Lớp (`gold_verdict`)

Mỗi phát biểu nguyên tử (`claim`) trong tài liệu nháp (`draft_document.text`) được gán đúng 1 nhãn trong 3 lớp:

1. **`Supported`**:
   - Giá trị số học, đơn vị tiền tệ/tỷ lệ (`VND`, `USD`, `%`, `pp`), dấu âm/dương, thực thể định danh (`Khu vực 1`, `Chi nhánh 1`, `Dự án 1`) và kỳ kế toán (`Q1/2026`, `Năm 2026`, `07/2026`) khớp hoàn toàn với ít nhất 1 đơn vị bằng chứng (`evidence_unit`) trong tập tài liệu tham chiếu đã khóa (`source_version`), và không có bằng chứng đối nghịch trực tiếp.
2. **`Contradicted`**:
   - Tìm thấy bằng chứng khớp thực thể, chỉ tiêu và kỳ trong tài liệu tham chiếu đã khóa nhưng mâu thuẫn trực tiếp về:
     - Giá trị số (`NUMERIC_MISMATCH`)
     - Điểm phần trăm vs phần trăm (`PERCENT_VS_PP_MISMATCH`: `%` vs `pp`)
     - Đơn vị tiền tệ (`CURRENCY_MISMATCH`: `VND` vs `USD`)
     - Dấu dương/âm (`SIGN_MISMATCH`: `+` vs `-`)
     - Quy định/ngưỡng nghiệp vụ (ví dụ: ngưỡng 5 triệu VND theo NĐ 181/320 vs 20 triệu VND cũ)
3. **`Unverified`**:
   - Thiếu bằng chứng khớp thực thể/chỉ tiêu/kỳ trong tài liệu tham chiếu đã khóa (`INSUFFICIENT_EVIDENCE`, không gắn `gold_source_doc_id` và `gold_locator_kind = null`), **HOẶC**
   - Tồn tại hai đơn vị bằng chứng đối nghịch nhau ngay trong tập tham chiếu cho cùng một chỉ tiêu/kỳ (`CONFLICTING_EVIDENCE`).

---

## 3. Quy tắc Gán nhãn Bằng chứng & Khóa Phiên bản (`source_version`)

- Mọi tài liệu tham chiếu trong `reference_documents` khai báo `source_version >= 1`.
- Bộ đánh giá (`scripts/eval_workplace_factbench.py`) phải khóa đúng `source_version` được chỉ định khi lập chỉ mục và tạo `reference_manifest` cho `verification_runs`.
- Trường `gold_locator_kind` sử dụng một trong các giá trị chuẩn của `EvidenceStore`:
  - `table_cell`: ô bảng có cấu trúc (`tables`) hoặc dòng hàng hóa (`line_items`)
  - `paragraph`: đoạn văn bản có offset Unicode half-open `[start, end)` (`pages` / `paragraphs`)
  - `bbox`: vùng tọa độ chuẩn hóa `bbox_0_1000` trên ảnh/PDF (`entities_bbox`)
  - `field`: trường định danh có cấu trúc không có tọa độ ảnh
  - `null`: khi `gold_verdict == "Unverified"` với `INSUFFICIENT_EVIDENCE`
