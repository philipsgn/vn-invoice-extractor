# Giao thức Thực nghiệm Người dùng RQ3 — SP27AI28 Workslop Guard

Tài liệu này mô tả thiết kế thực nghiệm có kiểm soát (within-subject crossover với cân bằng thứ tự **Latin Square**) nhằm đo tác động thực tế của **Workslop Guard Split-View Inspector** lên tốc độ rà soát, tỷ lệ lỗi còn sót và độ tin cậy của người duyệt (`reviewer`).

---

## 1. Thiết kế Thí nghiệm & Quy tắc Chống Học Vẹt (`Within-Subject Crossover`)

- **Số lượng người tham gia**: `N = 6` đến `10` người duyệt (kế toán, kiểm toán nội bộ hoặc sinh viên năm cuối chuyên ngành Kế toán/Kiểm toán).
- **Cặp điều kiện so sánh**:
  - **Control (`A` — Rà soát truyền thống)**: Đọc tài liệu nháp song song tập tài liệu tham chiếu gốc không có gợi ý verdict (`Supported`/`Contradicted`/`Unverified`) hay Focus Pulse định vị.
  - **Treatment (`B` — Workslop Guard Inspector)**: Sử dụng Split-View Inspector của VNExtract (Fast Offline BM25, 3 verdict badge, Focus Pulse BBox / ô bảng / đoạn trích dẫn, và phiếu xác nhận `confirmed`/`needs_edit`/`dismissed`).
- **Phân bổ kịch bản tương đương & Latin Square**:
  - Rút 16 kịch bản từ phân tập `test` của `WorkplaceFactBench-VN`. Mỗi bộ có tám kịch bản, hai kịch bản cho mỗi miền. Lịch xuất cơ cấu verdict để người tổ chức kiểm tra độ khó trước khi khóa thiết kế.
  - Cân bằng đồng thời thứ tự (`AB` hoặc `BA`) và bộ được gán cho Control (`Set_X` hoặc `Set_Y`). Với 8 người, mỗi tổ hợp có 2 người. Với 6 hoặc 10 người, cỡ nhóm chênh tối đa 1, còn thứ tự và bộ gán Control vẫn cân bằng. Dùng seed `20261129` để tái lập phân bổ.
  - **Bất biến**: Không bao giờ cho cùng một người duyệt xem lại cùng một kịch bản hay cùng một `source_family` giữa `A` và `B`.

---

## 2. Biến Đo lường Chính (`Metrics`)

1. **Thời gian soát xét trung bình (`triage_time_sec` / kịch bản)**: Bấm giờ từ lúc mở bản nháp đến khi hoàn tất quyết định cuối cùng.
2. **Tỷ lệ lỗi còn sót (`missed_error_rate` = FN / tổng lỗi thực tế)**: Tỷ lệ claim `Contradicted` hoặc thiếu căn cứ trọng yếu mà người duyệt bỏ qua không gắn cờ.
3. **Tỷ lệ báo động nhầm (`false_alarm_rate` = FP / tổng claim đúng)**: Tỷ lệ claim `Supported` bị người duyệt sửa nhầm thành sai.
4. **Độ đồng thuận giữa hai người gán nhãn / duyệt độc lập (`Cohen's Kappa`)**: Đo trên tập con chéo `20%` kịch bản được chấm bởi ít nhất 2 người độc lập.
5. **Số thao tác di chuyển / tìm kiếm (`nav_clicks`)** và điểm tải nhận thức **NASA-TLX rút gọn (1–7)**.

---

## 3. Thực thi & Phân tích Số liệu

Sử dụng công cụ [`scripts/eval_rq3_user_study.py`](../../scripts/eval_rq3_user_study.py):

```powershell
# 1. Sinh lịch phân công Latin Square cho 8 người duyệt từ tập test 120 kịch bản
python scripts/eval_rq3_user_study.py generate-schedule --participants 8 --scenarios-per-set 8 --output rq3_schedule.json

# 2. Chạy tính toán thống kê ghép cặp + Cohen's Kappa trên log người dùng (hoặc --dry-run mẫu)
python scripts/eval_rq3_user_study.py analyze --dry-run
```

Analyzer tính chênh lệch Treatment − Control ở cấp người tham gia. Tỷ lệ bỏ sót và báo động nhầm dùng tổng số lần tương ứng chia tổng số cơ hội của từng người trong từng điều kiện. Báo cáo hiển thị số cặp đủ dữ liệu cho mỗi tỷ lệ. Cohen’s κ trả về `null` khi cả hai tập nhãn đều chỉ có cùng một lớp. Log dry-run là dữ liệu mô phỏng.

---

## 4. Giới hạn Cỡ mẫu (Bắt buộc Ghi vào Báo cáo Khóa luận)

- Với `N = 6–10` người duyệt và dữ liệu kịch bản tổng hợp/ẩn danh, các chỉ số độ lệch chuẩn và kiểm định ghép cặp (Wilcoxon signed-rank / paired difference) phản ánh xu hướng pilot định hướng triển khai; không suy diễn tổng quát hóa thống kê cho mọi doanh nghiệp nếu chưa mở rộng cỡ mẫu pilot thực tế.
