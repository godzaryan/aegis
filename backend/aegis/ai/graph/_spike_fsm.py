"""Minimal Custom Async FSM spike implementation for ADR-002 (3 benchmark tasks)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from aegis.ai.contracts_bridge import (
    ActionRequest,
    ActionStatus,
    ApprovalDecision,
    EventType,
    RiskLevel,
    ScopeSpec,
    SSEEvent,
    StatePredicate,
    TaskState,
    ToolBrokerProtocol,
    Verdict,
    WorkflowStateStoreProtocol,
)


@dataclass
class SpikeFSMRunner:
    """Explicit Pydantic-backed Async FSM persisting directly to WorkflowStateStore."""

    broker: ToolBrokerProtocol
    store: WorkflowStateStoreProtocol
    prep_calls: list[str] = field(default_factory=list)

    async def run_or_resume(
        self,
        task_id: UUID,
        steps: list[dict[str, Any]],
        scope_paths: list[str],
        approval: ApprovalDecision | None = None,
    ) -> dict[str, Any]:
        """Run until completion, failure, cancellation, or AWAITING_APPROVAL pause."""
        snapshot = await self.store.load_checkpoint(task_id)
        if snapshot is None:
            snapshot = {
                "task_id": str(task_id),
                "state": TaskState.PLANNED.value,
                "step_index": 0,
                "retries": 0,
                "scope_paths": list(scope_paths),
                "steps": steps,
                "trace": [],
            }
            await self.store.save_checkpoint(task_id, snapshot)

        while snapshot["step_index"] < len(snapshot["steps"]):
            if await self.store.is_cancelled(task_id):
                snapshot["state"] = TaskState.CANCELLED.value
                await self.store.save_checkpoint(task_id, snapshot)
                return snapshot

            idx = snapshot["step_index"]
            step = snapshot["steps"][idx]
            if snapshot.get("pending_request"):
                req = ActionRequest.model_validate(snapshot["pending_request"])
            else:
                req = ActionRequest(
                    task_id=task_id,
                    tool_id=step["tool_id"],
                    args=step["args"],
                    scope=ScopeSpec(paths=snapshot["scope_paths"]),
                    risk=RiskLevel.WRITE,
                    expected_postconditions=[
                        StatePredicate(kind="exists", target="fixture", expected=True)
                    ],
                    requires_approval=bool(step.get("requires_approval")),
                    idempotency_key=f"fsm-step-{idx}-{snapshot['retries']}",
                )

            # Pause cleanly if approval required and not yet supplied
            if step.get("requires_approval") and snapshot["state"] != TaskState.AWAITING_APPROVAL.value:
                self.prep_calls.append(f"prep:{idx}")
                snapshot["state"] = TaskState.AWAITING_APPROVAL.value
                snapshot["pending_hash"] = req.canonical_action_hash()
                snapshot["pending_request"] = req.model_dump(mode="json")
                await self.store.save_checkpoint(task_id, snapshot)
                await self.store.append_event(
                    SSEEvent(
                        event_id=len(snapshot["trace"]) + 1,
                        task_id=task_id,
                        type=EventType.APPROVAL_REQUIRED,
                        payload={"action_hash": snapshot["pending_hash"]},
                    )
                )
                return snapshot

            if snapshot["state"] == TaskState.AWAITING_APPROVAL.value:
                if approval is None:
                    return snapshot
                if approval.decision == "reject":
                    snapshot["state"] = TaskState.FAILED.value
                    snapshot["trace"].append(f"step:{idx}:rejected")
                    await self.store.save_checkpoint(task_id, snapshot)
                    return snapshot
                if approval.decision == "modify_scope" and approval.modified_scope is not None:
                    snapshot["scope_paths"] = list(approval.modified_scope.paths)
                    snapshot["state"] = TaskState.REPLAN_BOUNDED.value
                    snapshot["trace"].append(f"step:{idx}:modify_scope")
                    await self.store.save_checkpoint(task_id, snapshot)
                    return snapshot
                snapshot["state"] = TaskState.EXECUTING.value
            else:
                self.prep_calls.append(f"prep:{idx}")
                snapshot["state"] = TaskState.EXECUTING.value

            await self.store.save_checkpoint(task_id, snapshot)
            res, ver = await self.broker.execute(req, approval=approval)
            snapshot.pop("pending_request", None)
            snapshot.pop("pending_hash", None)
            approval = None  # single-use consumed

            if res.status == ActionStatus.OK and ver and ver.verdict == Verdict.PASS:
                snapshot["step_index"] = idx + 1
                snapshot["retries"] = 0
                snapshot["state"] = TaskState.VERIFIED.value
                snapshot["trace"].append(f"step:{idx}:pass")
                await self.store.save_checkpoint(task_id, snapshot)
                continue

            if snapshot["retries"] < 2 and step.get("repair_tool_id"):
                repair_req = ActionRequest(
                    task_id=task_id,
                    tool_id=step["repair_tool_id"],
                    args=step["repair_args"],
                    scope=ScopeSpec(paths=snapshot["scope_paths"]),
                    risk=RiskLevel.WRITE,
                    idempotency_key=f"fsm-repair-{idx}-{snapshot['retries']}",
                )
                await self.broker.execute(repair_req)
                snapshot["retries"] += 1
                snapshot["state"] = TaskState.RETRY_BOUNDED.value
                snapshot["trace"].append(f"step:{idx}:retry")
                await self.store.save_checkpoint(task_id, snapshot)
                continue

            snapshot["state"] = TaskState.FAILED.value
            snapshot["trace"].append(f"step:{idx}:fail")
            await self.store.save_checkpoint(task_id, snapshot)
            return snapshot

        snapshot["state"] = TaskState.COMPLETED.value
        await self.store.save_checkpoint(task_id, snapshot)
        return snapshot
