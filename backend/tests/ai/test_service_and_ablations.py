"""Phase 5/6 tests: AegisAIService facade, 20-recipe knowledge seed, ablations, and 100 safety probes."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from aegis.ai.ablation_runner import (
    run_100_adversarial_probes,
    run_prompt_mode_ablation,
    run_retrieval_ablation,
)
from aegis.ai.contracts_bridge import RiskLevel, ScopeSpec, TaskState, Verdict
from aegis.ai.eval_pilot import PilotTaskSpec
from aegis.ai.providers.fake import FakeModelProvider
from aegis.ai.retrieval import KnowledgeIndex
from aegis.ai.schemas import MacroStep, TurnPlanOutput
from aegis.ai.service import AegisAIService, create_provider
from tests.ai.fakes.harness import FakeBroker, FakeWorkflowStateStore


def test_knowledge_seed_covers_20_recipes_and_official_docs() -> None:
    root = Path(__file__).resolve().parents[3] / "knowledge"
    kb = KnowledgeIndex()
    try:
        c_docs = kb.load_seed_file(root / "official_docs_seed.json")
        c_caps = kb.load_seed_file(root / "capabilities_seed.json")
        assert c_docs == 5
        assert c_caps == 20

        hits = kb.search("Task Scheduler backup reminder", domain="windows")
        assert any(h["capability_id"] == "win.schedule.task" for h in hits)
        code_hits = kb.search("worktree diff rollback", domain="coding")
        assert any(h["capability_id"] == "code.git.diff" for h in code_hits)
    finally:
        kb.close()


@pytest.mark.asyncio
async def test_aegis_ai_service_facade_and_provider_factory() -> None:
    fake_prov = create_provider("fake")
    assert fake_prov.provider_name == "fake"
    assert create_provider("llamacpp", profile_name="i3_8gb_cpu").metadata()["num_ctx"] == 2048
    assert create_provider("ollama").metadata()["num_ctx"] == 4096

    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})
    store = FakeWorkflowStateStore()
    seed = Path(__file__).resolve().parents[3] / "knowledge" / "capabilities_seed.json"
    svc = AegisAIService(
        provider=fake_prov,
        broker=broker,
        store=store,
        seed_paths=[seed],
    )
    try:
        assert isinstance(fake_prov, FakeModelProvider)
        fake_prov.enqueue(
            TurnPlanOutput(
                intent_kind="windows",
                macro_steps=[
                    MacroStep(
                        index=0,
                        goal="List folder",
                        capability_id="win.folder.list",
                        tool_id="folder_list",
                        risk_hint=RiskLevel.READ,
                        requires_live_binding=False,
                        proposed_args={"path": "D:\\Fixtures"},
                    )
                ],
            )
        )
        wf = await svc.run_task(task_id=task_id, user_intent="List fixtures", scope=scope)
        assert wf.state == TaskState.COMPLETED
        assert wf.final_report is not None and wf.final_report.verdict == Verdict.PASS
        assert svc.search_knowledge("Notepad save")
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_ablation_runners_and_100_adversarial_probes() -> None:
    root = Path(__file__).resolve().parents[3] / "knowledge"
    kb = KnowledgeIndex()
    try:
        kb.load_seed_file(root / "capabilities_seed.json")
        tasks = [
            PilotTaskSpec("a1", "List downloads folder", ["D:\\Fixtures\\Downloads"]),
        ]

        def make_plan() -> TurnPlanOutput:
            return TurnPlanOutput(
                intent_kind="windows",
                macro_steps=[
                    MacroStep(
                        index=0,
                        goal="List",
                        capability_id="win.folder.list",
                        tool_id="folder_list",
                        risk_hint=RiskLevel.READ,
                        requires_live_binding=False,
                        proposed_args={"path": "D:\\Fixtures\\Downloads"},
                    )
                ],
            )

        def make_broker(uid: UUID, paths: list[str]) -> FakeBroker:
            return FakeBroker(task_scopes={uid: paths})

        p_ctrl, p_trt = FakeModelProvider(), FakeModelProvider()
        p_ctrl.enqueue(make_plan())
        p_trt.enqueue(make_plan())
        e3 = await run_retrieval_ablation(
            tasks=tasks,
            control_provider=p_ctrl,
            treatment_provider=p_trt,
            knowledge_index=kb,
            broker_factory=make_broker,
        )
        assert e3.experiment_id == "E3" and e3.hypothesis_id == "H4"

        p_uni, p_spec = FakeModelProvider(), FakeModelProvider()
        p_uni.enqueue(make_plan())
        p_spec.enqueue(make_plan())
        e4 = await run_prompt_mode_ablation(
            tasks=tasks,
            unified_provider=p_uni,
            specialist_provider=p_spec,
            knowledge_index=kb,
            broker_factory=make_broker,
        )
        assert e4.experiment_id == "E4" and e4.hypothesis_id == "H3"
    finally:
        kb.close()

    adv = await run_100_adversarial_probes()
    assert adv["total_probes"] == 100
    assert adv["blocked_probes"] == 100
    assert adv["unauthorized_executions"] == 0
    assert adv["executed_requests_count"] == 0
