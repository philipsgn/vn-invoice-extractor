# Hướng dẫn Triển khai VNExtract Production trên VPS Linux Đơn (Docker + Local SSD Volume)

Kiến trúc **3 chế độ trên cùng nhánh `main`** phân tách rõ:
- **Live Demo Công khai (`$0`, `v2.0.1`)**: Hugging Face Space (Gradio + ZeroGPU, filesystem tạm thời, `VNEXTRACT_REQUIRE_PERSISTENT_STORAGE=0`) — xem [`HF_DEPLOY_GUIDE.md`](HF_DEPLOY_GUIDE.md).
- **Production Doanh nghiệp Bền vững SQLite WAL (`v2.0.1`)**: Một máy chủ **Linux `x86_64` (AMD64)** đơn (VPS Ubuntu `~$5/tháng`, Oracle Free `x86_64` — lưu ý `paddlepaddle==2.6.2` trong `requirements-prod.txt` dùng wheel chính thức cho `x86_64`; máy ARM64 sẽ cần tự build wheel Paddle riêng) chạy [`docker-compose.prod.yml`](../docker-compose.prod.yml) với ổ local SSD (`ext4`/`xfs`) cho SQLite WAL (29 bảng) và Content-Addressable Storage. Production SQLite WAL chỉ chạy trên host đơn có local persistent block volume; không dùng Hugging Face Space hoặc Storage Bucket/NFS/FUSE/network mount để lưu dữ liệu thật.
- **Lộ trình VNExtract v3 Cloud Split (`$0/tháng`, `v3.0-dev`, ADR-039)**: Tách lớp **Vercel Lightweight Flask + Supabase (Postgres/Storage) + Stateless HF Worker** — đã hoàn tất mã nguồn & kiểm thử offline cho cả **Stages 1–4** (Dual-Backend DB, Supabase Storage REST, Stateless HF AI Worker & Vercel Lightweight Entrypoint + Cache Isolation); xem [`V3_CLOUD_SPLIT_GUIDE.md`](V3_CLOUD_SPLIT_GUIDE.md) để nghiệm thu live 3 tầng.

---

## Bước 1: Chuẩn bị Máy chủ & Local Volume (UID `1000`)

Trên máy chủ Ubuntu 22.04/24.04 (đã cài Docker & Docker Compose v2):

```bash
git clone https://github.com/philipsgn/vn-invoice-extractor.git
cd vn-invoice-extractor

# Tạo local durable block volume (ext4/xfs) và cấp quyền cho non-root user (UID 1000 trong Dockerfile)
sudo mkdir -p /var/lib/vnextract ./backups
sudo chown -R 1000:1000 /var/lib/vnextract ./backups
```

> [!IMPORTANT]
> **Không đặt `/var/lib/vnextract` trên NFS, FUSE, hay Object Storage Bucket**: `src/data_paths.py` kiểm tra mount thực trên hệ thống (`_LOCAL_DURABLE_FILESYSTEMS = {ext2, ext3, ext4, xfs, btrfs, f2fs, zfs}`) và tự động từ chối khởi động (`VNEXTRACT_REQUIRE_PERSISTENT_STORAGE=1`) nếu volume không an toàn cho SQLite WAL.

---

## Bước 2: Nạp Trọng số AI Cục bộ (`models/`)

Do `.gitignore` giữ nhánh `main` nhẹ (không chứa `628.51 MB` trọng số), copy 2 thư mục trọng số vào máy chủ trước khi build:
- `models/layoutlmv3_all_in_one/`
- `models/vietocr/`

---

## Bước 3: Khởi chạy Container Production & Kiểm tra Healthcheck

```bash
docker compose -f docker-compose.prod.yml up -d --build
curl -fsS http://127.0.0.1:7860/api/v1/health
```

Xác nhận phản hồi JSON có:
- HTTP `200`, `wal: true`, `tables: 29`
- `persistent_storage.status == "ok"` trên mount `/data/vnextract`

*(Ghi chú: Production mặc định đặt `VNEXTRACT_AUTO_SEED=0` để không nạp dữ liệu mẫu vào DB doanh nghiệp; đặt `VNEXTRACT_AUTO_SEED=1` chỉ khi dựng bản staging demo).*

---

## Bước 4: Bật HTTPS Reverse Proxy & Lịch Backup Ngoài Volume Chính

1. **Reverse Proxy HTTPS** (ví dụ Caddy):
   ```caddy
   invoice.yourdomain.vn {
       reverse_proxy 127.0.0.1:7860
   }
   ```
2. **Kiểm tra Backup & Restore định kỳ**:
   ```bash
   docker exec vnextract-prod python scripts/backup.py --test-restore
   ```
   Lên lịch cron sao lưu hằng ngày từ `/app/backups` sang máy chủ/kho lưu trữ dự phòng ngoài ổ `/var/lib/vnextract`.
