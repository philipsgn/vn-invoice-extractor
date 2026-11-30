# WORKFLOW: Bổ sung Trình Trích xuất Mới (Add Extractor)

> Quy trình tích hợp một engine trích xuất mới (Model, Rule Parser, hoặc OCR Backend) thông qua giao diện trừu tượng `BaseExtractor`.

---

## BƯỚC 1: KẾ THỪA TỪ BASEEXTRACTOR
1. Mọi extractor mới phải được đặt trong thư mục `src/extractors/` và kế thừa lớp `BaseExtractor`:
   ```python
   from src.extractors.base import BaseExtractor

   class CustomInvoiceExtractor(BaseExtractor):
       def extract(self, file_path: str, mime_type: str, **kwargs) -> dict:
           # Trích xuất và trả về cấu trúc chuẩn:
           # {
           #   "seller_name": ..., "seller_mst": ..., "invoice_date": ...,
           #   "total_amount": ..., "line_items": [...], "confidence": ...
           # }
           pass
   ```

## BƯỚC 2: TÍCH HỢP VÀO ORCHESTRATOR
1. Đăng ký extractor mới trong `src/pipeline/orchestrator.py` dựa trên kết quả phân loại của `src/pipeline/classifier.py`.
2. Đảm bảo toàn bộ kết quả trả về đều đi qua hàm chuẩn hóa `_safe_cast_to_numeric`.

## BƯỚC 3: KIỂM SOÁT PHẦN CỨNG & INFERENCE LOCK
1. Nếu extractor có sử dụng PyTorch hoặc mô hình nặng, bắt buộc phải được gọi bên trong khối `with inference_lock:` để đảm bảo chỉ có 1 worker chạy đồng thời.
2. Thiết lập `torch.set_num_threads(2)` trước khi gọi suy luận.

## BƯỚC 4: KIỂM THỬ ĐƠN VỊ & ĐO HIỆU NĂNG
1. Viết test case trong `tests/test_unit.py` kiểm tra độ chính xác và xử lý lỗi khi tệp hỏng.
2. Đo RAM và thời gian thực thi, đảm bảo không vượt quá giới hạn tài nguyên máy i3.
