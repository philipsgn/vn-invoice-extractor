# RULE: Hardware Resource Constraints & Thread Clamping

> **RULE ID**: `RULE_HARDWARE_LIMITS`  
> **Cấu hình máy đích**: Intel Core i3 (2 Cores, 4 Threads), 8GB RAM (dung lượng trống ~1GB).

---

## 1. NGUYÊN TẮC CỐT LÕI

1. **Khống chế luồng tính toán CPU (Thread Clamping)**:
   - Trong mã nguồn Python:
     ```python
     import torch
     torch.set_num_threads(2)
     try:
         if torch.get_num_interop_threads() != 2:
             torch.set_num_interop_threads(2)
     except Exception:
         pass
     ```
   - Trong môi trường hệ thống:
     `OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=2`, `NUMEXPR_NUM_THREADS=2`.
2. **Khóa suy luận phần cứng (Inference Worker Lock)**:
   - Duy trì duy nhất **1 worker suy luận đồng thời** thông qua `inference_lock = threading.Lock()`.
   - Các tác vụ CPU nhẹ (Excel, CSV, trích xuất text PyMuPDF) có thể chạy bất đồng bộ nhưng tổng luồng không vượt quá 2.
3. **Cấm huấn luyện cục bộ (No Local Training)**:
   - **TUYỆT ĐỐI KHÔNG** train hoặc fine-tune LayoutLMv3, Qwen LoRA cục bộ trên máy trạm này.
   - Mọi tác vụ huấn luyện nặng phải đóng gói qua Notebook để chạy trên Kaggle/Colab GPU.
