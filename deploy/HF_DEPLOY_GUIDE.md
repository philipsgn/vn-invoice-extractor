# Hướng dẫn Deploy VNExtract Miễn phí lên Hugging Face Spaces (2 vCPU · 16GB RAM · HTTPS)

Hướng dẫn triển khai **VNExtract** lên **Hugging Face Spaces (Docker SDK — Miễn phí)** để có đường dẫn HTTPS công khai chạy full AI offline (`LayoutLMv3` + `PaddleOCR` + `VietOCR`) không bị giới hạn 250MB (Vercel) hay 512MB RAM (Render Free).

---

## Bước 1: Tạo Space trên Hugging Face (2 phút)
1. Truy cập https://huggingface.co/new-space và đăng nhập.
2. Điền thông tin:
   - **Space name:** `vnextract`
   - **SDK:** chọn **Docker** $\rightarrow$ chọn mẫu **Blank**
   - **Hardware:** chọn **CPU basic · 2 vCPU · 16 GB · FREE**
   - **Visibility:** chọn **Private** (nếu dùng nội bộ doanh nghiệp) hoặc **Public** (nếu muốn demo công khai).
3. Nhấn **Create Space**.

---

## Bước 2: Cài Git LFS & Đẩy mã nguồn + 2 Bộ Model Weights (`628.5 MB`)
Trên máy Windows tại thư mục dự án `c:\Users\TanPhat\Documents\DEEPLEARNING\invoice_ocr`:

```powershell
# 1. Cài/kích hoạt Git LFS cho file trọng số model (.safetensors, .bin, .pth)
git lfs install
git lfs track "models/**/*.safetensors" "models/**/*.bin" "models/**/*.pth"

# 2. Thêm remote Hugging Face Space (thay <YOUR_HF_USER> bằng username của bạn)
git remote add hf https://huggingface.co/spaces/<YOUR_HF_USER>/vnextract

# 3. Thêm README header chuẩn HF Spaces (tạo nhánh deploy riêng hoặc thêm trực tiếp)
# Lưu ý: HF Spaces yêu cầu YAML frontmatter ở đầu README.md:
# ---
# title: VNExtract
# emoji: 📄
# colorFrom: teal
# colorTo: emerald
# sdk: docker
# app_port: 7860
# ---

# 4. Commit & Push lên Hugging Face Spaces (nhập HF Access Token có quyền Write khi được hỏi)
git push hf main
```

---

## Bước 3: Cấu hình Biến Môi trường (Secrets) trong Space Settings
Vào **Settings $\rightarrow$ Variables and secrets** của Space:
- `VNEXTRACT_ENV` = `production`
- `OMP_NUM_THREADS` = `2`
- `PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION` = `python`
- *(Tùy chọn)* `GEMINI_API_KEY` = `<key>` — Chỉ dùng nếu workspace chủ động bật công tắc **"Trợ giúp AI Cloud"** (mặc định hệ thống TẮT 100%).

---

## Bước 4: Kiểm tra Khởi động & Healthcheck
1. Theo dõi tab **Logs** trên Space (~4–6 phút cho lần build Docker đầu tiên).
2. Khi log báo `Listening at: http://0.0.0.0:7860`, truy cập:
   - Giao diện chính: `https://<YOUR_HF_USER>-vnextract.hf.space/`
   - Kiểm tra sức khỏe hệ thống: `https://<YOUR_HF_USER>-vnextract.hf.space/api/v1/health`

---

## Lưu ý Quan trọng về Dữ liệu trên Gói Miễn phí
- Space miễn phí sẽ ngủ sau 48 giờ không có truy cập và **reset ổ đĩa container khi bạn nhấn Rebuild / Push code mới**.
- Trước khi push bản cập nhật lớn, hãy chạy sao lưu dữ liệu qua `python scripts/backup.py --backup` hoặc lưu trữ file xuất MISA định kỳ về máy.
- Khi doanh nghiệp vận hành chính thức 24/7 với dữ liệu dài hạn, có thể gắn **Persistent Storage** của HF Spaces hoặc triển khai cùng `Dockerfile` / `gunicorn` này lên máy chủ Linux nội bộ của công ty.
