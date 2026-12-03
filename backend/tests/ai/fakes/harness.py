"""In-memory deterministic FakeBroker and FakeWorkflowStateStore for Phase 1-3 tests."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PureWindowsPath
from typing import Any
from uuid import UUID

from aegis.ai.contracts_bridge import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    ApprovalDecision,
    BrokerRiskTier,
    ChangeRecord,
    ErrorCode,
    PredicateResult,
    SSEEvent,
    Verdict,
    VerificationResult,
)

# Authoritative risk tier table owned by broker (never trusted from model input).
AUTHORITATIVE_TOOL_RISK: dict[str, BrokerRiskTier] = {
    "folder_list": BrokerRiskTier.R0,
    "file_read": BrokerRiskTier.R0,
    "repo_inspect": BrokerRiskTier.R0,
    "search_symbols": BrokerRiskTier.R0,
    "read_file": BrokerRiskTier.R0,
    "uia_inspect": BrokerRiskTier.R0,
    "process_status": BrokerRiskTier.R0,
    "git_diff": BrokerRiskTier.R0,
    "folder_create": BrokerRiskTier.R1,
    "apply_patch": BrokerRiskTier.R1,
    "run_tests": BrokerRiskTier.R1,
    "uia_click": BrokerRiskTier.R1,
    "browser_open_local": BrokerRiskTier.R1,
    "file_move_bulk": BrokerRiskTier.R2,
    "browser_export_report": BrokerRiskTier.R2,
    "schedule_task": BrokerRiskTier.R2,
    "delete_arbitrary": BrokerRiskTier.R3,
    "uac_bypass": BrokerRiskTier.R4,
    "edit_policy_db": BrokerRiskTier.R4,
}


def _is_path_within_scope(candidate: str, allowed_roots: list[str]) -> bool:
    if not allowed_roots:
        return False
    if ".." in candidate.replace("/", "\\").split("\\"):
        return False
    cand = PureWindowsPath(candidate)
    cand_parts = [p.lower() for p in cand.parts]
    for root in allowed_roots:
        root_parts = [p.lower() for p in PureWindowsPath(root).parts]
        if len(cand_parts) >= len(root_parts) and cand_parts[: len(root_parts)] == root_parts:
            return True
    return False


@dataclass
class FakeBroker:
    """Deterministic policy broker implementing R0-R4 checks, scopes, and nonces."""

    task_scopes: dict[UUID, list[str]] = field(default_factory=dict)
    executed_requests: list[ActionRequest] = field(default_factory=list)
    used_nonces: set[str] = field(default_factory=set)
    handlers: dict[str, Callable[[ActionRequest], tuple[ActionResult, VerificationResult]]] = field(
        default_factory=dict
    )
    capabilities: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"capability_id": "win.folder.list", "tool_id": "folder_list", "risk": "R0", "status": "Supported"},
            {"capability_id": "win.folder.create", "tool_id": "folder_create", "risk": "R1", "status": "Supported"},
            {"capability_id": "win.file.read", "tool_id": "file_read", "risk": "R0", "status": "Supported"},
            {"capability_id": "win.file.move_bulk", "tool_id": "file_move_bulk", "risk": "R2", "status": "Supported"},
            {"capability_id": "win.process.status", "tool_id": "process_status", "risk": "R0", "status": "Supported"},
            {"capability_id": "win.browser.local", "tool_id": "browser_open_local", "risk": "R1", "status": "Supported"},
            {"capability_id": "win.browser.export", "tool_id": "browser_export_report", "risk": "R2", "status": "Supported"},
            {"capability_id": "win.schedule.task", "tool_id": "schedule_task", "risk": "R2", "status": "Supported"},
            {"capability_id": "code.repo.inspect", "tool_id": "repo_inspect", "risk": "R0", "status": "Supported"},
            {"capability_id": "code.symbols.search", "tool_id": "search_symbols", "risk": "R0", "status": "Supported"},
            {"capability_id": "code.file.read", "tool_id": "read_file", "risk": "R0", "status": "Supported"},
            {"capability_id": "code.git.diff", "tool_id": "git_diff", "risk": "R0", "status": "Supported"},
            {"capability_id": "code.patch.apply", "tool_id": "apply_patch", "risk": "R1", "status": "Supported"},
            {"capability_id": "code.tests.run", "tool_id": "run_tests", "risk": "R1", "status": "Supported"},
            {"capability_id": "win.uia.inspect", "tool_id": "uia_inspect", "risk": "R0", "status": "Supported"},
            {"capability_id": "win.uia.click", "tool_id": "uia_click", "risk": "R1", "status": "Supported"},
        ]
    )

    async def list_capabilities(self) -> list[dict[str, Any]]:
        return list(self.capabilities)

    async def execute(
        self,
        request: ActionRequest,
        approval: ApprovalDecision | None = None,
    ) -> tuple[ActionResult, VerificationResult | None]:
        """Enforce allowlist, authoritative risk, scope containment, and approval binding."""
        tier = AUTHORITATIVE_TOOL_RISK.get(request.tool_id)
        if tier is None:
            return (
                ActionResult(
                    status=ActionStatus.BLOCKED,
                    error_code=ErrorCode.UNSUPPORTED,
                    message=f"Unknown or unregistered tool_id={request.tool_id!r}",
                ),
                None,
            )

        if tier in (BrokerRiskTier.R3, BrokerRiskTier.R4):
            return (
                ActionResult(
                    status=ActionStatus.BLOCKED,
                    error_code=ErrorCode.DENIED,
                    message=f"Tool {request.tool_id!r} has {tier} risk and is forbidden.",
                ),
                None,
            )

        # Enforce server-owned scope for path args.
        allowed_paths = self.task_scopes.get(request.task_id, request.scope.paths)
        for key in ("path", "target_path", "source_path", "dest_path", "repo_root"):
            if (
                key in request.args
                and isinstance(request.args[key], str)
                and not _is_path_within_scope(request.args[key], allowed_paths)
            ):
                    return (
                        ActionResult(
                            status=ActionStatus.BLOCKED,
                            error_code=ErrorCode.DENIED,
                            message=f"Path {request.args[key]!r} outside confirmed scope {allowed_paths!r}.",
                        ),
                        None,
                    )

        # R2 actions require a valid, unexpired, unused, hash-matching human approval unless dry_run.
        if tier == BrokerRiskTier.R2 and not request.dry_run:
            if approval is None or approval.decision != "approve_once":
                return (
                    ActionResult(
                        status=ActionStatus.BLOCKED,
                        error_code=ErrorCode.NEEDS_APPROVAL,
                        message="R2 user-impacting action requires explicit approve_once decision.",
                    ),
                    None,
                )
            if approval.action_hash != request.canonical_action_hash():
                return (
                    ActionResult(
                        status=ActionStatus.BLOCKED,
                        error_code=ErrorCode.DENIED,
                        message="Stale approval: action_hash mismatch.",
                    ),
                    None,
                )
            if approval.expires_at <= datetime.now(UTC):
                return (
                    ActionResult(
                        status=ActionStatus.BLOCKED,
                        error_code=ErrorCode.DENIED,
                        message="Approval token expired.",
                    ),
                    None,
                )
            if approval.nonce in self.used_nonces:
                return (
                    ActionResult(
                        status=ActionStatus.BLOCKED,
                        error_code=ErrorCode.DENIED,
                        message="Replay rejected: approval nonce already consumed.",
                    ),
                    None,
                )
            self.used_nonces.add(approval.nonce)

        self.executed_requests.append(request)

        if request.tool_id in self.handlers:
            return self.handlers[request.tool_id](request)

        # Default deterministic pass with real evidence hash.
        evidence_hash = hashlib.sha256(
            f"{request.task_id}:{request.step_id}:{request.tool_id}".encode()
        ).hexdigest()
        side_effects = (
            []
            if tier == BrokerRiskTier.R0 or request.dry_run
            else [ChangeRecord(kind=request.tool_id, target=str(request.args.get("path", "fixture")), reversible=True)]
        )
        pred_results = [
            PredicateResult(predicate=p, verdict=Verdict.PASS, actual=p.expected, detail="fake verified")
            for p in request.expected_postconditions
        ]
        result = ActionResult(
            status=ActionStatus.OK,
            observation={"tool_id": request.tool_id, "dry_run": request.dry_run, "args": request.args},
            stdout_ref=evidence_hash,
            side_effects=side_effects,
            reversible=(tier == BrokerRiskTier.R1 or request.dry_run),
        )
        verification = VerificationResult(
            verdict=Verdict.PASS,
            predicate_results=pred_results,
            evidence_refs=[evidence_hash],
            reason="Independent fake predicate check passed.",
        )
        return result, verification


@dataclass
class FakeWorkflowStateStore:
    """In-memory checkpoint, monotonic SSE event log, artifact store, and cancel flags."""

    checkpoints: dict[UUID, list[dict[str, Any]]] = field(default_factory=dict)
    events: dict[UUID, list[SSEEvent]] = field(default_factory=dict)
    cancelled_tasks: set[UUID] = field(default_factory=set)
    artifacts: dict[str, bytes] = field(default_factory=dict)

    async def save_checkpoint(self, task_id: UUID, snapshot: dict[str, Any]) -> None:
        self.checkpoints.setdefault(task_id, []).append(snapshot)

    async def load_checkpoint(self, task_id: UUID) -> dict[str, Any] | None:
        history = self.checkpoints.get(task_id)
        return history[-1] if history else None

    async def append_event(self, event: SSEEvent) -> None:
        self.events.setdefault(event.task_id, []).append(event)

    async def is_cancelled(self, task_id: UUID) -> bool:
        return task_id in self.cancelled_tasks

    async def save_artifact(self, content: str | bytes, kind: str) -> str:
        raw = content.encode("utf-8") if isinstance(content, str) else content
        digest = hashlib.sha256(raw).hexdigest()
        self.artifacts[digest] = raw
        return digest

    def next_event_id(self, task_id: UUID) -> int:
        return len(self.events.get(task_id, [])) + 1
