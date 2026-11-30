# 🏭 Production Vietnam Invoice Extraction Platform (LƯU TRỮ — BACKLOG THAM KHẢO)

> ⚠️ **LƯU Ý QUAN TRỌNG (ARCHIVED / REFERENCE ONLY)**:
> Tài liệu này được lưu trữ để tham khảo các ý tưởng nghiệp vụ và định dạng cột xuất dữ liệu (Task C4/D1).
> Toàn bộ kiến trúc kỹ thuật chính thức, quyết định công nghệ và mô hình vận hành của hệ thống tuân theo các tài liệu chuẩn:
> - `AGENTS.md` (Hướng dẫn Agent & Context Lock)
> - `TECH_ARCHITECTURE.md` (Kiến trúc kỹ thuật chuẩn: Local-first, SQLite WAL, Monolith)
> - `PRD.md` (Yêu cầu chức năng)
> - `PLAN.md` (Kế hoạch triển khai Master)

---

## Từ OCR Tool → Enterprise SaaS có thể bán cho Doanh nghiệp

> **Nền tảng hiện tại:** OCR + LayoutLMv3 + Gemini Flash → JSON output
> **Mục tiêu:** Hệ thống tự động hóa kế toán & tài chính cho doanh nghiệp Việt Nam

---

## 🎯 Vấn đề thực tế Doanh nghiệp đang gặp

Hiện tại, **95% doanh nghiệp Việt Nam** vẫn xử lý hóa đơn theo cách thủ công:

| Pain Point | Hậu quả |
|---|---|
| Kế toán nhập tay hóa đơn vào Excel/phần mềm | Tốn 4-8h/ngày, sai sót cao |
| Không có hệ thống cảnh báo chi phí bất thường | Rủi ro gian lận nội bộ |
| Không tra cứu được MST/tình trạng doanh nghiệp bên bán | Chấp nhận hóa đơn từ công ty "ma" |
| Hóa đơn nằm rải rác ở email, Zalo, giấy tờ | Không có tổng hợp để báo cáo thuế |
| Khai báo VAT hàng tháng tốn nhiều giờ | Phạt chậm nộp, sai kê khai |

**Cơ hội:** Một platform tự động hóa toàn bộ vòng đời hóa đơn = **có thể thu phí 2-15 triệu VNĐ/tháng/doanh nghiệp**.

---

## 🏢 Khách hàng mục tiêu

```
Tier 1 - SME (10-200 nhân viên)
├── Công ty thương mại, phân phối hàng hóa
├── Nhà hàng, chuỗi F&B
└── Doanh nghiệp dịch vụ (IT, logistics, marketing)

Tier 2 - Kế toán dịch vụ (Accounting Firms)
├── Công ty kế toán outsource quản lý nhiều khách hàng
└── Đại lý thuế

Tier 3 - Enterprise
├── Tập đoàn có nhiều chi nhánh
└── Ngân hàng / Fintech cần xử lý batch hóa đơn
```

---

## 🗺️ Kiến trúc Pipeline Tổng thể

```
                    ┌─────────────────────────────────────────────┐
                    │         INGESTION LAYER (Đầu vào)           │
                    │  Email  │  Zalo Bot  │  API  │  Web Upload  │
                    └──────────────────┬──────────────────────────┘
                                       │
                    ┌──────────────────▼──────────────────────────┐
                    │      PIPELINE A: AI EXTRACTION ENGINE       │
                    │  Stage 0: Validate → Stage 1: Preprocess    │
                    │  Stage 2: OCR → Stage 3: LayoutLMv3         │
                    │  Stage 4: Gemini Flash → Stage 5: Serialize │
                    └──────────────────┬──────────────────────────┘
                                       │
                    ┌──────────────────▼──────────────────────────┐
                    │      PIPELINE B: VALIDATION & COMPLIANCE    │
                    │  RULE_HARD_001: Toán học + MST              │
                    │  RULE_SOFT_002: Hợp lệ nội dung chi phí     │
                    │  + MST Lookup (Tổng cục thuế API)           │
                    │  + Duplicate Detection                       │
                    └──────────────────┬──────────────────────────┘
                                       │
                    ┌──────────────────▼──────────────────────────┐
                    │      PIPELINE C: BUSINESS INTELLIGENCE      │
                    │  → Phân loại chi phí tự động (COGS/OPEX)   │
                    │  → Anomaly Detection (chi phí bất thường)   │
                    │  → Cash Flow Forecast                        │
                    │  → Báo cáo thuế VAT tự động                 │
                    └──────────────────┬──────────────────────────┘
                                       │
                    ┌──────────────────▼──────────────────────────┐
                    │      PIPELINE D: ERP INTEGRATION            │
                    │  → Export MISA / Fast Accounting            │
                    │  → Webhook push to customer system          │
                    │  → Excel / Google Sheets sync               │
                    └──────────────────┬──────────────────────────┘
                                       │
                    ┌──────────────────▼──────────────────────────┐
                    │      PIPELINE E: HUMAN-IN-THE-LOOP          │
                    │  → Review Queue (low-confidence invoices)   │
                    │  → Approval Workflow (chi phí lớn)          │
                    │  → Audit Trail (lịch sử chỉnh sửa)         │
                    └─────────────────────────────────────────────┘
```

