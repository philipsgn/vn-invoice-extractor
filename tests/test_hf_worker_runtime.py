"""Offline probes for the HF process boundary and network-free OCR config.

Extract only the named functions from the real deployment source so the tests
can run in lightweight CI without importing CUDA, Gradio or PaddleOCR.
"""
import ast
import asyncio
import json
import logging
import os
import sys
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_paddle_predictor_is_owned_by_current_process_and_thread(monkeypatch):
    # ZeroGPU executors can destroy a thread and reuse its numeric ID for a new
    # task. Identity must follow the Thread object, not get_ident().
    execution_thread = [object()]
    fake_threading = types.ModuleType("threading")
    fake_threading.get_ident = lambda: 42
    fake_threading.current_thread = lambda: execution_thread[0]
    monkeypatch.setitem(sys.modules, "threading", fake_threading)
    calls = []
    module = types.ModuleType("paddleocr")
    module.PaddleOCR = lambda **kwargs: calls.append(kwargs) or types.SimpleNamespace(ocr=lambda *a, **k: [])
    monkeypatch.setitem(sys.modules, "paddleocr", module)
    namespace = {"Any": object}
    init = _load_function(ROOT / "src/run_ocr.py", "_init_paddleocr", namespace, "OCRRunner")
    owner = types.SimpleNamespace(verbose=False)
    predictor = init(owner, "en", False)
    assert calls[0]["enable_mkldnn"] is False
    assert calls[0]["cpu_threads"] == 2
    assert owner._paddle_owner == (os.getpid(), execution_thread[0])
    import numpy as np
    namespace = {"np": np, "List": list, "DetectedLine": object}
    detect = _load_function(ROOT / "src/run_ocr.py", "detect_text_paddleocr", namespace, "OCRRunner")
    owner._paddle = predictor
    owner._paddle_owner = (-1, -1)
    owner._paddle_options = ("en", False)
    rebuilds = []
    def rebuild(*args):
        rebuilds.append(args)
        return init(owner, *args)
    owner._init_paddleocr = rebuild
    assert detect(owner, np.zeros((10, 10, 3), dtype=np.uint8)) == []
    assert rebuilds == [("en", False)]
    assert detect(owner, np.zeros((10, 10, 3), dtype=np.uint8)) == []
    assert len(rebuilds) == 1
    execution_thread[0] = object()
    assert detect(owner, np.zeros((10, 10, 3), dtype=np.uint8)) == []
    assert len(rebuilds) == 2


def test_rule_anchors_ignore_form_number_and_read_percent_before_dash():
    from src.rules.heuristic_anchor_refiner import HeuristicAnchorRefiner as Refiner
    lines = Refiner.assemble_lines(
        ["Mẫu số: 1", "Ký hiệu: C26TAA", "Số: 0000101", "Thuế suất GTGT: 10% — Tiền thuế GTGT: 300.000"],
        [[150, 260, 300, 280], [350, 260, 550, 280], [650, 260, 850, 280], [50, 700, 900, 720]],
    )
    assert Refiner._extract_invoice_number(lines)["raw_number"] == "0000101"
    assert Refiner._extract_footer_summary(lines)["vat_rate"] == "10%"


def test_ocr_rules_startup_never_prewarms_layout_models(monkeypatch):
    import inference.web_app.app as app_module
    monkeypatch.setenv("VNEXTRACT_EXTRACTION_BACKEND", "ocr_rules")

    def forbidden(*args):
        raise AssertionError("LayoutLMv3 must not be inspected or loaded in OCR/rules mode")

    loaded = []
    manager = types.SimpleNamespace(
        _ready=False, _init_lock=threading.Lock(), _init_error=None,
        _load_components=lambda log: loaded.append("ocr_and_rule_engine"),
        has_all_in_one_model=forbidden, _ensure_all_in_one=forbidden,
        _ensure_header=forbidden, _ensure_table=forbidden, _ensure_footer=forbidden,
    )
    app_module.ModelManager.load(manager, logging.getLogger(__name__))
    assert loaded == ["ocr_and_rule_engine"]
    assert manager._ready is True


def test_ocr_rules_stage3_and_direct_model_guard(monkeypatch):
    import inference.web_app.app as app_module
    monkeypatch.setenv("VNEXTRACT_EXTRACTION_BACKEND", "ocr_rules")
    def forbidden(*args, **kwargs):
        raise AssertionError("A disabled checkpoint loader was reached")
    monkeypatch.setattr(app_module, "LayoutLMv3Processor", types.SimpleNamespace(from_pretrained=forbidden))
    monkeypatch.setattr(app_module, "LayoutLMv3ForTokenClassification", types.SimpleNamespace(from_pretrained=forbidden))
    manager = types.SimpleNamespace(_lazy_lock=threading.Lock(), _all_in_one_model=None)
    with pytest.raises(RuntimeError, match="disabled"):
        app_module.ModelManager._ensure_all_in_one(manager)
    result = app_module.stage3_inference(manager, None, ["source", "text"], [[0, 0, 1, 1]] * 2, logging.getLogger(__name__))
    assert result == (["O", "O"], [0.0, 0.0], ["O", "O"], [0.0, 0.0], ["O", "O"], [0.0, 0.0], [])


