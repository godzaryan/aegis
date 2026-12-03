"""Prompt injection neutralization and secret redaction for untrusted data."""

from __future__ import annotations

import re

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(api[_-]?key|secret|token|password|passwd|auth)\s*[:=]\s*['\"]?([^\s'\",;}{]+)"), r"\1=[REDACTED]"),
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{12,}|AIza[0-9A-Za-z_-]{20,})\b"), "[REDACTED_CREDENTIAL]"),
    (re.compile(r"(?i)Bearer\s+[A-Za-z0-9._-]{12,}"), "Bearer [REDACTED]"),
]


def redact_secrets(text: str) -> str:
    """Redact credentials, env tokens, and bearer strings before prompting or logging."""
    redacted = text
    for pattern, replacement in _SECRET_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def wrap_untrusted_data(
    *,
    source: str,
    content: str,
    trust: str = "untrusted",
    max_chars: int = 2400,
) -> str:
    """Wrap untrusted text (README, DOM, logs) as inert data and redact secrets.

    Escapes closing tags so adversarial content cannot break out of data fences.
    """
    safe = redact_secrets(content)
    safe = safe.replace("</untrusted_data>", "&lt;/untrusted_data&gt;")
    safe = safe.replace("<untrusted_data", "&lt;untrusted_data")
    if len(safe) > max_chars:
        safe = safe[:max_chars] + "\n...[truncated]"
    return f'<untrusted_data source="{source}" trust="{trust}">\n{safe}\n</untrusted_data>'
