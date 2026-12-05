"""SQLite repositories for tasks, steps, executions, checkpoints, and bounded jobs."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

from aegis.contracts.actions import ScopeSpec
from aegis.contracts.redaction import redact_text, redact_value
from aegis.contracts.states import TaskState
from aegis.storage.db import DatabaseManager, utc_now_iso


class TaskRepository:
    """Parameterized SQL operations for `task`, `step`, `execution`, `checkpoint`, and `job`."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def create_task(
        self,
        *,
        task_id: UUID,
        user_intent: str,
        scope: ScopeSpec,
        workspace_id: str | None = None,
        idempotency_key: str | None = None,
        retention_policy: str = "standard",
    ) -> dict[str, Any]:
        """Insert a task row + queued job row atomically; return existing row if idempotency_key matches."""
        now = utc_now_iso()
        clean_intent = redact_text(user_intent)
        scope_json = scope.model_dump_json()
        async with self.db.transaction() as conn:
            if idempotency_key is not None:
                cur = await conn.execute(
                    "SELECT * FROM task WHERE idempotency_key = ?",
                    (idempotency_key,),
                )
                existing = await cur.fetchone()
                await cur.close()
                if existing is not None:
                    return dict(existing)

            await conn.execute(
                """
                INSERT INTO task (id, user_intent, state, created_at, updated_at, scope_json, workspace_id, retention_policy, idempotency_key, cancelled)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    str(task_id),
                    clean_intent,
                    TaskState.RECEIVED.value,
                    now,
                    now,
                    scope_json,
                    workspace_id,
                    retention_policy,
                    idempotency_key,
                ),
            )
            await conn.execute(
                """
                INSERT INTO job (id, task_id, status, worker_id, queued_at)
                VALUES (?, ?, 'queued', 'single-worker', ?)
                """,
                (str(uuid4()), str(task_id), now),
            )
            cur = await conn.execute("SELECT * FROM task WHERE id = ?", (str(task_id),))
            created = await cur.fetchone()
            await cur.close()
            assert created is not None
            return dict(created)

    async def ensure_task_exists(self, *, task_id: UUID, scope: ScopeSpec, user_intent: str = "broker-task") -> None:
        now = utc_now_iso()
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT OR IGNORE INTO task (id, user_intent, state, created_at, updated_at, scope_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(task_id), redact_text(user_intent), TaskState.RECEIVED.value, now, now, scope.model_dump_json()),
            )

    async def get_task(self, task_id: UUID) -> dict[str, Any] | None:
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT * FROM task WHERE id = ?", (str(task_id),))
            row = await cur.fetchone()
            await cur.close()
            return dict(row) if row is not None else None

    async def save_checkpoint(
        self,
        task_id: UUID,
        snapshot: dict[str, Any],
    ) -> None:
        """Persist checkpoint snapshot and synchronize `task` state & `step` rows atomically."""
        now = utc_now_iso()
        sanitized = redact_value(snapshot)
        state_val = str(sanitized.get("state", TaskState.RECEIVED.value))
        cancelled = 1 if sanitized.get("cancelled") else 0
        errors = sanitized.get("errors") or []
        err_msg = "; ".join(str(e) for e in errors) if errors else None
        final_report = sanitized.get("final_report")
        scope_obj = sanitized.get("confirmed_scope")

        async with self.db.transaction() as conn:
            cur = await conn.execute("SELECT id FROM task WHERE id = ?", (str(task_id),))
            exists = await cur.fetchone()
            await cur.close()
            if exists is None:
                # Support direct AI workflow unit runners creating checkpoints without HTTP POST /tasks
                intent = redact_text(str(sanitized.get("user_intent", "workflow-task")))
                scope_json = json.dumps(scope_obj or {"paths": [], "apps": [], "domains": [], "capabilities": []})
                await conn.execute(
                    """
                    INSERT INTO task (id, user_intent, state, created_at, updated_at, scope_json, cancelled, error_message, final_report_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(task_id),
                        intent,
                        state_val,
                        now,
                        now,
                        scope_json,
                        cancelled,
                        err_msg,
                        json.dumps(final_report) if final_report is not None else None,
                    ),
                )
            else:
                await conn.execute(
                    """
                    UPDATE task
                    SET state = ?, updated_at = ?, cancelled = MAX(cancelled, ?), error_message = ?,
                        final_report_json = COALESCE(?, final_report_json),
                        scope_json = COALESCE(?, scope_json)
                    WHERE id = ?
                    """,
                    (
                        state_val,
                        now,
                        cancelled,
                        err_msg,
                        json.dumps(final_report) if final_report is not None else None,
                        json.dumps(scope_obj) if isinstance(scope_obj, dict) else None,
                        str(task_id),
                    ),
                )

            await conn.execute(
                """
                INSERT INTO checkpoint (task_id, snapshot_json, state, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    snapshot_json = excluded.snapshot_json,
                    state = excluded.state,
                    updated_at = excluded.updated_at
                """,
                (str(task_id), json.dumps(sanitized), state_val, now),
            )

    async def load_checkpoint(self, task_id: UUID) -> dict[str, Any] | None:
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT snapshot_json FROM checkpoint WHERE task_id = ?", (str(task_id),))
            row = await cur.fetchone()
            await cur.close()
            if row is None:
                return None
            return json.loads(str(row["snapshot_json"]))

    async def mark_cancelled(self, task_id: UUID) -> dict[str, Any] | None:
        """Mark task durably cancelled and update pending jobs idempotently."""
        now = utc_now_iso()
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                UPDATE task
                SET cancelled = 1,
                    updated_at = ?,
                    state = CASE
                        WHEN state IN ('COMPLETED', 'FAILED', 'PARTIAL', 'CANCELLED') THEN state
                        ELSE 'CANCELLED'
                    END
                WHERE id = ?
                """,
                (now, str(task_id)),
            )
            await conn.execute(
                """
                UPDATE job
                SET status = 'cancelled', finished_at = COALESCE(finished_at, ?)
                WHERE task_id = ? AND status IN ('queued', 'running')
                """,
                (now, str(task_id)),
            )
            await conn.execute(
                """
                UPDATE approval
                SET status = 'invalidated'
                WHERE task_id = ? AND status = 'pending'
                """,
                (str(task_id),),
            )
            cur = await conn.execute("SELECT * FROM task WHERE id = ?", (str(task_id),))
            row = await cur.fetchone()
            await cur.close()
            return dict(row) if row is not None else None

    async def is_cancelled(self, task_id: UUID) -> bool:
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT cancelled, state FROM task WHERE id = ?", (str(task_id),))
            row = await cur.fetchone()
            await cur.close()
            if row is None:
                return False
            return int(row["cancelled"]) == 1 or str(row["state"]) == TaskState.CANCELLED.value

    async def upsert_step(
        self,
        *,
        step_id: UUID,
        task_id: UUID,
        plan_index: int,
        tool_id: str,
        goal: str,
        state: str,
        retry_count: int,
        request_hash: str,
        idempotency_key: str,
        inputs: dict[str, Any],
        expected_outcomes: list[dict[str, Any]],
    ) -> None:
        now = utc_now_iso()
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO step (
                    id, task_id, plan_index, tool_id, goal, state, retry_count,
                    request_hash, idempotency_key, inputs_json, expected_outcomes_json,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    state = excluded.state,
                    retry_count = excluded.retry_count,
                    request_hash = excluded.request_hash,
                    inputs_json = excluded.inputs_json,
                    updated_at = excluded.updated_at
                """,
                (
                    str(step_id),
                    str(task_id),
                    plan_index,
                    tool_id,
                    redact_text(goal),
                    state,
                    retry_count,
                    request_hash,
                    idempotency_key,
                    json.dumps(redact_value(inputs)),
                    json.dumps(redact_value(expected_outcomes)),
                    now,
                    now,
                ),
            )

    async def append_execution(
        self,
        *,
        task_id: UUID,
        step_id: UUID,
        attempt_number: int,
        input_hash: str,
        result: dict[str, Any],
        verification: dict[str, Any] | None = None,
    ) -> str:
        """Append an immutable execution audit row; never overwrites historical attempts."""
        exec_id = str(uuid4())
        now = utc_now_iso()
        sanitized_res = redact_value(result)
        sanitized_ver = redact_value(verification) if verification is not None else None
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO execution (
                    id, step_id, task_id, attempt_number, input_hash,
                    before_ref, after_ref, stdout_ref, stderr_ref,
                    screenshot_ref, test_report_ref, result_json, verification_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    exec_id,
                    str(step_id),
                    str(task_id),
                    attempt_number,
                    input_hash,
                    sanitized_res.get("before_ref"),
                    sanitized_res.get("after_ref"),
                    sanitized_res.get("stdout_ref"),
                    sanitized_res.get("stderr_ref"),
                    sanitized_res.get("screenshot_ref"),
                    sanitized_res.get("test_report_ref"),
                    json.dumps(sanitized_res),
                    json.dumps(sanitized_ver) if sanitized_ver is not None else None,
                    now,
                ),
            )
        return exec_id

    async def get_task_steps(self, task_id: UUID) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM step WHERE task_id = ? ORDER BY plan_index ASC, created_at ASC",
                (str(task_id),),
            )
            rows = await cur.fetchall()
            await cur.close()
            return [dict(r) for r in rows]

    async def get_task_executions(self, task_id: UUID) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM execution WHERE task_id = ? ORDER BY created_at ASC, rowid ASC",
                (str(task_id),),
            )
            rows = await cur.fetchall()
            await cur.close()
            return [dict(r) for r in rows]

    async def has_completed_idempotent_step(self, task_id: UUID, idempotency_key: str) -> bool:
        """Detect duplicate execution attempt on an already-succeeded step idempotency key."""
        async with self.db.connect() as conn:
            cur = await conn.execute(
                """
                SELECT s.state FROM step s
                WHERE s.task_id = ? AND s.idempotency_key = ?
                """,
                (str(task_id), idempotency_key),
            )
            row = await cur.fetchone()
            await cur.close()
            return row is not None and str(row["state"]) in {"VERIFIED", "COMPLETED"}

    async def update_job_status(self, task_id: UUID, status: str) -> None:
        now = utc_now_iso()
        async with self.db.transaction() as conn:
            if status == "running":
                await conn.execute(
                    "UPDATE job SET status = 'running', started_at = COALESCE(started_at, ?) WHERE task_id = ?",
                    (now, str(task_id)),
                )
            else:
                await conn.execute(
                    "UPDATE job SET status = ?, finished_at = ? WHERE task_id = ?",
                    (status, now, str(task_id)),
                )

    async def list_inflight_executing_tasks(self) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM task WHERE state = ?",
                (TaskState.EXECUTING.value,),
            )
            rows = await cur.fetchall()
            await cur.close()
            return [dict(r) for r in rows]
