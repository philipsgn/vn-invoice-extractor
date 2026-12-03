# Triển khai VNExtract bằng Gradio + ZeroGPU trên Hugging Face Spaces

Landing page công khai tiếp tục chạy trên GitHub Pages (`docs/`). Ứng dụng dùng Hugging Face Space với **Gradio SDK và phần cứng ZeroGPU**. Gradio làm host tương thích; toàn bộ Flask app hiện tại được mount tại `/`, giữ nguyên đăng nhập, workspace, review, export, RAG và API health. Panel Gradio/ZeroGPU nằm tại `/_zerogpu`; thao tác tài liệu vẫn đi qua Flask auth/RBAC tại `/`.

ZeroGPU hiện chỉ tương thích với Gradio SDK; tài liệu Hugging Face liệt kê Gradio 4+, PyTorch 2.8+ được hỗ trợ và Python 3.10.13 hoặc 3.12.12. Tài khoản miễn phí cần đáp ứng điều kiện hiện hành của Hugging Face; quota GPU miễn phí có giới hạn theo ngày. [ZeroGPU docs](https://huggingface.co/docs/hub/spaces-zerogpu), [Spaces overview](https://huggingface.co/docs/hub/spaces-overview)

## 1. Tạo Space

1. Tạo Space mới và chọn **Gradio → Blank**.
2. Chọn **ZeroGPU** ở phần hardware. Không chọn Static cho ứng dụng vì Static không chạy được Flask backend.
3. Tự chọn owner, tên Space, license và visibility theo tài khoản và mục đích sử dụng. Giá trị xuất hiện trong ảnh chụp chỉ là ví dụ.
4. Sau khi tạo, ghi lại Space ID và URL dạng `https://<owner>-<space-name>.hf.space/`.

## 2. Đóng gói nhánh Gradio / ZeroGPU

Từ repo `main` sạch, đã cài Git LFS và có đủ hai trọng số mô hình, chạy:

```powershell
.\deploy\prepare_hf_deploy.ps1 -HfUser "your-hf-username" -SpaceName "your-space-name"
```

Kiểm tra nhánh `hf-space` được tạo. Script cấu hình metadata `sdk: gradio`, Python 3.10.13, `deploy/hf_space_app.py`, tạo `requirements.txt` tương thích và đưa trọng số LayoutLMv3/VietOCR vào Git LFS. Script không push.

Nhánh triển khai chỉ chứa mã ứng dụng và trọng số cần chạy. Script chủ động loại dữ liệu hóa đơn, JSON trích xuất, SQLite, benchmark, Pilot RQ3, credentials, submissions, ảnh chụp giao diện và báo cáo nội bộ khỏi Space công khai. Dữ liệu dùng thật không được đưa lên Space. Space ghim Gradio 5.49.1 để tương thích `transformers==4.36.2`; dependency ZeroGPU ghim `setuptools<81` vì VietOCR/gdown còn dùng `pkg_resources` và `torchvision==0.28.0` khớp với PyTorch 2.13.0 trên ZeroGPU.

Sau khi xác nhận đúng Space và đã chọn ZeroGPU trong Settings, push:

```powershell
git push hf hf-space:main --force
```

Khi cần xác thực, dùng Hugging Face write token qua Git Credential Manager. Không lưu token trong mã nguồn hoặc gửi token qua chat.

## 3. Cấu hình biến Space

Trong **Settings → Variables and secrets**, đặt:

- `VNEXTRACT_ENV` = `production`
- `VNEXTRACT_AUTO_SEED` = `0` cho production; chỉ đặt `1` cho Space demo mới cần dữ liệu mẫu
- `VNEXTRACT_DATA_DIR` = `/data/vnextract`
- `VNEXTRACT_REQUIRE_PERSISTENT_STORAGE` = `1` trên host production có local persistent volume; app sẽ dừng nếu đường dẫn DB/tệp không nằm trên volume local có thể ghi
- `AI_WORKER_SECRET` (tùy chọn cho **v3 Stage 3 Stateless AI Worker**, **KHÔNG** đặt `DATABASE_URL` hay `SUPABASE_SERVICE_ROLE_KEY` trên HF Space): khóa HMAC-SHA256 dùng chung với Web App để kích hoạt `/api/v1/worker/health` và `/api/v1/worker/extract`
- `GEMINI_API_KEY` chỉ khi workspace chủ động bật tính năng cloud

Entrypoint tự giới hạn PyTorch ở 2 luồng và dùng ZeroGPU cho inference. Không khai báo các biến môi trường hệ thống dành riêng cho Space như `OMP_NUM_THREADS` trong Settings.

### Lưu dữ liệu bền vững

Filesystem mặc định của Space là tạm thời; rebuild, restart hoặc pause có thể làm mất database SQLite và tệp upload. Không đưa chứng từ khách hàng lên Space miễn phí. Hugging Face cho phép Storage Bucket mount qua NFS/FUSE, nhưng **không dùng network/object-storage mount làm database SQLite WAL**: WAL yêu cầu các tiến trình cùng host và không hỗ trợ network filesystem ([SQLite WAL](https://www.sqlite.org/wal.html)).

Production theo kiến trúc hiện tại cần một host đơn có persistent **local block volume** (ví dụ ext4/XFS), đặt `VNEXTRACT_DATA_DIR` trên volume đó, bật `VNEXTRACT_REQUIRE_PERSISTENT_STORAGE=1` và tắt auto-seed. `/api/v1/health` phải báo `persistent_storage.status=ok`; app từ chối khởi động nếu mount thiếu, không ghi được, ở filesystem mạng/không xác định, hoặc DB/CAS nằm ngoài data directory. Kiểm thử backup/restore trên staging và giữ bản backup ngoài volume chính trước khi tiếp nhận chứng từ thật.

Space ZeroGPU giữ vai trò demo stateless. Không dùng storage của Space repository/Git để ghi database thay đổi thường xuyên.

## 4. Bật GitHub Pages

Trong GitHub repository, vào **Settings → Pages → Build and deployment → Deploy from a branch**, chọn branch `main` và thư mục `/docs`. Landing page tĩnh tiếp tục trỏ tới Space Gradio.

## 5. Kiểm tra live

1. Chờ build Space và log khởi động hoàn tất.
2. Mở `https://<owner>-<space-name>.hf.space/api/v1/health`, xác nhận HTTP 200 và trạng thái healthy.
3. Mở URL gốc, kiểm tra đăng nhập demo, workspace UI, cookie và các API cùng origin.
4. Mở Space root, đăng nhập và chạy một mẫu demo được phép qua luồng Flask; thao tác này phải hoàn tất qua ZeroGPU. Kiểm tra `/_zerogpu` để xác nhận host Gradio hoạt động.
5. Kiểm tra GitHub Pages cùng browser console để phát hiện CORS, Mixed Content, cookie hoặc asset lỗi.

ZeroGPU là accelerator cho app Gradio; nó không cung cấp persistent local disk. Giữ Space miễn phí ở chế độ Live Demo công khai (`VNEXTRACT_REQUIRE_PERSISTENT_STORAGE=0`, không chứa chứng từ khách hàng). Với Production bền vững cho SQLite WAL trên một máy chủ có local SSD volume (`VNEXTRACT_DATA_DIR=/data/vnextract` + `VNEXTRACT_REQUIRE_PERSISTENT_STORAGE=1`), triển khai theo [`docker-compose.prod.yml`](../docker-compose.prod.yml) và [`VPS_DEPLOY_GUIDE.md`](VPS_DEPLOY_GUIDE.md).

> [!NOTE]
> Trong lộ trình **VNExtract v3 Cloud Split ($0/tháng, ADR-039)** (**Stages 1–3** Dual-Backend DB, Supabase Storage & Stateless AI Worker đã xong trên `main`; **Stage 4 đã lên kế hoạch, chưa triển khai**), `deploy/hf_space_app.py` đã gắn sẵn các route worker nhẹ `/api/v1/worker/health` và `/api/v1/worker/extract` (`202 Accepted` + HMAC-SHA256 callback, chạy Zero-DB không lưu DB hay tệp chứng từ lâu dài), đồng thời giữ nguyên demo Gradio tại `/_zerogpu`. Xem [`V3_CLOUD_SPLIT_GUIDE.md`](V3_CLOUD_SPLIT_GUIDE.md).