---

## 📋 CHI TIẾT TỪNG PIPELINE VÀ TASKS

---

### 🔵 PIPELINE A — AI Extraction Engine *(Nền tảng đã có, cần nâng cấp)*

#### Task A1: Đa nguồn đầu vào (Multi-Channel Ingestion)
```
Hiện tại: Web Upload (Image/PDF)
Cần thêm:
├── [A1.1] Email Parser — kết nối Gmail/Outlook IMAP, tự động tải
│          attachment PDF/PNG từ email hóa đơn
├── [A1.2] Zalo OA Bot — khách gửi ảnh hóa đơn qua Zalo Official Account
│          → nhận webhook → pipeline xử lý → trả kết quả JSON
├── [A1.3] REST API SDK — Python/JS client library để tích hợp vào
│          hệ thống khách hàng (ERP, app nội bộ)
└── [A1.4] Google Drive / OneDrive Watcher — scan thư mục tự động
```

**Kỹ thuật:** Gmail API, Zalo OA Webhook, Celery task queue (thay thread hiện tại)

---

#### Task A2: Nâng cấp Extraction Quality
```
├── [A2.1] Multi-page PDF hóa đơn — xử lý hóa đơn nhiều trang,
│          ghép line items từ nhiều trang thành 1 document
├── [A2.2] Hóa đơn điện tử XML (HDDT) — parse file XML từ VNPT,
│          MISA, Viettel, FPT theo chuẩn Thông tư 78/2021/TT-BTC
├── [A2.3] Confidence Score per Field — hiện đang có tổng thể,
│          cần breakdown: seller_name: 0.97, total: 0.85, mst: 1.0
└── [A2.4] Correction Learning — khi user sửa field, lưu lại để
          fine-tune prompt/model (active learning loop)
```

**Impact:** Hóa đơn điện tử XML là bắt buộc từ 7/2022, đây là data source quan trọng nhất.

---

### 🟠 PIPELINE B — Validation & Compliance Engine *(Mở rộng từ rules hiện tại)*

#### Task B1: MST Lookup Real-time (Tổng cục Thuế)
```python
# Hiện tại: chỉ validate format MST (10 hoặc 13 số) - RULE_HARD_001
# Cần thêm: gọi API Tổng cục Thuế để xác minh

async def lookup_mst_tct(mst: str) -> dict:
    """
    Gọi https://api.vietqr.io/v2/business/{mst}
    hoặc crawl https://tracuunnt.gdt.gov.vn
    Trả về: company_name, status (active/dissolved), address, representative
    """
    return {
        "mst": "0123456789",
        "company_name": "Công ty TNHH ABC",
        "status": "ACTIVE",  # hoặc "DISSOLVED" → cảnh báo đỏ
        "address": "123 Nguyễn Huệ, Q1, TP.HCM",
        "tax_authority": "Cục thuế TP.HCM"
    }
```

**Business value:** Phát hiện hóa đơn từ công ty đã giải thể / không tồn tại → tránh rủi ro thuế.

---

#### Task B2: Duplicate Invoice Detection
```
Logic:
├── Hash = SHA256(seller_mst + invoice_number + invoice_date + total_amount)
├── Lưu hash vào database (PostgreSQL / Redis)
├── Mỗi invoice mới → check hash trước khi xử lý
└── Nếu trùng → cảnh báo "HÓA ĐƠN TRÙNG LẶP" + link đến bản gốc

Phát hiện "near-duplicate":
└── Fuzzy match: cùng MST + cùng số tiền ± 5% + ngày gần nhau → WARNING
```

