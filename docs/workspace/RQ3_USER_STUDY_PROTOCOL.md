# Giao thức Thực nghiệm Người dùng RQ3 — SP27AI28 Workslop Guard

Tài liệu này mô tả thiết kế thực nghiệm có kiểm soát (within-subject crossover với cân bằng thứ tự **Latin Square**) nhằm đo tác động thực tế của **Workslop Guard Split-View Inspector** lên tốc độ rà soát, tỷ lệ lỗi còn sót và độ tin cậy của người duyệt (`reviewer`).

---

## 1. Thiết kế Thí nghiệm & Quy tắc Chống Học Vẹt (`Within-Subject Crossover`)

- **Số lượng người tham gia**: `N = 6` đến `10` người duyệt (kế toán, kiểm toán nội bộ hoặc sinh viên năm cuối chuyên ngành Kế toán/Kiểm toán).
- **Cặp điều kiện so sánh**:
  - **Control (`A` — Rà soát truyền thống)**: Đọc tài liệu nháp song song tập tài liệu tham chiếu gốc không có gợi ý verdict (`Supported`/`Contradicted`/`Unverified`) hay Focus Pulse định vị.
  - **Treatment (`B` — Workslop Guard Inspector)**: Sử dụng Split-View Inspector của VNExtract (Fast Offline BM25, 3 verdict badge, Focus Pulse BBox / ô bảng / đoạn trích dẫn, và phiếu xác nhận `confirmed`/`needs_edit`/`dismissed`).
- **Phân bổ kịch bản tương đương & Latin Square**:
  - Hỗ trợ cả bộ 120 kịch bản (`workplace_factbench_vn`, 8 kịch bản/bộ, 2 kịch bản/miền × 4 miền = 16 kịch bản) lẫn tập khóa **Blind Held-Out v2.2** (`workplace_factbench_vn_heldout`, 8 kịch bản/bộ phủ đủ cả 7 miền, 24 claims/bộ, có PDF `entities_bbox`, ô bảng và ca xung đột ADR-031). Chế độ `--balance-verdicts` cân bằng số verdict (`Supported`/`Contradicted`/`Unverified`: trên Held-Out v2.2 đạt chính xác `11/4/9` ở cả hai bộ `Set_X` và `Set_Y`).
  - Cân bằng đồng thời thứ tự (`AB` hoặc `BA`) và bộ được gán cho Control (`Set_X` hoặc `Set_Y`). Với 8 người, mỗi tổ hợp có 2 người. Với 6 hoặc 10 người, cỡ nhóm chênh tối đa 1, còn thứ tự và bộ gán Control vẫn cân bằng. Dùng seed `20261129` để tái lập phân bổ.
  - **Bất biến**: Không bao giờ cho cùng một người duyệt xem lại cùng một kịch bản hay cùng một `source_family` giữa `A` và `B`; các mã hồ sơ phát cho người duyệt được ẩn bằng mã `PKT_X*`/`PKT_Y*` trong `pilot/rq3_heldout_v22/`.

---

## 2. Biến Đo lường Chính (`Metrics`)

1. **Thời gian soát xét trung bình (`triage_time_sec` / kịch bản)**: Bấm giờ từ lúc mở bản nháp đến khi hoàn tất quyết định cuối cùng.
2. **Tỷ lệ lỗi còn sót (`missed_error_rate` = FN / tổng lỗi thực tế)**: Tỷ lệ claim `Contradicted` hoặc thiếu căn cứ trọng yếu (`Unverified`) mà người duyệt bỏ qua không gắn cờ.
3. **Tỷ lệ báo động nhầm (`false_alarm_rate` = FP / tổng claim đúng)**: Tỷ lệ claim `Supported` bị người duyệt sửa nhầm thành sai.
4. **Độ đồng thuận giữa hai người gán nhãn / duyệt độc lập (`Cohen's Kappa`)**: Đo trên tập con chéo `>= 20%` kịch bản được gắn cờ `iaa_scenario_ids` (`4/16` kịch bản = `25%` trên Held-Out v2.2). Báo cáo tách riêng **`within_control_iaa`** (giữa 2 người cùng điều kiện Control `A`) và **`within_treatment_iaa`** (giữa 2 người cùng điều kiện Treatment `B`), không trộn chéo nhãn Control–Treatment làm chỉ số IAA chính (chỉ lưu `cross_condition_iaa` để đối chiếu).
5. **Số thao tác điều hướng tìm bằng chứng (`nav_clicks`)**, điểm tải nhận thức **NASA-TLX rút gọn (1–7)** và kiểm định **Wilcoxon signed-rank** ghép cặp ở cấp người tham gia. Ở cả hai điều kiện, `nav_clicks` **chỉ đếm thao tác mở/chuyển/điều hướng tới tài liệu nguồn** (mở khung tài liệu tham chiếu ở Control `A`; click link mở Inspector, nút `"Xem bằng chứng"` / `"Quay lại bản nháp"` tự động đồng bộ `localStorage` ở Treatment `B`), **không** đếm click chọn radio verdict.

