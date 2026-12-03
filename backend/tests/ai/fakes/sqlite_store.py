"""SQLite-WAL test reference store proving real cross-process crash/restart persistence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import aiosqlite
from aegis.ai.contracts_bridge import SSEEvent


class SqliteTestWorkflowStore:
    """Async SQLite WAL store used ONLY in `tests/ai` to verify durable persistence."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._initialized = False

    async def _ensure_schema(self, db: aiosqlite.Connection) -> None:
        if self._initialized:
            return
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.executescript(
            """
            CREATE TABLE IF NOT EXISTS checkpoints (
                task_id TEXT PRIMARY KEY,
                snapshot_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                task_id TEXT NOT NULL,
                event_id INTEGER NOT NULL,
                event_json TEXT NOT NULL,
                PRIMARY KEY (task_id, event_id)
            );
            CREATE TABLE IF NOT EXISTS cancellations (
                task_id TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS artifacts (
                sha256 TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                data BLOB NOT NULL
            );
            """
        )
        await db.commit()
        self._initialized = True

    async def save_checkpoint(self, task_id: UUID, snapshot: dict[str, Any]) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await self._ensure_schema(db)
            await db.execute(
                "INSERT INTO checkpoints(task_id, snapshot_json) VALUES (?, ?) "
                "ON CONFLICT(task_id) DO UPDATE SET snapshot_json=excluded.snapshot_json",
                (str(task_id), json.dumps(snapshot)),
            )
            await db.commit()

    async def load_checkpoint(self, task_id: UUID) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.db_path) as db:
            await self._ensure_schema(db)
            cur = await db.execute(
                "SELECT snapshot_json FROM checkpoints WHERE task_id = ?",
                (str(task_id),),
            )
            row = await cur.fetchone()
            return json.loads(row[0]) if row else None

    async def append_event(self, event: SSEEvent) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await self._ensure_schema(db)
            await db.execute(
                "INSERT OR REPLACE INTO events(task_id, event_id, event_json) VALUES (?, ?, ?)",
                (str(event.task_id), event.event_id, event.model_dump_json()),
            )
            await db.commit()

    async def list_events(self, task_id: UUID) -> list[SSEEvent]:
        async with aiosqlite.connect(self.db_path) as db:
            await self._ensure_schema(db)
            cur = await db.execute(
                "SELECT event_json FROM events WHERE task_id = ? ORDER BY event_id ASC",
                (str(task_id),),
            )
            rows = await cur.fetchall()
            return [SSEEvent.model_validate_json(r[0]) for r in rows]

    async def mark_cancelled(self, task_id: UUID) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await self._ensure_schema(db)
            await db.execute("INSERT OR IGNORE INTO cancellations(task_id) VALUES (?)", (str(task_id),))
            await db.commit()

    async def is_cancelled(self, task_id: UUID) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            await self._ensure_schema(db)
            cur = await db.execute("SELECT 1 FROM cancellations WHERE task_id = ?", (str(task_id),))
            row = await cur.fetchone()
            return row is not None

    async def save_artifact(self, content: str | bytes, kind: str) -> str:
        raw = content.encode("utf-8") if isinstance(content, str) else content
        digest = hashlib.sha256(raw).hexdigest()
        async with aiosqlite.connect(self.db_path) as db:
            await self._ensure_schema(db)
            await db.execute(
                "INSERT OR IGNORE INTO artifacts(sha256, kind, data) VALUES (?, ?, ?)",
                (digest, kind, raw),
            )
            await db.commit()
        return digest
