"""Typed persisted workflow state schema for AEGIS Custom Async FSM."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from aegis.ai.contracts_bridge import (
    ActionRequest,
    ScopeSpec,
    TaskState,
)
from aegis.ai.schemas import (
    BudgetUsage,
    FinalReport,
    MacroStep,
    StepOutcomeRecord,
    TaskBudget,
)
from pydantic import BaseModel, ConfigDict, Field


class WorkflowState(BaseModel):
    """Serializable FSM snapshot stored via Tanisha's WorkflowStateStoreProtocol."""

    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    user_intent: str = Field(min_length=1)
    confirmed_scope: ScopeSpec = Field(default_factory=ScopeSpec)
    state: TaskState = TaskState.RECEIVED
    intent_kind: str | None = None
    macro_steps: list[MacroStep] = Field(default_factory=list)
    current_step_index: int = Field(default=0, ge=0)
    pending_request: ActionRequest | None = None
    pending_approval_hash: str | None = None
    observations: list[dict[str, Any]] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    step_outcomes: list[StepOutcomeRecord] = Field(default_factory=list)
    budget: TaskBudget = Field(default_factory=TaskBudget)
    usage: BudgetUsage = Field(default_factory=BudgetUsage)
    cancelled: bool = False
    errors: list[str] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list)
    uncertain_inflight_step_id: UUID | None = None
    event_counter: int = Field(default=0, ge=0)
    final_report: FinalReport | None = None
