# Thẩm định KIE_invoice_minimal so với VNExtract

Ngày đối chiếu lại: 2026-12-09 (Asia/Bangkok). VNExtract: `main`, `2800f101ccd61fa1b76f65e8c36d309df0020368`. Repo tham khảo: [`72b8469195e68c83e7ee373a551bb6dd00cabc7e`](https://github.com/huyhoang17/KIE_invoice_minimal/tree/72b8469195e68c83e7ee373a551bb6dd00cabc7e), commit ngày 2022-05-30.

**Kết luận: chưa có bằng chứng GCN này đánh bại VNExtract cho hóa đơn GTGT B2B. Bản nguyên trạng không thay thế được extractor 49 BIO + bảng dòng hàng. Chọn: GIỮ LAYOUTLMv3 + NÂNG CẤP DỮ LIỆU.** Đây là thẩm định mã nguồn, không phải kết quả chạy đối đầu; tên file không hàm ý đã có benchmark accuracy/latency.

Phạm vi: đọc source/config, cây repo, metadata ZIP và quét toàn bộ tensor safetensors cục bộ; đối chiếu bài Viblo và tài liệu model/ZeroGPU. Không chạy mã/model bên ngoài, không cài dependency, train, gọi production, đọc DB hay sửa code. Chỉ cập nhật tài liệu đánh giá này; không commit/push. Không có số đo latency/RSS đối đầu; những ước lượng bên dưới không phải benchmark thực nghiệm.

## 1. Phân biệt kiến trúc dự kiến và hệ thống đang được nghiệm thu

VNExtract có đường `PaddleOCR → VietOCR → LayoutLMv3 All-in-One → BIO repair / rule-table parser → Rule Pack 2026`. Cấu hình cục bộ có **49 lớp = B/I của 24 loại entity + O**, gồm seller/buyer, MST, số/ngày hóa đơn và 9 loại `ITEM_*`. Đây là nhãn token, không phải 49 trường độc lập. [Model config cục bộ, không track trên main](../../models/layoutlmv3_all_in_one/config.json), [inference/sliding window](../../inference/web_app/app.py), [ColumnTableExtractor](../../src/rules/column_table_extractor.py).

HF entrypoint trong source mặc định `VNEXTRACT_EXTRACTION_BACKEND=ocr_rules`: **LayoutLMv3 bị guard vô hiệu hóa khi chọn chế độ này**, còn app cục bộ mặc định `layoutlmv3`. Không suy cấu hình live hiện tại chỉ từ default source. Báo cáo live đang lưu ghi nhận batch OCR/rules 5/5 chạy được nhưng 5/5 thiếu dòng hàng, còn lỗi MST/KCT/VAT; đây không phải phép đo checkpoint FP32 mới. [Worker](../../deploy/hf_space_app.py), [báo cáo nghiệm thu](LIVE_ACCEPTANCE_REPORT.md).

**Đính chính checkpoint:** lần quét độc lập ngày 09/12 xác nhận file hiện tại **503.847.324 bytes**, SHA-256 `e2234d46649643e88fc1844e242d45f776346dc2d2ef4f02856f96dda1e1f400`, **216 tensor F32 được serialize, 0 giá trị NaN/Inf**. `integrity_report.json` đi kèm khai báo 216 parameter tensors + 1 buffer và một validation forward hữu hạn; trong lượt nghiên cứu này chỉ xác minh độc lập dữ liệu file, không chạy lại forward. Thông tin 4 NaN trong ADR-041/bản báo cáo cũ thuộc checkpoint trước, không áp dụng cho file mới. Trọng số hữu hạn không chứng minh accuracy, khả năng unseen layout hay nghiệm thu live.

## 2. Repo GCN thực sự cung cấp gì?

Cây đã đọc: `api.py`, `app.py`, `configs.py`, `backend/{saliency,text_detect,kie}`, `models/{saliency,text_detect,kie}`, `requirements.txt`, `Makefile`, ảnh MC-OCR và các thư mục kết quả. `weights/` chỉ có `.gitkeep`; README dẫn trọng số/preprocessed data sang Google Drive và còn TODO phần preprocess. Không có bộ training/evaluation tái lập kèm split/metrics trong cây repo được đọc.

Pipeline thực tế là **hai tiến trình**: FastAPI tải U2NETP + CRAFT + VietOCR; Streamlit tải GCN và thêm một VietOCR. `/mcocr/` trả ảnh/OCR cells, còn GCN KIE chạy ở phía Streamlit sau khi gọi API. Không phải một endpoint KIE hoàn chỉnh tương đương remote-worker contract của VNExtract. [API](https://github.com/huyhoang17/KIE_invoice_minimal/blob/72b8469195e68c83e7ee373a551bb6dd00cabc7e/api.py), [Streamlit](https://github.com/huyhoang17/KIE_invoice_minimal/blob/72b8469195e68c83e7ee373a551bb6dd00cabc7e/app.py).

| Thành phần | Bằng chứng source |
| --- | --- |
| Model dùng khi inference | **Residual Gated GCN, L=4, hidden=512**, graph normalization, residual và dense concatenation/projection qua từng lớp. Không lấy cấu hình minh họa L=5 ở `__main__` làm cấu hình triển khai. |
| Node | Một OCR cell sau bước ghép dòng; 10 số hình học = 8 tọa độ polygon + width/height. Text mã hóa ký tự → embedding 512 → BiLSTM 1 lớp, hai chiều, lấy trung bình hidden cuối; cộng với embedding hình học. Không có visual feature crop riêng trong GCN; ảnh được dùng ở các bước trước. |
| Edge | Có hướng i→j nếu `abs(dy) <= 3 * height_i`; feature `[dy, dx]`. Duyệt mọi cặp node: khâu xây graph O(N²), không phải k-NN hay quan hệ dòng/cột được học. |
| Message passing / loss | Gate sigmoid trên edge; tổng có chuẩn hóa lân cận. Loss có OHEM tỷ lệ 3 và `CrossEntropyLoss(ignore_index=-100)`; không có loss row/cell association. |
| Decoder | MLP **512→256→128→5**, softmax/argmax rồi nối text theo lớp. Không BIO/CRF và không decoder bảng. |

Các thông số trên nằm ở [loader và graph construction](https://github.com/huyhoang17/KIE_invoice_minimal/blob/72b8469195e68c83e7ee373a551bb6dd00cabc7e/backend/kie/kie_utils.py#L14) và [GatedGCNNet/loss](https://github.com/huyhoang17/KIE_invoice_minimal/blob/72b8469195e68c83e7ee373a551bb6dd00cabc7e/models/kie/gated_gcn.py#L143).

**Output chính xác:** `OTHER, ADDRESS, SELLER, TIMESTAMP, TOTAL_COST`; decoder chỉ xuất bốn trường khác OTHER. Không có buyer/MST/VAT/số hóa đơn/quantity/unit_price hay danh sách `line_items`, row ID, column ID. Với `merge_text=True`, ghép cả dòng trước node classification còn có thể gộp nhiều cột mang nhãn khác nhau. `get_max=True` mặc định khiến nhánh lọc confidence `score_ths=0.82` không được dùng; không xem đây là abstention đã hiệu chuẩn. [Config](https://github.com/huyhoang17/KIE_invoice_minimal/blob/72b8469195e68c83e7ee373a551bb6dd00cabc7e/configs.py), [decoder](https://github.com/huyhoang17/KIE_invoice_minimal/blob/72b8469195e68c83e7ee373a551bb6dd00cabc7e/backend/kie/kie_utils.py#L210).

### Không đánh đồng với bài Viblo

[Bài Viblo](https://viblo.asia/p/deep-learning-key-information-extraction-from-document-using-graph-convolution-network-bai-toan-trich-rut-thong-tin-tu-hoa-don-voi-graph-convolution-network-djeZ1yPGZWz) có ví dụ SROIE với 4 lớp GCNConv/ChebConv, 5 lớp nhãn và loss NLL/cross-entropy. Bài còn mô tả paper Invoice-GCN với 5 layers, 28 outputs và F1 khoảng 0,93 trên dữ liệu riêng. **Con số đó không phải benchmark của repo MC-OCR này, càng không chứng minh chất lượng trên hóa đơn GTGT Việt Nam.** Repo triển khai Gated GCN/DGL, không phải nguyên mẫu PyTorch Geometric trong bài viết.

## 3. Đối đầu theo sáu tiêu chí

| Tiêu chí | KIE_invoice_minimal | VNExtract và kết luận có căn cứ |
| --- | --- | --- |
| Unseen layouts MISA/VNPT/Viettel/BKAV | Quan hệ tương đối là một inductive bias hữu ích; không thấy đánh giá giữ riêng nhà cung cấp/template B2B. MC-OCR receipt không đại diện đủ GTGT. | Có synthetic template holdout đã kiểm tra bên dưới, nhưng chưa chứng minh unseen vendor thật. Không thể công bố bên nào accuracy cao hơn. |
| Bảng nhiều dòng / 49 BIO | Chỉ 5 node classes, output phẳng; không giải mã quan hệ cell–row. Chuyển sang 49 lớp là một model/dataset/decoder mới phải train lại. | Đã có 49 BIO, word-budget sliding window và row/column reconstruction. Phạm vi schema phù hợp hơn; kết quả ảnh live hiện vẫn thiếu dòng hàng, nên capability chưa đồng nghĩa chất lượng. |
| Nghiêng / nhăn / bóng đổ | U2NETP tách foreground, mask → contour lớn nhất → `minAreaRect` → warp. Có thể giảm nền và góc quay; không tái tạo chữ bị mất, không dewarp nếp nhăn hay khử bóng đổ một cách bảo đảm. | Stage 1 đang gọi normalize: xoay landscape và resize theo chiều rộng 1588. Không có U2Net/dewarp trong đường gọi này. Alignment là khoảng trống đáng thử, nhưng không tự sửa lỗi ngữ nghĩa/table. |
| Tốc độ / RAM / dependency | Head GCN nhỏ hơn LayoutLMv3; toàn chuỗi còn CRAFT/U2NETP/VietOCR, hai tiến trình và graph O(N²). Chưa có số CPU/RSS đối đầu. | Cũng có OCR + activation/cache đáng kể. Chưa có căn cứ bảo đảm toàn pipeline dưới 1GB RAM trống. Không dùng thời gian GPU hay synthetic digital-PDF để suy tốc độ i3. |
| Dữ liệu và chi phí chuyển đổi | Chuyển token/bbox tương đối dễ; ghép cell đa nhãn, row association, retrain head và harden graph là phần tốn công. Bỏ nhãn về 5 lớp làm mất yêu cầu sản phẩm. | ZIP hiện có giữ đủ 49 nhãn; tiếp tục sửa data/OCR alignment ít thay đổi hệ thống hơn. Cần ground truth thật, không chỉ tăng số ảnh tổng hợp. |
| So với các hướng hiện đại | GCN receipt này là tham khảo thiết kế cũ, không có bằng chứng SOTA B2B. PICK là một kiến trúc graph khác; VLM là hướng khác nữa. | LayoutLMv3 sạch + parser/rules vẫn là baseline hợp lý theo schema và tài sản hiện có; không tuyên bố SOTA hay thắng VLM khi chưa đo cùng bài toán. |

Điểm quan trọng ở alignment: `make_warp_img` dùng **hình chữ nhật minAreaRect**, không phải detector tìm đúng bốn góc phối cảnh của giấy. Có lệnh warpPerspective không đồng nghĩa khử được mọi méo phối cảnh. README cũng ghi thiếu orientation classifier. [Alignment source](https://github.com/huyhoang17/KIE_invoice_minimal/blob/72b8469195e68c83e7ee373a551bb6dd00cabc7e/backend/backend_utils.py#L246), [VN preprocessing](../../inference/image_preprocessor.py).

## 4. Tài nguyên và khả năng triển khai

| Hạng mục | Đã xác minh / giới hạn |
| --- | --- |
| Trọng số GCN thực tế | Không có trong Git. Google Drive HEAD trả HTTPError; chưa đọc checkpoint nên **không xác nhận được byte size, tính toàn vẹn hoặc chất lượng**. |
| Ước lượng từ kiến trúc | Tính tĩnh theo source, alphabet 201 ký tự: **13.425.157 parameters**, tương đương **53.700.628 bytes ≈ 51,21 MiB nếu toàn bộ FP32**. Đây không phải kích thước file checkpoint đo được, càng không phải peak RSS. |
| Graph memory | Worst case E=N(N−1). Với N=500, chỉ một tensor edge `[249500,512]` FP32 đã khoảng **487 MiB**; thực tế E phụ thuộc lọc dy. Inference `run_predict` không bọc no_grad/inference_mode nên không được mặc định coi chỉ tốn RAM weights. |
| VNExtract local weights | LayoutLMv3 **503.847.324 bytes**; VietOCR **151.815.373 bytes**. Chưa gồm PaddleOCR, activations và runtime. Layout checkpoint mới đã qua quét finite nêu trên; chưa đo accuracy đối đầu trong đợt nghiên cứu này. |
| CPU i3, 2 threads, RAM trống ~1GB | **Không GO nguyên trạng cho repo tham khảo**: default device=cuda, bộ dependency CUDA cũ, không clamp 2 threads; GUI còn gọi thống kê GPU. Có nhánh CPU ở vài hàm không đủ chứng minh toàn app chạy CPU. GCN-only có triển vọng nhẹ hơn, nhưng phải port và đo toàn chuỗi mới kết luận fit RAM/latency. |
| HF ZeroGPU | Không drop-in: repo pin torch 1.8.1, torchvision 0.9.1, dgl-cu111 0.7.1; còn FastAPI + Streamlit, chưa có Gradio/spaces.GPU. Phải port dependency/native DGL và hợp nhất serving, kiểm chứng fork/device thực tế; không kết luận DGL vĩnh viễn không chạy được. |

[Requirements tham khảo](https://github.com/huyhoang17/KIE_invoice_minimal/blob/72b8469195e68c83e7ee373a551bb6dd00cabc7e/requirements.txt) còn pin VietOCR 0.3.6, NumPy 1.21.3; source có `np.int` và CRAFT import `torchvision.models.vgg.model_urls`. Không cài chồng bộ pin này vào VNExtract. [ZeroGPU docs hiện hành](https://huggingface.co/docs/hub/spaces-zerogpu) yêu cầu Gradio và các bản PyTorch được hỗ trợ từ 2.8; compatibility native extension phải thử riêng.

Hai rủi ro số học đọc được: `prepare_pipeline` chia min–max **không epsilon/guard**; graph không có edge còn gọi min/max trên mảng rỗng. Probe độc lập đúng công thức trên hai box cùng chiều cao tạo **12 giá trị không hữu hạn/20**, không phải model benchmark. NumPy local 1.26.4 cũng không còn `np.int`. Không suy diễn rằng checkpoint GCN chắc chắn hỏng; đây là các đường lỗi cần harden trước khi thử nghiệm. [Source normalization](https://github.com/huyhoang17/KIE_invoice_minimal/blob/72b8469195e68c83e7ee373a551bb6dd00cabc7e/backend/kie/kie_utils.py#L76).

## 5. Dataset hiện có: không phải bắt đầu lại từ số 0

Đọc ZIP `data/training/layoutlmv3_all_in_one_vietnamese_dataset.zip`: **924.678.251 bytes**, 3.197 PNG + 3 JSONL; train **2.034**, validation **360**, test **803**. Record có `tokens`, `bboxes`, `ner_tags`, image identifiers; quan sát đủ cả 49 tag IDs. Không có row_id/column_id tường minh.

Nhóm ID ở train/validation: 11 template; test riêng `banhang_layout_03` (200), `gtgt_layout_08` (303), `gtgt_layout_10` (300). Giao ID train–val/train–test bằng 0; giao tên nhóm template train–test bằng 0. Khớp [generator/split](../../scripts/generate_all_in_one_dataset.py). Đây mới là kiểm tra tên/nhóm; **chưa hash ảnh để loại near-duplicate hay xác nhận holdout nhà cung cấp thật**.

Chuyển dữ liệu sang graph có thể tái dùng token text và bbox 4 tọa độ để tạo 8 góc + width/height. Nhưng repo tham khảo phân loại cell đã ghép dòng; một dòng có thể chứa nhiều BIO type. Không có phép chuyển lossless mặc định sang 5 lớp. Muốn giữ nhiệm vụ B2B phải đổi label/head, cách tạo node, xây row/cell decoder và train/evaluate lại. BIO không tự cung cấp đầy đủ quan hệ các cell của một dòng hàng nhiều dòng chữ. Chi phí chính nằm ở ground truth, decoder và kiểm chứng, không ở viết converter JSON.

## 6. Đặt cạnh PICK và VLM hiện đại

| Hướng | Khác biệt đọc được | Ý nghĩa cho VNExtract |
| --- | --- | --- |
| LayoutLMv3 FP32 sạch + table/rule parser | Token classifier 49 lớp hiện có, parser riêng cho grouping và Rule Pack riêng cho nghiệp vụ. | Ưu tiên đánh giá checkpoint sạch và nâng cấp dữ liệu. FP32 không là bằng chứng tự hết mọi lỗi train hay tăng accuracy. |
| PICK | Source `PICKModel`: encoder nhận image/text/boxes → graph learning GLCN → decoder BiLSTM/MLP/CRF, output IOB; khác GatedGCN 5 lớp của repo tham khảo. | Giàu cấu trúc hơn để tham khảo, vẫn cần nhãn và row reconstruction; không tự trở thành parser GTGT hoàn chỉnh. PICK cũng không phải SOTA mới của 2026. |
| Qwen2.5-VL-3B | Config là `Qwen2_5_VLForConditionalGeneration`, không phải token classifier. Model card có structured document output. | Có thể thử ở worker GPU, nhưng phải map schema, kiểm số học và nguồn bằng chứng; đầu ra sinh không được tin như dữ liệu kế toán đã duyệt. |
| PaddleOCR-VL | Config đã đọc của v1.8 là `PaddleOCRVLForConditionalGeneration`, bfloat16. Tài liệu hiện hành mô tả layout/reading-order + VLM 0.9B nhận dạng vùng và lắp Markdown/JSON. | Phù hợp để tham khảo parsing/table hơn demo 4 trường, nhưng không chứng minh đúng MST/VAT/KCT B2B Việt Nam. Đây là pipeline khác, không phải thay một file weight của PaddleOCR 2.7.3 hiện tại. |

Nguồn: [PICK model, commit d8060db](https://github.com/wenwenyu/PICK-pytorch/blob/d8060db56330372c336290fd56fb50c5d2b092f8/model/pick.py), [decoder](https://github.com/wenwenyu/PICK-pytorch/blob/d8060db56330372c336290fd56fb50c5d2b092f8/model/decoder.py); [Qwen config, revision 66285546](https://huggingface.co/Qwen/Qwen2.5-VL-3B-Instruct/blob/66285546d2b821cf421d4f5eb2576359d3770cd3/config.json), [model card](https://huggingface.co/Qwen/Qwen2.5-VL-3B-Instruct); [PaddleOCR-VL config, revision ca6cbfe0](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8/blob/ca6cbfe01cd8f7a226fdc4d0fcfed35f81695e0f/config.json), [v1.8 docs](https://www.paddleocr.ai/latest/en/version3.x/algorithm/PaddleOCR-VL/PaddleOCR-VL-1.8.html). Đây là kiểm tra cấu trúc/khả năng công bố, **không xác minh các tuyên bố SOTA trên bộ GTGT của chúng ta**.

Ngay mức danh nghĩa, 0.9B × 2 bytes đã khoảng 1,8GB weights; 3B × 2 khoảng 6GB, chưa tính vision/activation/cache nếu chưa nằm trong số đếm. Lượng tử hóa có thể thay đổi ngân sách, nhưng không đủ căn cứ hứa chạy toàn pipeline trên i3 với ~1GB RAM trống. Không chạy model hiện đại trong đợt thẩm định này.

## 7. Khuyến nghị hành động

**Giữ LayoutLMv3 + nâng cấp dữ liệu; không thay thế toàn bộ, không đưa DGL/CRAFT/U2Net vào production lúc này.** Lý do: schema 49 BIO và table parser phù hợp phạm vi sản phẩm; chất lượng end-to-end của checkpoint mới, OCR-to-label alignment và dữ liệu thật vẫn cần được kiểm chứng. Repo GCN không cung cấp sẵn những phần còn thiếu đó.

1. **P0:** dùng checkpoint FP32 mới đã khớp SHA và finite làm ứng viên baseline; pin artifact/revision, xác minh load/forward theo runtime đích rồi đo trên cùng tập giữ riêng. Rà token/bbox/label với OCR thật, seller–buyer, KCT/0%, multi-rate và hàng hóa nhiều dòng. Chỉ retrain trên Kaggle khi phân tích lỗi cho thấy cần; không train trên i3.
2. **P1:** kiểm thử ít nhất 30 chứng từ thật khử định danh làm gate pilot ban đầu, không coi n=30 là bằng chứng SLA/toàn thị trường. Tách vendor/template holdout và nhóm scan/nghiêng/bóng đổ. Đo field exact-match theo trường, row/cell association, line-item exact-match/F1 theo định nghĩa cố định, tỷ lệ cần sửa, false-green, p50/p95, peak RSS/VRAM. Tách oracle-OCR KIE khỏi image→OCR→KIE và XML deterministic; không so F1 của hai dataset khác nhau.
3. **P2 có điều kiện:** nếu đo cho thấy alignment là lỗi chính, A/B một bước cv2 tìm góc/deskew với fallback giữ ảnh gốc; chỉ cân nhắc segmentation khi bước nhẹ chưa đủ. Lưu homography và phép biến đổi ngược bbox để Inspector vẫn trỏ đúng ảnh gốc. Đây là ứng viên thử nghiệm, không phải thay đổi roadmap/kiến trúc đã được duyệt.

Nếu sau này thử GCN, chỉ chấm trực tiếp bốn trường chung trên cùng ảnh/OCR/split; ghi các trường B2B thiếu là **unsupported**, không tự quy thành điểm accuracy. GCN nâng lên 49 lớp + row decoder là một baseline mới cần được phê duyệt riêng. Mọi extractor vẫn phải đi qua Rule Pack 2026, evidence/review và cổng xuất; không model nào thay được các kiểm soát nghiệp vụ đó.
