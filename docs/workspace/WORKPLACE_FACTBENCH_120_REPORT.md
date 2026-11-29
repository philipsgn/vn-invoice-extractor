# WorkplaceFactBench-VN — Kiểm toán độc lập 120 kịch bản

- Ngày đo 2026-11-29. Dataset `workplace_factbench_vn_v1.0`, seed `20261129`.
- SHA-256 của raw bytes `scenarios.jsonl` là `d526094b5a60d376a14868dab66141b8894ca630bf71ce4dc0cef01115499587`, khớp manifest.
- 120 kịch bản tổng hợp, gồm 36 dev / 144 claims và 84 test / 336 claims. Bốn miền có 30 kịch bản mỗi miền. Dev/test mỗi bên có 12 họ nguồn, giao bằng 0.
- Đo offline trên Intel Core i3-1115G4 (2 nhân / 4 luồng), Python 3.10.11, PyTorch 2.0.0+cpu, Transformers 4.36.2, `OMP_NUM_THREADS=2`. Nhánh tải mô hình đo được `torch_num_threads=2`. Mỗi CLI chạy trong tiến trình và SQLite/storage tạm riêng.

## RQ1 — Chất lượng BM25 và đối chiếu kết quả trước vá

| Tập | Macro-F1 trước vá tái lập | Macro-F1 sau vá [95% CI] | Accuracy / Micro-F1 sau vá | Localization | Document F1 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| All (120 / 480) | 0.922039 | 1.000000 [1, 1] | 1.000000 | 1.000000 | 1.000000 |
| Test (84 / 336) | 0.922528 | 1.000000 [1, 1] | 1.000000 | 1.000000 | 1.000000 |
| Mini mặc định (12 / 39) | 0.947531 | 0.947531 [0.870557, 1.000000] | 0.948718 | 1.000000 | 0.956522 |

Mỗi lượt có `extra_predictions = 0` và `missing_predictions = 0`. BM25 sau vá đúng 118/118 Supported, 134/134 Contradicted và 84/84 Unverified trên test, gồm 33/33 lỗi `PERCENT_VS_PP_MISMATCH` (trước vá 8/33). Trên all nhóm này tăng từ 11/47 lên 47/47. Corpus và báo cáo mini giữ nguyên SHA-256, mtime; CI của mini đến từ một lượt bổ sung 1.000 bootstrap.

Macro-F1 lấy trung bình F1 của ba verdict. Micro-F1 gộp TP/FP/FN. Document F1 dùng sự hiện diện của ít nhất một claim Contradicted, với 67 tài liệu dương và 17 âm trên test. Localization kiểm tra ID tài liệu nguồn và loại locator trong tập bằng chứng trả về cho claim có nguồn gold. Độ chính xác tọa độ, ô và offset được kiểm tra riêng ở suite UI. CI 95% dùng percentile bootstrap 1.000 lượt, lấy mẫu lại theo kịch bản với seed trong manifest. CI `[1, 1]` phản ánh không có dự đoán sai quan sát được trên corpus tổng hợp này; các kịch bản cùng họ vẫn có thể phụ thuộc nhau. Tập test này đã được xem khi chẩn đoán lỗi parser. Cần một tập khóa mới để đo khả năng khái quát hóa sau vá.

## RQ2 — Ablation và chi phí truy hồi

Test gồm 84 kịch bản / 336 claims. Mỗi cấu hình trả đúng số claim. Mean và p95 tính trên bước verification của từng kịch bản; cột tổng hợp phân bổ riêng thời gian NLI, gồm nạp và giải phóng mô hình, cho 84 kịch bản. Peak RSS lấy mẫu mỗi 5 ms trong tiến trình evaluator.

| Cấu hình | Macro-F1 trước vá | Macro-F1 sau vá [95% CI] | Δ so với BM25 full sau vá | Accuracy | Loc. | Doc F1 | Mean / p95 verification (ms) | Mean gồm NLI (ms) | Peak RSS (MiB) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 full | 0.922528 | 1.000000 [1, 1] | 0 | 1.000000 | 1 | 1.000000 | 17.454 / 35.973 | 17.454 | 37.95 |
| BM25 + Native 384D RRF | 0.922528 | 1.000000 [1, 1] | 0 | 1.000000 | 1 | 1.000000 | 21.522 / 32.081 | 21.522 | 49.18 |
| BM25 + E5-RRF | 0.922528 | 1.000000 [1, 1] | 0 | 1.000000 | 1 | 1.000000 | 1268.122 / 3363.624 | 1268.122 | 1204.75 |
| E5-RRF + Selective NLI | 0.922528 | 0.996765 [0.989828, 1] | −0.003235 | 0.997024 | 1 | 0.992593 | 1313.361 / 2097.599 | 1951.994 | 1686.23 |
| BM25 `no_unit_norm` | 0.486552 | 0.777778 [0.749076, 0.802211] | −0.222222 | 0.750000 | 1 | 1.000000 | 16.887 / 33.783 | 16.887 | 38.17 |
| BM25 `no_table_align` | 0.133333 | 0.133333 [0.118989, 0.146945] | −0.866667 | 0.250000 | 1 | 0.000000 | 15.477 / 28.078 | 15.477 | 41.70 |

