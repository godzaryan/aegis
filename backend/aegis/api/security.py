"""Loopback-only binding, per-launch session token, CORS, and origin/CSRF protection."""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Iterable
from urllib.parse import urlparse

from fastapi import Header, HTTPException, Request, status

_ALLOWED_BIND_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def validate_bind_host(host: str) -> str:
    """Enforce strictly local binding (rejects 0.0.0.0 and non-loopback interfaces)."""
    cleaned = host.strip().lower()
    if cleaned not in _ALLOWED_BIND_HOSTS:
        raise ValueError(f"AEGIS backend must bind to loopback only (127.0.0.1/localhost), got {host!r}.")
    return host


def generate_session_token() -> str:
    """Return a high-entropy random per-launch local session token."""
    return secrets.token_urlsafe(32)


def is_loopback_origin(origin: str) -> bool:
    """Verify Origin/Referer points strictly to http://localhost or http://127.0.0.1 / [::1]."""
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    return host in {"127.0.0.1", "localhost", "::1"}


class LocalAuthGuard:
    """FastAPI dependency validating session token and same-origin/CSRF checks."""

    def __init__(self, session_token: str, allowed_origins: Iterable[str] = ()) -> None:
        self._token = session_token
        self.allowed_origins = {o.rstrip("/").lower() for o in allowed_origins if o}

    def verify_origin(self, request: Request) -> None:
        origin = request.headers.get("origin")
        if origin is not None:
            norm = origin.rstrip("/").lower()
            if not is_loopback_origin(norm):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Non-loopback Origin rejected.",
                )
            if self.allowed_origins and norm not in self.allowed_origins:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Origin not in local allowlist.",
                )

    def verify_token(
        self,
        request: Request,
        x_aegis_token: str | None = Header(default=None, alias="X-AEGIS-Token"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> str:
        # Never accept token in query params so URLs and access logs stay clean.
        if "token" in request.query_params or "access_token" in request.query_params:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Session tokens must not be transmitted in URL query parameters.",
            )

        self.verify_origin(request)

        candidate = x_aegis_token
        if not candidate and authorization:
            parts = authorization.split(" ", 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                candidate = parts[1].strip()

        if not candidate or not hmac.compare_digest(candidate, self._token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing local AEGIS session token.",
            )

        if request.method not in _SAFE_METHODS:
            # Explicit custom-header / Fetch-Site defense against cross-site form posts.
            sec_site = (request.headers.get("sec-fetch-site") or "").lower()
            if sec_site and sec_site not in {"same-origin", "same-site", "none"}:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Cross-site write rejected.",
                )
        return candidate
