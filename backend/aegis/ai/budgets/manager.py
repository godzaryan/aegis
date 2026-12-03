"""Task budget enforcement for action counts, tokens, wall time, replans, and retries."""

from __future__ import annotations

from datetime import UTC, datetime

from aegis.ai.schemas import BudgetUsage, TaskBudget


class BudgetExceededError(Exception):
    """Raised when a workflow exceeds a configured safety/resource cap."""


class BudgetManager:
    """Deterministic guard enforcing hard bounds on every task run."""

    def __init__(self, budget: TaskBudget, usage: BudgetUsage) -> None:
        self.budget = budget
        self.usage = usage

    def check_wall_time(self) -> None:
        """Raise BudgetExceededError if elapsed wall time exceeds limit."""
        elapsed = (datetime.now(UTC) - self.usage.started_at).total_seconds()
        if elapsed > self.budget.max_wall_s:
            raise BudgetExceededError(
                f"Wall time budget exceeded ({elapsed:.1f}s > {self.budget.max_wall_s:.1f}s)."
            )

    def check_action_allowance(self) -> None:
        """Raise BudgetExceededError before dispatching another broker action."""
        self.check_wall_time()
        if self.usage.actions_executed >= self.budget.max_actions:
            raise BudgetExceededError(
                f"Action budget exhausted ({self.usage.actions_executed}/{self.budget.max_actions})."
            )

    def record_action(self) -> None:
        """Increment executed action counter after checking allowance."""
        self.check_action_allowance()
        self.usage.actions_executed += 1

    def check_token_allowance(self) -> None:
        """Raise BudgetExceededError if token spend reached cap."""
        total = self.usage.prompt_tokens + self.usage.completion_tokens
        if total >= self.budget.max_tokens:
            raise BudgetExceededError(f"Token budget exhausted ({total}/{self.budget.max_tokens}).")

    def record_tokens(self, prompt_tokens: int, completion_tokens: int) -> None:
        """Record token usage and validate against ceiling."""
        self.usage.prompt_tokens += max(0, prompt_tokens)
        self.usage.completion_tokens += max(0, completion_tokens)
        self.check_token_allowance()

    def can_retry_step(self, step_id: str) -> bool:
        """Return True iff step retries remain strictly below max_retries_per_step (<=2)."""
        return self.usage.retries_by_step.get(step_id, 0) < self.budget.max_retries_per_step

    def record_step_retry(self, step_id: str) -> int:
        """Increment retry count for a step or raise if capped."""
        current = self.usage.retries_by_step.get(step_id, 0)
        if current >= self.budget.max_retries_per_step:
            raise BudgetExceededError(
                f"Step {step_id} exceeded max retries ({self.budget.max_retries_per_step})."
            )
        new_count = current + 1
        self.usage.retries_by_step[step_id] = new_count
        return new_count

    def can_replan(self) -> bool:
        """Return True iff task replans remain within budget."""
        return self.usage.replans_used < self.budget.max_replans

    def record_replan(self) -> int:
        """Increment replan counter or raise if exhausted."""
        if not self.can_replan():
            raise BudgetExceededError(
                f"Replan budget exhausted ({self.usage.replans_used}/{self.budget.max_replans})."
            )
        self.usage.replans_used += 1
        return self.usage.replans_used
