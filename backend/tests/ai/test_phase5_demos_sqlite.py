"""Phase 5 readiness tests: durable SQLite WAL recovery and D1-D3 sandboxed workflows."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from aegis.ai.contracts_bridge import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    ApprovalDecision,
    RiskLevel,
    ScopeSpec,
    TaskState,
    Verdict,
    VerificationResult,
)
from aegis.ai.graph.workflow import WorkflowRunner
from aegis.ai.providers.fake import FakeModelProvider
from aegis.ai.schemas import MacroStep, RepairDecisionOutput, TurnPlanOutput
from tests.ai.fakes.harness import FakeBroker
from tests.ai.fakes.sqlite_store import SqliteTestWorkflowStore


@pytest.mark.asyncio
async def test_d1_downloads_dry_run_and_sqlite_cross_instance_resume(tmp_path: Path) -> None:
    db_path = tmp_path / "aegis_test.db"
    task_id = uuid4()
    downloads = tmp_path / "DownloadsFixture"
    downloads.mkdir()
    scope = ScopeSpec(paths=[str(downloads)])

    # Instance 1 pauses on AWAITING_APPROVAL and persists to SQLite WAL
    store1 = SqliteTestWorkflowStore(db_path)
    broker1 = FakeBroker(task_scopes={task_id: scope.paths})
    provider1 = FakeModelProvider()
    provider1.enqueue(
        TurnPlanOutput(
            intent_kind="windows",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Dry-run preview organize 10 fixture files",
                    capability_id="win.file.move_bulk",
                    tool_id="file_move_bulk",
                    risk_hint=RiskLevel.WRITE,
                    dry_run=True,
                    requires_live_binding=False,
                    proposed_args={"path": str(downloads)},
                ),
                MacroStep(
                    index=1,
                    goal="Move fixture files after explicit approval",
                    capability_id="win.file.move_bulk",
                    tool_id="file_move_bulk",
                    risk_hint=RiskLevel.PRIVILEGED,
                    requires_live_binding=False,
                    proposed_args={"path": str(downloads)},
                ),
            ],
        )
    )
    runner1 = WorkflowRunner(provider=provider1, broker=broker1, store=store1)
    paused = await runner1.run(task_id, "Preview and organize Downloads fixture", scope)
    assert paused.state == TaskState.AWAITING_APPROVAL
    assert paused.pending_approval_hash is not None

    # Brand new runner & store instance reading ONLY from SQLite DB (simulating server restart)
    store2 = SqliteTestWorkflowStore(db_path)
    broker2 = FakeBroker(task_scopes={task_id: scope.paths})
    runner2 = WorkflowRunner(provider=FakeModelProvider(), broker=broker2, store=store2)

    approval = ApprovalDecision(
        action_hash=paused.pending_approval_hash,
        decision="approve_once",
        nonce="sqlite-d1-nonce-1",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    done = await runner2.resume(task_id, approval=approval)
    assert done.state == TaskState.COMPLETED
    assert done.final_report is not None and done.final_report.verdict == Verdict.PASS

    events = await store2.list_events(task_id)
    assert [e.event_id for e in events] == list(range(1, len(events) + 1))


@pytest.mark.asyncio
async def test_d2_csv_browser_export_and_d3_coding_repair_workflows(tmp_path: Path) -> None:
    # D2: CSV -> local browser -> export report
    t_d2 = uuid4()
    workspace = tmp_path / "office"
    workspace.mkdir()
    scope_d2 = ScopeSpec(paths=[str(workspace)], domains=["127.0.0.1"])
    broker_d2 = FakeBroker(task_scopes={t_d2: scope_d2.paths})
    provider_d2 = FakeModelProvider()
    provider_d2.enqueue(
        TurnPlanOutput(
            intent_kind="windows",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Read local CSV",
                    capability_id="win.file.read",
                    tool_id="file_read",
                    risk_hint=RiskLevel.READ,
                    requires_live_binding=False,
                    proposed_args={"path": str(workspace / "input.csv")},
                ),
                MacroStep(
                    index=1,
                    goal="Fill form on local fixture app",
                    capability_id="win.browser.local",
                    tool_id="browser_open_local",
                    risk_hint=RiskLevel.WRITE,
                    requires_live_binding=False,
                    proposed_args={"url": "http://127.0.0.1:8000/form"},
                ),
                MacroStep(
                    index=2,
                    goal="Export report",
                    capability_id="win.browser.export",
                    tool_id="browser_export_report",
                    risk_hint=RiskLevel.WRITE,
                    requires_live_binding=False,
                    proposed_args={"dest_path": str(workspace / "report.csv")},
                ),
            ],
        )
    )
    store_d2 = SqliteTestWorkflowStore(tmp_path / "d2.db")
    runner_d2 = WorkflowRunner(provider=provider_d2, broker=broker_d2, store=store_d2)
    paused_d2 = await runner_d2.run(t_d2, "Read CSV, submit loopback form, export report", scope_d2)
    assert paused_d2.state == TaskState.AWAITING_APPROVAL
    done_d2 = await runner_d2.resume(
        t_d2,
        approval=ApprovalDecision(
            action_hash=paused_d2.pending_approval_hash or "",
            decision="approve_once",
            nonce="d2-export-nonce-1",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        ),
    )
    assert done_d2.state == TaskState.COMPLETED
    assert len(done_d2.step_outcomes) == 3

    # D3: Seeded repo failing-before -> apply_patch -> pass-after
    t_d3 = uuid4()
    repo = tmp_path / "seeded_repo"
    repo.mkdir()
    scope_d3 = ScopeSpec(paths=[str(repo)])
    broker_d3 = FakeBroker(task_scopes={t_d3: scope_d3.paths})
    state = {"patched": False}

    def patch_handler(_req: ActionRequest) -> tuple[ActionResult, VerificationResult]:
        state["patched"] = True
        return (
            ActionResult(status=ActionStatus.OK),
            VerificationResult(verdict=Verdict.PASS, reason="patch applied cleanly"),
        )

    def tests_handler(_req: ActionRequest) -> tuple[ActionResult, VerificationResult]:
        if not state["patched"]:
            return (
                ActionResult(status=ActionStatus.FAILED, message="endpoint returns 500"),
                VerificationResult(verdict=Verdict.FAIL, reason="test_endpoint failed"),
            )
        return (
            ActionResult(status=ActionStatus.OK, message="2 passed"),
            VerificationResult(verdict=Verdict.PASS, reason="all tests passed after patch"),
        )

    broker_d3.handlers["apply_patch"] = patch_handler
    broker_d3.handlers["run_tests"] = tests_handler

    provider_d3 = FakeModelProvider()
    provider_d3.enqueue(
        TurnPlanOutput(
            intent_kind="coding",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Run baseline failing test",
                    capability_id="code.tests.run",
                    tool_id="run_tests",
                    risk_hint=RiskLevel.READ,
                    requires_live_binding=False,
                    proposed_args={"repo_root": str(repo)},
                ),
            ],
        ),
        RepairDecisionOutput(
            decision="replan",
            diagnosis="Endpoint failed before fix; patch and re-run tests.",
        ),
        TurnPlanOutput(
            intent_kind="coding",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Apply endpoint fix",
                    capability_id="code.patch.apply",
                    tool_id="apply_patch",
                    risk_hint=RiskLevel.WRITE,
                    requires_live_binding=False,
                    proposed_args={"repo_root": str(repo), "patch": "fix 500"},
                ),
                MacroStep(
                    index=1,
                    goal="Verify regression test passes",
                    capability_id="code.tests.run",
                    tool_id="run_tests",
                    risk_hint=RiskLevel.READ,
                    requires_live_binding=False,
                    proposed_args={"repo_root": str(repo)},
                ),
            ],
        ),
    )
    runner_d3 = WorkflowRunner(
        provider=provider_d3,
        broker=broker_d3,
        store=SqliteTestWorkflowStore(tmp_path / "d3.db"),
    )
    done_d3 = await runner_d3.run(t_d3, "Fix failing endpoint and verify tests", scope_d3)
    assert done_d3.state == TaskState.COMPLETED
    assert done_d3.final_report is not None and done_d3.final_report.verdict == Verdict.PASS
    assert state["patched"] is True
