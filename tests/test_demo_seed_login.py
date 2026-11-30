"""Integration check for public demo seeding and real API authentication."""
import os
import subprocess
import sys


def test_auto_seed_creates_login_ready_demo_accounts(tmp_path):
    env = os.environ.copy()
    env.update({
        "VNEXTRACT_AUTO_SEED": "1",
        "VN_INVOICE_DB_PATH": str(tmp_path / "demo.db"),
        "VNEXTRACT_DEMO_STORAGE_DIR": str(tmp_path / "storage"),
        "OMP_NUM_THREADS": "2",
        "MKL_NUM_THREADS": "2",
        "OPENBLAS_NUM_THREADS": "2",
        "NUMEXPR_NUM_THREADS": "2",
    })
    code = r"""
import sys
sys.path.extend(['inference/web_app', '.'])
from app import app
from src.database import get_db_cursor
client = app.test_client()
accounts = [
    ('admin@vnextract.vn', 'Admin@2026!', 'admin'),
    ('chief@vnextract.vn', 'Chief@2026!', 'chief'),
    ('accountant@vnextract.vn', 'Accountant@2026!', 'accountant'),
]
with get_db_cursor(commit=False) as cur:
    memberships = cur.execute("SELECT COUNT(*) AS n FROM memberships WHERE workspace_id='ws_default'").fetchone()['n']
assert memberships == 3, memberships
for email, password, role in accounts:
    response = client.post('/api/v1/auth/login', json={'email': email, 'password': password})
    assert response.status_code == 200, (email, response.status_code, response.get_json())
    assert response.get_json()['user']['role'] == role, response.get_json()
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=env,
        text=True,
        capture_output=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + "\n" + result.stderr