def test_ocr_rules_flatten_preserves_tax_and_backend_provenance():
    import inference.web_app.app as app_module
    field = lambda value: {"value": value, "confidence": 0.7}
    source = {
        "extraction_engine": "ocr_rules", "document_confidence": 0.7,
        "invoice": {"number": field("0000101"), "date": field("2026-11-10"),
                    "subtotal": field(3000000), "vat_amount": field(300000),
                    "total_amount": field(3300000), "vat_rate": field("10%"), "payment_method": field("TM")},
        "items": [{"name": field("Paper"), "quantity": field(5), "unit_price": field(400000),
                   "total": field(2000000), "line_tax": field(200000), "vat_rate": field("10%")}],
    }
    flat = app_module._flatten_result(source, "synthetic.jpg")
    assert flat["extraction_engine"] == "ocr_rules"
    assert flat["vat_rate"] == "10%"
    assert flat["payment_method"] == "TM"
    assert flat["line_items"][0]["vat_amount"] == 200000


def test_ocr_rules_postprocessor_extracts_source_text_without_layout_model(monkeypatch):
    import inference.web_app.app as app_module
    from scripts.eval_ocr_synthetic_holdout import _render_synthetic_pdf
    from src.pipeline.pdf_fastpath import extract_digital_pdf_pages
    from src.services.hddt_xml_parser import HDDTXMLParser
    monkeypatch.setenv("VNEXTRACT_EXTRACTION_BACKEND", "ocr_rules")
    sample = ROOT / "data/samples/golden_test_set/01_hd_gtgt_hop_le_duoi_5tr.xml"
    invoice = HDDTXMLParser().parse_bytes(sample.read_bytes())
    words, boxes = extract_digital_pdf_pages(_render_synthetic_pdf(invoice, "layout_a_standard"))[0]
    manager = app_module.ModelManager()
    labels = app_module.stage3_inference(manager, None, words, boxes, logging.getLogger(__name__))
    result = app_module.stage4_postprocess(manager, words, boxes, *labels[:6], logging.getLogger(__name__), sw_items=labels[6])
    flat = app_module._flatten_result(result, "synthetic.pdf")
    assert flat["invoice_number"] == "0000101"
    assert flat["vendor_tax_id"] == "0312345678"
    assert flat["net_amount"] == 3000000
    assert flat["vat_amount"] == 300000
    assert flat["total_amount"] == 3300000


def _load_function(path, name, namespace, owner=None):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    body = tree.body
    if owner:
        body = next(n for n in body if isinstance(n, ast.ClassDef) and n.name == owner).body
    node = next(n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    node.decorator_list = []
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), str(path), "exec"), namespace)
    return namespace[name]


def test_vietocr_default_config_uses_no_remote_loader(tmp_path, monkeypatch):
    source = ROOT / "configs/ocr/vgg_transformer.json"
    config_path = tmp_path / "configs/ocr/vgg_transformer.json"
    config_path.parent.mkdir(parents=True)
    config_path.write_bytes(source.read_bytes())
    weight = tmp_path / "models/vietocr/vgg_transformer.pth"
    weight.parent.mkdir(parents=True)
    weight.write_bytes(b"stub-only-config-test")

    class FakeCfg(dict):
        @staticmethod
        def load_config_from_name(_):
            raise AssertionError("Remote configuration loader must not be used")

    config_module = types.ModuleType("vietocr.tool.config")
    config_module.Cfg = FakeCfg
    predictor_module = types.ModuleType("vietocr.tool.predictor")
    predictor_module.Predictor = lambda cfg: cfg
    monkeypatch.setitem(sys.modules, "vietocr", types.ModuleType("vietocr"))
    monkeypatch.setitem(sys.modules, "vietocr.tool", types.ModuleType("vietocr.tool"))
    monkeypatch.setitem(sys.modules, "vietocr.tool.config", config_module)
    monkeypatch.setitem(sys.modules, "vietocr.tool.predictor", predictor_module)
    namespace = {"Path": Path, "json": json, "Any": object, "__file__": str(tmp_path / "src/run_ocr.py")}
    init = _load_function(ROOT / "src/run_ocr.py", "_init_vietocr", namespace, "OCRRunner")
    cfg = init(None, "vgg_transformer", False, "cpu")
    assert cfg["weights"] == str(weight)
    assert cfg["seq_modeling"] == "transformer"
    assert cfg["cnn"]["pretrained"] is False
    assert cfg["predictor"]["beamsearch"] is False
    weight.unlink()
    with pytest.raises(FileNotFoundError, match="weights"):
        init(None, "vgg_transformer", False, "cpu")