**Business value:** Ngăn chặn thanh toán 2 lần cùng 1 hóa đơn (phổ biến ở công ty lớn).

---

#### Task B3: Kiểm tra Hóa đơn Điện tử hợp lệ (HĐĐT Lookup)
```
Theo Nghị định 123/2020/NĐ-CP:
├── Tra cứu mã QR / mã CQT trên hóa đơn điện tử
├── Gọi API Tổng cục Thuế: https://hoadondientu.gdt.gov.vn
└── Xác nhận: hóa đơn có tồn tại trong hệ thống thuế không?

Kết quả:
├── ✅ HỢP LỆ — hóa đơn tồn tại, chưa bị hủy
├── ⚠️ CHƯA XÁC NHẬN — không tìm thấy (cần kiểm tra thủ công)
└── ❌ ĐÃ HỦY — hóa đơn bị hủy bởi người bán
```

---

#### Task B4: Expense Policy Enforcement (Quy định nội bộ)
```
Doanh nghiệp định nghĩa rules:
├── Giới hạn chi phí theo category (ăn uống < 2tr/tháng/người)
├── Yêu cầu phê duyệt nếu hóa đơn > X triệu
├── Danh sách nhà cung cấp được phép (whitelist vendor)
└── Phát hiện chi phí ngoài giờ làm việc (mua đồ cá nhân)

Kết hợp với RULE_SOFT_002 hiện có → extended audit engine
```

---

### 🟢 PIPELINE C — Business Intelligence & Analytics *(Tính năng cao cấp nhất)*

#### Task C1: Tự động phân loại chi phí (Expense Categorization)
```
Input: line items từ invoice JSON
Output: category theo chuẩn kế toán Việt Nam

Phân loại:
├── 154 - Chi phí nguyên vật liệu trực tiếp
├── 642 - Chi phí quản lý doanh nghiệp  
├── 641 - Chi phí bán hàng
├── 627 - Chi phí sản xuất chung
├── 811 - Chi phí khác
└── Custom: theo chart-of-accounts của từng doanh nghiệp

Kỹ thuật: Fine-tuned LLM với VN accounting taxonomy
           + Rule engine cho các category đơn giản
```

**Demo:** "Mua văn phòng phẩm" → tự động booking vào TK 642.

---

#### Task C2: Anomaly Detection & Fraud Signals
```python
# Các pattern bất thường cần phát hiện:

signals = {
    "round_number_amount": "Hóa đơn đúng 50,000,000 VNĐ (ít gặp tự nhiên)",
    "weekend_invoice": "Hóa đơn phát hành Thứ 7/CN",
    "split_invoices": "3 HĐ cùng vendor, cùng ngày, tổng vừa dưới ngưỡng phê duyệt",
    "new_vendor_large_amount": "Vendor mới + hóa đơn > 20 triệu",
    "price_spike": "Cùng mặt hàng, giá tăng > 30% so với lịch sử",
    "ghost_vendor": "MST tồn tại nhưng không có giao dịch ngân hàng matching",
}
```

**Business value:** Phòng kế toán / kiểm toán nội bộ sử dụng để giảm rủi ro gian lận.

---

#### Task C3: Dashboard Analytics & Báo cáo
```
Trang Dashboard (mở rộng từ dashboard hiện tại):

📊 Overview KPIs:
├── Tổng chi tiêu tháng này vs tháng trước (% thay đổi)
├── Top 10 nhà cung cấp theo giá trị
├── Tỷ lệ hóa đơn PASS/WARN/FAIL validation
└── Thời gian xử lý trung bình

📈 Chi phí Analytics:
├── Biểu đồ chi phí theo category (pie chart)
├── Trend line chi phí 12 tháng
├── Heatmap chi tiêu theo tuần/tháng
└── Budget vs Actual (nếu doanh nghiệp nhập budget)

🚨 Alert Center:
├── Hóa đơn cần phê duyệt
├── Hóa đơn bất thường cần review
└── Vendor có vấn đề (MST sắp hết hạn, công ty đang bị kiểm tra thuế)
```

