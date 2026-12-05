"""Atomic SQLite WAL + content-addressed artifact backup and non-destructive restore."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aegis.contracts.errors import InvalidRequestError


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_backup(
    *,
    db_path: Path | str,
    artifacts_dir: Path | str,
    backup_dir: Path | str,
) -> dict[str, Any]:
    """Create a consistent SQLite online backup + artifact snapshot with SHA-256 manifest."""
    src_db = Path(db_path).resolve()
    src_art = Path(artifacts_dir).resolve()
    dst_root = Path(backup_dir).resolve()
    dst_root.mkdir(parents=True, exist_ok=True)
    if not src_db.is_file():
        raise InvalidRequestError(f"Source database not found: {src_db}")

    dst_db = dst_root / src_db.name
    with closing(sqlite3.connect(src_db)) as src_conn, closing(sqlite3.connect(dst_db)) as dst_conn:
        src_conn.backup(dst_conn)

    dst_art = dst_root / "artifacts"
    copied_artifacts = 0
    artifact_hashes: dict[str, str] = {}
    if src_art.is_dir():
        for item in sorted(src_art.rglob("*")):
            if item.is_file():
                rel = item.relative_to(src_art).as_posix()
                target = dst_art / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
                artifact_hashes[rel] = _sha256_file(target)
                copied_artifacts += 1

    manifest = {
        "schema_version": "1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "db_filename": src_db.name,
        "db_sha256": _sha256_file(dst_db),
        "artifact_count": copied_artifacts,
        "artifact_hashes": artifact_hashes,
    }
    (dst_root / "backup_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def restore_backup_non_destructive(
    *,
    backup_dir: Path | str,
    target_data_dir: Path | str,
) -> dict[str, Any]:
    """Verify backup digests and restore SQLite + artifacts without deleting existing user files."""
    src_root = Path(backup_dir).resolve()
    target_root = Path(target_data_dir).resolve()
    target_root.mkdir(parents=True, exist_ok=True)

    manifest_path = src_root / "backup_manifest.json"
    if not manifest_path.is_file():
        raise InvalidRequestError(f"Backup manifest missing in {src_root}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    src_db = src_root / str(manifest["db_filename"])
    if not src_db.is_file() or _sha256_file(src_db) != str(manifest["db_sha256"]):
        raise InvalidRequestError("Backed-up database missing or failed SHA-256 verification.")

    src_art = src_root / "artifacts"
    for rel, expected_sha in dict(manifest.get("artifact_hashes", {})).items():
        art_file = (src_art / rel).resolve()
        if src_art.resolve() not in art_file.parents or not art_file.is_file():
            raise InvalidRequestError(f"Backed-up artifact missing or escaped root: {rel}")
        if _sha256_file(art_file) != expected_sha:
            raise InvalidRequestError(f"Backed-up artifact checksum mismatch: {rel}")

    target_db = target_root / str(manifest["db_filename"])
    preserved_previous_db: str | None = None
    if target_db.exists():
        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        bak_path = target_root / f"{target_db.stem}.pre_restore_{ts}{target_db.suffix}"
        with closing(sqlite3.connect(target_db)) as cur_conn, closing(sqlite3.connect(bak_path)) as bak_conn:
            cur_conn.backup(bak_conn)
        preserved_previous_db = str(bak_path)

    tmp_db = target_root / f".{target_db.name}.restoring"
    with closing(sqlite3.connect(src_db)) as b_conn, closing(sqlite3.connect(tmp_db)) as r_conn:
        b_conn.backup(r_conn)
    os.replace(tmp_db, target_db)
    # Remove stale WAL/SHM sidecars left from the overwritten DB image (after backing it up above).
    for sidecar in (target_root / f"{target_db.name}-wal", target_root / f"{target_db.name}-shm"):
        if sidecar.exists():
            sidecar.unlink()

    target_art = target_root / "artifacts"
    target_art.mkdir(parents=True, exist_ok=True)
    restored_artifacts = 0
    for rel in dict(manifest.get("artifact_hashes", {})):
        dst_item = (target_art / rel).resolve()
        dst_item.parent.mkdir(parents=True, exist_ok=True)
        if not dst_item.exists():
            shutil.copy2(src_art / rel, dst_item)
        restored_artifacts += 1

    return {
        "restored_db": str(target_db),
        "preserved_previous_db": preserved_previous_db,
        "restored_artifacts": restored_artifacts,
    }
