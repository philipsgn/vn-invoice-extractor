# RULE: Multi-Tenant Data Isolation (Tenant Isolation)

> **RULE ID**: `RULE_SEC_TENANT_ISOLATION`  
> **Áp dụng**: Tất cả các tầng Service, Repository, Blueprint routes, SQL queries và RAG indexers.

---

## 1. NGUYÊN TẮC CỐT LÕI

1. Mọi tài nguyên thuộc nghiệp vụ (`documents`, `folders`, `jobs`, `extraction_results`, `review_history`, `reconciliation_batches`, `bank_statements`, `export_batches`, `knowledge_bases`, `document_chunks`) **BẮT BUỘC** gắn liền với một `workspace_id`.
2. Mọi truy vấn `SELECT`, `UPDATE`, `DELETE` trên các bảng dữ liệu nghiệp vụ **BẮT BUỘC** phải có điều kiện `workspace_id = ?` trong mệnh đề `WHERE` hoặc thông qua JOIN với bảng cha sở hữu trực tiếp `workspace_id`.
3. Tuyệt đối không bao giờ tin cậy chỉ `document_id` hoặc `folder_id` gửi từ client mà không xác thực rằng `id` đó thuộc về `workspace_id` hiện hành của session.

---

## 2. QUY CHUẨN MÃ NGUỒN PYTHON

```python
# CHUẨN: Luôn truyền workspace_id và lọc bắt buộc
cursor.execute(
    "SELECT id, filename, total_amount, status FROM documents WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL",
    (document_id, workspace_id)
)

# SAI: Chỉ lọc theo id (Lỗ hổng rò rỉ dữ liệu chéo workspace)
# cursor.execute("SELECT * FROM documents WHERE id = ?", (document_id,))
```

---

## 3. LƯU TRỮ TỆP CỤC BỘ

Mọi tệp nhị phân tải lên hoặc tệp xuất khẩu bắt buộc phải phân vùng thư mục theo `workspace_id`:
- Tệp gốc: `data/storage/<workspace_id>/<sha256[:2]>/<sha256>.<ext>`
- Tệp xuất: `data/exports/<workspace_id>/<filename>`
- Tệp tri thức: `data/kb/<workspace_id>/<kb_id>/`
