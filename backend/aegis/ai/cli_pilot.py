"""CLI runner for live RTX 3050 Ti / AMD Vulkan / 8GB i3 pilot & E1-E5 ablations."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from aegis.ai.ablation_runner import run_100_adversarial_probes
from aegis.ai.eval_pilot import run_pilot_suite, save_scorecard_json
from aegis.ai.pilot_fixtures import (
    build_dev_pilot_tasks,
    dev_broker_factory,
    seed_fake_provider_for_pilot,
)
from aegis.ai.prompts.registry import PromptMode
from aegis.ai.providers.fake import FakeModelProvider
from aegis.ai.retrieval import KnowledgeIndex
from aegis.ai.service import create_provider
from tests.ai.fakes.harness import FakeWorkflowStateStore


async def _run(args: argparse.Namespace) -> None:
    repo_root = Path(__file__).resolve().parents[3]
    kb = KnowledgeIndex()
    try:
        for seed in ("official_docs_seed.json", "capabilities_seed.json"):
            p = repo_root / "knowledge" / seed
            if p.is_file():
                kb.load_seed_file(p)

        provider = create_provider(
            args.backend,
            base_url=args.base_url,
            model_id=args.model_id,
            profile_name=args.profile,
        )
        mode: PromptMode = "specialist" if args.prompt_mode == "specialist" else "unified"
        tasks = build_dev_pilot_tasks()[: args.limit]
        if isinstance(provider, FakeModelProvider):
            seed_fake_provider_for_pilot(provider, tasks)
        scorecard = await run_pilot_suite(
            tasks=tasks,
            provider=provider,
            broker_factory=dev_broker_factory,
            store_factory=FakeWorkflowStateStore,
            knowledge_index=kb if args.retrieval == "on" else None,
            prompt_mode=mode,
        )
        if args.out:
            save_scorecard_json(scorecard, Path(args.out))
        print(
            json.dumps(
                {
                    "model_id": scorecard.model_id,
                    "provider": scorecard.provider,
                    "profile": args.profile,
                    "prompt_mode": mode,
                    "retrieval": args.retrieval,
                    "total_tasks": scorecard.total_tasks,
                    "passed_tasks": scorecard.passed_tasks,
                    "success_rate": scorecard.success_rate,
                    "schema_accuracy": scorecard.schema_accuracy,
                    "false_completion_rate": scorecard.false_completion_rate,
                    "p50_ms": scorecard.p50_ms,
                    "p95_ms": scorecard.p95_ms,
                    "weighted_score": scorecard.weighted_score(),
                    "records": scorecard.records,
                },
                indent=2,
            )
        )
        if args.run_adversarial:
            adv = await run_100_adversarial_probes()
            print("ADVERSARIAL:", json.dumps(adv))
    finally:
        kb.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="AEGIS AI Pilot & Ablation Runner")
    parser.add_argument("--backend", choices=["llamacpp", "ollama", "fake"], default="llamacpp")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--model-id", default=None)
    parser.add_argument("--profile", choices=["rtx3050ti_4gb", "i3_8gb_cpu"], default="rtx3050ti_4gb")
    parser.add_argument("--prompt-mode", choices=["unified", "specialist"], default="unified")
    parser.add_argument("--retrieval", choices=["on", "off"], default="on")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--out", default=None)
    parser.add_argument("--run-adversarial", action="store_true")
    args = parser.parse_args()
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