---

#### Task C4: Báo cáo Thuế VAT Tự động
```
Output tự động hàng tháng:
├── Bảng kê hóa đơn đầu vào (Mẫu 01-2/GTGT)
│   ├── STT, Tên người bán, MST, Số HĐ, Ngày, Doanh thu, Thuế suất, Tiền thuế
│   └── Export: Excel chuẩn Mẫu khai thuế / XML nộp điện tử
│
├── Tổng hợp VAT đầu vào được khấu trừ
├── Cảnh báo hóa đơn không đủ điều kiện khấu trừ
│   ├── HĐ từ công ty đã giải thể
│   ├── HĐ bị hủy trên hệ thống Tổng cục Thuế  
│   └── HĐ vượt giá trị không có chứng từ thanh toán qua ngân hàng
└── Nhắc nhở deadline khai thuế (ngày 20 hàng tháng)
```

**Đây là killer feature** — mỗi kế toán tốn 1-2 ngày làm việc/tháng cho việc này.

---

#### Task C5: Cash Flow Intelligence
```
Kết hợp hóa đơn đầu vào + đầu ra (nếu tích hợp):
├── Dự báo dòng tiền 30/60/90 ngày
├── Phát hiện vendor có thể đàm phán giảm giá (mua nhiều, thường xuyên)
├── Phân tích payment terms: nhà cung cấp nào cho nợ bao lâu
└── Working capital optimization suggestions
```

---

### 🟣 PIPELINE D — ERP & Accounting Integration

#### Task D1: Export chuẩn MISA / Fast Accounting
```python
# MISA SME.NET nhận import từ file Excel theo đúng cột format

def export_to_misa(invoice_json: dict) -> bytes:
    """
    Map invoice JSON → MISA import template
    Columns: Ngày CT, Số CT, Mã đối tượng, Tên đối tượng,
             Mã hàng, Tên hàng, ĐVT, Số lượng, Đơn giá,
             Thành tiền, Thuế suất, Tiền thuế, Tài khoản Nợ, Tài khoản Có
    """
    pass

def export_to_fast(invoice_json: dict) -> bytes:
    """Tương tự cho Fast Accounting"""
    pass
```

**Market:** MISA chiếm ~60% thị phần phần mềm kế toán SME Việt Nam.

---

#### Task D2: Webhook / API Push Integration
```yaml
# Doanh nghiệp cấu hình webhook:
webhook:
  url: "https://erp.company.com/api/invoices"
  secret: "sha256_hmac_key"
  events:
    - invoice.extracted       # khi trích xuất xong
    - invoice.validated       # khi qua validation
    - invoice.approved        # khi được phê duyệt
    - invoice.anomaly_detected # khi phát hiện bất thường
  
  payload: |
    {
      "event": "invoice.validated",
      "invoice_id": "uuid",
      "data": { ...invoice_json... },
      "validation_result": { "status": "PASS", "warnings": [] }
    }
```

---

#### Task D3: Google Sheets / Excel Live Sync
```
Tính năng: mỗi hóa đơn xử lý xong → tự động append row vào Google Sheet
Doanh nghiệp nhỏ không dùng ERP vẫn có thể sử dụng
Setup: OAuth2 → chọn Spreadsheet → map columns → bật sync
```

---

### 🔴 PIPELINE E — Human-in-the-Loop & Workflow

#### Task E1: Review Queue (Hàng đợi xét duyệt)
```
Hóa đơn tự động vào Review Queue khi:
├── Confidence score < 0.75
├── Có bất kỳ validation WARNING/FAIL
├── Số tiền > threshold được cấu hình
└── Vendor mới chưa có trong danh sách

UI Review Queue:
├── Hiển thị ảnh gốc + JSON trích xuất side-by-side
├── Highlight các field không chắc chắn (confidence thấp)
├── Cho phép sửa trực tiếp (đang có /api/v1/update-result)
└── Nút Approve / Reject với comment
```

---

#### Task E2: Approval Workflow (Phân quyền phê duyệt)
```
Multi-level approval:
├── Level 1: Kế toán viên — HĐ < 5 triệu
├── Level 2: Kế toán trưởng — HĐ 5-50 triệu  
├── Level 3: Giám đốc tài chính — HĐ > 50 triệu
└── Bypass: HĐ từ nhà cung cấp trong whitelist

Notification:
├── Email thông báo khi có HĐ cần phê duyệt
├── Zalo notification (Zalo OA)
└── Escalation tự động nếu quá 48h không có phản hồi
```

