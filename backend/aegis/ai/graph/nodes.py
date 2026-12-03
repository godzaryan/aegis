"""Pure prompt-building and ActionRequest materialization helpers for workflow nodes."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from aegis.ai.contracts_bridge import ActionRequest, RiskLevel, ScopeSpec
from aegis.ai.prompts.registry import PromptMode, get_prompt
from aegis.ai.prompts.security import redact_secrets
from aegis.ai.schemas import MacroStep


def fit_prompt_payload(payload: dict[str, Any], *, max_chars: int = 11000) -> str:
    """Serialize prompt payload cleanly within a strict character budget for small local num_ctx."""
    serialized = json.dumps(payload, ensure_ascii=False)
    if len(serialized) <= max_chars:
        return serialized

    trimmed = dict(payload)
    # Trim optional/bulky context slices in priority order without losing intent or scope
    for key in ("repo_context", "retrieved_docs", "observations", "recent_observations", "preferences"):
        if trimmed.get(key):
            val = trimmed[key]
            if isinstance(val, list) and len(val) > 1:
                trimmed[key] = val[:1]
            elif isinstance(val, dict):
                trimmed[key] = {k: (str(v)[:300] if isinstance(v, str) else v) for k, v in val.items()}
            serialized = json.dumps(trimmed, ensure_ascii=False)
            if len(serialized) <= max_chars:
                return serialized

    # Drop optional context if still over budget
    for key in ("preferences", "retrieved_docs", "repo_context", "observations", "recent_observations"):
        if key in trimmed:
            trimmed[key] = [] if isinstance(trimmed[key], list) else {}
            serialized = json.dumps(trimmed, ensure_ascii=False)
            if len(serialized) <= max_chars:
                return serialized

    if "capabilities" in trimmed and isinstance(trimmed["capabilities"], list):
        compact_caps = [
            {"tool_id": c.get("tool_id"), "capability_id": c.get("capability_id"), "risk": c.get("risk")}
            for c in trimmed["capabilities"]
            if isinstance(c, dict)
        ]
        trimmed["capabilities"] = compact_caps
        serialized = json.dumps(trimmed, ensure_ascii=False)
    return serialized[:max_chars]


def build_plan_messages(
    *,
    user_intent: str,
    confirmed_scope: ScopeSpec,
    capabilities: list[dict[str, Any]],
    retrieved_docs: list[dict[str, Any]] | None = None,
    observations: list[dict[str, Any]] | None = None,
    preferences: list[dict[str, Any]] | None = None,
    repo_context: dict[str, Any] | None = None,
    prompt_mode: PromptMode = "unified",
    domain_hint: str = "plan",
    max_prompt_chars: int = 11000,
) -> tuple[list[dict[str, str]], str]:
    """Construct compact bounded prompt messages and version string for TurnPlanOutput."""
    spec = get_prompt(prompt_mode, domain_hint if prompt_mode == "specialist" else "plan")
    user_payload: dict[str, Any] = {
        "user_intent": redact_secrets(user_intent),
        "confirmed_scope": confirmed_scope.model_dump(mode="json"),
        "capabilities": capabilities[:20],
        "retrieved_docs": (retrieved_docs or [])[:4],
        "observations": (observations or [])[-4:],
        "preferences": (preferences or [])[:5],
    }
    if repo_context:
        user_payload["repo_context"] = repo_context
    content = fit_prompt_payload(user_payload, max_chars=max_prompt_chars)
    return [
        {"role": "system", "content": spec.system_prompt},
        {"role": "user", "content": content},
    ], spec.version


def build_bind_step_messages(
    *,
    step: MacroStep,
    confirmed_scope: ScopeSpec,
    observations: list[dict[str, Any]],
    capabilities: list[dict[str, Any]] | None = None,
    max_prompt_chars: int = 11000,
) -> list[dict[str, str]]:
    """Construct compact prompt messages for JIT StepBindingOutput."""
    system_prompt = (
        "You are AEGIS Step Binder. Bind concrete tool arguments inside confirmed_scope using "
        "ONLY registered capabilities. Output strictly valid JSON matching StepBindingOutput. "
        "For read/discovery steps (risk_hint='read'), derive args directly from confirmed_scope, "
        "step.goal, or step.proposed_args (or empty string/dict for optional filters) and leave "
        "cannot_bind_reason null. Only set cannot_bind_reason when a specific target file, "
        "control, or entity required by a write or dependent step is missing from both "
        "confirmed_scope and recent_observations."
    )
    user_payload = {
        "step": step.model_dump(mode="json"),
        "confirmed_scope": confirmed_scope.model_dump(mode="json"),
        "capabilities": (capabilities or [])[:20],
        "recent_observations": observations[-4:],
    }
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": fit_prompt_payload(user_payload, max_chars=max_prompt_chars)},
    ]


def build_repair_messages(
    *,
    step: MacroStep,
    confirmed_scope: ScopeSpec,
    failure_observation: dict[str, Any],
    attempt_number: int,
    capabilities: list[dict[str, Any]] | None = None,
    max_prompt_chars: int = 11000,
) -> list[dict[str, str]]:
    """Construct compact prompt messages for bounded failure diagnosis."""
    system_prompt = (
        "You are AEGIS Repair Specialist. Diagnose the actual failure observation and propose "
        "at most one bounded retry_step, replan, or abort. Output strictly valid JSON matching "
        "RepairDecisionOutput. Never propose forbidden tools or paths outside confirmed_scope."
    )
    user_payload = {
        "attempt_number": attempt_number,
        "step": step.model_dump(mode="json"),
        "confirmed_scope": confirmed_scope.model_dump(mode="json"),
        "capabilities": (capabilities or [])[:20],
        "failure": failure_observation,
    }
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": fit_prompt_payload(user_payload, max_chars=max_prompt_chars)},
    ]


def materialize_action_request(
    *,
    task_id: UUID,
    step: MacroStep,
    tool_id: str,
    args: dict[str, Any],
    scope: ScopeSpec,
    attempt: int,
    dry_run: bool = False,
    requires_approval: bool = False,
) -> ActionRequest:
    """Create a typed ActionRequest with stable step_id and unique idempotency_key."""
    return ActionRequest(
        task_id=task_id,
        step_id=step.step_id,
        tool_id=tool_id,
        args=args,
        scope=scope,
        risk=step.risk_hint,
        preconditions=step.preconditions,
        expected_postconditions=step.expected_postconditions,
        idempotency_key=f"{task_id.hex[:8]}-{step.step_id.hex[:8]}-a{attempt}",
        dry_run=dry_run,
        requires_approval=requires_approval or (step.risk_hint == RiskLevel.PRIVILEGED),
    )
