"""FastAPI HTTP request and response contract models matching shared endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from aegis.contracts.actions import ScopeSpec
from aegis.contracts.states import TaskState


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    bind_host: str = "127.0.0.1"
    storage_wal: bool = True
    version: str = "0.1.0"


class CreateTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_intent: str = Field(min_length=1, max_length=4000)
    scope: ScopeSpec = Field(default_factory=ScopeSpec)
    workspace_id: str | None = None
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class ApprovalSummary(BaseModel):
    approval_id: UUID
    action_hash: str
    nonce: str
    expires_at: datetime
    tool_id: str
    args: dict[str, Any] = Field(default_factory=dict)
    risk_tier: str = "R2"
    status: str = "pending"


class TaskSnapshotOut(BaseModel):
    task_id: UUID
    user_intent: str
    state: TaskState
    scope: ScopeSpec
    workspace_id: str | None = None
    created_at: datetime
    updated_at: datetime
    cancelled: bool = False
    steps: list[dict[str, Any]] = Field(default_factory=list)
    plan: list[dict[str, Any]] = Field(default_factory=list)
    pending_approval: ApprovalSummary | None = None
    final_report: dict[str, Any] | None = None
    errors: list[str] = Field(default_factory=list)


class ApproveTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_id: UUID
    action_hash: str = Field(min_length=16, max_length=128)
    decision: Literal["approve_once", "reject", "modify_scope"]
    modified_scope: ScopeSpec | None = None
    nonce: str = Field(min_length=8, max_length=128)


class CancelTaskResponse(BaseModel):
    task_id: UUID
    state: TaskState
    cancellation_acknowledged: bool = True
    performed_side_effects: list[dict[str, Any]] = Field(default_factory=list)
    message: str


class CapabilityOut(BaseModel):
    capability_id: str
    tool_id: str
    version: str
    supported_builds: list[str] = Field(default_factory=list)
    adapter: str
    risk: str
    verifier: str
    status: Literal["supported", "partial", "unsupported", "manual_only", "unsafe"] = "supported"
    args_schema: dict[str, Any] = Field(default_factory=dict)
    description: str = ""


class WorkspaceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root: str = Field(min_length=1, max_length=1024)
    label: str | None = Field(default=None, max_length=128)


class WorkspaceResponse(BaseModel):
    workspace_id: str
    root_path: str
    label: str
    created_at: datetime


class WorkspaceDiffResponse(BaseModel):
    workspace_id: str
    root_path: str
    diff_summary: str
    changed_files: list[str] = Field(default_factory=list)
    test_refs: list[str] = Field(default_factory=list)
    redacted: bool = True


class EvalRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)
    hardware: dict[str, Any] = Field(default_factory=dict)
    task_set: str = Field(min_length=1, max_length=128)
    metrics: dict[str, Any] = Field(default_factory=dict)
    csv_ref: str | None = None


class EvalRunResponse(BaseModel):
    run_id: str
    model: str
    task_set: str
    metrics: dict[str, Any]
    csv_ref: str | None = None
    created_at: datetime


class MetricsResponse(BaseModel):
    total_tasks: int
    tasks_by_state: dict[str, int]
    total_executions: int
    total_approvals: int
    total_benchmark_runs: int
    recent_runs: list[EvalRunResponse] = Field(default_factory=list)


class SettingsResponse(BaseModel):
    max_actions_per_task: int = Field(default=12, ge=1, le=50)
    retention_days: int = Field(default=30, ge=1, le=3650)
    require_consent_for_sensitive_artifacts: bool = True
    offline_only: bool = True
    allow_r3_privileged: bool = False
    allow_r4_forbidden: bool = False


class SettingsPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_actions_per_task: int | None = Field(default=None, ge=1, le=50)
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    require_consent_for_sensitive_artifacts: bool | None = None
    offline_only: bool | None = None
    allow_r3_privileged: bool | None = None
    allow_r4_forbidden: bool | None = None


class ArtifactDeleteResponse(BaseModel):
    sha256: str
    deleted: bool
    message: str


class PreferenceOut(BaseModel):
    key: str
    value: Any
    source: str
    updated_at: datetime


class TaskExportResponse(BaseModel):
    task_id: UUID
    redacted: bool = True
    record_count: int
    jsonl: str
