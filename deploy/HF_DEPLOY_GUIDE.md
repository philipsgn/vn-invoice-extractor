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

## Bước 2: Đóng gói Nhánh `hf-space` (Git LFS + `628.51 MB` Weights) & Đẩy lên HF Spaces
Để giữ nhánh `main` trên GitHub nhẹ sạch (không chứa 628.51 MB trọng số nhị phân), dự án đã có sẵn script [`deploy/prepare_hf_deploy.ps1`](prepare_hf_deploy.ps1):

```powershell
# 1. Tạo nhánh hf-space (tự thêm YAML frontmatter + Git LFS cho models/layoutlmv3_all_in_one và models/vietocr)
.\deploy\prepare_hf_deploy.ps1 -HfUser <YOUR_HF_USER> -SpaceName vnextract

# 2. Đẩy nhánh hf-space lên Hugging Face Spaces (nhập HF Access Token có quyền Write khi được hỏi)
git push hf hf-space:main --force
```

---

## Bước 3: Cấu hình Biến Môi trường (Secrets) trong Space Settings
Vào **Settings $\rightarrow$ Variables and secrets** của Space:
- `VNEXTRACT_ENV` = `production`
- `VNEXTRACT_AUTO_SEED` = `1` *(tự nạp workspace mẫu & 5 hóa đơn demo khi container khởi động lần đầu với DB trống; đặt `0` nếu chạy Enterprise sạch)*
- `OMP_NUM_THREADS` = `2`
- `PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION` = `python`
- *(Tùy chọn)* `GEMINI_API_KEY` = `<key>` — Chỉ dùng nếu workspace chủ động bật công tắc **"Trợ giúp AI Cloud"** (mặc định hệ thống TẮT 100%).

---

## Bước 4: Bật GitHub Pages (`.github.io`) làm Landing Showcase
1. Vào **GitHub Repository $\rightarrow$ Settings $\rightarrow$ Pages**.
2. Ở mục **Build and deployment**, chọn **Deploy from a branch** $\rightarrow$ nhánh **`main`**, thư mục **`/docs`**.
3. Sau ~1 phút, trang giới thiệu tĩnh (`docs/index.html`) sẽ hoạt động tại `https://philipsgn.github.io/vn-invoice-extractor/` và liên kết trực tiếp tới Live App trên Hugging Face Spaces (`https://<YOUR_HF_USER>-vnextract.hf.space/`).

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
