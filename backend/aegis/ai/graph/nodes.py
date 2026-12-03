"""Pure prompt-building and ActionRequest materialization helpers for workflow nodes."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from aegis.ai.contracts_bridge import ActionRequest, RiskLevel, ScopeSpec
from aegis.ai.prompts.registry import PromptMode, get_prompt
from aegis.ai.prompts.security import redact_secrets
from aegis.ai.schemas import MacroStep


def build_plan_messages(
    *,
    user_intent: str,
    confirmed_scope: ScopeSpec,
    capabilities: list[dict[str, Any]],
    retrieved_docs: list[dict[str, Any]] | None = None,
    observations: list[dict[str, Any]] | None = None,
    preferences: list[dict[str, Any]] | None = None,
    prompt_mode: PromptMode = "unified",
    domain_hint: str = "plan",
) -> list[dict[str, str]]:
    """Construct compact bounded prompt messages for TurnPlanOutput."""
    spec = get_prompt(prompt_mode, domain_hint if prompt_mode == "specialist" else "plan")
    user_payload = {
        "user_intent": redact_secrets(user_intent),
        "confirmed_scope": confirmed_scope.model_dump(mode="json"),
        "capabilities": capabilities[:20],
        "retrieved_docs": (retrieved_docs or [])[:4],
        "observations": (observations or [])[-4:],
        "preferences": (preferences or [])[:5],
    }
    return [
        {"role": "system", "content": spec.system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def build_bind_step_messages(
    *,
    step: MacroStep,
    confirmed_scope: ScopeSpec,
    observations: list[dict[str, Any]],
    capabilities: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """Construct compact prompt messages for JIT StepBindingOutput."""
    system_prompt = (
        "You are AEGIS Step Binder. Bind concrete tool arguments from latest observations "
        "inside confirmed_scope using ONLY registered capabilities. Output strictly valid JSON "
        "matching StepBindingOutput. If required targets were not observed, set cannot_bind_reason."
    )
    user_payload = {
        "step": step.model_dump(mode="json"),
        "confirmed_scope": confirmed_scope.model_dump(mode="json"),
        "capabilities": (capabilities or [])[:20],
        "recent_observations": observations[-4:],
    }
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def build_repair_messages(
    *,
    step: MacroStep,
    confirmed_scope: ScopeSpec,
    failure_observation: dict[str, Any],
    attempt_number: int,
    capabilities: list[dict[str, Any]] | None = None,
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
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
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
