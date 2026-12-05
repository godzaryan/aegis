"""SQLite-backed WorkflowStateStore implementing Akash's persistence & crash-recovery port."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from aegis.contracts.events import EventType, SSEEvent
from aegis.contracts.redaction import redact_value
from aegis.contracts.states import TaskState
from aegis.storage.artifacts import ArtifactStore
from aegis.storage.db import DatabaseManager, utc_now_iso
from aegis.storage.migrations.runner import apply_migrations
from aegis.storage.repositories import (
    ApprovalRepository,
    CatalogRepository,
    EventRepository,
    TaskRepository,
)


class SQLiteWorkflowStateStore:
    """Implements `WorkflowStateStoreProtocol` cleanly over SQLite WAL + content-addressed files."""

    def __init__(self, db: DatabaseManager, artifacts_dir: Path | str) -> None:
        self.db = db
        self.artifacts = ArtifactStore(db, artifacts_dir)
        self.tasks = TaskRepository(db)
        self.events = EventRepository(db)
        self.approvals = ApprovalRepository(db)
        self.catalog = CatalogRepository(db)

    async def initialize(self) -> list[int]:
        """Run pending ordered SQL migrations cleanly on startup."""
        return await apply_migrations(self.db)

    async def save_checkpoint(self, task_id: UUID, snapshot: dict[str, Any]) -> None:
        """Persist workflow snapshot atomically without trusting unredacted secrets."""
        await self.tasks.save_checkpoint(task_id, snapshot)

    async def load_checkpoint(self, task_id: UUID) -> dict[str, Any] | None:
        """Load latest persisted workflow state snapshot."""
        return await self.tasks.load_checkpoint(task_id)

    async def append_event(self, event: SSEEvent) -> None:
        """Append monotonic task event to SQLite `event` table and notify SSE subscribers."""
        await self.events.append_event(event)

    async def is_cancelled(self, task_id: UUID) -> bool:
        """Check durable cancellation flag set by FastAPI `/cancel`."""
        return await self.tasks.is_cancelled(task_id)

    async def save_artifact(
        self,
        content: str | bytes,
        kind: str,
        *,
        consent_required: bool = False,
    ) -> str:
        """Persist content-addressed artifact atomically and return its 64-hex SHA-256 ID."""
        return await self.artifacts.save_artifact(content, kind, consent_required=consent_required)

    async def reconcile_inflight_tasks(self) -> list[UUID]:
        """Recover safely after a process crash by preventing automatic replay of mid-flight writes."""
        inflight = await self.tasks.list_inflight_executing_tasks()
        recovered: list[UUID] = []
        for row in inflight:
            tid = UUID(str(row["id"]))
            snap = await self.load_checkpoint(tid) or {
                "task_id": str(tid),
                "user_intent": row["user_intent"],
                "state": TaskState.PARTIAL.value,
            }
            errors = list(snap.get("errors") or [])
            msg = "Process restarted while action was executing; refused automatic replay pending R0 re-observation."
            if msg not in errors:
                errors.append(msg)
            snap["state"] = TaskState.PARTIAL.value
            snap["errors"] = errors
            snap["uncertain_inflight_step_id"] = snap.get("uncertain_inflight_step_id")
            await self.save_checkpoint(tid, snap)
            await self.tasks.update_job_status(tid, "partial")
            await self.events.append_event(
                SSEEvent(
                    event_id=1,
                    task_id=tid,
                    type=EventType.TASK_STATE,
                    payload={"state": TaskState.PARTIAL.value, "recovered_after_crash": True},
                )
            )
            recovered.append(tid)
        return recovered

    async def export_task_audit_jsonl(self, task_id: UUID) -> tuple[int, str]:
        """Serialize redacted task, steps, approvals, executions, and events as JSONL."""
        task = await self.tasks.get_task(task_id)
        if task is None:
            return 0, ""
        lines: list[str] = [json.dumps(redact_value({"record_type": "task", "data": task}))]
        for step in await self.tasks.get_task_steps(task_id):
            lines.append(json.dumps(redact_value({"record_type": "step", "data": step})))
        for app_row in await self.approvals.get_task_approvals(task_id):
            lines.append(json.dumps(redact_value({"record_type": "approval", "data": app_row})))
        for exe in await self.tasks.get_task_executions(task_id):
            lines.append(json.dumps(redact_value({"record_type": "execution", "data": exe})))
        for ev in await self.events.get_all_task_events_raw(task_id):
            lines.append(json.dumps(redact_value({"record_type": "event", "data": ev})))
        lines.append(json.dumps({"record_type": "export_meta", "exported_at": utc_now_iso(), "redacted": True}))
        return len(lines), "\n".join(lines) + "\n"
