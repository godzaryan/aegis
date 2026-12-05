"""Transactional approval repository enforcing single-use nonces, action_hash match, and audit immutability."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from aegis.contracts.actions import ApprovalDecision, ScopeSpec
from aegis.contracts.errors import ApprovalError
from aegis.contracts.redaction import redact_value
from aegis.storage.db import DatabaseManager


class ApprovalRepository:
    """Stores pending approval challenges and atomically consumes one-time decisions."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def create_pending_approval(
        self,
        *,
        task_id: UUID,
        step_id: UUID,
        action_hash: str,
        scope: ScopeSpec,
        tool_id: str,
        args: dict[str, Any],
        ttl_seconds: int = 300,
    ) -> dict[str, Any]:
        """Issue a fresh server-owned approval challenge bound to canonical action_hash and scope."""
        approval_id = uuid4()
        nonce = secrets.token_urlsafe(18)
        now_dt = datetime.now(UTC)
        expires_at = (now_dt + timedelta(seconds=ttl_seconds)).isoformat()
        now = now_dt.isoformat()
        clean_args = redact_value(args)

        async with self.db.transaction() as conn:
            # Invalidate any older pending challenges for the same task so only latest applies.
            await conn.execute(
                "UPDATE approval SET status = 'superseded' WHERE task_id = ? AND status = 'pending'",
                (str(task_id),),
            )
            await conn.execute(
                """
                INSERT INTO approval (
                    id, task_id, step_id, action_hash, nonce, scope_json,
                    tool_id, args_json, decision, status, expires_at, consumed_at, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, 'pending', ?, NULL, ?)
                """,
                (
                    str(approval_id),
                    str(task_id),
                    str(step_id),
                    action_hash,
                    nonce,
                    scope.model_dump_json(),
                    tool_id,
                    json.dumps(clean_args),
                    expires_at,
                    now,
                ),
            )
            cur = await conn.execute("SELECT * FROM approval WHERE id = ?", (str(approval_id),))
            row = await cur.fetchone()
            await cur.close()
            assert row is not None
            return dict(row)

    async def get_pending_for_task(self, task_id: UUID) -> dict[str, Any] | None:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM approval WHERE task_id = ? AND status = 'pending' ORDER BY created_at DESC LIMIT 1",
                (str(task_id),),
            )
            row = await cur.fetchone()
            await cur.close()
            return dict(row) if row is not None else None

    async def get_task_approvals(self, task_id: UUID) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM approval WHERE task_id = ? ORDER BY created_at ASC",
                (str(task_id),),
            )
            rows = await cur.fetchall()
            await cur.close()
            return [dict(r) for r in rows]

    async def consume_decision(
        self,
        *,
        task_id: UUID,
        decision: ApprovalDecision,
        expected_action_hash: str | None = None,
    ) -> dict[str, Any]:
        """Transactionally verify nonce, expiry, action_hash, and single-use consumption."""
        now_dt = datetime.now(UTC)
        if decision.expires_at <= now_dt:
            raise ApprovalError("Approval token expired.")

        if expected_action_hash is not None and decision.action_hash != expected_action_hash:
            raise ApprovalError("Stale approval: action_hash mismatch.")

        async with self.db.transaction() as conn:
            cur = await conn.execute(
                "SELECT * FROM approval WHERE nonce = ? AND task_id = ?",
                (decision.nonce, str(task_id)),
            )
            row = await cur.fetchone()
            await cur.close()
            if row is None:
                raise ApprovalError("Unknown approval nonce for task.")
            if str(row["status"]) != "pending" or row["consumed_at"] is not None:
                raise ApprovalError(f"Replay rejected: approval already in status={row['status']!r}.")
            if str(row["action_hash"]) != decision.action_hash:
                raise ApprovalError("Stale approval: action_hash does not match pending request.")
            db_exp = datetime.fromisoformat(str(row["expires_at"]))
            if db_exp <= now_dt:
                await conn.execute(
                    "UPDATE approval SET status = 'expired' WHERE id = ?",
                    (row["id"],),
                )
                raise ApprovalError("Approval challenge expired.")

            new_status = {
                "approve_once": "consumed",
                "reject": "rejected",
                "modify_scope": "scope_modified",
            }[decision.decision]
            cur = await conn.execute(
                """
                UPDATE approval
                SET decision = ?, status = ?, consumed_at = ?
                WHERE id = ? AND status = 'pending' AND consumed_at IS NULL
                """,
                (decision.decision, new_status, now_dt.isoformat(), row["id"]),
            )
            if cur.rowcount != 1:
                raise ApprovalError("Concurrent approval consumption rejected.")
            cur2 = await conn.execute("SELECT * FROM approval WHERE id = ?", (row["id"],))
            updated = await cur2.fetchone()
            await cur2.close()
            assert updated is not None
            return dict(updated)
