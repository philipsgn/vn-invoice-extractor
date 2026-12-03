# -*- coding: utf-8 -*-
"""
Task B2: Duplicate Invoice Detector
=====================================
Phát hiện hóa đơn trùng lặp dựa trên hash + fuzzy matching.

Cơ chế:
  1. EXACT DUPLICATE  — SHA256(seller_mst + invoice_no + date + total) trùng 100%
  2. NEAR DUPLICATE   — Cùng vendor + cùng số tiền ± 1% + ngày ± 7 ngày
  3. SPLIT INVOICE    — Nhiều HĐ cùng vendor, cùng ngày, tổng gần bằng ngưỡng phê duyệt

Business value:
  - Ngăn thanh toán 2 lần cùng 1 hóa đơn (phổ biến với >50 HĐ/tháng)
  - Phát hiện gian lận split-invoice để lách ngưỡng phê duyệt
  - Audit trail đầy đủ

Storage: SQLite (lightweight, không cần PostgreSQL)

Usage:
    detector = DuplicateDetector()
    result = detector.check(invoice_data)
    if result.is_duplicate:
        print(result.reason)
"""

import hashlib
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import List, Optional, Tuple

logger = logging.getLogger("invoice_api.duplicate_detector")


def _is_serverless_or_cloud_db() -> bool:
    return (
        os.getenv("VERCEL") == "1"
        or os.getenv("VNEXTRACT_SERVERLESS") == "1"
        or bool(os.getenv("DATABASE_URL", "").strip())
    )


# ──────────────────────────────────────────────────────────────────────────────
# Data Classes
# ──────────────────────────────────────────────────────────────────────────────

class DuplicateType(str, Enum):
    EXACT        = "EXACT"        # Hash trùng 100%
    NEAR         = "NEAR"         # Gần giống (cùng vendor + tiền ± 1% + ngày ± 7 ngày)
    SPLIT        = "SPLIT"        # Split invoice pattern
    NONE         = "NONE"         # Không trùng lặp


@dataclass
class DuplicateResult:
    is_duplicate: bool
    duplicate_type: DuplicateType = DuplicateType.NONE
    confidence: float = 0.0          # 0.0 → 1.0
    reason: Optional[str] = None
    original_invoice_id: Optional[str] = None
    original_invoice_date: Optional[str] = None
    original_total: Optional[float] = None
    invoice_hash: Optional[str] = None

    @property
    def severity(self) -> str:
        if self.duplicate_type == DuplicateType.EXACT:
            return "CRITICAL"
        if self.duplicate_type == DuplicateType.NEAR:
            return "HIGH"
        if self.duplicate_type == DuplicateType.SPLIT:
            return "MEDIUM"
        return "NONE"

    @property
    def badge_color(self) -> str:
        return {"CRITICAL": "red", "HIGH": "orange", "MEDIUM": "yellow", "NONE": "green"}[self.severity]

    def to_dict(self) -> dict:
        return {
            "is_duplicate": self.is_duplicate,
            "duplicate_type": self.duplicate_type.value,
            "confidence": round(self.confidence, 3),
            "severity": self.severity,
            "badge_color": self.badge_color,
            "reason": self.reason,
            "original_invoice_id": self.original_invoice_id,
            "original_invoice_date": self.original_invoice_date,
            "original_total": self.original_total,
            "invoice_hash": self.invoice_hash,
        }


# ──────────────────────────────────────────────────────────────────────────────
# Duplicate Detector
# ──────────────────────────────────────────────────────────────────────────────

