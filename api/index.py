# -*- coding: utf-8 -*-
"""
Vercel Python Serverless WSGI entrypoint for VNExtract Control Plane (ADR-039 Stage 4).
Exposes the lightweight Flask `app` / `application` without requiring local PyTorch/OCR packages.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("VNEXTRACT_SERVERLESS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "2")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_APP_DIR = PROJECT_ROOT / "inference" / "web_app"

for _path in (str(PROJECT_ROOT), str(WEB_APP_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from inference.web_app.app import app as _app  # noqa: E402

app = _app
application = _app
