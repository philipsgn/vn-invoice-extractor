---
description: AI Extraction Workflows
---


1. Tầng Trực quan & Ngôn ngữ (Vision & Language Layer)
Đây là nơi AI "nhìn" và "đọc" tài liệu.

OCR (PaddleOCR/VietOCR): Nhận diện tọa độ và chuyển hình ảnh chữ viết thành văn bản thô (Text).

Document AI Models (LayoutLMv3): Đây là AI hiểu ngữ cảnh đa phương thức (Multimodal). Nó không chỉ đọc chữ mà còn hiểu vị trí của chữ (Ví dụ: Chữ nằm dưới chữ "Tổng tiền" thì khả năng cao là số tiền cần trích xuất).

2. Tầng Chuẩn hóa & Sửa lỗi (Normalization & Correction Layer)
Dữ liệu AI trích xuất ra thường bị méo mó, lỗi chính tả hoặc sai định dạng. Workflow cần các bước để "dọn dẹp":

Post-processing (BIO Repair): Sửa lỗi các nhãn thực thể bị đứt gãy hoặc gán nhãn sai dựa trên quy tắc chuỗi (B-Entity, I-Entity).

Data Standardizing: Chuyển đổi các định dạng ngày tháng (đổi 26/05/2026 hoặc 26 May 2026 về dạng chuẩn YYYY-MM-DD) và định dạng số.

3. Tầng Nghiệp vụ & Ra quyết định (Business Logic & Decision Layer)
Đây là nơi dữ liệu trích xuất được đưa vào môi trường thực tế của doanh nghiệp.

Rule Engine / Agent AI: Áp các bộ luật để kiểm tra tính hợp lệ (Toán học, Mã số thuế, chính sách công ty).

Human-in-the-loop (HITL): Nếu AI không tự tin (Confidence score thấp) hoặc dữ liệu phạm luật, workflow sẽ dừng lại và đẩy sang giao diện sửa lỗi cho con người (Validation UI). Nếu dữ liệu sạch, workflow tự động đẩy thẳng vào ERP/CRM.