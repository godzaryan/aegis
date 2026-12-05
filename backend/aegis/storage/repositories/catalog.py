"""Repositories for capabilities, workspaces, repo_index, benchmark_run, preferences, settings, and metrics."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from aegis.contracts.api_models import SettingsPatchRequest, SettingsResponse
from aegis.contracts.errors import ScopeViolationError
from aegis.contracts.redaction import redact_value
from aegis.storage.db import DatabaseManager, utc_now_iso


class CatalogRepository:
    """Persistence operations for capabilities, workspaces, repo indices, benchmarks, settings, and preferences."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def upsert_capability(
        self,
        *,
        capability_id: str,
        tool_id: str,
        version: str,
        supported_builds: list[str],
        adapter: str,
        risk: str,
        verifier: str,
        args_schema: dict[str, Any],
        status: str = "supported",
        description: str = "",
    ) -> None:
        now = utc_now_iso()
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO capability (
                    id, tool_id, version, supported_builds_json, adapter, risk,
                    verifier, args_schema_json, status, description, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    tool_id = excluded.tool_id,
                    version = excluded.version,
                    supported_builds_json = excluded.supported_builds_json,
                    adapter = excluded.adapter,
                    risk = excluded.risk,
                    verifier = excluded.verifier,
                    args_schema_json = excluded.args_schema_json,
                    status = excluded.status,
                    description = excluded.description,
                    updated_at = excluded.updated_at
                """,
                (
                    capability_id,
                    tool_id,
                    version,
                    json.dumps(supported_builds),
                    adapter,
                    risk,
                    verifier,
                    json.dumps(args_schema),
                    status,
                    description,
                    now,
                ),
            )

    async def list_capabilities(self) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT * FROM capability ORDER BY id ASC")
            rows = await cur.fetchall()
            await cur.close()
            return [
                {
                    "capability_id": r["id"],
                    "tool_id": r["tool_id"],
                    "version": r["version"],
                    "supported_builds": json.loads(str(r["supported_builds_json"])),
                    "adapter": r["adapter"],
                    "risk": r["risk"],
                    "verifier": r["verifier"],
                    "args_schema": json.loads(str(r["args_schema_json"])),
                    "status": r["status"],
                    "description": r["description"],
                }
                for r in rows
            ]

    async def create_workspace(self, *, root_path: str, label: str | None = None) -> dict[str, Any]:
        ws_id = f"ws-{uuid4().hex[:12]}"
        now = utc_now_iso()
        eff_label = label or root_path
        async with self.db.transaction() as conn:
            await conn.execute(
                "INSERT INTO workspace (id, root_path, label, created_at) VALUES (?, ?, ?, ?)",
                (ws_id, root_path, eff_label, now),
            )
            cur = await conn.execute("SELECT * FROM workspace WHERE id = ?", (ws_id,))
            row = await cur.fetchone()
            await cur.close()
            assert row is not None
            return dict(row)

    async def get_workspace(self, workspace_id: str) -> dict[str, Any] | None:
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT * FROM workspace WHERE id = ?", (workspace_id,))
            row = await cur.fetchone()
            await cur.close()
            return dict(row) if row is not None else None

    async def upsert_repo_index(self, *, repo_id: str, commit_hash: str, metadata: dict[str, Any]) -> None:
        now = utc_now_iso()
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO repo_index (repo_id, commit_hash, metadata_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(repo_id, commit_hash) DO UPDATE SET
                    metadata_json = excluded.metadata_json,
                    updated_at = excluded.updated_at
                """,
                (repo_id, commit_hash, json.dumps(redact_value(metadata)), now),
            )

    async def get_repo_index(self, repo_id: str, commit_hash: str | None = None) -> dict[str, Any] | None:
        async with self.db.connect() as conn:
            if commit_hash is not None:
                cur = await conn.execute(
                    "SELECT * FROM repo_index WHERE repo_id = ? AND commit_hash = ?",
                    (repo_id, commit_hash),
                )
            else:
                cur = await conn.execute(
                    "SELECT * FROM repo_index WHERE repo_id = ? ORDER BY updated_at DESC LIMIT 1",
                    (repo_id,),
                )
            row = await cur.fetchone()
            await cur.close()
            return dict(row) if row is not None else None

    async def record_benchmark_run(
        self,
        *,
        model: str,
        params: dict[str, Any],
        hardware: dict[str, Any],
        task_set: str,
        metrics: dict[str, Any],
        csv_ref: str | None = None,
    ) -> dict[str, Any]:
        run_id = f"run-{uuid4().hex[:12]}"
        now = utc_now_iso()
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO benchmark_run (id, model, params_json, hardware_json, task_set, metrics_json, csv_ref, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    model,
                    json.dumps(redact_value(params)),
                    json.dumps(redact_value(hardware)),
                    task_set,
                    json.dumps(redact_value(metrics)),
                    csv_ref,
                    now,
                ),
            )
            cur = await conn.execute("SELECT * FROM benchmark_run WHERE id = ?", (run_id,))
            row = await cur.fetchone()
            await cur.close()
            assert row is not None
            return dict(row)

    async def get_metrics_summary(self) -> dict[str, Any]:
        """Compute live metrics strictly from persisted database rows."""
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT state, COUNT(*) AS cnt FROM task GROUP BY state")
            state_rows = await cur.fetchall()
            await cur.close()
            by_state = {str(r["state"]): int(r["cnt"]) for r in state_rows}
            total_tasks = sum(by_state.values())

            cur = await conn.execute("SELECT COUNT(*) AS cnt FROM execution")
            total_exec = int((await cur.fetchone())["cnt"])  # type: ignore[index]
            await cur.close()

            cur = await conn.execute("SELECT COUNT(*) AS cnt FROM approval")
            total_app = int((await cur.fetchone())["cnt"])  # type: ignore[index]
            await cur.close()

            cur = await conn.execute("SELECT * FROM benchmark_run ORDER BY created_at DESC LIMIT 20")
            run_rows = await cur.fetchall()
            await cur.close()

            cur = await conn.execute("SELECT COUNT(*) AS cnt FROM benchmark_run")
            total_runs = int((await cur.fetchone())["cnt"])  # type: ignore[index]
            await cur.close()

        return {
            "total_tasks": total_tasks,
            "tasks_by_state": by_state,
            "total_executions": total_exec,
            "total_approvals": total_app,
            "total_benchmark_runs": total_runs,
            "recent_runs": [
                {
                    "run_id": r["id"],
                    "model": r["model"],
                    "task_set": r["task_set"],
                    "metrics": json.loads(str(r["metrics_json"])),
                    "csv_ref": r["csv_ref"],
                    "created_at": r["created_at"],
                }
                for r in run_rows
            ],
        }

    async def upsert_preference(self, key: str, value: Any, *, source: str = "user") -> None:
        now = utc_now_iso()
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO preference (key, value_json, source, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    source = excluded.source,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(redact_value(value)), source, now),
            )

    async def list_preferences(self) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT * FROM preference ORDER BY key ASC")
            rows = await cur.fetchall()
            await cur.close()
            return [
                {
                    "key": r["key"],
                    "value": json.loads(str(r["value_json"])),
                    "source": r["source"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    async def delete_preferences(self, key: str | None = None) -> int:
        async with self.db.transaction() as conn:
            if key is None:
                cur = await conn.execute("DELETE FROM preference")
            else:
                cur = await conn.execute("DELETE FROM preference WHERE key = ?", (key,))
            return cur.rowcount

    async def get_settings(self) -> SettingsResponse:
        async with self.db.connect() as conn:
            cur = await conn.execute("SELECT settings_json FROM settings WHERE id = 1")
            row = await cur.fetchone()
            await cur.close()
        if row is None:
            return SettingsResponse()
        return SettingsResponse.model_validate_json(str(row["settings_json"]))

    async def patch_settings(self, patch: SettingsPatchRequest) -> SettingsResponse:
        """Validate settings changes while refusing any attempt to weaken core safety invariants."""
        if patch.offline_only is False:
            raise ScopeViolationError("Cannot disable offline_only mode; external network egress is forbidden.")
        if patch.allow_r3_privileged is True or patch.allow_r4_forbidden is True:
            raise ScopeViolationError("Cannot weaken R3/R4 security policy via settings.")

        current = await self.get_settings()
        updates = patch.model_dump(exclude_none=True)
        merged = current.model_copy(update=updates)
        now = utc_now_iso()
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO settings (id, settings_json, updated_at)
                VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    settings_json = excluded.settings_json,
                    updated_at = excluded.updated_at
                """,
                (merged.model_dump_json(), now),
            )
        return merged
