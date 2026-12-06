# DESIGN_SYSTEM.md — VNExtract Minimalist Full-Width & Slide-Over Design System (Warm Cream & Emerald Mint)

Tài liệu này xác định các quy chuẩn thiết kế giao diện người dùng (UI/UX) tối giản theo phong cách **Clean Workplace (`Be Vietnam Pro` & Emerald Mint `#0D9488`)**, tối ưu cho thao tác hằng ngày của kế toán SME:
- **Sidebar thu gọn tập trung Golden Flow**: Khối **Tài liệu & Thư mục** (`Tài liệu` + thư mục con) và khối **Loại tài liệu** hiển thị **3 nhóm cốt lõi** (`Hóa đơn GTGT & XML`, `Ngân hàng & UNC`, `Bảng kê Excel`) phía trên khối **Nghiệp vụ kế toán** (*Đối soát Hóa đơn*, *Xuất MISA & Thuế*, *Báo cáo Tài chính*, *Trợ lý Tư vấn Thuế*).
- **Inline Metric Bar** (4 chỉ số đếm gọn trên 1 hàng ngang: *Đã phê duyệt*, *Chờ kiểm duyệt*, *Đang xử lý*, *Cần lưu ý / Rủi ro*) thay thế thẻ KPI nổi rời rạc, nhường tối đa diện tích cho bảng chứng từ.
- **Bảng Full-Width Zero-Overflow** (`table-layout: fixed`) kết hợp **Hover Actions** và **Slide-Over Preview Drawer** bên phải.
- **Không dùng Emoji**: 100% biểu tượng là SVG nét đơn sắc (`stroke="currentColor"`), ngôn ngữ tiếng Việt thuần nghiệp vụ kế toán.

---

## 1. BẢNG MÀU THÍCH ỨNG (WARM CREAM & EMERALD MINT)

### Chế độ Sáng (Light Mode - Mặc định)
```css
:root {
  --bg-canvas: #FAF8F5;              /* Nền Kem ấm dịu mắt */
  --bg-surface: #FFFFFF;             /* Nền thẻ Bento & Panel */
  --bg-secondary: #F4F1EC;
  --primary-color: #0D9488;          /* Emerald Mint chủ đạo */
  --primary-subtle: #E6F4F1;         /* Nền active pill / highlight nhẹ */
  --text-primary: #1C1917;           /* Đen ấm đọc rõ ràng */
  --text-secondary: #57534E;         /* Mô tả phụ */
  --text-muted: #78716C;
  --color-success: #059669;
  --color-warning: #D97706;
  --color-danger: #DC2626;
}
```

### Chế độ Tối (Dark Mode - Pro Studio)
```css
[data-theme="dark"] {
  --apple-bg: #111113;               /* Nền xám không gian sâu */
  --apple-stage: #161618;
  --apple-card: #1E1E20;
  --apple-card-hover: #262629;
  --apple-sidebar: rgba(17, 17, 19, 0.94);
  --apple-glass: rgba(30, 30, 32, 0.88);
  --apple-glass-border: rgba(255, 255, 255, 0.12);
  --apple-border: rgba(255, 255, 255, 0.09);
  --apple-border-subtle: rgba(255, 255, 255, 0.05);
  --apple-text-primary: #F5F5F7;
  --apple-text-secondary: #98989D;
  --apple-text-tertiary: #636366;
}
```

---

## 2. HÌNH HỌC BO GÓC LIÊN TỤC (SQUIRCLE GEOMETRY)

Sử dụng tỷ lệ bo góc đồng tâm (concentric radii) để tạo cảm giác mềm mại tự nhiên:
- **Containers chính & Thẻ Bento**: `20px` – `24px` (`border-radius: var(--radius-bento)`).
- **Thẻ con bên trong & Khung ảnh Preview**: `14px` (`border-radius: var(--radius-card)`).
- **Ô nhập liệu & Dropdown menu**: `10px` (`border-radius: var(--radius-control)`).
- **Nút hành động & Thẻ trạng thái**: `9999px` (Dạng con nhộng - Pill shape).

---

## 3. HIỆU ỨNG VẬT LIỆU KÍNH LỎNG (LIQUID GLASS SURFACES)

Áp dụng hiệu ứng làm mờ đa lớp kết hợp tăng cường độ bão hòa màu:
```css
backdrop-filter: blur(24px) saturate(180%);
-webkit-backdrop-filter: blur(24px) saturate(180%);
```
- Đi kèm với đường viền phản quang siêu mảnh:
  `border: 1px solid rgba(255, 255, 255, 0.75)` (Light) hoặc `rgba(255, 255, 255, 0.12)` (Dark).
- Bóng đổ khuếch tán mềm (diffused ambient shadow):
  `box-shadow: 0 16px 36px -8px rgba(0, 0, 0, 0.14), 0 1px 3px rgba(0, 0, 0, 0.08);`

---

## 4. CHUYỂN ĐỘNG VẬT LÝ LÒ XO (APPLE SPRING MOTION)

Mọi tương tác vi mô (micro-interactions) sử dụng đường cong chuyển động lò xo chuẩn của Apple:
```css
--spring-ease: cubic-bezier(0.22, 1, 0.36, 1);
--spring-duration: 0.3s;
transition: all var(--spring-duration) var(--spring-ease);
```
- Khi hover vào Bento card: scale nhẹ `1.008x` và nâng nhẹ độ sâu bóng đổ.
- Khi chuyển đổi tab / segmented control: trượt nền mềm mại dạng sliding pill.