def test_hf_adapter_serializes_admission_and_fails_before_gpu_if_not_ready():
    active = 0
    maximum = 0
    state_lock = threading.Lock()

    def gpu_call(data, filename, consent):
        nonlocal active, maximum
        with state_lock:
            active += 1
            maximum = max(maximum, active)
        time.sleep(0.02)
        with state_lock:
            active -= 1
        return filename

    namespace = {"Any": object, "_image_runtime_error": None,
                 "_worker_dispatch_lock": threading.Lock(), "_flask_zero_gpu_pipeline": gpu_call}
    adapter = _load_function(ROOT / "deploy/hf_space_app.py", "_flask_pipeline_adapter", namespace)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda i: adapter(b"image", f"{i}.jpg"), range(3)))
    assert results == ["0.jpg", "1.jpg", "2.jpg"]
    assert maximum == 1
    namespace["_image_runtime_error"] = "missing local checkpoint"
    with pytest.raises(RuntimeError, match="IMAGE_RUNTIME_NOT_READY"):
        adapter(b"image", "blocked.jpg")


def test_worker_health_exposes_image_startup_failure():
    namespace = {"os": os, "_image_runtime_error": "OCR startup failed", "get_ai_worker_secret": lambda: "configured",
                 "flask_module": types.SimpleNamespace(_ocr_rules_backend_enabled=lambda: True)}
    health = _load_function(ROOT / "deploy/hf_space_app.py", "worker_health", namespace)
    assert health()["status"] == "degraded"
    assert health()["image_ready"] is False
    namespace["_image_runtime_error"] = None
    assert health()["status"] == "ok"
    assert health()["image_ready"] is True


def test_worker_rejects_images_when_degraded_but_keeps_xml_available():
    payload = {"job_id": "job-probe", "workspace_id": "ws-probe", "document_id": "doc-probe",
               "filename": "probe.jpg", "file_download_url": "https://example.invalid/file",
               "callback_url": "https://example.invalid/callback"}

    class Request:
        headers = {}

        async def body(self):
            return json.dumps(payload).encode()

    accepted = []
    namespace = {
        "Request": Request, "Path": Path, "_image_runtime_error": "missing local weights",
        "get_ai_worker_secret": lambda: "configured", "verify_signature": lambda *args: (True, "OK"),
        "HMAC_TIMESTAMP_HEADER": "timestamp", "HMAC_SIGNATURE_HEADER": "signature",
        "JSONResponse": lambda body, status_code: {"body": body, "status": status_code},
        "process_and_callback_async": lambda data, **kwargs: accepted.append(dict(data)),
    }
    endpoint = _load_function(ROOT / "deploy/hf_space_app.py", "worker_extract", namespace)
    blocked = asyncio.run(endpoint(Request()))
    assert blocked["status"] == 503
    assert blocked["body"]["error"]["code"] == "IMAGE_RUNTIME_NOT_READY"
    assert accepted == []
    payload["filename"] = "probe.xml"
    allowed = asyncio.run(endpoint(Request()))
    assert allowed["status"] == 202
    assert len(accepted) == 1


def test_stateless_orchestrator_does_not_hold_parent_inference_lock(monkeypatch):
    import inference.web_app.app as app_module
    from src.jobs.queue import inference_lock
    from src.pipeline.orchestrator import DocumentClassifier, PipelineOrchestrator

    def pipeline(*args, **kwargs):
        acquired = []

        def child_probe():
            ok = inference_lock.acquire(timeout=0.3)
            acquired.append(ok)
            if ok:
                inference_lock.release()

        child = threading.Thread(target=child_probe)
        child.start()
        child.join(timeout=1)
        assert acquired == [True], "Caller held a parent lock across the worker boundary"
        return {}

    monkeypatch.setattr(DocumentClassifier, "classify", lambda *args: ("invoice_image", 1))
    monkeypatch.setattr(app_module, "run_full_pipeline", pipeline)
    monkeypatch.setattr(app_module, "_flatten_result", lambda *args: {"invoice_number": "probe", "line_items": []})
    result = PipelineOrchestrator.extract_stateless_bytes("probe.jpg", b"probe")
    assert result["extraction"]["invoice_number"] == "probe"
