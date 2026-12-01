# WorkplaceFactBench-VN (v1.0 — 120 Kịch bản Dữ liệu Tổng hợp) — Hướng dẫn Gán nhãn & Ablation

**WorkplaceFactBench-VN v1.0** là tập dữ liệu tổng hợp gồm **120 kịch bản** (36 `dev` / 84 `test`, ~440+ atomic claims) phục vụ đánh giá hệ thống kiểm chứng bằng chứng tiếng Việt **SP27AI28 Workslop Guard** theo **RQ1 và RQ2**.

---

## 1. Cấu trúc Phân chia & Bảo đảm Không Rò rỉ (`source_family` Disjoint)

- **`dev` (36 kịch bản)**: 9 kịch bản cho mỗi nhóm miền (`financial_report`, `tax_compliance`, `technical_ops`, `marketing_kpi`).
- **`test` (84 kịch bản)**: 21 kịch bản cho mỗi nhóm miền.
- **Quy tắc chống rò rỉ**: Mọi kịch bản mang trường `source_family` đại diện cho mẫu chứng từ gốc. Hai phân tập `dev` và `test` có `source_family` **không giao nhau** (`dev_families ∩ test_families = ∅`).
- Dữ liệu được tổng hợp và không chứa thông tin định danh; có thể sử dụng cho baseline nặng trên **Kaggle/Colab GPU** (`kaggle/kaggle-eval-sp27ai28.ipynb`).

---

## 2. Phân loại Nhãn & Cơ chế Kiểm chứng (`gold_verdict` & `error_category`)

1. **`Supported`** (`MATCH_EXACT`):
   - Giá trị, đơn vị (`VND`, `USD`, `%`, `pp`), dấu, thực thể định danh (`Chi nhánh K`, `Dự án K`, `Khu vực K`), và kỳ (`Q1..Q4/YYYY`, `Tháng MM/YYYY`, `Năm YYYY`) khớp hoàn toàn với một `evidence_unit` trong tài liệu tham chiếu đã khóa (`source_version >= 1`).
2. **`Contradicted`** với 5 dạng lỗi trọng tâm:
   - `NUMERIC_MISMATCH`: sai lệch con số (gồm biến thể tỷ vs triệu VNĐ `1,25 tỷ` vs `1.250 triệu`, hoặc sai chữ số trọng yếu).
   - `PERCENT_VS_PP_MISMATCH`: nhầm lẫn giữa phần trăm tương đối (`%`) và điểm phần trăm (`pp`).
   - `CURRENCY_MISMATCH`: nhầm lẫn đơn vị tiền tệ (`VND` vs `USD`).
   - `SIGN_MISMATCH`: đảo dấu lợi nhuận / dòng tiền / chênh lệch (`+` vs `-`).
   - `SCALE_MISMATCH`: nhầm bậc đơn vị (nghìn / triệu / tỷ).
3. **`Unverified`** với 3 tình huống:
   - `INSUFFICIENT_EVIDENCE`: thông tin không có căn cứ trong tài liệu tham chiếu (`gold_source_doc_id = null`), gồm cả trường hợp khác thực thể (`Khu vực 1` trong ref vs `Khu vực 2` trong draft) và khác kỳ (`Q1/2026` trong ref vs `Q2/2026` trong draft).
   - `CONFLICTING_EVIDENCE`: hai tài liệu tham chiếu cùng tồn tại trong `reference_manifest` nhưng đưa ra 2 con số trái ngược cho cùng một chỉ tiêu và kỳ.
   - `AMBIGUOUS_SEMANTIC`: câu khẳng định văn bản/điều khoản định tính không chứa số đo tất định (ứng viên đầu vào cho nhánh **Selective NLI** trên Kaggle/GPU).

---

## 3. Giao thức Ablation RQ2

- **RQ2 Ablation**: Chạy cùng bộ `scenarios.jsonl` và `manifest.json` (`dataset_hash` khóa cứng) dưới 3 biến thể trên `scripts/eval_workplace_factbench.py`:
  1. `--ablation full` (`BM25 + VN Unit/Scale Norm + Entity/Table/Period Alignment`)
  2. `--ablation no_unit_norm` (Bỏ chuẩn hóa bậc đơn vị `nghìn/triệu/tỷ` & kiểm tra tương thích `%`/`pp`/`VND`/`USD`)
  3. `--ablation no_table_align` (Bỏ căn chỉnh thực thể/hàng-cột/kỳ, chỉ khớp số thuần trên top hit BM25)

Pilot RQ3 đã dừng theo ADR-034; benchmark phát hành chỉ bao gồm các phép đánh giá kỹ thuật RQ1 và RQ2.
