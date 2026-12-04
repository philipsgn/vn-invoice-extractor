# Golden Test Set (5 phút kiểm chứng VNExtract)

Bộ dữ liệu mẫu dùng để kiểm chứng trọn vẹn **Golden Flow 4 bước** dành cho kế toán SME & dịch vụ kế toán trên nền tảng VNExtract:

## 1. Thành phần bộ dữ liệu
1. `01_hd_gtgt_hop_le_duoi_5tr.xml`: Hóa đơn GTGT chuẩn TT78 trị giá **3.300.000đ** (< ngưỡng 5 triệu), đúng toán học & MST → Kỳ vọng **Hợp lệ**.
2. `02_hd_gtgt_tren_5tr_khop_sao_ke.xml`: Hóa đơn GTGT chuẩn TT78 trị giá **11.000.000đ** (vượt mốc 5 triệu, hình thức chuyển khoản `CK`, số `0000102`) → Kỳ vọng **Khớp 100%** với sao kê ngân hàng.
3. `03_hd_gtgt_tren_5tr_tien_mat_canh_bao.xml`: Hóa đơn GTGT chuẩn TT78 trị giá **8.800.000đ** (vượt mốc 5 triệu nhưng hình thức tiền mặt `TM`, số `0000103`) → Kỳ vọng kích hoạt **Cảnh báo Rule Pack 2026** (rủi ro không đủ điều kiện khấu trừ GTGT / chi phí không dùng tiền mặt từ 01/07/2025).
4. `04_sao_ke_ngan_hang_mau.csv`: Sao kê ngân hàng mẫu có 3 giao dịch: 1 khớp 100% với hóa đơn `0000102` (11.000.000đ), 1 giao dịch chưa có hóa đơn khớp (4.500.000đ) và 1 phí ngân hàng (55.000đ).

## 2. Kịch bản test nhanh 5 phút
1. Đăng nhập VNExtract → mở một Workspace (Personal hoặc Business).
2. Tại **Trung tâm Chứng từ**, kéo thả đồng thời 3 file `.xml` vào khu vực tải lên (chọn loại *Tự động nhận diện* hoặc *Hóa đơn GTGT & XML*).
3. Kiểm tra bảng kết quả & mở **Inspector** trên từng hóa đơn:
   - Hóa đơn `0000101` & `0000102`: số liệu bóc tách chuẩn, toán học khớp.
   - Hóa đơn `0000103`: xem cảnh báo **Rule Pack 2026** về thanh toán không dùng tiền mặt (> 5 triệu đồng, thanh toán `TM`).
4. Chuyển sang **Đối soát Hóa đơn** (`/reconcile`), tải lên `04_sao_ke_ngan_hang_mau.csv` và chạy đối soát → xác nhận hóa đơn `0000102` khớp sao kê `FT2631600102`.
5. Vào **Xuất MISA & Thuế** (`/exports`) → xuất tệp **MISA SME.NET 2024** hoặc **Bảng kê hóa đơn mua vào**.
