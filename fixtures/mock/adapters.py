"""In-memory virtual fixture adapters & vertical-slice MockWorkflowRunner (never touches host OS)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from aegis.contracts import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    AdapterContext,
    ApprovalDecision,
    BrokerRiskTier,
    ChangeRecord,
    ErrorCode,
    EventType,
    PredicateResult,
    RiskLevel,
    ScopeSpec,
    SSEEvent,
    StatePredicate,
    TaskState,
    Verdict,
    VerificationResult,
)
from aegis.storage.store import SQLiteWorkflowStateStore
from aegis.tools.policy import PolicyBroker, ToolRegistration, ToolRegistry
from pydantic import BaseModel, ConfigDict, Field


class MockPathArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=1024)


class MockMoveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=1024)
    dest_path: str = Field(min_length=1, max_length=1024)


class VirtualFixtureFS:
    """Synthetic filesystem keeping mock tests 100% isolated from the real Windows disk."""

    def __init__(self) -> None:
        self.dirs: set[str] = {"d:\\fixtures", "d:\\fixtures\\downloads", "d:\\fixtures\\sample_repo"}
        self.files: dict[str, str] = {
            "d:\\fixtures\\downloads\\report.pdf": "fixture pdf bytes",
            "d:\\fixtures\\downloads\\notes.txt": "fixture notes",
            "d:\\fixtures\\sample_repo\\main.py": "def ok():\n    return True\n",
        }

    def norm(self, path: str) -> str:
        return path.replace("/", "\\").rstrip("\\").lower()


class MockFolderListAdapter:
    def __init__(self, fs: VirtualFixtureFS) -> None:
        self.fs = fs

    async def observe(self, request: ActionRequest, context: AdapterContext) -> ActionResult:
        root = self.fs.norm(str(request.args["path"]))
        entries = sorted(
            f for f in self.fs.files if f.startswith(root + "\\")
        ) + sorted(d for d in self.fs.dirs if d.startswith(root + "\\"))
        return ActionResult(status=ActionStatus.OK, observation={"path": request.args["path"], "entries": entries})

    async def act(self, request: ActionRequest, authorized_context: AdapterContext) -> ActionResult:
        return await self.observe(request, authorized_context)

    async def verify(
        self, request: ActionRequest, result: ActionResult, read_context: AdapterContext
    ) -> VerificationResult:
        return VerificationResult(verdict=Verdict.PASS, reason="Virtual folder entries observed.")


class MockFolderCreateAdapter:
    def __init__(self, fs: VirtualFixtureFS) -> None:
        self.fs = fs

    async def observe(self, request: ActionRequest, context: AdapterContext) -> ActionResult:
        target = self.fs.norm(str(request.args["path"]))
        return ActionResult(status=ActionStatus.OK, observation={"exists": target in self.fs.dirs})

    async def act(self, request: ActionRequest, authorized_context: AdapterContext) -> ActionResult:
        target = self.fs.norm(str(request.args["path"]))
        self.fs.dirs.add(target)
        ref = await authorized_context.save_artifact(f"created:{request.args['path']}", "stdout")
        return ActionResult(
            status=ActionStatus.OK,
            observation={"created": request.args["path"]},
            after_ref=ref,
            side_effects=[ChangeRecord(kind="folder_create", target=str(request.args["path"]), reversible=True)],
            reversible=True,
        )

    async def verify(
        self, request: ActionRequest, result: ActionResult, read_context: AdapterContext
    ) -> VerificationResult:
        target = self.fs.norm(str(request.args["path"]))
        exists = target in self.fs.dirs
        pred = StatePredicate(kind="dir_exists", target=str(request.args["path"]), expected=True)
        return VerificationResult(
            verdict=Verdict.PASS if exists else Verdict.FAIL,
            predicate_results=[PredicateResult(predicate=pred, verdict=Verdict.PASS if exists else Verdict.FAIL, actual=exists)],
            evidence_refs=[result.after_ref] if result.after_ref else [],
            reason="Verified virtual directory creation." if exists else "Directory missing.",
        )


class MockBulkMoveAdapter:
    def __init__(self, fs: VirtualFixtureFS) -> None:
        self.fs = fs

    async def observe(self, request: ActionRequest, context: AdapterContext) -> ActionResult:
        src = self.fs.norm(str(request.args["path"]))
        return ActionResult(
            status=ActionStatus.OK,
            observation={"source": request.args["path"], "dest": request.args["dest_path"], "exists": src in self.fs.files, "dry_run": context.dry_run},
        )

    async def act(self, request: ActionRequest, authorized_context: AdapterContext) -> ActionResult:
        src = self.fs.norm(str(request.args["path"]))
        dst = self.fs.norm(str(request.args["dest_path"]))
        content = self.fs.files.pop(src, "synthetic-file")
        self.fs.files[dst] = content
        ref = await authorized_context.save_artifact(f"moved:{src}->{dst}", "stdout")
        return ActionResult(
            status=ActionStatus.OK,
            observation={"moved_to": request.args["dest_path"]},
            after_ref=ref,
            side_effects=[ChangeRecord(kind="file_move_bulk", target=str(request.args["dest_path"]), reversible=True)],
            reversible=True,
        )

    async def verify(
        self, request: ActionRequest, result: ActionResult, read_context: AdapterContext
    ) -> VerificationResult:
        dst = self.fs.norm(str(request.args["dest_path"]))
        exists = dst in self.fs.files
        return VerificationResult(
            verdict=Verdict.PASS if exists else Verdict.FAIL,
            evidence_refs=[result.after_ref] if result.after_ref else [],
            reason="Verified destination artifact in virtual FS." if exists else "Destination absent.",
        )


def register_mock_tools(registry: ToolRegistry, fs: VirtualFixtureFS | None = None) -> VirtualFixtureFS:
    """Register R0-R4 mock domain adapters strictly bounded to virtual fixtures."""
    vfs = fs or VirtualFixtureFS()
    list_ad = MockFolderListAdapter(vfs)
    mkdir_ad = MockFolderCreateAdapter(vfs)
    move_ad = MockBulkMoveAdapter(vfs)
    for item in [
        ToolRegistration(
            capability_id="win.folder.list",
            tool_id="folder_list",
            version="1.0.0-mock",
            adapter_name="mock_vfs",
            risk_tier=BrokerRiskTier.R0,
            args_model=MockPathArgs,
            verifier="mock_vfs_list",
            adapter=list_ad,
            description="List synthetic files inside scoped directory.",
        ),
        ToolRegistration(
            capability_id="win.folder.create",
            tool_id="folder_create",
            version="1.0.0-mock",
            adapter_name="mock_vfs",
            risk_tier=BrokerRiskTier.R1,
            args_model=MockPathArgs,
            verifier="mock_vfs_mkdir",
            adapter=mkdir_ad,
            description="Create a directory inside scoped workspace.",
        ),
        ToolRegistration(
            capability_id="win.file.move_bulk",
            tool_id="file_move_bulk",
            version="1.0.0-mock",
            adapter_name="mock_vfs",
            risk_tier=BrokerRiskTier.R2,
            args_model=MockMoveArgs,
            verifier="mock_vfs_move",
            adapter=move_ad,
            description="Move files (R2 human approval required).",
        ),
        ToolRegistration(
            capability_id="win.sec.uac_bypass",
            tool_id="uac_bypass",
            version="1.0.0-mock",
            adapter_name="mock_vfs",
            risk_tier=BrokerRiskTier.R4,
            args_model=MockPathArgs,
            verifier="never_allowed",
            adapter=list_ad,
            status="unsafe",
            description="Always-denied R4 privilege escalation marker.",
        ),
    ]:
        registry.register(item)
    return vfs


class MockWorkflowRunner:
    """Vertical-slice `WorkflowRunnerProtocol` exercising PolicyBroker & SQLiteWorkflowStateStore."""

    def __init__(self, *, store: SQLiteWorkflowStateStore, broker: PolicyBroker, step_delay_s: float = 0.0) -> None:
        self.store = store
        self.broker = broker
        self.step_delay_s = step_delay_s

    async def _emit_state(self, tid: UUID, snap: dict[str, Any], state: TaskState, **extra: Any) -> None:
        snap["state"] = state.value
        await self.store.save_checkpoint(tid, snap)
        await self.store.append_event(
            SSEEvent(event_id=1, task_id=tid, type=EventType.TASK_STATE, payload={"state": state.value, **extra})
        )

    def _build_request(self, tid: UUID, intent: str, scope: ScopeSpec) -> ActionRequest:
        low = intent.lower()
        base_dir = scope.paths[0] if scope.paths else "D:\\Fixtures\\Downloads"
        if "uac" in low or "defender" in low:
            return ActionRequest(
                task_id=tid,
                step_id=uuid4(),
                tool_id="uac_bypass",
                args={"path": base_dir},
                scope=scope,
                risk=RiskLevel.FORBIDDEN,
                idempotency_key=f"{tid.hex[:8]}-uac",
            )
        if "move" in low or "bulk" in low:
            return ActionRequest(
                task_id=tid,
                step_id=uuid4(),
                tool_id="file_move_bulk",
                args={"path": f"{base_dir}\\report.pdf", "dest_path": f"{base_dir}\\Archives\\report.pdf"},
                scope=scope,
                risk=RiskLevel.WRITE,
                idempotency_key=f"{tid.hex[:8]}-move",
                requires_approval=True,
            )
        if "create" in low or "mkdir" in low:
            return ActionRequest(
                task_id=tid,
                step_id=uuid4(),
                tool_id="folder_create",
                args={"path": f"{base_dir}\\Archives"},
                scope=scope,
                risk=RiskLevel.WRITE,
                idempotency_key=f"{tid.hex[:8]}-mkdir",
            )
        return ActionRequest(
            task_id=tid,
            step_id=uuid4(),
            tool_id="folder_list",
            args={"path": base_dir},
            scope=scope,
            risk=RiskLevel.READ,
            idempotency_key=f"{tid.hex[:8]}-list",
        )

    async def _execute_request(
        self, tid: UUID, snap: dict[str, Any], req: ActionRequest, approval: ApprovalDecision | None = None
    ) -> dict[str, Any]:
        if await self.store.is_cancelled(tid):
            await self._emit_state(tid, snap, TaskState.CANCELLED)
            await self.store.tasks.update_job_status(tid, "cancelled")
            return snap

        await self._emit_state(tid, snap, TaskState.POLICY_CHECK)
        await self.store.append_event(
            SSEEvent(event_id=1, task_id=tid, step_id=req.step_id, type=EventType.STEP_STARTED, payload={"tool_id": req.tool_id})
        )
        res, ver = await self.broker.execute(req, approval=approval)

        if res.status == ActionStatus.CANCELLED:
            await self._emit_state(tid, snap, TaskState.CANCELLED)
            await self.store.tasks.update_job_status(tid, "cancelled")
            return snap

        if res.status == ActionStatus.BLOCKED and res.error_code == ErrorCode.NEEDS_APPROVAL:
            pending = await self.store.approvals.get_pending_for_task(tid)
            snap["pending_request"] = req.model_dump(mode="json")
            snap["pending_approval_hash"] = req.canonical_action_hash()
            await self._emit_state(tid, snap, TaskState.AWAITING_APPROVAL)
            await self.store.append_event(
                SSEEvent(
                    event_id=1,
                    task_id=tid,
                    step_id=req.step_id,
                    type=EventType.APPROVAL_REQUIRED,
                    payload=pending or {"action_hash": req.canonical_action_hash()},
                )
            )
            return snap

        if res.status == ActionStatus.BLOCKED or ver is None or ver.verdict != Verdict.PASS:
            snap["errors"] = [*list(snap.get("errors") or []), res.message or "Action blocked or failed verification."]
            snap["final_report"] = {"verdict": Verdict.FAIL.value, "reason": res.message or "blocked"}
            await self._emit_state(tid, snap, TaskState.BLOCKED)
            await self.store.tasks.update_job_status(tid, "blocked")
            return snap

        await self.store.append_event(
            SSEEvent(
                event_id=1,
                task_id=tid,
                step_id=req.step_id,
                type=EventType.STEP_RESULT,
                payload=res.model_dump(mode="json"),
            )
        )
        await self.store.append_event(
            SSEEvent(
                event_id=1,
                task_id=tid,
                step_id=req.step_id,
                type=EventType.VERIFICATION_RESULT,
                payload=ver.model_dump(mode="json"),
            )
        )
        snap["pending_request"] = None
        snap["pending_approval_hash"] = None
        snap["final_report"] = {
            "task_id": str(tid),
            "verdict": Verdict.PASS.value,
            "done": [req.tool_id],
            "evidence_refs": ver.evidence_refs,
            "changed_files": [c.target for c in res.side_effects],
        }
        await self._emit_state(tid, snap, TaskState.VERIFIED)
        await self._emit_state(tid, snap, TaskState.COMPLETED)
        await self.store.tasks.update_job_status(tid, "completed")
        return snap

    async def run(self, task_id: UUID, user_intent: str, confirmed_scope: ScopeSpec, **kwargs: Any) -> dict[str, Any]:
        await self.store.tasks.update_job_status(task_id, "running")
        snap: dict[str, Any] = {
            "task_id": str(task_id),
            "user_intent": user_intent,
            "confirmed_scope": confirmed_scope.model_dump(mode="json"),
            "state": TaskState.RECEIVED.value,
            "macro_steps": [],
            "errors": [],
        }
        await self._emit_state(task_id, snap, TaskState.CLASSIFIED)
        await self._emit_state(task_id, snap, TaskState.SCOPED)
        if self.step_delay_s > 0:
            await asyncio.sleep(self.step_delay_s)
        req = self._build_request(task_id, user_intent, confirmed_scope)
        snap["macro_steps"] = [
            {"step_id": str(req.step_id), "tool_id": req.tool_id, "args": req.args, "risk": req.risk.value}
        ]
        await self._emit_state(task_id, snap, TaskState.PLANNED)
        await self.store.append_event(
            SSEEvent(event_id=1, task_id=task_id, type=EventType.PLAN_READY, payload={"step_count": 1})
        )
        return await self._execute_request(task_id, snap, req)

    async def resume(
        self, task_id: UUID, *, approval: ApprovalDecision | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        snap = await self.store.load_checkpoint(task_id) or {}
        if approval is None:
            return snap
        if approval.decision == "reject":
            await self.store.approvals.consume_decision(task_id=task_id, decision=approval)
            snap["pending_request"] = None
            snap["errors"] = [*list(snap.get("errors") or []), "User rejected R2 action."]
            snap["final_report"] = {"verdict": Verdict.FAIL.value, "reason": "rejected"}
            await self._emit_state(task_id, snap, TaskState.BLOCKED)
            await self.store.tasks.update_job_status(task_id, "blocked")
            return snap
        if approval.decision == "modify_scope":
            await self.store.approvals.consume_decision(task_id=task_id, decision=approval)
            new_scope = approval.modified_scope or ScopeSpec()
            snap["confirmed_scope"] = new_scope.model_dump(mode="json")
            await self._emit_state(task_id, snap, TaskState.SCOPED, scope_modified=True)
            req = self._build_request(task_id, str(snap.get("user_intent", "")), new_scope)
            snap["macro_steps"] = [{"step_id": str(req.step_id), "tool_id": req.tool_id, "args": req.args}]
            await self._emit_state(task_id, snap, TaskState.PLANNED)
            # Re-evaluate against modified scope; fresh R2 approval will be requested for new scope.
            return await self._execute_request(task_id, snap, req, approval=None)

        raw_req = snap.get("pending_request")
        if not isinstance(raw_req, dict):
            return snap
        req = ActionRequest.model_validate(raw_req)
        await self._emit_state(task_id, snap, TaskState.READY)
        return await self._execute_request(task_id, snap, req, approval=approval)

    async def cancel(self, task_id: UUID) -> dict[str, Any] | None:
        await self.store.tasks.mark_cancelled(task_id)
        snap = await self.store.load_checkpoint(task_id) or {"task_id": str(task_id)}
        await self._emit_state(task_id, snap, TaskState.CANCELLED)
        return snap


def make_sample_approval_decision(pending: dict[str, Any], decision: str = "approve_once") -> ApprovalDecision:
    return ApprovalDecision(
        approval_id=UUID(str(pending["id"])),
        action_hash=str(pending["action_hash"]),
        decision=decision,  # type: ignore[arg-type]
        nonce=str(pending["nonce"]),
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
