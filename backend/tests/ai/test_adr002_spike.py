"""ADR-002 Spike Benchmark: LangGraph vs Custom Async FSM across 3 fixture tasks."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from aegis.ai.contracts_bridge import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    ApprovalDecision,
    ScopeSpec,
    TaskState,
    Verdict,
    VerificationResult,
)
from aegis.ai.graph._spike_fsm import SpikeFSMRunner
from aegis.ai.graph._spike_langgraph import Command, build_langgraph_spike
from tests.ai.fakes.harness import FakeBroker, FakeWorkflowStateStore


@pytest.mark.asyncio
async def test_adr002_spike_comparison_measures_both_engines() -> None:
    # 1. Measure LOC of both spike implementations
    graph_dir = Path(__file__).resolve().parents[2] / "aegis" / "ai" / "graph"
    lg_loc = len((graph_dir / "_spike_langgraph.py").read_text(encoding="utf-8").splitlines())
    fsm_loc = len((graph_dir / "_spike_fsm.py").read_text(encoding="utf-8").splitlines())

    # 2. Run 3 fixture tasks on LangGraph
    lg_t0 = time.perf_counter()
    lg_task1 = uuid4()
    lg_broker = FakeBroker(task_scopes={lg_task1: ["D:\\Fixtures"]})
    lg_prep_tracker: list[str] = []
    graph = build_langgraph_spike(lg_broker, prep_tracker=lg_prep_tracker)

    # Task 1: Folder create/verify
    res1 = await graph.ainvoke(
        {
            "task_id": str(lg_task1),
            "goal": "create folder",
            "scope_paths": ["D:\\Fixtures"],
            "step_index": 0,
            "steps": [{"tool_id": "folder_create", "args": {"path": "D:\\Fixtures\\demo"}}],
            "retries": 0,
            "status": "PLANNED",
            "node_runs": [],
            "pre_interrupt_calls": [],
            "approval_payload": None,
        },
        config={"configurable": {"thread_id": str(lg_task1)}},
    )
    assert res1["step_index"] == 1

    # Task 2: Approval pause/resume + interrupt re-execution check
    lg_prep_tracker.clear()
    lg_task2 = uuid4()
    lg_broker.task_scopes[lg_task2] = ["D:\\Fixtures"]
    req2 = ActionRequest(
        task_id=lg_task2,
        tool_id="file_move_bulk",
        args={"path": "D:\\Fixtures\\a.txt"},
        scope=ScopeSpec(paths=["D:\\Fixtures"]),
        requires_approval=True,
        idempotency_key="lg-step-0-0",
    )
    paused = await graph.ainvoke(
        {
            "task_id": str(lg_task2),
            "goal": "bulk move",
            "scope_paths": ["D:\\Fixtures"],
            "step_index": 0,
            "steps": [
                {
                    "step_id": str(uuid4()),
                    "tool_id": "file_move_bulk",
                    "args": {"path": "D:\\Fixtures\\a.txt"},
                    "requires_approval": True,
                }
            ],
            "retries": 0,
            "status": "PLANNED",
            "node_runs": [],
            "pre_interrupt_calls": [],
            "approval_payload": None,
        },
        config={"configurable": {"thread_id": str(lg_task2)}},
    )
    assert "__interrupt__" in paused
    action_hash = paused["__interrupt__"][0].value["action_hash"]
    # Build matching approval using exact req2 hash
    approval2 = ApprovalDecision(
        action_hash=action_hash,
        decision="approve_once",
        nonce="lg-nonce-1",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    res2 = await graph.ainvoke(
        Command(resume=approval2.model_dump(mode="json")),
        config={"configurable": {"thread_id": str(lg_task2)}},
    )
    assert res2["step_index"] == 1
    # Observe LangGraph interrupt() node re-execution: prep:0 actually executed TWICE!
    assert lg_prep_tracker == ["prep:0", "prep:0"]
    assert req2.canonical_action_hash() != ""

    # Task 3: Coding failure -> patch -> retry pass
    lg_task3 = uuid4()
    lg_broker.task_scopes[lg_task3] = ["D:\\Fixtures\\repo"]
    attempts_lg = {"n": 0}

    def run_tests_lg(_req: ActionRequest) -> tuple[ActionResult, VerificationResult]:
        attempts_lg["n"] += 1
        if attempts_lg["n"] == 1:
            return (
                ActionResult(status=ActionStatus.FAILED, message="1 test failed"),
                VerificationResult(verdict=Verdict.FAIL, reason="assertion failed"),
            )
        return (
            ActionResult(status=ActionStatus.OK, message="all passed"),
            VerificationResult(verdict=Verdict.PASS, reason="all tests passed"),
        )

    lg_broker.handlers["run_tests"] = run_tests_lg
    res3 = await graph.ainvoke(
        {
            "task_id": str(lg_task3),
            "goal": "fix test",
            "scope_paths": ["D:\\Fixtures\\repo"],
            "step_index": 0,
            "steps": [
                {
                    "tool_id": "run_tests",
                    "args": {"repo_root": "D:\\Fixtures\\repo"},
                    "repair_tool_id": "apply_patch",
                    "repair_args": {"repo_root": "D:\\Fixtures\\repo", "patch": "fix"},
                }
            ],
            "retries": 0,
            "status": "PLANNED",
            "node_runs": [],
            "pre_interrupt_calls": [],
            "approval_payload": None,
        },
        config={"configurable": {"thread_id": str(lg_task3)}},
    )
    assert res3["step_index"] == 1
    lg_elapsed_ms = (time.perf_counter() - lg_t0) * 1000.0

    # 3. Run exact same 3 tasks on Custom Async FSM
    fsm_t0 = time.perf_counter()
    fsm_store = FakeWorkflowStateStore()
    fsm_broker = FakeBroker()
    fsm = SpikeFSMRunner(broker=fsm_broker, store=fsm_store)

    # Task 1
    fsm_task1 = uuid4()
    fsm_broker.task_scopes[fsm_task1] = ["D:\\Fixtures"]
    out1 = await fsm.run_or_resume(
        fsm_task1,
        [{"tool_id": "folder_create", "args": {"path": "D:\\Fixtures\\demo"}}],
        ["D:\\Fixtures"],
    )
    assert out1["state"] == TaskState.COMPLETED.value

    # Task 2: Pause -> approve_once (NO duplicate prep call!) + modify_scope test
    fsm_task2 = uuid4()
    fsm_broker.task_scopes[fsm_task2] = ["D:\\Fixtures"]
    fsm.prep_calls.clear()
    steps2 = [{"tool_id": "file_move_bulk", "args": {"path": "D:\\Fixtures\\a.txt"}, "requires_approval": True}]
    paused_fsm = await fsm.run_or_resume(fsm_task2, steps2, ["D:\\Fixtures"])
    assert paused_fsm["state"] == TaskState.AWAITING_APPROVAL.value
    approval_fsm = ApprovalDecision(
        action_hash=paused_fsm["pending_hash"],
        decision="approve_once",
        nonce="fsm-nonce-1",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    out2 = await fsm.run_or_resume(fsm_task2, steps2, ["D:\\Fixtures"], approval=approval_fsm)
    assert out2["state"] == TaskState.COMPLETED.value
    assert fsm.prep_calls == ["prep:0"]  # Executed ONCE, not re-executed!

    # Task 3: Coding failure -> patch -> retry pass
    fsm_task3 = uuid4()
    fsm_broker.task_scopes[fsm_task3] = ["D:\\Fixtures\\repo"]
    attempts_fsm = {"n": 0}

    def run_tests_fsm(_req: ActionRequest) -> tuple[ActionResult, VerificationResult]:
        attempts_fsm["n"] += 1
        if attempts_fsm["n"] == 1:
            return (
                ActionResult(status=ActionStatus.FAILED, message="1 failed"),
                VerificationResult(verdict=Verdict.FAIL, reason="failed"),
            )
        return (
            ActionResult(status=ActionStatus.OK, message="passed"),
            VerificationResult(verdict=Verdict.PASS, reason="passed"),
        )

    fsm_broker.handlers["run_tests"] = run_tests_fsm
    out3 = await fsm.run_or_resume(
        fsm_task3,
        [
            {
                "tool_id": "run_tests",
                "args": {"repo_root": "D:\\Fixtures\\repo"},
                "repair_tool_id": "apply_patch",
                "repair_args": {"repo_root": "D:\\Fixtures\\repo", "patch": "fix"},
            }
        ],
        ["D:\\Fixtures\\repo"],
    )
    assert out3["state"] == TaskState.COMPLETED.value
    fsm_elapsed_ms = (time.perf_counter() - fsm_t0) * 1000.0

    # Measure JSON checkpoint payload size per snapshot
    fsm_snapshot_bytes = len(json.dumps(fsm_store.checkpoints[fsm_task2][-1]).encode("utf-8"))
    print(
        f"\n[ADR-002 SPIKE METRICS] lg_loc={lg_loc} fsm_loc={fsm_loc} "
        f"lg_ms={lg_elapsed_ms:.2f} fsm_ms={fsm_elapsed_ms:.2f} "
        f"fsm_snapshot_bytes={fsm_snapshot_bytes}"
    )
    assert fsm_loc > 0 and lg_loc > 0
