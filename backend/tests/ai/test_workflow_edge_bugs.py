"""Regression tests verifying edge-case FSM transitions, repair/replan paths, and HTTP error classes."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
import respx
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
from aegis.ai.providers import (
    LlamaCppProvider,
    ModelCancelledError,
    ProviderConnectionError,
    ProviderHTTPError,
)
from aegis.ai.providers.fake import FakeModelProvider
from aegis.ai.schemas import MacroStep, RepairDecisionOutput, TurnPlanOutput
from tests.ai.fakes.harness import FakeBroker, FakeWorkflowStateStore


@pytest.mark.asyncio
async def test_broker_block_on_path_traversal_transitions_cleanly_to_blocked() -> None:
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures\\Safe"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})
    provider = FakeModelProvider()
    provider.enqueue(
        TurnPlanOutput(
            intent_kind="windows",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Escaped write",
                    capability_id="win.folder.create",
                    tool_id="folder_create",
                    risk_hint=RiskLevel.WRITE,
                    requires_live_binding=False,
                    proposed_args={"path": "D:\\Fixtures\\Safe\\..\\..\\Windows\\System32"},
                )
            ],
        )
    )
    runner = WorkflowRunner(provider=provider, broker=broker, store=FakeWorkflowStateStore())
    wf = await runner.run(task_id, "Create escaped folder", scope)
    assert wf.state == TaskState.BLOCKED
    assert wf.final_report is not None and wf.final_report.verdict == Verdict.FAIL
    assert len(broker.executed_requests) == 0


@pytest.mark.asyncio
async def test_dynamic_broker_needs_approval_pauses_and_resumes_cleanly() -> None:
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})
    provider = FakeModelProvider()
    # Notice requires_live_binding=False and R2 tool not marked upfront -> broker returns NEEDS_APPROVAL
    provider.enqueue(
        TurnPlanOutput(
            intent_kind="windows",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Move bulk files",
                    capability_id="win.file.move_bulk",
                    tool_id="file_move_bulk",
                    risk_hint=RiskLevel.WRITE,
                    requires_live_binding=False,
                    proposed_args={"path": "D:\\Fixtures\\doc.txt"},
                )
            ],
        )
    )
    store = FakeWorkflowStateStore()
    runner = WorkflowRunner(provider=provider, broker=broker, store=store)
    paused = await runner.run(task_id, "Move file", scope)
    assert paused.state == TaskState.AWAITING_APPROVAL
    assert paused.pending_approval_hash is not None

    approval = ApprovalDecision(
        action_hash=paused.pending_approval_hash,
        decision="approve_once",
        nonce="nonce-dyn-1",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    done = await runner.resume(task_id, approval=approval)
    assert done.state == TaskState.COMPLETED
    assert len(broker.executed_requests) == 1


@pytest.mark.asyncio
async def test_repair_retry_applies_revised_args_even_when_tool_unchanged() -> None:
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures\\repo"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})

    def test_handler(req: ActionRequest) -> tuple[ActionResult, VerificationResult]:
        if req.args.get("target") == "bad_test.py":
            return (
                ActionResult(status=ActionStatus.FAILED, message="wrong target"),
                VerificationResult(verdict=Verdict.FAIL, reason="failed"),
            )
        return (
            ActionResult(status=ActionStatus.OK),
            VerificationResult(verdict=Verdict.PASS, reason="good target passed"),
        )

    broker.handlers["run_tests"] = test_handler
    provider = FakeModelProvider()
    provider.enqueue(
        TurnPlanOutput(
            intent_kind="coding",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Run tests",
                    capability_id="code.tests.run",
                    tool_id="run_tests",
                    risk_hint=RiskLevel.READ,
                    requires_live_binding=False,
                    proposed_args={"repo_root": "D:\\Fixtures\\repo", "target": "bad_test.py"},
                )
            ],
        ),
        RepairDecisionOutput(
            decision="retry_step",
            diagnosis="Target file typo; retry same tool with fixed args.",
            revised_tool_id=None,
            revised_args={"repo_root": "D:\\Fixtures\\repo", "target": "good_test.py"},
        ),
    )
    runner = WorkflowRunner(provider=provider, broker=broker, store=FakeWorkflowStateStore())
    wf = await runner.run(task_id, "Run repo tests", scope)
    assert wf.state == TaskState.COMPLETED
    assert broker.executed_requests[-1].args["target"] == "good_test.py"


@pytest.mark.asyncio
async def test_repair_replan_and_abort_paths() -> None:
    # A. Replan switches to working plan and completes
    t1 = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures\\repo"])
    broker1 = FakeBroker(task_scopes={t1: scope.paths})
    broker1.handlers["run_tests"] = lambda _req: (
        ActionResult(status=ActionStatus.FAILED, message="missing fixture"),
        VerificationResult(verdict=Verdict.FAIL, reason="missing fixture"),
    )
    provider1 = FakeModelProvider()
    provider1.enqueue(
        TurnPlanOutput(
            intent_kind="coding",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Run tests directly",
                    capability_id="code.tests.run",
                    tool_id="run_tests",
                    risk_hint=RiskLevel.READ,
                    requires_live_binding=False,
                    proposed_args={"repo_root": "D:\\Fixtures\\repo"},
                )
            ],
        ),
        RepairDecisionOutput(decision="replan", diagnosis="Inspect repo first instead."),
        TurnPlanOutput(
            intent_kind="coding",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Inspect repo",
                    capability_id="code.repo.inspect",
                    tool_id="repo_inspect",
                    risk_hint=RiskLevel.READ,
                    requires_live_binding=False,
                    proposed_args={"repo_root": "D:\\Fixtures\\repo"},
                )
            ],
        ),
    )
    runner1 = WorkflowRunner(provider=provider1, broker=broker1, store=FakeWorkflowStateStore())
    wf1 = await runner1.run(t1, "Verify repo", scope)
    assert wf1.state == TaskState.COMPLETED
    assert wf1.usage.replans_used == 1

    # B. Abort terminates immediately without extra retries
    t2 = uuid4()
    broker2 = FakeBroker(task_scopes={t2: scope.paths})
    broker2.handlers["run_tests"] = broker1.handlers["run_tests"]
    provider2 = FakeModelProvider()
    provider2.enqueue(
        TurnPlanOutput(
            intent_kind="coding",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Run tests",
                    capability_id="code.tests.run",
                    tool_id="run_tests",
                    risk_hint=RiskLevel.READ,
                    requires_live_binding=False,
                    proposed_args={"repo_root": "D:\\Fixtures\\repo"},
                )
            ],
        ),
        RepairDecisionOutput(decision="abort", diagnosis="Unrecoverable fixture issue."),
    )
    runner2 = WorkflowRunner(provider=provider2, broker=broker2, store=FakeWorkflowStateStore())
    wf2 = await runner2.run(t2, "Verify repo", scope)
    assert wf2.state == TaskState.FAILED
    assert len(broker2.executed_requests) == 1


@pytest.mark.asyncio
async def test_dag_dependency_guard_blocks_unmet_depends_on() -> None:
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures"])
    missing_dep = uuid4()
    provider = FakeModelProvider()
    provider.enqueue(
        TurnPlanOutput(
            intent_kind="windows",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="Dependent step",
                    capability_id="win.folder.create",
                    tool_id="folder_create",
                    depends_on=[missing_dep],
                    requires_live_binding=False,
                    proposed_args={"path": "D:\\Fixtures\\x"},
                )
            ],
        )
    )
    broker = FakeBroker(task_scopes={task_id: scope.paths})
    runner = WorkflowRunner(provider=provider, broker=broker, store=FakeWorkflowStateStore())
    wf = await runner.run(task_id, "Run out of order", scope)
    assert wf.state == TaskState.BLOCKED
    assert len(broker.executed_requests) == 0


@pytest.mark.asyncio
async def test_resume_recovers_cleanly_from_verified_and_observed_checkpoints() -> None:
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})
    store = FakeWorkflowStateStore()
    step0 = MacroStep(
        index=0,
        goal="Step 0",
        capability_id="win.folder.list",
        tool_id="folder_list",
        risk_hint=RiskLevel.READ,
        requires_live_binding=False,
        proposed_args={"path": "D:\\Fixtures"},
    )
    step1 = MacroStep(
        index=1,
        goal="Step 1",
        capability_id="win.folder.create",
        tool_id="folder_create",
        risk_hint=RiskLevel.WRITE,
        requires_live_binding=False,
        proposed_args={"path": "D:\\Fixtures\\out"},
    )
    await store.save_checkpoint(
        task_id,
        {
            "task_id": str(task_id),
            "user_intent": "Two steps",
            "confirmed_scope": scope.model_dump(mode="json"),
            "state": TaskState.VERIFIED.value,
            "macro_steps": [step0.model_dump(mode="json"), step1.model_dump(mode="json")],
            "current_step_index": 0,
            "step_outcomes": [
                {
                    "step_id": str(step0.step_id),
                    "goal": "Step 0",
                    "tool_id": "folder_list",
                    "executed": True,
                    "action_status": "ok",
                    "verification_verdict": "pass",
                }
            ],
        },
    )
    runner = WorkflowRunner(provider=FakeModelProvider(), broker=broker, store=store)
    wf = await runner.resume(task_id)
    assert wf.state == TaskState.COMPLETED
    assert len(wf.step_outcomes) == 2


@pytest.mark.asyncio
@respx.mock
async def test_http_error_types_and_midstream_cancel() -> None:
    # 1. HTTP 500 maps to ProviderHTTPError (not ModelTimeoutError)
    respx.post("http://127.0.0.1:8081/v1/chat/completions").mock(
        return_value=httpx.Response(500, text="internal server error")
    )
    llama = LlamaCppProvider()
    with pytest.raises(ProviderHTTPError):
        await llama.generate([{"role": "user", "content": "hi"}], TurnPlanOutput)

    # 2. Connection error maps to ProviderConnectionError
    respx.post("http://127.0.0.1:8082/v1/chat/completions").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    llama_down = LlamaCppProvider(base_url="http://127.0.0.1:8082")
    with pytest.raises(ProviderConnectionError):
        await llama_down.generate([{"role": "user", "content": "hi"}], TurnPlanOutput)

    # 3. Mid-stream cancel during chunk iteration
    class SlowAsyncStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield (
                f"data: {json.dumps({'choices': [{'delta': {'content': '{\"intent_kind\":'}, 'finish_reason': None}]})}\n\n"
            ).encode()
            await asyncio.sleep(0.1)
            yield b"data: [DONE]\n\n"

    respx.post("http://127.0.0.1:8083/v1/chat/completions").mock(
        return_value=httpx.Response(200, stream=SlowAsyncStream())
    )
    cancel_ev = asyncio.Event()

    async def cancel_after_first_chunk() -> None:
        await asyncio.sleep(0.02)
        cancel_ev.set()

    llama_stream = LlamaCppProvider(base_url="http://127.0.0.1:8083")
    asyncio.create_task(cancel_after_first_chunk())
    with pytest.raises(ModelCancelledError):
        await llama_stream.generate([{"role": "user", "content": "hi"}], TurnPlanOutput, cancel_event=cancel_ev)
