"""Backend service integration facade consumed by Tanisha's FastAPI routes."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import UUID

from aegis.ai.contracts_bridge import (
    ApprovalDecision,
    ScopeSpec,
    ToolBrokerProtocol,
    WorkflowStateStoreProtocol,
)
from aegis.ai.graph.state import WorkflowState
from aegis.ai.graph.workflow import WorkflowRunner
from aegis.ai.memory.store import MemoryManager
from aegis.ai.prompts.registry import PromptMode
from aegis.ai.providers.base import ModelProvider
from aegis.ai.providers.fake import FakeModelProvider
from aegis.ai.providers.llamacpp import LlamaCppProvider
from aegis.ai.providers.ollama import OllamaProvider
from aegis.ai.providers.pinning import (
    PRESET_I3_8GB_CPU,
    PRESET_RTX3050TI_4GB,
    HardwareProfile,
)
from aegis.ai.retrieval.fts_store import KnowledgeIndex
from aegis.ai.retrieval.repo_context import RepoContextRetriever
from aegis.ai.schemas import TaskBudget


def create_provider(
    backend: str,
    *,
    base_url: str | None = None,
    model_id: str | None = None,
    profile_name: str = "rtx3050ti_4gb",
) -> ModelProvider:
    """Instantiate a loopback-checked local provider matching target hardware tier."""
    profile: HardwareProfile = (
        PRESET_I3_8GB_CPU if profile_name == "i3_8gb_cpu" else PRESET_RTX3050TI_4GB
    )
    normalized = backend.strip().lower()
    if normalized == "fake":
        return FakeModelProvider(model_id=model_id or f"fake-{profile.model_id}")
    if normalized == "llamacpp":
        return LlamaCppProvider(
            base_url=base_url or "http://127.0.0.1:8081",
            model_id=model_id or profile.model_id,
            profile=profile,
        )
    if normalized == "ollama":
        return OllamaProvider(
            base_url=base_url or "http://127.0.0.1:11434",
            model_id=model_id or f"{profile.model_id}-{profile.quantization.lower()}",
            profile=profile,
        )
    raise ValueError(f"Unsupported provider backend {backend!r}; expected fake|llamacpp|ollama.")


class AegisAIService:
    """Single-queue orchestration service binding FastAPI endpoints to WorkflowRunner."""

    def __init__(
        self,
        *,
        provider: ModelProvider,
        broker: ToolBrokerProtocol,
        store: WorkflowStateStoreProtocol,
        knowledge_db_path: str | Path = ":memory:",
        seed_paths: list[Path] | None = None,
        prompt_mode: PromptMode = "unified",
        max_prompt_chars: int = 11000,
    ) -> None:
        self.provider = provider
        self.broker = broker
        self.store = store
        self.knowledge_index = KnowledgeIndex(knowledge_db_path)
        for seed in seed_paths or []:
            if seed.is_file():
                self.knowledge_index.load_seed_file(seed)
        self.memory_manager = MemoryManager()
        self.repo_retriever = RepoContextRetriever(broker=broker)
        self.runner = WorkflowRunner(
            provider=provider,
            broker=broker,
            store=store,
            inference_lock=asyncio.Lock(),
            knowledge_index=self.knowledge_index,
            repo_retriever=self.repo_retriever,
            memory_manager=self.memory_manager,
            prompt_mode=prompt_mode,
            max_prompt_chars=max_prompt_chars,
        )

    async def run(
        self,
        task_id: UUID,
        user_intent: str,
        confirmed_scope: ScopeSpec,
        *,
        budget: TaskBudget | None = None,
    ) -> WorkflowState:
        """WorkflowRunnerProtocol entrypoint for Tanisha's `POST /tasks` background job."""
        return await self.runner.run(task_id, user_intent, confirmed_scope, budget=budget)

    async def resume(self, task_id: UUID, *, approval: ApprovalDecision | None = None) -> WorkflowState:
        """WorkflowRunnerProtocol entrypoint for crash resume or `/tasks/{id}/approve`."""
        return await self.runner.resume(task_id, approval=approval)

    async def cancel(self, task_id: UUID) -> WorkflowState | None:
        """WorkflowRunnerProtocol entrypoint for Tanisha's `POST /tasks/{id}/cancel`."""
        return await self.runner.cancel(task_id)

    async def run_task(
        self,
        *,
        task_id: UUID,
        user_intent: str,
        scope: ScopeSpec,
        budget: TaskBudget | None = None,
    ) -> WorkflowState:
        """Entrypoint for Tanisha's `POST /tasks` background job."""
        return await self.runner.run(task_id, user_intent, scope, budget=budget)

    async def approve_task(self, *, task_id: UUID, approval: ApprovalDecision) -> WorkflowState:
        """Entrypoint for Tanisha's `POST /tasks/{id}/approve`."""
        return await self.runner.resume(task_id, approval=approval)

    async def cancel_task(self, *, task_id: UUID) -> WorkflowState | None:
        """Entrypoint for Tanisha's `POST /tasks/{id}/cancel`."""
        return await self.runner.cancel(task_id)

    def search_knowledge(self, query: str, *, domain: str | None = None, top_k: int = 4) -> list[dict[str, Any]]:
        """Query offline FTS5 capability cards and official documentation."""
        return self.knowledge_index.search(query, domain=domain, top_k=top_k)

    def export_preferences(self) -> list[dict[str, Any]]:
        """Entrypoint for `GET /memory/preferences`."""
        return self.memory_manager.export_preferences()

    def delete_preferences(self, key: str | None = None) -> int:
        """Entrypoint for `DELETE /memory/preferences`."""
        return self.memory_manager.delete_preference(key)

    def close(self) -> None:
        """Release SQLite FTS5 resources cleanly on shutdown."""
        self.knowledge_index.close()
