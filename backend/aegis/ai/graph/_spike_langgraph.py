"""Minimal LangGraph spike implementation for ADR-002 (3 benchmark tasks)."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict
from uuid import uuid4

from aegis.ai.contracts_bridge import (
    ActionRequest,
    ActionStatus,
    ApprovalDecision,
    RiskLevel,
    ScopeSpec,
    StatePredicate,
    Verdict,
)
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from tests.ai.fakes.harness import FakeBroker


class SpikeGraphState(TypedDict):
    task_id: str
    goal: str
    scope_paths: list[str]
    step_index: int
    steps: list[dict[str, Any]]
    retries: int
    status: str
    node_runs: Annotated[list[str], operator.add]
    pre_interrupt_calls: Annotated[list[str], operator.add]
    approval_payload: dict[str, Any] | None


def build_langgraph_spike(broker: FakeBroker, prep_tracker: list[str] | None = None) -> Any:
    """Build a minimal 3-task LangGraph state graph using `interrupt()`."""

    async def run_step_node(state: SpikeGraphState) -> dict[str, Any]:
        idx = state["step_index"]
        if idx >= len(state["steps"]):
            return {"status": "COMPLETED", "node_runs": ["run_step:done"]}
        step = state["steps"][idx]
        step_id_val = step.get("step_id")
        req = ActionRequest(
            task_id=uuid4() if not state["task_id"] else state["task_id"],  # type: ignore[arg-type]
            **({"step_id": step_id_val} if step_id_val else {}),
            tool_id=step["tool_id"],
            args=step["args"],
            scope=ScopeSpec(paths=state["scope_paths"]),
            risk=RiskLevel.WRITE,
            expected_postconditions=[StatePredicate(kind="exists", target="fixture", expected=True)],
            idempotency_key=f"lg-step-{idx}-{state['retries']}",
        )
        # Simulates pre-interrupt preparation (will re-run on Command(resume=...))
        prep_marker = f"prep:{idx}"
        if prep_tracker is not None:
            prep_tracker.append(prep_marker)
        if step.get("requires_approval"):
            decision = interrupt(
                {"action_hash": req.canonical_action_hash(), "tool_id": req.tool_id}
            )
            if decision["decision"] == "reject":
                return {
                    "status": "FAILED",
                    "node_runs": [f"run_step:{idx}:rejected"],
                    "pre_interrupt_calls": [prep_marker],
                }
            if decision["decision"] == "modify_scope":
                return {
                    "scope_paths": decision["modified_scope"]["paths"],
                    "status": "REPLANNED",
                    "node_runs": [f"run_step:{idx}:modify_scope"],
                    "pre_interrupt_calls": [prep_marker],
                }
            approval = ApprovalDecision.model_validate(decision)
            res, ver = await broker.execute(req, approval=approval)
        else:
            res, ver = await broker.execute(req)

        if res.status == ActionStatus.OK and ver and ver.verdict == Verdict.PASS:
            return {
                "step_index": idx + 1,
                "retries": 0,
                "status": "VERIFIED",
                "node_runs": [f"run_step:{idx}:pass"],
                "pre_interrupt_calls": [prep_marker],
            }

        if state["retries"] < 2 and step.get("repair_tool_id"):
            repair_req = ActionRequest(
                task_id=state["task_id"],  # type: ignore[arg-type]
                tool_id=step["repair_tool_id"],
                args=step["repair_args"],
                scope=ScopeSpec(paths=state["scope_paths"]),
                risk=RiskLevel.WRITE,
                idempotency_key=f"lg-repair-{idx}-{state['retries']}",
            )
            await broker.execute(repair_req)
            return {
                "retries": state["retries"] + 1,
                "status": "RETRY",
                "node_runs": [f"run_step:{idx}:retry"],
                "pre_interrupt_calls": [prep_marker],
            }

        return {
            "status": "FAILED",
            "node_runs": [f"run_step:{idx}:fail"],
            "pre_interrupt_calls": [prep_marker],
        }

    def route_next(state: SpikeGraphState) -> str:
        if state["status"] in ("FAILED", "COMPLETED"):
            return END
        if state["step_index"] >= len(state["steps"]):
            return END
        return "run_step"

    builder = StateGraph(SpikeGraphState)
    builder.add_node("run_step", run_step_node)
    builder.add_edge(START, "run_step")
    builder.add_conditional_edges("run_step", route_next)
    return builder.compile(checkpointer=MemorySaver())


__all__ = ["Command", "SpikeGraphState", "build_langgraph_spike"]
