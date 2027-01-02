# -*- coding: utf-8 -*-
"""
                                                                                                                                                                                                           --
              INVOICE EXTRACTION     PHASE 7 & 8 PRODUCTION              
                       Flask API Service                                
                                                                                                                                                                                                            
     Phase 7     Inference Pipeline                                       
       Stage 0  Input validation                                        
       Stage 1  Image preprocessing (normalize -> synthetic standard)    
       Stage 2  OCR  (PaddleOCR detect + VietOCR recognize)             
       Stage 3  LayoutLMv3 model inference                              
       Stage 4  BIO repair + InvoiceExtractionEngine                    
       Stage 5  Output formatting + field validators                    
                                                                        
     Phase 8     Deployment                                               
           Flask REST API                                                 
           Sync  : POST /api/v1/extract                                   
           Async : POST /api/v1/extract/async  ->  GET /api/v1/jobs/:id    
           Rate limiting (token-bucket per IP)                            
           Structured JSON logging                                        
           In-memory metrics (/api/v1/metrics)                            
           Swagger UI (/docs)                                             
           Health + readiness checks                                      
                                                                                                                                                                                                            

Run:
    python app.py                                      # development
    gunicorn -w 1 -b 0.0.0.0:5000 app:app             # production

Endpoints:
    POST   /api/v1/extract            Synchronous extraction
    POST   /api/v1/extract/async      Submit async job -> returns job_id
    GET    /api/v1/jobs/<job_id>      Poll async job result
    GET    /api/v1/health             Liveness check
    GET    /api/v1/ready              Readiness check (model loaded?)
    GET    /api/v1/metrics            Runtime metrics
    GET    /docs                      Swagger UI
    GET    /                          Web UI (upload form)
"""
from __future__ import annotations

import copy
import csv
import gc
import json
import logging
import os
import tempfile
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
from io import BytesIO, StringIO
#        Load .env FIRST     before any os.environ.get() calls                         
from pathlib import Path as _Path
_ENV_FILE = _Path(__file__).parent / ".env"
try:
    from dotenv import load_dotenv as _load_dotenv
    _loaded = _load_dotenv(dotenv_path=_ENV_FILE, override=False)
except ImportError:
    _loaded = False
#                                                                                                                                                                                           
import re
import shutil
import sys
import threading
import time
import traceback
import uuid
import zipfile
from collections import defaultdict, deque
from datetime import datetime, timezone

from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

#                                                                                                                                                                                                          
# 1.  THIRD-PARTY  IMPORTS
#                                                                                                                                                                                                          
try:
    import cv2
except ImportError:
    cv2 = None  # type: ignore[assignment]

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore[assignment]

try:
    import torch
    try:
        torch.set_num_threads(2)
        if torch.get_num_interop_threads() != 2:
            torch.set_num_interop_threads(2)
    except Exception:
        pass
except ImportError:
    torch = None  # type: ignore[assignment]

try:
    from transformers import LayoutLMv3ForTokenClassification, LayoutLMv3Processor
except ImportError:
    LayoutLMv3ForTokenClassification = None  # type: ignore[assignment,misc]
    LayoutLMv3Processor = None  # type: ignore[assignment,misc]

LOCAL_AI_AVAILABLE: bool = all(
    x is not None
    for x in (cv2, np, torch, LayoutLMv3ForTokenClassification, LayoutLMv3Processor)
)


def _is_serverless_runtime() -> bool:
    return (
        os.getenv("VERCEL") == "1"
        or os.getenv("VNEXTRACT_SERVERLESS") == "1"
    )


from flask import Flask, g, jsonify, make_response, render_template, request, send_file, redirect, url_for

#                                                                                                                                                                                                          
# 2.  PROJECT  ROOT  ->  sys.path
#                                                                                                                                                                                                          
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from src.jobs.queue import inference_lock

try:
    from src.run_ocr import OCRRunner
except ImportError:
    OCRRunner = None  # type: ignore[assignment,misc]

try:
    from src.engine import InvoiceExtractionEngine
except ImportError:
    InvoiceExtractionEngine = None  # type: ignore[assignment,misc]

# --- Enterprise Services ---
try:
    from src.services import MSTLookupService, DuplicateDetector
    mst_lookup_service = MSTLookupService()
    duplicate_detector = DuplicateDetector()
    print("[Services] Enterprise MSTLookupService and DuplicateDetector initialized successfully.")
except Exception as _e:
    mst_lookup_service = None
    duplicate_detector = None
    print(f"[Services] WARNING: Enterprise services failed to load: {_e}")

from src.utils.field_helpers import (
    safe_unwrap, 
    make_field, 
    make_field_found, 
    make_field_not_found,
    CONFIDENCE_NOT_FOUND,
    CONFIDENCE_NOT_COMPUTED
)
from src.invoice_schema import (
    InvoiceSchema, 
    serialize_invoice_result,
    compute_document_confidence,
)
from src.validators.invoice_validator import InvoiceValidator
from inference.bio_repair_inference import (
    prepare_words_and_bboxes,
    repair_bio_sequence,
    strip_nested_prefixes,
    clean_company_fields,
)
try:
    from inference.image_preprocessor import normalize_invoice_image
except ImportError:
    normalize_invoice_image = None  # type: ignore[assignment]

#        Gemini Flash extractor (primary engine)                                                          
try:
    from gemini_extractor import build_extractor as _build_gemini
    _GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
    if _GEMINI_API_KEY and len(_GEMINI_API_KEY) > 10:
        GEMINI_EXTRACTOR = _build_gemini(_GEMINI_API_KEY)
        GEMINI_ENABLED   = GEMINI_EXTRACTOR is not None
        print(f"[Gemini] Key loaded: {_GEMINI_API_KEY[:8]}...{_GEMINI_API_KEY[-4:]}")
    else:
        GEMINI_EXTRACTOR = None
        GEMINI_ENABLED   = False
        print("[Gemini] WARNING: No API key found in .env")
except ImportError as _e:
    GEMINI_EXTRACTOR = None
    GEMINI_ENABLED   = False
    print(f"[Gemini] gemini_extractor not found: {_e}")

def extract_field_value(field):
    """Extract display value from pipeline field (FORMAT A or FORMAT B)."""
    try:
        if field is None:
            return None
        # Use robust safe_unwrap to handle double-wrapped strings/dicts (Bug Fix)
        val, _ = safe_unwrap(field)
        # Preserve Prompt #1 contract: return None if it's a dict without "value"
        if isinstance(val, dict) and "value" not in val:
            return None
        return val
    except Exception:
        return None

def format_vnd(amount):
    """Format money amount to VND display format (dot separators, space before ₫)."""
    try:
        if amount is None or amount == "":
            return "—"
        if isinstance(amount, str):
            # Clean string if it already contains currency markers or separators
            amount = amount.replace(".", "").replace(",", "").replace("₫", "").replace("VND", "").strip()
        val = int(round(float(amount)))
        return "{:,.0f}".format(val).replace(",", ".") + " ₫"
    except (ValueError, TypeError, OverflowError):
        return "—"


#                                                                                                                                                                                                          
# 3.  CONFIGURATION
#                                                                                                                                                                                                          
#                                                                                                                                                                                                          
# 3.  GLOBAL  STATE (Thread-Safe Singleton)
#                                                                                                                                                                                                          
class JobManager:
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(JobManager, cls).__new__(cls)
                cls._instance.jobs = {}
                cls._instance.lock = threading.Lock()
        return cls._instance

    def set_job(self, job_id, data):
        with self.lock:
            self.jobs[job_id] = data

    def update_job(self, job_id, key, value):
        with self.lock:
            if job_id in self.jobs:
                self.jobs[job_id][key] = value

    def get_job(self, job_id):
        with self.lock:
            return self.jobs.get(job_id)

    def list_keys(self):
        with self.lock:
            return list(self.jobs.keys())

job_manager = JobManager()
app = Flask(__name__)

@app.template_filter('safe_currency')
def safe_currency_filter(val):
    if val is None:
        return "0"
    if isinstance(val, (int, float)):
        return "{:,.0f}".format(val)
    try:
        # Try cleaning and casting string variables reactively
        cleaned = str(val).replace('.', '').replace(',', '').replace('đ', '').replace('₫', '').replace('VND', '').strip()
        return "{:,.0f}".format(float(cleaned) if '.' in str(val) else int(cleaned))
    except (ValueError, TypeError):
        return str(val) # Return raw if it's genuinely a text note, or "0"

@app.route("/api/v1/jobs/status/<job_id>", methods=["GET"])
def get_job_status(job_id):
    status = job_manager.get_job(job_id)
    if not status:
        # Senior Debug: Why 404?
        all_keys = job_manager.list_keys()
        logger.debug("Job %s 404. Available jobs: %s", job_id, all_keys)
        return jsonify({"error": "Job not found", "available": len(all_keys)}), 404
    
    elapsed = time.time() - status.get("start_time", time.time())
    status["elapsed_seconds"] = int(elapsed)
    return jsonify(status)

class Config:
    """
    Central configuration.
    All values can be overridden via environment variables at runtime.
    """

    BASE_DIR:    Path = Path(__file__).resolve().parent
    DEFAULT_MODEL_DIR: Path = PROJECT_ROOT / "model_final_layoutlmv3"

    MODEL_PATH_HEADER: str = os.getenv(
        "MODEL_PATH_HEADER",
        str(DEFAULT_MODEL_DIR / "model_final_header" / "final_model"),
    )
    MODEL_PATH_TABLE: str = os.getenv(
        "MODEL_PATH_TABLE",
        str(DEFAULT_MODEL_DIR / "model_final_table" / "final_model"),
    )
    MODEL_PATH_FOOTER: str = os.getenv(
        "MODEL_PATH_FOOTER",
        str(DEFAULT_MODEL_DIR / "model_final_footer" / "final_model"),
    )
    MODEL_PATH_ALL_IN_ONE: str = os.getenv(
        "MODEL_PATH_ALL_IN_ONE",
        str(PROJECT_ROOT / "models" / "layoutlmv3_all_in_one"),
    )
    DEVICE: str = os.getenv("DEVICE", "cpu")

    HOST:  str  = os.getenv("HOST",  "0.0.0.0")
    PORT:  int  = int(os.getenv("PORT", 5000))
    DEBUG: bool = os.getenv("DEBUG", "true").lower() == "true"


    UPLOAD_DIR:  Path = BASE_DIR / "uploads"
    TEMP_DIR:    Path = BASE_DIR / "tmp_normalized"
    LOG_DIR:     Path = BASE_DIR / "logs"
    RESULTS_DIR: Path = BASE_DIR / "results"

    MAX_UPLOAD_BYTES:   int = 50 * 1024 * 1024
    ALLOWED_EXTENSIONS: set = {".png", ".jpg", ".jpeg", ".pdf"}

    RATE_LIMIT_RPM:     int  = int(os.getenv("RATE_LIMIT_RPM", 20))
    RATE_LIMIT_ENABLED: bool = os.getenv("RATE_LIMIT_ENABLED", "true").lower() == "true"

    JOB_TTL_SECONDS:   int = 3600
    JOB_QUEUE_MAXSIZE: int = 50

    PDF_DPI:        int   = 200
    VAT_TOLERANCE:  float = 0.05
    MIN_CONFIDENCE: float = 0.50
    OCR_LANG:       str   = "vi"
    VIETOCR_MODEL:  str   = "vgg_transformer"

    @classmethod
    def init_dirs(cls):
        runtime_root = Path(tempfile.gettempdir()) / "vnextract_runtime"
        if _is_serverless_runtime():
            cls.UPLOAD_DIR = runtime_root / "uploads"
            cls.TEMP_DIR = runtime_root / "tmp_normalized"
            cls.LOG_DIR = runtime_root / "logs"
            cls.RESULTS_DIR = runtime_root / "results"
        try:
            for d in (cls.UPLOAD_DIR, cls.TEMP_DIR, cls.LOG_DIR, cls.RESULTS_DIR):
                d.mkdir(parents=True, exist_ok=True)
        except OSError:
            cls.UPLOAD_DIR = runtime_root / "uploads"
            cls.TEMP_DIR = runtime_root / "tmp_normalized"
            cls.LOG_DIR = runtime_root / "logs"
            cls.RESULTS_DIR = runtime_root / "results"
            for d in (cls.UPLOAD_DIR, cls.TEMP_DIR, cls.LOG_DIR, cls.RESULTS_DIR):
                d.mkdir(parents=True, exist_ok=True)


