# WORKFLOW: Huấn luyện Mô hình Ngoại vi qua Kaggle GPU (Kaggle Training)

> Hướng dẫn đóng gói và thực hiện huấn luyện/fine-tune các mô hình AI nặng (LayoutLMv3 All-in-One, Qwen 2.5 LoRA) trên Kaggle GPU để tuân thủ nguyên tắc không train cục bộ trên máy i3.

---

## 1. NGUYÊN TẮC BẤT BIẾN
- **TUYỆT ĐỐI KHÔNG** chạy script train hoặc fine-tune trên máy trạm cục bộ.
- Mọi mô hình nặng phải được huấn luyện trên môi trường Cloud GPU miễn phí (Kaggle/Google Colab).

---

## 2. QUY TRÌNH HUẤN LUYỆN LAYOUTLMV3 ALL-IN-ONE (49 BIO TAGS)
1. Sử dụng notebook có sẵn tại `kaggle/kaggle-train-all-in-one-layoutlmv3.ipynb`.
2. Tải tập dữ liệu nhãn hóa đơn Việt Nam lên Kaggle Dataset.
3. Kích hoạt GPU T4 x2 hoặc P100 trên Kaggle.
4. Chạy quá trình huấn luyện với learning rate $5e-5$, batch size $8$, warm-up $10\%$.
5. Sau khi đạt Macro F1 $\ge 0.92$, tải trọng số mô hình đã đóng gói về máy cục bộ.
6. Đặt trọng số vào thư mục `models/layoutlmv3_all_in_one/`.

---

## 3. QUY TRÌNH FINE-TUNE QWEN 2.5 QLORA CHO HỎI ĐÁP THUẾ
1. Sử dụng notebook `kaggle/kaggle-finetune-qwen-invoice.ipynb`.
2. Nạp dữ liệu văn bản pháp quy: Thông tư 219/2013/TT-BTC, Thông tư 78/2021/TT-BTC, Nghị định 123/2020/NĐ-CP.
3. Áp dụng kỹ thuật 4-bit QLoRA (Rank = 16, Alpha = 32) để giảm tải VRAM.
4. Xuất mô hình và chuyển đổi sang định dạng GGUF (chế độ lượng tử hóa `Q4_K_M`).
5. Tải tệp `.gguf` về máy trạm và đặt vào `models/qwen_gguf/` để nạp offline trên CPU qua `llama-cpp-python`.
