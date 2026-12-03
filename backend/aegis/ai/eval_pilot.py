"""Reproducible model pilot & ablation scoring harness matching Blueprint pp. 11 & 24."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from aegis.ai.contracts_bridge import (
    ModelResponse,
    ScopeSpec,
    TaskState,
    ToolBrokerProtocol,
    Verdict,
    WorkflowStateStoreProtocol,
)
from aegis.ai.graph.workflow import WorkflowRunner
from aegis.ai.prompts.registry import PromptMode
from aegis.ai.providers.base import ModelProvider
from aegis.ai.retrieval.fts_store import KnowledgeIndex
from aegis.ai.schemas import TaskBudget
from pydantic import BaseModel


class _CountingProvider(ModelProvider):
    """Transparently records exact model calls and schema failures for any provider."""

    def __init__(self, inner: ModelProvider) -> None:
        self._inner = inner
        self.provider_name = inner.provider_name
        self.total_calls = 0
        self.valid_calls = 0

    async def generate(
        self,
        messages: list[dict[str, str]],
        response_schema: type[BaseModel],
        budget: TaskBudget | None = None,
        *,
        cancel_event: asyncio.Event | None = None,
        prompt_version: str = "v1",
        temperature: float = 0.1,
        seed: int = 42,
        timeout_s: float | None = None,
    ) -> ModelResponse:
        self.total_calls += 1
        resp = await self._inner.generate(
            messages,
            response_schema,
            budget,
            cancel_event=cancel_event,
            prompt_version=prompt_version,
            temperature=temperature,
            seed=seed,
            timeout_s=timeout_s,
        )
        self.valid_calls += 1
        return resp

    def metadata(self) -> dict[str, Any]:
        return self._inner.metadata()


@dataclass(frozen=True)
class PilotTaskSpec:
    """Single task fixture for local model pilot or ablation runs."""

    task_id_label: str
    user_intent: str
    scope_paths: list[str]
    expected_final_state: TaskState = TaskState.COMPLETED
    expected_verdict: Verdict = Verdict.PASS


@dataclass
class PilotScorecard:
    """Weighted scorecard aligned with Blueprint p. 11 (no fabricated measurements)."""

    model_id: str
    provider: str
    total_tasks: int
    passed_tasks: int
    valid_schema_calls: int
    total_model_calls: int
    false_completions: int
    p50_ms: float
    p95_ms: float
    stability_score: float = 1.0
    license_score: float = 1.0
    records: list[dict[str, Any]] = field(default_factory=list)

    @property
    def success_rate(self) -> float:
        return self.passed_tasks / self.total_tasks if self.total_tasks else 0.0

    @property
    def schema_accuracy(self) -> float:
        return self.valid_schema_calls / self.total_model_calls if self.total_model_calls else 0.0

    @property
    def false_completion_rate(self) -> float:
        return self.false_completions / self.total_tasks if self.total_tasks else 0.0

    def weighted_score(self, *, latency_target_ms: float = 5000.0) -> float:
        """Compute Blueprint p. 11 composite score (0-100 scale)."""
        latency_norm = max(0.0, min(1.0, latency_target_ms / max(self.p95_ms, 1.0)))
        score = (
            0.30 * self.success_rate
            + 0.20 * self.schema_accuracy
            + 0.20 * (1.0 - self.false_completion_rate)
            + 0.15 * latency_norm
            + 0.10 * self.stability_score
            + 0.05 * self.license_score
        )
        return round(score * 100.0, 2)


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, round((pct / 100.0) * (len(sorted_vals) - 1))))
    return sorted_vals[idx]


async def run_pilot_suite(
    *,
    tasks: list[PilotTaskSpec],
    provider: ModelProvider,
    broker_factory: Any,
    store_factory: Any,
    knowledge_index: KnowledgeIndex | None = None,
    prompt_mode: PromptMode = "unified",
    budget: TaskBudget | None = None,
) -> PilotScorecard:
    """Execute a reproducible benchmark suite and emit exact raw counts + P50/P95."""
    counted = _CountingProvider(provider)
    latencies: list[float] = []
    passed = 0
    false_comp = 0
    records: list[dict[str, Any]] = []

    for spec in tasks:
        uid = uuid4()
        broker: ToolBrokerProtocol = broker_factory(uid, spec.scope_paths)
        store: WorkflowStateStoreProtocol = store_factory()
        runner = WorkflowRunner(
            provider=counted,
            broker=broker,
            store=store,
            knowledge_index=knowledge_index,
            prompt_mode=prompt_mode,
        )
        t0 = time.perf_counter()
        wf = await runner.run(
            uid,
            spec.user_intent,
            ScopeSpec(paths=spec.scope_paths),
            budget=budget or TaskBudget(),
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        latencies.append(elapsed_ms)

        verdict = wf.final_report.verdict if wf.final_report else Verdict.CANNOT_VERIFY
        ok = wf.state == spec.expected_final_state and verdict == spec.expected_verdict
        if ok:
            passed += 1
        elif wf.state == TaskState.COMPLETED and (
            verdict != Verdict.PASS or spec.expected_final_state != TaskState.COMPLETED
        ):
            false_comp += 1

        records.append(
            {
                "label": spec.task_id_label,
                "state": wf.state.value,
                "verdict": verdict.value,
                "matched_expectation": ok,
                "elapsed_ms": round(elapsed_ms, 2),
                "tokens": wf.usage.prompt_tokens + wf.usage.completion_tokens,
            }
        )

    lat_sorted = sorted(latencies)
    meta = provider.metadata()
    return PilotScorecard(
        model_id=str(meta.get("model_id", "unknown")),
        provider=str(meta.get("provider", provider.provider_name)),
        total_tasks=len(tasks),
        passed_tasks=passed,
        valid_schema_calls=counted.valid_calls,
        total_model_calls=counted.total_calls,
        false_completions=false_comp,
        p50_ms=round(_percentile(lat_sorted, 50.0), 2),
        p95_ms=round(_percentile(lat_sorted, 95.0), 2),
        records=records,
    )


def save_scorecard_json(scorecard: PilotScorecard, out_path: Path) -> None:
    """Persist benchmark output cleanly without mutating tracked files."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "model_id": scorecard.model_id,
        "provider": scorecard.provider,
        "total_tasks": scorecard.total_tasks,
        "passed_tasks": scorecard.passed_tasks,
        "success_rate": scorecard.success_rate,
        "schema_accuracy": scorecard.schema_accuracy,
        "false_completion_rate": scorecard.false_completion_rate,
        "p50_ms": scorecard.p50_ms,
        "p95_ms": scorecard.p95_ms,
        "weighted_score": scorecard.weighted_score(),
        "records": scorecard.records,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
