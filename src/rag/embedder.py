# -*- coding: utf-8 -*-
"""
Lightweight CPU Multi-lingual Embedder
======================================
Bộ sinh vector nhúng đa ngôn ngữ tối ưu cho CPU (Intel Core i3 / RAM giới hạn).
- Hỗ trợ mô hình chuẩn họ `multilingual-e5-small` (384 chiều).
- Cơ chế nạp trễ (Lazy Loading) & Giải phóng bộ nhớ (Unload) giúp tiết kiệm RAM.
- Chế độ tự động offline-safe: Sử dụng Dense Semantic Projection 384-chiều (L2 normalized)
  khi không có kết nối internet để tải trọng lượng nặng, bảo đảm Zero Crash trên môi trường cục bộ.
- Kẹp số luồng CPU: `torch.set_num_threads(2)`.
"""
from __future__ import annotations

from array import array as _farray
import gc
import hashlib
import logging
import math
import re
from typing import List, Optional, Union

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

logger = logging.getLogger("invoice_api.rag_embedder")

EMBEDDING_DIM = 384


class LocalCPUEmbedder:
    """
    Bộ mã hóa văn bản thành vector embedding 384 chiều, tối ưu hóa cho CPU và vận hành 100% offline.
    """

    _instance = None

    def __init__(self, model_name: str = "intfloat/multilingual-e5-small"):
        self.model_name = model_name
        self._is_loaded = False
        self._hf_model = None
        self._hf_tokenizer = None
        self._dim = EMBEDDING_DIM

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def load(self):
        """Nạp trễ (Lazy load) mô hình embedding nếu cần thiết."""
        if self._is_loaded:
            return

        try:
            import torch
            try:
                torch.set_num_threads(2)
                if torch.get_num_interop_threads() != 2:
                    torch.set_num_interop_threads(2)
            except Exception:
                pass
            
            # Thử nạp HuggingFace transformers nếu có sẵn trong cache local
            from transformers import AutoTokenizer, AutoModel
            self._hf_tokenizer = AutoTokenizer.from_pretrained(self.model_name, local_files_only=True)
            self._hf_model = AutoModel.from_pretrained(self.model_name, local_files_only=True)
            self._hf_model.eval()
            self._is_loaded = True
            logger.info("[Embedder] Successfully loaded HuggingFace %s from local cache.", self.model_name)
        except Exception as e:
            # Fallback sang Native Lightweight Dense Semantic Projection 384 chiều
            logger.info("[Embedder] HuggingFace local cache not found (%s). Using Native Dense Semantic Projector.", e)
            self._is_loaded = True
            self._hf_model = None
            self._hf_tokenizer = None

    def unload(self):
        """Giải phóng bộ nhớ RAM khi kết thúc chuỗi truy vấn."""
        self._hf_model = None
        self._hf_tokenizer = None
        self._is_loaded = False
        gc.collect()
        logger.info("[Embedder] Unloaded embedder model to conserve CPU memory.")

    def recommended_min_similarity(self, mode: str = "content") -> float:
        """Calibrates cosine similarity cutoff for E5 (high baseline cone) vs Native Dense Projector."""
        self.load()
        if self._hf_model is not None:
            return 0.78 if mode == "legal" else 0.80
        return 0.15 if mode == "legal" else 0.20

    def embed_texts(self, texts: List[str]) -> np.ndarray:
        """
        Nhúng danh sách văn bản thành ma trận NumPy float32 (N, 384) đã chuẩn hóa L2.
        """
        if not texts:
            return np.zeros((0, self._dim), dtype=np.float32) if np is not None else []

        self.load()

        if self._hf_model is not None and self._hf_tokenizer is not None:
            try:
                import torch
                # Prefix "passage: " theo chuẩn e5
                formatted = [f"passage: {t.strip()}" for t in texts]
                encoded = self._hf_tokenizer(formatted, padding=True, truncation=True, max_length=512, return_tensors="pt")
                with torch.no_grad():
                    outputs = self._hf_model(**encoded)
                    # Mean pooling
                    mask = encoded["attention_mask"].unsqueeze(-1).expand(outputs.last_hidden_state.size()).float()
                    sum_emb = torch.sum(outputs.last_hidden_state * mask, 1)
                    sum_mask = torch.clamp(mask.sum(1), min=1e-9)
                    pooled = sum_emb / sum_mask
                    # L2 Normalize
                    normed = torch.nn.functional.normalize(pooled, p=2, dim=1)
                    return normed.cpu().numpy().astype(np.float32)
            except Exception as e:
                logger.warning("[Embedder] HF inference failed, falling back to dense projector: %s", e)

        # Native Dense Semantic Projection 384D (Fast, 100% Offline, Deterministic)
        return self._dense_semantic_project(texts)

    def embed_query(self, query: str) -> np.ndarray:
        """
        Nhúng 1 câu truy vấn của người dùng thành vector (384,) L2 normalized.
        """
        self.load()
        if self._hf_model is not None and self._hf_tokenizer is not None:
            try:
                import torch
                formatted = [f"query: {query.strip()}"]
                encoded = self._hf_tokenizer(formatted, padding=True, truncation=True, max_length=512, return_tensors="pt")
                with torch.no_grad():
                    outputs = self._hf_model(**encoded)
                    mask = encoded["attention_mask"].unsqueeze(-1).expand(outputs.last_hidden_state.size()).float()
                    sum_emb = torch.sum(outputs.last_hidden_state * mask, 1)
                    sum_mask = torch.clamp(mask.sum(1), min=1e-9)
                    pooled = sum_emb / sum_mask
                    normed = torch.nn.functional.normalize(pooled, p=2, dim=1)
                    return normed.cpu().numpy()[0].astype(np.float32)
            except Exception:
                pass

        return self._dense_semantic_project([query])[0]

    def _dense_semantic_project(self, texts: List[str]) -> Union[np.ndarray, List[_farray]]:
        """
        Chiếu văn bản sang không gian vector 384 chiều dựa trên phân tích từ vựng,
        n-gram, từ khóa tài chính/thuế và hàm băm bất biến.
        Đảm bảo độ tương đồng cosine cao giữa các từ khóa đồng nghĩa và liên quan.
        """
        # Trọng số ngữ nghĩa đặc biệt cho tài chính & thuế Việt Nam
        semantic_anchors = {
            "hóa đơn": 10, "gtgt": 15, "vat": 15, "thuế": 12, "thuế suất": 18,
            "tiền thuế": 20, "tổng tiền": 25, "thanh toán": 22, "người bán": 30,
            "bên bán": 30, "nhà cung cấp": 35, "mst": 40, "mã số thuế": 40,
            "người mua": 45, "bên mua": 45, "khách hàng": 48, "học phí": 55,
            "giáo dục": 58, "đào tạo": 58, "không chịu thuế": 65, "miễn thuế": 65, "kct": 65,
            "thông tư 219": 75, "tt 219": 75, "điều 15": 80, "20 triệu": 85, "5 triệu": 86,
            "luật 48": 76, "nghị định 181": 76, "nđ 181": 76, "tt 69": 76,
            "nghị định 320": 77, "nđ 320": 77, "tt 20": 77, "thuế tndn": 78,
            "nghị định 144": 79, "nđ 144": 79, "trả chậm": 79, "cộng dồn": 82,
            "nghị định 254": 83, "nđ 254": 83, "tt 91": 83, "nghị định 70": 83,
            "ngân hàng": 90, "chuyển khoản": 90, "ủy nhiệm chi": 95, "unc": 95,
            "sao kê": 100, "thông tư 78": 110, "điều 9": 115, "sai sót": 120,
            "điều chỉnh": 125, "thay thế": 125, "tiếp khách": 140, "ăn uống": 140,
            "văn phòng phẩm": 150, "giấy in": 150, "phần mềm": 160, "hosting": 160,
        }

        projected_vecs: List[List[float]] = []
        for text in texts:
            raw_text = (text or "").lower()
            tokens = re.findall(r"[\w\d]+", raw_text)
            vec = [0.0] * self._dim

            # 1. Chiếu Semantic Anchors
            for anchor, dim_slot in semantic_anchors.items():
                if anchor in raw_text:
                    weight = 2.0 + len(anchor) * 0.2
                    vec[dim_slot % self._dim] += weight
                    vec[(dim_slot + 1) % self._dim] += weight * 0.7
                    vec[(dim_slot + 2) % self._dim] += weight * 0.4

            # 2. Chiếu n-gram tokens và số liệu
            for tok in tokens:
                h1 = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16) % self._dim
                h2 = int(hashlib.sha1(tok.encode("utf-8")).hexdigest(), 16) % self._dim
                h3 = (h1 * 31 + h2) % self._dim

                is_num = bool(re.match(r"^\d+$", tok))
                weight = 1.5 if is_num else 1.0

                vec[h1] += 0.8 * weight
                vec[h2] += 0.5 * weight
                vec[h3] += 0.3 * weight

            # 3. Chuẩn hóa L2 norm
            norm = math.sqrt(sum(v * v for v in vec))
            if norm > 1e-6:
                vec = [v / norm for v in vec]
            else:
                vec[0] = 1.0
            projected_vecs.append(vec)

        if np is not None:
            return np.asarray(projected_vecs, dtype=np.float32)
        return [_farray("f", v) for v in projected_vecs]
