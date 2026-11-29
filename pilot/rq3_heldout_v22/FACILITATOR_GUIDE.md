# Hướng dẫn Tổ chức Pilot RQ3 (Blind Held-Out v2.2 Hybrid Pack)

- **Dataset**: `workplace_factbench_vn_heldout_v2.2` (`SHA-256: f124f5210c81458b61047441deeff473a7f6876f56817339c255a9fd0abc2578`)
- **Quy mô**: `8` người duyệt (`P01`–`P08`) · `8` kịch bản/bộ · `0` giao nhau mẫu gốc (`family_overlap_count = 0`)
- **Tập con chấm chéo 20% IAA**: `ho2_test_005, ho2_test_007, ho2_test_012, ho2_test_026` (tính riêng `within_control_iaa` và `within_treatment_iaa`)

## 3 Bước Vận hành Thực tế

1. **Chạy VNExtract trên DB & Storage Pilot cô lập** (không đụng `data/app.db` và `data/storage/` thật):
   ```powershell
   $env:VN_INVOICE_DB_PATH = "data\pilot_rq3.db"
   $env:VN_STORAGE_DIR = "C:\Users\TanPhat\Documents\DATA_ANALYST\DeepLearning\invoice_ocr\data\pilot_rq3_storage"
   python inference/web_app/app.py
   ```
2. **Phát bài đúng thứ tự `AB`/`BA` trong `rq3_schedule.json`**:
   - Điều kiện **Control A**: mở trực tiếp `control_packets/P0X_control.html` trên trình duyệt, bấm giờ, mở/đọc tài liệu tham chiếu (hệ thống chỉ đếm lượt tra cứu nguồn) và tải `P0X_control.json`.
   - Điều kiện **Treatment B**: mở `treatment_packets/P0X_treatment.html`, đăng nhập VNExtract (`p0x@vnextract.pilot.vn`), rà soát từng claim bằng Focus Pulse trên Split-View Inspector và tải `P0X_treatment.json` (bắt buộc lưu đủ trạng thái `confirmed`/`needs_edit`/`dismissed`, không để `pending`).
3. **Gom bài nộp vào `submissions/` và chấm tự động**:
   ```powershell
   python scripts/eval_rq3_user_study.py score-pilot --manifest "pilot\rq3_heldout_v22\pilot_manifest_organizer.json" --submissions-dir "pilot\rq3_heldout_v22\submissions" --pilot-db "data\pilot_rq3.db" --output "pilot\rq3_heldout_v22\rq3_empirical_summary.json"
   ```
