"""Content-addressed local artifact storage with atomic writes, SHA-256 verification, and redaction."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from aegis.contracts.errors import InvalidRequestError, ScopeViolationError
from aegis.contracts.redaction import redact_text
from aegis.storage.db import DatabaseManager, utc_now_iso

_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
_TEXT_ARTIFACT_KINDS = frozenset({"stdout", "stderr", "log", "diff", "report", "jsonl", "text"})


def _normalize_sha256(digest: str) -> str:
    clean = digest[7:] if digest.lower().startswith("sha256:") else digest
    lowered = clean.lower()
    if not _SHA256_HEX.match(lowered):
        raise InvalidRequestError(f"Invalid SHA-256 artifact digest: {digest!r}")
    return lowered


class ArtifactStore:
    """Stores artifacts on local disk by SHA-256 while indexing metadata in SQLite."""

    def __init__(self, db: DatabaseManager, artifacts_dir: Path | str) -> None:
        self.db = db
        self.root = Path(artifacts_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _artifact_path(self, sha256: str) -> Path:
        norm = _normalize_sha256(sha256)
        candidate = (self.root / norm[:2] / norm).resolve()
        if self.root not in candidate.parents:
            raise ScopeViolationError("Artifact path resolved outside content store.")
        return candidate

    async def save_artifact(
        self,
        content: str | bytes,
        kind: str,
        *,
        consent_required: bool = False,
        redaction_class: str | None = None,
    ) -> str:
        """Redact sensitive text kinds if applicable, write atomically by SHA-256, and index in SQLite."""
        if isinstance(content, str):
            text_out = redact_text(content)
            raw_bytes = text_out.encode("utf-8")
            eff_redaction = redaction_class or "redacted"
        else:
            if kind.lower() in _TEXT_ARTIFACT_KINDS:
                decoded = content.decode("utf-8", errors="replace")
                raw_bytes = redact_text(decoded).encode("utf-8")
                eff_redaction = redaction_class or "redacted"
            else:
                raw_bytes = content
                eff_redaction = redaction_class or ("sensitive" if consent_required else "binary")

        digest = hashlib.sha256(raw_bytes).hexdigest()
        dest = self._artifact_path(digest)
        dest.parent.mkdir(parents=True, exist_ok=True)

        if not dest.exists():
            fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(dest.parent))
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(raw_bytes)
                os.replace(tmp_name, dest)
            except Exception:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
                raise

        now = utc_now_iso()
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO artifact (sha256, kind, path, redaction_class, size, consent_required, retained, created_at, deleted_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, NULL)
                ON CONFLICT(sha256) DO UPDATE SET
                    deleted_at = NULL,
                    retained = 1
                """,
                (
                    digest,
                    kind,
                    f"{digest[:2]}/{digest}",
                    eff_redaction,
                    len(raw_bytes),
                    1 if consent_required else 0,
                    now,
                ),
            )
        return digest

    async def get_artifact(self, sha256: str, *, consent_granted: bool = False) -> tuple[dict[str, Any], bytes] | None:
        """Read and verify SHA-256 integrity of an artifact; enforce consent on sensitive items."""
        norm = _normalize_sha256(sha256)
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT * FROM artifact WHERE sha256 = ?", (norm,))
            row = await cur.fetchone()
            await cur.close()
        if row is None or row["deleted_at"] is not None:
            return None
        if int(row["consent_required"]) == 1 and not consent_granted:
            raise ScopeViolationError("Explicit user consent required to access sensitive artifact.")
        path = self._artifact_path(norm)
        if not path.is_file():
            return None
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != norm:
            raise InvalidRequestError(f"Artifact integrity check failed for {norm}")
        return dict(row), data

    async def delete_artifact(self, sha256: str, *, consent_granted: bool = False) -> tuple[bool, str]:
        """Delete artifact bytes and mark retention row deleted with consent validation."""
        norm = _normalize_sha256(sha256)
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT * FROM artifact WHERE sha256 = ?", (norm,))
            row = await cur.fetchone()
            await cur.close()
        if row is None or row["deleted_at"] is not None:
            return False, "Artifact not found or already deleted."
        if int(row["consent_required"]) == 1 and not consent_granted:
            raise ScopeViolationError("Explicit deletion consent required for protected artifact.")

        path = self._artifact_path(norm)
        if path.is_file():
            path.unlink()

        async with self.db.transaction() as conn:
            await conn.execute(
                "UPDATE artifact SET retained = 0, deleted_at = ? WHERE sha256 = ?",
                (utc_now_iso(), norm),
            )
        return True, "Artifact deleted."