---

## 3. Thực thi, Đóng gói Pilot Hybrid & Phân tích Số liệu

Sử dụng [`scripts/prepare_rq3_pilot_pack.py`](../../scripts/prepare_rq3_pilot_pack.py) và [`scripts/eval_rq3_user_study.py`](../../scripts/eval_rq3_user_study.py):

```powershell
# 1. Sinh trọn bộ Pilot Hybrid Held-Out v2.2 (8 packet Control HTML + 8 guide Treatment B + DB & Storage cô lập kèm PDF preview thật)
#    Seeder tự chặn đường dẫn app.db và từ chối ghi đè DB đã tồn tại nếu không truyền --overwrite-db
python scripts/prepare_rq3_pilot_pack.py --output-dir pilot/rq3_heldout_v22 --seed-db data/pilot_rq3.db --storage-dir data/pilot_rq3_storage

# 2. Hoặc sinh riêng lịch phân công Latin Square (tập 120 hoặc Held-Out v2.2)
python scripts/eval_rq3_user_study.py generate-schedule --participants 8 --scenarios-per-set 8 --balance-verdicts --dataset data/benchmarks/workplace_factbench_vn_heldout/scenarios.jsonl --output rq3_schedule.json

# 3. Phát bài cùng HTTP origin & xác thực người duyệt:
#    Mỗi người duyệt đăng nhập tài khoản riêng (từ pilot_credentials_organizer.json; HTML không nhúng mật khẩu)
#    Mở http://127.0.0.1:5000/pilot/rq3/treatment/P0X (ràng buộc đúng user P0X/admin, cùng origin với Inspector)
#    Trong Inspector, chọn cả Phán quyết 3 lớp (Supported / Contradicted / Unverified) và review_status != pending trước khi lưu

# 4. Chấm bài nộp thực tế (mặc định kiểm tra khớp đúng tập 8/8 người · 128/128 lượt, không thiếu/thừa lượt, không pending/ambiguous)
python scripts/eval_rq3_user_study.py score-pilot --manifest pilot/rq3_heldout_v22/pilot_manifest_organizer.json --submissions-dir pilot/rq3_heldout_v22/submissions --pilot-db data/pilot_rq3.db

# 5. Chạy kiểm thử pipeline thống kê ghép cặp + Wilcoxon + Cohen's Kappa trên fixture mô phỏng
python scripts/eval_rq3_user_study.py analyze --dry-run
```

Analyzer đối chiếu claim theo văn bản chuẩn hóa và ánh xạ `ordinal` chuẩn hóa từ DB (`1-based` → `0-based`), từ chối ngay nếu đường dẫn `--pilot-db` không tồn tại trên đĩa, bắt buộc mọi claim Treatment dưới chế độ chuẩn (`strict_complete=True`) phải có `--pilot-db` hợp lệ cùng bản ghi DB tương ứng có `review_status != pending` trước khi đọc phán quyết 3 lớp (`human_verdict` JSON hoặc thẻ `[HUMAN_VERDICT:...]`), và từ chối mọi batch thiếu/thừa lượt ngoài lịch (`missing > 0` hoặc `extra > 0`) hoặc `needs_edit` chưa gắn phán quyết 3 lớp (trừ khi truyền `--allow-incomplete`). Chênh lệch Treatment − Control được tính ở cấp người tham gia cho thời gian, lỗi còn sót, báo động nhầm, `nav_clicks`, `NASA-TLX` và kiểm định Wilcoxon signed-rank hai phía. Cohen’s κ trả về `null` khi cả hai tập nhãn đều chỉ có cùng một lớp. Log dry-run là dữ liệu mô phỏng.

---

## 4. Giới hạn Cỡ mẫu (Bắt buộc Ghi vào Báo cáo Khóa luận)

- Với `N = 6–10` người duyệt và dữ liệu kịch bản tổng hợp/ẩn danh, các chỉ số độ lệch chuẩn và kiểm định ghép cặp (Wilcoxon signed-rank / paired difference) phản ánh xu hướng pilot định hướng triển khai; không suy diễn tổng quát hóa thống kê cho mọi doanh nghiệp nếu chưa mở rộng cỡ mẫu pilot thực tế.
