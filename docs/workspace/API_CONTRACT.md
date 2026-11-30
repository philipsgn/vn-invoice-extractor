# API_CONTRACT.md — Quy Chuẩn Giao Diện Lập Trình RESTful API

Tài liệu này xác định giao ước giao tiếp (API Contract) giữa tầng Giao diện Người dùng (Frontend/Clients) và tầng Dịch vụ Máy chủ (Backend Services) của hệ thống **VN-Invoice-Extractor**.

---

## 1. NGUYÊN TẮC THIẾT KẾ & QUY ƯỚC CHUNG

### 1.1. Cấu trúc Phong bì JSON Thống nhất (Unified Envelope)
Mọi phản hồi từ API đều bắt buộc trả về dưới dạng JSON tuân thủ cấu trúc phong bì 3 trường chuẩn:

#### Phản hồi Thành công (HTTP 200, 201):
```json
{
  "success": true,
  "data": {
    "item": { ... }
  },
  "error": null
}
```

#### Phản hồi Thất bại (HTTP 400, 401, 403, 404, 409, 422, 500):
```json
{
  "success": false,
  "data": null,
  "error": {
    "code": "INVALID_TAX_CODE_FORMAT",
    "message": "Mã số thuế bên bán 0102100740-011 SE193390 không hợp lệ. Phải gồm 10 hoặc 13 chữ số.",
    "field": "vendor_tax_id",
    "request_id": "req-9a4f2b1c"
  }
}
```

### 1.2. Phân trang Dạng Con trỏ (Cursor-based Pagination)
Áp dụng cho mọi endpoint trả về danh sách để đảm bảo hiệu năng cao trên SQLite:
```json
{
  "success": true,
  "data": {
    "items": [ ... ],
    "pagination": {
      "limit": 20,
      "next_cursor": "eyJjcmVhdGVkX2F0IjogMTcwODQxMjgwMCwgImlkIjogMjl9",
      "has_more": true,
      "total_count": 142
    }
  },
  "error": null
}
```

### 1.3. Phân quyền Người dùng (Role-Based Access Control)
- **`viewer`**: Chỉ có quyền đọc tài liệu và xuất báo cáo.
- **`auditor`**: Có quyền sửa trường dữ liệu, phê duyệt kiểm toán thuế, lưu sổ cái.
- **`admin`**: Toàn quyền quản trị workspace, phân quyền thành viên và cấu hình model.

---

## 2. CHI TIẾT CÁC NHÓM ENDPOINTS

---

### NHÓM 1: XÁC THỰC & HỒ SƠ (`auth`)

#### 1.1. `POST /api/v1/auth/login`
- **Mô tả**: Đăng nhập tài khoản cục bộ.
- **Quyền**: Public
- **Request Body**:
  ```json
  { "email": "tanphat@example.com", "password": "secure_password" }
  ```
- **Response (200)**:
  ```json
  {
    "success": true,
    "data": {
      "token": "local_jwt_token_here",
      "user": { "id": "usr-01", "email": "tanphat@example.com", "full_name": "Phan Tấn Phát", "role": "admin" }
    },
    "error": null
  }
  ```

#### 1.2. `GET /api/v1/auth/me`
- **Mô tả**: Lấy thông tin tài khoản hiện tại cho thanh công cụ và avatar.
- **Quyền**: `viewer`, `auditor`, `admin`
- **Response (200)**: Thông tin chi tiết user và danh sách workspaces được phép truy cập.

---

### NHÓM 2: KHÔNG GIAN LÀM VIỆC (`workspaces`)

#### 2.1. `GET /api/v1/workspaces`
- **Mô tả**: Danh sách các workspace của người dùng để hiển thị trên Workspace Switcher.
- **Quyền**: `viewer`, `auditor`, `admin`
- **Response (200)**:
  ```json
  {
    "success": true,
    "data": {
      "active_workspace_id": "ws-q4-audits",
      "workspaces": [
        { "id": "ws-q4-audits", "name": "Q4 Financial Audits", "icon": "📁", "documents_count": 48 },
        { "id": "ws-2026-tax", "name": "Tax Compliance 2026", "icon": "🏛️", "documents_count": 12 }
      ]
    },
    "error": null
  }
  ```

