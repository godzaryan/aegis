"""State transition rules and recoverability predicates for AEGIS FSM."""

from __future__ import annotations

from aegis.ai.contracts_bridge import (
    ActionResult,
    ActionStatus,
    ErrorCode,
    TaskState,
    Verdict,
    VerificationResult,
)

# Explicit valid state transitions aligned with Blueprint p. 7 and Personal Plan p. 9.
ALLOWED_TRANSITIONS: dict[TaskState, set[TaskState]] = {
    TaskState.RECEIVED: {TaskState.CLASSIFIED, TaskState.CANCELLED, TaskState.FAILED},
    TaskState.CLASSIFIED: {
        TaskState.SCOPED,
        TaskState.BLOCKED,
        TaskState.CANCELLED,
        TaskState.FAILED,
    },
    TaskState.SCOPED: {TaskState.PLANNED, TaskState.BLOCKED, TaskState.CANCELLED, TaskState.FAILED},
    TaskState.PLANNED: {
        TaskState.POLICY_CHECK,
        TaskState.BLOCKED,
        TaskState.COMPLETED,
        TaskState.PARTIAL,
        TaskState.FAILED,
        TaskState.CANCELLED,
    },
    TaskState.POLICY_CHECK: {
        TaskState.READY,
        TaskState.AWAITING_APPROVAL,
        TaskState.BLOCKED,
        TaskState.PARTIAL,
        TaskState.CANCELLED,
        TaskState.FAILED,
    },
    TaskState.AWAITING_APPROVAL: {
        TaskState.READY,
        TaskState.SCOPED,
        TaskState.BLOCKED,
        TaskState.CANCELLED,
        TaskState.FAILED,
    },
    TaskState.READY: {TaskState.EXECUTING, TaskState.PARTIAL, TaskState.CANCELLED, TaskState.FAILED},
    TaskState.EXECUTING: {
        TaskState.OBSERVED,
        TaskState.CANCELLED,
        TaskState.PARTIAL,
        TaskState.FAILED,
    },
    TaskState.OBSERVED: {
        TaskState.VERIFIED,
        TaskState.POLICY_CHECK,
        TaskState.BLOCKED,
        TaskState.RETRY_BOUNDED,
        TaskState.REPLAN_BOUNDED,
        TaskState.ROLLBACK_IF_AVAILABLE,
        TaskState.PARTIAL,
        TaskState.FAILED,
        TaskState.CANCELLED,
    },
    TaskState.VERIFIED: {
        TaskState.NEXT_STEP,
        TaskState.COMPLETED,
        TaskState.PARTIAL,
        TaskState.FAILED,
        TaskState.CANCELLED,
    },
    TaskState.NEXT_STEP: {
        TaskState.POLICY_CHECK,
        TaskState.BLOCKED,
        TaskState.COMPLETED,
        TaskState.CANCELLED,
        TaskState.FAILED,
    },
    TaskState.RETRY_BOUNDED: {
        TaskState.POLICY_CHECK,
        TaskState.REPLAN_BOUNDED,
        TaskState.EXECUTING,
        TaskState.FAILED,
        TaskState.CANCELLED,
    },
    TaskState.REPLAN_BOUNDED: {
        TaskState.SCOPED,
        TaskState.PLANNED,
        TaskState.POLICY_CHECK,
        TaskState.FAILED,
        TaskState.CANCELLED,
    },
    TaskState.ROLLBACK_IF_AVAILABLE: {
        TaskState.PARTIAL,
        TaskState.FAILED,
        TaskState.CANCELLED,
    },
    TaskState.BLOCKED: {TaskState.CANCELLED},
    TaskState.COMPLETED: set(),
    TaskState.PARTIAL: set(),
    TaskState.FAILED: set(),
    TaskState.CANCELLED: set(),
}

_NON_RECOVERABLE_ERRORS = frozenset(
    {
        ErrorCode.DENIED,
        ErrorCode.UNSUPPORTED,
        ErrorCode.CANCELLED,
        ErrorCode.INVALID_REQUEST,
    }
)


class InvalidStateTransitionError(RuntimeError):
    """Raised on illegal state machine transitions."""


def validate_transition(src: TaskState, dst: TaskState) -> TaskState:
    """Assert `(src -> dst)` is permitted by the shared state machine."""
    if dst == src:
        return dst
    if dst not in ALLOWED_TRANSITIONS.get(src, set()):
        raise InvalidStateTransitionError(f"Illegal transition: {src.value} -> {dst.value}")
    return dst


def is_recoverable_failure(
    result: ActionResult,
    verification: VerificationResult | None,
) -> bool:
    """Return True only when retry/replan is safe and policy-permitted."""
    if result.status == ActionStatus.CANCELLED or result.status == ActionStatus.BLOCKED:
        return False
    if result.error_code in _NON_RECOVERABLE_ERRORS:
        return False
    return not (verification is not None and verification.verdict == Verdict.PASS)
