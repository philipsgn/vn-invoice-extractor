import os
import sys
from pathlib import Path
from PIL import Image
import pytest

# Ensure environment variables for offline/protobuf
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
os.environ["USE_TF"] = "0"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import ModelManager, _run_all_in_one_inference, logger


class TestAllInOneSlidingWindowRuntime:
    """
    Test suite verifying the All-in-One model runtime inference and sliding window handling.
    Confirms the fix for tokenizer word subword counting (Pass 7.8 / ADR-021).
    """

    @pytest.fixture(scope="class")
    def model_manager(self):
        mm = ModelManager.get()
        if not mm.has_all_in_one_model():
            pytest.skip("Local untracked LayoutLMv3 weights not present in models/layoutlmv3_all_in_one/")
        # Ensure model is loaded (corrupt local checkpoints must fail honestly rather than skip)
        _ = mm.all_in_one_processor
        _ = mm.all_in_one_model
        return mm

    def test_short_document_inference(self, model_manager):
        """Verify standard short document inference (<= 490 subwords)."""
        words = ["HÓA", "ĐƠN", "GIÁ", "TRỊ", "GIA", "TĂNG", "Số", "0012345"]
        bboxes = [[10, 10, 50, 30]] * len(words)
        pil_image = Image.new("RGB", (800, 1000), color=(255, 255, 255))

        h_lbl, h_cnf, t_lbl, t_cnf, f_lbl, f_cnf, raw_preds = _run_all_in_one_inference(
            mm=model_manager,
            pil_image=pil_image,
            words=words,
            bboxes=bboxes,
            log=logger
        )

        assert len(h_lbl) == len(words)
        assert len(t_lbl) == len(words)
        assert len(f_lbl) == len(words)
        assert isinstance(raw_preds, list)
        assert all(0.0 <= c <= 1.0 for c in h_cnf)

    def test_long_document_sliding_window_inference(self, model_manager):
        """
        Verify long document (> 490 subwords) triggers sliding window and
        uses tokenizer.tokenize(w) safely without ValueError.
        """
        # Create a 250-word document with multi-subword Vietnamese terms (> 550 subwords)
        base_phrase = [
            "CÔNG", "TY", "TRÁCH", "NHIỆM", "HỮU", "HẠN", "SẢN", "XUẤT",
            "THƯƠNG", "MẠI", "DỊCH", "VỤ", "KỸ", "THUẬT", "VIỆT", "NAM",
            "Mặt", "hàng", "linh", "kiện", "điện", "tử", "máy", "tính",
            "Đơn", "giá", "150.000", "đồng", "Thuế", "suất", "10%", "thành", "tiền"
        ]
        words = (base_phrase * 10)[:250]
        bboxes = [[50, (i * 3) % 900, 200, (i * 3 + 20) % 900] for i in range(len(words))]
        pil_image = Image.new("RGB", (1000, 1400), color=(255, 255, 255))

        # Check subword count > 490
        tok = model_manager.all_in_one_processor.tokenizer
        subwords = sum(max(1, len(tok.tokenize(w))) for w in words)
        assert subwords > 490, f"Test requires > 490 subwords, got {subwords}"

        h_lbl, h_cnf, t_lbl, t_cnf, f_lbl, f_cnf, raw_preds = _run_all_in_one_inference(
            mm=model_manager,
            pil_image=pil_image,
            words=words,
            bboxes=bboxes,
            log=logger
        )

        assert len(h_lbl) == len(words)
        assert len(t_lbl) == len(words)
        assert len(f_lbl) == len(words)
        assert isinstance(raw_preds, list)
        assert all(0.0 <= c <= 1.0 for c in h_cnf)