#### 2.2. `POST /api/v1/workspaces`
- **Mô tả**: Tạo một workspace kiểm toán mới.
- **Quyền**: `admin`

---

### NHÓM 3: THƯ MỤC THÔNG MINH (`folders`)

#### 3.1. `GET /api/v1/workspaces/{workspace_id}/folders`
- **Mô tả**: Lấy danh sách thư mục thông minh kèm số đếm tài liệu thực tế cho Sidebar.
- **Quyền**: `viewer`, `auditor`, `admin`
- **Response (200)**:
  ```json
  {
    "success": true,
    "data": {
      "folders": [
        { "id": "all", "name": "All Documents", "icon": "📁", "count": 25, "type": "smart" },
        { "id": "gtgt", "name": "Invoices (GTGT)", "icon": "📑", "count": 18, "type": "smart" },
        { "id": "excel", "name": "Excel Spreadsheets", "icon": "📊", "count": 5, "type": "smart" },
        { "id": "review", "name": "Needs Review", "icon": "⚠️", "count": 2, "type": "smart" }
      ]
    },
    "error": null
  }
  ```

---

### NHÓM 4: QUẢN LÝ TÀI LIỆU (`documents`)

#### 4.1. `GET /api/v1/workspaces/{workspace_id}/documents`
- **Mô tả**: Lấy danh sách hóa đơn phân trang dạng con trỏ.
- **Query Params**: `folder_id=gtgt&cursor=...&limit=20&search=0102100740`
- **Quyền**: `viewer`, `auditor`, `admin`
- **Response (200)**: Danh sách tệp, ảnh preview thumbnail, số tiền, trạng thái kiểm toán.

#### 4.2. `DELETE /api/v1/documents/{document_id}`
- **Mô tả**: Xóa hóa đơn và giải phóng bộ nhớ ảnh liên quan.
- **Quyền**: `admin`

---

### NHÓM 5: HÀNG ĐỢI TÁC VỤ SUY LUẬN (`jobs`)

#### 5.1. `POST /api/v1/jobs/submit`
- **Mô tả**: Tiếp nhận tệp tải lên (Multipart Form), tạo record trong bảng `jobs` (SQLite) và kích hoạt worker suy luận.
- **Quyền**: `auditor`, `admin`
- **Request**: Multipart `files` (1 đến 20 tệp).
- **Response (202 Accepted)**:
  ```json
  {
    "success": true,
    "data": {
      "job_id": "job-8f2a1b9c",
      "status": "PENDING",
      "queue_position": 1,
      "poll_interval_ms": 1500
    },
    "error": null
  }
  ```

#### 5.2. `GET /api/v1/jobs/{job_id}`
- **Mô tả**: Polling tiến trình trích xuất. Không bao giờ trả về 404 nếu job còn đang chạy hoặc nằm trong cơ sở dữ liệu.
- **Quyền**: `viewer`, `auditor`, `admin`
- **Response (200)**:
  ```json
  {
    "success": true,
    "data": {
      "job_id": "job-8f2a1b9c",
      "status": "PROCESSING",
      "progress_step": 2,
      "total_steps": 3,
      "step_description": "2. LayoutLMv3 bóc tách thực thể Header/Table/Footer...",
      "result": null
    },
    "error": null
  }
  ```

---

### NHÓM 6: DỮ LIỆU TRÍCH XUẤT & ĐIỀU CHỈNH (`extractions`)

#### 6.1. `GET /api/v1/documents/{document_id}/extraction`
- **Mô tả**: Lấy toàn bộ dữ liệu bóc tách của một hóa đơn cụ thể (cho Bento Panel và Canvas).
- **Quyền**: `viewer`, `auditor`, `admin`
- **Response (200)**: Trả về thông tin Header, 2x2 mini tiles, mảng `line_items`, bounding boxes và raw JSON.

#### 6.2. `PATCH /api/v1/documents/{document_id}/extraction`
- **Mô tả**: Kiểm toán viên chỉnh sửa thủ công giá trị trường (Human-in-the-loop correction).
- **Quyền**: `auditor`, `admin`
- **Request Body**:
  ```json
  {
    "field": "vendor_tax_id",
    "value": "0102100740-011",
    "reason": "Tách bỏ mã sinh viên SE193390 bị dính"
  }
  ```

