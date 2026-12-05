"""Async SQLite WAL connection management and UTC helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite


def utc_now_iso() -> str:
    """Return canonical UTC ISO-8601 timestamp string."""
    return datetime.now(UTC).isoformat()


class DatabaseManager:
    """Manages SQLite connections with WAL mode, foreign keys, and busy handling."""

    def __init__(self, db_path: Path | str, *, busy_timeout_ms: int = 5000) -> None:
        self.raw_path = str(db_path)
        self.is_memory = self.raw_path == ":memory:"
        self.db_path = None if self.is_memory else Path(db_path).resolve()
        self.busy_timeout_ms = busy_timeout_ms
        self._mem_conn: aiosqlite.Connection | None = None

    async def _configure(self, conn: aiosqlite.Connection) -> aiosqlite.Connection:
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA foreign_keys = ON")
        await conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
        if not self.is_memory:
            await conn.execute("PRAGMA journal_mode = WAL")
            await conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[aiosqlite.Connection]:
        """Yield a configured SQLite connection, reusing shared connection for `:memory:`."""
        if self.is_memory:
            if self._mem_conn is None:
                self._mem_conn = await aiosqlite.connect(":memory:")
                await self._configure(self._mem_conn)
            yield self._mem_conn
            return

        assert self.db_path is not None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self.db_path)
        try:
            await self._configure(conn)
            yield conn
        finally:
            await conn.close()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Run atomic SQLite operations with automatic commit/rollback."""
        async with self.connect() as conn:
            try:
                await conn.execute("BEGIN IMMEDIATE")
                yield conn
                await conn.commit()
            except Exception:
                await conn.rollback()
                raise

    async def verify_wal_enabled(self) -> bool:
        """Check whether WAL mode is active (returns True on file DBs using WAL, False in-memory)."""
        async with self.connect() as conn:
            cursor = await conn.execute("PRAGMA journal_mode")
            row = await cursor.fetchone()
            await cursor.close()
            if row is None:
                return False
            return str(row[0]).lower() == "wal"

    async def close(self) -> None:
        if self._mem_conn is not None:
            await self._mem_conn.close()
            self._mem_conn = None
