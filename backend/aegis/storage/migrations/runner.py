"""Ordered SQL migration runner tracking applied versions in `schema_migrations`."""

from __future__ import annotations

from pathlib import Path

from aegis.storage.db import DatabaseManager, utc_now_iso

_MIGRATIONS_DIR = Path(__file__).resolve().parent


async def apply_migrations(db: DatabaseManager) -> list[int]:
    """Apply pending numeric SQL migration files in order and return newly applied versions."""
    sql_files = sorted(
        (p for p in _MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql") if p.is_file()),
        key=lambda p: int(p.name.split("_", 1)[0]),
    )
    applied_now: list[int] = []
    async with db.connect() as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        await conn.commit()

        cursor = await conn.execute("SELECT version FROM schema_migrations")
        existing = {int(row["version"]) for row in await cursor.fetchall()}
        await cursor.close()

        for path in sql_files:
            version = int(path.name.split("_", 1)[0])
            if version in existing:
                continue
            script = path.read_text(encoding="utf-8")
            await conn.executescript(script)
            await conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, path.name, utc_now_iso()),
            )
            await conn.commit()
            applied_now.append(version)

    return applied_now
