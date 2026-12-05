"""Canonical task lifecycle states and allowed FSM transition rules."""

from __future__ import annotations

from enum import StrEnum

from aegis.contracts.errors import InvalidRequestError


class TaskState(StrEnum):
    """Shared task lifecycle state enumeration aligned with Blueprint p. 7."""

    RECEIVED = "RECEIVED"
    CLASSIFIED = "CLASSIFIED"
    SCOPED = "SCOPED"
    PLANNED = "PLANNED"
    POLICY_CHECK = "POLICY_CHECK"
    BLOCKED = "BLOCKED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    READY = "READY"
    EXECUTING = "EXECUTING"
    OBSERVED = "OBSERVED"
    VERIFIED = "VERIFIED"
    RETRY_BOUNDED = "RETRY_BOUNDED"
    REPLAN_BOUNDED = "REPLAN_BOUNDED"
    ROLLBACK_IF_AVAILABLE = "ROLLBACK_IF_AVAILABLE"
    NEXT_STEP = "NEXT_STEP"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_STATES: frozenset[TaskState] = frozenset(
    {
        TaskState.BLOCKED,
        TaskState.COMPLETED,
        TaskState.PARTIAL,
        TaskState.FAILED,
        TaskState.CANCELLED,
    }
)

ACTIVE_STATES: frozenset[TaskState] = frozenset(
    state for state in TaskState if state not in TERMINAL_STATES
)

ALLOWED_STATE_TRANSITIONS: dict[TaskState, set[TaskState]] = {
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


def validate_state_transition(src: TaskState, dst: TaskState) -> TaskState:
    """Validate `(src -> dst)` according to the shared state machine contract."""
    if dst == src:
        return dst
    if dst not in ALLOWED_STATE_TRANSITIONS.get(src, set()):
        raise InvalidRequestError(f"Illegal state transition: {src.value} -> {dst.value}")
    return dst