---

### NHÓM 7: KIỂM TOÁN & ĐỐI CHIẾU THUẾ (`reconcile`)

#### 7.1. `POST /api/v1/reconcile/audit`
- **Mô tả**: Chạy bộ quy tắc kiểm toán tuân thủ Thông tư 219/2013/TT-BTC.
- **Quyền**: `auditor`, `admin`
- **Response (200)**:
  ```json
  {
    "success": true,
    "data": {
      "math_reconciliation": { "status": "PASS", "diff": 0 },
      "vat_exemption_audit": { "status": "PASS", "clause": "Khoản 13 Điều 4 TT 219 (Dịch vụ giáo dục)" },
      "payment_method_audit": { "status": "WARNING", "note": "Hóa đơn >= 20M bắt buộc có UNC ngân hàng theo Điều 15 TT 219" }
    },
    "error": null
  }
  ```

#### 7.2. `POST /api/v1/reconcile/ledger`
- **Mô tả**: Lưu hóa đơn đã xác nhận vào Sổ Cái Kế toán Nội bộ (kích hoạt từ nút `Lưu vào Sổ Cái`).
- **Quyền**: `auditor`, `admin`

---

### NHÓM 8: XUẤT BÁO CÁO & TÍCH HỢP (`exports`)

#### 8.1. `POST /api/v1/exports/misa`
- **Mô tả**: Tạo file Excel chứng từ kế toán nhập khẩu trực tiếp vào MISA SME.
- **Quyền**: `auditor`, `admin`

#### 8.2. `POST /api/v1/exports/vat-report`
- **Mô tả**: Xuất Bảng kê hóa đơn hàng hóa dịch vụ mua vào (Mẫu 01-2/GTGT).
- **Quyền**: `auditor`, `admin`

---

### NHÓM 9: KHO TRI THỨC PHÁP LÝ RAG (`knowledge-bases`)

#### 9.1. `GET /api/v1/knowledge-bases`
- **Mô tả**: Danh sách các kho tri thức quy chế/luật thuế có sẵn.
- **Quyền**: `viewer`, `auditor`, `admin`

#### 9.2. `POST /api/v1/knowledge-bases/{kb_id}/documents`
- **Mô tả**: Nạp văn bản pháp lý mới (TT 219, TT 78, Nghị định 123) vào SQLite Vector chunks.
- **Quyền**: `admin`

---

### NHÓM 10: TRỢ LÝ RAG COPILOT (`chat`)

#### 10.1. `POST /api/v1/chat/message`
- **Mô tả**: Gửi câu hỏi cho Trợ lý RAG tài chính cục bộ, trả về câu trả lời kèm trích dẫn pháp lý neo nguồn (`citations`).
- **Quyền**: `viewer`, `auditor`, `admin`
- **Request Body**:
  ```json
  {
    "document_id": "doc-00093585",
    "message": "Hóa đơn này có được khấu trừ thuế GTGT đầu vào không?"
  }
  ```
- **Response (200)**:
  ```json
  {
    "success": true,
    "data": {
      "reply": "Hóa đơn này thuộc diện không chịu thuế GTGT (thuế suất 0% theo Khoản 13 Điều 4 TT 219/2013/TT-BTC) do là dịch vụ đào tạo đại học. Do đó không có số thuế GTGT đầu vào để khấu trừ, nhưng được tính toàn bộ vào chi phí hợp lý khi quyết toán thuế TNDN nếu có chứng từ chuyển khoản ngân hàng (Ủy nhiệm chi).",
      "citations": [
        { "label": "Khoản 13 Điều 4 TT 219", "field_target": "vat_rate" },
        { "label": "Điều 15 TT 219", "field_target": "total_amount" }
      ]
    },
    "error": null
  }
  ```

---

### NHÓM 11: BÁO CÁO THỐNG KÊ & CHỈ SỐ (`dashboard`)

#### 11.1. `GET /api/v1/dashboard/metrics`
- **Mô tả**: Lấy các số liệu tổng hợp: Tổng số hóa đơn đã trích xuất, Tổng giá trị tiền tệ trước thuế, Tổng thuế GTGT, Tỷ lệ cảnh báo cần xem xét.
- **Quyền**: `viewer`, `auditor`, `admin`
