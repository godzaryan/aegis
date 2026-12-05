"""Zero-dependency secret redaction primitives shared by storage, policy, exports, and API layers."""

from __future__ import annotations

import re
from typing import Any

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"sk-[A-Za-z0-9_-]{12,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]{10,}=*"), "Bearer [REDACTED_TOKEN]"),
    (
        re.compile(r"(?is)-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|secret|token|password|passwd|auth[_-]?token|session[_-]?token)\b(\s*[:=]\s*)([^\s\"',;}{]+)"
        ),
        r"\1\2[REDACTED]",
    ),
)


def redact_text(text: str) -> str:
    """Scrub API tokens, session headers, private keys, and secrets from text."""
    cleaned = text
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def redact_value(value: Any) -> Any:
    """Recursively redact secrets inside nested JSON-like dicts and lists."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact_value(v) for v in value]
    if isinstance(value, tuple):
        return [redact_value(v) for v in value]
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            lowered = key_str.lower()
            if any(marker in lowered for marker in ("secret", "password", "passwd", "private_key", "api_key", "auth_token")):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = redact_value(v)
        return sanitized
    return value
