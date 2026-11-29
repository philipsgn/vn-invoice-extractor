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
2. **Phát bài đúng thứ tự `AB`/`BA` trong `rq3_schedule.json` qua cùng HTTP origin**:
   - Điều kiện **Control A**: mở `http://127.0.0.1:5000/pilot/rq3/control/P0X` (hoặc tệp HTML offline), bấm giờ, mở/đọc tài liệu tham chiếu (chỉ đếm lượt tra cứu nguồn) và tải `P0X_control.json`.
   - Điều kiện **Treatment B**: bắt buộc mở **`http://127.0.0.1:5000/pilot/rq3/treatment/P0X`** (cùng HTTP origin với Inspector để đồng bộ `localStorage`, KHÔNG mở qua `file://`), đăng nhập VNExtract (`p0x@vnextract.pilot.vn`), rà soát từng claim bằng Focus Pulse, chọn **Phán quyết 3 lớp (`Supported`/`Contradicted`/`Unverified`)** + trạng thái rà soát (`confirmed`/`needs_edit`/`dismissed`), và tải `P0X_treatment.json`.
3. **Gom đủ toàn bộ bài nộp (`8/8` người · `128/128` lượt) vào `submissions/` và chấm tự động**:
   ```powershell
   python scripts/eval_rq3_user_study.py score-pilot --manifest "pilot\rq3_heldout_v22\pilot_manifest_organizer.json" --submissions-dir "pilot\rq3_heldout_v22\submissions" --pilot-db "data\pilot_rq3.db" --output "pilot\rq3_heldout_v22\rq3_empirical_summary.json"
   ```
