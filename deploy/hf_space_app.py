"""Gradio SDK host for the complete Flask VNExtract application on HF ZeroGPU.

The existing Flask application stays mounted at `/`, preserving its UI, auth,
API routes, cookies, and health endpoint. A small Gradio runtime panel is mounted at
`/_zerogpu` so the Space is a real Gradio SDK app and ZeroGPU can discover a
GPU-decorated event; document processing remains behind Flask auth/RBAC.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Any

# Keep OCR logs and error messages readable for Vietnamese text on Spaces.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# Clamp the process before importing ZeroGPU, torch, or the Flask application.
os.environ["OMP_NUM_THREADS"] = "2"
os.environ["MKL_NUM_THREADS"] = "2"
os.environ["OPENBLAS_NUM_THREADS"] = "2"
os.environ["NUMEXPR_NUM_THREADS"] = "2"
os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
os.environ.setdefault("VNEXTRACT_ENV", "production")
os.environ.setdefault("VNEXTRACT_AUTO_SEED", "0")
os.environ.setdefault("VNEXTRACT_EXTRACTION_BACKEND", "ocr_rules")
os.environ.setdefault("VNEXTRACT_DATA_DIR", "/data/vnextract")
os.environ["DEVICE"] = "cuda"
os.environ.setdefault("GRADIO_SERVER_PORT", "7860")

# ZeroGPU must patch torch before any application import loads torch.
import spaces

from src.data_paths import require_persistent_storage, validate_persistent_storage

if require_persistent_storage():
    validate_persistent_storage()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import torch

torch.set_num_threads(2)
try:
    if torch.get_num_interop_threads() != 2:
        torch.set_num_interop_threads(2)
except Exception:
    pass

import gradio as gr
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.wsgi import WSGIMiddleware

from inference.web_app import app as flask_module
from src.jobs.remote_worker import (
    HMAC_SIGNATURE_HEADER,
    HMAC_TIMESTAMP_HEADER,
    get_ai_worker_secret,
    process_and_callback_async,
    process_batch_and_callback_async,
    sanitize_worker_error,
    verify_signature,
)

# ZeroGPU expects model placement on CUDA during startup (CUDA emulation is
# active outside decorated calls). PaddleOCR itself remains CPU-backed.
model_manager = flask_module.ModelManager.get()
_image_runtime_error = None
try:
    model_manager.load(flask_module.logger)
except Exception as _load_err:
    _image_runtime_error = sanitize_worker_error(_load_err)
    flask_module.logger.warning(
        "ModelManager.load() skipped/partial on Space startup (%s); continuing with OCR/rule/XML/fastpath.",
        _load_err,
    )
_pipeline_impl = flask_module.run_full_pipeline
_worker_dispatch_lock = threading.Lock()


def _execute_pipeline(
    image_bytes: bytes,
    filename: str,
    log: Any = None,
    met: Any = None,
    enable_cloud_ai: bool = False,
) -> dict[str, Any]:
    return _pipeline_impl(
        image_bytes=image_bytes,
        filename=filename,
        log=log if log is not None else flask_module.logger,
        met=met if met is not None else flask_module.metrics,
        enable_cloud_ai=enable_cloud_ai,
    )


@spaces.GPU(duration=60)
def _flask_zero_gpu_pipeline(image_bytes: bytes, filename: str, enable_cloud_ai: bool = False) -> dict[str, Any]:
    """Run Flask extraction requests inside a scheduled ZeroGPU allocation."""
    return _execute_pipeline(image_bytes, filename, flask_module.logger, flask_module.metrics, enable_cloud_ai=enable_cloud_ai)


@spaces.GPU(duration=120)
def _flask_zero_gpu_batch_pipeline(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Run multiple extractions sequentially inside ONE ZeroGPU allocation to cut cold-start overhead."""
    from src.pipeline.orchestrator import PipelineOrchestrator

    outcomes: list[dict[str, Any]] = []
    for it in items:
        try:
            res = PipelineOrchestrator.extract_stateless_bytes(
                it["filename"],
                it["file_bytes"],
                enable_cloud_ai=bool(it.get("enable_cloud_ai", False)),
                pipeline_fn=_execute_pipeline,
            )
            outcomes.append(res)
        except Exception as exc:
            outcomes.append({"error": sanitize_worker_error(str(exc))})
    return outcomes


