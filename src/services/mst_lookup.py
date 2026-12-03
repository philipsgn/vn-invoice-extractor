# -*- coding: utf-8 -*-
"""
Task B1: MST Lookup Service
============================
Tra cứu thông tin doanh nghiệp theo Mã số thuế (MST) từ:
  1. VietQR.io Business API  (ưu tiên, có key)
  2. Tổng cục Thuế crawl fallback (tracuunnt.gdt.gov.vn)
  3. Cache layer (in-memory + SQLite) để tránh gọi API lặp lại

Business value:
  - Phát hiện hóa đơn từ công ty đã giải thể / không tồn tại
  - Xác nhận tên công ty khớp với tên trên hóa đơn
  - Tránh rủi ro khấu trừ VAT sai

Usage:
    svc = MSTLookupService()
    result = svc.lookup("0123456789")
    print(result.status)         # MSTStatus.ACTIVE
    print(result.company_name)   # "Công ty TNHH ABC"
    print(result.is_valid)       # True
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
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Optional
from urllib.parse import quote

logger = logging.getLogger("invoice_api.mst_lookup")


def _is_serverless_or_cloud_db() -> bool:
    return (
        os.getenv("VERCEL") == "1"
        or os.getenv("VNEXTRACT_SERVERLESS") == "1"
        or bool(os.getenv("DATABASE_URL", "").strip())
    )

# ──────────────────────────────────────────────────────────────────────────────
# Enums & Data Classes
# ──────────────────────────────────────────────────────────────────────────────

class MSTStatus(str, Enum):
    ACTIVE     = "ACTIVE"       # Đang hoạt động
    DISSOLVED  = "DISSOLVED"    # Đã giải thể / ngừng hoạt động
    SUSPENDED  = "SUSPENDED"    # Tạm ngừng kinh doanh
    NOT_FOUND  = "NOT_FOUND"    # Không tìm thấy MST
    UNKNOWN    = "UNKNOWN"      # Không xác định được (lỗi API, timeout)


@dataclass
class MSTLookupResult:
    mst: str
    status: MSTStatus = MSTStatus.UNKNOWN
    company_name: Optional[str] = None
    company_name_short: Optional[str] = None
    address: Optional[str] = None
    representative: Optional[str] = None
    tax_authority: Optional[str] = None
    registered_date: Optional[str] = None
    source: str = "unknown"          # "vietqr" | "gdt_crawl" | "cache"
    cached: bool = False
    lookup_duration_ms: float = 0.0
    raw_response: Optional[dict] = None

    @property
    def is_valid(self) -> bool:
        """True nếu MST tồn tại và doanh nghiệp đang hoạt động."""
        return self.status == MSTStatus.ACTIVE

    @property
    def risk_level(self) -> str:
        """Mức độ rủi ro để hiển thị trên UI."""
        if self.status == MSTStatus.ACTIVE:
            return "LOW"
        if self.status in (MSTStatus.DISSOLVED, MSTStatus.SUSPENDED):
            return "HIGH"
        return "MEDIUM"

    @property
    def badge_color(self) -> str:
        """CSS color class cho badge trạng thái."""
        return {
            MSTStatus.ACTIVE:    "green",
            MSTStatus.DISSOLVED: "red",
            MSTStatus.SUSPENDED: "orange",
            MSTStatus.NOT_FOUND: "red",
            MSTStatus.UNKNOWN:   "gray",
        }.get(self.status, "gray")

    def to_dict(self) -> dict:
        return {
            "mst": self.mst,
            "status": self.status.value,
            "company_name": self.company_name,
            "company_name_short": self.company_name_short,
            "address": self.address,
            "representative": self.representative,
            "tax_authority": self.tax_authority,
            "registered_date": self.registered_date,
            "source": self.source,
            "cached": self.cached,
            "lookup_duration_ms": round(self.lookup_duration_ms, 1),
            "is_valid": self.is_valid,
            "risk_level": self.risk_level,
            "badge_color": self.badge_color,
        }


# ──────────────────────────────────────────────────────────────────────────────
# SQLite Cache Store
# ──────────────────────────────────────────────────────────────────────────────

class _MSTCache:
    """Persistent SQLite cache với TTL 24h để tránh gọi API lặp lại."""

    TTL_SECONDS = 86_400  # 24 giờ

    def __init__(self, db_path: Path):
        self._db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self._db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS mst_cache (
                    mst         TEXT PRIMARY KEY,
                    data_json   TEXT NOT NULL,
                    cached_at   REAL NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cached_at ON mst_cache(cached_at)")
            conn.commit()

    def get(self, mst: str) -> Optional[MSTLookupResult]:
        with self._lock:
            with sqlite3.connect(self._db_path) as conn:
                row = conn.execute(
                    "SELECT data_json, cached_at FROM mst_cache WHERE mst = ?", (mst,)
                ).fetchone()
                if not row:
                    return None
                data_json, cached_at = row
                if time.time() - cached_at > self.TTL_SECONDS:
                    conn.execute("DELETE FROM mst_cache WHERE mst = ?", (mst,))
                    return None
                try:
                    d = json.loads(data_json)
                    result = MSTLookupResult(
                        mst=d["mst"],
                        status=MSTStatus(d["status"]),
                        company_name=d.get("company_name"),
                        company_name_short=d.get("company_name_short"),
                        address=d.get("address"),
                        representative=d.get("representative"),
                        tax_authority=d.get("tax_authority"),
                        registered_date=d.get("registered_date"),
                        source="cache",
                        cached=True,
                    )
                    return result
                except Exception:
                    return None

    def set(self, result: MSTLookupResult):
        with self._lock:
            data = {
                "mst": result.mst,
                "status": result.status.value,
                "company_name": result.company_name,
                "company_name_short": result.company_name_short,
                "address": result.address,
                "representative": result.representative,
                "tax_authority": result.tax_authority,
                "registered_date": result.registered_date,
            }
            with sqlite3.connect(self._db_path) as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO mst_cache(mst, data_json, cached_at) VALUES(?,?,?)",
                    (result.mst, json.dumps(data, ensure_ascii=False), time.time())
                )
                conn.commit()

    def evict_expired(self):
        cutoff = time.time() - self.TTL_SECONDS
        with self._lock:
            with sqlite3.connect(self._db_path) as conn:
                conn.execute("DELETE FROM mst_cache WHERE cached_at < ?", (cutoff,))
                conn.commit()


# ──────────────────────────────────────────────────────────────────────────────
# Main Service
# ──────────────────────────────────────────────────────────────────────────────

class MSTLookupService:
    """
    Service tra cứu Mã số thuế doanh nghiệp Việt Nam.

    Thứ tự lookup:
        1. SQLite cache (TTL 24h)
        2. VietQR.io Business API (free tier: 100 req/ngày)
        3. Tracuunnt.gdt.gov.vn web scrape (fallback)

    Example:
        svc = MSTLookupService(cache_dir=Path("data"))
        result = await svc.lookup_async("0123456789")
    """

    VIETQR_BASE = "https://api.vietqr.io/v2/business"
    GDT_BASE    = "https://tracuunnt.gdt.gov.vn/tcnnt/mstdn.jsp"

    def __init__(
        self,
        cache_dir: Optional[Path] = None,
        vietqr_client_id: str = "",
        vietqr_api_key: str = "",
        timeout_seconds: float = 10.0,
        enable_gdt_fallback: bool = False,
        enable_network: Optional[bool] = None,
    ):
        if cache_dir is None:
            if _is_serverless_or_cloud_db():
                cache_dir = Path(tempfile.gettempdir()) / "vnextract_cache"
            else:
                cache_dir = Path(__file__).parent.parent.parent / "data" / "cache"
        self._cache_dir = cache_dir
        self._cache: Optional[_MSTCache] = None
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            self._cache = _MSTCache(cache_dir / "mst_lookup.db")
        except (OSError, sqlite3.Error) as exc:
            logger.warning("[MST] SQLite cache unavailable (%s); using in-memory hot cache only.", exc)
            self._cache = None

        self._vietqr_client_id = vietqr_client_id
        self._vietqr_api_key = vietqr_api_key
        self._timeout = timeout_seconds
        self._enable_gdt_fallback = enable_gdt_fallback
        if enable_network is None:
            self._enable_network = os.getenv("ENABLE_ONLINE_MST_LOOKUP", "0") == "1"
        else:
            self._enable_network = bool(enable_network)

        # In-memory hot cache for ultra-fast repeat lookups within session
        self._hot_cache: dict = {}
        self._hot_cache_lock = threading.Lock()

    # ── Public API ────────────────────────────────────────────────────────────

    def lookup(self, mst: str) -> MSTLookupResult:
        """
        Đồng bộ lookup MST. Thread-safe.

        Args:
            mst: Mã số thuế (10 hoặc 13 chữ số)

        Returns:
            MSTLookupResult với đầy đủ thông tin doanh nghiệp
        """
        mst = self._normalize_mst(mst)
        if not self._validate_format(mst):
            return MSTLookupResult(
                mst=mst,
                status=MSTStatus.NOT_FOUND,
                source="format_check",
            )

        t0 = time.monotonic()

        # 1. Hot cache (in-memory)
        with self._hot_cache_lock:
            if mst in self._hot_cache:
                result = self._hot_cache[mst]
                result.cached = True
                result.source = "hot_cache"
                return result

        # 2. SQLite cache
        cached = None
        if self._cache is not None:
            try:
                cached = self._cache.get(mst)
            except (OSError, sqlite3.Error) as exc:
                logger.warning("[MST] SQLite cache read failed (%s); disabling SQLite cache.", exc)
                self._cache = None
        if cached:
            with self._hot_cache_lock:
                self._hot_cache[mst] = cached
            logger.debug("[MST] Cache hit: %s → %s", mst, cached.status)
            return cached

        # 3. Offline-first guard: skip live network calls unless explicitly opted in
        if not self._enable_network:
            return MSTLookupResult(
                mst=mst,
                status=MSTStatus.UNKNOWN,
                source="offline_local",
                lookup_duration_ms=(time.monotonic() - t0) * 1000,
            )

        # 4. Live lookup: VietQR → GDT fallback
        result = self._lookup_vietqr(mst)
        if result.status == MSTStatus.UNKNOWN and self._enable_gdt_fallback:
            result = self._lookup_gdt_crawl(mst)

        result.lookup_duration_ms = (time.monotonic() - t0) * 1000

        # Store in both caches
        if self._cache is not None:
            try:
                self._cache.set(result)
            except (OSError, sqlite3.Error) as exc:
                logger.warning("[MST] SQLite cache write failed (%s); disabling SQLite cache.", exc)
                self._cache = None
        with self._hot_cache_lock:
            self._hot_cache[mst] = result

        logger.info(
            "[MST] Lookup %s → %s (%.0fms, source=%s)",
            mst, result.status.value, result.lookup_duration_ms, result.source
        )
        return result

    def validate_against_invoice(
        self, mst: str, invoice_seller_name: Optional[str] = None
    ) -> dict:
        """
        Tra cứu MST và so sánh tên công ty với tên trên hóa đơn.

        Returns:
            {
                "mst_valid": bool,
                "name_match": bool | None,
                "name_similarity": float,
                "warnings": List[str],
                "result": MSTLookupResult
            }
        """
        result = self.lookup(mst)
        warnings = []
        name_match = None
        similarity = 0.0

        if result.status == MSTStatus.DISSOLVED:
            warnings.append(
                f"⚠️ MST {mst} thuộc doanh nghiệp ĐÃ GIẢI THỂ — hóa đơn không hợp lệ để khấu trừ VAT"
            )
        elif result.status == MSTStatus.SUSPENDED:
            warnings.append(
                f"⚠️ MST {mst} thuộc doanh nghiệp đang TẠM NGỪNG hoạt động"
            )
        elif result.status == MSTStatus.NOT_FOUND:
            warnings.append(
                f"❌ MST {mst} không tồn tại trong hệ thống Tổng cục Thuế"
            )

        # Name match check
        if invoice_seller_name and result.company_name:
            similarity = self._name_similarity(invoice_seller_name, result.company_name)
            name_match = similarity >= 0.7
            if not name_match:
                warnings.append(
                    f"⚠️ Tên công ty trên hóa đơn không khớp với MST: "
                    f"'{invoice_seller_name}' vs '{result.company_name}' (similarity={similarity:.0%})"
                )

        return {
            "mst_valid": result.is_valid,
            "name_match": name_match,
            "name_similarity": round(similarity, 3),
            "warnings": warnings,
            "result": result,
            "result_dict": result.to_dict(),
        }

    # ── VietQR.io Lookup ──────────────────────────────────────────────────────

    def _lookup_vietqr(self, mst: str) -> MSTLookupResult:
        """Tra cứu qua VietQR.io Business Info API."""
        try:
            import urllib.request
            url = f"{self.VIETQR_BASE}/{mst}"
            headers = {"Accept": "application/json"}
            if self._vietqr_client_id and self._vietqr_api_key:
                headers["x-client-id"] = self._vietqr_client_id
                headers["x-api-key"]   = self._vietqr_api_key

            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                if resp.status != 200:
                    return MSTLookupResult(mst=mst, status=MSTStatus.UNKNOWN, source="vietqr")
                raw = json.loads(resp.read().decode("utf-8"))

            return self._parse_vietqr_response(mst, raw)

        except Exception as exc:
            logger.debug("[MST] VietQR error for %s: %s", mst, exc)
            return MSTLookupResult(mst=mst, status=MSTStatus.UNKNOWN, source="vietqr_error")

    def _parse_vietqr_response(self, mst: str, raw: dict) -> MSTLookupResult:
        """Parse VietQR.io response format."""
        try:
            code = raw.get("code", "")
            if code == "00":
                data = raw.get("data", {})
                # Determine status from VietQR response
                name = data.get("name", "") or data.get("shortName", "")
                status = MSTStatus.ACTIVE if name else MSTStatus.NOT_FOUND
                return MSTLookupResult(
                    mst=mst,
                    status=status,
                    company_name=data.get("name"),
                    company_name_short=data.get("shortName"),
                    address=data.get("address"),
                    source="vietqr",
                    raw_response=data,
                )
            elif code == "01":
                return MSTLookupResult(mst=mst, status=MSTStatus.NOT_FOUND, source="vietqr")
            else:
                return MSTLookupResult(mst=mst, status=MSTStatus.UNKNOWN, source="vietqr")
        except Exception:
            return MSTLookupResult(mst=mst, status=MSTStatus.UNKNOWN, source="vietqr_parse_error")

    # ── GDT Crawl Fallback ────────────────────────────────────────────────────

    def _lookup_gdt_crawl(self, mst: str) -> MSTLookupResult:
        """
        Fallback: crawl Tổng cục Thuế tracuunnt.gdt.gov.vn
        Trả về thông tin cơ bản khi VietQR không khả dụng.
        """
        try:
            import urllib.request
            import urllib.parse

            # POST request to GDT search endpoint
            data = urllib.parse.urlencode({"mst": mst}).encode("utf-8")
            headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
            }
            req = urllib.request.Request(self.GDT_BASE, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                html = resp.read().decode("utf-8", errors="replace")

            return self._parse_gdt_html(mst, html)

        except Exception as exc:
            logger.debug("[MST] GDT crawl error for %s: %s", mst, exc)
            return MSTLookupResult(mst=mst, status=MSTStatus.UNKNOWN, source="gdt_error")

    def _parse_gdt_html(self, mst: str, html: str) -> MSTLookupResult:
        """Parse HTML response từ tracuunnt.gdt.gov.vn."""
        # Check for "Không tìm thấy" pattern
        if "Không tìm thấy" in html or "khong tim thay" in html.lower():
            return MSTLookupResult(mst=mst, status=MSTStatus.NOT_FOUND, source="gdt_crawl")

        # Extract company name from table cells
        company_name = None
        name_match = re.search(
            r'Tên doanh nghiệp[^<]*</td>\s*<td[^>]*>([^<]+)</td>',
            html, re.IGNORECASE
        )
        if name_match:
            company_name = name_match.group(1).strip()

        # Check dissolved status
        status = MSTStatus.ACTIVE
        if any(kw in html for kw in ["Đã giải thể", "giải thể", "chấm dứt hoạt động"]):
            status = MSTStatus.DISSOLVED
        elif any(kw in html for kw in ["Tạm ngừng", "tạm dừng"]):
            status = MSTStatus.SUSPENDED

        address = None
        addr_match = re.search(
            r'Địa chỉ[^<]*</td>\s*<td[^>]*>([^<]+)</td>',
            html, re.IGNORECASE
        )
        if addr_match:
            address = addr_match.group(1).strip()

        return MSTLookupResult(
            mst=mst,
            status=status,
            company_name=company_name,
            address=address,
            source="gdt_crawl",
        )

    # ── Utilities ─────────────────────────────────────────────────────────────

    @staticmethod
    def _normalize_mst(mst: str) -> str:
        """Chuẩn hóa MST: loại bỏ khoảng trắng, dấu gạch."""
        if not mst:
            return ""
        cleaned = re.sub(r"[\s\-\.]", "", str(mst).strip())
        return cleaned

    @staticmethod
    def _validate_format(mst: str) -> bool:
        """Kiểm tra định dạng MST: 10 hoặc 13 chữ số."""
        return bool(re.fullmatch(r"\d{10}|\d{13}", mst))

    @staticmethod
    def _name_similarity(a: str, b: str) -> float:
        """
        Tính độ tương đồng tên công ty (0.0 → 1.0).
        Chuẩn hóa: lowercase, bỏ dấu, loại bỏ từ loại hình DN.
        """
        def normalize(s: str) -> str:
            s = s.lower().strip()
            # Remove common legal entity words
            for word in ["công ty", "tnhh", "cổ phần", "cp", "co., ltd", "ltd",
                         "joint stock", "mtv", "một thành viên", "hợp danh",
                         "tư nhân", "dn tư nhân"]:
                s = s.replace(word, "")
            # Remove Vietnamese diacritics (simple mapping for key chars)
            replacements = [
                ("đ", "d"), ("á", "a"), ("à", "a"), ("ả", "a"), ("ã", "a"), ("ạ", "a"),
                ("ă", "a"), ("ắ", "a"), ("ặ", "a"), ("ầ", "a"), ("ấ", "a"), ("ẩ", "a"),
                ("â", "a"), ("ê", "e"), ("é", "e"), ("è", "e"), ("ê", "e"), ("ế", "e"),
                ("ề", "e"), ("ệ", "e"), ("ỉ", "i"), ("ị", "i"), ("ó", "o"), ("ò", "o"),
                ("ọ", "o"), ("ô", "o"), ("ố", "o"), ("ồ", "o"), ("ộ", "o"), ("ơ", "o"),
                ("ớ", "o"), ("ờ", "o"), ("ợ", "o"), ("ú", "u"), ("ù", "u"), ("ụ", "u"),
                ("ư", "u"), ("ứ", "u"), ("ừ", "u"), ("ự", "u"), ("ý", "y"), ("ỳ", "y"),
            ]
            for vn, en in replacements:
                s = s.replace(vn, en)
            return re.sub(r"\s+", " ", s).strip()

        na, nb = normalize(a), normalize(b)
        if not na or not nb:
            return 0.0
        if na == nb:
            return 1.0

        # Jaccard similarity on word sets
        words_a = set(na.split())
        words_b = set(nb.split())
        intersection = words_a & words_b
        union = words_a | words_b
        return len(intersection) / len(union) if union else 0.0