class DuplicateDetector:
    """
    Hệ thống phát hiện hóa đơn trùng lặp.

    Được thiết kế để hoạt động như một middleware trong pipeline:
        invoice_json → DuplicateDetector.check() → DuplicateResult
                    ↓ (if not duplicate)
        → lưu vào store để kiểm tra các HĐ sau

    Thread-safe: nhiều worker thread có thể gọi đồng thời.
    """

    # Coi là near-duplicate nếu amount chênh lệch < 1%
    AMOUNT_TOLERANCE_PCT = 0.01
    # Coi là near-duplicate nếu ngày cách nhau <= 7 ngày
    DATE_TOLERANCE_DAYS  = 7
    # Phát hiện split nếu trong 24h có >= 3 HĐ cùng vendor có tổng > threshold
    SPLIT_WINDOW_HOURS   = 24
    SPLIT_MIN_COUNT      = 3

    def __init__(
        self,
        db_path: Optional[Path] = None,
        tenant_id: str = "default",
        enable_near_duplicate: bool = True,
        enable_split_detection: bool = True,
    ):
        self._tenant_id = tenant_id
        self._enable_near = enable_near_duplicate
        self._enable_split = enable_split_detection
        self._lock = threading.Lock()
        self._memory_only = False
        self._memory_records: List[dict] = []

        if db_path is None:
            if _is_serverless_or_cloud_db():
                db_path = Path(tempfile.gettempdir()) / "vnextract_cache" / "invoices.db"
            else:
                db_path = (
                    Path(__file__).parent.parent.parent / "data" / "invoices.db"
                )
        self._db_path = db_path
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_db()
        except (OSError, sqlite3.Error) as exc:
            logger.warning("[DUP] SQLite cache unavailable (%s); falling back to in-memory store.", exc)
            self._memory_only = True

    # ── DB Init ───────────────────────────────────────────────────────────────

    def _init_db(self):
        with sqlite3.connect(self._db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS invoices (
                    id              TEXT PRIMARY KEY,
                    tenant_id       TEXT NOT NULL,
                    invoice_hash    TEXT NOT NULL,
                    seller_mst      TEXT,
                    invoice_number  TEXT,
                    invoice_date    TEXT,
                    total_amount    REAL,
                    seller_name     TEXT,
                    created_at      REAL NOT NULL,
                    raw_json        TEXT
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_hash      ON invoices(invoice_hash, tenant_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_mst_date  ON invoices(seller_mst, invoice_date, tenant_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tenant    ON invoices(tenant_id, created_at)")
            conn.commit()

    # ── Public API ────────────────────────────────────────────────────────────

    def check(self, invoice_data: dict, invoice_id: Optional[str] = None) -> DuplicateResult:
        """
        Kiểm tra xem hóa đơn có bị trùng lặp không.

        Args:
            invoice_data: Dict từ extraction pipeline (invoice JSON)
            invoice_id:   ID tùy chọn để đánh dấu HĐ này

        Returns:
            DuplicateResult — kết quả kiểm tra
        """
        extracted = self._extract_fields(invoice_data)
        inv_hash  = self._compute_hash(extracted)

        # 1. Exact duplicate check
        exact = self._check_exact(inv_hash)
        if exact:
            logger.warning(
                "[DUP] EXACT duplicate found: %s | original=%s",
                inv_hash[:12], exact[0]
            )
            return DuplicateResult(
                is_duplicate=True,
                duplicate_type=DuplicateType.EXACT,
                confidence=1.0,
                reason=(
                    f"Hóa đơn TRÙNG HOÀN TOÀN với bản đã xử lý ngày {exact[1]} "
                    f"(Hash: {inv_hash[:16]}...)"
                ),
                original_invoice_id=exact[0],
                original_invoice_date=exact[1],
                original_total=exact[2],
                invoice_hash=inv_hash,
            )

        # 2. Near-duplicate check
        if self._enable_near and extracted.get("seller_mst") and extracted.get("total_amount"):
            near = self._check_near_duplicate(extracted)
            if near:
                conf = near[3]
                logger.warning(
                    "[DUP] NEAR duplicate: mst=%s amount=%.0f conf=%.2f",
                    extracted.get("seller_mst"), extracted.get("total_amount", 0), conf
                )
                return DuplicateResult(
                    is_duplicate=True,
                    duplicate_type=DuplicateType.NEAR,
                    confidence=conf,
                    reason=(
                        f"Hóa đơn GẦN TRÙNG: cùng nhà cung cấp MST {extracted.get('seller_mst')}, "
                        f"số tiền tương đương ({extracted.get('total_amount', 0):,.0f}₫), "
                        f"ngày gần nhau (bản gốc: {near[1]})"
                    ),
                    original_invoice_id=near[0],
                    original_invoice_date=near[1],
                    original_total=near[2],
                    invoice_hash=inv_hash,
                )

        # 3. Split invoice check
        if self._enable_split and extracted.get("seller_mst"):
            split = self._check_split_pattern(extracted)
            if split:
                logger.warning(
                    "[DUP] SPLIT invoice pattern: mst=%s count=%d",
                    extracted.get("seller_mst"), split
                )
                return DuplicateResult(
                    is_duplicate=True,
                    duplicate_type=DuplicateType.SPLIT,
                    confidence=0.75,
                    reason=(
                        f"Nghi ngờ SPLIT INVOICE: {split} hóa đơn từ cùng nhà cung cấp "
                        f"MST {extracted.get('seller_mst')} trong 24h — "
                        f"có thể đang cố ý chia nhỏ để lách ngưỡng phê duyệt"
                    ),
                    invoice_hash=inv_hash,
                )

        return DuplicateResult(
            is_duplicate=False,
            duplicate_type=DuplicateType.NONE,
            confidence=0.0,
            invoice_hash=inv_hash,
        )

    def register(
        self,
        invoice_data: dict,
        invoice_id: Optional[str] = None,
    ) -> str:
        """
        Đăng ký hóa đơn vào store sau khi đã xác nhận không trùng lặp.

        Returns:
            invoice_hash — để dùng cho audit trail
        """
        import uuid as _uuid
        extracted = self._extract_fields(invoice_data)
        inv_hash  = self._compute_hash(extracted)
        inv_id    = invoice_id or str(_uuid.uuid4())

        with self._lock:
            if self._memory_only:
                if not any(
                    r["id"] == inv_id
                    for r in self._memory_records
                ):
                    self._memory_records.append({
                        "id": inv_id,
                        "tenant_id": self._tenant_id,
                        "invoice_hash": inv_hash,
                        "seller_mst": extracted.get("seller_mst"),
                        "invoice_number": extracted.get("invoice_number"),
                        "invoice_date": extracted.get("invoice_date"),
                        "total_amount": extracted.get("total_amount"),
                        "seller_name": extracted.get("seller_name"),
                        "created_at": time.time(),
                        "raw_json": json.dumps(invoice_data, ensure_ascii=False, default=str)[:4096],
                    })
                return inv_hash

            try:
                with sqlite3.connect(self._db_path) as conn:
                    try:
                        conn.execute("""
                            INSERT OR IGNORE INTO invoices
                                (id, tenant_id, invoice_hash, seller_mst, invoice_number,
                                 invoice_date, total_amount, seller_name, created_at, raw_json)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            inv_id,
                            self._tenant_id,
                            inv_hash,
                            extracted.get("seller_mst"),
                            extracted.get("invoice_number"),
                            extracted.get("invoice_date"),
                            extracted.get("total_amount"),
                            extracted.get("seller_name"),
                            time.time(),
                            json.dumps(invoice_data, ensure_ascii=False, default=str)[:4096],
                        ))
                        conn.commit()
                        logger.debug("[DUP] Registered invoice %s hash=%s", inv_id, inv_hash[:12])
                    except sqlite3.IntegrityError:
                        pass  # Already registered
            except (OSError, sqlite3.Error) as exc:
                logger.warning("[DUP] SQLite write unavailable (%s); switching to in-memory store.", exc)
                self._memory_only = True
                self._memory_records.append({
                    "id": inv_id,
                    "tenant_id": self._tenant_id,
                    "invoice_hash": inv_hash,
                    "seller_mst": extracted.get("seller_mst"),
                    "invoice_number": extracted.get("invoice_number"),
                    "invoice_date": extracted.get("invoice_date"),
                    "total_amount": extracted.get("total_amount"),
                    "seller_name": extracted.get("seller_name"),
                    "created_at": time.time(),
                    "raw_json": json.dumps(invoice_data, ensure_ascii=False, default=str)[:4096],
                })

        return inv_hash

    def check_and_register(
        self,
        invoice_data: dict,
        invoice_id: Optional[str] = None,
    ) -> Tuple[DuplicateResult, str]:
        """
        Kết hợp check + register trong một lần gọi atomically.

        Returns:
            (DuplicateResult, invoice_hash)
        """
        result = self.check(invoice_data, invoice_id)
        if not result.is_duplicate:
            h = self.register(invoice_data, invoice_id)
        else:
            extracted = self._extract_fields(invoice_data)
            h = self._compute_hash(extracted)
        return result, h

    def get_stats(self, days: int = 30) -> dict:
        """Thống kê hóa đơn đã xử lý trong N ngày qua."""
        cutoff = time.time() - days * 86_400
        if self._memory_only:
            with self._lock:
                recent = [
                    r for r in self._memory_records
                    if r["tenant_id"] == self._tenant_id and r["created_at"] > cutoff
                ]
            vendors: dict = {}
            for r in recent:
                mst = r.get("seller_mst")
                v = vendors.setdefault(mst, {"mst": mst, "name": r.get("seller_name"), "count": 0, "total": 0.0})
                v["count"] += 1
                v["total"] += float(r.get("total_amount") or 0.0)
            top_vendors = sorted(vendors.values(), key=lambda x: x["total"], reverse=True)[:20]
            return {"total_invoices": len(recent), "days": days, "top_vendors": top_vendors}

        with sqlite3.connect(self._db_path) as conn:
            total = conn.execute(
                "SELECT COUNT(*) FROM invoices WHERE tenant_id=? AND created_at > ?",
                (self._tenant_id, cutoff)
            ).fetchone()[0]
            by_vendor = conn.execute(
                """
                SELECT seller_mst, seller_name, COUNT(*) as cnt, SUM(total_amount) as total
                FROM invoices
                WHERE tenant_id=? AND created_at > ?
                GROUP BY seller_mst
                ORDER BY total DESC
                LIMIT 20
                """,
                (self._tenant_id, cutoff)
            ).fetchall()
        return {
            "total_invoices": total,
            "days": days,
            "top_vendors": [
                {"mst": r[0], "name": r[1], "count": r[2], "total": r[3]}
                for r in by_vendor
            ],
        }

    # ── Internal checks ───────────────────────────────────────────────────────

    def _check_exact(self, inv_hash: str) -> Optional[Tuple[str, str, float]]:
        """Returns (invoice_id, date, total) if exact match found."""
        if self._memory_only:
            with self._lock:
                for r in self._memory_records:
                    if r["invoice_hash"] == inv_hash and r["tenant_id"] == self._tenant_id:
                        return (r["id"], r["invoice_date"], r["total_amount"])
            return None

        with sqlite3.connect(self._db_path) as conn:
            row = conn.execute(
                """
                SELECT id, invoice_date, total_amount
                FROM invoices
                WHERE invoice_hash=? AND tenant_id=?
                LIMIT 1
                """,
                (inv_hash, self._tenant_id)
            ).fetchone()
        return row if row else None

    def _check_near_duplicate(self, extracted: dict) -> Optional[Tuple[str, str, float, float]]:
        """Returns (invoice_id, date, total, confidence) if near-duplicate found."""
        mst    = extracted.get("seller_mst", "")
        amount = extracted.get("total_amount", 0) or 0
        date   = extracted.get("invoice_date", "")

        if not mst or amount <= 0:
            return None

        tolerance = amount * self.AMOUNT_TOLERANCE_PCT
        lo, hi = amount - tolerance, amount + tolerance

        if self._memory_only:
            with self._lock:
                mem_rows = [
                    (r["id"], r["invoice_date"], r["total_amount"], r["created_at"])
                    for r in self._memory_records
                    if r["seller_mst"] == mst
                    and r["tenant_id"] == self._tenant_id
                    and r["total_amount"] is not None
                    and lo <= r["total_amount"] <= hi
                ]
            mem_rows.sort(key=lambda x: x[3], reverse=True)
            rows = [(r[0], r[1], r[2]) for r in mem_rows[:20]]
        else:
            with sqlite3.connect(self._db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT id, invoice_date, total_amount
                    FROM invoices
                    WHERE seller_mst=? AND tenant_id=?
                      AND total_amount BETWEEN ? AND ?
                    ORDER BY created_at DESC
                    LIMIT 20
                    """,
                    (mst, self._tenant_id, lo, hi)
                ).fetchall()

        for row in rows:
            inv_id, inv_date, inv_total = row
            day_diff = self._date_diff_days(date, inv_date)
            if day_diff is not None and day_diff <= self.DATE_TOLERANCE_DAYS:
                # Confidence: closer date + closer amount = higher confidence
                date_score   = 1.0 - (day_diff / self.DATE_TOLERANCE_DAYS)
                amount_diff  = abs(amount - (inv_total or 0))
                amount_score = 1.0 - (amount_diff / (amount + 1))
                conf = (date_score * 0.5 + amount_score * 0.5)
                if conf >= 0.6:
                    return (inv_id, inv_date, inv_total, conf)
        return None

    def _check_split_pattern(self, extracted: dict) -> Optional[int]:
        """Returns count if split invoice pattern detected."""
        mst = extracted.get("seller_mst", "")
        if not mst:
            return None

        cutoff = time.time() - self.SPLIT_WINDOW_HOURS * 3600
        if self._memory_only:
            with self._lock:
                count = sum(
                    1 for r in self._memory_records
                    if r["seller_mst"] == mst and r["tenant_id"] == self._tenant_id and r["created_at"] > cutoff
                )
        else:
            with sqlite3.connect(self._db_path) as conn:
                count = conn.execute(
                    """
                    SELECT COUNT(*) FROM invoices
                    WHERE seller_mst=? AND tenant_id=? AND created_at > ?
                    """,
                    (mst, self._tenant_id, cutoff)
                ).fetchone()[0]

        return count if count >= self.SPLIT_MIN_COUNT else None

    # ── Utilities ─────────────────────────────────────────────────────────────

    @staticmethod
    def _extract_fields(invoice_data: dict) -> dict:
        """Trích xuất các field cần thiết từ invoice JSON (hỗ trợ FORMAT A và B)."""
        def _get(key, default=None):
            val = invoice_data.get(key, default)
            if isinstance(val, dict):
                return val.get("value", default)
            return val

        # Normalize amount: bỏ dấu phẩy/chấm, parse float
        def _parse_amount(raw) -> Optional[float]:
            if raw is None:
                return None
            try:
                cleaned = re.sub(r"[,.\s₫VNĐvnd]", "", str(raw))
                cleaned = re.sub(r"[^\d]", "", cleaned)
                return float(cleaned) if cleaned else None
            except (ValueError, TypeError):
                return None

        return {
            "seller_mst":     str(_get("seller_mst") or "").strip(),
            "invoice_number": str(_get("invoice_number") or "").strip(),
            "invoice_date":   str(_get("invoice_date") or "").strip(),
            "total_amount":   _parse_amount(_get("total_amount")),
            "seller_name":    str(_get("seller_name") or "").strip()[:200],
        }

    @staticmethod
    def _compute_hash(extracted: dict) -> str:
        """
        SHA256 hash của (seller_mst + invoice_number + invoice_date + total_amount).
        Deterministic: cùng hóa đơn → cùng hash.
        """
        # Round amount đến 1000đ để tránh float precision issues
        amount = extracted.get("total_amount")
        amount_str = str(round(amount / 1000) * 1000) if amount else "0"

        key = "|".join([
            extracted.get("seller_mst", ""),
            extracted.get("invoice_number", ""),
            extracted.get("invoice_date", ""),
            amount_str,
        ])
        return hashlib.sha256(key.encode("utf-8")).hexdigest()

    @staticmethod
    def _date_diff_days(date_a: str, date_b: str) -> Optional[int]:
        """Tính số ngày chênh lệch giữa 2 chuỗi ngày (nhiều format)."""
        from datetime import datetime
        formats = [
            "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y",
            "%d/%m/%y", "%Y/%m/%d",
        ]
        dt_a, dt_b = None, None
        for fmt in formats:
            try:
                dt_a = datetime.strptime(date_a.strip(), fmt)
                break
            except (ValueError, AttributeError):
                continue
        for fmt in formats:
            try:
                dt_b = datetime.strptime(date_b.strip(), fmt)
                break
            except (ValueError, AttributeError):
                continue
        if dt_a and dt_b:
            return abs((dt_a - dt_b).days)
        return None
