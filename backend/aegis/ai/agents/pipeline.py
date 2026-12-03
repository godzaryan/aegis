"""Logical routing and prompt selection supporting unified vs. specialist ablation (E4 / H3)."""

from __future__ import annotations

from typing import Literal

from aegis.ai.contracts_bridge import ScopeSpec
from aegis.ai.prompts.registry import PromptMode, PromptSpec, get_prompt


def deterministic_preflight_route(
    user_intent: str,
    confirmed_scope: ScopeSpec,
) -> Literal["windows", "coding", "combined", "ambiguous"]:
    """Fast zero-LLM heuristic pre-routing used to select specialist prompts when mode='specialist'."""
    text = user_intent.strip().lower()
    if len(text) < 4:
        return "ambiguous"
    has_code = bool(
        any(k in text for k in ("pytest", "bug", "test", "repo", "diff", "git", "endpoint", "patch", "function"))
    )
    has_win = bool(
        any(k in text for k in ("folder", "downloads", "file", "csv", "notepad", "browser", "schedule", "window"))
    )
    if has_code and has_win:
        return "combined"
    if has_code:
        return "coding"
    if has_win or confirmed_scope.apps or confirmed_scope.domains:
        return "windows"
    return "ambiguous"


def select_plan_prompt(
    *,
    mode: PromptMode,
    user_intent: str,
    confirmed_scope: ScopeSpec,
) -> PromptSpec:
    """Return pinned system prompt according to unified vs. specialist ablation setting."""
    if mode == "unified":
        return get_prompt("unified", "plan")
    domain = deterministic_preflight_route(user_intent, confirmed_scope)
    if domain == "coding":
        return get_prompt("specialist", "coding")
    if domain == "windows":
        return get_prompt("specialist", "windows")
    return get_prompt("unified", "plan")
