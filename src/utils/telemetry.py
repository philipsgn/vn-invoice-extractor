# -*- coding: utf-8 -*-
"""
Structured Telemetry & PII/MST Redaction (P2.1 — Roadmap 2027).

Ensures logs and operational events never leak raw Vietnamese tax IDs (MST),
bank account numbers, email addresses, or bearer/API keys (both string and numeric types).
"""

import json
import logging
import re
from typing import Any, Dict, Optional

logger = logging.getLogger("invoice_api.telemetry")

_SENSITIVE_KEY_MARKERS = (
    "mst",
    "tax_id",
    "tax_code",
    "account",
    "stk",
    "email",
    "token",
    "secret",
    "password",
    "authorization",
    "signature",
    "api_key",
    "apikey",
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_KV_SECRET_RE = re.compile(
    r"""(["']?(?:api[_\-]?key|apikey|secret|token|password|passwd|access[_\-]?key)["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;"']+)""",
    re.IGNORECASE,
)
_MST_LABEL_RE = re.compile(
    r"((?:MST|mã\s*số\s*thuế|tax[_\s]*id|tax[_\s]*code)\s*[:=\s#\-]*)\b(\d{10}(?:-?\d{3})?)\b",
    re.IGNORECASE,
)
_ACCT_LABEL_RE = re.compile(
    r"((?:STK|TK|tài\s*khoản|tai\s*khoan|account)\s*[:=\s#\-]*)\b(\d{8,16})\b",
    re.IGNORECASE,
)


def _mask_digits(val: str, keep_tail: int = 3) -> str:
    digits = re.sub(r"\D", "", val)
    if len(digits) <= keep_tail:
        return "***"
    return f"{'*' * (len(digits) - keep_tail)}{digits[-keep_tail:]}"


def redact_sensitive_text(text: str) -> str:
    """Redacts emails, bearer tokens, inline api_key/secret pairs, labeled MSTs, and bank accounts."""
    out = str(text or "")
    out = _EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    out = _BEARER_RE.sub(r"\1[REDACTED_TOKEN]", out)
    out = _KV_SECRET_RE.sub(r"\1[REDACTED_SECRET]", out)
    out = _MST_LABEL_RE.sub(lambda m: f"{m.group(1)}{_mask_digits(m.group(2), 3)}", out)
    out = _ACCT_LABEL_RE.sub(lambda m: f"{m.group(1)}{_mask_digits(m.group(2), 4)}", out)
    return out


def _redact_sensitive_scalar(val_str: str, key_low: str) -> str:
    if any(k in key_low for k in ("token", "secret", "password", "authorization", "api_key", "apikey", "signature")):
        return "[REDACTED_SECRET]"
    if "email" in key_low:
        return "[REDACTED_EMAIL]"
    digits = re.sub(r"\D", "", val_str)
    if len(digits) >= 8:
        return _mask_digits(digits, 3)
    return "[REDACTED]"


def redact_payload(data: Any, *, _key_hint: str = "") -> Any:
    """Recursively redacts sensitive fields (strings and numbers) and inline PII/MST patterns."""
    if isinstance(data, dict):
        return {str(k): redact_payload(v, _key_hint=str(k).lower()) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [redact_payload(item, _key_hint=_key_hint) for item in data]

    key_low = _key_hint.lower()
    is_sensitive_key = any(marker in key_low for marker in _SENSITIVE_KEY_MARKERS)

    if isinstance(data, str):
        if is_sensitive_key:
            return _redact_sensitive_scalar(data, key_low)
        return redact_sensitive_text(data)

    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if is_sensitive_key:
            raw_num = str(int(data)) if isinstance(data, int) or float(data).is_integer() else str(data)
            return _redact_sensitive_scalar(raw_num, key_low)

    return data


def emit_structured_event(
    event_name: str,
    *,
    request_id: str,
    workspace_id: str,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Builds and logs a PII/MST-redacted structured telemetry event."""
    safe_event = {
        "event": str(event_name or ""),
        "request_id": str(request_id or ""),
        "workspace_id": str(workspace_id or ""),
        "data": redact_payload(payload or {}),
    }
    logger.info("[TELEMETRY] %s", json.dumps(safe_event, ensure_ascii=False))
    return safe_event
