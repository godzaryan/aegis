"""Canonical Server-Sent Event envelope definitions for durable replay and UI streaming."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class EventType(StrEnum):
    """Typed lifecycle event types pushed over `GET /tasks/{id}/events`."""

    TASK_STATE = "task.state"
    PLAN_READY = "plan.ready"
    APPROVAL_REQUIRED = "approval.required"
    STEP_STARTED = "step.started"
    STEP_RESULT = "step.result"
    VERIFICATION_RESULT = "verification.result"
    ARTIFACT_CREATED = "artifact.created"
    TASK_ERROR = "task.error"


class SSEEvent(BaseModel):
    """Immutable, monotonically ordered task event persisted in SQLite and streamed via SSE."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    event_id: int = Field(ge=1)
    task_id: UUID
    step_id: UUID | None = None
    type: EventType
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    payload: dict[str, Any] = Field(default_factory=dict)
