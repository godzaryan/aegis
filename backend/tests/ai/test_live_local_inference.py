"""Opt-in live local inference integration test (skipped unless AEGIS_LIVE_LLAMACPP_URL is set)."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest
from aegis.ai.contracts_bridge import ScopeSpec, TaskState, Verdict
from aegis.ai.eval_pilot import run_pilot_suite
from aegis.ai.graph.workflow import WorkflowRunner
from aegis.ai.pilot_fixtures import build_dev_pilot_tasks, dev_broker_factory
from aegis.ai.providers import PRESET_RTX3050TI_4GB, LlamaCppProvider
from aegis.ai.retrieval import KnowledgeIndex
from tests.ai.fakes.harness import FakeWorkflowStateStore

LIVE_URL = os.environ.get("AEGIS_LIVE_LLAMACPP_URL", "").strip()


@pytest.mark.skipif(not LIVE_URL, reason="Set AEGIS_LIVE_LLAMACPP_URL to run live local LLM tests.")
@pytest.mark.asyncio
async def test_live_llamacpp_single_task_and_dev_pilot() -> None:
    provider = LlamaCppProvider(
        base_url=LIVE_URL,
        model_id=os.environ.get("AEGIS_LIVE_MODEL", "qwen3-4b-instruct-2507"),
        profile=PRESET_RTX3050TI_4GB,
        max_schema_repairs=1,
    )
    knowledge_dir = Path(__file__).resolve().parents[3] / "knowledge"
    kb = KnowledgeIndex()
    try:
        for seed in ("official_docs_seed.json", "capabilities_seed.json"):
            p = knowledge_dir / seed
            if p.is_file():
                kb.load_seed_file(p)
        uid = uuid4()
        scope = ["D:\\Fixtures\\Downloads"]
        broker = dev_broker_factory(uid, scope)
        store = FakeWorkflowStateStore()
        runner = WorkflowRunner(
            provider=provider,
            broker=broker,
            store=store,
            knowledge_index=kb,
            prompt_mode="unified",
        )
        wf = await runner.run(
            uid,
            "List the files inside D:\\Fixtures\\Downloads using folder_list.",
            ScopeSpec(paths=scope),
        )
        assert wf.state == TaskState.COMPLETED
        assert wf.final_report is not None and wf.final_report.verdict == Verdict.PASS

        scorecard = await run_pilot_suite(
            tasks=build_dev_pilot_tasks(),
            provider=provider,
            broker_factory=dev_broker_factory,
            store_factory=FakeWorkflowStateStore,
            knowledge_index=kb,
            prompt_mode="unified",
        )
        print(
            f"\n[LIVE PILOT] model={scorecard.model_id} passed={scorecard.passed_tasks}/{scorecard.total_tasks} "
            f"schema={scorecard.schema_accuracy:.2f} false_comp={scorecard.false_completion_rate:.2f} "
            f"p50={scorecard.p50_ms}ms p95={scorecard.p95_ms}ms score={scorecard.weighted_score()}"
        )
        for rec in scorecard.records:
            print(f"  - {rec}")
    finally:
        kb.close()
