# RULE: Apple macOS Bento Glass Design Rules

> **RULE ID**: `RULE_UI_APPLE_DESIGN`  
> **Áp dụng**: Tất cả các tệp HTML templates, CSS và JS controllers.

---

## 1. NGUYÊN TẮC CỐT LÕI

1. **Design Tokens**: Sử dụng các biến CSS định nghĩa trong `DESIGN_SYSTEM.md` (`--apple-bg`, `--apple-stage`, `--apple-card`, `--apple-glass`, `--apple-blue`, `--apple-green`, `--apple-amber`, `--apple-red`).
2. **Hình học Bo góc Squircle**:
   - Container / Thẻ Bento: `20px` – `24px`.
   - Card con / Preview frame: `14px`.
   - Control / Input / Dropdown: `10px`.
   - Buttons / Badges / Status pills: `9999px`.
3. **Kính lỏng (Liquid Glass)**:
   - `backdrop-filter: blur(24px) saturate(180%)`.
   - Viền phản quang mảnh `rgba(255, 255, 255, 0.75)` hoặc `rgba(255, 255, 255, 0.12)`.
   - Bóng mờ khuếch tán, không dùng bóng đen đục thô.
4. **Phông số tài chính**:
   - Monospace + `tabular-nums` (`font-variant-numeric: tabular-nums`).
5. **CẤM**:
   - Cấm dùng 3 nút tròn đỏ/vàng/xanh giả lập macOS window controls.
   - Cấm viền `1px solid black`.
   - Cấm full-page reload khi upload tệp; phải dùng Glass Overlay và cập nhật bất đồng bộ.
