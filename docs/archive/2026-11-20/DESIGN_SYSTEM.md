# DESIGN_SYSTEM.md — Apple / macOS Inspired Design Tokens & UI Guidelines

Tài liệu này xác định các quy chuẩn thiết kế giao diện người dùng (UI/UX) cho hệ thống **VN-Invoice Studio**, lấy cảm hứng từ ngôn ngữ thiết kế của Apple (macOS Sonoma / Sequoia và Safari).

---

## 1. BẢNG MÀU THÍCH ỨNG (ADAPTIVE COLOR SYSTEM)

### Chế độ Sáng (Light Mode - Mặc định)
```css
:root {
  --apple-bg: #F5F5F7;               /* Nền canvas trung tính của Apple */
  --apple-stage: #EFEFF2;            /* Nền sân khấu hiển thị tài liệu */
  --apple-card: #FFFFFF;             /* Nền các thẻ Bento và cửa sổ */
  --apple-card-hover: #FAFAFC;
  --apple-sidebar: rgba(245, 245, 247, 0.94);
  --apple-glass: rgba(255, 255, 255, 0.85);
  --apple-glass-border: rgba(255, 255, 255, 0.75);
  --apple-border: rgba(0, 0, 0, 0.08);
  --apple-border-subtle: rgba(0, 0, 0, 0.04);
  --apple-text-primary: #1D1D1F;     /* Màu chữ đen Apple */
  --apple-text-secondary: #86868B;   /* Màu chữ xám mô tả */
  --apple-text-tertiary: #A1A1A6;    /* Màu nhãn phụ */
  
  --apple-blue: #0071E3;             /* System Blue - Nút chính & Active */
  --apple-blue-hover: #0077ED;
  --apple-blue-glow: rgba(0, 113, 227, 0.18);
  
  --apple-green: #34C759;            /* System Emerald - Khớp chính xác & Hợp lệ */
  --apple-green-glow: rgba(52, 199, 89, 0.16);
  
  --apple-amber: #FF9F0A;            /* Warm Amber - Cảnh báo cần xem xét */
  --apple-amber-glow: rgba(255, 159, 10, 0.16);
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
