"""Tests for SQLite WAL storage, migrations, crash recovery, redaction, artifacts, and backup/restore."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from aegis.contracts import (
    EventType,
    ScopeSpec,
    ScopeViolationError,
    SSEEvent,
    TaskState,
)
from aegis.storage import (
    DatabaseManager,
    SQLiteWorkflowStateStore,
    apply_migrations,
    create_backup,
    restore_backup_non_destructive,
)


@pytest.mark.asyncio
async def test_wal_migrations_reopen_and_monotonic_events(tmp_path: Path) -> None:
    db_file = tmp_path / "aegis.db"
    art_dir = tmp_path / "artifacts"

    db1 = DatabaseManager(db_file)
    store1 = SQLiteWorkflowStateStore(db1, art_dir)
    applied_first = await store1.initialize()
    assert applied_first == [1]
    assert await db1.verify_wal_enabled() is True

    # Re-running migrations is strictly idempotent.
    assert await apply_migrations(db1) == []

    tid = uuid4()
    await store1.tasks.create_task(
        task_id=tid,
        user_intent="List D:\\Fixtures with token sk-secret1234567890abcdef",
        scope=ScopeSpec(paths=["D:\\Fixtures"]),
    )
    await store1.save_checkpoint(
        tid,
        {"task_id": str(tid), "state": TaskState.EXECUTING.value, "user_intent": "List files"},
    )
    await store1.append_event(
        SSEEvent(
            event_id=1,
            task_id=tid,
            type=EventType.TASK_STATE,
            payload={"state": "EXECUTING", "api_key": "sk-secret1234567890abcdef"},
        )
    )
    await db1.close()

    # Reopen from disk in a fresh store instance and test crash recovery reconciliation.
    db2 = DatabaseManager(db_file)
    store2 = SQLiteWorkflowStateStore(db2, art_dir)
    await store2.initialize()
    recovered = await store2.reconcile_inflight_tasks()
    assert recovered == [tid]

    snap = await store2.load_checkpoint(tid)
    assert snap is not None
    assert snap["state"] == TaskState.PARTIAL.value

    events = await store2.events.get_events_after(tid, after_event_id=0)
    assert [e.event_id for e in events] == [1, 2]
    assert events[0].payload["api_key"] == "[REDACTED]"

    count, jsonl = await store2.export_task_audit_jsonl(tid)
    assert count >= 3
    assert "sk-secret1234567890abcdef" not in jsonl
    await db2.close()


@pytest.mark.asyncio
async def test_artifacts_redaction_consent_and_non_destructive_restore(tmp_path: Path) -> None:
    data_dir = tmp_path / "live_data"
    db_file = data_dir / "aegis.db"
    art_dir = data_dir / "artifacts"
    db = DatabaseManager(db_file)
    store = SQLiteWorkflowStateStore(db, art_dir)
    await store.initialize()

    sha_log = await store.save_artifact("stdout line\nBEARER supersecretbearertoken12345\n", "stdout")
    loaded = await store.artifacts.get_artifact(sha_log)
    assert loaded is not None
    assert b"supersecretbearertoken12345" not in loaded[1]

    sha_sens = await store.save_artifact(b"\x89PNG\r\n\x1a\n", "screenshot", consent_required=True)
    with pytest.raises(ScopeViolationError):
        await store.artifacts.get_artifact(sha_sens, consent_granted=False)
    with pytest.raises(ScopeViolationError):
        await store.artifacts.delete_artifact(sha_sens, consent_granted=False)

    backup_dir = tmp_path / "backup"
    manifest = create_backup(db_path=db_file, artifacts_dir=art_dir, backup_dir=backup_dir)
    assert manifest["artifact_count"] == 2
    await db.close()

    # User creates extra non-backup file & new artifact after backup; restore must preserve them.
    extra_user_file = data_dir / "user_notes.txt"
    extra_user_file.write_text("keep my user file intact", encoding="utf-8")
    res = restore_backup_non_destructive(backup_dir=backup_dir, target_data_dir=data_dir)
    assert Path(res["restored_db"]).is_file()
    assert res["preserved_previous_db"] is not None and Path(res["preserved_previous_db"]).is_file()
    assert extra_user_file.read_text(encoding="utf-8") == "keep my user file intact"

    # Tampered backup digest must fail closed.
    bad_art = backup_dir / "artifacts" / sha_log[:2] / sha_log
    bad_art.write_text("tampered content", encoding="utf-8")
    with pytest.raises(Exception, match="checksum mismatch"):
        restore_backup_non_destructive(backup_dir=backup_dir, target_data_dir=tmp_path / "tamper_restore")

    # Reopen restored DB and confirm consent deletion works cleanly when consent_granted=True
    db3 = DatabaseManager(db_file)
    store3 = SQLiteWorkflowStateStore(db3, art_dir)
    deleted, _ = await store3.artifacts.delete_artifact(sha_sens, consent_granted=True)
    assert deleted is True
    assert json.loads(json.dumps({"ok": deleted}))["ok"] is True
    await db3.close()
