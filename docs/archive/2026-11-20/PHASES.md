# PHASES.md — Lộ trình Kỹ thuật 8 Giai đoạn Sản xuất (Phase 1 đến 8)

Tài liệu này định nghĩa cấu trúc 8 Phase của quy trình kỹ thuật từ tiếp nhận tệp hóa đơn đến trích xuất, kiểm toán và hiển thị giao diện.

---

```mermaid
graph TD
    P1["Phase 1: Validation & Tiền xử lý"] --> P2["Phase 2: OCR Kép (Paddle + VietOCR)"]
    P2 --> P3["Phase 3: Phân loại LayoutLMv3 (49 nhãn BIO)"]
    P3 --> P4["Phase 4: Engine Bóc tách & Sửa lỗi BIO"]
    P4 --> P5["Phase 5: Kiểm toán Thuế Thông tư 219"]
    P5 --> P6["Phase 6: REST API & Hàng đợi Bất đồng bộ"]
    P6 --> P7["Phase 7: RAG Copilot & SQLite Vector"]
    P7 --> P8["Phase 8: Web Workspace 3-Pane macOS"]
```

---

### Phase 1: Tiếp nhận, Thẩm định & Chuẩn hóa Ảnh (Stage 0 & 1)
- **Mục tiêu**: Kiểm tra định dạng (PNG, JPG, PDF, XLSX, TIFF), dung lượng giới hạn (10MB).
- **Kỹ thuật**: 
  - Khử nghiêng (deskew) góc xoay dựa trên Hough Line Transform / MinAreaRect.
  - Tỷ lệ chuẩn hóa hình học về kích thước tổng hợp (Synthetic Standard Width = 1588px, chiều cao theo tỷ lệ).
  - Trích xuất trang đầu đối với tệp tài liệu PDF nhiều trang bằng `PyMuPDF (fitz)`.

---

### Phase 2: Nhận diện Ký tự Quang học Kép (Stage 2 OCR)
- **Mục tiêu**: Phát hiện vùng văn bản và nhận diện chính xác tiếng Việt có dấu.
- **Kỹ thuật**:
  - **Phát hiện vùng chữ (Text Detection)**: PaddleOCR DBNet phát hiện bounding boxes của từng từ/dòng.
  - **Nhận diện ký tự (Text Recognition)**: VietOCR (kiến trúc `vgg_transformer.pth`) nhận diện chuỗi ký tự tiếng Việt với độ chính xác cao đối với các ký tự đặc trưng (ă, â, đ, ê, ô, ơ, ư).
  - Trọng số cục bộ được lưu trữ tại `models/vietocr/`.

---

### Phase 3: Phân loại Thực thể Bằng Thị giác - Ngôn ngữ (Stage 3 LayoutLMv3)
- **Mục tiêu**: Phân loại từng token từ thành các thực thể ngữ nghĩa theo sơ đồ nhãn BIO.
- **Kỹ thuật**:
  - Mô hình đa phương thức LayoutLMv3 kết hợp 3 luồng: Text (Word tokens), Visual (Patch embeddings) và Spatial (2D Bounding Boxes tọa độ [0, 1000]).
  - **Kiến trúc All-in-One**: Tích hợp toàn diện 49 nhãn BIO (Header: Tên bên bán, MST bán, Địa chỉ bán; Table: Diễn giải, Đơn vị tính, Số lượng, Đơn giá, Thành tiền; Footer: Tổng tiền trước thuế, Thuế suất GTGT, Tiền thuế GTGT, Tổng tiền thanh toán).

---

### Phase 4: Sửa lỗi BIO, Tách thực thể & Chuẩn hóa Giá trị (Stage 4 Engine)
- **Mục tiêu**: Xử lý các đứt gãy chuỗi BIO (ví dụ: I- xuất hiện trước B-), sửa lỗi chính tả và chuẩn hóa dữ liệu.
- **Kỹ thuật**:
  - `VietnameseSpellingCorrector`: Tự động sửa lỗi quang học quen thuộc (ví dụ `THÓA ĐƠN` ➔ `HÓA ĐƠN`).
  - Phân tách chuỗi dính: Tách biệt Mã số thuế bên mua và Mã sinh viên/Mã khách hàng (ví dụ: `00102100740-011 SE193390`).
  - Gom nhóm các dòng chi tiết hàng hóa (Line Items Aggregator) theo tọa độ Y-axis.

---

### Phase 5: Động cơ Kiểm toán Thuế Thông tư 219 & 78 (Stage 5 Auditor)
- **Mục tiêu**: Thẩm định tính hợp pháp, hợp lệ và tính tuân thủ pháp luật thuế Việt Nam.
- **Kỹ thuật**:
  - Thẩm định diện được miễn/không chịu thuế GTGT (Thuế suất 0% cho học phí/đào tạo theo **Khoản 13 Điều 4 TT 219/2013/TT-BTC**).
  - Cảnh báo bắt buộc chứng từ thanh toán không dùng tiền mặt (UNC ngân hàng) cho hóa đơn từ 20 triệu VNĐ trở lên theo **Điều 15 TT 219/2013/TT-BTC**.
  - Kiểm tra đối chiếu toán học: `|Tiền trước thuế + Tiền thuế - Tổng tiền| <= 1.000đ`.

---

### Phase 6: Dịch vụ REST API & Hàng đợi Công việc (Deployment)
- **Mục tiêu**: Cung cấp API chuẩn cho ứng dụng và hệ thống kế toán bên thứ ba (MISA SME).
- **Kỹ thuật**:
  - Đồng bộ: `POST /api/v1/extract` và `POST /api/v1/extract-ajax`.
  - Bất đồng bộ: `POST /api/v1/extract/async` ➔ Polling `GET /api/v1/jobs/<id>`.
  - Giới hạn tốc độ (Token Bucket Rate Limiting per IP), Swagger UI (`/docs`), Metrics runtime (`/api/v1/metrics`).

---

### Phase 7: Trợ lý RAG Tài chính & SQLite Vector Cục bộ
- **Mục tiêu**: Truy vấn ngữ nghĩa và hỏi đáp pháp lý dựa trên nội dung hóa đơn vừa nạp.
- **Kỹ thuật**:
  - Vector Store siêu nhẹ nhúng trong bộ nhớ (`In-Memory SQLite Vector`).
  - Trích dẫn neo nguồn trực tiếp (`clickable citation pills` e.g. `[Khoản 13 Điều 4 TT 219]`) liên kết với tọa độ bounding box trên Canvas.

---

### Phase 8: Không gian Làm việc 3 Cột macOS (Web App Workspace)
- **Mục tiêu**: Mang lại trải nghiệm phần mềm máy tính chuyên nghiệp, tối giản chuẩn Apple.
- **Kỹ thuật**:
  - Kiến trúc Fullscreen Edge-to-Edge (`100vw` x `100vh`).
  - **Zero-State**: Mở ứng dụng từ con số 0 với AirDrop Dropzone và Bento Placeholders.
  - **Active-State**: Tự động hiển thị ảnh thật, công cụ phóng to/xoay, lưới Bento 2x2, bảng kê chi tiết và danh sách chứng từ động ở Sidebar.