BM25 toàn tập đo mean 85.341 ms, p95 169.122 ms, peak RSS 41.05 MiB. Mini mặc định đo mean 6.520 ms, p95 9.001 ms, peak RSS 31.50 MiB so với 11.929 ms, 16.926 ms và 179.91 MiB trong báo cáo cũ. Phiên bản evaluator mới chỉ nạp PyTorch khi đo nhánh mô hình, vì vậy peak RSS của BM25 là của CLI hiện tại, tách biệt khỏi bộ nhớ Flask và OCR.

- `no_unit_norm` giữ nguyên cách chọn giá trị, năm, mã thực thể, dấu và dấu phân cách. Nó tắt quy đổi bậc và tương thích đơn vị; 17/17 lỗi tiền tệ và 33/33 lỗi phần trăm so với điểm phần trăm bị bỏ sót. Phiên bản trước còn đổi cách chọn số, nên 0.486552 cũ không đo riêng hiệu ứng đơn vị.
- `no_table_align` thay căn chỉnh thực thể, chỉ tiêu và kỳ bằng giao từ khóa và loại hàng tổng hợp khỏi phép đối chiếu số. Tất cả claim test được trả Unverified. Localization vẫn đạt 1.0 vì điểm đó đo nguồn và loại locator, kể cả bằng chứng ngữ cảnh.
- Native RRF chạy bộ chiếu 384D và không nạp HF weights, kể cả khi cache có E5. Các cấu hình RRF có thể khác ngân sách ứng viên; kết quả này là so sánh cấu hình chạy được, không tách riêng hiệu ứng reranking.
- Hai lượt E5 đều ghi nhận `fts5_bm25+e5_rrf` trên 84/84 kịch bản. E5 được giải phóng trước khi tải mDeBERTa. NLI chạy 17 claim trong 53.645 s, sửa verdict một lần và tạo một Contradicted sai tại `vn_test_038`. Điều này giảm chất lượng so với BM25/E5 đơn trên corpus.
- Runtime sản phẩm giữ Fast Offline BM25 mặc định và kiểm tra RAM 1.200 MiB. `--ignore-ram-guard` chỉ áp dụng cho tiến trình nghiên cứu. Kết quả RSS của phép đo với override không chứng minh đủ RAM cho production khi Flask, OCR và tác vụ khác cùng chạy.

Lượt chạy toàn bộ cell notebook trên CPU lặp lại Macro-F1 của cả sáu cấu hình và cùng 17 lần gọi NLI. E5-RRF lần hai đo 852.940 ms/kịch bản, peak RSS 1303.20 MiB. E5-RRF + NLI đo 1272.176 ms/kịch bản gồm NLI, peak RSS 1863.29 MiB. Độ trễ và RSS dao động theo lần chạy trên máy đích.

## RQ3 — Kiểm chứng bộ công cụ

Lịch 8 người có 4 AB và 4 BA. Mỗi tổ hợp thứ tự × bộ Control có hai người; mỗi miền đóng góp hai kịch bản vào mỗi bộ. Trùng scenario ID và họ nguồn đều bằng 0. Số Supported / Contradicted / Unverified lần lượt là 11/10/11 ở Set_X và 12/12/8 ở Set_Y. Cân bằng điều kiện qua hai bộ giảm nhiễu do các tỷ lệ này khác nhau.

Dry-run trên sáu người mô phỏng cho chênh lệch thời gian −66.333 giây, tỷ lệ bỏ sót −0.1528 và tỷ lệ báo động nhầm −0.1000. Cohen’s κ = 0.830508. Đây là kiểm tra công cụ. Đo RQ3 với người thật và kiểm thử trình duyệt live chưa thực hiện. Xem [giao thức RQ3](RQ3_USER_STUDY_PROTOCOL.md).

## Cổng nghiệm thu hệ thống

- Python 3.10.11 hoàn thành 213 test trong 76.41 giây. Hai test E2E API xác nhận RAM Guard dưới ngưỡng. Node DOM hoàn thành 19 test.
- Import Flask, healthcheck, backup và restore bản sao đều thoát mã 0. SQLite ở chế độ WAL có 29 bảng, `integrity_check = ok` và `foreign_key_check = 0`.
- Notebook qua validator nbformat 4.4 và chạy trọn trên CPU offline, với SHA-256 cố định của corpus synthetic. Chưa đo trên GPU.
- SHA-256 và mtime giữ nguyên cho DB gốc, 439 tệp storage và 4 tệp mini. DB có SHA-256 `30a9283ba0ef9d02ebd360cc550b9cb217c0acb423be4cd72dcebc6f09ee9505`, mtime Unix/ns `1795923780457175900`. Snapshot storage gồm 1.256 mục, có SHA-256 `a53f79316197d0cf47c0b3bf8faf0de3ae66438df7355e2826c40c4ce78d964b`.
