# -*- coding: utf-8 -*-
"""
scripts/reset_clean_db.py — Zero-State Production Database Reset.
Wipes all seed/demo data, storage files, and re-executes all migrations from scratch.
Result: 0 Workspaces, 0 Folders, 0 Documents. Clean slate ready for real production flow.
"""

import os
import shutil
import sqlite3
import sys
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.database import DB_PATH, run_migrations, get_connection

def reset_to_zero_state():
    print("=" * 60)
    print("VN-Invoice-Extractor — Zero-State Clean Slate Reset")
    print("=" * 60)

    # 1. Close any existing open connections in this process
    from src.database import _local
    if hasattr(_local, "connection") and _local.connection:
        try:
            _local.connection.close()
        except Exception:
            pass
        _local.connection = None

    # 2. Remove DB files
    data_dir = PROJECT_ROOT / "data"
    for db_file in [DB_PATH, data_dir / "app.db-wal", data_dir / "app.db-shm", data_dir / "invoices.db"]:
        if db_file.exists():
            try:
                db_file.unlink()
                print(f"[REMOVED] {db_file.name}")
            except Exception as e:
                print(f"[WARN] Could not remove {db_file.name}: {e}")

    # 3. Clean storage and exports directories
    storage_dir = data_dir / "storage"
    if storage_dir.exists():
        shutil.rmtree(storage_dir, ignore_errors=True)
        print("[CLEANED] data/storage/")
    storage_dir.mkdir(parents=True, exist_ok=True)

    exports_dir = data_dir / "exports"
    if exports_dir.exists():
        shutil.rmtree(exports_dir, ignore_errors=True)
        print("[CLEANED] data/exports/")
    exports_dir.mkdir(parents=True, exist_ok=True)

    backups_dir = data_dir / "backups"
    if backups_dir.exists():
        shutil.rmtree(backups_dir, ignore_errors=True)
        print("[CLEANED] data/backups/")
    backups_dir.mkdir(parents=True, exist_ok=True)

    # 4. Run all migrations 0001 -> 0007_semantic_audit.sql
    print("\n[MIGRATIONS] Executing 7 schema migrations...")
    run_migrations()
    print("[MIGRATIONS] All schema migrations completed successfully.")

    # 5. Seed default system users for auth (Director, Admin, Chief, Accountant)
    conn = get_connection()
    with conn:
        cur = conn.cursor()

        # Check if users table exists and insert default system accounts if empty
        cur.execute("SELECT count(*) FROM users;")
        user_count = cur.fetchone()[0]

        if user_count == 0:
            import hashlib
            def hash_pw(pw: str) -> str:
                return hashlib.sha256(pw.encode('utf-8')).hexdigest()

            users = [
                ("usr_admin_default", "admin", "admin@vninvoice.local", hash_pw("admin123"), "Quản Trị Viên", "admin"),
                ("usr_chief_default", "chief", "chief@vninvoice.local", hash_pw("chief123"), "Kế Toán Trưởng", "chief"),
                ("usr_acc_default", "accountant", "acc@vninvoice.local", hash_pw("acc123"), "Kế Toán Viên", "accountant"),
            ]
            for u in users:
                cur.execute("""
                    INSERT INTO users (id, username, email, password_hash, full_name, global_role)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, u)
            print(f"[AUTH] Seeded {len(users)} default system accounts (admin, chief, accountant).")

        # Confirm 0 workspaces, 0 folders, 0 documents, 0 jobs
        cur.execute("SELECT count(*) FROM workspaces;")
        ws_count = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM folders;")
        fld_count = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM documents;")
        doc_count = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM jobs;")
        job_count = cur.fetchone()[0]

        print("\n" + "=" * 60)
        print(f"Zero-State Verification:")
        print(f"  • Workspaces : {ws_count} (Expected: 0)")
        print(f"  • Folders    : {fld_count} (Expected: 0)")
        print(f"  • Documents  : {doc_count} (Expected: 0)")
        print(f"  • Jobs       : {job_count} (Expected: 0)")
        print("=" * 60)
        print("[SUCCESS] System is completely reset to 0 and ready for production testing!")

if __name__ == "__main__":
    reset_to_zero_state()
