"""SQLite FTS5 (BM25) + exact metadata retrieval for offline knowledge and recipes."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class KnowledgeCard(BaseModel):
    """Offline capability card or official docs excerpt with provenance and license."""

    model_config = ConfigDict(extra="forbid")

    doc_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    domain: str = Field(min_length=1)
    capability_id: str = Field(min_length=1)
    app: str = Field(default="")
    os_build: str = Field(default="Windows 11")
    windows_edition: str = Field(default="Home|Pro")
    version: str = Field(default="")
    source_url: str = Field(min_length=1)
    license: str = Field(min_length=1)
    last_verified_date: str = Field(min_length=1)
    trust_tier: str = Field(default="official_docs")
    excerpt: str = Field(min_length=1)


class KnowledgeIndex:
    """Single-file SQLite FTS5 + metadata retrieval engine (zero FAISS/torch overhead)."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._closed = False
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS knowledge_docs (
                rowid INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_id TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                domain TEXT NOT NULL,
                capability_id TEXT NOT NULL,
                app TEXT NOT NULL,
                os_build TEXT NOT NULL,
                windows_edition TEXT NOT NULL,
                version TEXT NOT NULL,
                source_url TEXT NOT NULL,
                license TEXT NOT NULL,
                last_verified_date TEXT NOT NULL,
                trust_tier TEXT NOT NULL,
                excerpt TEXT NOT NULL
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                doc_id,
                title,
                capability_id,
                app,
                excerpt,
                content='knowledge_docs',
                content_rowid='rowid'
            );
            """
            )
            self._conn.commit()

    def upsert_cards(self, cards: list[KnowledgeCard]) -> int:
        """Insert or replace verified knowledge cards and rebuild FTS entries atomically."""
        with self._lock:
            for card in cards:
                self._conn.execute(
                    """
                    INSERT INTO knowledge_docs (
                        doc_id, title, domain, capability_id, app, os_build,
                        windows_edition, version, source_url, license,
                        last_verified_date, trust_tier, excerpt
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(doc_id) DO UPDATE SET
                        title=excluded.title,
                        domain=excluded.domain,
                        capability_id=excluded.capability_id,
                        app=excluded.app,
                        os_build=excluded.os_build,
                        windows_edition=excluded.windows_edition,
                        version=excluded.version,
                        source_url=excluded.source_url,
                        license=excluded.license,
                        last_verified_date=excluded.last_verified_date,
                        trust_tier=excluded.trust_tier,
                        excerpt=excluded.excerpt
                    """,
                    (
                        card.doc_id,
                        card.title,
                        card.domain,
                        card.capability_id,
                        card.app,
                        card.os_build,
                        card.windows_edition,
                        card.version,
                        card.source_url,
                        card.license,
                        card.last_verified_date,
                        card.trust_tier,
                        card.excerpt,
                    ),
                )
            self._conn.execute("INSERT INTO knowledge_fts(knowledge_fts) VALUES('rebuild')")
            self._conn.commit()
            return len(cards)

    def load_seed_file(self, json_path: Path | str) -> int:
        """Validate and index a JSON list of KnowledgeCard entries."""
        raw = json.loads(Path(json_path).read_text(encoding="utf-8"))
        cards = [KnowledgeCard.model_validate(item) for item in raw]
        return self.upsert_cards(cards)

    def search(
        self,
        query: str,
        *,
        domain: str | None = None,
        capability_id: str | None = None,
        windows_edition: str | None = None,
        top_k: int = 4,
    ) -> list[dict[str, Any]]:
        """Query FTS5 BM25 with deterministic metadata filters and provenance fields."""
        tokens = ["".join(ch for ch in tok if ch.isalnum() or ch == "_") for tok in query.split()]
        clean_tokens = [t for t in tokens if t]
        if not clean_tokens:
            return []
        fts_query = " OR ".join(clean_tokens)

        where_clauses = ["knowledge_fts MATCH ?"]
        params: list[Any] = [fts_query]
        if domain:
            where_clauses.append("d.domain = ?")
            params.append(domain)
        if capability_id:
            where_clauses.append("d.capability_id = ?")
            params.append(capability_id)
        if windows_edition:
            where_clauses.append("(d.windows_edition LIKE ? OR d.windows_edition = 'Home|Pro')")
            params.append(f"%{windows_edition}%")

        params.append(top_k)
        sql = f"""
            SELECT d.*, bm25(knowledge_fts) AS rank
            FROM knowledge_fts f
            JOIN knowledge_docs d ON d.rowid = f.rowid
            WHERE {' AND '.join(where_clauses)}
            ORDER BY rank
            LIMIT ?
        """
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True
