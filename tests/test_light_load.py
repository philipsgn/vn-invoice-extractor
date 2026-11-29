# -*- coding: utf-8 -*-
"""
Lightweight Load Test & Hardware RAM Tracking Suite.
Tests:
- 50 consecutive invoice processing requests
- Tracks RSS RAM usage before, peak during, and after via psutil
- Measures Average Handling Time per document
- Verifies System Reliability (0% unhandled 500 errors)
- Compares measured numbers against PRD Section 4 / Section 3 targets
"""
import io
import os
os.environ["PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION"] = "python"
import sys
import time
import uuid
import psutil
import pytest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.extend([str(PROJECT_ROOT / "inference" / "web_app"), str(PROJECT_ROOT)])

from app import app
from src.database import get_db_cursor

@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c

class TestLightLoadAndPerformance:
    def test_50_consecutive_documents_load_and_ram(self, client):
        proc = psutil.Process(os.getpid())
        ram_start_mb = proc.memory_info().rss / (1024 * 1024)

        # Create dedicated workspace
        ws_name = f"Load Test WS {uuid.uuid4().hex[:6]}"
        ws_res = client.post("/api/v1/workspaces", json={"name": ws_name, "description": "Load Testing"})
        assert ws_res.status_code == 201
        ws_id = ws_res.get_json()["data"]["id"]

        pdf_sample = b"%PDF-1.4\n1 0 obj\n<< /Title (Invoice Load Test) >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF"

        success_count = 0
        error_count = 0
        latencies = []
        ram_peak_mb = ram_start_mb

        print(f"\n[*] Starting 50 consecutive document load test on Workspace {ws_id}...")
        print(f"[*] Initial RAM: {ram_start_mb:.1f} MB")

        for i in range(50):
            t0 = time.monotonic()
            data = {
                "files": (io.BytesIO(pdf_sample), f"invoice_batch_{i:03d}.pdf")
            }
            res = client.post(
                f"/api/v1/workspaces/{ws_id}/documents/upload",
                data=data,
                content_type="multipart/form-data"
            )
            t_elapsed = time.monotonic() - t0
            latencies.append(t_elapsed)

            current_ram = proc.memory_info().rss / (1024 * 1024)
            if current_ram > ram_peak_mb:
                ram_peak_mb = current_ram

            if res.status_code == 201 and res.get_json().get("success") is True:
                success_count += 1
            else:
                error_count += 1

        ram_end_mb = proc.memory_info().rss / (1024 * 1024)
        avg_handling_time = sum(latencies) / len(latencies)
        success_rate = (success_count / 50) * 100

        print(f"[*] Load Test Results:")
        print(f"    - Completed: {success_count}/50 ({success_rate:.1f}%)")
        print(f"    - Errors (500s): {error_count}")
        print(f"    - Avg Handling Time: {avg_handling_time * 1000:.1f} ms/doc")
        print(f"    - Peak RAM: {ram_peak_mb:.1f} MB (Constraint <= 2048 MB)")
        print(f"    - Final RAM: {ram_end_mb:.1f} MB (Delta: +{ram_end_mb - ram_start_mb:.1f} MB)")

        # Assertions
        assert success_count == 50
        assert error_count == 0
        assert success_rate >= 99.0  # PRD Target: >= 99% in load test
        assert ram_peak_mb < 2048.0  # Hardware constraint: <= 2GB RAM
        assert avg_handling_time < 2.0  # Well under p95 120s limit
