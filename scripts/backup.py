#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Backup & Restore Utility for VN-Invoice-Extractor.
Performs atomic, online SQLite WAL backups and packages Content-Addressed Storage.
Usage:
    python scripts/backup.py --backup
    python scripts/backup.py --restore backups/backup_YYYYMMDD_HHMMSS.tar.gz
    python scripts/backup.py --test-restore
"""
import os
import sys
import shutil
import tarfile
import sqlite3
import argparse
import tempfile
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = Path(os.environ.get("VN_INVOICE_DB_PATH", str(DATA_DIR / "app.db")))
STORAGE_DIR = DATA_DIR / "storage"
BACKUP_DIR = PROJECT_ROOT / "backups"
BACKUP_DIR.mkdir(parents=True, exist_ok=True)

def perform_db_backup(src_db_path: Path, dest_db_path: Path) -> bool:
    """Uses SQLite Online Backup API to safely backup active WAL database."""
    if not src_db_path.exists():
        print(f"[-] Source database does not exist: {src_db_path}")
        return False

    dest_db_path.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(src_db_path))
    dest_conn = sqlite3.connect(str(dest_db_path))
    try:
        with dest_conn:
            src_conn.backup(dest_conn, pages=250)
        return True
    finally:
        src_conn.close()
        dest_conn.close()

def create_backup(output_archive: Path = None) -> Path:
    """Creates a timestamped compressed backup tar.gz of DB and storage."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if output_archive is None:
        output_archive = BACKUP_DIR / f"backup_{timestamp}.tar.gz"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        temp_db = tmp_path / "app.db"

        print(f"[*] Backing up SQLite WAL database: {DB_PATH} -> {temp_db}...")
        if not perform_db_backup(DB_PATH, temp_db):
            raise RuntimeError("Database online backup failed!")

        print(f"[*] Packaging into archive: {output_archive}...")
        with tarfile.open(output_archive, "w:gz") as tar:
            tar.add(temp_db, arcname="app.db")
            if STORAGE_DIR.exists():
                tar.add(STORAGE_DIR, arcname="storage")

    size_mb = output_archive.stat().st_size / (1024 * 1024)
    print(f"[+] Backup successfully completed: {output_archive} ({size_mb:.2f} MB)")
    return output_archive

def restore_backup(archive_path: Path, target_data_dir: Path = None) -> bool:
    """Restores database and storage from a backup tar.gz archive."""
    if not archive_path.exists():
        print(f"[-] Backup archive not found: {archive_path}")
        return False

    target_dir = target_data_dir or DATA_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    print(f"[*] Restoring from {archive_path} to {target_dir}...")
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        with tarfile.open(archive_path, "r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                name = Path(member.name)
                allowed = name.parts == ("app.db",) or (name.parts and name.parts[0] == "storage")
                if (not allowed or name.anchor or ".." in name.parts or ":" in member.name
                        or not (member.isfile() or member.isdir())):
                    print("[-] Backup archive contains an invalid entry.")
                    return False
            tar.extractall(path=tmp_path, members=members)

        # Restore DB
        extracted_db = tmp_path / "app.db"
        if extracted_db.exists():
            dest_db = target_data_dir / "app.db" if target_data_dir is not None else DB_PATH
            dest_db.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(extracted_db, dest_db)
            print(f"[+] Restored database: {dest_db}")

        # Restore Storage
        extracted_storage = tmp_path / "storage"
        if extracted_storage.exists():
            dest_storage = target_dir / "storage"
            dest_storage.mkdir(parents=True, exist_ok=True)
            for item in extracted_storage.iterdir():
                target_item = dest_storage / item.name
                if item.is_dir():
                    shutil.copytree(item, target_item, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, target_item)
            print(f"[+] Restored storage files to {dest_storage}")

    print(f"[+] Restore successfully completed!")
    return True

def test_backup_restore_integrity() -> bool:
    """Performs end-to-end backup, restores to a temporary directory, and runs PRAGMA integrity_check."""
    print("[*] Running automated backup & restore integrity verification...")
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        test_archive = tmp_path / "test_backup.tar.gz"
        test_restore_dir = tmp_path / "restored_data"

        create_backup(test_archive)
        if not restore_backup(test_archive, test_restore_dir):
            return False

        restored_db = test_restore_dir / "app.db"
        if not restored_db.exists():
            print("[-] Test failed: Restored app.db missing!")
            return False

        conn = sqlite3.connect(str(restored_db))
        try:
            cur = conn.cursor()
            cur.execute("PRAGMA integrity_check;")
            res = cur.fetchone()[0]
            if res.lower() != "ok":
                print(f"[-] SQLite integrity check failed: {res}")
                return False
            cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table';")
            tbl_count = cur.fetchone()[0]
            print(f"[+] SQLite integrity verified: {res.upper()} ({tbl_count} tables)")
        finally:
            conn.close()

    print("[+] Test backup & restore verification PASSED 100%!")
    return True

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="VN-Invoice-Extractor Backup & Restore Utility")
    parser.add_argument("--backup", action="store_true", help="Create full backup archive")
    parser.add_argument("--restore", type=str, help="Restore from specific tar.gz archive")
    parser.add_argument("--test-restore", action="store_true", help="Run automated backup & restore test")

    args = parser.parse_args()
    if args.test_restore:
        success = test_backup_restore_integrity()
        sys.exit(0 if success else 1)
    elif args.restore:
        success = restore_backup(Path(args.restore))
        sys.exit(0 if success else 1)
    else:
        create_backup()
        sys.exit(0)
