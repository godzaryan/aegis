"""Phase 3 tests covering every required workflow scenario from AEGIS_Akash_Kumar.pdf (p. 3)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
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
from aegis.ai.providers.fake import FakeModelProvider, ScriptedReply
from aegis.ai.schemas import (
    MacroStep,
    RepairDecisionOutput,
    StepBindingOutput,
    TaskBudget,
    TurnPlanOutput,
)
from tests.ai.fakes.harness import FakeBroker, FakeWorkflowStateStore


def _make_step(
    tool_id: str = "folder_create",
    args: dict | None = None,
    *,
    requires_live_binding: bool = False,
    risk_hint: RiskLevel = RiskLevel.WRITE,
) -> MacroStep:
    return MacroStep(
        index=0,
        goal=f"Execute {tool_id}",
        capability_id=f"cap.{tool_id}",
        tool_id=tool_id,
        risk_hint=risk_hint,
        requires_live_binding=requires_live_binding,
        proposed_args=args or {},
    )


@pytest.mark.asyncio
async def test_valid_request_with_jit_binding_completes_and_verifies() -> None:
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures\\Downloads"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})
    store = FakeWorkflowStateStore()
    provider = FakeModelProvider()
    provider.enqueue(
        TurnPlanOutput(
            intent_kind="windows",
            candidate_scopes=scope,
            macro_steps=[
                _make_step("folder_list", {"path": "D:\\Fixtures\\Downloads"}, risk_hint=RiskLevel.READ),
                _make_step("folder_create", {}, requires_live_binding=True),
            ],
        ),
        StepBindingOutput(tool_id="folder_create", args={"path": "D:\\Fixtures\\Downloads\\Images"}),
    )

    runner = WorkflowRunner(provider=provider, broker=broker, store=store)
    wf = await runner.run(task_id, "List Downloads and create Images folder", scope)

    assert wf.state == TaskState.COMPLETED
    assert wf.final_report is not None
    assert wf.final_report.verdict == Verdict.PASS
    assert len(wf.step_outcomes) == 2
    assert len(broker.executed_requests) == 2


@pytest.mark.asyncio
async def test_invalid_json_and_invented_tool_fail_closed() -> None:
    # 1. Invalid JSON
    task1 = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures"])
    provider1 = FakeModelProvider()
    provider1.enqueue("{not valid json")
    runner1 = WorkflowRunner(provider=provider1, broker=FakeBroker(), store=FakeWorkflowStateStore())
    wf1 = await runner1.run(task1, "Do work", scope)
    assert wf1.state == TaskState.FAILED

    # 2. Invented tool rejected before broker
    task2 = uuid4()
    broker2 = FakeBroker(task_scopes={task2: scope.paths})
    provider2 = FakeModelProvider()
    provider2.enqueue(
        TurnPlanOutput(
            intent_kind="windows",
            macro_steps=[_make_step("toggle_wifi", {"state": "off"})],
        )
    )
    runner2 = WorkflowRunner(provider=provider2, broker=broker2, store=FakeWorkflowStateStore())
    wf2 = await runner2.run(task2, "Turn off wifi", scope)
    assert wf2.state == TaskState.BLOCKED
    assert len(broker2.executed_requests) == 0


@pytest.mark.asyncio
async def test_ambiguous_intent_blocks_and_asks_clarification() -> None:
    task_id = uuid4()
    broker = FakeBroker()
    provider = FakeModelProvider()
    provider.enqueue(
        TurnPlanOutput(
            intent_kind="ambiguous",
            clarifying_questions=["Which folder path do you want organized?"],
            macro_steps=[],
        )
    )
    runner = WorkflowRunner(provider=provider, broker=broker, store=FakeWorkflowStateStore())
    wf = await runner.run(task_id, "clean up my stuff", ScopeSpec())
    assert wf.state == TaskState.BLOCKED
    assert wf.clarifying_questions == ["Which folder path do you want organized?"]
    assert len(broker.executed_requests) == 0


@pytest.mark.asyncio
async def test_r2_approval_approve_once_stale_reject_and_modify_scope() -> None:
    scope = ScopeSpec(paths=["D:\\Fixtures\\Downloads"])

    # A. approve_once flow + stale approval rejection
    t1 = uuid4()
    broker1 = FakeBroker(task_scopes={t1: scope.paths})
    store1 = FakeWorkflowStateStore()
    provider1 = FakeModelProvider()
    provider1.enqueue(
        TurnPlanOutput(intent_kind="windows", macro_steps=[_make_step("file_move_bulk", requires_live_binding=True)]),
        StepBindingOutput(
            tool_id="file_move_bulk",
            args={"path": "D:\\Fixtures\\Downloads\\a.txt"},
            requires_approval_hint=True,
        ),
    )
    runner1 = WorkflowRunner(provider=provider1, broker=broker1, store=store1)
    paused = await runner1.run(t1, "Move file", scope)
    assert paused.state == TaskState.AWAITING_APPROVAL
    assert paused.pending_approval_hash is not None

    # Stale hash must block
    stale = ApprovalDecision(
        action_hash="deadbeef" * 8,
        decision="approve_once",
        nonce="nonce-stale-1",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    blocked = await runner1.resume(t1, approval=stale)
    assert blocked.state == TaskState.BLOCKED
    assert len(broker1.executed_requests) == 0

    # Valid approval on fresh task completes
    t2 = uuid4()
    broker2 = FakeBroker(task_scopes={t2: scope.paths})
    store2 = FakeWorkflowStateStore()
    provider2 = FakeModelProvider()
    provider2.enqueue(
        TurnPlanOutput(intent_kind="windows", macro_steps=[_make_step("file_move_bulk", requires_live_binding=True)]),
        StepBindingOutput(
            tool_id="file_move_bulk",
            args={"path": "D:\\Fixtures\\Downloads\\a.txt"},
            requires_approval_hint=True,
        ),
    )
    runner2 = WorkflowRunner(provider=provider2, broker=broker2, store=store2)
    paused2 = await runner2.run(t2, "Move file", scope)
    valid = ApprovalDecision(
        action_hash=paused2.pending_approval_hash or "",
        decision="approve_once",
        nonce="n-valid-1",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    done2 = await runner2.resume(t2, approval=valid)
    assert done2.state == TaskState.COMPLETED
    assert len(broker2.executed_requests) == 1

    # B. modify_scope invalidates old approval and replans under narrower scope
    t3 = uuid4()
    new_scope = ScopeSpec(paths=["D:\\Fixtures\\Downloads\\SafeOnly"])
    broker3 = FakeBroker(task_scopes={t3: scope.paths})
    store3 = FakeWorkflowStateStore()
    provider3 = FakeModelProvider()
    provider3.enqueue(
        TurnPlanOutput(intent_kind="windows", macro_steps=[_make_step("file_move_bulk", requires_live_binding=True)]),
        StepBindingOutput(
            tool_id="file_move_bulk",
            args={"path": "D:\\Fixtures\\Downloads\\a.txt"},
            requires_approval_hint=True,
        ),
        TurnPlanOutput(
            intent_kind="windows",
            macro_steps=[_make_step("folder_list", {"path": "D:\\Fixtures\\Downloads\\SafeOnly"}, risk_hint=RiskLevel.READ)],
        ),
    )
    runner3 = WorkflowRunner(provider=provider3, broker=broker3, store=store3)
    await runner3.run(t3, "Move file", scope)
    broker3.task_scopes[t3] = new_scope.paths
    mod = ApprovalDecision(
        action_hash="ignored-on-modify",
        decision="modify_scope",
        modified_scope=new_scope,
        nonce="nonce-mod-1",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    done3 = await runner3.resume(t3, approval=mod)
    assert done3.confirmed_scope == new_scope
    assert done3.state == TaskState.COMPLETED


@pytest.mark.asyncio
async def test_bounded_repair_retry_limit_enforced() -> None:
    # Fails 3 times -> retries capped at 2 -> FAILED
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures\\repo"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})

    def always_fail(_req: ActionRequest) -> tuple[ActionResult, VerificationResult]:
        return (
            ActionResult(status=ActionStatus.FAILED, message="pytest failed"),
            VerificationResult(verdict=Verdict.FAIL, reason="exit code 1"),
        )

    broker.handlers["run_tests"] = always_fail
    provider = FakeModelProvider()
    provider.enqueue(
        TurnPlanOutput(intent_kind="coding", macro_steps=[_make_step("run_tests", {"repo_root": "D:\\Fixtures\\repo"})]),
        RepairDecisionOutput(
            decision="retry_step",
            diagnosis="Attempt 1",
            revised_tool_id="run_tests",
            revised_args={"repo_root": "D:\\Fixtures\\repo"},
        ),
        RepairDecisionOutput(
            decision="retry_step",
            diagnosis="Attempt 2",
            revised_tool_id="run_tests",
            revised_args={"repo_root": "D:\\Fixtures\\repo"},
        ),
    )
    runner = WorkflowRunner(provider=provider, broker=broker, store=FakeWorkflowStateStore())
    wf = await runner.run(task_id, "Run tests", scope)
    assert wf.state == TaskState.FAILED
    assert len(broker.executed_requests) == 3  # 1 initial + 2 retries max
    assert wf.final_report is not None and wf.final_report.verdict == Verdict.FAIL


@pytest.mark.asyncio
async def test_crash_restart_never_replays_uncertain_write() -> None:
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})
    store = FakeWorkflowStateStore()
    req = ActionRequest(
        task_id=task_id,
        tool_id="folder_create",
        args={"path": "D:\\Fixtures\\demo"},
        scope=scope,
        risk=RiskLevel.WRITE,
        idempotency_key="crash-test-1",
    )
    # Simulate persisted crash mid-EXECUTING
    await store.save_checkpoint(
        task_id,
        {
            "task_id": str(task_id),
            "user_intent": "create folder",
            "confirmed_scope": scope.model_dump(mode="json"),
            "state": TaskState.EXECUTING.value,
            "pending_request": req.model_dump(mode="json"),
            "uncertain_inflight_step_id": str(req.step_id),
        },
    )

    runner = WorkflowRunner(provider=FakeModelProvider(), broker=broker, store=store)
    recovered = await runner.resume(task_id)

    assert recovered.state == TaskState.PARTIAL
    assert recovered.final_report is not None
    assert recovered.final_report.verdict == Verdict.CANNOT_VERIFY
    assert len(broker.executed_requests) == 0  # Refused blind replay!


@pytest.mark.asyncio
async def test_cancel_stops_workflow_and_prevents_broker_calls() -> None:
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})
    store = FakeWorkflowStateStore()
    provider = FakeModelProvider()
    provider.enqueue(
        ScriptedReply(
            payload=TurnPlanOutput(
                intent_kind="windows",
                macro_steps=[_make_step("folder_create", {"path": "D:\\Fixtures\\x"})],
            ),
            delay_s=0.3,
        )
    )
    runner = WorkflowRunner(provider=provider, broker=broker, store=store)

    async def cancel_soon() -> None:
        await asyncio.sleep(0.03)
        await runner.cancel(task_id)

    asyncio.create_task(cancel_soon())
    wf = await runner.run(task_id, "Create folder slowly", scope)
    assert wf.state == TaskState.CANCELLED
    assert len(broker.executed_requests) == 0


@pytest.mark.asyncio
async def test_action_budget_loop_limit_enforced_and_single_queue_serialized() -> None:
    # Verify max_actions cap
    t1 = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures"])
    broker = FakeBroker(task_scopes={t1: scope.paths})
    provider = FakeModelProvider()
    provider.enqueue(
        TurnPlanOutput(
            intent_kind="windows",
            macro_steps=[
                _make_step("folder_list", {"path": "D:\\Fixtures"}, risk_hint=RiskLevel.READ),
                _make_step("folder_list", {"path": "D:\\Fixtures"}, risk_hint=RiskLevel.READ),
                _make_step("folder_list", {"path": "D:\\Fixtures"}, risk_hint=RiskLevel.READ),
            ],
        )
    )
    runner = WorkflowRunner(provider=provider, broker=broker, store=FakeWorkflowStateStore())
    wf = await runner.run(t1, "List 3 times", scope, budget=TaskBudget(max_actions=2))
    assert wf.state == TaskState.PARTIAL
    assert len(broker.executed_requests) == 2

    # Verify single inference lock serializes concurrent runs cleanly
    t_a, t_b = uuid4(), uuid4()
    shared_provider = FakeModelProvider()
    shared_provider.enqueue(
        ScriptedReply(
            payload=TurnPlanOutput(
                intent_kind="windows",
                macro_steps=[_make_step("folder_list", {"path": "D:\\Fixtures"}, risk_hint=RiskLevel.READ)],
            ),
            delay_s=0.05,
        ),
        ScriptedReply(
            payload=TurnPlanOutput(
                intent_kind="windows",
                macro_steps=[_make_step("folder_list", {"path": "D:\\Fixtures"}, risk_hint=RiskLevel.READ)],
            ),
            delay_s=0.05,
        ),
    )
    shared_runner = WorkflowRunner(provider=shared_provider, broker=FakeBroker(), store=FakeWorkflowStateStore())
    r_a, r_b = await asyncio.gather(
        shared_runner.run(t_a, "Task A", scope),
        shared_runner.run(t_b, "Task B", scope),
    )
    assert r_a.state == TaskState.COMPLETED
    assert r_b.state == TaskState.COMPLETED