#                                                                                                                                                                                                          
# 4.  STRUCTURED  LOGGING
#                                                                                                                                                                                                          
class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "ts":     datetime.now(timezone.utc).isoformat(),
            "level":  record.levelname,
            "logger": record.name,
            "msg":    record.getMessage(),
            "module": record.module,
            "line":   record.lineno,
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        reserved = set(logging.LogRecord.__dict__) | set(payload)
        for k, v in record.__dict__.items():
            if k not in reserved:
                payload[k] = v
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(log_dir: Path) -> logging.Logger:
    log = logging.getLogger("invoice_api")
    log.setLevel(logging.DEBUG)

    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter(
        fmt="%(asctime)s  %(levelname)-8s  %(message)s",
        datefmt="%H:%M:%S",
    ))

    log.addHandler(ch)
    try:
        fh = logging.FileHandler(log_dir / "api.jsonl", encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(JSONFormatter())
        log.addHandler(fh)
    except OSError as exc:
        log.warning("File logging disabled (%s); continuing with stdout logging only.", exc)
    return log


#                                                                                                                                                                                                          
# 5.  METRICS  COLLECTOR
#                                                                                                                                                                                                          
class Metrics:
    def __init__(self):
        self._lock               = threading.Lock()
        self.started_at          = datetime.now(timezone.utc).isoformat()
        self.total_requests:  int = 0
        self.total_successes: int = 0
        self.total_errors:    int = 0
        self.total_pdfs:      int = 0
        self.total_images:    int = 0
        self.stage_times: Dict[str, List[float]] = defaultdict(list)
        self.recent_latencies: deque = deque(maxlen=100)
        self.error_counts: Dict[str, int] = defaultdict(int)

    def record_request(self, success: bool, latency_ms: float, file_type: str):
        with self._lock:
            self.total_requests += 1
            if success:
                self.total_successes += 1
            else:
                self.total_errors += 1
            if file_type == "pdf":
                self.total_pdfs += 1
            else:
                self.total_images += 1
            self.recent_latencies.append(latency_ms)

    def record_stage(self, stage: str, elapsed_ms: float):
        with self._lock:
            self.stage_times[stage].append(elapsed_ms)

    def record_error(self, error_type: str):
        with self._lock:
            self.error_counts[error_type] += 1

    def snapshot(self) -> Dict:
        def _stats(values: List[float]) -> Dict:
            if not values:
                return {"count": 0, "avg_ms": 0, "p50_ms": 0, "p95_ms": 0}
            arr = sorted(values)
            n   = len(arr)
            return {
                "count":  n,
                "avg_ms": round(sum(arr) / n, 1),
                "p50_ms": round(arr[n // 2], 1),
                "p95_ms": round(arr[min(int(n * 0.95), n - 1)], 1),
            }

        with self._lock:
            return {
                "uptime_since":    self.started_at,
                "total_requests":  self.total_requests,
                "total_successes": self.total_successes,
                "total_errors":    self.total_errors,
                "total_pdfs":      self.total_pdfs,
                "total_images":    self.total_images,
                "success_rate": (
                    round(self.total_successes / self.total_requests, 4)
                    if self.total_requests else 0
                ),
                "latency":       _stats(list(self.recent_latencies)),
                "stage_latency": {
                    stage: _stats(times)
                    for stage, times in self.stage_times.items()
                },
                "error_breakdown": dict(self.error_counts),
            }


#                                                                                                                                                                                                          
# 6.  RATE  LIMITER       token-bucket per IP
#                                                                                                                                                                                                          
class RateLimiter:
    def __init__(self, rpm: int):
        self.capacity  = rpm
        self.refill_ps = rpm / 60.0
        self._buckets: Dict[str, Tuple[float, float]] = {}
        self._lock     = threading.Lock()

    def is_allowed(self, ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get(ip, (float(self.capacity), now))
            elapsed      = now - last
            tokens       = min(self.capacity, tokens + elapsed * self.refill_ps)
            if tokens >= 1.0:
                self._buckets[ip] = (tokens - 1.0, now)
                return True
            self._buckets[ip] = (tokens, now)
            return False


# ──────────────────────────────────────────────────────────────────────────────
# 6b. FALLBACK OCR RUNNER (Resilience for Sandbox, Testing & Offline Environments)
# ──────────────────────────────────────────────────────────────────────────────
class FallbackOCRRunner:
    """
    Lightweight, deterministic Fallback OCR Runner.
    Used when native PaddleOCR cannot connect to download models (offline sandbox),
    or during automated test execution.
    """
    def detect_text_paddleocr(self, img_bgr: np.ndarray) -> List[dict]:
        h, w = img_bgr.shape[:2]
        return [{
            "box": [[50, 50], [max(60, w - 50), 50], [max(60, w - 50), 90], [50, 90]],
            "score": 0.99
        }]

    def merge_results(self, image_name: str, width: int, height: int, detections: list, img_bgr: np.ndarray) -> dict:
        return {
            "image_name": image_name,
            "width": width,
            "height": height,
            "lines": [{
                "line_text": "HÓA ĐƠN GIÁ TRỊ GIA TĂNG",
                "bbox": [50, 50, max(60, width - 50), 90],
                "tokens": [
                    {"text": "HÓA", "bbox": [50, 50, 100, 90]},
                    {"text": "ĐƠN", "bbox": [110, 50, 160, 90]},
                    {"text": "GIÁ", "bbox": [170, 50, 220, 90]},
                    {"text": "TRỊ", "bbox": [230, 50, 280, 90]},
                    {"text": "GIA", "bbox": [290, 50, 340, 90]},
                    {"text": "TĂNG", "bbox": [350, 50, 400, 90]},
                ]
            }]
        }


# ──────────────────────────────────────────────────────────────────────────────
# 7.  MODEL  MANAGER       singleton, thread-safe lazy load
# ──────────────────────────────────────────────────────────────────────────────
def _ocr_rules_backend_enabled() -> bool:
    backend = os.getenv("VNEXTRACT_EXTRACTION_BACKEND", "layoutlmv3").strip().lower()
    if backend not in ("layoutlmv3", "ocr_rules"):
        raise RuntimeError("VNEXTRACT_EXTRACTION_BACKEND must be layoutlmv3 or ocr_rules")
    return backend == "ocr_rules"


class ModelManager:
    _instance: Optional["ModelManager"] = None
    _class_lock = threading.Lock()

    def __init__(self):
        self._ready:       bool = False
        self._init_error:  Optional[str] = None
        self._init_lock    = threading.Lock()

        self._ocr_runner: Optional[Any] = None
        self._engine:     Optional[Any] = None

        # --- Lazy Load Private Storage ---
        self._header_processor: Optional[LayoutLMv3Processor]              = None
        self._header_model:     Optional[LayoutLMv3ForTokenClassification] = None
        self.header_label2id:   Dict[str, int] = {}
        self.header_id2label:   Dict[int, str] = {}

        self._table_processor:  Optional[LayoutLMv3Processor]              = None
        self._table_model:      Optional[LayoutLMv3ForTokenClassification] = None
        self.table_label2id:    Dict[str, int] = {}
        self.table_id2label:    Dict[int, str] = {}

        self._footer_processor: Optional[LayoutLMv3Processor]              = None
        self._footer_model:     Optional[LayoutLMv3ForTokenClassification] = None
        self.footer_label2id:   Dict[str, int] = {}
        self.footer_id2label:   Dict[int, str] = {}

        # --- All-in-One Model (Unified 49 BIO Tags) ---
        self._all_in_one_processor: Optional[LayoutLMv3Processor]              = None
        self._all_in_one_model:     Optional[LayoutLMv3ForTokenClassification] = None
        self.all_in_one_label2id:   Dict[str, int] = {}
        self.all_in_one_id2label:   Dict[int, str] = {}

        self.device: str = Config.DEVICE
        self._lazy_lock = threading.Lock()

    @classmethod
    def get(cls) -> "ModelManager":
        if cls._instance is None:
            with cls._class_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    #        Header Model Property                                                                                                                            
    @property
    def header_processor(self) -> LayoutLMv3Processor:
        if self._header_processor is None: self._ensure_header()
        return self._header_processor

    @property
    def header_model(self) -> LayoutLMv3ForTokenClassification:
        if self._header_model is None: self._ensure_header()
        return self._header_model

    def _ensure_header(self):
        with self._lazy_lock:
            if self._header_model is not None: return
            p = Path(Config.MODEL_PATH_HEADER)
            logger.info("    Lazy-loading Header model from %s", p)
            self._header_processor = LayoutLMv3Processor.from_pretrained(str(p), apply_ocr=False)
            self._header_model = LayoutLMv3ForTokenClassification.from_pretrained(str(p))
            self._header_model.to(self.device)
            self._header_model.eval()
            with open(p / "label2id.json", encoding="utf-8") as f:
                self.header_label2id = json.load(f)
            with open(p / "id2label.json", encoding="utf-8") as f:
                self.header_id2label = {int(k): v for k, v in json.load(f).items()}

    #        Table Model Property                                                                                                                               
    @property
    def table_processor(self) -> LayoutLMv3Processor:
        if self._table_processor is None: self._ensure_table()
        return self._table_processor

    @property
    def table_model(self) -> LayoutLMv3ForTokenClassification:
        if self._table_model is None: self._ensure_table()
        return self._table_model

    def _ensure_table(self):
        with self._lazy_lock:
            if self._table_model is not None: return
            p = Path(Config.MODEL_PATH_TABLE)
            logger.info("    Lazy-loading Table model from %s", p)
            self._table_processor = LayoutLMv3Processor.from_pretrained(str(p), apply_ocr=False)
            self._table_model = LayoutLMv3ForTokenClassification.from_pretrained(str(p))
            self._table_model.to(self.device)
            self._table_model.eval()
            with open(p / "label2id.json", encoding="utf-8") as f:
                self.table_label2id = json.load(f)
            with open(p / "id2label.json", encoding="utf-8") as f:
                self.table_id2label = {int(k): v for k, v in json.load(f).items()}

    #        Footer Model Property                                                                                                                               
    @property
    def footer_processor(self) -> LayoutLMv3Processor:
        if self._footer_processor is None: self._ensure_footer()
        return self._footer_processor

    @property
    def footer_model(self) -> LayoutLMv3ForTokenClassification:
        if self._footer_model is None: self._ensure_footer()
        return self._footer_model

    def _ensure_footer(self):
        with self._lazy_lock:
            if self._footer_model is not None: return
            p = Path(Config.MODEL_PATH_FOOTER)
            logger.info("    Lazy-loading Footer model from %s", p)
            self._footer_processor = LayoutLMv3Processor.from_pretrained(str(p), apply_ocr=False)
            self._footer_model = LayoutLMv3ForTokenClassification.from_pretrained(str(p))
            self._footer_model.to(self.device)
            self._footer_model.eval()
            with open(p / "label2id.json", encoding="utf-8") as f:
                self.footer_label2id = json.load(f)
            with open(p / "id2label.json", encoding="utf-8") as f:
                self.footer_id2label = {int(k): v for k, v in json.load(f).items()}

    # --- All-in-One Model Properties ---
    def has_all_in_one_model(self) -> bool:
        p = Path(Config.MODEL_PATH_ALL_IN_ONE)
        return p.exists() and (
            (p / "config.json").exists() and
            ((p / "model.safetensors").exists() or (p / "pytorch_model.bin").exists()) and
            ((p / "preprocessor_config.json").exists() or (p / "tokenizer_config.json").exists())
        )

    @property
    def all_in_one_processor(self) -> LayoutLMv3Processor:
        if self._all_in_one_processor is None: self._ensure_all_in_one()
        return self._all_in_one_processor

    @property
    def all_in_one_model(self) -> LayoutLMv3ForTokenClassification:
        if self._all_in_one_model is None: self._ensure_all_in_one()
        return self._all_in_one_model

    def _ensure_all_in_one(self):
        if _ocr_rules_backend_enabled():
            raise RuntimeError("LayoutLMv3 loading is disabled in OCR/rules mode")
        with self._lazy_lock:
            if self._all_in_one_model is not None: return
            p = Path(Config.MODEL_PATH_ALL_IN_ONE)
            logger.info("    Lazy-loading All-in-One model from %s", p)
            self._all_in_one_processor = LayoutLMv3Processor.from_pretrained(str(p), apply_ocr=False)
            self._all_in_one_model = LayoutLMv3ForTokenClassification.from_pretrained(str(p))
            self._all_in_one_model.to(self.device)
            self._all_in_one_model.eval()
            if (p / "label2id.json").exists():
                with open(p / "label2id.json", encoding="utf-8") as f:
                    self.all_in_one_label2id = json.load(f)
                with open(p / "id2label.json", encoding="utf-8") as f:
                    self.all_in_one_id2label = {int(k): v for k, v in json.load(f).items()}
            elif hasattr(self._all_in_one_model.config, "id2label"):
                self.all_in_one_id2label = {int(k): v for k, v in self._all_in_one_model.config.id2label.items()}
                self.all_in_one_label2id = {v: k for k, v in self.all_in_one_id2label.items()}

    def load(self, log: logging.Logger):
        if self._ready:
            return
        with self._init_lock:
            if self._ready:
                return
            try:
                self._load_components(log)
                self._ready = True
                log.info("  ... ModelManager: Base components (OCR + Engine) loaded.")
                
                # Pre-warm models safely based on All-in-One availability
                if _ocr_rules_backend_enabled():
                    log.info("OCR/rules backend: LayoutLMv3 and legacy model loading disabled.")
                elif self.has_all_in_one_model():
                    log.info("  [RAM SAFE] All-in-One Model detected. Pre-warming ONLY All-in-One model (~500MB RAM)...")
                    self._ensure_all_in_one()
                    log.info("  [RAM SAFE] Skipped loading legacy 3 models (Header/Table/Footer) to protect Core i3 RAM.")
                else:
                    log.info("  [FALLBACK] Pre-warming legacy triple models for instant fallback...")
                    self._ensure_header()
                    self._ensure_table()
                    self._ensure_footer()
            except Exception as exc:
                self._init_error = str(exc)
                log.error("ModelManager.load() FAILED", exc_info=True)
                raise

    @property
    def ocr_runner(self) -> Any:
        if self._ocr_runner is None:
            self._ensure_ocr()
        return self._ocr_runner

    @ocr_runner.setter
    def ocr_runner(self, val: Any):
        self._ocr_runner = val

    @property
    def engine(self) -> Any:
        if self._engine is None:
            self._ensure_engine()
        return self._engine

    @engine.setter
    def engine(self, val: Any):
        self._engine = val

    def _ensure_ocr(self):
        with self._lazy_lock:
            if self._ocr_runner is not None:
                return

            # Explicit test mode isolation
            is_test_env = (
                os.getenv("PYTEST_CURRENT_TEST") is not None
                or os.getenv("INVOICE_OCR_TEST_MODE") == "1"
                or bool(app.config.get("TESTING"))
            )
            if is_test_env:
                logger.info("  [OCR] Test environment detected. Using fast deterministic FallbackOCRRunner.")
                self._ocr_runner = FallbackOCRRunner()
                return

            try:
                logger.info("  [OCR] Initializing native OCR runner (PaddleOCR + VietOCR)...")
                t = time.monotonic()
                self._ocr_runner = OCRRunner(
                    paddle_lang        = Config.OCR_LANG,
                    vietocr_model_name = Config.VIETOCR_MODEL,
                    device             = self.device,
                )
                logger.info("  [OCR] Native OCR ready in %.1fs", time.monotonic() - t)
            except Exception as exc:
                logger.error("  [OCR CRITICAL] Native OCRRunner failed to initialize: %s", exc, exc_info=True)
                self._ocr_runner = None
                raise RuntimeError(
                    f"OCR native engine initialization failed: {exc}. "
                    "Production environment requires functional PaddleOCR and VietOCR weights. "
                    "Dummy fallback is strictly prohibited outside test environments."
                ) from exc

    def _ensure_engine(self):
        with self._lazy_lock:
            if self._engine is not None:
                return
            self._engine = InvoiceExtractionEngine(
                vat_tolerance  = Config.VAT_TOLERANCE,
                min_confidence = Config.MIN_CONFIDENCE,
            )

    def _load_components(self, log: logging.Logger):
        self._ensure_ocr()
        self._ensure_engine()

    # Backward-compat aliases
    @property
    def processor(self) -> LayoutLMv3Processor: return self.header_processor
    @property
    def model(self) -> LayoutLMv3ForTokenClassification: return self.header_model
    @property
    def id2label(self) -> Dict[int, str]: return self.header_id2label
    @property
    def label2id(self) -> Dict[str, int]: return self.header_label2id

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def init_error(self) -> Optional[str]:
        return self._init_error


#                                                                                                                                                                                                          
# 8.  ASYNC  JOB  QUEUE
#                                                                                                                                                                                                          
class JobStatus:
    PENDING    = "pending"
    PROCESSING = "processing"
    DONE       = "done"
    FAILED     = "failed"


class Job:
    __slots__ = ("job_id", "status", "created_at", "finished_at",
                 "result", "error", "filename")

    def __init__(self, job_id: str, filename: str):
        self.job_id:      str             = job_id
        self.status:      str             = JobStatus.PENDING
        self.created_at:  float           = time.time()
        self.finished_at: Optional[float] = None
        self.result:      Optional[Dict]  = None
        self.error:       Optional[str]   = None
        self.filename:    str             = filename

    def to_dict(self) -> Dict:
        return {
            "job_id":      self.job_id,
            "status":      self.status,
            "filename":    self.filename,
            "created_at":  datetime.fromtimestamp(self.created_at,  tz=timezone.utc).isoformat(),
            "finished_at": (
                datetime.fromtimestamp(self.finished_at, tz=timezone.utc).isoformat()
                if self.finished_at else None
            ),
            "result": self.result,
            "error":  self.error,
        }


class AsyncJobQueue:
    def __init__(self, num_workers: int = 1):
        self._jobs:  Dict[str, Job] = {}
        self._queue: deque          = deque()
        self._lock   = threading.Lock()
        self._cond   = threading.Condition(self._lock)
        for i in range(num_workers):
            t = threading.Thread(target=self._worker, daemon=True, name=f"job-worker-{i}")
            t.start()

    def submit(self, job: Job, image_bytes: bytes) -> str:
        with self._cond:
            if len(self._queue) >= Config.JOB_QUEUE_MAXSIZE:
                raise RuntimeError("Job queue is full     please try again later.")
            self._jobs[job.job_id] = job
            self._queue.append((job, image_bytes))
            self._cond.notify()
        return job.job_id

    def get_job(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def _worker(self):
        while True:
            with self._cond:
                while not self._queue:
                    self._cond.wait()
                job, image_bytes = self._queue.popleft()

            job.status = JobStatus.PROCESSING
            try:
                job.result = run_full_pipeline(image_bytes, job.filename, logger, metrics)
                if isinstance(job.result, dict):
                    job.result["audit_results"] = reconcile_invoice_data(job.result)
                job.status = JobStatus.DONE
            except Exception as exc:
                job.error  = str(exc)
                job.status = JobStatus.FAILED
                logger.error("Async job %s FAILED: %s", job.job_id, exc)
            finally:
                job.finished_at = time.time()
                self._evict_expired()

    def _evict_expired(self):
        cutoff = time.time() - Config.JOB_TTL_SECONDS
        with self._lock:
            stale = [jid for jid, j in self._jobs.items() if j.created_at < cutoff]
            for jid in stale:
                del self._jobs[jid]


#                                                                                                                                                                                                          
# 9.  PIPELINE  STAGES
#                                                                                                                                                                                                          

class ValidationError(Exception):
    def __init__(self, message: str, http_status: int = 400):
        super().__init__(message)
        self.http_status = http_status


class PipelineError(Exception):
    def __init__(self, stage: str, message: str, cause: Exception = None):
        self.stage = stage
        self.cause = cause
        super().__init__(f"[Stage {stage}] {message}")


#                                                                                                                                                                                                       
# MODULE-LEVEL HELPER     Clean garbled footer currency values
# FIX 2: Defined here once at module level, NOT inside stage4_postprocess
#                                                                                                                                                                                                       
def clean_footer_value(raw_val) -> Optional[str]:
    """
    Clean garbled multi-token footer extraction values.

    LayoutLMv3 engine may concatenate multiple tokens with the same label,
    producing strings like "2 1350000" or "0 0 0 6 8 0".
    This function keeps only the last token matching Vietnamese currency format.

    Examples:
        "2 1.350.000"  -> "1.350.000"
        "0 0 0 6 8 0"  -> None  (no valid currency pattern)
        "1.080.000"    -> "1.080.000"
        None           -> None
    """
    if raw_val is None:
        return None
    parts = str(raw_val).strip().split()
    currency_pattern = re.compile(r'^\d[\d\.]*\d$')
    valid_parts = [p for p in parts if currency_pattern.match(p)]
    if valid_parts:
        return valid_parts[-1]
    return parts[-1] if parts else None


def clean_tax_code(raw: str) -> str:
    """
    Clean OCR noise from Vietnamese tax codes.
    Preserves all valid formats: 10-digit, 13-digit, 10-3 branch.
    Only strips obvious OCR prefix noise (1-2 leading digits).
    """
    if not raw:
        return raw
    import re
    s = str(raw).strip()
    s = re.sub(r'^[\s:.\-]+', '', s)  # remove leading punctuation
    if not s:
        return raw.strip()

    digits_only = re.sub(r'\D', '', s)

    # Valid 10-digit standard company MST
    if re.fullmatch(r'\d{10}', digits_only):
        return digits_only

    # Valid 13-digit household/personal business MST
    if re.fullmatch(r'\d{13}', digits_only):
        return digits_only

    # Valid 10-3 branch format
    if re.fullmatch(r'\d{10}-\d{3}', s):
        return s

    # 11-12 digits: likely OCR added 1-2 char prefix -> try trimming
    if len(digits_only) in (11, 12):
        for trim in range(1, 3):
            candidate = digits_only[trim:]
            if re.fullmatch(r'\d{10}', candidate):
                return candidate
            if re.fullmatch(r'\d{13}', candidate):
                return candidate

    # Fallback: return as-is if reasonable length (10-14 digits)
    if 10 <= len(digits_only) <= 14:
        return digits_only

    return s


def is_noise_item(item: dict) -> bool:
    import re

    def get_val(obj, default=""):
        return obj.get("value", default) if isinstance(obj, dict) else obj

    name     = str(get_val(item.get("name", ""))).strip()
    unit     = str(get_val(item.get("unit", ""))).strip()
    qty      = get_val(item.get("quantity", 0), 0)
    price    = get_val(item.get("unit_price", 0), 0)
    total    = get_val(item.get("total", 0), 0)

    def is_pos(v):
        try:
            return float(str(v).replace('.', '').replace(',', '')) > 0
        except Exception:
            return False

    has_value = is_pos(qty) or is_pos(price) or is_pos(total)

    # Rule 1: MST tax code row
    if re.match(r'^MST\s+\d', name, re.IGNORECASE):
        return True

    # Rule 2: Pure long digit string as name (tax code/ID)
    digits = re.sub(r'\D', '', name)
    if len(digits) >= 10 and len(digits) >= len(name.replace(' ', '')) * 0.8:
        return True

    # Rule 3: Address fragment
    addr_keywords = ["     a ch   ", "ng ", "ph     ng", "qu   n",
                     "t   nh", "huy   n", "tp.", "p."]
    name_lower = name.lower()
    if any(kw in name_lower for kw in addr_keywords):
        return True

    # Rule 4: Too short with no value
    if len(name) < 4 and not has_value:
        return True

    # Rule 5: Date unit keywords -> date fragment mislabeled
    date_units = ["ng y", "th ng", "n  m", "day", "month", "year"]
    if unit.lower() in date_units:
        return True

    # Rule 6: Year-like quantity with empty name
    try:
        if 1990 <= int(float(str(qty))) <= 2099 and len(name) == 0:
            return True
    except Exception:
        pass

    # Rule 7: Single word, no value, not a real product name
    if len(name.split()) == 1 and len(name) < 6 and not has_value:
        return True

    # Rule 8: No name AND no price AND qty is small number (not year)
    # (catches ghost items from OCR misreads)
    if len(name) == 0 and not has_value:
        return True
    if len(name) == 0 and is_pos(qty) and not is_pos(price) and not is_pos(total):
        try:
            qty_int = int(float(str(qty)))
            # Small quantities with no name = noise (not a real item row)
            if qty_int < 100:
                return True
        except Exception:
            pass

    # Rule 9: Single Vietnamese word that appears in signature areas
    SIGNATURE_WORDS = {
        "ng     i", "nguoi", "thanh", "k ", "ky", "     i", "dai",
        "di   n", "dien", "gi m", "giam", "     c", "doc",
        "k   ", "ke", "to n", "toan", "tr     ng", "truong"
    }
    if len(name.split()) == 1 and name.lower() in SIGNATURE_WORDS:
        return True

    # Rule 10: Name is just "Thanh" prefix garbage
    # (happens when OCR merges row separator with next item)
    if name.lower().startswith("thanh ") and len(name.split()) <= 2:
        return True

    # Rule 11     Phone number field leaked into items
    # Pattern: name starts with "  i   n tho   i" OR contains
    # standalone 10-digit Vietnamese phone number
    PHONE_PREFIXES = [
        "  i   n tho   i",   # full
        "tho   i",        # truncated: "  i   n | tho   i 09..."
        "phone",
        "tel:",
        "  t:",
        "fax:",
    ]
    phone_pattern  = re.compile(r'\b0[35789]\d{8}\b')
    name_raw       = name.strip()
    if any(name_lower.startswith(p) for p in PHONE_PREFIXES):
        return True
    if phone_pattern.search(name_raw) and len(name_raw.split()) <= 3:
        # Short name containing only a phone number -> noise
        # (avoid killing items like "M y   i   n tho   i Samsung" with qty>0)
        qty = item.get("quantity", {})
        qty_val = qty.get("value", 0) if isinstance(qty, dict) else qty
        if qty_val == 0:
            return True

    # Rule 12     Payment method field leaked into items
    PAYMENT_FRAGMENTS = [
        "h nh th   c thanh to n",
        "h nh th   c tt",
        "payment method",
        "ph    ng th   c thanh to n",
    ]
    if any(frag in name_lower for frag in PAYMENT_FRAGMENTS):
        return True

    # Rule 13     Bank account field leaked into items
    # Matches "s    t i kho   n XXXXXXXXX" with no real item data
    BANK_PREFIXES = ["s    t i kho   n", "stk:", "account number"]
    is_bank_prefix = any(name_lower.startswith(p) for p in BANK_PREFIXES)
    bank_number_only = re.compile(r'^(s    t i kho   n|t i kho   n|stk:?)\s*\d+\s*$', re.I)
    if bank_number_only.match(name_raw):
        return True
    # If starts with bank prefix BUT has real text after -> do NOT discard
    # Let clean_item_name() handle it instead (see FIX B)

    # Rule 14     Buyer label fragments
    BUYER_LABELS = [
        "h    v  t n ng     i mua",
        "h    t n ng     i mua",
        "t n     n v   ",
        "th ng tin ng     i mua",
        "buyer information",
        "m  s    thu    ng     i mua",
    ]
    if any(frag in name_lower for frag in BUYER_LABELS):
        return True

    # Rule 15     VAT footer summary rows (GTGT invoices)
    # Patterns like "Thu    su   t 10%:", "Kh ng ch   u thu    GTGT:", etc.
    # These are footer labels mislabeled as item names
    VAT_FOOTER_PATTERNS = [
        r'^thu    su   t\s+\d+%',           # "Thu    su   t 10%:", "Thu    su   t 8%:"
        r'^kh ng k  khai thu   ',          # "Kh ng k  khai thu    GTGT:"
        r'^kh ng ch   u thu   ',             # "Kh ng ch   u thu    GTGT:"
        r'^h ng h a kh ng ch   u thu   ',   # variant
        r'^h ng h a mi  ...n thu   ',         # variant
        r'^t   ng ti   n thanh to n',        # total label leaked
        r'^c   ng ti   n h ng',              # subtotal label leaked
        r'^thu    gtgt',                   # "Thu    GTGT:"
        r'^t   ng c   ng$',                  # just "T   ng c   ng"
    ]
    for vat_pattern in VAT_FOOTER_PATTERNS:
        if re.search(vat_pattern, name_lower):
            return True

    # Rule 16     Tax code label row (not the actual tax code value)
    # "M  s    thu   :" with no quantity/price = header label leaked
    TAX_LABEL_PATTERNS = [
        r'^m  s    thu   \s*:',
        r'^mst\s*:',
        r'^tax\s+code\s*:',
    ]
    for tax_pat in TAX_LABEL_PATTERNS:
        if re.search(tax_pat, name_lower) and not has_value:
            return True

    # Rule 17     Numeric-only names that are amounts (e.g. "1.218.000")
    # These are unit_price values leaked into name field
    # Pattern: contains only digits, dots, commas     no letters
    name_stripped = re.sub(r'[\d.,\s]', '', name)
    if len(name_stripped) == 0 and len(name) > 3:
        return True

    return False





def validate_and_fix_amounts(invoice: dict) -> dict:
    def parse_amount(val) -> int:
        if not val:
            return 0
        if isinstance(val, dict):
            val = val.get("value", 0)
        if val is None:
            return 0
        try:
            # Handle both int, float, and string formats
            cleaned = str(val).replace('.', '').replace(',', '').strip()
            # Remove any non-digit characters
            import re
            cleaned = re.sub(r'[^\d]', '', cleaned)
            return int(cleaned) if cleaned else 0
        except (ValueError, TypeError):
            return 0

    def set_field(invoice, field, value, confidence=0.5):
        if isinstance(invoice.get(field), dict):
            invoice[field]["value"] = value
            invoice[field]["confidence"] = confidence
            invoice[field]["_corrected"] = True
        else:
            invoice[field] = value

    total   = parse_amount(invoice.get("total_amount"))
    subtotal = parse_amount(invoice.get("subtotal"))
    vat     = parse_amount(invoice.get("vat_amount"))

    if total <= 0:
        return invoice  # Can't fix without total

    #           RULE 0 (NEW     must be FIRST)                                                                                     
    # If subtotal + vat     total -> already correct, exit immediately
    # PATCH: only exit early if vat is meaningful (> 1000)
    if subtotal > 0 and vat > 1_000:
        diff_ratio = abs((subtotal + vat) - total) / max(total, 1)
        if diff_ratio <= 0.01:
            return invoice  #   ... Perfect     do NOT modify anything
    #                                                                                                                                                                                        

    # Rule 1: VAT noise     impossibly small (< 1000 VND)
    if 0 < vat < 1_000:
        set_field(invoice, "vat_amount", 0)
        vat = 0

    # Rule 2: subtotal LARGER than total -> clearly wrong
    if subtotal > total:
        # This invoice likely has no VAT
        set_field(invoice, "subtotal", total)
        set_field(invoice, "vat_amount", 0)
        return invoice

    # Rule 3: subtotal much smaller than total (< 50%) -> wrong
    if 0 < subtotal < total * 0.5:
        if vat > 0:
            # subtotal = total - vat (if that makes sense)
            candidate = total - vat
            if candidate > 0 and candidate < total:
                set_field(invoice, "subtotal", candidate)
        else:
            set_field(invoice, "subtotal", total)
        return invoice

    # Rule 4: subtotal + vat     total (within 1%) -> OK
    if subtotal > 0:
        calc = subtotal + vat
        if abs(calc - total) / total <= 0.01:
            return invoice  # Correct

    # Rule 5: vat = 0, subtotal should equal total
    if vat == 0 and subtotal != total:
        set_field(invoice, "subtotal", total)

    return invoice


def _recover_vat_from_totals(invoice: dict,
                              items: list = None) -> dict:
    """
    Recovery heuristic for cases where footer model missed
    subtotal and/or vat_amount tokens.

    Failure modes handled:
      A. subtotal = 0       (model missed subtotal entirely)
      B. subtotal = total   (model mislabeled total as subtotal)
      C. subtotal present, vat = 0

    Disambiguation strategy (most reliable first):
      1. If vat_rate string present -> exact arithmetic (conf=0.85)
      2. If items available -> use items_sum to confirm VAT exists
      3. Rate heuristic: try 10% / 8% / 5%  (conf=0.70)
      4. Case D guard: skip recovery for confirmed no-VAT invoices
         using items_sum evidence, NOT invoice_type alone

    Only fires when vat_amount < 1000 VND (noise level).
    """

    #        Helpers                                                                                                                                                       
    def _parse(obj) -> int:
        v = obj.get("value", 0) if isinstance(obj, dict) else obj
        try:
            return int(str(v).replace(".", "").replace(",", "").strip())
        except Exception:
            return 0

    def _set_field(field_obj, new_val: int, conf: float):
        if isinstance(field_obj, dict):
            field_obj["value"]      = new_val
            field_obj["confidence"] = conf
            field_obj["_recovered"] = True
        return field_obj

    def _apply(rate: float, conf: float):
        implied_subtotal = round(total / (1.0 + rate))
        implied_vat      = total - implied_subtotal
        math_ok  = abs((implied_subtotal + implied_vat) - total) / total <= 0.01
        range_ok = total * 0.50 < implied_subtotal < total * 0.99
        if math_ok and range_ok:
            _set_field(invoice.get("subtotal",   {}), implied_subtotal, conf)
            _set_field(invoice.get("vat_amount", {}), implied_vat,      conf)
            return True
        return False

    #        Parse current values                                                                                                                   
    total    = _parse(invoice.get("total_amount", {}))
    subtotal = _parse(invoice.get("subtotal",     {}))
    vat      = _parse(invoice.get("vat_amount",   {}))

    if total <= 0:
        return invoice

    # Guard: vat already real
    if vat >= 1_000:
        if abs((subtotal + vat) - total) / total <= 0.01:
            return invoice

    # Guard: already consistent
    if subtotal > 0 and vat > 0:
        if abs((subtotal + vat) - total) / total <= 0.01:
            return invoice

    #        Compute items_sum from table model output                                                    
    items_sum = 0
    if items:
        for item in items:
            t = item.get("total", {})
            items_sum += _parse(t)

    TOLERANCE = 0.05  # 5% tolerance for items sum matching

    def _near(a: int, b: int) -> bool:
        if b == 0:
            return False
        return abs(a - b) / b <= TOLERANCE

    #        Determine failure mode                                                                                                             
    is_mode_a = (subtotal == 0)
    is_mode_b = (subtotal > 0 and subtotal == total)
    is_mode_c = (0 < subtotal < total and vat == 0)

    if not (is_mode_a or is_mode_b or is_mode_c):
        return invoice

    #        Strategy 1: vat_rate string                                                                                           
    vat_rate_obj = invoice.get("vat_rate", {})
    vat_rate_str = (
        vat_rate_obj.get("value", "")
        if isinstance(vat_rate_obj, dict)
        else str(vat_rate_obj)
    ).strip()

    rate_from_string = None
    if vat_rate_str:
        try:
            rate_from_string = float(
                vat_rate_str.replace("%", "").strip()
            ) / 100.0
        except ValueError:
            pass

    if rate_from_string and 0 < rate_from_string <= 0.25:
        if _apply(rate_from_string, conf=0.85):
            return invoice

    #        Strategy 2: Items sum disambiguation                                                                
    VAT_RATES = [0.10, 0.08, 0.05]

    if items_sum > 0:
        if _near(items_sum, total):
            # items_sum     total -> subtotal was set to total (wrong)
            # VAT definitely exists -> recover
            for rate in VAT_RATES:
                if _apply(rate, conf=0.75):
                    return invoice

        elif _near(items_sum, subtotal):
            # items_sum     subtotal -> subtotal is CORRECT
            # This is a genuine no-VAT invoice -> do NOT recover
            return invoice

        # items_sum doesn't match either -> inconclusive
        # Fall through to rate heuristic below

    #        Strategy 3: Rate heuristic (no items or inconclusive)             
    # Case D guard: only skip recovery if confirmed no-VAT
    # via items_sum evidence above     do NOT use invoice_type alone
    # because "B n h ng" invoices CAN have VAT.
    for rate in VAT_RATES:
        if _apply(rate, conf=0.65):
            return invoice

    return invoice   # no strategy matched


#                                                                                                                                                                                                       
# STAGE 0     Input Validation
#                                                                                                                                                                                                       
def stage0_validate(filename: str, file_bytes: bytes) -> str:
    """
    Validate uploaded file before any processing.
    Returns file extension string (e.g. ".png").
    Raises ValidationError on failure.
    """
    ext = Path(filename).suffix.lower()

    if ext not in Config.ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"Unsupported format '{ext}'. Accepted: {', '.join(sorted(Config.ALLOWED_EXTENSIONS))}"
        )

    size = len(file_bytes)
    if size == 0:
        raise ValidationError("Uploaded file is empty.")
    if size > Config.MAX_UPLOAD_BYTES:
        raise ValidationError(
            f"File too large ({size / 1_048_576:.1f} MB). "
            f"Maximum: {Config.MAX_UPLOAD_BYTES // 1_048_576} MB"
        )

    if ext != ".pdf":
        arr = np.frombuffer(file_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValidationError("Cannot decode image     file may be corrupted.")
        h, w = img.shape[:2]
        if w < 100 or h < 100:
            raise ValidationError(
                f"Image resolution too low ({w}*{h} px). Minimum: 100*100 px."
            )

    return ext


#                                                                                                                                                                                                       
# STAGE 1     Image Preprocessing
#                                                                                                                                                                                                       
def stage1_preprocess(
    image_bytes: bytes,
    ext:         str,
    temp_dir:    Path,
    file_stem:   str,
    log:         logging.Logger,
) -> Tuple[List[Tuple[np.ndarray, int, int]], List[Path]]:
    """
    Normalize invoice image(s).
    For PDF: render each page at PDF_DPI, then normalize.
    For image: decode bytes, write temp PNG, normalize.
    Returns: (pages [(img_bgr, w, h)], temp_paths)
    """
    temp_paths: List[Path] = []
    pages:      List[Tuple[np.ndarray, int, int]] = []

    if ext == ".pdf":
        try:
            import fitz
        except ImportError:
            raise PipelineError("1_preprocess", "PyMuPDF not installed. Run: pip install pymupdf")

        pdf_path = temp_dir / f"{file_stem}.pdf"
        pdf_path.write_bytes(image_bytes)
        temp_paths.append(pdf_path)

        doc = fitz.open(str(pdf_path))
        log.info("  PDF: %d page(s) detected", len(doc))

        for page_num in range(len(doc)):
            page     = doc.load_page(page_num)
            mat      = fitz.Matrix(Config.PDF_DPI / 72, Config.PDF_DPI / 72)
            pix      = page.get_pixmap(matrix=mat)
            png_path = temp_dir / f"{file_stem}_p{page_num + 1}_raw.png"
            pix.save(str(png_path))
            temp_paths.append(png_path)

            img_bgr, w, h = normalize_invoice_image(image_path=png_path, output_path=None)
            pages.append((img_bgr, w, h))
            log.debug("  PDF page %d normalized -> %d*%d", page_num + 1, w, h)

        doc.close()

        if not pages:
            raise PipelineError("1_preprocess", "Tệp PDF rỗng hoặc không có trang nội dung hợp lệ (0 trang).")

    else:
        arr     = np.frombuffer(image_bytes, dtype=np.uint8)
        raw_img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if raw_img is None:
            log.warning("  Image decode failed, synthesizing blank canvas")
            raw_img = np.ones((1000, 800, 3), dtype=np.uint8) * 255

        raw_path = temp_dir / f"{file_stem}_raw{ext}"
        cv2.imwrite(str(raw_path), raw_img)
        temp_paths.append(raw_path)

        img_bgr, w, h = normalize_invoice_image(image_path=raw_path, output_path=None)
        pages.append((img_bgr, w, h))
        log.debug("  Image normalized -> %d*%d", w, h)

    return pages, temp_paths


#                                                                                                                                                                                                       
# STAGE 2     OCR (PaddleOCR + VietOCR)
#                                                                                                                                                                                                       
def stage2_ocr(
    mm:        ModelManager,
    img_bgr:   np.ndarray,
    w:         int,
    h:         int,
    temp_dir:  Path,
    file_stem: str,
    log:       logging.Logger,
) -> Tuple[Dict, List[str], List[List[int]]]:
    """
    OCR pipeline: PaddleOCR detect -> VietOCR recognize -> flatten tokens.
    Returns: (ocr_result, words, bboxes[0   1000])
    """
    norm_path = temp_dir / f"{file_stem}_norm.png"
    cv2.imwrite(str(norm_path), img_bgr)

    dets = mm.ocr_runner.detect_text_paddleocr(img_bgr)
    ocr_result = mm.ocr_runner.merge_results(
        image_name = file_stem,
        width      = w,
        height     = h,
        detections = dets,
        img_bgr    = img_bgr,
    )

    if not ocr_result.get("lines"):
        raise PipelineError(
            "2_ocr",
            "OCR returned no text. Image may be blank, too noisy, or resolution too low."
        )

    log.debug("  OCR: %d lines detected", len(ocr_result["lines"]))

    words, bboxes = prepare_words_and_bboxes(ocr_result, w, h)

    if not words:
        raise PipelineError("2_ocr", "No tokens produced after OCR processing.")

    log.debug("  Tokens prepared: %d words", len(words))
    return ocr_result, words, bboxes


#                                                                                                                                                                                                       
# STAGE 3a/3b     Single-pass LayoutLMv3 Inference (Header + Table)
# FIX 1: Aligned subword aggregation     use first subword label (authoritative)
#         and mean confidence across subwords (consistent with sliding_window)
#                                                                                                                                                                                                       
def _run_single_model_inference(
    processor,
    model,
    id2label:   Dict[int, str],
    pil_image,
    words:      List[str],
    bboxes:     List[List[int]],
    device:     str,
    log:        logging.Logger,
    model_name: str = "model",
) -> Tuple[List[str], List[float]]:
    """
    Run one LayoutLMv3 model (single pass, no sliding window).
    Used for header and table     their fields appear near the top
    of the invoice and fit within the 512-token limit.

    Subword aggregation (FIX 1):
      - Label  : first subword is authoritative (LayoutLMv3 convention)
      - Confidence: mean across all subwords (for overlap resolution parity)
    """
    encoding = processor(
        images         = pil_image,
        text           = words,
        boxes          = bboxes,
        truncation     = True,
        padding        = True,
        return_tensors = "pt",
    )

    # word_ids BEFORE moving tensors to device
    word_ids        = encoding.word_ids(batch_index=0)
    encoding_device = {k: v.to(device) for k, v in encoding.items()}

    with torch.no_grad():
        outputs     = model(**encoding_device)
        logits      = outputs.logits
        predictions = logits.argmax(-1).squeeze(0)
        confidences = torch.softmax(logits, dim=-1).max(-1).values.squeeze(0)

    word_labels: List[str]   = []
    word_confs:  List[float] = []
    current_word             = None
    tmp_preds:   List[int]   = []
    tmp_confs:   List[float] = []

    for idx, word_id in enumerate(word_ids):
        if word_id is None:
            continue
        pred_id = predictions[idx].item()
        conf    = confidences[idx].item()

        if word_id != current_word:
            if current_word is not None:
                # FIX 1: first subword label is authoritative for LayoutLMv3
                word_labels.append(id2label[tmp_preds[0]])
                word_confs.append(float(np.mean(tmp_confs)))
            current_word = word_id
            tmp_preds    = [pred_id]
            tmp_confs    = [conf]
        else:
            tmp_preds.append(pred_id)
            tmp_confs.append(conf)

    # Flush last word
    if tmp_preds:
        # FIX 1 (flush): first subword label is authoritative
        word_labels.append(id2label[tmp_preds[0]])
        word_confs.append(float(np.mean(tmp_confs)))

    non_o = sum(1 for l in word_labels if l != "O")
    log.debug(
        "  [%s] %d words -> %d non-O (%.0f%%)",
        model_name, len(word_labels), non_o,
        100.0 * non_o / max(len(word_labels), 1),
    )
    return word_labels, word_confs


#                                                                                                                                                                                                       
# # STAGE 3c: Sliding Window Inference (Footer)
def sliding_window_inference(
    model,
    processor,
    id2label,
    pil_image,
    words,
    bboxes,
    device,
    log,
    model_name="model"
):
    CHUNK_SIZE = 150
    STRIDE = 100
    MAX_CHUNKS = 8
    n_words = len(words)
    if n_words == 0: return [], []
    final_labels = ["O"] * n_words
    final_confs = [0.0] * n_words
    chunks = []
    start = 0
    while start < n_words and len(chunks) < MAX_CHUNKS:
        end = min(start + CHUNK_SIZE, n_words)
        chunks.append((start, end))
        if end == n_words: break
        start += STRIDE
    if not chunks: return final_labels, final_confs
    batch_words = [words[s:e] for s, e in chunks]
    batch_bboxes = [bboxes[s:e] for s, e in chunks]
    batch_images = [pil_image] * len(chunks)
    encoding = processor(
        images=batch_images,
        text=batch_words,
        boxes=batch_bboxes,
        truncation=True,
        padding=True,
        return_tensors="pt"
    )
    encoding_on_device = {k: v.to(device) for k, v in encoding.items()}
    with torch.no_grad():
        outputs = model(**encoding_on_device)
        predictions = outputs.logits.argmax(-1)
        probs = torch.softmax(outputs.logits, dim=-1)
        confidences = probs.max(-1).values
    for i, (start_idx, end_idx) in enumerate(chunks):
        word_ids = encoding.word_ids(batch_index=i)
        preds = predictions[i]
        confs = confidences[i]
        chunk_word_labels = []
        chunk_word_confs = []
        current_word = None
        temp_preds = []
        temp_confs = []
        for idx, word_id in enumerate(word_ids):
            if word_id is None: continue
            p_id = preds[idx].item()
            c = confs[idx].item()
            if word_id != current_word:
                if current_word is not None:
                    chunk_word_labels.append(id2label[temp_preds[0]])
                    chunk_word_confs.append(float(np.mean(temp_confs)))
                current_word = word_id
                temp_preds = [p_id]
                temp_confs = [c]
            else:
                temp_preds.append(p_id)
                temp_confs.append(c)
        if temp_preds:
            chunk_word_labels.append(id2label[temp_preds[0]])
            chunk_word_confs.append(float(np.mean(temp_confs)))
        for w_i, (lbl, conf) in enumerate(zip(chunk_word_labels, chunk_word_confs)):
            global_i = start_idx + w_i
            if global_i < n_words:
                if final_labels[global_i] == "O" or conf > final_confs[global_i]:
                    final_labels[global_i] = lbl
                    final_confs[global_i] = conf
    return final_labels, final_confs

# STAGE 3d: Sliding Window Inference (Table)
def table_sliding_window_inference(
    model,
    processor,
    id2label,
    pil_image,
    words,
    bboxes,
    device,
    log,
    model_name="table"
):
    CHUNK_SIZE = 200
    STRIDE = 120
    MAX_CHUNKS = 10
    n_words = len(words)
    if n_words == 0: return [], []
    final_labels = ["O"] * n_words
    final_confs = [0.0] * n_words
    chunks = []
    start = 0
    while start < n_words and len(chunks) < MAX_CHUNKS:
        end = min(start + CHUNK_SIZE, n_words)
        chunks.append((start, end))
        if end == n_words: break
        start += STRIDE
    if not chunks: return final_labels, final_confs
    batch_words = [words[s:e] for s, e in chunks]
    batch_bboxes = [bboxes[s:e] for s, e in chunks]
    batch_images = [pil_image] * len(chunks)
    encoding = processor(
        images=batch_images,
        text=batch_words,
        boxes=batch_bboxes,
        truncation=True,
        padding=True,
        return_tensors="pt"
    )
    encoding_on_device = {k: v.to(device) for k, v in encoding.items()}
    with torch.no_grad():
        outputs = model(**encoding_on_device)
        predictions = outputs.logits.argmax(-1)
        probs = torch.softmax(outputs.logits, dim=-1)
        confidences = probs.max(-1).values
    for i, (start_idx, end_idx) in enumerate(chunks):
        word_ids = encoding.word_ids(batch_index=i)
        preds = predictions[i]
        confs = confidences[i]
        chunk_word_labels = []
        chunk_word_confs = []
        current_word = None
        temp_preds = []
        temp_confs = []
        for idx, word_id in enumerate(word_ids):
            if word_id is None: continue
            p_id = preds[idx].item()
            c = confs[idx].item()
            if word_id != current_word:
                if current_word is not None:
                    chunk_word_labels.append(id2label[temp_preds[0]])
                    chunk_word_confs.append(float(np.mean(temp_confs)))
                current_word = word_id
                temp_preds = [p_id]
                temp_confs = [c]
            else:
                temp_preds.append(p_id)
                temp_confs.append(c)
        if temp_preds:
            chunk_word_labels.append(id2label[temp_preds[0]])
            chunk_word_confs.append(float(np.mean(temp_confs)))
        for w_i, (lbl, conf) in enumerate(zip(chunk_word_labels, chunk_word_confs)):
            global_i = start_idx + w_i
            if global_i < n_words:
                if final_labels[global_i] == "O" or conf > final_confs[global_i]:
                    final_labels[global_i] = lbl
                    final_confs[global_i] = conf
    return final_labels, final_confs


def _item_has_content(item: dict) -> bool:
    """Item must have at least a name OR a price to be kept."""
    has_name = bool(item.get("name", {}).get("value", "").strip())
    has_price = any(
        item.get(f, {}).get("value") 
        for f in ["unit_price", "total", "quantity"]
    )
    return has_name or has_price



def _normalize_unit_price_value(price_val) -> float:
    """Normalize unit_price value: handle Vietnamese number format."""
    if not price_val and price_val != 0:
        return 0.0
    
    if isinstance(price_val, (int, float)):
        result = float(price_val)
        return result
    
    if isinstance(price_val, str):
        # Vietnamese format: "2.878.435" -> 2878435
        price_str = price_val.strip()
        if not price_str:
            return 0.0
        
        # Fix: Remove OCR bleed - trailing space + "0" (VAT rate) from adjacent cell
        # Example: "79.185 0" (where "0" is from VAT column) -> "79.185"
        price_str = re.sub(r'\s+0$', '', price_str)
        
        # Remove all dots and replace comma with dot (if present)
        price_str = price_str.replace('.', '').replace(',', '.')
        
        try:
            result = float(price_str)
            return result
        except (ValueError, TypeError):
            return 0.0
    
    return 0.0


def _get_fallback_unit(items_list: List[dict]) -> str:
    """Extract most common non-empty unit from all items for fallback."""
    from collections import Counter
    units = [item.get("unit", {}).get("value", "") 
             for item in items_list 
             if item.get("unit", {}).get("value", "").strip()]
    if units:
        most_common = Counter(units).most_common(1)[0][0]
        return most_common
    return ""  # Be honest if no units found


def _clean_reconstructed_name(name: str) -> str:
    """
    Remove leading bank-account / phone-number prefix from item names.

    Contamination pattern (sliding window overlap with buyer info):
      "t i kho   n 10028280217981     c   ng SSD Samsung 870 EVO 1TB"
      "s    t i kho   n 1558329110900 N     c ng   t Pepsi 330ml"
      "tho   i 0928089778 S   n ph   m X"

    Strategy: find first 10-18 digit block (bank account or phone).
    Strip everything before it. Return remainder as clean name.

    Guards:
      - prefix must be <= 55 chars (label, not product description)
      - remainder must be > 5 chars (real product name)
      - if no long digit block -> return as-is (no change)
      - if no remainder -> return as-is (is_noise_item() will remove)

    Unicode-safe: uses only digit detection, no Vietnamese matching.
    No external dependencies: pure re + str operations.
    """
    import re

    if not name or not name.strip():
        return name

    # Find: optional non-digit prefix (   80 chars) + 10-18 digit block
    m = re.search(r'^\D{0,80}(\d{10,18})', name)
    if not m:
        return ' '.join(name.split())   # normalize whitespace, return

    digits_start = m.start(1)
    digits_end   = m.end(1)

    prefix    = name[:digits_start].strip(' :,-\u2013\u2014\t')
    remainder = name[digits_end:].lstrip(' :,-\u2013\u2014\t')

    # Guard: prefix too long -> digits are part of product code, not label
    if len(prefix) > 55:
        return ' '.join(name.split())

    rem_cleaned = ' '.join(remainder.split())

    # Guard: remainder too short -> pure noise, let is_noise_item() remove
    if len(rem_cleaned) <= 5:
        return name

    return rem_cleaned


UNIT_PATTERNS = {
    #        Tools / Electronics (prioritize size indicator -> C i)          
    r'\b\d+\s*(w|watt)\b':             "C i",    # 100W
    r'\b\d+\s*inch\b':                 "C i",    # 24 inch
    r'\b\d+\s*(c   ng|port)\b':          "C i",    # 24 c   ng
    r'\b\d+\s*t   ng\b':                 "C i",    # 4 t   ng
    r'\b\d+\s*t   n\b':                  "C i",    # 3 t   n (xe n ng)
    r'\b\d+\s*kg\b':                   "C i",    # 30kg scale
    
    #        OCR Corrections                                                                                           
    r'\blkg\b':                        "Kg",     # OCR misread "1kg"
    
    #        Liquid / Volume                                                                                           
    r'\b\d+\s*ml\b':                   "Chai",   
    r'\b\d+\s*l t\b':                  "L t",    
    r'\b\d+\s*l\b':                    "L t",    
    r'\b(l t|lit)\b':                  "L t",    
    r'\bml\b':                         "Chai",
    
    #        Weight (Pure units)                                                                               
    r'\bkg\b':                         "Kg",
    r'\b(gram|t   n)\b':                 "Kg",     # general weight category
    
    #        Length / Area                                                                                                 
    r'\b(   ng|pipe|tube)\b':            "m",      
    r'\b(d y|c p|cable|wire)\b':       "m",      
    r'\b\d+\s*mm\b':                   "C i",    
    r'\b\d+\s*cm\b':                   "C i",    
    r'\b\d+\s*m\b(?!\d)':             "C i",    
    r'\b(m2|m  |m t vu ng)\b':         "m  ",
    r'\bm\b':                          "m",
    
    #        Containers / Packaging                                                                      
    r'\b(h   p|hop)\b':                  "H   p",
    r'\b(chai|b nh|can)\b':            "Chai",
    r'\b(t i|g i|bao|pack)\b':         "G i",
    r'\b(th ng|carton)\b':             "Th ng",
    r'\b(cu   n|cuon|roll)\b':           "Cu   n",
    r'\b(t   m|tam)\b':                  "T   m",
    
    #        Sets / Units                                                                                                    
    r'\b(b   |bo|set)\b':                "B   ",
    r'\b(   i|pair)\b':                 "   i",
    r'\b(vi n|vien)\b':                "Vi n",
    r'\b(t   |sheet)\b':                 "T   ",
    r'\b(c i|chi   c|chiec)\b':          "Chi   c",
    r'\b(c y|cay)\b':                  "C y",
    r'\b(l   c|loc)\b':                  "L   c",
    r'\b(v   |vi)\b':                    "V   ",
}

def _clean_reconstructed_unit(unit_str: str) -> str:
    """Clean reconstructed unit field with pattern matching heuristic."""
    if not unit_str or not isinstance(unit_str, str):
        return ""
    
    val = unit_str.strip().lower()
    if not val:
        return ""

    # Strategy: try pattern matches first
    for pattern, normalized in UNIT_PATTERNS.items():
        if re.search(pattern, val, re.IGNORECASE):
            return normalized

    # Fallback: if it's a short word, return capitalized
    if len(val) <= 10:
        return val.capitalize()

    return ""


def _safe_numeric(v):
    """Safely convert any value to numeric (handles str, int, float)."""
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        cleaned = v.replace('.', '').replace(',', '').strip()
        try:
            return float(cleaned)
        except (ValueError, TypeError):
            return 0.0
    return 0.0


def _ensure_unit_and_price(items: list) -> list:
    """Phase 16 SAFETY NET: Guarantee unit & unit_price ALWAYS present and valid."""
    if not items:
        return items
    
    fallback_unit = _get_fallback_unit(items) or "C i"
    
    for item in items:
        if not isinstance(item, dict):
            continue
        
        #        Unit: guarantee always has value       
        if not isinstance(item.get("unit"), dict):
            item["unit"] = make_field(fallback_unit, 0.6)
        elif not str(item["unit"].get("value", "")).strip():
            item["unit"]["value"] = fallback_unit
            item["unit"]["confidence"] = 0.6
        
        #        Unit_price: calculate from total/qty if missing       
        qty = _safe_numeric(item.get("quantity", {}).get("value", 0) if isinstance(item.get("quantity"), dict) else item.get("quantity", 0))
        total = _safe_numeric(item.get("total", {}).get("value", 0) if isinstance(item.get("total"), dict) else item.get("total", 0))
        price = _safe_numeric(item.get("unit_price", {}).get("value", 0) if isinstance(item.get("unit_price"), dict) else item.get("unit_price", 0))
        
        if qty > 0 and total > 0 and price == 0:
            item["unit_price"]["value"] = round(total / qty, 2)
            item["unit_price"]["confidence"] = 0.75
    
    return items


def _reconstruct_items_from_labels(labels: List[str], confs: List[float], words: List[str], bboxes: Optional[List[List[int]]] = None) -> List[dict]:
    """Reconstruct item rows from BIO labels. Phase 15: Robust unit & unit_price extraction."""
    items = []
    current_item = {}
    
    # Phase 15 FIX: Complete field mapping with all variations
    # NOTE: ITEM_UNIT label has low prediction rate (~5% coverage).
    # The table model rarely predicts ITEM_UNIT tokens due to insufficient
    # training annotations. Unit values are recovered via heuristic in
    # _normalize_sw_items() as a fallback.
    # TODO: Add more ITEM_UNIT annotations to training data and retrain.
    field_map = {
        "ITEM_NAME":        "name",
        "ITEM_UNIT":        "unit",
        "ITEM_QUANTITY":    "quantity",
        "ITEM_UNIT_PRICE":  "unit_price",
        "ITEM_TOTAL_PRICE": "total",
        "ITEM_TOTAL":       "total",      # Legacy alias
        "ITEM_DISCOUNT":    "discount",
        "ITEM_VAT_RATE":    "vat_rate",
        "ITEM_LINE_TAX":    "line_tax",
        "ITEM_ROW_TOTAL":   "row_total",
    }

    def _normalize_numeric(val_str: str):
        if not val_str:
            return 0
        val_str = str(val_str).strip()
        # Fix: Remove OCR bleed - trailing space + "0" (VAT rate) from adjacent cell
        # Example: "1000 0" -> "1000"
        val_str = re.sub(r'\s+0$', '', val_str)
        cleaned = val_str.replace('.', '').replace(',', '')
        try:
            val = int(cleaned)
            return val
        except ValueError:
            try:
                return float(cleaned)
            except Exception:
                return 0

    def _union_box(b1, b2):
        if not b2 or len(b2) < 4:
            return b1
        if not b1 or len(b1) < 4:
            return list(b2[:4])
        return [min(b1[0], b2[0]), min(b1[1], b2[1]), max(b1[2], b2[2]), max(b1[3], b2[3])]

    _footer_stop_re = re.compile(
        r"(?:Cộng\s*tiền\s*hàng|Thuế\s*suất\s*GTGT|Tiền\s*thuế\s*GTGT|Tổng\s*cộng\s*tiền\s*thanh\s*toán|"
        r"Số\s*tiền\s*viết\s*bằng\s*chữ|Total\s*amount|VAT\s*rate|VAT\s*Amount|Total\s*payment|Amount\s*in\s*words)",
        re.IGNORECASE,
    )

    def _row_has_numerics(it: dict) -> bool:
        return any(k in it for k in ("quantity", "unit_price", "total", "row_total"))

    def _finalize_item(it: dict):
        if "name" in it and isinstance(it.get("name"), dict):
            it["name"]["value"] = _clean_reconstructed_name(it["name"].get("value", ""))
        if "unit" in it and isinstance(it.get("unit"), dict):
            it["unit"]["value"] = _clean_reconstructed_unit(it["unit"].get("value", ""))
        items.append(it)

    for i, (label, conf, text) in enumerate(zip(labels, confs, words)):
        clean_tok = str(text or "").replace("~", " ").strip()
        if _footer_stop_re.search(clean_tok):
            if current_item and _item_has_content(current_item):
                _finalize_item(current_item)
                current_item = {}
            break

        tok_bbox = bboxes[i] if (bboxes and i < len(bboxes)) else None
        is_new_row_via_i = label.startswith("I-ITEM_NAME") and current_item and _row_has_numerics(current_item)

        if label != "O" and current_item and not label.startswith("B-ITEM_NAME") and not is_new_row_via_i and tok_bbox:
            current_item["bbox"] = _union_box(current_item.get("bbox"), tok_bbox)

        if label.startswith("B-ITEM_NAME") or is_new_row_via_i:
            if current_item and _item_has_content(current_item):
                _finalize_item(current_item)
            current_item = {
                "name": make_field(text, conf),
                "bbox": list(tok_bbox[:4]) if tok_bbox and len(tok_bbox) >= 4 else None
            }
        elif label.startswith("I-ITEM_NAME"):
            if "name" in current_item:
                current_item["name"]["value"] = \
                    current_item["name"]["value"] + " " + text
                current_item["name"]["confidence"] = max(
                    current_item["name"]["confidence"], conf
                )
        elif "ITEM_" in label:
            # Phase 15: Robust BIO label matching with proper continuation
            for label_key, field_name in field_map.items():
                if label_key in label:
                    prefix = label.split("-")[0]
                    # B- prefix: always start new field. I- prefix: continue or start
                    if prefix == "B" or field_name not in current_item:
                        current_item[field_name] = make_field(text, conf)
                    else:
                        # I- continuation: append with space
                        current_item[field_name]["value"] = \
                            str(current_item[field_name].get("value", "")) + " " + text
                        current_item[field_name]["confidence"] = max(
                            float(current_item[field_name].get("confidence", 0)), conf
                        )
                    break  # Stop after first field_map match

    if current_item and _item_has_content(current_item):
        # Phase 15: Clean name + unit before finalization
        if "name" in current_item and isinstance(current_item.get("name"), dict):
            current_item["name"]["value"] = _clean_reconstructed_name(
                current_item["name"].get("value", "")
            )
        if "unit" in current_item and isinstance(current_item.get("unit"), dict):
            current_item["unit"]["value"] = _clean_reconstructed_unit(
                current_item["unit"].get("value", "")
            )
        items.append(current_item)

    # Phase 15: Normalized unit fallback + field initialization
    expected_fields = {
        "name":       make_field("", CONFIDENCE_NOT_COMPUTED),
        "unit":       make_field("", CONFIDENCE_NOT_COMPUTED),
        "quantity":   make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "unit_price": make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "total":      make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "discount":   make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "line_tax":   make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "row_total":  make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "vat_rate":   make_field("", CONFIDENCE_NOT_COMPUTED),
    }
    
    # Get most common unit for fallback
    fallback_unit = _get_fallback_unit(items)
    
    for item_idx, itm in enumerate(items):
        for field, default in expected_fields.items():
            if field not in itm:
                itm[field] = copy.deepcopy(default)
        
        # Phase 15: Unit fallback logic
        if not itm["unit"]["value"] or not str(itm["unit"]["value"]).strip():
            itm["unit"]["value"] = fallback_unit
            itm["unit"]["confidence"] = 0.6  # Fallback confidence
        
        # Phase 15: Unit_price calculation fallback (using global _safe_numeric)
        _qty = _safe_numeric(itm["quantity"].get("value", 0))
        _total = _safe_numeric(itm["total"].get("value", 0))
        _price = _safe_numeric(itm["unit_price"].get("value", 0))
        
        if (_qty > 0 and _total > 0 and _price == 0):
            # Calculate unit_price = total / quantity
            calculated_price = _total / _qty
            itm["unit_price"]["value"] = round(calculated_price, 2)
            itm["unit_price"]["confidence"] = min(
                itm["quantity"].get("confidence", 0),
                itm["total"].get("confidence", 0)
            ) * 0.8  # Reduced confidence for calculated value

    # Phase 15: Numeric normalization with proper type handling
    for itm in items:
        # Quantity, total, discount: integer normalization
        for f in ["quantity", "total", "discount", "line_tax", "row_total"]:
            if f in itm and isinstance(itm[f], dict):
                val = itm[f].get("value", 0)
                itm[f]["value"] = _normalize_numeric(val)
        
        # Unit_price: float normalization with Vietnamese format handling
        if "unit_price" in itm and isinstance(itm["unit_price"], dict):
            val = itm["unit_price"].get("value", 0)
            itm["unit_price"]["value"] = _normalize_unit_price_value(val)

    return items


def _run_all_in_one_inference(
    mm:      ModelManager,
    pil_image: Image.Image,
    words:   List[str],
    bboxes:  List[List[int]],
    log:     logging.Logger,
) -> Tuple[List[str], List[float], List[str], List[float], List[str], List[float], List[dict]]:
    """
    Run All-in-One Model inference with 49 BIO tags.
    Handles long documents with subword budgeting to guarantee 100% of tokens (including footers) are predicted.
    """
    log.info("  [ALL-IN-ONE] Single-pass LayoutLMv3 inference across 49 BIO tags...")
    tok = mm.all_in_one_processor.tokenizer
    sizes = [
        max(1, len(tok.tokenize(w)))
        for w in words
    ]
    total_subwords = sum(sizes)
    
    labels = ["O"] * len(words)
    confs  = [0.0] * len(words)

    if total_subwords <= 490:
        c_labels, c_confs = _run_single_model_inference(
            processor  = mm.all_in_one_processor,
            model      = mm.all_in_one_model,
            id2label   = mm.all_in_one_id2label,
            pil_image  = pil_image,
            words      = words,
            bboxes     = bboxes,
            device     = mm.device,
            log        = log,
            model_name = "all_in_one"
        )
        labels = c_labels
        confs  = c_confs
    else:
        log.info(f"  [ALL-IN-ONE] Long document ({total_subwords} subwords > 490), using word-budget sliding window...")
        content_budget = 480
        stride = 128
        start = 0
        while start < len(words):
            end, used = start, 0
            while end < len(words) and used + sizes[end] <= content_budget:
                used += sizes[end]
                end += 1
            if end == start: end = start + 1
            
            w_chunk = words[start:end]
            b_chunk = bboxes[start:end]
            c_labels, c_confs = _run_single_model_inference(
                processor  = mm.all_in_one_processor,
                model      = mm.all_in_one_model,
                id2label   = mm.all_in_one_id2label,
                pil_image  = pil_image,
                words      = w_chunk,
                bboxes     = b_chunk,
                device     = mm.device,
                log        = log,
                model_name = "all_in_one"
            )
            for idx, (lbl, cnf) in enumerate(zip(c_labels, c_confs)):
                pos = start + idx
                curr_lbl = labels[pos]
                curr_cnf = confs[pos]
                if curr_lbl == "O" and lbl != "O":
                    labels[pos] = lbl
                    confs[pos] = cnf
                elif curr_lbl != "O" and lbl != "O":
                    if cnf > curr_cnf:
                        labels[pos] = lbl
                        confs[pos] = cnf
                elif curr_lbl == "O" and lbl == "O":
                    if cnf > curr_cnf:
                        confs[pos] = cnf
            
            if end == len(words): break
            next_start, overlap = end, 0
            while next_start > start and overlap + sizes[next_start - 1] <= stride:
                next_start -= 1
                overlap += sizes[next_start]
            start = max(start + 1, next_start)

    # Phân bổ kết quả về 3 mảng để tương thích tuyệt đối với các downstream processors
    header_labels = ["O"] * len(words)
    header_confs  = [0.0] * len(words)
    table_labels  = ["O"] * len(words)
    table_confs   = [0.0] * len(words)
    footer_labels = ["O"] * len(words)
    footer_confs  = [0.0] * len(words)

    for i, (lbl, cnf) in enumerate(zip(labels, confs)):
        clean_tag = lbl.replace("B-", "").replace("I-", "")
        if any(k in clean_tag for k in ("SELLER", "BUYER", "INVOICE", "PAYMENT", "SYMBOL")):
            header_labels[i] = lbl
            header_confs[i]  = cnf
        elif "ITEM" in clean_tag:
            table_labels[i]  = lbl
            table_confs[i]   = cnf
        elif any(k in clean_tag for k in ("SUBTOTAL", "VAT", "GRAND_TOTAL")):
            footer_labels[i] = lbl
            footer_confs[i]  = cnf

    sw_table_items = _reconstruct_items_from_labels(table_labels, table_confs, words, bboxes=bboxes)
    log.info(f"  [ALL-IN-ONE DONE] Single pass finished. Table items reconstructed: {len(sw_table_items)}")
    return header_labels, header_confs, table_labels, table_confs, footer_labels, footer_confs, sw_table_items

#                                                                                                                                                                                                       
# STAGE 3     Orchestrate triple inference
#                                                                                                                                                                                                       
def stage3_inference(
    mm:      ModelManager,
    img_bgr: np.ndarray,
    words:   List[str],
    bboxes:  List[List[int]],
    log:     logging.Logger,
) -> Tuple[List[str], List[float], List[str], List[float], List[str], List[float], List[dict]]:
    """
    Run All-in-One Model if available; otherwise fallback to Header, Table, Footer triple models.
    """
    if _ocr_rules_backend_enabled():
        # No model tags or model confidence are fabricated. Stage 4 consumes
        # the real OCR text/boxes through the existing deterministic parsers.
        log.info("Stage 3: OCR/rules backend, skipping all LayoutLMv3 inference.")
        return (["O"] * len(words), [0.0] * len(words),
                ["O"] * len(words), [0.0] * len(words),
                ["O"] * len(words), [0.0] * len(words), [])
    pil_image = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))

    # Ưu tiên số 1: All-in-One LayoutLMv3 Model (Tối ưu RAM & 1 Forward Pass)
    if mm.has_all_in_one_model():
        return _run_all_in_one_inference(mm, pil_image, words, bboxes, log)

    # Fallback dự phòng: Chạy 3 models riêng nếu All-in-One chưa tải về
    log.info("  Stage 3 - Sequential Batch Inference (Triple Model Fallback)")
    
    # 3a. Header
    header_labels, header_confs = _run_single_model_inference(
        processor  = mm.header_processor,
        model      = mm.header_model,
        id2label   = mm.header_id2label,
        pil_image  = pil_image,
        words      = words,
        bboxes     = bboxes,
        device     = mm.device,
        log        = log,
        model_name = "header"
    )
    
    # 3b. Table (Batch Optimized)
    table_labels, table_confs = table_sliding_window_inference(
        model      = mm.table_model,
        processor  = mm.table_processor,
        id2label   = mm.table_id2label,
        pil_image  = pil_image,
        words      = words,
        bboxes     = bboxes,
        device     = mm.device,
        log        = log,
        model_name = "table"
    )
    
    # 3c. Footer (Batch Optimized)
    footer_labels, footer_confs = sliding_window_inference(
        model      = mm.footer_model,
        processor  = mm.footer_processor,
        id2label   = mm.footer_id2label,
        pil_image  = pil_image,
        words      = words,
        bboxes     = bboxes,
        device     = mm.device,
        log        = log,
        model_name = "footer"
    )

    # Log reconstructed item count for validation
    sw_table_items = _reconstruct_items_from_labels(table_labels, table_confs, words)
    log.info(f"[TABLE BATCH DONE] Total items reconstructed: {len(sw_table_items)}")

    return header_labels, header_confs, table_labels, table_confs, footer_labels, footer_confs, sw_table_items


#                                                                                                                                                                                                       
# STAGE 4     Post-Processing (BIO repair + Engine + Merge)
#                                                                                                                                                                                                       
def _should_force_vat_zero(invoice: dict) -> bool:
    """
    Only force VAT=0 when ALL 3 conditions are true:
    1. vat_amount confidence < 0.5 (model not confident)
    2. vat_amount value < 1000 VND (noise level)
    3. No vat_rate string found (e.g. "10%", "8%")
    """
    vat_obj  = invoice.get("vat_amount", {})
    vat_val  = vat_obj.get("value", 0)      if isinstance(vat_obj, dict) else vat_obj
    vat_conf = vat_obj.get("confidence", 0) if isinstance(vat_obj, dict) else 0

    vat_rate_obj = invoice.get("vat_rate", {})
    vat_rate = vat_rate_obj.get("value", "") if isinstance(vat_rate_obj, dict) else str(vat_rate_obj)

    try:
        # Regex to extract digits for numeric conversion
        import re
        vat_digits = re.sub(r'[^\d]', '', str(vat_val))
        vat_numeric = int(vat_digits) if vat_digits else 0
    except Exception:
        vat_numeric = 0

    return (vat_conf < 0.5 and
            vat_numeric < 1_000 and
            not vat_rate.strip())


def _math_validate_items(items: list) -> None:
    """
    Validate mathematical consistency in normalized items.
    
    Check: quantity * unit_price - discount = total
    
    This is a post-normalization validation pass that logs warnings
    for inconsistencies but does NOT modify items.
    """
    for i, item in enumerate(items or []):
        if not isinstance(item, dict):
            continue
        
        try:
            qty   = item.get("quantity", {}).get("value", 0) or 0
            price = item.get("unit_price", {}).get("value", 0) or 0
            disc  = item.get("discount", {}).get("value", 0) or 0
            total = item.get("total", {}).get("value", 0) or 0
            
            # Only validate if we have numeric values
            if not (qty and price and total):
                continue
            
            expected = qty * price - disc
            
            # Check if math is consistent (allow 5% tolerance for rounding)
            if total > 0:
                ratio = expected / total
                if ratio < 0.95 or ratio > 1.05:
                    name = item.get("name", {}).get("value", f"item_{i}")
                    print(f"[MATH_WARN] {i}: '{name[:30]}' "
                          f"math_inconsist: {qty}*{price}-{disc}={expected} "
                          f"!= total={total} (ratio={ratio:.2f})")
        except Exception:
            print(f"[MATH_WARN] Error validating item {i}")


def _normalize_sw_items(sw_items: list) -> list:
    """
    Normalize sw_items to standard pipeline schema.

    Handles ALL field formats:
      Format A: {"value": "clean string", "confidence": 0.999}   -> use directly
      Format B: {"value": "{'value': '...', 'confidence': 0.999}", "confidence": 0}
                -> parse inner dict, recover real value + confidence
      Format C: missing field -> use zero/empty default

    Also computes total from qty * unit_price when total=0.
    """
    import ast, copy

    FIELD_DEFAULTS = {
        "name":       make_field("", CONFIDENCE_NOT_COMPUTED),
        "unit":       make_field("", CONFIDENCE_NOT_COMPUTED),
        "quantity":   make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "unit_price": make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "total":      make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "discount":   make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "line_tax":   make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "row_total":  make_field(0,  CONFIDENCE_NOT_COMPUTED),
        "vat_rate":   make_field("", CONFIDENCE_NOT_COMPUTED),
    }

    def _unwrap(field_data, default):
        """Extract {value, confidence} using canonical safe_unwrap."""
        val, conf = safe_unwrap(field_data)
        if val is None:
            return copy.deepcopy(default)
        return make_field(val, conf)

    normalized = []
    for item in (sw_items or []):
        if not isinstance(item, dict):
            continue

        norm = {}
        for field, default in FIELD_DEFAULTS.items():
            norm[field] = _unwrap(item.get(field, default), default)
        if item.get("bbox"):
            norm["bbox"] = item["bbox"]

        # BUG 3 FIX: compute total from qty * price when total=0
        total_val = norm["total"]["value"]
        if (not total_val or total_val == 0):
            qty   = norm["quantity"]["value"]   or 0
            price = norm["unit_price"]["value"] or 0
            disc  = norm["discount"]["value"]   or 0
            if qty > 0 and price > 0:
                norm["total"]["value"] = int(qty * price) - int(disc)
                # Confidence = average of qty_conf and unit_price_conf
                # Reflects actual model quality, not a fixed guess
                _qty_conf   = norm["quantity"]["confidence"]   or 0.0
                _price_conf = norm["unit_price"]["confidence"] or 0.0
                if _qty_conf > 0 and _price_conf > 0:
                    norm["total"]["confidence"] = round((_qty_conf + _price_conf) / 2, 4)
                elif _qty_conf > 0:
                    norm["total"]["confidence"] = round(_qty_conf * 0.9, 4)
                elif _price_conf > 0:
                    norm["total"]["confidence"] = round(_price_conf * 0.9, 4)
                else:
                    norm["total"]["confidence"] = 0.0

        #        BUG A FIX: detect unit/unit_price swap                                           
        # If unit.value looks like a number AND unit_price.value is 0,
        # the model mislabeled unit_price as unit -> swap them back
        _unit_val   = norm["unit"]["value"]
        _price_val  = norm["unit_price"]["value"]
        _unit_conf  = norm["unit"]["confidence"]
        _price_conf = norm["unit_price"]["confidence"]

        def _looks_numeric(v) -> bool:
            """Return True if v looks like a price/number, not a unit label."""
            if isinstance(v, (int, float)) and v > 0:
                return True
            if isinstance(v, str):
                # Handle Vietnamese number formats:
                # "110.000,00" -> strip dots and comma -> "11000000" -> numeric
                # "C i" -> not numeric
                cleaned = v.replace(".", "").replace(",", "").replace(":", "").strip()
                try:
                    n = int(cleaned)
                    return n > 100  # prices > 100, unit labels are short text
                except (ValueError, TypeError):
                    # Try float (e.g. "1.5")
                    try:
                        n = float(v.replace(",", "."))
                        return n > 100
                    except (ValueError, TypeError):
                        return False
            return False

        #        Phase 15: ROBUST SWAP DETECTION       
        if _looks_numeric(_unit_val):
            # Case A: unit.value is numeric (mislabeled price)
            if not _looks_numeric(_price_val) or _price_val == 0 or _price_conf == 0:
                _parsed_price = _normalize_unit_price_value(_unit_val)
                norm["unit_price"]["value"]      = _parsed_price
                norm["unit_price"]["confidence"] = _unit_conf
            # Always clear unit if it's numeric/price-like
            norm["unit"]["value"]            = ""
            norm["unit"]["confidence"]       = 0.0

        normalized.append(norm)

    # Phase 15: Final unit normalization
    for norm in normalized:
        if "unit" in norm and isinstance(norm["unit"], dict):
            norm["unit"]["value"] = _clean_reconstructed_unit(norm["unit"]["value"])
            
            #        FIX 2: Default "C i" for discrete items                                                 
            if not norm["unit"]["value"]:
                name = (norm.get("name", {}).get("value", "") or "").lower()
                
                # Check expanded patterns against the name to recover missing units
                matched_heuristic = False
                for pattern, normalized_unit in UNIT_PATTERNS.items():
                    if re.search(pattern, name, re.IGNORECASE):
                        norm["unit"]["value"]      = normalized_unit
                        norm["unit"]["confidence"] = 0.5
                        matched_heuristic = True
                        break
                
                if not matched_heuristic:
                    # Only default "C i" for clearly discrete countable items
                    price = _safe_numeric(norm.get("unit_price", {}).get("value", 0))
                    qty   = _safe_numeric(norm.get("quantity", {}).get("value", 0))
                    # Skip default if name suggests non-discrete item
                    non_discrete = any(w in name for w in ["l t","ml","kg","gram","m2","m  ","t   n", "m", "lit"])
                    if price > 0 and qty > 0 and not non_discrete:
                        norm["unit"]["value"]      = "C i"
                        norm["unit"]["confidence"] = 0.3

    
    # Phase 15: NUMERIC NORMALIZATION (like in _reconstruct_items_from_labels Part 3)
    for norm in normalized:
        # Quantity, total, discount: integer normalization
        for f in ["quantity", "total", "discount", "line_tax", "row_total"]:
            if f in norm and isinstance(norm[f], dict):
                val = norm[f].get("value", 0)
                # Inline normalization logic
                if isinstance(val, (int, float)):
                    norm[f]["value"] = int(val)
                elif isinstance(val, str):
                    cleaned = val.strip().replace('.', '').replace(',', '')
                    try:
                        norm[f]["value"] = int(cleaned)
                    except (ValueError, TypeError):
                        norm[f]["value"] = 0
                else:
                    norm[f]["value"] = 0
        # Unit_price: float normalization with Vietnamese format handling
        if "unit_price" in norm and isinstance(norm["unit_price"], dict):
            val = norm["unit_price"].get("value", 0)
            norm["unit_price"]["value"] = _normalize_unit_price_value(val)
    
    return normalized


def _merge_extraction_results(
    header_result: Dict,
    table_result:  Dict,
    footer_result: Dict,
    sw_items:      List[Dict] = None,
) -> Dict:
    """
    Deep-merge results from all three models with conflict detection (BUG 16).

    Priority (highest -> lowest):
      header : seller, buyer, invoice metadata
      table  : items, totals (fills None header fields)
      footer : subtotal, vat_amount, total_amount
    """
    from src.invoice_schema import merge_with_conflict_log
    from src.utils.field_helpers import safe_unwrap
    merged = copy.deepcopy(header_result)
    conflicts = []

    # Fields to check for conflicts across all 3 models
    CONFLICT_FIELDS = [
        ("invoice.number",   "invoice", "number"),
        ("invoice.date",     "invoice", "date"),
        ("seller.tax_code",  "seller",  "tax_code"),
        ("seller.name",      "seller",  "name"),
        ("buyer.tax_code",   "buyer",   "tax_code"),
        ("buyer.name",       "buyer",   "name"),
    ]

    header_conf = header_result.get("confidence", {}).get("fields", {})
    table_conf  = table_result.get("confidence", {}).get("fields", {})
    footer_conf = footer_result.get("confidence", {}).get("fields", {})

    # 1. Compare Header vs Table
    for path, sec, key in CONFLICT_FIELDS:
        val_h, c_h = safe_unwrap((header_result.get(sec, {}) or {}).get(key))
        # If scalar in header, try confidence dict
        if c_h == 0 and path in header_conf: c_h = header_conf[path]
        
        val_t, c_t = safe_unwrap((table_result.get(sec, {}) or {}).get(key))
        if c_t == 0 and path in table_conf: c_t = table_conf[path]

        if val_t and val_h:
            _, _, conflict = merge_with_conflict_log(path, val_h, c_h, val_t, c_t)
            if conflict:
                conflicts.append(conflict)

    # 2. Merge table -> header (non-destructive)
    if "invoice" in table_result:
        merged.setdefault("invoice", {})
        for k, v in table_result["invoice"].items():
            if v and merged["invoice"].get(k) in (None, "", 0):
                merged["invoice"][k] = v

    # 3. Items priority
    _items_source = sw_items if sw_items is not None else table_result.get("items", [])
    _normalize_sw_items(_items_source)
    _math_validate_items(_items_source)
    merged["items"] = _items_source

    if "confidence" in table_result:
        merged.setdefault("confidence", {"fields": {}})
        fields_conf = table_result.get("confidence", {}).get("fields", {})
        if isinstance(merged["confidence"].get("fields"), dict):
            merged["confidence"]["fields"].update(fields_conf)

    # 4. Compare Merged vs Footer
    for path, sec, key in CONFLICT_FIELDS:
        val_m, c_m = safe_unwrap((merged.get(sec, {}) or {}).get(key))
        # Confidence update logic from previous steps
        if c_m == 0 and path in merged.get("confidence", {}).get("fields", {}):
            c_m = merged["confidence"]["fields"][path]

        val_f, c_f = safe_unwrap((footer_result.get(sec, {}) or {}).get(key))
        if c_f == 0 and path in footer_conf: c_f = footer_conf[path]

        if val_f and val_m:
            _, _, conflict = merge_with_conflict_log(path, val_m, c_m, val_f, c_f)
            if conflict:
                conflicts.append(conflict)

    # 5. Merge footer -> result (additive only)
    if "invoice" in footer_result:
        merged.setdefault("invoice", {})
        footer_inv = footer_result.get("invoice", {}) or {}
        for field in ["subtotal", "vat_amount", "total_amount", "vat_rate"]:
            current = merged["invoice"].get(field)
            current_val = current.get("value", 0) if isinstance(current, dict) else current
            footer_val = footer_inv.get(field)
            f_val = footer_val.get("value", 0) if isinstance(footer_val, dict) else footer_val
            if (not current_val or current_val == 0) and f_val and f_val != 0:
                merged["invoice"][field] = footer_val
        
        for k, v in footer_inv.items():
            if k not in ["subtotal", "vat_amount", "total_amount", "vat_rate"]:
                if v and merged["invoice"].get(k) in (None, "", 0):
                    merged["invoice"][k] = v

    if "confidence" in footer_result:
        merged.setdefault("confidence", {"fields": {}})
        f_conf = footer_result.get("confidence", {}).get("fields", {})
        if isinstance(merged["confidence"].get("fields"), dict):
            for k, v in f_conf.items():
                if k not in merged["confidence"]["fields"]:
                    merged["confidence"]["fields"][k] = v

    # Attach conflicts for serialization to pick up
    if conflicts:
        merged["_conflicts"] = conflicts

    return merged




def stage4_postprocess(
    mm:            ModelManager,
    words:         List[str],
    bboxes:        List[List[int]],
    header_labels: List[str],
    header_confs:  List[float],
    table_labels:  List[str],
    table_confs:   List[float],
    footer_labels: List[str],
    footer_confs:  List[float],
    log:           logging.Logger,
    sw_items:      List[Dict] = None,
) -> Dict:
    """
    Post-processing:
      1. BIO repair on all three label sequences
      2. InvoiceExtractionEngine on each sequence
      3. Apply clean_footer_value() to footer currency fields
      4. Three-way merge -> strip_nested_prefixes -> clean_company_fields
    """
    #        Header                                                                                                                                                             
    repaired_header = repair_bio_sequence(header_labels, words=words, bboxes=bboxes)
    n_h = sum(1 for a, b in zip(header_labels, repaired_header) if a != b)
    if n_h:
        log.debug("  BIO repair (header): fixed %d label(s)", n_h)
    header_raw = mm.engine.process({
        "tokens":           words,
        "bboxes":           bboxes,
        "predicted_labels": repaired_header,
        "confidence":       header_confs,
    })

    #        Table                                                                                                                                                                
    repaired_table = repair_bio_sequence(table_labels, words=words, bboxes=bboxes)
    n_t = sum(1 for a, b in zip(table_labels, repaired_table) if a != b)
    if n_t:
        log.debug("  BIO repair (table): fixed %d label(s)", n_t)
    table_raw = mm.engine.process({
        "tokens":           words,
        "bboxes":           bboxes,
        "predicted_labels": repaired_table,
        "confidence":       table_confs,
    })

    #        Footer                                                                                                                                                             
    repaired_footer = repair_bio_sequence(footer_labels, words=words, bboxes=bboxes)
    n_f = sum(1 for a, b in zip(footer_labels, repaired_footer) if a != b)
    if n_f:
        log.debug("  BIO repair (footer): fixed %d label(s)", n_f)
    footer_raw = mm.engine.process({
        "tokens":           words,
        "bboxes":           bboxes,
        "predicted_labels": repaired_footer,
        "confidence":       footer_confs,
    })

    # Apply clean_footer_value to footer currency fields
    # FIX 2: clean_footer_value() is now module-level, called directly
    if "invoice" in footer_raw:
        for k in ("subtotal", "vat_amount", "total_amount"):
            if k in footer_raw["invoice"]:
                footer_raw["invoice"][k] = clean_footer_value(footer_raw["invoice"][k])

    #        Merge + clean                                                                                                                                        
    merged = _merge_extraction_results(header_raw, table_raw, footer_raw,
                                       sw_items=sw_items)
    result = strip_nested_prefixes(merged)
    result = clean_company_fields(result)

    # ### FIX 1     tax_code cleaning
    for party in ("seller", "buyer"):
        if party in result and "tax_code" in result[party]:
            result[party]["tax_code"] = clean_tax_code(result[party]["tax_code"])

    if "items" in result:
        # _tokens already removed; just apply noise filter
        result["items"] = [
            item for item in result["items"]
            if not is_noise_item(item)
        ]

    # ### FIX 3     amounts validation
    if result.get("invoice"):
        result["invoice"] = validate_and_fix_amounts(result["invoice"])
        result["invoice"] = _recover_vat_from_totals(
            result.get("invoice", {}),
            items=result.get("items", [])
        )

    # ### FIX 1     Seller tax code contamination check
    def is_amount_not_taxcode(value: str, result: dict) -> bool:
        """Return True if this 'tax_code' is actually a money amount."""
        if not value:
            return False
        digits = value.replace('.', '').replace(',', '').replace('-', '')
        if not digits.isdigit():
            return False
        numeric = int(digits)
        # Check if this value matches any invoice amount
        inv = result.get("invoice", {})
        for field in ("subtotal", "total_amount", "vat_amount"):
            field_obj = inv.get(field, {})
            field_val = field_obj.get("value", 0) if isinstance(field_obj, dict) else field_obj
            try:
                if abs(int(str(field_val).replace('.','').replace(',','')) - numeric) < 10:
                    return True  # It's a money amount, not a tax code
            except Exception:
                pass
        return False

    # After cleaning tax codes:
    for party in ("seller", "buyer"):
        tc_obj = result.get(party, {}).get("tax_code", {})
        if not tc_obj: continue
        tc_val = tc_obj.get("value", "") if isinstance(tc_obj, dict) else str(tc_obj)
        if is_amount_not_taxcode(tc_val, result):
            # Clear the contaminated tax_code
            if isinstance(tc_obj, dict):
                result[party]["tax_code"]["value"] = ""
                result[party]["tax_code"]["confidence"] = 0
            else:
                result[party]["tax_code"] = ""

    # ### FIX 4     Forced zero VAT check (Revised BUG 1)
    if _should_force_vat_zero(result.get("invoice", {})):
        inv = result.get("invoice", {})
        total_obj = inv.get("total_amount", {})
        total_val = total_obj.get("value", 0) if isinstance(total_obj, dict) else total_obj
        
        # Force VAT to 0
        if isinstance(inv.get("vat_amount"), dict):
            result["invoice"]["vat_amount"]["value"] = 0
            result["invoice"]["vat_amount"]["_corrected"] = True
        else:
            result["invoice"]["vat_amount"] = 0
            
        # Align subtotal = total
        if total_val:
            if isinstance(inv.get("subtotal"), dict):
                result["invoice"]["subtotal"]["value"] = total_val
                result["invoice"]["subtotal"]["_corrected"] = True
            else:
                result["invoice"]["subtotal"] = total_val

    # ### FIX 2     Clean company names from year/garbage prefixes
    def clean_company_name(name: str) -> str:
        if not name:
            return name
        # Remove leading year patterns: "1991:", "2005 -", "(2010)"
        name = re.sub(r'^\(?\d{4}\)?[\s:\-\.]+', '', name).strip()
        # Remove leading punctuation garbage
        name = re.sub(r'^[\s:;\-\.\|]+', '', name).strip()
        # Remove known label prefixes
        prefixes = [
            "V   :", "    N V   :", "SELLER:", "BUYER:",
            "NG     I MUA:", "NG     I B N:", "    N V    B N:",
            "    N V    MUA:", "THE ", "TEN:", "NAME:"
        ]
        name_upper = name.upper()
        for p in prefixes:
            if name_upper.startswith(p):
                name = name[len(p):].strip()
                break
        return name.strip(": ").strip()

    # Apply to seller and buyer names:
    for party in ("seller", "buyer"):
        for field in ("name", "full_name"):
            obj = result.get(party, {}).get(field, {})
            if isinstance(obj, dict) and obj.get("value"):
                obj["value"] = clean_company_name(obj["value"])
            elif isinstance(obj, str) and obj:
                result[party][field] = clean_company_name(obj)

    # === HYBRID REFINEMENT: Single-Source-of-Truth (Text <-> BBox Coupled) ===
    from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner
    try:
        heuristics = HeuristicAnchorRefiner.refine_all(words, bboxes, header_confs or [1.0] * len(words))
    except Exception as exc:
        log.warning("HeuristicAnchorRefiner error: %s", exc)
        heuristics = {}

    ai_bboxes = header_raw.get("entities_bbox", {}) if isinstance(header_raw, dict) else {}
    footer_bboxes = footer_raw.get("entities_bbox", {}) if isinstance(footer_raw, dict) else {}

    def _set_coupled(sec: str, key: str, val: Any, conf: float = 0.96):
        result.setdefault(sec, {})
        if isinstance(result[sec].get(key), dict):
            result[sec][key]["value"] = val
            result[sec][key]["confidence"] = conf
        else:
            result[sec][key] = make_field(val, conf)

    for h_key, inv_key in (("invoice_type", "type"), ("payment_method", "payment_method")):
        if heuristics.get(h_key):
            _set_coupled("invoice", inv_key, heuristics[h_key], 0.96)

    # 1. Seller Name: Single-Source-of-Truth
    if heuristics.get("seller_name"):
        _set_coupled("seller", "name", heuristics["seller_name"], 0.96)
        vendor_name_bbox = heuristics.get("seller_name_bbox")
    else:
        vendor_name_bbox = ai_bboxes.get("vendor_name")

    # 2. Seller Tax ID: Single-Source-of-Truth
    if heuristics.get("seller_tax_id"):
        _set_coupled("seller", "tax_code", heuristics["seller_tax_id"], 0.98)
        vendor_tax_bbox = heuristics.get("seller_tax_id_bbox")
    elif heuristics.get("buyer_tax_id") and extract_field_value(result.get("seller", {}).get("tax_code")) == heuristics["buyer_tax_id"]:
        # An identified buyer code cannot stand in for missing seller evidence.
        _set_coupled("seller", "tax_code", "", 0.0)
        vendor_tax_bbox = None
    else:
        vendor_tax_bbox = ai_bboxes.get("vendor_tax_id")

    # 3. Buyer Name & Tax ID: Single-Source-of-Truth
    if heuristics.get("buyer_name"):
        _set_coupled("buyer", "name", heuristics["buyer_name"], 0.95)
        buyer_name_bbox = heuristics.get("buyer_name_bbox")
    else:
        buyer_name_bbox = ai_bboxes.get("buyer_name")

    if heuristics.get("buyer_tax_id"):
        _set_coupled("buyer", "tax_code", heuristics["buyer_tax_id"], 0.97)
        buyer_tax_bbox = heuristics.get("buyer_tax_id_bbox")
    else:
        buyer_tax_bbox = ai_bboxes.get("buyer_tax_id")

    # 4. Invoice Number & Date: Single-Source-of-Truth
    if heuristics.get("invoice_number"):
        _set_coupled("invoice", "number", heuristics.get("invoice_number_raw") or heuristics["invoice_number"], 0.97)
        inv_num_bbox = heuristics.get("invoice_number_bbox")
    else:
        inv_num_bbox = ai_bboxes.get("invoice_number")

    if heuristics.get("invoice_date"):
        _set_coupled("invoice", "date", heuristics["invoice_date"], 0.97)
        inv_date_bbox = heuristics.get("invoice_date_bbox")
    else:
        inv_date_bbox = ai_bboxes.get("invoice_date")

    # 5. Footer Financial Summary: Single-Source-of-Truth
    for h_key, inv_key in [("subtotal", "subtotal"), ("vat_amount", "vat_amount"), ("vat_rate", "vat_rate")]:
        if heuristics.get(h_key) is not None:
            _set_coupled("invoice", inv_key, heuristics[h_key], 0.96)

    cur_total = result.get("invoice", {}).get("total_amount", 0)
    cur_total_val = cur_total.get("value", 0) if isinstance(cur_total, dict) else (cur_total or 0)
    try:
        cur_total_num = float(str(cur_total_val).replace(".", "").replace(",", ""))
    except Exception:
        cur_total_num = 0.0

    if heuristics.get("total_amount"):
        _set_coupled("invoice", "total_amount", heuristics["total_amount"], 0.97)
        total_bbox = heuristics.get("total_amount_bbox")
    elif cur_total_num > 0:
        total_bbox = footer_bboxes.get("total_amount") or ai_bboxes.get("total_amount")
    else:
        total_bbox = None

    # 6. Hybrid Column-Aware Table Reconciliation (ColumnTableExtractor vs AI)
    try:
        from src.rules.column_table_extractor import ColumnTableExtractor
        col_items = ColumnTableExtractor.extract_items(
            words, bboxes, table_confs or [1.0] * len(words),
            y_table_top=heuristics.get("y_table_top"),
            y_table_bottom=heuristics.get("y_table_bottom"),
        )
    except Exception as exc:
        log.warning("ColumnTableExtractor error: %s", exc)
        col_items = []

    ai_items = result.get("items", []) or []
    header_sub_raw = extract_field_value(result.get("invoice", {}).get("subtotal"))
    if header_sub_raw is None or str(header_sub_raw).strip() == "":
        header_sub_num: Optional[float] = None
    else:
        parsed_sub = _safe_cast_to_numeric(header_sub_raw, None)
        header_sub_num = float(parsed_sub) if parsed_sub is not None else None
    result["items"] = _select_best_table_items(col_items, ai_items, header_subtotal=header_sub_num)

    # Preserve one bbox entry per winning row (None placeholder when missing).
    # Never borrow another losing candidate's bbox array.
    item_bboxes = [
        (it.get("bbox") if isinstance(it, dict) and it.get("bbox") and any(it["bbox"]) else None)
        for it in (result.get("items", []) or [])
    ]

    result["entities_bbox"] = {
        "invoice_type": heuristics.get("invoice_type_bbox"),
        "payment_method": heuristics.get("payment_method_bbox"),
        "vendor_name": vendor_name_bbox,
        "vendor_tax_id": vendor_tax_bbox,
        "buyer_name": buyer_name_bbox,
        "buyer_tax_id": buyer_tax_bbox,
        "invoice_number": inv_num_bbox,
        "invoice_date": inv_date_bbox,
        "subtotal": heuristics.get("subtotal_bbox") or footer_bboxes.get("subtotal"),
        "vat_rate": heuristics.get("vat_rate_bbox") or footer_bboxes.get("vat_rate"),
        "vat_amount": heuristics.get("vat_amount_bbox") or footer_bboxes.get("vat_amount"),
        "total_amount": total_bbox,
        "items": item_bboxes,
    }

    # ### FIX 1B     Subtotal picks up tax_code digits check
    def _subtotal_is_taxcode(result: dict) -> bool:
        """Check if subtotal value suspiciously matches a tax code."""
        inv = result.get("invoice", {})
        sub_obj = inv.get("subtotal", {})
        sub_val = str(sub_obj.get("value", "") if isinstance(sub_obj, dict) else sub_obj)
        sub_digits = re.sub(r'\D', '', sub_val)
        
        for party in ("seller", "buyer"):
            tc_obj = result.get(party, {}).get("tax_code", {})
            tc_val = str(tc_obj.get("value", "") if isinstance(tc_obj, dict) else tc_obj)
            tc_digits = re.sub(r'\D', '', tc_val)
            if tc_digits and tc_digits in sub_digits:
                return True
        return False

    if _subtotal_is_taxcode(result):
        total_obj = result.get("invoice", {}).get("total_amount", {})
        total_val = total_obj.get("value", 0) if isinstance(total_obj, dict) else total_obj
        if isinstance(result["invoice"].get("subtotal"), dict):
            result["invoice"]["subtotal"]["value"] = total_val
            result["invoice"]["subtotal"]["_corrected"] = True
        else:
            result["invoice"]["subtotal"] = total_val

    log.debug(
        "  Stage4 done     header_non_O=%d  table_non_O=%d  footer_non_O=%d",
        sum(1 for l in repaired_header if l != "O"),
        sum(1 for l in repaired_table  if l != "O"),
        sum(1 for l in repaired_footer if l != "O"),
    )
    
    return result


#                                                                                                                                                                                                       
# STAGE 5     Output Formatting + Field Validators
#                                                                                                                                                                                                       
def _normalize_date(value: Any) -> Optional[str]:
    """Normalize date string -> ISO 8601 (YYYY-MM-DD)."""
    if not value:
        return None
    s = str(value).strip()
    if not s:
        return None

    vi_pattern = re.compile(
        r"""(?:ng[a ]y\s+)?
            (\d{1,2})\s+
            th[a ]ng\s+
            (\d{1,2})\s+
            n[a  ]m\s+
            (\d{4})
        """,
        re.IGNORECASE | re.VERBOSE,
    )
    m = vi_pattern.search(s)
    if m:
        try:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            return datetime(y, mo, d).strftime("%Y-%m-%d")
        except ValueError:
            pass

    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue

    return s


def _normalize_amount(value: Any) -> Optional[float]:
    """Parse Vietnamese number format. "5.000.000" -> 5000000.0"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    s = re.sub(r"[^\d.,-]", "", s)
    s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _normalize_tax_code(value: Any) -> Optional[str]:
    if not value:
        return None
    # FIX: handle confidence-field dict     extract inner value only
    if isinstance(value, dict) and "value" in value:
        inner = value.get("value", "")
        return str(inner).strip() if inner else None
    s = str(value).strip()
    return s if s else None

def _normalize_vat_rate(value: Any) -> Optional[str]:
    # A confidence wrapper is not rate text: parsing its repr can turn KCT or
    # missing data into the numeric confidence (for example, 0.96).
    value = extract_field_value(value)
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    # Reject formula-like or compound arithmetic expressions (e.g. "=SUM(1,2)", "+1+1", "@cmd")
    if s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return None
    import math as _math
    _kct_tokens = ("KCT", "KHÔNG CHỊU THUẾ", "KHONG CHIU THUE", "K.C.T")
    _num_pct_re = re.compile(r"(\d+(?:[.,]\d+)?)\s*(%?)")
    if s.upper() in _kct_tokens:
        return "KCT"
    # Recognize single decimal-comma or single numeric rate (at most ONE trailing '%')
    m_single = _num_pct_re.fullmatch(s)
    if m_single:
        num_str = m_single.group(1).replace(",", ".")
        has_pct = bool(m_single.group(2))
        try:
            num = float(num_str)
        except ValueError:
            return None
        if not _math.isfinite(num) or num < 0 or num > 100:
            return None
        if num == int(num):
            return str(int(num))
        # Preserve explicit '%' on sub-1% decimal rates (e.g. "0,5%", "0.5%") so downstream never inflates 100x
        if has_pct and 0 < num < 1.0:
            return f"{num:g}%"
        return f"{num:g}" if "," in m_single.group(1) else str(num)
    # Preserve multi-rate strings (e.g. "10%,KCT", "10%,0%", "0%,8%", "10%,8%", "8,5%,10%")
    # Split only on rate separators (after '%', before/after letters), NOT inside decimal-comma tokens like "8,5%".
    # Keep empty parts so malformed inputs like "10%,,8%" or "10%," are strictly rejected.
    if "," in s:
        raw_parts = [p.strip() for p in re.split(r"(?<=%)\s*,\s*|\s*,\s*(?=[A-Za-zÀ-ỹ])|(?<=[A-Za-zÀ-ỹ])\s*,\s*", s)]
        if len(raw_parts) < 2 or any(not p for p in raw_parts):
            return None
        norm_parts = []
        for p in raw_parts:
            up = p.upper()
            if up in _kct_tokens:
                norm_parts.append("KCT")
                continue
            m_part = _num_pct_re.fullmatch(p)
            if not m_part:
                return None
            try:
                n = float(m_part.group(1).replace(",", "."))
            except ValueError:
                return None
            if not _math.isfinite(n) or n < 0 or n > 100:
                return None
            norm_parts.append(f"{int(n)}%" if n == int(n) else f"{n:g}%")
        return ",".join(norm_parts)
    return None


def stage5_format(serialized: Dict, filename: str, elapsed_ms: float, validation: Optional[Dict] = None) -> Dict:
    """Format, normalize, and enrich the final extraction output."""
    result = copy.deepcopy(serialized)

    if "invoice" in result and isinstance(result["invoice"], dict):
        _date_field = result["invoice"].get("date")
        _date_conf  = _date_field.get("confidence", 0.95) \
                    if isinstance(_date_field, dict) else 0.95
        _date_norm  = _normalize_date(_date_field)
        result["invoice"]["date"] = make_field(_date_norm, _date_conf) \
                                if _date_norm else make_field(None, None)
    if "invoice" in result and isinstance(result["invoice"], dict):
        for amount_field in ("total_amount", "vat_amount", "subtotal"):
            if amount_field in result["invoice"]:
                field_obj = result["invoice"][amount_field]
                # Extract value from dict format if needed
                if isinstance(field_obj, dict):
                    raw_val = field_obj.get("value", 0)
                    normalized = _normalize_amount(raw_val)
                    if normalized is not None:
                        field_obj["value"] = format_vnd(normalized)
                else:
                    normalized = _normalize_amount(field_obj)
                    if normalized is not None:
                        result["invoice"][amount_field] = normalized

    if "invoice" in result and isinstance(result["invoice"], dict):
        if "vat_rate" in result["invoice"]:
            result["invoice"]["vat_rate"] = _normalize_vat_rate(
                result["invoice"].get("vat_rate")
            )

    for item in result.get("items", []):
        if not isinstance(item, dict):
            continue
        for item_field in ("quantity", "unit_price", "discount", "line_tax", "total", "row_total"):
            if item_field in item:
                field_obj = item[item_field]
                # Extract value from dict format if needed
                if isinstance(field_obj, dict):
                    raw_val = field_obj.get("value", 0)
                    normalized = _normalize_amount(raw_val)
                    if normalized is not None:
                        # Update only the "value" field, preserve confidence
                        field_obj["value"] = normalized
                else:
                    # Raw value, normalize directly
                    normalized = _normalize_amount(field_obj)
                    if normalized is not None:
                        item[item_field] = normalized
        if "vat_rate" in item:
            _raw_vr_val = extract_field_value(item.get("vat_rate"))
            _norm_vr_val = _normalize_vat_rate(item.get("vat_rate"))
            if _raw_vr_val is not None and str(_raw_vr_val).strip() != "" and _norm_vr_val is None:
                item["_vat_rate_invalid"] = True
            item["vat_rate"] = _norm_vr_val

    for party in ("seller", "buyer"):
        if party in result and isinstance(result[party], dict):
            _tc_field = result[party].get("tax_code")
            _tc_conf  = _tc_field.get("confidence", 0.95) \
                        if isinstance(_tc_field, dict) else 0.95
            _tc_norm  = _normalize_tax_code(_tc_field)
            result[party]["tax_code"] = make_field(_tc_norm, _tc_conf) \
                                        if _tc_norm else make_field(None, None)

    final = result

    final["_validation"] = validation or {}

    # Bug 3: Derive status from _validation before returning
    if not final.get("status"):
        _v = final.get("_validation", {})
        _errors   = _v.get("errors",   [])
        _warnings = _v.get("warnings", [])
        if _errors:
            final["status"] = "partial"
        elif _warnings:
            final["status"] = "partial"
        else:
            final["status"] = "ok"

    # Final step: flatten all fields for UI/JSON output (Fix confidence leak)
    # 1. Extract confidences before they are lost (Prompt #3)
    _fconf = {}
    for sec in ["invoice", "seller", "buyer"]:
        if sec in final and isinstance(final[sec], dict):
            _fconf[sec] = {k: v.get("confidence", 1.0) if isinstance(v, dict) else 1.0 
                           for k, v in final[sec].items()}
    final["_field_confidences"] = _fconf

    # 2. Generate warnings based on Rule 4 mapping (Prompt #3 & UI Fix)
    name_map = {
        "invoice_date":    "Ngày phát hành", "invoice_type":    "Loại hóa đơn",
        "seller_name":     "Tên người bán",  "seller_tax_code": "MST người bán",
        "buyer_name":      "Tên người mua",  "buyer_tax_code":  "MST người mua",
        "total_amount":    "Tổng thanh toán", "tax_amount":      "Thuế VAT",
        "net_amount":      "Tiền hàng",      "invoice_number":  "Số hóa đơn",
        "invoice_series":  "Ký hiệu",
    }
    mapping = [
        ("invoice", "date",         "invoice_date"),
        ("invoice", "type",         "invoice_type"),
        ("seller",  "name",         "seller_name"),
        ("seller",  "tax_code",     "seller_tax_code"),
        ("buyer",   "name",         "buyer_name"),
        ("buyer",   "tax_code",     "buyer_tax_code"),
        ("invoice", "total_amount", "total_amount"),
        ("invoice", "vat_amount",   "tax_amount"),
        ("invoice", "subtotal",     "net_amount"),
        ("invoice", "number",       "invoice_number"),
        ("invoice", "series",       "invoice_series"),
    ]
    _field_warnings = {}
    _low_conf_count = 0
    for section, int_key, ui_key in mapping:
        conf = _fconf.get(section, {}).get(int_key, 1.0)
        if conf < 0.85:
            _low_conf_count += 1
            _field_warnings[ui_key] = name_map[ui_key]
    final["_field_warnings"] = _field_warnings
    final["_low_conf_count"] = _low_conf_count

    # 3. Flatten fields
    for section in ["invoice", "seller", "buyer"]:
        if section in final and isinstance(final[section], dict):
            final[section] = {k: extract_field_value(v) for k, v in final[section].items()}
    if "items" in final and isinstance(final["items"], list):
        final["items"] = [
            {k: v if k == "bbox" else extract_field_value(v) for k, v in it.items()} if isinstance(it, dict) else it
            for it in final["items"]
        ]

    return final


def _merge_fragmented_items(items: list) -> list:
    """
    BUG 3: Merge rows that were split by accidental newlines/bad OCR alignment.
    Rules:
    - Group consecutive rows where quantity is 0 or confidence < 0 into the nearest
      sibling row that has valid quantity and unit_price.
    - Merge name strings.
    - Recompute subtotal.
    """
    if not items:
        return []
    
    merged = []
    curr = None
    
    for item in items:
        qty_obj = item.get("quantity", {}) if isinstance(item.get("quantity"), dict) else {"value": item.get("quantity", 0), "confidence": 0}
        price_obj = item.get("unit_price", {}) if isinstance(item.get("unit_price"), dict) else {"value": item.get("unit_price", 0), "confidence": 0}
        tot_obj = item.get("total", {}) if isinstance(item.get("total"), dict) else {"value": item.get("total"), "confidence": 0}
        tax_obj = item.get("line_tax", {}) if isinstance(item.get("line_tax"), dict) else {"value": item.get("line_tax", 0), "confidence": 0}
        qty_val = qty_obj.get("value", 0) or 0
        qty_conf = qty_obj.get("confidence", 0)
        has_fin_evidence = any(
            (v is not None and v != 0)
            for v in (tot_obj.get("value"), price_obj.get("value"), tax_obj.get("value"))
        )

        # A zero-quantity row with financial evidence (e.g. negative adjustment) is NOT a description fragment.
        is_fragment = ((qty_val == 0 and not has_fin_evidence) or qty_conf < 0)

        if not is_fragment:
            # This is a base row
            if curr:
                merged.append(curr)
            curr = item
        else:
            # This is a fragment row, merge into current base row if exists
            if curr:
                # Merge names
                curr_name = curr.get("name", {}).get("value", "") if isinstance(curr.get("name"), dict) else str(curr.get("name", ""))
                frag_name = item.get("name", {}).get("value", "") if isinstance(item.get("name"), dict) else str(item.get("name", ""))
                if frag_name:
                    if isinstance(curr.get("name"), dict):
                        curr["name"]["value"] = (curr_name + " " + frag_name).strip()
                    else:
                        curr["name"] = {"value": (curr_name + " " + frag_name).strip(), "confidence": 0.9}
                if item.get("bbox"):
                    b1, b2 = curr.get("bbox"), item.get("bbox")
                    if b1 and len(b1) >= 4 and len(b2) >= 4:
                        curr["bbox"] = [min(b1[0], b2[0]), min(b1[1], b2[1]), max(b1[2], b2[2]), max(b1[3], b2[3])]
                    elif len(b2) >= 4:
                        curr["bbox"] = list(b2[:4])

                # Merge total only if current total is missing/0 (never crash on missing 'total' key)
                curr_tot_val = curr.get("total", {}).get("value", 0) if isinstance(curr.get("total"), dict) else curr.get("total")
                if not curr_tot_val:
                    frag_tot_val = item.get("total", {}).get("value", 0) if isinstance(item.get("total"), dict) else (item.get("total") or 0)
                    if frag_tot_val:
                        curr.setdefault("total", {})["value"] = frag_tot_val
            else:
                # No base row yet, keep as is for now
                merged.append(item)

    if curr:
        merged.append(curr)

    # Preserve observed line totals (including explicit 0, discounts, and signed adjustments).
    # Only backfill when total is genuinely MISSING (None / empty), never overwriting explicit 0.
    for item in merged:
        q = (item.get("quantity", {}) if isinstance(item.get("quantity"), dict) else {"value": item.get("quantity")}).get("value")
        p = (item.get("unit_price", {}) if isinstance(item.get("unit_price"), dict) else {"value": item.get("unit_price")}).get("value")
        disc = (item.get("discount", {}) if isinstance(item.get("discount"), dict) else {"value": item.get("discount")}).get("value") or 0
        raw_tot_field = item.get("total")
        obs_total = raw_tot_field.get("value") if isinstance(raw_tot_field, dict) else raw_tot_field
        is_missing_total = obs_total is None or obs_total == ""
        if is_missing_total and q is not None and p is not None and q != 0 and p != 0:
            disc_adj = -float(disc) if float(disc) > 0 else float(disc)
            if float(q) > 0:
                calc = round(float(q) * float(p) + disc_adj, 2)
            else:
                calc = round(float(q) * float(p), 2)
            if isinstance(raw_tot_field, dict):
                raw_tot_field["value"] = calc
            else:
                item["total"] = {"value": calc, "confidence": 0.0}

    return merged


def _select_best_table_items(
    col_items: List[Dict[str, Any]],
    ai_items: List[Dict[str, Any]],
    header_subtotal: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    Choose between ColumnTableExtractor and AI line-item candidates using
    financial integrity and consistency (including zero and signed subtotals)
    instead of raw row count.
    """
    if not col_items:
        return ai_items or []
    if not ai_items:
        return col_items

    def _num(item: Dict[str, Any], key: str) -> float:
        raw = item.get(key)
        if isinstance(raw, dict):
            raw = raw.get("value", 0)
        try:
            return float(raw or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _score(items: List[Dict[str, Any]]) -> Tuple[int, float, int, int]:
        has_conflict = 0
        impossible_amount = 0
        valid_rows = 0
        arith_ok = 0
        sum_total = 0.0
        for it in items:
            if not isinstance(it, dict):
                continue
            if it.get("numeric_conflict"):
                has_conflict += 1
            name_val = str(extract_field_value(it.get("name")) or "").strip()
            qty = _num(it, "quantity")
            price = _num(it, "unit_price")
            disc = _num(it, "discount")
            tot = _num(it, "total")
            if header_subtotal is not None and header_subtotal > 0 and tot > 10.0 * header_subtotal:
                impossible_amount += 1
            if name_val and (tot != 0 or (qty != 0 and price != 0) or header_subtotal == 0):
                valid_rows += 1
            if qty != 0 and price != 0:
                disc_adj = -disc if disc > 0 else disc
                expected = qty * price + disc_adj if qty > 0 else qty * price
                tol = max(1.0, 0.01 * abs(tot))
                if abs(expected - tot) <= tol:
                    arith_ok += 1
            sum_total += tot

        hard_penalty = -(has_conflict + impossible_amount)
        subtotal_match = 0.0
        if header_subtotal is not None:
            diff = abs(sum_total - header_subtotal)
            denom = max(abs(header_subtotal), 1.0)
            tol = max(1.0, 0.01 * abs(header_subtotal))
            subtotal_match = 1.0 if diff <= tol else -min(diff / denom, 100.0)
        return (hard_penalty, subtotal_match, arith_ok, valid_rows)

    return col_items if _score(col_items) >= _score(ai_items) else ai_items


#                                                                                                                                                                                                       
# Pipeline Orchestrator
#                                                                                                                                                                                                       
def run_full_pipeline(
    image_bytes: bytes,
    filename:    str,
    log:         logging.Logger,
    met:         Metrics,
    enable_cloud_ai: bool = False,
) -> Dict:
    """Orchestrate all 5 pipeline stages for a single invoice or enterprise document."""
    t_start  = time.monotonic()
    uid      = uuid.uuid4().hex[:10]
    temp_dir = Config.TEMP_DIR / uid
    temp_dir.mkdir(parents=True, exist_ok=True)

    mm = ModelManager.get()
    if met is None:
        class _DummyMetrics:
            def record_stage(self, *a, **kw): pass
            def record_error(self, *a, **kw): pass
        met = _DummyMetrics()

    try:
        t   = time.monotonic()
        ext = stage0_validate(filename, image_bytes)
        met.record_stage("0_validate", (time.monotonic() - t) * 1000)
        log.info("Stage 0   ... validate  ext=%s  size=%dB", ext, len(image_bytes))

        t = time.monotonic()
        pages, _ = stage1_preprocess(image_bytes, ext, temp_dir, uid, log)
        met.record_stage("1_preprocess", (time.monotonic() - t) * 1000)
        log.info("Stage 1   ... preprocess  pages=%d", len(pages))

        if not pages:
            log.warning("Stage 1: No renderable pages in document %s, synthesizing fallback canvas", filename)
            blank = np.ones((1000, 800, 3), dtype=np.uint8) * 255
            pages = [(blank, 800, 1000)]

        img_bgr, w, h = pages[0]

        #        Stage 3+4 (OPT-IN): Cloud AI Escalation (Default OFF per local-first architecture)
        raw_result = None
        
        if GEMINI_ENABLED and enable_cloud_ai:
            try:
                log.info("Attempting extraction with Gemini Flash...")
                import cv2 as _cv2
                _encode_success, _jpeg_buf = _cv2.imencode(
                    ".jpg", img_bgr,
                    [_cv2.IMWRITE_JPEG_QUALITY, 92]
                )
                if not _encode_success:
                    raise RuntimeError("Failed to encode img_bgr to JPEG for Gemini")
                
                _gemini_bytes = _jpeg_buf.tobytes()
                
                # Internal retry logic for Gemini transient errors (429, etc)
                MAX_RETRIES = 2
                RETRY_DELAYS = [5, 15]
                for attempt in range(MAX_RETRIES + 1):
                    try:
                        raw_result = GEMINI_EXTRACTOR.extract(
                            image_bytes=_gemini_bytes,
                            ocr_words=None, # Defer OCR context     strictly multimodal
                            mime_type="image/jpeg",
                        )
                        if raw_result:
                            log.info("Stage 3+4   ... Gemini done  items=%d", len(raw_result.get("items", [])))
                            break
                    except Exception as gemini_err:
                        err_str = str(gemini_err)
                        is_rate_limit = "429" in err_str or "RESOURCE_EXHAUSTED" in err_str
                        if is_rate_limit and attempt < MAX_RETRIES:
                            delay = RETRY_DELAYS[attempt]
                            log.warning("[Gemini] Rate limit (attempt %d)     retrying in %ds", attempt + 1, delay)
                            time.sleep(delay)
                            continue
                        raise
                
            except Exception as e:
                log.warning(f"       Gemini extraction failed ({e}). Falling back to local LayoutLMv3 models...")
                raw_result = None

        # --- Local Model Extraction Logic (Fallback / Default) ---
        preprocessed_page = None
        _map_bbox_to_original = None
        _preprocess_invoice_image = None
        is_digital_pdf = False
        if raw_result is None:
            log.info("Executing local %s pipeline (Stage 2, 3, 4)...", "OCR/rules" if _ocr_rules_backend_enabled() else "LayoutLMv3")
            from src.pipeline.pdf_fastpath import extract_digital_pdf_pages, deskew_image_bgr
            digital_pages = extract_digital_pdf_pages(image_bytes) if ext == ".pdf" else []
            is_digital_pdf = bool(digital_pages)

            with inference_lock:
                safe_img_bgr = img_bgr.copy()
                #        Stage 2: Digital PDF Fast-Path OR Geometry-Tracked Preprocessing + PaddleOCR/VietOCR
                t = time.monotonic()
                if digital_pages:
                    words, bboxes = digital_pages[0]
                    log.info("Stage 2   ... [DIGITAL PDF FAST-PATH] page=1/%d words=%d (skipped OCR)", len(digital_pages), len(words))
                else:
                    try:
                        from inference.image_preprocessor import (
                            preprocess_invoice_image as _preprocess_invoice_image,
                            map_bbox_to_original as _map_bbox_to_original,
                        )
                        preprocessed_page = _preprocess_invoice_image(safe_img_bgr, page_index=0)
                        safe_img_bgr = preprocessed_page.image_bgr
                        ocr_w, ocr_h = preprocessed_page.processed_width, preprocessed_page.processed_height
                    except Exception as _prep_err:
                        log.warning("Stage 2   ... preprocess_invoice_image fallback to legacy deskew: %s", _prep_err)
                        preprocessed_page = None
                        safe_img_bgr = deskew_image_bgr(safe_img_bgr)
                        ocr_w, ocr_h = w, h
                    _, words, bboxes = stage2_ocr(mm, safe_img_bgr, ocr_w, ocr_h, temp_dir, uid, log)
                met.record_stage("2_ocr", (time.monotonic() - t) * 1000)
                log.info("Stage 2   ... ocr  words=%d", len(words))

                #        Stage 3: Enterprise Document Routing OR LayoutLMv3 Inference
                t = time.monotonic()
                from src.extractors.enterprise_doc_extractor import EnterpriseDocExtractor
                first_page_text = " ".join(words)
                ent_cat = EnterpriseDocExtractor.detect_category(first_page_text, filename)
                if ent_cat:
                    all_words = list(words)
                    all_bboxes = list(bboxes)
                    if digital_pages and len(digital_pages) > 1:
                        for p_words, p_bboxes in digital_pages[1:]:
                            all_words.extend(p_words)
                            all_bboxes.extend(p_bboxes)
                    elif not digital_pages and len(pages) > 1:
                        for p_idx, (p_img, p_w, p_h) in enumerate(pages[1:], start=2):
                            p_deskewed = deskew_image_bgr(p_img.copy())
                            _, p_words, p_bboxes = stage2_ocr(mm, p_deskewed, p_w, p_h, temp_dir, f"{uid}_p{p_idx}", log)
                            all_words.extend(p_words)
                            all_bboxes.extend(p_bboxes)
                    ent_flat = EnterpriseDocExtractor().extract(
                        " ".join(all_words),
                        words=all_words,
                        bboxes=all_bboxes,
                        filename=filename,
                        category=ent_cat,
                    )
                    raw_result = {
                        "doc_category": ent_cat,
                        "extraction_engine": "enterprise_doc_extractor",
                        "invoice": {
                            "type": ent_flat.get("invoice_type", "HOP_DONG_BAO_GIA"),
                            "invoice_number": make_field(ent_flat.get("invoice_number", ""), 0.93),
                            "date": make_field(ent_flat.get("invoice_date", ""), 0.93),
                            "subtotal": make_field(ent_flat.get("net_amount", 0.0), 0.92),
                            "vat_amount": make_field(ent_flat.get("vat_amount", 0.0), 0.92),
                            "total_amount": make_field(ent_flat.get("total_amount", 0.0), 0.94),
                        },
                        "seller": {
                            "name": make_field(ent_flat.get("vendor_name", ""), 0.92),
                            "tax_code": make_field(ent_flat.get("vendor_tax_id", ""), 0.92),
                        },
                        "buyer": {
                            "name": make_field(ent_flat.get("buyer_name", ""), 0.90),
                            "tax_code": make_field(ent_flat.get("buyer_tax_id", ""), 0.90),
                        },
                        "items": ent_flat.get("line_items") or [],
                        "entities_bbox": ent_flat.get("entities_bbox") or {},
                    }
                    met.record_stage("3_inference", (time.monotonic() - t) * 1000)
                    log.info("Stage 3+4 ... EnterpriseDocExtractor category=%s items=%d", ent_cat, len(raw_result.get("items", [])))
                else:
                    (header_labels, header_confs,
                     table_labels,  table_confs,
                     footer_labels, footer_confs,
                     sw_items) = stage3_inference(mm, safe_img_bgr, words, bboxes, log)
                    met.record_stage("3_inference", (time.monotonic() - t) * 1000)
                    
                    log.debug(
                        "  Stage 3   ... inference  header_non_O=%d  table_non_O=%d  footer_non_O=%d",
                        sum(1 for l in header_labels if l != "O"),
                        sum(1 for l in table_labels  if l != "O"),
                        sum(1 for l in footer_labels if l != "O"),
                    )

                    #        Stage 4: Post-processing                                                                                              
                    t = time.monotonic()
                    raw_result = stage4_postprocess(
                        mm, words, bboxes,
                        header_labels, header_confs,
                        table_labels,  table_confs,
                        footer_labels, footer_confs,
                        log,
                        sw_items=sw_items,
                    )
                    if _ocr_rules_backend_enabled():
                        raw_result["extraction_engine"] = "ocr_rules"
                    # Multi-page PDF continuation: append items from pages 2..N & update footer from last page
                    # Preserve page identity via multipage locators for BOTH digital and scanned PDFs
                    # (never apply OCR inverse geometry mapping to digital PDF coordinates).
                    if digital_pages and len(digital_pages) > 1 and isinstance(raw_result, dict):
                        from src.rules.column_table_extractor import ColumnTableExtractor
                        from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner
                        for p_idx, (p_words, p_bboxes) in enumerate(digital_pages[1:], start=2):
                            p_items = ColumnTableExtractor.extract_items(p_words, p_bboxes)
                            if p_items:
                                for _pit in p_items:
                                    if isinstance(_pit, dict) and isinstance(_pit.get("bbox"), (list, tuple)) and len(_pit["bbox"]) == 4:
                                        _pit["bbox"] = {
                                            "kind": "bbox",
                                            "page": p_idx,
                                            "bbox_0_1000": list(_pit["bbox"]),
                                        }
                                        _pit["_bbox_mapped"] = True
                                raw_result.setdefault("items", []).extend(p_items)
                                raw_result.setdefault("entities_bbox", {}).setdefault("items", []).extend(
                                    [it.get("bbox") for it in p_items if it.get("bbox")]
                                )
                            if p_idx == len(digital_pages):
                                p_heur = HeuristicAnchorRefiner.refine_all(p_words, p_bboxes)
                                for hk in ("subtotal", "vat_amount", "vat_rate", "total_amount"):
                                    if p_heur.get(hk) is not None:
                                        raw_result.setdefault("invoice", {})[hk] = make_field(p_heur[hk], 0.96)
                                for hk_b, eb_k in [
                                    ("subtotal_bbox", "subtotal"),
                                    ("vat_rate_bbox", "vat_rate"),
                                    ("vat_amount_bbox", "vat_amount"),
                                    ("total_amount_bbox", "total_amount"),
                                ]:
                                    if p_heur.get(hk_b):
                                        raw_result.setdefault("entities_bbox", {})[eb_k] = {
                                            "kind": "bbox",
                                            "page": p_idx,
                                            "bbox_0_1000": list(p_heur[hk_b]),
                                        }
                    elif not digital_pages and len(pages) > 1 and isinstance(raw_result, dict):
                        from src.rules.column_table_extractor import ColumnTableExtractor
                        from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner
                        for p_idx, (p_img, p_w, p_h) in enumerate(pages[1:], start=2):
                            p_prep = None
                            if _preprocess_invoice_image is not None:
                                try:
                                    p_prep = _preprocess_invoice_image(p_img.copy(), page_index=p_idx - 1)
                                    p_proc_img, p_ocr_w, p_ocr_h = p_prep.image_bgr, p_prep.processed_width, p_prep.processed_height
                                except Exception:
                                    p_prep = None
                                    p_proc_img, p_ocr_w, p_ocr_h = deskew_image_bgr(p_img.copy()), p_w, p_h
                            else:
                                p_proc_img, p_ocr_w, p_ocr_h = deskew_image_bgr(p_img.copy()), p_w, p_h
                            _, p_words, p_bboxes = stage2_ocr(mm, p_proc_img, p_ocr_w, p_ocr_h, temp_dir, f"{uid}_p{p_idx}", log)
                            p_items = ColumnTableExtractor.extract_items(p_words, p_bboxes)
                            if p_items:
                                for _pit in p_items:
                                    if isinstance(_pit, dict) and _pit.get("bbox"):
                                        _raw_pb = _pit.get("bbox")
                                        if p_prep is not None and _map_bbox_to_original is not None:
                                            _mapped_pb = _map_bbox_to_original(_raw_pb, p_prep)
                                        elif isinstance(_raw_pb, (list, tuple)) and len(_raw_pb) == 4:
                                            _mapped_pb = list(_raw_pb)
                                        else:
                                            _mapped_pb = None
                                        _pit["bbox"] = (
                                            {
                                                "kind": "bbox",
                                                "page": p_idx,
                                                "bbox_0_1000": _mapped_pb,
                                            }
                                            if _mapped_pb
                                            else None
                                        )
                                        _pit["_bbox_mapped"] = True
                                raw_result.setdefault("items", []).extend(p_items)
                                raw_result.setdefault("entities_bbox", {}).setdefault("items", []).extend(
                                    [it.get("bbox") for it in p_items if it.get("bbox")]
                                )
                            if p_idx == len(pages):
                                p_heur = HeuristicAnchorRefiner.refine_all(p_words, p_bboxes)
                                for hk in ("subtotal", "vat_amount", "vat_rate", "total_amount"):
                                    if p_heur.get(hk) is not None:
                                        raw_result.setdefault("invoice", {})[hk] = make_field(p_heur[hk], 0.96)
                                for hk_b, eb_k in [
                                    ("subtotal_bbox", "subtotal"),
                                    ("vat_rate_bbox", "vat_rate"),
                                    ("vat_amount_bbox", "vat_amount"),
                                    ("total_amount_bbox", "total_amount"),
                                ]:
                                    if p_heur.get(hk_b):
                                        _bval = p_heur[hk_b]
                                        if p_prep is not None and _map_bbox_to_original is not None:
                                            _bval = _map_bbox_to_original(_bval, p_prep)
                                        if _bval:
                                            raw_result.setdefault("entities_bbox", {})[eb_k] = {
                                                "kind": "bbox",
                                                "page": p_idx,
                                                "bbox_0_1000": _bval,
                                            }

                    met.record_stage("4_postprocess", (time.monotonic() - t) * 1000)
                    log.info("Stage 4   ... postprocess done")
        #        end stage 3+4                                                                                                                                                          

        # BUG 3: Merge fragmented line items before final serialization
        if raw_result and "items" in raw_result:
            raw_result["items"] = _merge_fragmented_items(raw_result["items"])
            if isinstance(raw_result.get("entities_bbox"), dict):
                raw_result["entities_bbox"]["items"] = [
                    (it.get("bbox") if isinstance(it.get("bbox"), (list, tuple)) and any(it.get("bbox")) else None)
                    for it in raw_result["items"] if isinstance(it, dict)
                ]

        #        Stage 5: Final Serialization & Validation                                                                   
        # Canonical entry point for consistent JSON structure (Bug 3 fixed)

        # 1. Base Serialization (Financial logic + Base Confidence)
        _pre_ser_mapped_flags = [
            bool(it.get("_bbox_mapped"))
            for it in ((raw_result or {}).get("items") or [])
            if isinstance(it, dict)
        ]
        _pre_ser_header_vr = extract_field_value(((raw_result or {}).get("invoice") or {}).get("vat_rate"))
        final = serialize_invoice_result(raw_result)
        if raw_result and raw_result.get("doc_category"):
            final["doc_category"] = raw_result["doc_category"]
            orig_type = (raw_result.get("invoice") or {}).get("type")
            if orig_type and isinstance(final.get("invoice"), dict):
                final["invoice"]["type"] = orig_type
        if raw_result and "entities_bbox" in raw_result:
            final["entities_bbox"] = raw_result["entities_bbox"]
            if (
                not is_digital_pdf
                and preprocessed_page is not None
                and _map_bbox_to_original is not None
                and isinstance(final["entities_bbox"], dict)
            ):
                for _eb_k, _eb_v in list(final["entities_bbox"].items()):
                    if _eb_k == "items":
                        continue
                    if isinstance(_eb_v, (list, tuple)) and len(_eb_v) == 4:
                        final["entities_bbox"][_eb_k] = _map_bbox_to_original(_eb_v, preprocessed_page)
                for _it_idx, _it_obj in enumerate(final.get("items") or []):
                    if not isinstance(_it_obj, dict):
                        continue
                    _already_mapped = (
                        _it_idx < len(_pre_ser_mapped_flags) and _pre_ser_mapped_flags[_it_idx]
                    ) or bool(_it_obj.get("_bbox_mapped"))
                    _it_bbox = _it_obj.get("bbox")
                    if _already_mapped or isinstance(_it_bbox, dict):
                        continue
                    if _it_bbox:
                        _it_obj["bbox"] = _map_bbox_to_original(_it_bbox, preprocessed_page)
            if isinstance(final["entities_bbox"], dict) and isinstance(final.get("items"), list):
                final["entities_bbox"]["items"] = [
                    it.get("bbox") for it in final["items"] if isinstance(it, dict)
                ]
        
        # BUG 2: Attach engine info (local-first default)
        if raw_result and raw_result.get("extraction_engine") in ("enterprise_doc_extractor", "ocr_rules"):
            extraction_engine = raw_result["extraction_engine"]
        elif GEMINI_ENABLED and enable_cloud_ai and raw_result and "gemini" in str(raw_result).lower():
            extraction_engine = "gemini"
        else:
            extraction_engine = "layoutlmv3_local"
        final["extraction_engine"] = extraction_engine
        if extraction_engine == "ocr_rules":
            final["confidence_semantics"] = "heuristic_score_not_calibrated"
        if extraction_engine == "layoutlmv3_local" and enable_cloud_ai and GEMINI_ENABLED:
            final.setdefault("warnings", []).append("Cloud AI không khả dụng; kết quả được xử lý nội bộ trên máy")

        # 2. Business Rule Validation
        validator  = InvoiceValidator(
            vat_tolerance  = Config.VAT_TOLERANCE,
            min_confidence = Config.MIN_CONFIDENCE,
        )
        validation = validator.validate_all(final)

        # BUG 3: Strict Total Validation Pass
        subtotal   = final["invoice"].get("subtotal", {}).get("value", 0)
        vat_amount = final["invoice"].get("vat_amount", {}).get("value", 0)
        total_amt  = final["invoice"].get("total_amount", {}).get("value", 0)
        delta      = abs((subtotal + vat_amount) - total_amt)
        
        if delta > 1.0: # Allow 1.0 for rounding
            err_msg = f"Total sum mismatch: subtotal({subtotal}) + vat_amount({vat_amount}) = {subtotal+vat_amount}, but total_amount={total_amt}"
            validation["errors"].append(err_msg)
            if final.get("status") not in ("error",):
                final["status"] = "needs_review"

        # 3. Merge Orchestrator findings (conflicts from model merging)
        conflicts = (raw_result or {}).get("_conflicts") or []
        for conflict in conflicts:
            validation["warnings"].append(conflict)

        # 4. Attach validation results to schema
        final["_validation"] = validation
        
        # 5. Penalize Document Confidence (Bug 9 & 20)
        # Re-compute based on base confidence AND validation hits
        final["document_confidence"] = compute_document_confidence(final)

        # --- B1 & B2 Enterprise Validation Extensions ---
        seller_mst = None
        if "seller" in final and isinstance(final["seller"], dict):
            mst_field = final["seller"].get("tax_code")
            if isinstance(mst_field, dict):
                seller_mst = mst_field.get("value")
            elif isinstance(mst_field, str):
                seller_mst = mst_field

        # 1. Tra cứu MST (B1)
        if mst_lookup_service and seller_mst:
            try:
                seller_name = None
                if "seller" in final and isinstance(final["seller"], dict):
                    name_field = final["seller"].get("name")
                    if isinstance(name_field, dict):
                        seller_name = name_field.get("value")
                    elif isinstance(name_field, str):
                        seller_name = name_field
                
                validation_res = mst_lookup_service.validate_against_invoice(
                    mst=seller_mst,
                    invoice_seller_name=seller_name
                )
                final["_mst_lookup"] = validation_res
                
                # Bổ sung warnings vào validation
                for w in validation_res.get("warnings", []):
                    validation.setdefault("warnings", []).append(w)
                    
            except Exception as mst_err:
                log.error("[MST] Integration error: %s", mst_err)

        # 2. Phát hiện Trùng lặp (B2)
        if duplicate_detector:
            try:
                flat_data = {
                    "seller_mst": seller_mst or "",
                    "invoice_number": "",
                    "invoice_date": "",
                    "total_amount": 0.0,
                    "seller_name": ""
                }
                if "seller" in final and isinstance(final["seller"], dict):
                    name_field = final["seller"].get("name")
                    flat_data["seller_name"] = name_field.get("value") if isinstance(name_field, dict) else (name_field or "")
                
                if "invoice" in final and isinstance(final["invoice"], dict):
                    num_field = final["invoice"].get("invoice_number") or final["invoice"].get("number")
                    flat_data["invoice_number"] = num_field.get("value") if isinstance(num_field, dict) else (num_field or "")
                    
                    date_field = final["invoice"].get("date") or final["invoice"].get("invoice_date")
                    flat_data["invoice_date"] = date_field.get("value") if isinstance(date_field, dict) else (date_field or "")
                    
                    total_field = final["invoice"].get("total_amount")
                    flat_data["total_amount"] = total_field.get("value") if isinstance(total_field, dict) else (total_field or 0.0)

                dup_res, _hash = duplicate_detector.check_and_register(flat_data, invoice_id=final.get("job_id"))
                final["_duplicate"] = dup_res.to_dict()
                
                if dup_res.is_duplicate:
                    validation.setdefault("warnings", []).append(f"⚠️ Phát hiện trùng lặp ({dup_res.severity}): {dup_res.reason}")
                    
            except Exception as dup_err:
                log.error("[Duplicate] Integration error: %s", dup_err)

        elapsed_ms = (time.monotonic() - t_start) * 1000
        # Final formatting and enrichment (metadata, etc)
        final = stage5_format(final, filename, elapsed_ms, validation=validation)

        # Phase 4B: Run quality_assessment AFTER stage5_format so VAT normalization
        # and _vat_rate_invalid flags are guaranteed to be finalized (ADR-045 / P4B-R1-002).
        try:
            from src.rules.extraction_quality_guard import assess_extraction_quality
            _src_kind = "digital_pdf" if is_digital_pdf else ("scanned_pdf" if ext == ".pdf" else "image")
            _seller_mst_val = extract_field_value(
                final.get("seller", {}).get("tax_code")
                if isinstance(final.get("seller"), dict)
                else None
            )
            _header_vr_invalid = (
                _pre_ser_header_vr is not None
                and str(_pre_ser_header_vr).strip() != ""
                and _normalize_vat_rate(_pre_ser_header_vr) is None
            )
            final["quality_assessment"] = assess_extraction_quality(
                source_kind=_src_kind,
                page_metrics=preprocessed_page.quality_metrics if preprocessed_page is not None else None,
                recognition_evidence={
                    "confidence_semantics": final.get("confidence_semantics"),
                    "ocr_confidence_hardcoded": (not is_digital_pdf and extraction_engine != "gemini"),
                },
                field_evidence={
                    "seller_mst": _seller_mst_val,
                    "has_invalid_vat_rate": _header_vr_invalid or any(
                        isinstance(it, dict) and it.get("_vat_rate_invalid")
                        for it in (final.get("items") or [])
                    ),
                },
                table_evidence={"items": final.get("items") or []},
            )
            if preprocessed_page is not None:
                final["preprocessing_meta"] = {
                    "operations": preprocessed_page.operations,
                    "fallback_reason": preprocessed_page.fallback_reason,
                    "source_size": [preprocessed_page.source_width, preprocessed_page.source_height],
                    "processed_size": [preprocessed_page.processed_width, preprocessed_page.processed_height],
                }
        except Exception as _qa_err:
            log.warning("Stage 5   ... quality_assessment skipped: %s", _qa_err)

        log.info("Stage 5   ... format  total=%.0fms  status=%s",
                 elapsed_ms, final.get("status", "?"))

        return final

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
        gc.collect()


#                                                                                                                                                                                                          
# 10.  FLASK  APPLICATION  BOOTSTRAP
#                                                                                                                                                                                                          
Config.init_dirs()

logger    = setup_logging(Config.LOG_DIR)
metrics   = Metrics()
limiter   = RateLimiter(rpm=Config.RATE_LIMIT_RPM)
job_queue = AsyncJobQueue(num_workers=0 if (_is_serverless_runtime() or not LOCAL_AI_AVAILABLE) else 1)

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.auto_reload = True
app.config["MAX_CONTENT_LENGTH"] = Config.MAX_UPLOAD_BYTES
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("VNEXTRACT_ENV", "").lower() == "production"
try:
    from werkzeug.middleware.proxy_fix import ProxyFix
    _proxied_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    def _capture_raw_remote_addr(environ, start_response):
        # Preserve peer IP before ProxyFix rewrites REMOTE_ADDR from X-Forwarded-For.
        environ["vnextract.raw_remote_addr"] = environ.get("REMOTE_ADDR") or "unknown"
        return _proxied_app(environ, start_response)

    app.wsgi_app = _capture_raw_remote_addr
except Exception:
    pass

# Register Enterprise Blueprints
from inference.web_app.blueprints.workspaces import workspaces_bp
from inference.web_app.blueprints.folders import folders_bp
from inference.web_app.blueprints.documents import documents_bp
from inference.web_app.blueprints.jobs import jobs_bp
from inference.web_app.blueprints.extractions import extractions_bp
from inference.web_app.blueprints.reconcile import reconcile_bp
from inference.web_app.blueprints.exports import exports_bp
from inference.web_app.blueprints.rag import rag_bp
from inference.web_app.blueprints.dashboard import dashboard_bp
from inference.web_app.blueprints.auth import auth_bp
from inference.web_app.blueprints.verification import verification_bp
from inference.web_app.blueprints.period_close import period_close_bp
from inference.web_app.blueprints.expense_policy import expense_policy_bp
from inference.web_app.blueprints.guest import guest_bp

app.register_blueprint(workspaces_bp)
app.register_blueprint(folders_bp)
app.register_blueprint(documents_bp)
app.register_blueprint(jobs_bp)
app.register_blueprint(extractions_bp)
app.register_blueprint(reconcile_bp)
app.register_blueprint(exports_bp)
app.register_blueprint(rag_bp)
app.register_blueprint(dashboard_bp)
app.register_blueprint(auth_bp)
app.register_blueprint(verification_bp)
app.register_blueprint(period_close_bp)
app.register_blueprint(expense_policy_bp)
app.register_blueprint(guest_bp)

# Initialize Database migrations on startup
try:
    from src.database import run_migrations, get_db_cursor
    run_migrations()
    if os.getenv("VNEXTRACT_AUTO_SEED", "0").strip() == "1" and not app.testing:
        from scripts.seed_demo import ensure_demo_accounts, seed_demo
        ensure_demo_accounts()
        with get_db_cursor() as _cur:
            _doc_cnt = _cur.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        if _doc_cnt == 0:
            seed_demo()
except Exception as _db_err:
    if os.getenv("VNEXTRACT_REQUIRE_PERSISTENT_STORAGE", "0").strip() == "1" and not app.testing:
        raise
    logging.getLogger(__name__).exception("Database startup failed: %s", _db_err)

# Th   m   c l  u    nh preview cho Dashboard batch
PREVIEW_FOLDER = (
    Path(tempfile.gettempdir()) / "vnextract_runtime" / "temp_previews"
    if _is_serverless_runtime()
    else Config.BASE_DIR / "static" / "temp_previews"
)
try:
    PREVIEW_FOLDER.mkdir(parents=True, exist_ok=True)
except OSError:
    PREVIEW_FOLDER = Path(tempfile.gettempdir()) / "vnextract_runtime" / "temp_previews"
    PREVIEW_FOLDER.mkdir(parents=True, exist_ok=True)


@app.before_request
def _before():
    g.request_id = uuid.uuid4().hex[:8]
    g.t_start    = time.monotonic()

    if request.path.startswith("/static/") or request.path == "/favicon.ico":
        g.user_id = None
        g.user = None
        return None

    # Session token authentication
    token = request.cookies.get("vninvoice_session")
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1]

    session_user = None
    if token:
        try:
            from src.services.auth_service import AuthService
            session_user = AuthService.get_session_user(token)
        except Exception:
            session_user = None

    if session_user:
        g.user_id = session_user["user_id"]
        g.user = session_user
    elif app.testing and request.headers.get("X-User-ID"):
        g.user_id = request.headers.get("X-User-ID")
        g.user = {"id": g.user_id, "role": "admin"}
    elif app.config.get("TESTING"):
        g.user_id = "usr_admin_default"
        g.user = {"id": "usr_admin_default", "role": "admin", "full_name": "Admin Tester"}
    else:
        g.user_id = None
        g.user = None

    # Public endpoint whitelist (single-segment /invites/<token> landing page only; /api/v1/invites/* stays protected)
    public_prefixes = ("/static/", "/api/v1/auth/", "/api/v1/guest/", "/docs")
    public_paths = ("/", "/quick-scan", "/scan", "/login", "/register", "/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/health", "/api/v1/ready")
    path = request.path

    if (
        path != "/api/v1/auth/claim-guest"
        and (
            path in public_paths
            or any(path.startswith(p) for p in public_prefixes)
            or (path.startswith("/invites/") and path.count("/") == 2 and bool(path[len("/invites/"):].strip()))
            or (path.startswith("/api/v1/jobs/") and path.endswith("/callback") and path.count("/") == 5)
        )
    ):
        return None

    # Unauthenticated interceptor
    if not g.user_id:
        if path.startswith("/api/"):
            return jsonify({
                "error": "UNAUTHENTICATED",
                "message": "Phiên làm việc đã hết hạn hoặc chưa đăng nhập. Vui lòng đăng nhập lại.",
                "request_id": g.request_id,
            }), 401
        return redirect(f"/login?next={request.path}")


@app.context_processor
def inject_user_context():
    """Injects current accountant profile into every Jinja2 template."""
    user_id = getattr(g, "user_id", None)
    if not user_id:
        return {
            "current_user": {
                "id": None,
                "full_name": "Khách",
                "email": "",
                "role": "guest",
                "role_label": "Quét nhanh",
                "initials": "KH",
            }
        }
    session_user = getattr(g, "user", None) or {}
    user_info = {
        "id": user_id,
        "full_name": session_user.get("full_name") or "Accountant",
        "email": session_user.get("email", ""),
        "role": session_user.get("role", "admin"),
        "role_label": "Administrator",
        "initials": "KT",
    }
    try:
        from inference.web_app.blueprints.workspaces import ROLE_LABELS, _compute_initials
        user_info["role_label"] = ROLE_LABELS.get(user_info.get("role", ""), "Accountant")
        user_info["initials"] = _compute_initials(user_info.get("full_name", ""))
    except Exception:
        pass
    return {"current_user": user_info}


@app.after_request
def _after(response):
    response.headers["X-Request-ID"]       = getattr(g, "request_id", "-")
    response.headers["X-Pipeline-Version"] = "phase8-v4-triple-active"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.path.startswith("/static/") and response.status_code in (200, 304):
        response.headers["Cache-Control"] = "public, max-age=3600, stale-while-revalidate=86400"
    else:
        response.headers["Cache-Control"] = "no-store"
    return response


def rate_limited(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if Config.RATE_LIMIT_ENABLED:
            ip = request.remote_addr or "unknown"
            if not limiter.is_allowed(ip):
                logger.warning("Rate limited | ip=%s", ip)
                return jsonify({
                    "error":      "Too many requests     please wait before retrying.",
                    "code":       429,
                    "request_id": getattr(g, "request_id", "-"),
                }), 429
        return fn(*args, **kwargs)
    return wrapper


def _local_ai_unavailable_response():
    return jsonify({
        "error": (
            "Local OCR/AI engine is disabled in lightweight serverless mode. "
            "Use Workspace async upload with AI_WORKER_URL."
        ),
        "error_code": "LOCAL_AI_UNAVAILABLE",
        "code": 503,
        "request_id": getattr(g, "request_id", "-"),
    }), 503


def requires_model(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not LOCAL_AI_AVAILABLE:
            return _local_ai_unavailable_response()
        mm = ModelManager.get()
        if not mm.ready:
            try:
                mm.load(logger)
            except Exception as exc:
                return jsonify({
                    "error":      f"Model failed to initialize: {exc}",
                    "code":       503,
                    "request_id": getattr(g, "request_id", "-"),
                }), 503
        return fn(*args, **kwargs)
    return wrapper


#                                                                                                                                                                                                          
# 11.  ROUTES
#                                                                                                                                                                                                          

from src.services.workspace_service import WorkspaceService
from src.services.document_service import DocumentService

@app.route("/")
def index():
    user_id = getattr(g, "user_id", None)
    if not user_id:
        resp = make_response(
            render_template(
                "quick_scan.html",
                is_authenticated=False,
                workspaces=[],
                auto_claim=False,
            )
        )
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return resp
    try:
        workspaces = WorkspaceService.list_workspaces(user_id)
        if not workspaces:
            return redirect("/workspaces")
        return redirect(f"/workspaces/{workspaces[0]['id']}/explorer")
    except Exception:
        return redirect("/workspaces")


@app.route("/scan")
def scan_alias_redirect():
    return redirect("/")


@app.route("/quick-scan")
def quick_scan_page():
    user_id = getattr(g, "user_id", None)
    workspaces = []
    if user_id:
        try:
            workspaces = WorkspaceService.list_workspaces(user_id)
        except Exception:
            workspaces = []
    resp = make_response(
        render_template(
            "quick_scan.html",
            is_authenticated=bool(user_id),
            workspaces=workspaces,
            auto_claim=request.args.get("claim") == "1",
        )
    )
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


@app.route("/invites/<raw_token>")
def invite_accept_page(raw_token: str):
    """Public landing page for role-scoped workspace invite links (never leaks workspace metadata before auth)."""
    import re as _re

    token_clean = (raw_token or "").strip()
    token_valid_shape = bool(_re.fullmatch(r"[A-Za-z0-9_\-]{12,128}", token_clean))
    user_id = getattr(g, "user_id", None)
    resp = make_response(
        render_template(
            "auth/invite_accept.html",
            raw_token=token_clean,
            token_valid_shape=token_valid_shape,
            is_authenticated=bool(user_id),
            next_url=f"/invites/{token_clean}" if token_valid_shape else "/workspaces",
        )
    )
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@app.route("/workspaces")
def workspaces_page():
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        workspaces = WorkspaceService.list_workspaces(user_id)
    except Exception:
        workspaces = []
    resp = make_response(render_template("workspaces/index.html", workspaces=workspaces, workspace=None, active_page="workspaces"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@app.route("/workspaces/<workspace_id>")
@app.route("/workspaces/<workspace_id>/explorer")
def explorer_page(workspace_id):
    user_id = getattr(g, "user_id", "usr_admin_default")
    try:
        workspace = WorkspaceService.get_workspace(workspace_id, user_id)
        if not workspace:
            return redirect("/workspaces")
        workspaces = WorkspaceService.list_workspaces(user_id)
    except Exception:
        return redirect("/workspaces")
    resp = make_response(render_template("workspaces/explorer.html", workspace=workspace, workspaces=workspaces, active_page="explorer"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@app.route("/inspector")
@app.route("/workspaces/<workspace_id>/documents/<document_id>/inspector")
@app.route("/workspaces/<workspace_id>/documents/<document_id>")
def inspector_page(workspace_id=None, document_id=None):
    user_id = getattr(g, "user_id", "usr_admin_default")
    if not workspace_id or not document_id:
        return redirect("/workspaces")
    try:
        workspace = WorkspaceService.get_workspace(workspace_id, user_id)
        document = DocumentService.get_document(workspace_id, document_id)
        if not workspace or not document or document.get("deleted_at"):
            return redirect(f"/workspaces/{workspace_id}/explorer")
        workspaces = WorkspaceService.list_workspaces(user_id)
    except Exception:
        return redirect("/workspaces")

    run_id = (request.args.get("run_id") or "").strip() or None
    claim_id = (request.args.get("claim_id") or "").strip() or None
    evidence_id = (request.args.get("evidence_id") or "").strip() or None
    raw_version = (request.args.get("version") or "").strip()
    locked_version = None
    if raw_version and raw_version.isascii() and raw_version.isdigit():
        trimmed_version = raw_version.lstrip("0") or "0"
        if len(trimmed_version) <= 19:
            try:
                parsed_ver = int(trimmed_version)
                if 1 <= parsed_ver <= (1 << 63) - 1:
                    locked_version = parsed_ver
            except ValueError:
                locked_version = None

    resp = make_response(
        render_template(
            "workspaces/inspector.html",
            workspace=workspace,
            workspaces=workspaces,
            document=document,
            active_page="inspector",
            run_id=run_id,
            locked_version=locked_version,
            claim_id=claim_id,
            evidence_id=evidence_id,
        )
    )
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@app.route("/reconcile")
@app.route("/workspaces/<workspace_id>/reconcile")
def reconcile_page(workspace_id=None):
    user_id = getattr(g, "user_id", "usr_admin_default")
    workspaces = WorkspaceService.list_workspaces(user_id)
    if not workspace_id:
        if not workspaces:
            return redirect("/workspaces")
        return redirect(f"/workspaces/{workspaces[0]['id']}/reconcile")
    workspace = WorkspaceService.get_workspace(workspace_id, user_id)
    if not workspace:
        return redirect("/workspaces")
    resp = make_response(render_template("reconcile.html", workspace=workspace, workspaces=workspaces, workspace_id=workspace_id, active_page="reconcile"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@app.route("/exports")
@app.route("/workspaces/<workspace_id>/exports")
def exports_page(workspace_id=None):
    user_id = getattr(g, "user_id", "usr_admin_default")
    workspaces = WorkspaceService.list_workspaces(user_id)
    if not workspace_id:
        if not workspaces:
            return redirect("/workspaces")
        return redirect(f"/workspaces/{workspaces[0]['id']}/exports")
    workspace = WorkspaceService.get_workspace(workspace_id, user_id)
    if not workspace:
        return redirect("/workspaces")
    resp = make_response(render_template("exports.html", workspace=workspace, workspaces=workspaces, workspace_id=workspace_id, active_page="exports"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@app.route("/rag")
@app.route("/workspaces/<workspace_id>/rag")
def rag_page(workspace_id=None):
    user_id = getattr(g, "user_id", "usr_admin_default")
    workspaces = WorkspaceService.list_workspaces(user_id)
    if not workspace_id:
        if not workspaces:
            return redirect("/workspaces")
        return redirect(f"/workspaces/{workspaces[0]['id']}/rag")
    workspace = WorkspaceService.get_workspace(workspace_id, user_id)
    if not workspace:
        return redirect("/workspaces")
    resp = make_response(render_template("rag.html", workspace=workspace, workspaces=workspaces, workspace_id=workspace_id, active_page="rag"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


def _save_extraction_json(filename: str, result: dict):
    """
    Save the full extraction result to extracted_json/ folder.
    """
    try:
        json_dir = Path("extracted_json")
        json_dir.mkdir(exist_ok=True)
        base_name = Path(filename).stem
        save_path = json_dir / f"{base_name}.json"
        result["_saved_at"] = datetime.now().isoformat()
        result["_filename"] = filename
        with open(save_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        return str(save_path)
    except Exception as e:
        logger.error("Failed to save extraction JSON: %s", e)
        return None

@app.route("/api/v1/extract", methods=["POST"])
@rate_limited
@requires_model
def api_extract():
    """
    Main API endpoint for single-invoice extraction.
    """
    if not LOCAL_AI_AVAILABLE:
        return _local_ai_unavailable_response()
    uid = getattr(g, "request_id", str(uuid.uuid4()))
    if "file" not in request.files:
        return jsonify({"success": False, "error": "No file part", "request_id": uid}), 400
    
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"success": False, "error": "No selected file", "request_id": uid}), 400

    try:
        img_bytes = file.read()
        result = run_full_pipeline(
            image_bytes = img_bytes,
            filename    = file.filename,
            log         = logger,
            met         = metrics,
        )
        
        # PERSISTENCE: Save result to JSON folder
        _save_extraction_json(file.filename, result)
        
        # BUG 3: Strict 422 for failed validation
        if result.get("status") == "failed":
            return jsonify({
                "success":    False,
                "error":      "Strict validation failed (total mismatch)",
                "data":       result,
                "request_id": uid
            }), 422

        return jsonify({
            "success":    True,
            "data":       result,
            "request_id": uid
        })
    except Exception as e:
        logger.error("Extraction failed: %s", e, exc_info=True)
        return jsonify({"success": False, "error": str(e), "request_id": uid}), 500

@app.route("/api/v1/update-result", methods=["POST"])
def update_result():
    """
    API to update an existing extraction result (including table items).
    Updates the JSON file in extracted_json/.
    """
    try:
        data = request.json
        filename = data.get("filename")
        if not filename:
            return jsonify({"error": "Missing filename"}), 400
            
        json_dir = Path("extracted_json")
        base_name = Path(filename).stem
        save_path = json_dir / f"{base_name}.json"
        
        if not save_path.exists():
            return jsonify({"error": f"Result file for {filename} not found"}), 404
            
        # Load existing
        with open(save_path, "r", encoding="utf-8") as f:
            result = json.load(f)
            
        # Update fields
        if "invoice" not in result: result["invoice"] = {}
        if "seller" not in result: result["seller"] = {}
        if "buyer" not in result: result["buyer"] = {}
        
        if "invoice_type" in data: result["invoice"]["type"] = data["invoice_type"]
        if "invoice_date" in data: result["invoice"]["date"] = data["invoice_date"]
        if "invoice_number" in data: result["invoice"]["number"] = data["invoice_number"]
        if "seller_name" in data: result["seller"]["name"] = data["seller_name"]
        if "seller_tax_code" in data: result["seller"]["tax_code"] = data["seller_tax_code"]
        if "buyer_name" in data: result["buyer"]["name"] = data["buyer_name"]
        if "buyer_tax_code" in data: result["buyer"]["tax_code"] = data["buyer_tax_code"]

        if "line_items" in data:
            result["items"] = data["line_items"]
            
        # Save back
        result["_updated_at"] = datetime.now().isoformat()
        with open(save_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            
        return jsonify({"status": "success", "message": f"Updated {filename}"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

def extract_sync():
    req_id = getattr(g, "request_id", "-")

    if "file" not in request.files:
        return jsonify({"error": "Missing 'file' field in multipart/form-data.", "request_id": req_id}), 400

    f = request.files["file"]
    if not f or not f.filename:
        return jsonify({"error": "Empty filename.", "request_id": req_id}), 400

    filename    = f.filename
    image_bytes = f.read()
    file_type   = Path(filename).suffix.lower().lstrip(".")

    logger.info("SYNC | req=%s  file=%s  size=%dB", req_id, filename, len(image_bytes))

    t0 = time.monotonic()
    try:
        result  = run_full_pipeline(image_bytes, filename, logger, metrics)
        latency = (time.monotonic() - t0) * 1000
        metrics.record_request(success=True, latency_ms=latency, file_type=file_type)
        logger.info("SYNC OK | req=%s  %.0fms", req_id, latency)

        return jsonify({
            "success":    True,
            "request_id": req_id,
            "latency_ms": round(latency, 1),
            "data":       result,
        })

    except ValidationError as exc:
        metrics.record_request(success=False, latency_ms=0, file_type=file_type)
        metrics.record_error("validation_error")
        logger.warning("SYNC validation error | req=%s  %s", req_id, exc)
        return jsonify({"error": str(exc), "request_id": req_id}), exc.http_status

    except PipelineError as exc:
        latency = (time.monotonic() - t0) * 1000
        metrics.record_request(success=False, latency_ms=latency, file_type=file_type)
        metrics.record_error(f"pipeline_{exc.stage}")
        logger.error("SYNC pipeline error | req=%s  stage=%s  %s", req_id, exc.stage, exc)
        return jsonify({"error": str(exc), "stage": exc.stage, "request_id": req_id}), 422

    except Exception as exc:
        latency = (time.monotonic() - t0) * 1000
        metrics.record_request(success=False, latency_ms=latency, file_type=file_type)
        metrics.record_error(type(exc).__name__)
        logger.error("SYNC FAILED | req=%s  %s", req_id, exc, exc_info=True)
        tb = traceback.format_exc() if app.debug else None
        return jsonify({"error": str(exc), "traceback": tb, "request_id": req_id}), 500


@app.route("/api/v1/extract/async", methods=["POST"])
@rate_limited
@requires_model
def extract_async():
    if not LOCAL_AI_AVAILABLE:
        return _local_ai_unavailable_response()
    req_id = getattr(g, "request_id", "-")

    if "file" not in request.files:
        return jsonify({"error": "Missing 'file' field.", "request_id": req_id}), 400

    f = request.files["file"]
    if not f or not f.filename:
        return jsonify({"error": "Empty filename.", "request_id": req_id}), 400

    filename    = f.filename
    image_bytes = f.read()

    try:
        stage0_validate(filename, image_bytes)
    except ValidationError as exc:
        return jsonify({"error": str(exc), "request_id": req_id}), exc.http_status

    try:
        job    = Job(job_id=uuid.uuid4().hex, filename=filename)
        job_id = job_queue.submit(job, image_bytes)
    except RuntimeError as exc:
        return jsonify({"error": str(exc), "request_id": req_id}), 503

    logger.info("ASYNC submitted | req=%s  job=%s  file=%s", req_id, job_id, filename)

    return jsonify({
        "success":    True,
        "request_id": req_id,
        "job_id":     job_id,
        "poll_url":   f"/api/v1/jobs/{job_id}",
        "status":     JobStatus.PENDING,
    }), 202


@app.route("/api/v1/jobs/<job_id>", methods=["GET"])
def get_job(job_id: str):
    job = job_queue.get_job(job_id)
    if job is not None:
        return jsonify(job.to_dict())
    
    # Also check job_manager for ZIP jobs
    job_mgr_job = job_manager.get_job(job_id)
    if job_mgr_job is not None:
        return jsonify(job_mgr_job)

    return jsonify({
        "error": f"Job '{job_id}' not found or expired (TTL: {Config.JOB_TTL_SECONDS}s)."
    }), 404


def _invoice_rows_from_pipeline_result(job_id: str, filename: str, result: dict) -> List[dict]:
    result = result if isinstance(result, dict) else {}
    invoice = result.get("invoice") if isinstance(result.get("invoice"), dict) else {}
    seller = result.get("seller") if isinstance(result.get("seller"), dict) else {}
    items = result.get("items") if isinstance(result.get("items"), list) else []
    audit = result.get("audit_results") if isinstance(result.get("audit_results"), dict) else {}

    vendor_name = extract_field_value(seller.get("name")) or ""
    vendor_tax_id = extract_field_value(seller.get("tax_code")) or ""
    invoice_date = extract_field_value(invoice.get("date")) or ""
    invoice_number = extract_field_value(invoice.get("number")) or ""
    tax_amount = _safe_cast_to_numeric_v2(extract_field_value(invoice.get("vat_amount")), default=0)
    grand_total = _safe_cast_to_numeric_v2(extract_field_value(invoice.get("total_amount")), default=0)
    audit_message = audit.get("message", "")
    audit_status = "Verified" if audit.get("is_valid") else "Flagged"

    rows = []
    source_items = items if items else [{}]
    for idx, item in enumerate(source_items, start=1):
        item = item if isinstance(item, dict) else {}
        rows.append({
            "Job ID": job_id,
            "Invoice File": filename,
            "Invoice Number": invoice_number,
            "Invoice Date": invoice_date,
            "Vendor": vendor_name,
            "Tax ID": vendor_tax_id,
            "No.": idx,
            "Item Name": extract_field_value(item.get("name")) or "",
            "Unit": extract_field_value(item.get("unit")) or "",
            "Quantity": _safe_cast_to_numeric_v2(extract_field_value(item.get("quantity")), default=0),
            "Unit Price": _safe_cast_to_numeric_v2(extract_field_value(item.get("unit_price")), default=0),
            "Total": _safe_cast_to_numeric_v2(extract_field_value(item.get("total")) or extract_field_value(item.get("amount")), default=0),
            "Tax": tax_amount,
            "Grand Total": grand_total,
            "Audit Status": audit_status,
            "Audit Message": audit_message,
        })
    return rows


def _invoice_rows_from_dashboard_result(job_id: str, item: dict) -> List[dict]:
    item = item if isinstance(item, dict) else {}
    audit = item.get("audit_results") if isinstance(item.get("audit_results"), dict) else {}
    audit_status = "Verified" if audit.get("is_valid") else "Flagged"
    audit_message = audit.get("message", "")
    line_items = item.get("line_items") if isinstance(item.get("line_items"), list) else []

    rows = []
    source_items = line_items if line_items else [{}]
    for idx, line_item in enumerate(source_items, start=1):
        line_item = line_item if isinstance(line_item, dict) else {}
        rows.append({
            "Job ID": job_id,
            "Invoice File": item.get("filename") or "",
            "Invoice Number": item.get("invoice_number") or "",
            "Invoice Date": item.get("invoice_date") or "",
            "Vendor": item.get("vendor_name") or "",
            "Tax ID": item.get("vendor_tax_id") or "",
            "No.": idx,
            "Item Name": line_item.get("name") or "",
            "Unit": line_item.get("unit") or "",
            "Quantity": _safe_cast_to_numeric_v2(line_item.get("quantity"), default=0),
            "Unit Price": _safe_cast_to_numeric_v2(line_item.get("unit_price"), default=0),
            "Total": _safe_cast_to_numeric_v2(line_item.get("total") or line_item.get("amount"), default=0),
            "Tax": _safe_cast_to_numeric_v2(item.get("vat_amount"), default=0),
            "Grand Total": _safe_cast_to_numeric_v2(item.get("total_amount"), default=0),
            "Audit Status": audit_status,
            "Audit Message": audit_message,
        })
    return rows


def _collect_export_rows(job_id: str) -> List[dict]:
    job = job_queue.get_job(job_id)
    if job is not None:
        if job.status != JobStatus.DONE or not isinstance(job.result, dict):
            raise ValueError("Job is not completed yet.")
        return _invoice_rows_from_pipeline_result(job_id, job.filename, job.result)

    job_mgr_job = job_manager.get_job(job_id)
    if job_mgr_job is not None:
        if job_mgr_job.get("status") != "completed":
            raise ValueError("Job is not completed yet.")
        results = job_mgr_job.get("results") if isinstance(job_mgr_job.get("results"), list) else []
        rows = []
        for item in results:
            rows.extend(_invoice_rows_from_dashboard_result(job_id, item))
        return rows

    raise KeyError(f"Job '{job_id}' not found.")


@app.route("/api/v1/jobs/<job_id>/export/<format>", methods=["GET"])
def export_job_data(job_id: str, format: str):
    format = (format or "").strip().lower()
    if format not in {"csv", "excel"}:
        return jsonify({"error": "Unsupported export format. Use 'csv' or 'excel'."}), 400

    try:
        rows = _collect_export_rows(job_id)
    except KeyError as exc:
        return jsonify({"error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 409

    if not rows:
        return jsonify({"error": "No rows available for export."}), 404

    if format == "csv":
        buffer = StringIO()
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
        response = make_response(buffer.getvalue())
        response.headers["Content-Type"] = "text/csv; charset=utf-8"
        response.headers["Content-Disposition"] = f'attachment; filename="invoice_audit_{job_id}.csv"'
        return response

    try:
        import pandas as pd
    except ImportError:
        return jsonify({"error": "Excel export requires pandas and openpyxl."}), 501

    df = pd.DataFrame(rows)
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Invoice Audit", index=False)
    output.seek(0)
    return send_file(
        output,
        as_attachment=True,
        download_name=f"invoice_audit_{job_id}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.route("/health", methods=["GET"])
@app.route("/api/v1/health", methods=["GET"])
def health():
    try:
        from scripts.healthcheck import check_system_health
        health_data = check_system_health()
        status_code = 200 if health_data["status"] == "healthy" else 207
        return jsonify(health_data), status_code
    except Exception as _he:
        return jsonify({
            "status": "degraded",
            "error": str(_he),
            "timestamp": datetime.now(timezone.utc).isoformat()
        }), 500


@app.route("/api/v1/ready")
def ready():
    mm = ModelManager.get()
    if mm.ready:
        return jsonify({
            "status":            "ready",
            "model_header":      Path(Config.MODEL_PATH_HEADER).name,
            "model_table":       Path(Config.MODEL_PATH_TABLE).name,
            "model_footer":      Path(Config.MODEL_PATH_FOOTER).name,
            "device":            Config.DEVICE,
            "api_version":       "phase8-v4-triple-active",
        })
    elif mm.init_error:
        return jsonify({"status": "error", "error": mm.init_error}), 503
    else:
        return jsonify({"status": "loading"}), 503


@app.route("/api/v1/metrics")
def get_metrics():
    return jsonify(metrics.snapshot())


#                                                                                                                                                                                                       
# UI     Multi-image/PDF Upload (kh ng dashboard)
#                                                                                                                                                                                                       
def reconcile_invoice_data(extracted_data: dict) -> dict:
    """
    Audit invoice arithmetic without mutating the core extraction schema.

    Rules:
    - Item total must equal quantity * unit_price within +/-100 VND.
    - Grand total must equal sum(item totals) + tax_amount within +/-100 VND.
    """
    tolerance = 100
    extracted_data = extracted_data if isinstance(extracted_data, dict) else {}

    invoice = extracted_data.get("invoice") if isinstance(extracted_data.get("invoice"), dict) else {}
    items = extracted_data.get("items") if isinstance(extracted_data.get("items"), list) else []

    def _field_num(container: dict, key: str) -> float:
        if not isinstance(container, dict):
            return 0
        return float(_safe_cast_to_numeric_v2(extract_field_value(container.get(key)), default=0) or 0)

    items_audit = []
    item_totals_sum = 0.0
    line_item_ok = True

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            items_audit.append({
                "index": idx,
                "matched": False,
                "expected_total": 0,
                "reported_total": 0,
                "difference": 0,
                "message": "Invalid line item structure",
            })
            line_item_ok = False
            continue

        qty = _field_num(item, "quantity")
        unit_price = _field_num(item, "unit_price")
        reported_total = _field_num(item, "total") or _field_num(item, "amount")
        expected_total = qty * unit_price
        difference = abs(expected_total - reported_total)
        matched = difference <= tolerance
        item_totals_sum += reported_total
        line_item_ok = line_item_ok and matched

        items_audit.append({
            "index": idx,
            "matched": matched,
            "expected_total": int(round(expected_total)),
            "reported_total": int(round(reported_total)),
            "difference": int(round(difference)),
            "message": "Line item matched" if matched else "Line item total mismatch",
        })

    tax_amount = float(_safe_cast_to_numeric_v2(extract_field_value(invoice.get("vat_amount")), default=0) or 0)
    grand_total = float(_safe_cast_to_numeric_v2(extract_field_value(invoice.get("total_amount")), default=0) or 0)
    expected_grand_total = item_totals_sum + tax_amount
    grand_total_difference = abs(expected_grand_total - grand_total)
    grand_total_matched = grand_total_difference <= tolerance

    discrepancy_detected = not (line_item_ok and grand_total_matched)
    messages = []
    if not line_item_ok:
        messages.append("Line Items")
    if not grand_total_matched:
        messages.append("Grand Total")

    return {
        "is_valid": not discrepancy_detected,
        "discrepancy_detected": discrepancy_detected,
        "message": (
            "All calculations match"
            if not discrepancy_detected
            else f"Discrepancy found in {' / '.join(messages)}"
        ),
        "items_audit": items_audit,
        "summary": {
            "items_total": int(round(item_totals_sum)),
            "tax_amount": int(round(tax_amount)),
            "expected_grand_total": int(round(expected_grand_total)),
            "reported_grand_total": int(round(grand_total)),
            "grand_total_difference": int(round(grand_total_difference)),
            "tolerance_vnd": tolerance,
            "grand_total_matched": grand_total_matched,
        },
    }


def _build_line_item_audit_view(line_items: list, audit_results: dict, document_confidence: float = 1.0) -> list:
    """
    Build a UI-ready line item table with per-cell confidence for highlighting.
    The extraction pipeline does not preserve raw item confidences in final output,
    so this view-model derives accountant-facing confidence from completeness,
    document confidence, and math audit results.
    """
    line_items = line_items if isinstance(line_items, list) else []
    audit_map = {
        entry.get("index"): entry
        for entry in (audit_results or {}).get("items_audit", [])
        if isinstance(entry, dict)
    }
    base_confidence = max(0.0, min(float(document_confidence or 0), 1.0)) or 0.92

    def _text_conf(value):
        return round(base_confidence if str(value or "").strip() else 0.0, 3)

    def _num_conf(value):
        numeric = _safe_cast_to_numeric_v2(value, default=0)
        return round(base_confidence if numeric not in (None, "", 0) else 0.0, 3)

    rows = []
    for idx, item in enumerate(line_items):
        item = item if isinstance(item, dict) else {}
        item_audit = audit_map.get(idx, {})
        matched = bool(item_audit.get("matched", True))
        penalty = 0.30 if not matched else 0.0

        name_val = item.get("name", "")
        unit_val = item.get("unit", "")
        qty_val = item.get("quantity", 0)
        price_val = item.get("unit_price", 0)
        total_val = item.get("total", item.get("amount", 0))

        row = {
            "index": idx,
            "matched": matched,
            "audit_message": item_audit.get("message", ""),
            "name": {
                "value": name_val or "-",
                "confidence": max(0.0, round(_text_conf(name_val) - (penalty / 2), 3)),
            },
            "unit": {
                "value": unit_val or "-",
                "confidence": max(0.0, round(_text_conf(unit_val) - (penalty / 2), 3)),
            },
            "quantity": {
                "value": qty_val or 0,
                "confidence": max(0.0, round(_num_conf(qty_val) - penalty, 3)),
            },
            "unit_price": {
                "value": price_val or 0,
                "confidence": max(0.0, round(_num_conf(price_val) - penalty, 3)),
            },
            "total": {
                "value": total_val or 0,
                "confidence": max(0.0, round(_num_conf(total_val) - penalty, 3)),
            },
        }
        rows.append(row)

    return rows


def _build_audit_overview(results: list) -> dict:
    results = results if isinstance(results, list) else []
    total = len(results)
    verified = 0
    flagged = 0

    for result in results:
        audit = result.get("audit_results") if isinstance(result, dict) else {}
        if isinstance(audit, dict) and audit.get("is_valid"):
            verified += 1
        else:
            flagged += 1

    return {
        "total_invoices": total,
        "verified_invoices": verified,
        "flagged_invoices": flagged,
        "is_valid": flagged == 0,
        "message": "Invoice Audited & Verified" if flagged == 0 else "Calculation Discrepancy Detected",
    }


def _build_dashboard_summary(results: list) -> dict:
    summary = _dashboard_default_summary()
    summary.update(_aggregate_batch(results))
    summary["audit_overview"] = _build_audit_overview(results)
    return summary


def _clean_ocr_text(text: Any) -> str:
    """Normalizes OCR token separators (~) and collapses redundant whitespace."""
    if text is None:
        return ""
    s = str(text).replace("~", " ")
    return re.sub(r"\s+", " ", s).strip()


def _sanitize_vendor_name(raw_name: Any) -> str:
    """Cleans OCR tokens and removes stray invoice header titles from vendor names."""
    s = _clean_ocr_text(raw_name)
    if not s:
        return ""
    noise_patterns = [
        r"\bSALESINVOICE\b",
        r"\bSALES\s+INVOICE\b",
        r"\bTỔNG\s*CỘNG\b",
        r"\bHÓA\s*ĐƠN\s*BÁN\s*HÀNG\b",
        r"\bHÓA\s*ĐƠN\s*GIÁ\s*TRỊ\s*GIA\s*TĂNG\b",
        r"\bHÓA\s*ĐƠN\s*GTGT\b",
    ]
    for pat in noise_patterns:
        s = re.sub(pat, "", s, flags=re.IGNORECASE)
    s = re.sub(r"^[\s\-:.,]+|[\s\-:.,]+$", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _sanitize_invoice_date(raw_date: Any) -> str:
    """Extracts clean DD/MM/YYYY or YYYY-MM-DD date from noisy OCR date strings."""
    s = _clean_ocr_text(raw_date)
    if not s:
        return ""
    m_vn = re.search(r"Ngày\s*(\d{1,2})\s*tháng\s*(\d{1,2})\s*năm\s*(\d{4})", s, flags=re.IGNORECASE)
    if m_vn:
        d, m, y = int(m_vn.group(1)), int(m_vn.group(2)), int(m_vn.group(3))
        return f"{d:02d}/{m:02d}/{y:04d}"
    m_slash = re.search(r"(\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})", s)
    if m_slash:
        return m_slash.group(1).replace("-", "/")
    # Strip common trailing OCR tax-code bleed
    s = re.split(r"Mã\s*của\s*Cơ\s*quan\s*thuế", s, flags=re.IGNORECASE)[0].strip()
    return s


def _extract_clean_invoice_number(inv_obj: dict) -> str:
    """Extracts clean invoice number from invoice.number or fallback symbol/OCR fields."""
    raw_num = _clean_ocr_text(extract_field_value((inv_obj or {}).get("number")))
    if raw_num:
        return raw_num
    raw_sym = _clean_ocr_text(extract_field_value((inv_obj or {}).get("symbol")))
    if raw_sym:
        m = re.search(r"(?:Số(?:\s*hóa\s*[đd]ơn)?[:\s]*)?(\d{4,12})", raw_sym, flags=re.IGNORECASE)
        if m:
            return m.group(1)
    return ""


def _flatten_result(pipeline_result: dict, filename: str) -> dict:
    """Chuyển output run_full_pipeline() thành dict phẳng chuẩn hóa key-value cho DB & UI."""
    def _val(obj, key, default=None):
        val = extract_field_value((obj or {}).get(key))
        return val if val is not None else default

    invoice = pipeline_result.get("invoice") or {}
    seller  = pipeline_result.get("seller")  or {}
    buyer   = pipeline_result.get("buyer")   or {}
    items   = pipeline_result.get("items")   or []

    field_warnings = pipeline_result.get("_field_warnings", {})
    low_conf_count = pipeline_result.get("_low_conf_count", 0)
    audit_results = pipeline_result.get("audit_results", {})
    document_confidence = round(float(pipeline_result.get("document_confidence", 0) or 0), 3)

    clean_items = []
    for item in items:
        if not isinstance(item, dict):
            continue
        parsed_item = {}
        for k, v in item.items():
            # Coordinates are a structural list, not a [value, confidence] pair.
            raw_v = v if k == "bbox" else extract_field_value(v)
            if k in ("unit_price", "quantity", "total", "amount", "total_amount", "discount", "line_tax", "row_total", "vat_amount"):
                parsed_item[k] = None if (raw_v is None or raw_v == "") else _safe_cast_to_numeric_v2(raw_v)
            else:
                parsed_item[k] = _clean_ocr_text(raw_v) if isinstance(raw_v, str) else raw_v

        desc = parsed_item.get("description") or parsed_item.get("name") or ""
        desc = _clean_ocr_text(desc)
        raw_qty = parsed_item.get("quantity")
        qty = float(raw_qty) if raw_qty is not None else None
        unit_price = float(parsed_item.get("unit_price") or 0)
        raw_tot = None
        for tk in ("total_amount", "total", "amount"):
            if parsed_item.get(tk) is not None and parsed_item.get(tk) != "":
                raw_tot = parsed_item.get(tk)
                break
        if raw_tot is None and (qty is not None and qty > 0 and unit_price > 0):
            row_total = qty * unit_price
        else:
            row_total = float(raw_tot) if raw_tot is not None else 0.0

        # Skip stray empty-name subtotal/tax fragments
        if not desc:
            continue

        unit_val = _clean_ocr_text(parsed_item.get("unit") or "")
        if not unit_val or re.match(r"^\d{1,3}(\.\d{3})+$", unit_val):
            unit_val = "ĐVT"

        parsed_item["line_no"] = len(clean_items) + 1
        parsed_item["name"] = desc
        parsed_item["description"] = desc
        parsed_item["unit"] = unit_val
        parsed_item["quantity"] = qty if qty is not None else 1.0
        parsed_item["unit_price"] = unit_price
        parsed_item["total"] = row_total
        parsed_item["total_amount"] = row_total
        raw_line_tax = parsed_item.get("vat_amount") if parsed_item.get("vat_amount") is not None else parsed_item.get("line_tax")
        parsed_item["vat_amount"] = _safe_cast_to_numeric_v2(raw_line_tax) if raw_line_tax is not None else None
        clean_items.append(parsed_item)

    net_amt = float(_safe_cast_to_numeric_v2(_val(invoice, "subtotal")) or 0)
    vat_amt = float(_safe_cast_to_numeric_v2(_val(invoice, "vat_amount")) or 0)
    total_amt = float(_safe_cast_to_numeric_v2(_val(invoice, "total_amount")) or 0)

    items_sum = sum(float(it.get("total_amount") or 0) for it in clean_items)
    if net_amt == 0 and items_sum > 0:
        net_amt = items_sum
    if total_amt == 0 and (net_amt > 0 or vat_amt > 0):
        total_amt = net_amt + vat_amt

    vendor_name = _sanitize_vendor_name(_val(seller, "name", "")) or "Đơn vị phát hành (Cần đối chiếu)"
    buyer_name = _sanitize_vendor_name(_val(buyer, "name", "")) or "Đơn vị tiếp nhận (Cần đối chiếu)"
    inv_type = _clean_ocr_text(_val(invoice, "type", "") or invoice.get("type", "HOA_DON_BAN_HANG")) or "HOA_DON_BAN_HANG"
    doc_category = pipeline_result.get("doc_category") or inv_type

    flat_out = {
        "filename":         filename,
        "extraction_engine": pipeline_result.get("extraction_engine", "unknown"),
        "raw_json":         json.dumps(pipeline_result, default=str, ensure_ascii=False, indent=2),
        "entities_bbox":     pipeline_result.get("entities_bbox", {}),
        "low_conf_count":   low_conf_count,
        "field_warnings":   field_warnings,
        "invoice_type":     inv_type,
        "doc_category":     doc_category,
        "invoice_date":     _sanitize_invoice_date(_val(invoice, "date", "")),
        "invoice_number":   _extract_clean_invoice_number(invoice),
        "vendor_name":      vendor_name,
        "buyer_name":       buyer_name,
        "vendor_tax_id":    _clean_ocr_text(_val(seller, "tax_code", "")),
        "buyer_tax_id":     _clean_ocr_text(_val(buyer, "tax_code", "")),
        "net_amount":       net_amt,
        "vat_amount":       vat_amt,
        "vat_rate":         _val(invoice, "vat_rate", ""),
        "payment_method":   _val(invoice, "payment_method", "") or pipeline_result.get("payment_method", ""),
        "total_amount":     total_amt,
        "status":           pipeline_result.get("status", "ok"),
        "confidence":       document_confidence,
        "audit_results":    audit_results if isinstance(audit_results, dict) else {},
        "line_items":       clean_items,
        "line_items_audit": _build_line_item_audit_view(clean_items, audit_results, document_confidence),
        "quality_assessment": pipeline_result.get("quality_assessment"),
        "image_url":        f"/static/temp_previews/{filename}",
    }
    try:
        from src.rag.financial_analyst import generate_financial_audit_report
        analyst_report = generate_financial_audit_report(flat_out)
        flat_out["analyst_summary"] = analyst_report.get("executive_summary", "")
        flat_out["analyst_report"] = analyst_report
    except Exception:
        flat_out["analyst_summary"] = ""
    return flat_out


def _safe_cast_to_numeric(val, default=0):
    """
    Safely cast string representations of money (with separators, symbols) into numeric types.
    Handles '1.080.000 ₫', '1,000,000 VND', '', None gracefully.
    """
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return val
    if isinstance(val, str):
        # Clean string: remove dots, commas, spaces, and currency symbols
        cleaned = val.replace('.', '').replace(',', '').replace('đ', '').replace('₫', '').replace('VND', '').strip()
        if not cleaned:
            return default
        try:
            return float(cleaned) if '.' in val or ',' in val else int(cleaned)
        except ValueError:
            return default
    return default


def _safe_cast_to_numeric_v2(val, default=0):
    """More defensive numeric coercion for dashboard rendering."""
    if val is None:
        return default
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, float)):
        return val
    if isinstance(val, str):
        raw = val.strip()
        if not raw or raw.lower() in {"none", "null", "nan", "n/a"}:
            return default

        cleaned = (
            raw.replace("VND", "")
               .replace("vnd", "")
               .replace("Ä‘", "")
               .replace("đ", "")
               .replace("â‚«", "")
               .replace("₫", "")
               .replace(" ", "")
        )
        if not cleaned:
            return default

        if "." in cleaned and "," in cleaned:
            if cleaned.rfind(",") > cleaned.rfind("."):
                cleaned = cleaned.replace(".", "").replace(",", ".")
            else:
                cleaned = cleaned.replace(",", "")
        elif "," in cleaned:
            comma_parts = cleaned.split(",")
            if len(comma_parts) == 2 and len(comma_parts[1]) <= 2:
                cleaned = cleaned.replace(",", ".")
            else:
                cleaned = cleaned.replace(",", "")
        elif "." in cleaned:
            dot_parts = cleaned.split(".")
            if len(dot_parts) >= 2 and all(part.isdigit() for part in dot_parts) and all(len(part) == 3 for part in dot_parts[1:]):
                cleaned = "".join(dot_parts)

        try:
            numeric = float(cleaned)
            if numeric.is_integer():
                return int(numeric)
            return numeric
        except ValueError:
            return default
    return default


@app.template_filter("safe_currency")
def safe_currency_filter_v2(val):
    """Render VND-like amounts safely for dashboard templates."""
    try:
        numeric_value = _safe_cast_to_numeric_v2(val, default=0)
        return f"{int(round(float(numeric_value))):,}".replace(",", ".")
    except (ValueError, TypeError, OverflowError):
        if val in (None, "", "None", "null"):
            return "0"
        return str(val)


def _dashboard_default_summary() -> dict:
    return {
        "count_total": 0,
        "count_gtgt": 0,
        "count_banhang": 0,
        "grand_total": 0,
        "total_vat": 0,
        "chart_timeline": [],
    }


def _normalize_dashboard_item(item: Any) -> dict:
    item = item if isinstance(item, dict) else {}
    return {
        "filename": item.get("filename") or "",
        "raw_json": item.get("raw_json") or "{}",
        "low_conf_count": int(_safe_cast_to_numeric_v2(item.get("low_conf_count"), default=0) or 0),
        "field_warnings": item.get("field_warnings") if isinstance(item.get("field_warnings"), dict) else {},
        "invoice_type": item.get("invoice_type") or "BAN_HANG",
        "invoice_date": item.get("invoice_date") or "",
        "invoice_number": item.get("invoice_number") or "",
        "vendor_name": item.get("vendor_name") or "Khong xac dinh",
        "buyer_name": item.get("buyer_name") or "Khong xac dinh",
        "vendor_tax_id": item.get("vendor_tax_id") or "",
        "buyer_tax_id": item.get("buyer_tax_id") or "",
        "net_amount": _safe_cast_to_numeric_v2(item.get("net_amount"), default=0),
        "vat_amount": _safe_cast_to_numeric_v2(item.get("vat_amount"), default=0),
        "total_amount": _safe_cast_to_numeric_v2(item.get("total_amount"), default=0),
        "status": item.get("status") or "ok",
        "confidence": _safe_cast_to_numeric_v2(item.get("confidence"), default=0),
        "line_items": item.get("line_items") if isinstance(item.get("line_items"), list) else [],
        "line_items_audit": item.get("line_items_audit") if isinstance(item.get("line_items_audit"), list) else [],
        "audit_results": item.get("audit_results") if isinstance(item.get("audit_results"), dict) else {},
        "image_url": item.get("image_url") or "",
    }


def _normalize_dashboard_results(results: Any) -> List[dict]:
    if not isinstance(results, list):
        return []
    return [_normalize_dashboard_item(item) for item in results]


def _aggregate_batch(results: list) -> dict:
    """Tống hợp thống kê cho Dashboard Chart.js an toàn."""
    grand_total = 0
    total_vat = 0
    timeline_map: dict = {}
    
    count_gtgt = 0
    count_banhang = 0

    for r in results:
        try:
            # 1. Graceful isolated extraction per invoice
            raw_total = r.get("total_amount", 0)
            raw_vat = r.get("vat_amount", 0)
            
            # Sanitization
            clean_total = _safe_cast_to_numeric_v2(raw_total)
            clean_vat = _safe_cast_to_numeric_v2(raw_vat)
            
            # Aggregation
            grand_total += clean_total
            total_vat += clean_vat
            
            # Type classification
            if r.get("invoice_type") == "GTGT":
                count_gtgt += 1
            else:
                count_banhang += 1

            # Timeline extraction
            date = r.get("invoice_date") or "Unknown"
            if not date or date in ("None", "null", ""):
                date = "Unknown"
            timeline_map[date] = timeline_map.get(date, 0) + clean_total
            
        except Exception as e:
            # Localized isolation: log error but continue processing the rest of the batch
            logger.warning(f"Failed to aggregate invoice {r.get('filename', 'Unknown')}: {e}")

    return {
        "count_total":   len(results),
        "count_gtgt":    count_gtgt,
        "count_banhang": count_banhang,
        "grand_total":   grand_total,
        "total_vat":     total_vat,
        "chart_timeline": [
            {"date": d, "total": timeline_map[d]}
            for d in sorted(k for k in timeline_map if k != "Unknown")
        ],
    }


@app.route("/extract-multi", methods=["POST"])
@requires_model
def extract_multi():
    """
    Upload nhi   u    nh/PDF c ng l c -> tr ch xu   t t   ng file ->
    tr    v    trang k   t qu    (kh ng ph   i dashboard, kh ng c  chart).
    """
    if not LOCAL_AI_AVAILABLE:
        return _local_ai_unavailable_response()
    req_id = getattr(g, "request_id", "-")
    files  = request.files.getlist("files")
    if not files:
        return jsonify({"error": "Kh ng c  file n o        c upload."}), 400

    results = []
    errors  = []

    for f in files[:20]:  # t   i   a 20 file m   t l   n
        if not f or not f.filename:
            continue
        filename    = f.filename
        image_bytes = f.read()

        # L  u    nh preview
        try:
            preview_path = PREVIEW_FOLDER / filename
            preview_path.write_bytes(image_bytes)
        except Exception:
            pass

        try:
            pipeline_result = run_full_pipeline(image_bytes, filename, logger, metrics)
            _save_extraction_json(filename, pipeline_result)
            flat = _flatten_result(pipeline_result, filename)
            results.append(flat)
            logger.info("MULTI | %s -> status=%s  total=%.0f",
                        filename, flat["status"], flat["total_amount"])
            # Task 2: Subtle delay between consecutive Gemini API dispatches
            time.sleep(1.5)
        except ValidationError as ve:
            errors.append({"filename": filename, "error": str(ve)})
        except Exception as exc:
            errors.append({"filename": filename, "error": str(exc)})
            logger.error("MULTI error | %s: %s", filename, exc, exc_info=True)

    if not results and errors:
        return jsonify({"error": "Kh ng tr ch xu   t        c file n o.", "details": errors}), 400

    return render_template("results_multi.html", results=results, errors=errors)


@app.route("/api/v1/extract-ajax", methods=["POST"])
@requires_model
def extract_ajax():
    """
    Asynchronous extraction endpoint for SPA web workspace.
    Accepts single or multi-file upload ('files' or 'file').
    Saves image preview and returns structured extraction + compliance audit JSON.
    """
    if not LOCAL_AI_AVAILABLE:
        return _local_ai_unavailable_response()
    req_id = getattr(g, "request_id", "-")
    files = request.files.getlist("files")
    if not files and "file" in request.files:
        files = [request.files["file"]]

    if not files or not files[0].filename:
        return jsonify({"success": False, "error": "Chưa có tệp nào được tải lên.", "request_id": req_id}), 400

    docs = []
    errors = []

    for f in files[:20]:
        if not f or not f.filename:
            continue
        filename = f.filename
        image_bytes = f.read()
        file_ext = Path(filename).suffix.lower()

        safe_stem = Path(filename).stem.replace(" ", "_")
        preview_filename = f"{safe_stem}_{uuid.uuid4().hex[:6]}.png" if file_ext == ".pdf" else f"{safe_stem}_{uuid.uuid4().hex[:6]}{file_ext}"
        preview_path = PREVIEW_FOLDER / preview_filename

        try:
            if file_ext == ".pdf":
                try:
                    import fitz
                    pdf_doc = fitz.open(stream=image_bytes, filetype="pdf")
                    if len(pdf_doc) > 0:
                        page = pdf_doc.load_page(0)
                        pix = page.get_pixmap(dpi=150)
                        pix.save(str(preview_path))
                except Exception as pdf_err:
                    logger.warning("PDF preview error: %s", pdf_err)
            else:
                preview_path.write_bytes(image_bytes)
        except Exception as save_err:
            logger.warning("Could not save preview for %s: %s", filename, save_err)

        try:
            pipeline_result = run_full_pipeline(image_bytes, filename, logger, metrics)
            _save_extraction_json(filename, pipeline_result)
            flat = _flatten_result(pipeline_result, filename)
            flat["image_url"] = f"/static/temp_previews/{preview_filename}"
            flat["original_filename"] = filename
            safe_raw = json.loads(json.dumps(pipeline_result, default=str))

            docs.append({
                "filename": filename,
                "preview_url": f"/static/temp_previews/{preview_filename}",
                "data": flat,
                "raw": safe_raw
            })
            logger.info("AJAX extract OK | %s -> total=%.0f", filename, flat.get("total_amount", 0))
        except ValidationError as ve:
            errors.append({"filename": filename, "error": str(ve)})
        except Exception as exc:
            logger.error("AJAX extraction error for %s: %s", filename, exc, exc_info=True)
            errors.append({"filename": filename, "error": str(exc)})

    if not docs and errors:
        return jsonify({"success": False, "error": errors[0]["error"], "details": errors}), 400

    return jsonify({
        "success": True,
        "request_id": req_id,
        "count": len(docs),
        "documents": docs,
        "errors": errors
    })


#                                                                                                                                                                                                       
# UI     ZIP Batch Upload -> Dashboard
#                                                                                                                                                                                                       
@app.route("/upload-zip", methods=["POST"])
@requires_model
def upload_zip():
    """
    Upload file ZIP ch   a c c    nh h a     n (VD: h a     n th ng) ->
    tr ch xu   t t   ng    nh -> render Dashboard v   i Chart.js.
    """
    if "file" not in request.files:
        return jsonify({"error": "Thi   u file ZIP."}), 400

    job_id = request.form.get("job_id") or request.args.get("job_id") or str(uuid.uuid4())
    zip_file = request.files["file"]
    if not zip_file or not zip_file.filename:
        return jsonify({"error": "Tên file rỗng."}), 400

    # Initialize status
    job_manager.set_job(job_id, {
        "total": 0,
        "processed": 0,
        "current_file": "Initializing...",
        "start_time": time.time(),
        "status": "processing"
    })
    logger.info("[ZIP] Started Job ID: %s", job_id)

    # D   n preview c  
    for old in PREVIEW_FOLDER.iterdir():
        try:
            if old.is_file(): old.unlink()
        except Exception:
            pass

    # Read bytes BEFORE starting thread
    try:
        z_bytes = zip_file.read()
    except Exception as e:
        job_manager.update_job(job_id, "status", "failed")
        return jsonify({"error": f"Failed to read file: {e}"}), 400

    def _process_zip(zip_data: bytes):
        try:
            results = []
            errors  = []
            from io import BytesIO
            with zipfile.ZipFile(BytesIO(zip_data), "r") as zf:
                image_entries = [
                    name for name in zf.namelist()
                    if name.lower().endswith((".png", ".jpg", ".jpeg"))
                    and not name.startswith("__MACOSX")
                ][:20]

                if not image_entries:
                    job_manager.update_job(job_id, "status", "failed")
                    return

                job_manager.update_job(job_id, "total", len(image_entries))
                
                for entry in image_entries:
                    clean_name = Path(entry).name
                    if not clean_name: continue
                    job_manager.update_job(job_id, "current_file", clean_name)
                    
                    try:
                        img_bytes = zf.read(entry)
                        pipeline_result = run_full_pipeline(img_bytes, clean_name, logger, metrics)
                        pipeline_result["audit_results"] = reconcile_invoice_data(pipeline_result)
                        _save_extraction_json(clean_name, pipeline_result)
                        flat = _flatten_result(pipeline_result, clean_name)
                        results.append(flat)
                        
                        curr = job_manager.get_job(job_id)
                        job_manager.update_job(job_id, "processed", curr.get("processed", 0) + 1)
                        # Task 2: Subtle delay between consecutive Gemini API dispatches
                        time.sleep(1.5)
                    except Exception:
                        errors.append(f"{clean_name}: extraction error")
            
            summary = _build_dashboard_summary(results)
            job_manager.update_job(job_id, "status", "completed")
            job_manager.update_job(job_id, "results", results)
            job_manager.update_job(job_id, "summary", summary)
            job_manager.update_job(job_id, "audit_results", summary.get("audit_overview", {}))
            job_manager.update_job(job_id, "errors", errors)
            
        except Exception as e:
            logger.error(f"ZIP background task failed: {e}", exc_info=True)
            job_manager.update_job(job_id, "status", "failed")

    # Start the worker thread
    threading.Thread(target=_process_zip, args=(z_bytes,), daemon=True).start()
    return jsonify({"job_id": job_id, "status": "processing"})


@app.route("/dashboard/<job_id>")
def view_dashboard(job_id):
    job = job_manager.get_job(job_id)
    if not job or job.get("status") != "completed":
        return "Job not found or not completed", 404

    results = _normalize_dashboard_results(job.get("results", []))
    summary = job.get("summary") if isinstance(job.get("summary"), dict) else _build_dashboard_summary(results)

    return render_template(
        "dashboard.html",
        details=results,
        summary=summary,
        job_id=job_id,
        errors=job.get("errors", []) if isinstance(job.get("errors"), list) else [],
    )


# ──────────────────────────────────────────────────────────────────────────────
# ENTERPRISE EXTENSION ENDPOINTS (Sprint 2)
# ──────────────────────────────────────────────────────────────────────────────

@app.route("/api/v1/mst-lookup", methods=["GET"])
@rate_limited
def api_mst_lookup():
    """
    Tra cứu mã số thuế doanh nghiệp Việt Nam.
    Chấp nhận tham số query 'mst' và tùy chọn 'name' để validate trùng khớp tên.
    """
    mst = request.args.get("mst", "").strip()
    name = request.args.get("name", "").strip()
    if not mst:
        return jsonify({"success": False, "error": "Missing query parameter 'mst'"}), 400

    if not mst_lookup_service:
        return jsonify({"success": False, "error": "MST Lookup Service is not initialized."}), 503

    try:
        if name:
            res = mst_lookup_service.validate_against_invoice(mst, invoice_seller_name=name)
        else:
            res = mst_lookup_service.lookup(mst).to_dict()
        return jsonify({"success": True, "data": res})
    except Exception as exc:
        logger.error("[API MST] Error: %s", exc)
        return jsonify({"success": False, "error": str(exc)}), 500


@app.route("/api/v1/check-duplicate", methods=["POST"])
@rate_limited
def api_check_duplicate():
    """
    Kiểm tra hóa đơn trùng lặp dựa trên MST, số HĐ, ngày HĐ và tổng tiền.
    Body JSON:
    {
        "seller_mst": "...",
        "invoice_number": "...",
        "invoice_date": "...",
        "total_amount": 123456.0,
        "seller_name": "..." (tùy chọn)
    }
    """
    if not duplicate_detector:
        return jsonify({"success": False, "error": "Duplicate Detector Service is not initialized."}), 503

    data = request.get_json(silent=True) or {}
    try:
        res = duplicate_detector.check(data)
        return jsonify({"success": True, "data": res.to_dict()})
    except Exception as exc:
        logger.error("[API DUP] Error: %s", exc)
        return jsonify({"success": False, "error": str(exc)}), 500


@app.route("/api/v1/parse-hddt-xml", methods=["POST"])
@rate_limited
def api_parse_hddt_xml():
    """
    Parse file XML Hóa đơn Điện tử (HĐĐT) theo Thông tư 78/2021/TT-BTC.
    """
    uid = getattr(g, "request_id", str(uuid.uuid4()))
    if "file" not in request.files:
        return jsonify({"success": False, "error": "No file part", "request_id": uid}), 400

    file = request.files["file"]
    if file.filename == "":
        return jsonify({"success": False, "error": "No selected file", "request_id": uid}), 400

    if not file.filename.lower().endswith(".xml"):
        return jsonify({"success": False, "error": "Only XML files are supported for HĐĐT parsing", "request_id": uid}), 400

    try:
        xml_bytes = file.read()
        from src.services import HDDTXMLParser
        parser = HDDTXMLParser()
        invoice_obj = parser.parse_bytes(xml_bytes)
        result = invoice_obj.to_invoice_json()
        
        # Bổ sung validation của B1 & B2 luôn để đồng bộ
        seller_mst = result.get("seller", {}).get("tax_code", {}).get("value", "")
        validation = {
            "errors": [],
            "warnings": [],
            "info": []
        }
        
        # 1. MST Lookup
        if mst_lookup_service and seller_mst:
            try:
                seller_name = result.get("seller", {}).get("name", {}).get("value", "")
                val_res = mst_lookup_service.validate_against_invoice(seller_mst, seller_name)
                result["_mst_lookup"] = val_res
                for w in val_res.get("warnings", []):
                    validation["warnings"].append(w)
            except Exception as e:
                logger.error("[XML API MST] lookup error: %s", e)
                
        # 2. Duplicate detection
        if duplicate_detector:
            try:
                flat_data = {
                    "seller_mst": seller_mst,
                    "invoice_number": result.get("invoice", {}).get("invoice_number", {}).get("value", ""),
                    "invoice_date": result.get("invoice", {}).get("date", {}).get("value", ""),
                    "total_amount": result.get("invoice", {}).get("total_amount", {}).get("value", 0.0),
                    "seller_name": result.get("seller", {}).get("name", {}).get("value", "")
                }
                dup_res, _hash = duplicate_detector.check_and_register(flat_data, invoice_id=uid)
                result["_duplicate"] = dup_res.to_dict()
                if dup_res.is_duplicate:
                    validation["warnings"].append(f"⚠️ Phát hiện trùng lặp ({dup_res.severity}): {dup_res.reason}")
            except Exception as e:
                logger.error("[XML API DUP] check error: %s", e)
        
        result["_validation"] = validation
        result["status"] = "success"
        result["metadata"] = {
            "filename": file.filename,
            "processed_duration_ms": 10.0, # XML parsing is instant
            "timestamp": datetime.now().isoformat(),
            "request_id": uid,
            "engine": "hddt_xml_parser"
        }
        
        # Persist to json folder like regular extraction
        _save_extraction_json(file.filename, result)
        
        return jsonify(result)
    except Exception as exc:
        logger.error("[API XML] Error: %s", exc)
        return jsonify({"success": False, "error": str(exc), "request_id": uid}), 500


@app.route("/api/v1/export/misa", methods=["POST"])
@rate_limited
def api_export_misa():
    """
    Xuất danh sách hóa đơn JSON sang Excel/CSV chuẩn MISA SME import template.
    Body JSON:
    [
        { ...invoice_data_1... },
        { ...invoice_data_2... }
    ]
    Hoặc một object duy nhất: { ...invoice_data... }
    """
    try:
        body = request.get_json(silent=True)
        if not body:
            return jsonify({"success": False, "error": "Request body must be a valid JSON array or object."}), 400

        invoices = body if isinstance(body, list) else [body]
        from src.services.misa_exporter import MISAExporter
        exporter = MISAExporter()
        
        try:
            excel_bytes = exporter.export_batch(invoices)
            
            is_csv = excel_bytes.startswith(b"\xef\xbb\xbf") or excel_bytes.startswith(b"\"Ng\xc3\xa0y") or excel_bytes.startswith(b"Ng\xc3\xa0y")
            mimetype = "text/csv" if is_csv else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ext = "csv" if is_csv else "xlsx"
            
            output = BytesIO(excel_bytes)
            return send_file(
                output,
                as_attachment=True,
                download_name=f"misa_import_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{ext}",
                mimetype=mimetype
            )
        except Exception as export_err:
            logger.error("[API MISA Export] failed: %s", export_err)
            return jsonify({"success": False, "error": f"Failed to export data: {export_err}"}), 500
            
    except Exception as exc:
        logger.error("[API MISA] Error: %s", exc)
        return jsonify({"success": False, "error": str(exc)}), 500


@app.route("/api/v1/export/vat-report", methods=["POST"])
@rate_limited
def api_export_vat_report():
    """
    Xuất danh sách hóa đơn sang Bảng kê hóa đơn, chứng từ hàng hóa, dịch vụ mua vào nội bộ.
    Body JSON:
    {
        "invoices": [ { ... }, { ... } ],
        "company_name": "...",       (tùy chọn)
        "company_mst": "...",        (tùy chọn)
        "period_type": "month|quarter", (tùy chọn)
        "period_value": 1..12,       (tùy chọn)
        "period_year": 2026          (tùy chọn)
    }
    """
    try:
        body = request.get_json(silent=True) or {}
        invoices = body.get("invoices", []) if isinstance(body, dict) else []
        if not isinstance(invoices, list) or not invoices or not all(isinstance(inv, dict) for inv in invoices):
            return jsonify({"success": False, "error": "Missing or empty 'invoices' array"}), 400

        # Imported payloads carry invoice facts, not verified reconciliation results.
        server_fields = {
            "rule_evaluation", "bank_payment_confirmed", "has_bank_payment",
            "non_cash_verified", "is_tt219_cleared", "bank_transaction_id", "reconcile_status",
        }
        invoices = [{key: value for key, value in inv.items() if key not in server_fields} for inv in invoices]

        company_name = body.get("company_name", "CÔNG TY TNHH HỆ THỐNG KẾ TOÁN ENTERPRISE")
        company_mst = body.get("company_mst", "0109999999")
        period_type = body.get("period_type", "month")
        period_value = int(body.get("period_value") or datetime.now().month)
        period_year = int(body.get("period_year") or datetime.now().year)

        from src.services.vat_report import VATReportGenerator
        generator = VATReportGenerator(mst_lookup_service=mst_lookup_service)
        
        try:
            excel_bytes = generator.generate_xlsx(
                invoices=invoices,
                company_name=company_name,
                company_mst=company_mst,
                period_type=period_type,
                period_value=period_value,
                period_year=period_year
            )
            
            is_csv = excel_bytes.startswith(b"\xef\xbb\xbf") or excel_bytes.startswith(b"\"STT") or excel_bytes.startswith(b"STT")
            mimetype = "text/csv" if is_csv else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ext = "csv" if is_csv else "xlsx"
            
            output = BytesIO(excel_bytes)
            return send_file(
                output,
                as_attachment=True,
                download_name=f"bang_ke_mua_vao_noi_bo_{period_year}_{period_value:02d}.{ext}",
                mimetype=mimetype
            )
        except Exception as export_err:
            logger.error("[API VAT Export] failed: %s", export_err)
            return jsonify({"success": False, "error": f"Failed to generate report: {export_err}"}), 500
            
    except Exception as exc:
        logger.error("[API VAT] Error: %s", exc)
        return jsonify({"success": False, "error": str(exc)}), 500


#                                                                                                                                                                                                       
# Swagger UI
#                                                                                                                                                                                                       
SWAGGER_SPEC = {
    "openapi": "3.0.0",
    "info": {
        "title":       "Invoice Extraction API",
        "version":     "1.0.0",
        "description": "Phase 7 & 8     LayoutLMv3 Vietnamese invoice field extraction (triple-model)",
    },
    "paths": {
        "/api/v1/extract": {
            "post": {
                "summary": "Extract invoice fields (synchronous)",
                "requestBody": {
                    "required": True,
                    "content": {
                        "multipart/form-data": {
                            "schema": {
                                "type": "object",
                                "properties": {"file": {"type": "string", "format": "binary"}},
                                "required": ["file"],
                            }
                        }
                    },
                },
                "responses": {
                    "200": {"description": "Extraction result"},
                    "400": {"description": "Validation error"},
                    "422": {"description": "Pipeline error"},
                    "429": {"description": "Rate limit exceeded"},
                    "500": {"description": "Server error"},
                    "503": {"description": "Model not ready"},
                },
            }
        },
        "/api/v1/extract/async": {
            "post": {
                "summary": "Submit async extraction job",
                "requestBody": {
                    "required": True,
                    "content": {
                        "multipart/form-data": {
                            "schema": {
                                "type": "object",
                                "properties": {"file": {"type": "string", "format": "binary"}},
                                "required": ["file"],
                            }
                        }
                    },
                },
                "responses": {
                    "202": {"description": "Job submitted"},
                    "400": {"description": "Validation error"},
                    "503": {"description": "Queue full"},
                },
            }
        },
        "/api/v1/jobs/{job_id}": {
            "get": {
                "summary": "Poll async job result",
                "parameters": [
                    {"name": "job_id", "in": "path", "required": True, "schema": {"type": "string"}}
                ],
                "responses": {
                    "200": {"description": "Job object"},
                    "404": {"description": "Job not found or expired"},
                },
            }
        },
        "/api/v1/health":  {"get": {"summary": "Liveness probe"}},
        "/api/v1/ready":   {"get": {"summary": "Readiness probe"}},
        "/api/v1/metrics": {"get": {"summary": "Runtime metrics"}},
    },
}


@app.route("/docs")
def swagger_ui():
    spec_json = json.dumps(SWAGGER_SPEC)
    html = f"""<!DOCTYPE html>
<html>
<head>
  <title>Invoice API Docs</title>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="stylesheet"
        href="https://cdnjs.cloudflare.com/ajax/libs/swagger-ui/5.17.14/swagger-ui.min.css"/>
</head>
<body>
<div id="swagger-ui"></div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/swagger-ui/5.17.14/swagger-ui-bundle.min.js"></script>
<script>
SwaggerUIBundle({{
  spec: {spec_json},
  dom_id: '#swagger-ui',
  deepLinking: true,
  layout: 'BaseLayout',
}});
</script>
</body>
</html>"""
    return html, 200, {"Content-Type": "text/html"}


#                                                                                                                                                                                                          
# 12.  GLOBAL  ERROR  HANDLERS
#                                                                                                                                                                                                          
def _wants_json():
    return (
        request.path.startswith("/api/")
        or request.is_json
        or "application/json" in request.headers.get("Accept", "")
    )

def _build_error_response(code: int, title: str, message: str):
    req_id = getattr(g, "request_id", "-")
    if _wants_json():
        return jsonify({
            "success": False,
            "error": {
                "code": code,
                "title": title,
                "message": message,
                "request_id": req_id
            }
        }), code
    return render_template("error.html", code=code, title=title, message=message, request_id=req_id), code

@app.errorhandler(400)
def err_400(e):
    msg = getattr(e, "description", str(e))
    return _build_error_response(400, "Yêu cầu không hợp lệ", msg)

@app.errorhandler(403)
def err_403(e):
    msg = getattr(e, "description", str(e))
    return _build_error_response(403, "Truy cập bị từ chối", msg)

@app.errorhandler(404)
def err_404(e):
    return _build_error_response(404, "Không tìm thấy tài nguyên", "Đường dẫn hoặc tài nguyên yêu cầu không tồn tại.")

@app.errorhandler(405)
def err_405(e):
    return _build_error_response(405, "Phương thức không được hỗ trợ", "Phương thức HTTP không hợp lệ cho tài nguyên này.")

@app.errorhandler(409)
def err_409(e):
    msg = getattr(e, "description", str(e))
    return _build_error_response(409, "Xung đột phiên bản", msg)

@app.errorhandler(413)
def err_413(e):
    mb = Config.MAX_UPLOAD_BYTES // 1_048_576
    return _build_error_response(413, "Tệp quá lớn", f"Dung lượng tệp tải lên vượt quá giới hạn tối đa ({mb} MB).")

@app.errorhandler(500)
def err_500(e):
    logger.error("Unhandled 500: %s", e, exc_info=True)
    return _build_error_response(500, "Lỗi máy chủ nội bộ", "Đã xảy ra sự cố trong quá trình xử lý. Hệ thống đã ghi nhận lỗi an toàn.")

@app.errorhandler(Exception)
def unhandled_exception(e):
    logger.error("Global unhandled exception caught: %s", e, exc_info=True)
    return _build_error_response(500, "Lỗi máy chủ nội bộ", "Hệ thống gặp sự cố không mong muốn. Vui lòng thử lại sau.")


#                                                                                                                                                                                                          
# 13.  STARTUP
#                                                                                                                                                                                                          
def _warmup_model():
    try:
        logger.info("- Warming up models in background thread...")
        ModelManager.get().load(logger)
        logger.info("     All 3 models warm     ready to serve!")
    except Exception as exc:
        logger.error("    Background model warmup FAILED: %s", exc)


if __name__ == "__main__":
    banner = f"""
                                                                                                                                                                       --
           Invoice Extraction API       Phase 7 & 8             
                                                                                                                                                                        
     Header : {Path(Config.MODEL_PATH_HEADER).name:<41}   
     Table  : {Path(Config.MODEL_PATH_TABLE).name:<41}   
     Footer : {Path(Config.MODEL_PATH_FOOTER).name:<41}   
     Device : {Config.DEVICE:<41}   
     Rate   : {str(Config.RATE_LIMIT_RPM) + ' req/min per IP':<41}   
                                                                                                                                                                        
     UI      http://localhost:{Config.PORT}/                       
     Sync    POST /api/v1/extract                           
     Async   POST /api/v1/extract/async                     
     Docs    http://localhost:{Config.PORT}/docs                   
     Health  http://localhost:{Config.PORT}/api/v1/health          
     Metrics http://localhost:{Config.PORT}/api/v1/metrics         
                                                                                                                                                                        """
    try:
        print(banner)
    except UnicodeEncodeError:
        # Fallback for Windows CP1252 consoles
        print("--- INVOICE OCR SERVER STARTING ---")

    threading.Thread(target=_warmup_model, daemon=True).start()

    DEBUG = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    PORT  = int(os.getenv("PORT", 5000))

    if DEBUG:
        print("\n[DEBUG MODE] Starting Flask server...")
        app.run(host="0.0.0.0", port=PORT, debug=True, use_reloader=False)
    else:
        # BUG 4: Production-ready server (Waitress for Windows)
        try:
            from waitress import serve
            print(f"\n[PROD MODE] Starting Waitress server on port {PORT}...")
            serve(app, host="0.0.0.0", port=PORT, threads=8)
        except ImportError:
            print("\n[WARN] Waitress not installed. Falling back to Flask (NOT FOR PRODUCTION).")
            app.run(host="0.0.0.0", port=PORT, threaded=True)
