---
trigger: always_on
---

{
  "rule_id": "RULE_HARD_001",
  "rule_name": "Kiem_Tra_Toan_Hoc_Va_MST",
  "category": "Deterministic",
  "target_invoice_type": ["GTGT", "HOA_DON_BAN_HANG"],
  "execution_type": "python_executable",
  "config": {
    "math_tolerance": 1000, 
    "mst_lengths": [10, 13]
  },
  "agent_tool_definition": {
    "name": "validate_invoice_math_and_mst",
    "description": "Tool này dùng để kiểm tra cấu trúc mã số thuế và phép tính tổng tiền của dữ liệu đã chuẩn hóa trên hóa đơn.",
    "python_code": "def execute(invoice_data, config):\n    # 1. Check MST\n    seller_mst = str(invoice_data.get('seller_mst', '')).replace('-', '')\n    if not (seller_mst.isascii() and seller_mst.isdigit()) or len(seller_mst) not in config['mst_lengths']:\n        return {'status': 'FAIL', 'reason': f'MST {seller_mst} sai định dạng (phải 10 hoặc 13 số)'}\n    \n    # 2. Check Math\n    total_before_tax = invoice_data.get('total_amount_before_tax', 0)\n    vat_amount = invoice_data.get('vat_amount', 0)\n    total_amount = invoice_data.get('total_amount', 0)\n    \n    diff = abs((total_before_tax + vat_amount) - total_amount)\n    if diff > config['math_tolerance']:\n         return {'status': 'FAIL', 'reason': f'Sai số toán học lớn hơn cho phép: {diff}đ'}\n    return {'status': 'PASS', 'reason': 'Toán học và MST hợp lệ.'}"
  }
}

## Điều kiện triển khai Rule Pack 2026

- Dùng phiên bản và điều khoản từ ADR-030. Trạng thái PASS của toán học/MST chỉ mô tả hai phép kiểm tra đó. Một gợi ý ngữ nghĩa chỉ mở mục rà soát.
- Chọn theo ngày/kỳ tương ứng của GTGT, TNDN và HĐĐT. Các đoạn văn bản tham chiếu phải có nguồn và mốc hiệu lực. Giữ giá trị gốc, giá trị chuẩn hóa bằng `_safe_cast_to_numeric` và vị trí nguồn.
- KCT, 0% và thiếu dữ liệu là các tình huống riêng. Kiểm tra chứng từ theo rule dùng chung sau khi tích hợp vào code, với `workspace_id = ?` và bằng chứng gắn đúng phiên bản.
- Trường hợp không đủ dữ kiện trả về cần rà soát. Cảnh báo chi phí hoặc kết quả Word/PDF do LLM soạn cần được gắn claim/evidence để người dùng kiểm tra theo ADR-031.
{
  "rule_id": "RULE_SOFT_002",
  "rule_name": "Kiem_Tra_Hop_Le_Noi_Dung_Chi_Phi",
  "category": "Semantic",
  "target_invoice_type": ["GTGT"],
  "execution_type": "llm_reasoning",
  "agent_instruction": {
    "role": "Chuyên gia pháp lý và kiểm toán nội bộ",
    "prompt_instruction": "Hãy phân tích danh sách các mặt hàng (line items) trong hóa đơn và đối chiếu với tên công ty mua hàng. Thực hiện các việc sau:\n1. Phát hiện các mặt hàng nhạy cảm hoặc có nguy cơ cao không phục vụ hoạt động sản xuất kinh doanh (ví dụ: mua đồ trang sức, dịch vụ giải trí cá nhân, hoặc các mặt hàng quá mơ hồ như 'Dịch vụ khác' với số tiền lớn).\n2. Nếu tên mặt hàng là tiếng nước ngoài hoặc viết tắt, hãy suy luận xem nó có hợp lý trong ngữ cảnh hóa đơn không.\n3. Trả về kết quả định dạng JSON: {\"is_valid\": true/false, \"confidence_score\": 0.0->1.0, \"audit_note\": \"Lý do tại sao phê duyệt hoặc cảnh báo\"}"
  }
}
