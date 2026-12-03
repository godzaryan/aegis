"""Bridge importing Tanisha's canonical `aegis.contracts` when merged on main.

During parallel branch work before `aegis/contracts/` exists, falls back cleanly
to `_provisional_contracts` so `aegis.ai` never introduces merge conflicts in
Tanisha's owned folders.
"""

from __future__ import annotations

from typing import Any, Protocol
from uuid import UUID

try:
    from aegis.contracts import (  # type: ignore[import-not-found]
        ActionRequest,
        ActionResult,
        ActionStatus,
        ApprovalDecision,
        BrokerRiskTier,
        ChangeRecord,
        ErrorCode,
        EventType,
        ModelResponse,
        PredicateResult,
        RiskLevel,
        ScopeSpec,
        SSEEvent,
        StatePredicate,
        TaskState,
        TokenUsage,
        Verdict,
        VerificationResult,
    )

    USING_PROVISIONAL_CONTRACTS = False
except ModuleNotFoundError:
    from aegis.ai._provisional_contracts import (
        ActionRequest,
        ActionResult,
        ActionStatus,
        ApprovalDecision,
        BrokerRiskTier,
        ChangeRecord,
        ErrorCode,
        EventType,
        ModelResponse,
        PredicateResult,
        RiskLevel,
        ScopeSpec,
        SSEEvent,
        StatePredicate,
        TaskState,
        TokenUsage,
        Verdict,
        VerificationResult,
    )

    USING_PROVISIONAL_CONTRACTS = True


class ToolBrokerProtocol(Protocol):
    """Protocol implemented by Tanisha's deterministic policy broker (or FakeBroker)."""

    async def execute(
        self,
        request: ActionRequest,
        approval: ApprovalDecision | None = None,
    ) -> tuple[ActionResult, VerificationResult | None]:
        """Authorize, execute, and independently verify one ActionRequest."""
        ...

    async def list_capabilities(self) -> list[dict[str, Any]]:
        """Return versioned capability registry entries available to the planner."""
        ...


class WorkflowStateStoreProtocol(Protocol):
    """Framework-agnostic persistence contract owned by Tanisha's storage service."""

    async def save_checkpoint(self, task_id: UUID, snapshot: dict[str, Any]) -> None:
        """Persist current workflow state snapshot before side effects or pause."""
        ...

    async def load_checkpoint(self, task_id: UUID) -> dict[str, Any] | None:
        """Load latest persisted workflow state snapshot for recovery/resume."""
        ...

    async def append_event(self, event: SSEEvent) -> None:
        """Append monotonic task event to durable log and SSE stream."""
        ...

    async def is_cancelled(self, task_id: UUID) -> bool:
        """Check idempotent cancellation flag from FastAPI `/cancel` endpoint."""
        ...

    async def save_artifact(self, content: str | bytes, kind: str) -> str:
        """Persist content-addressed artifact and return its 64-char SHA-256 ID."""
        ...


__all__ = [
    "USING_PROVISIONAL_CONTRACTS",
    "ActionRequest",
    "ActionResult",
    "ActionStatus",
    "ApprovalDecision",
    "BrokerRiskTier",
    "ChangeRecord",
    "ErrorCode",
    "EventType",
    "ModelResponse",
    "PredicateResult",
    "RiskLevel",
    "SSEEvent",
    "ScopeSpec",
    "StatePredicate",
    "TaskState",
    "TokenUsage",
    "ToolBrokerProtocol",
    "Verdict",
    "VerificationResult",
    "WorkflowStateStoreProtocol",
]