---

#### Task E3: Audit Trail (Nhật ký kiểm toán)
```
Mọi action đều được log:
├── ai_extracted: {timestamp, model, confidence, raw_json}
├── user_edited: {timestamp, user_id, field, old_value, new_value}
├── validation_run: {timestamp, rules_applied, result}
├── approved_by: {timestamp, approver_id, comment}
└── exported_to: {timestamp, target_system, export_id}

Immutable audit log → lưu vào append-only storage
Xuất báo cáo audit khi kiểm toán nội/ngoại
```

---

## 💰 Mô hình Kinh doanh & Định giá

### Option 1: SaaS (Khuyến nghị cho MVP)

| Gói | Giá/tháng | Hóa đơn/tháng | Tính năng |
|---|---|---|---|
| **Starter** | 490K VNĐ | 100 HĐ | Extraction + Basic Validation |
| **Business** | 1.5M VNĐ | 500 HĐ | + MST Lookup + Dashboard + MISA Export |
| **Professional** | 4M VNĐ | 2,000 HĐ | + Anomaly Detection + VAT Report + Webhook |
| **Enterprise** | Thỏa thuận | Unlimited | + On-premise + Custom Integration + SLA |

### Option 2: API-as-a-Service (Bán cho Fintech/ERP Vendors)
```
Giá theo trang: 500-2,000 VNĐ/trang hóa đơn
Target: MISA, Fast, Bravo, các công ty Fintech
Revenue share model với ERP vendors
```

### Option 3: On-Premise (Cho Enterprise, Ngân hàng)
```
License fee: 50-200 triệu VNĐ/năm
Target: Ngân hàng, Tập đoàn lớn không muốn dữ liệu ra ngoài
Kèm: Professional Services, Training, Support
```

---

## 🗓️ Lộ trình Triển khai 3 Giai đoạn

### 🚀 Giai đoạn 1 — MVP Production (Tháng 1-2)
> Mục tiêu: Có thể demo cho khách hàng đầu tiên, bắt đầu thu tiền

```
Sprint 1 (Tuần 1-2): Infrastructure
├── [x] Nền tảng Flask + Extraction hiện có
├── [ ] Chuyển sang PostgreSQL (thay in-memory store)
├── [ ] User Authentication (multi-tenant, mỗi doanh nghiệp 1 workspace)
├── [ ] Docker + docker-compose cho deployment
└── [ ] Basic rate limiting + API key management

Sprint 2 (Tuần 3-4): Core Business Value
├── [ ] Task B1: MST Lookup API (VietQR.io hoặc crawl Tổng cục thuế)
├── [ ] Task B2: Duplicate Detection (hash-based)
├── [ ] Task A2.2: Parse HĐĐT XML (chuẩn Thông tư 78)
├── [ ] Task D1: Export MISA format (Excel template)
└── [ ] Task E1: Review Queue UI cải thiện

Sprint 3 (Tuần 5-6): Analytics & Billing
├── [ ] Task C3: Dashboard nâng cấp với charts
├── [ ] Task C4: Báo cáo VAT đầu vào (Excel export)
├── [ ] Billing system (tích hợp VNPay hoặc Stripe)
├── [ ] Landing page + Onboarding flow
└── [ ] Beta launch với 5-10 khách hàng
```

---

### 📈 Giai đoạn 2 — Growth Features (Tháng 3-5)
> Mục tiêu: Tăng retention, upsell lên gói cao hơn

```
├── [ ] Task A1.1: Email Parser (Gmail/Outlook integration)
├── [ ] Task A1.2: Zalo OA Bot
├── [ ] Task C1: Expense Categorization (LLM + chart of accounts)
├── [ ] Task C2: Anomaly Detection rules engine
├── [ ] Task E2: Approval Workflow (multi-level)
├── [ ] Task D2: Webhook integration
├── [ ] Task E3: Audit Trail immutable log
└── [ ] Mobile App (React Native) — chụp ảnh HĐ bằng điện thoại
```

---

