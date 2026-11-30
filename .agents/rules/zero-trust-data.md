# RULE: Zero Trust Data & Financial Normalization

> **RULE ID**: `RULE_DATA_ZERO_TRUST`  
> **Áp dụng**: Tất cả các module xử lý dữ liệu số, pipeline trích xuất, rule engine, xuất file và giao diện hiển thị.

---

## 1. NGUYÊN TẮC CỐT LÕI

Dữ liệu đầu vào từ OCR, mô hình AI hay người dùng nhập đều là **KHÔNG ĐÁNG TIN CẬY (UNTRUSTED)** cho đến khi được chuẩn hóa qua hàm an toàn.

1. **Chuẩn hóa số liệu bắt buộc**:
   - Mọi giá trị tài chính (tổng tiền, tiền trước thuế, VAT, đơn giá, số lượng, thuế suất) phải đi qua `_safe_cast_to_numeric` trong `src/pipeline/orchestrator.py`.
   - Bắt buộc xử lý dấu phân cách hàng nghìn kiểu Việt Nam (`80.000` $\rightarrow$ `80000.0`) và dấu phẩy thập phân (`80,5` $\rightarrow$ `80.5`).
2. **Cấm ép kiểu trực tiếp**:
   - **Tuyệt đối không** gọi `float(val)`, `int(val)`, hoặc `sum(val)` trực tiếp trên chuỗi chưa qua làm sạch.
3. **Hiển thị giao diện an toàn**:
   - Ở tầng Jinja2 Templates, mọi giá trị tiền tệ bắt buộc phải đi qua filter `| safe_currency`.
   - Nếu dữ liệu rỗng hoặc sai định dạng, filter trả về `0 đ` hoặc `--` thay vì làm sập ứng dụng (không sinh lỗi HTTP 500).
4. **Optimistic Locking**:
   - Khi chỉnh sửa dữ liệu tài chính, bắt buộc truyền `version`. Nếu `version != current_version`, trả về HTTP 409 Conflict.
