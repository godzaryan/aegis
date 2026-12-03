"""AI-core internal schemas for rolling-horizon planning, repair, budgets, and verification."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from aegis.ai.contracts_bridge import (
    RiskLevel,
    ScopeSpec,
    StatePredicate,
    Verdict,
)
from pydantic import BaseModel, ConfigDict, Field


class IntentKind(str):
    WINDOWS = "windows"
    CODING = "coding"
    COMBINED = "combined"
    AMBIGUOUS = "ambiguous"
    UNSUPPORTED = "unsupported"


class MacroStep(BaseModel):
    """High-level DAG step whose concrete args may be bound JIT from live observations."""

    model_config = ConfigDict(extra="forbid")

    step_id: UUID = Field(default_factory=uuid4)
    index: int = Field(ge=0)
    goal: str = Field(min_length=1, max_length=512)
    capability_id: str = Field(min_length=1, max_length=128)
    tool_id: str = Field(min_length=1, max_length=128)
    depends_on: list[UUID] = Field(default_factory=list)
    risk_hint: RiskLevel = RiskLevel.READ
    dry_run: bool = False
    requires_live_binding: bool = True
    proposed_args: dict[str, Any] = Field(default_factory=dict)
    preconditions: list[StatePredicate] = Field(default_factory=list)
    expected_postconditions: list[StatePredicate] = Field(default_factory=list)


class TurnPlanOutput(BaseModel):
    """Structured LLM output for unified intent classification and macro-planning."""

    model_config = ConfigDict(extra="forbid")

    intent_kind: Literal["windows", "coding", "combined", "ambiguous", "unsupported"]
    candidate_scopes: ScopeSpec = Field(default_factory=ScopeSpec)
    clarifying_questions: list[str] = Field(default_factory=list)
    unsupported_reason: str | None = None
    rationale_summary: str = Field(default="", max_length=512)
    macro_steps: list[MacroStep] = Field(default_factory=list)


class StepBindingOutput(BaseModel):
    """Structured LLM output binding one MacroStep to concrete args from latest observation."""

    model_config = ConfigDict(extra="forbid")

    tool_id: str = Field(min_length=1, max_length=128)
    args: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = False
    requires_approval_hint: bool = False
    cannot_bind_reason: str | None = None


class RepairDecisionOutput(BaseModel):
    """Structured LLM output for bounded failure diagnosis (max 2 retries per step)."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["retry_step", "replan", "abort"]
    diagnosis: str = Field(min_length=1, max_length=512)
    revised_tool_id: str | None = None
    revised_args: dict[str, Any] = Field(default_factory=dict)
    needs_reobserve: bool = True


class TaskBudget(BaseModel):
    """Hard resource and safety caps enforced on every workflow run."""

    model_config = ConfigDict(extra="forbid")

    max_actions: int = Field(default=12, ge=1, le=50)
    max_tokens: int = Field(default=16000, ge=256, le=200000)
    max_wall_s: float = Field(default=180.0, ge=5.0, le=1800.0)
    max_replans: int = Field(default=2, ge=0, le=5)
    max_retries_per_step: int = Field(default=2, ge=0, le=2)


class BudgetUsage(BaseModel):
    """Mutable runtime usage counters tracked across checkpoints."""

    model_config = ConfigDict(extra="forbid")

    actions_executed: int = Field(default=0, ge=0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    replans_used: int = Field(default=0, ge=0)
    retries_by_step: dict[str, int] = Field(default_factory=dict)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class StepOutcomeRecord(BaseModel):
    """Recorded execution + verification pair consumed by the Final Verifier."""

    model_config = ConfigDict(extra="forbid")

    step_id: UUID
    goal: str
    tool_id: str
    executed: bool
    action_status: str
    verification_verdict: Verdict
    evidence_refs: list[str] = Field(default_factory=list)
    changed_files: list[str] = Field(default_factory=list)
    reason: str = ""


class FinalReport(BaseModel):
    """Grounded end-of-task report; never infers success without verified predicates."""

    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    requested: str
    final_state: str
    verdict: Verdict
    done: list[str] = Field(default_factory=list)
    not_done: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    changed_files: list[str] = Field(default_factory=list)
    next_human_action: str = ""
    limitations: list[str] = Field(default_factory=list)