def _flask_batch_pipeline_adapter(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if _image_runtime_error:
        raise RuntimeError(f"IMAGE_RUNTIME_NOT_READY: {_image_runtime_error}")
    with _worker_dispatch_lock:
        return _flask_zero_gpu_batch_pipeline(items)


def _flask_pipeline_adapter(
    image_bytes: bytes,
    filename: str,
    log: Any = None,
    met: Any = None,
    enable_cloud_ai: bool = False,
) -> dict[str, Any]:
    # Pass only serializable values across ZeroGPU's worker boundary. The Flask
    # logger and metrics collector are resolved in the worker from module state.
    if _image_runtime_error:
        raise RuntimeError(f"IMAGE_RUNTIME_NOT_READY: {_image_runtime_error}")
    # Serialize admission in the parent. The GPU child never acquires this
    # lock; its own inference_lock remains free when the process is created.
    with _worker_dispatch_lock:
        return _flask_zero_gpu_pipeline(image_bytes, filename, enable_cloud_ai)


flask_module.run_full_pipeline = _flask_pipeline_adapter


@spaces.GPU(duration=1)
def _gpu_runtime_check() -> str:
    """Registered ZeroGPU event; business extraction stays behind Flask auth."""
    return "ZeroGPU host ready. Sign in at the Space root to process documents."


with gr.Blocks(title="VNExtract ZeroGPU host") as zerogpu_demo:
    gr.Markdown(
        "## VNExtract ZeroGPU host\n"
        "The full application is at the Space root. Document uploads and "
        "inference use the existing Flask authentication and workspace checks."
    )
    runtime_status = gr.Textbox(label="Runtime", visible=False)
    runtime_check = gr.Button("Runtime check", visible=False)
    runtime_check.click(fn=_gpu_runtime_check, outputs=runtime_status)



host = FastAPI()


@host.get("/api/v1/worker/health")
def worker_health():
    """Health probe for VNExtract v3 stateless remote AI worker."""
    return {
        "status": "degraded" if _image_runtime_error else "ok",
        "worker_configured": bool(get_ai_worker_secret()),
        "device": os.environ.get("DEVICE", "cpu"),
        "image_ready": _image_runtime_error is None,
        "image_error": _image_runtime_error,
        "extraction_backend": os.environ.get("VNEXTRACT_EXTRACTION_BACKEND", "ocr_rules"),
        "layoutlmv3_enabled": not flask_module._ocr_rules_backend_enabled(),
    }


@host.post("/api/v1/worker/extract")
async def worker_extract(request: Request):
    """Accept HMAC-signed extraction job, return 202 immediately, and process asynchronously."""
    secret = get_ai_worker_secret()
    if not secret:
        return JSONResponse(
            {"success": False, "error": {"code": "WORKER_SECRET_NOT_CONFIGURED"}},
            status_code=503,
        )

    raw_body = await request.body()
    ok, reason = verify_signature(
        raw_body,
        request.headers.get(HMAC_TIMESTAMP_HEADER),
        request.headers.get(HMAC_SIGNATURE_HEADER),
        secret,
    )
    if not ok:
        return JSONResponse(
            {"success": False, "error": {"code": "INVALID_SIGNATURE", "reason": reason}},
            status_code=401,
        )

    import json as _json
    try:
        payload = _json.loads(raw_body.decode("utf-8"))
    except Exception:
        return JSONResponse({"success": False, "error": {"code": "INVALID_JSON"}}, status_code=400)

    required_fields = ("job_id", "workspace_id", "document_id", "filename", "file_download_url", "callback_url")
    if not isinstance(payload, dict) or any(not payload.get(k) for k in required_fields):
        return JSONResponse({"success": False, "error": {"code": "MISSING_REQUIRED_FIELDS"}}, status_code=400)

    if _image_runtime_error and Path(str(payload["filename"])).suffix.lower() in {
        ".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".pdf"
    }:
        return JSONResponse(
            {"success": False, "error": {"code": "IMAGE_RUNTIME_NOT_READY", "message": _image_runtime_error}},
            status_code=503,
        )

    process_and_callback_async(payload, secret=secret, background=True)
    return JSONResponse(
        {"success": True, "accepted": True, "job_id": payload["job_id"]},
        status_code=202,
    )


@host.post("/api/v1/worker/extract-batch")
async def worker_extract_batch(request: Request):
    """Accept HMAC-signed batch of extraction jobs (<= 20) and process inside one ZeroGPU slot."""
    secret = get_ai_worker_secret()
    if not secret:
        return JSONResponse(
            {"success": False, "error": {"code": "WORKER_SECRET_NOT_CONFIGURED"}},
            status_code=503,
        )

    raw_body = await request.body()
    ok, reason = verify_signature(
        raw_body,
        request.headers.get(HMAC_TIMESTAMP_HEADER),
        request.headers.get(HMAC_SIGNATURE_HEADER),
        secret,
    )
    if not ok:
        return JSONResponse(
            {"success": False, "error": {"code": "INVALID_SIGNATURE", "reason": reason}},
            status_code=401,
        )

    import json as _json
    try:
        payload = _json.loads(raw_body.decode("utf-8"))
    except Exception:
        return JSONResponse({"success": False, "error": {"code": "INVALID_JSON"}}, status_code=400)

    jobs_list = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs_list, list) or not jobs_list or len(jobs_list) > 20:
        return JSONResponse(
            {"success": False, "error": {"code": "INVALID_BATCH_SIZE", "message": "jobs phải chứa từ 1 đến 20 phần tử."}},
            status_code=400,
        )

    required_fields = ("job_id", "workspace_id", "document_id", "filename", "file_download_url", "callback_url")
    for item in jobs_list:
        if not isinstance(item, dict) or any(not item.get(k) for k in required_fields):
            return JSONResponse({"success": False, "error": {"code": "MISSING_REQUIRED_FIELDS"}}, status_code=400)
        if _image_runtime_error and Path(str(item["filename"])).suffix.lower() in {
            ".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".pdf"
        }:
            return JSONResponse(
                {"success": False, "error": {"code": "IMAGE_RUNTIME_NOT_READY", "message": _image_runtime_error}},
                status_code=503,
            )

    process_batch_and_callback_async(
        payload,
        secret=secret,
        batch_extractor_fn=_flask_batch_pipeline_adapter,
        background=True,
    )
    return JSONResponse(
        {"success": True, "accepted": True, "batch_id": payload.get("batch_id"), "count": len(jobs_list)},
        status_code=202,
    )


host = gr.mount_gradio_app(
    host,
    zerogpu_demo,
    path="/_zerogpu",
    max_file_size="50mb",
    ssr_mode=False,
)
# Mount Flask last as the catch-all so the current Flask UI/API remains at `/`.
host.mount("/", WSGIMiddleware(flask_module.app))

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        host,
        host="0.0.0.0",
        port=int(os.environ.get("GRADIO_SERVER_PORT", "7860")),
        access_log=False,
    )
