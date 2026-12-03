"""Provisional shared contract mirrors used until Tanisha merges `aegis.contracts` to main.

Field definitions match `AEGIS_Akash_Kumar.pdf` (pp. 8-9) and the 31-page blueprint
(pp. 7, 12, 17). Once `aegis.contracts` exists on the import path, `contracts_bridge.py`
binds to Tanisha's canonical models automatically without modifying this file.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

_SHA256_RE = re.compile(r"^(?:sha256:)?[0-9a-fA-F]{64}$")


class ErrorCode(StrEnum):
    INVALID_REQUEST = "invalid_request"
    UNSUPPORTED = "unsupported"
    DENIED = "denied"
    NEEDS_APPROVAL = "needs_approval"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    PRECONDITION_FAILED = "precondition_failed"
    VERIFICATION_FAILED = "verification_failed"
    CANNOT_VERIFY = "cannot_verify"
    MODEL_ERROR = "model_error"
    INTERNAL_ERROR = "internal_error"


class TaskState(StrEnum):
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


class RiskLevel(StrEnum):
    READ = "read"
    WRITE = "write"
    PRIVILEGED = "privileged"
    FORBIDDEN = "forbidden"


class BrokerRiskTier(StrEnum):
    R0 = "R0"
    R1 = "R1"
    R2 = "R2"
    R3 = "R3"
    R4 = "R4"


class ActionStatus(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


class Verdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    CANNOT_VERIFY = "cannot_verify"


class EventType(StrEnum):
    TASK_STATE = "task.state"
    PLAN_READY = "plan.ready"
    APPROVAL_REQUIRED = "approval.required"
    STEP_STARTED = "step.started"
    STEP_RESULT = "step.result"
    VERIFICATION_RESULT = "verification.result"
    ARTIFACT_CREATED = "artifact.created"
    TASK_ERROR = "task.error"


class ScopeSpec(BaseModel):
    """Server-owned boundary of permitted paths, apps, domains, and capabilities."""

    model_config = ConfigDict(extra="forbid")

    paths: list[str] = Field(default_factory=list)
    apps: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)


class StatePredicate(BaseModel):
    """Typed assertion evaluated before or after executing a tool action."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=512)
    expected: Any = None
    description: str = Field(default="", max_length=256)


class ActionRequest(BaseModel):
    """Typed request submitted to the deterministic policy broker; never executed by LLM."""

    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    step_id: UUID = Field(default_factory=uuid4)
    tool_id: str = Field(min_length=1, max_length=128)
    args: dict[str, Any] = Field(default_factory=dict)
    scope: ScopeSpec = Field(default_factory=ScopeSpec)
    risk: RiskLevel = RiskLevel.READ
    preconditions: list[StatePredicate] = Field(default_factory=list)
    expected_postconditions: list[StatePredicate] = Field(default_factory=list)
    timeout_s: int = Field(default=30, ge=1, le=600)
    idempotency_key: str = Field(min_length=8, max_length=128)
    dry_run: bool = False
    requires_approval: bool = False

    def canonical_action_hash(self) -> str:
        """Compute deterministic SHA-256 hash binding approval to exact tool, args, and scope."""
        canonical = json.dumps(
            {
                "task_id": str(self.task_id),
                "step_id": str(self.step_id),
                "tool_id": self.tool_id,
                "args": self.args,
                "scope": self.scope.model_dump(mode="json"),
                "dry_run": self.dry_run,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ChangeRecord(BaseModel):
    """Structured side-effect entry recorded by an adapter."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=512)
    detail: str = ""
    reversible: bool = False


def _validate_sha256_ref(value: str | None) -> str | None:
    if value is None:
        return None
    if not _SHA256_RE.match(value):
        raise ValueError(f"Artifact reference must be a 64-hex SHA-256 ID, got {value!r}")
    return value.lower()


class ActionResult(BaseModel):
    """Typed outcome returned by an adapter/broker; artifact refs are SHA-256 IDs only."""

    model_config = ConfigDict(extra="forbid")

    status: ActionStatus
    observation: dict[str, Any] = Field(default_factory=dict)
    stdout_ref: str | None = None
    stderr_ref: str | None = None
    screenshot_ref: str | None = None
    before_ref: str | None = None
    after_ref: str | None = None
    test_report_ref: str | None = None
    side_effects: list[ChangeRecord] = Field(default_factory=list)
    reversible: bool = False
    error_code: ErrorCode | None = None
    message: str | None = None

    @field_validator(
        "stdout_ref",
        "stderr_ref",
        "screenshot_ref",
        "before_ref",
        "after_ref",
        "test_report_ref",
    )
    @classmethod
    def _check_sha256(cls, v: str | None) -> str | None:
        return _validate_sha256_ref(v)


class PredicateResult(BaseModel):
    """Independent verification outcome for one StatePredicate."""

    model_config = ConfigDict(extra="forbid")

    predicate: StatePredicate
    verdict: Verdict
    actual: Any = None
    detail: str = ""


class VerificationResult(BaseModel):
    """Read-only verification summary produced independently of the executor."""

    model_config = ConfigDict(extra="forbid")

    verdict: Verdict
    predicate_results: list[PredicateResult] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    reason: str = ""

    @field_validator("evidence_refs")
    @classmethod
    def _check_refs(cls, refs: list[str]) -> list[str]:
        return [_validate_sha256_ref(r) or r for r in refs]


class ApprovalDecision(BaseModel):
    """Explicit single-use human decision binding action_hash, scope, expiry, and nonce."""

    model_config = ConfigDict(extra="forbid")

    approval_id: UUID = Field(default_factory=uuid4)
    action_hash: str
    decision: Literal["approve_once", "reject", "modify_scope"]
    modified_scope: ScopeSpec | None = None
    nonce: str = Field(min_length=8, max_length=128)
    expires_at: datetime


class SSEEvent(BaseModel):
    """Server-Sent Event envelope pushed through Tanisha's backend stream."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    event_id: int = Field(ge=1)
    task_id: UUID
    step_id: UUID | None = None
    type: EventType
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    payload: dict[str, Any] = Field(default_factory=dict)


class TokenUsage(BaseModel):
    """Measured token counters returned by a model provider."""

    model_config = ConfigDict(extra="forbid")

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class ModelResponse(BaseModel):
    """Normalized return type for all `ModelProvider.generate` implementations."""

    model_config = ConfigDict(extra="forbid")

    parsed: dict[str, Any] | None = None
    raw_text: str = ""
    proposed_actions: list[ActionRequest] = Field(default_factory=list)
    finish_reason: str = "stop"
    usage: TokenUsage = Field(default_factory=TokenUsage)
    error: str | None = None
    model_id: str = ""
    provider: str = ""
    prompt_version: str = ""