---

## 5. NGUYÊN TẮC KIỂU CHỮ & SỐ TÀI CHÍNH (TYPOGRAPHY)

- **Phông chữ hiển thị chung**:
  `-apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", sans-serif`
  Khoảng cách ký tự tiêu đề hơi co nhẹ (`letter-spacing: -0.02em`), độ đậm `500`–`700`.
- **Phông chữ hiển thị số tài chính, Mã số thuế, Mã hóa đơn**:
  Bắt buộc sử dụng phông Monospace có chiều rộng ký tự cố định:
  ```css
  font-family: "SF Mono", "JetBrains Mono", monospace;
  font-variant-numeric: tabular-nums;
  ```
  giúp các chữ số và dấu chấm phân cách hàng nghìn luôn thẳng hàng theo chiều dọc khi xem bảng kê.

---

## 6. QUY TẮC CẤM (STRICT RESTRICTIONS)

- **CẤM** sử dụng 3 nút tròn đỏ - vàng - xanh giả lập thanh tiêu đề macOS (tránh cảm giác nhái OS thô kệch).
- **CẤM** sử dụng đường viền đen thô `1px solid black` hoặc bóng đổ đen đậm không trong suốt.
- **CẤM** đặt nút bấm hoặc liên kết với các góc nhọn thô cứng (`0px` border-radius).
- **CẤM** load lại toàn bộ trang (full reload) khi tải tệp; mọi trạng thái phải chuyển tiếp mượt mà thông qua lớp phủ kính Apple Glass.

---

## 7. CÁC THÀNH PHẦN GIAO DIỆN CHUẨN HOÁ (CORE COMPONENTS)

### 7.1. Cây thư mục & Trình duyệt tệp (Tree Sidebar & Explorer)
- **Breadcrumb Navigation**: Hiển thị đường dẫn cây thư mục dạng pill nhỏ gọn, hỗ trợ click quay về các cấp cha.
- **Context Menu**: Menu chuột phải dạng Liquid Glass mờ bo góc 12px, có hành động: Đổi tên, Di chuyển, Xóa vào thùng rác.
- **Dropzone Kéo thả AirDrop**: Khung viền nét đứt thanh mảnh, tự động sáng ánh xanh `--apple-blue-glow` khi có tệp rê qua.

### 7.2. Soát xét Split-View & Bounding Box Focus Pulse
- **Document Canvas (Bên trái)**: Khung canvas hiển thị tài liệu với thanh công cụ trôi nổi (Floating Glass Toolbar) gồm: Thu phóng (Zoom in/out), Xoay 90°, Nút Fit-to-screen, và thanh chuyển trang nhiều trang.
- **Focus Pulse**: Khi người dùng hover chuột vào bất kỳ trường dữ liệu nào ở Form bên phải, vùng Bounding Box tương ứng trên Canvas sẽ phát sáng xung động (Pulse Animation) với đường viền xanh mạ bóng đổ khuếch tán.

### 7.3. Ma trận Đối soát 3 Lớp (Reconcile Table)
- **Trạng thái Thẻ nhãn (Pills)**:
  - `MATCHED` (Đã khớp): Nền xanh ngọc nhạt, chữ `--apple-green`, icon tích xanh.
  - `SUGGESTED` (Khuyến nghị): Nền vàng nhạt, chữ `--apple-amber`, icon chấm than.
  - `UNMATCHED` (Chưa khớp): Nền xám nhạt, chữ `--apple-text-secondary`.
  - `FAIL` / `REJECTED`: Nền đỏ nhạt, chữ `--apple-red`.

### 7.4. RAG Chat Drawer & Focus Pulse Citation
- **Khung Chat Dạng Kính**: Drawer trượt ra từ bên phải với vật liệu Liquid Glass, chia làm 2 bong bóng chat: Người dùng và AI Copilot.
- **Clickable Citation Pills**: Các trích dẫn pháp lý hoặc chứng từ (ví dụ `[Hóa đơn #12, Trang 1]`) là dạng pill bấm được, khi click sẽ tự động cuộn và bật Focus Pulse đến đúng vị trí tài liệu.

### 7.5. Bảng điều khiển Quản trị (Executive Dashboard)
- **Metric Bento Cards**: Các ô thống kê chỉ số chính (Tổng chi, Tổng thuế VAT, Số lượng HĐ, Tỷ lệ Pass) với số to `32px` font `tabular-nums`.
- **Biểu đồ Chart.js**: Tích hợp biểu đồ cột/đường với màu sắc chuẩn Apple Blue, Green, Amber; tooltip hiển thị dạng Liquid Glass pill.

### 7.6. Soát xét claim trong Workslop Guard (thiết kế)

Dùng nhãn chữ và biểu tượng cùng màu hiện hành: **Supported** xanh, **Contradicted** đỏ, **Unverified** vàng. Hiển thị severity riêng. Chọn claim bằng chuột hoặc bàn phím để mở trang, ô bảng hoặc đoạn nguồn. Dùng Focus Pulse khi người dùng không bật chế độ giảm chuyển động và viền tĩnh khi bật. Panel hiển thị nguyên văn nguồn, số sau chuẩn hóa và lý do kết luận.
