"""Durable monotonic SSE event repository with reconnect replay."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from typing import Any
from uuid import UUID, uuid4

from aegis.contracts.actions import ScopeSpec
from aegis.contracts.events import EventType, SSEEvent
from aegis.contracts.redaction import redact_value
from aegis.contracts.states import TaskState
from aegis.storage.db import DatabaseManager, utc_now_iso


class EventRepository:
    """Appends monotonic `event` rows per task and notifies live SSE subscribers."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self._subscribers: dict[UUID, set[asyncio.Queue[SSEEvent]]] = defaultdict(set)

    async def append_event(self, event: SSEEvent) -> SSEEvent:
        """Persist monotonic SSEEvent safely (assigning next event_id on collision if needed) and notify listeners."""
        sanitized_payload = redact_value(event.payload)
        now = utc_now_iso()
        stored_event = event.model_copy(update={"payload": sanitized_payload})

        async with self.db.transaction() as conn:
            # Ensure foreign key task exists even when called standalone in unit fixtures
            cur = await conn.execute("SELECT id FROM task WHERE id = ?", (str(event.task_id),))
            exists = await cur.fetchone()
            await cur.close()
            if exists is None:
                await conn.execute(
                    "INSERT INTO task (id, user_intent, state, created_at, updated_at, scope_json) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        str(event.task_id),
                        "event-stream-task",
                        TaskState.RECEIVED.value,
                        now,
                        now,
                        ScopeSpec().model_dump_json(),
                    ),
                )

            cur = await conn.execute(
                "SELECT COALESCE(MAX(event_id), 0) AS max_id FROM event WHERE task_id = ?",
                (str(event.task_id),),
            )
            row = await cur.fetchone()
            await cur.close()
            next_id = int(row["max_id"]) + 1 if row is not None else 1
            eff_id = max(event.event_id, next_id)
            if eff_id != stored_event.event_id:
                stored_event = stored_event.model_copy(update={"event_id": eff_id})

            await conn.execute(
                """
                INSERT INTO event (id, task_id, event_id, step_id, schema_version, type, timestamp, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    str(stored_event.task_id),
                    stored_event.event_id,
                    str(stored_event.step_id) if stored_event.step_id else None,
                    stored_event.schema_version,
                    stored_event.type.value,
                    stored_event.timestamp.isoformat(),
                    json.dumps(stored_event.payload),
                ),
            )

        for q in list(self._subscribers.get(stored_event.task_id, set())):
            q.put_nowait(stored_event)
        return stored_event

    async def get_events_after(self, task_id: UUID, after_event_id: int = 0) -> list[SSEEvent]:
        """Return ordered SSE events strictly after `after_event_id` for Last-Event-ID replay."""
        async with self.db.connect() as conn:
            cur = await conn.execute(
                """
                SELECT * FROM event
                WHERE task_id = ? AND event_id > ?
                ORDER BY event_id ASC
                """,
                (str(task_id), after_event_id),
            )
            rows = await cur.fetchall()
            await cur.close()
        result: list[SSEEvent] = []
        for row in rows:
            result.append(
                SSEEvent(
                    schema_version=str(row["schema_version"]),
                    event_id=int(row["event_id"]),
                    task_id=UUID(str(row["task_id"])),
                    step_id=UUID(str(row["step_id"])) if row["step_id"] else None,
                    type=EventType(str(row["type"])),
                    timestamp=row["timestamp"],
                    payload=json.loads(str(row["payload_json"])),
                )
            )
        return result

    def subscribe(self, task_id: UUID) -> asyncio.Queue[SSEEvent]:
        q: asyncio.Queue[SSEEvent] = asyncio.Queue()
        self._subscribers[task_id].add(q)
        return q

    def unsubscribe(self, task_id: UUID, q: asyncio.Queue[SSEEvent]) -> None:
        subs = self._subscribers.get(task_id)
        if subs and q in subs:
            subs.remove(q)
            if not subs:
                self._subscribers.pop(task_id, None)

    async def get_all_task_events_raw(self, task_id: UUID) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM event WHERE task_id = ? ORDER BY event_id ASC",
                (str(task_id),),
            )
            rows = await cur.fetchall()
            await cur.close()
            return [dict(r) for r in rows]