### 🏢 Giai đoạn 3 — Enterprise (Tháng 6-12)
> Mục tiêu: Ký hợp đồng Enterprise, hướng tới Series A

```
├── [ ] Task C5: Cash Flow Forecasting (ML model)
├── [ ] Task A2.4: Active Learning Loop (correction → fine-tune)
├── [ ] On-premise deployment package (Docker Enterprise)
├── [ ] SOC2 / ISO27001 compliance
├── [ ] Tích hợp MISA, Fast Accounting chính thức (API partnership)
├── [ ] Marketplace: plugin cho ERP vendors
└── [ ] API SDK: Python, Node.js, PHP packages
```

---

## 🔧 Technical Stack Mở rộng

```yaml
# Thêm vào stack hiện tại:

Database:
  primary: PostgreSQL 15 (invoice data, users, tenants)
  cache: Redis (job queue, MST lookup cache, session)
  search: Elasticsearch (full-text search trên hóa đơn)

Queue & Workers:
  current: Python threading (giữ lại cho single-file)
  add: Celery + Redis (batch processing, email parsing)
  
Storage:
  files: MinIO (self-hosted S3) hoặc Google Cloud Storage
  
Auth:
  JWT + refresh tokens
  Role-based: admin, accountant, approver, viewer
  Multi-tenant isolation

Monitoring:
  logs: ELK Stack hoặc Grafana Loki
  metrics: Prometheus + Grafana
  error tracking: Sentry
  
Infrastructure:
  deploy: Docker + docker-compose (dev), K8s (production)
  CI/CD: GitHub Actions
  
Payment:
  VNPay (phổ biến VN), PayOS, hoặc Stripe
```

---

## 📊 Ước tính Doanh thu (12 tháng)

```
Scenario: 100 khách hàng SME sau 12 tháng

├── 50 Starter (490K): 24.5M VNĐ/tháng
├── 35 Business (1.5M): 52.5M VNĐ/tháng
├── 15 Professional (4M): 60M VNĐ/tháng
└── Tổng MRR: ~137M VNĐ/tháng (~$5,500 USD/month)

Annual Recurring Revenue (ARR): ~1.6 tỷ VNĐ

Chi phí vận hành ước tính:
├── Cloud infrastructure: 5-10M/tháng
├── Gemini API calls: 3-5M/tháng (tùy volume)
├── Tổng cục Thuế API: miễn phí (crawl) hoặc VietQR.io
└── Net margin: ~85%
```

---

## ❓ Câu hỏi cần làm rõ trước khi triển khai

> [!IMPORTANT]
> **Câu hỏi 1:** Bạn muốn bắt đầu với giai đoạn nào trước?
> - MVP (multi-tenant auth + MST lookup + MISA export) ?
> - Hay thêm tính năng kỹ thuật (HĐĐT XML, Anomaly Detection) trước?

> [!IMPORTANT]  
> **Câu hỏi 2:** Mô hình kinh doanh nào phù hợp nhất với bạn hiện tại?
> - SaaS tự vận hành (cần thêm billing, auth, landing page)
> - API provider (bán cho ERP vendors, cần SDK + docs tốt)
> - Xây cho 1 khách hàng cụ thể (on-premise, ít risk nhất)

> [!IMPORTANT]
> **Câu hỏi 3:** Infrastructure deployment hiện tại của bạn?
> - Chạy local, chưa deploy lên cloud
> - Đã có server/VPS
> - Muốn dùng cloud (GCP/AWS/Azure)

> [!WARNING]
> **Dependency quan trọng:** Pipeline B (Validation) phụ thuộc vào API Tổng cục Thuế.
> API này không public chính thức — cần dùng VietQR.io (500đ/query) hoặc tự crawl.
> Cần quyết định approach trước khi implement Task B1.

---

## ✅ Bước tiếp theo được khuyến nghị

1. **Xác nhận giai đoạn ưu tiên** → Tôi sẽ bắt đầu implement ngay
2. **Giai đoạn 1 cụ thể:** Tôi sẽ implement theo thứ tự:
   - Multi-tenant auth system (PostgreSQL + JWT)
   - MST Lookup integration  
   - HĐĐT XML parser
   - MISA export template
   - Nâng cấp dashboard với VAT report
3. **Mỗi task** sẽ có code hoàn chỉnh, test, và hướng dẫn deploy
