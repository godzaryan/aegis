"""Framework-agnostic ports linking AI workflow, SQLite storage, policy broker, and domain adapters."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel

from aegis.contracts.actions import (
    ActionRequest,
    ActionResult,
    ApprovalDecision,
    ModelResponse,
    ScopeSpec,
    VerificationResult,
)
from aegis.contracts.events import SSEEvent


@dataclass(frozen=True)
class AdapterContext:
    """Least-privilege execution context supplied by PolicyBroker to approved adapters."""

    task_id: UUID
    step_id: UUID
    scope: ScopeSpec
    dry_run: bool
    is_cancelled: Callable[[], Awaitable[bool]]
    save_artifact: Callable[[str | bytes, str], Awaitable[str]]


class DomainAdapterProtocol(Protocol):
    """Typed port implemented by Windows (Subhrodeep), Coding (Sanatan), and Mock adapters."""

    async def observe(self, request: ActionRequest, context: AdapterContext) -> ActionResult:
        """Observe live state or execute an R0 read-only probe."""
        ...

    async def act(self, request: ActionRequest, authorized_context: AdapterContext) -> ActionResult:
        """Execute an authorized R1/R2 operation using typed arguments only."""
        ...

    async def verify(
        self,
        request: ActionRequest,
        result: ActionResult,
        read_context: AdapterContext,
    ) -> VerificationResult:
        """Independently verify postconditions from read-only state."""
        ...


class ToolBrokerProtocol(Protocol):
    """Policy gate port implemented by `PolicyBroker` (and Akash/UI fake test harnesses)."""

    async def execute(
        self,
        request: ActionRequest,
        approval: ApprovalDecision | None = None,
    ) -> tuple[ActionResult, VerificationResult | None]:
        """Authorize, execute, and independently verify one ActionRequest."""
        ...

    async def list_capabilities(self) -> list[dict[str, Any]]:
        """Return versioned capability registry entries available to the planner and UI."""
        ...


class WorkflowStateStoreProtocol(Protocol):
    """Durable SQLite persistence and artifact port owned by Tanisha's storage layer."""

    async def save_checkpoint(self, task_id: UUID, snapshot: dict[str, Any]) -> None:
        """Persist current workflow state snapshot before side effects or pause."""
        ...

    async def load_checkpoint(self, task_id: UUID) -> dict[str, Any] | None:
        """Load latest persisted workflow state snapshot for recovery/resume."""
        ...

    async def append_event(self, event: SSEEvent) -> None:
        """Append monotonic task event to durable SQLite log and SSE stream."""
        ...

    async def is_cancelled(self, task_id: UUID) -> bool:
        """Check idempotent cancellation flag from FastAPI `/cancel`."""
        ...

    async def save_artifact(self, content: str | bytes, kind: str) -> str:
        """Persist content-addressed artifact and return its 64-char SHA-256 ID."""
        ...


class ModelProviderProtocol(Protocol):
    """Local inference adapter port implemented by Akash (`OllamaProvider`/`LlamaCppProvider`)."""

    async def generate(
        self,
        messages: list[dict[str, str]],
        response_schema: type[BaseModel],
        budget: Any | None = None,
        *,
        cancel_event: Any | None = None,
        prompt_version: str = "v1",
        temperature: float = 0.1,
        seed: int = 42,
        timeout_s: float | None = None,
    ) -> ModelResponse:
        ...


class WorkflowRunnerProtocol(Protocol):
    """Typed orchestration contract invoked by Tanisha's FastAPI worker queue."""

    async def run(
        self,
        task_id: UUID,
        user_intent: str,
        confirmed_scope: ScopeSpec,
        **kwargs: Any,
    ) -> Any:
        ...

    async def resume(
        self,
        task_id: UUID,
        *,
        approval: ApprovalDecision | None = None,
        **kwargs: Any,
    ) -> Any:
        ...

    async def cancel(self, task_id: UUID) -> Any:
        ...
