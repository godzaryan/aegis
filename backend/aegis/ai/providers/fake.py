"""Deterministic fake model provider for GPU-free and offline CI testing."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from aegis.ai.contracts_bridge import ModelResponse, TokenUsage
from aegis.ai.providers.base import (
    ModelCancelledError,
    ModelTimeoutError,
    parse_structured_output,
)
from aegis.ai.schemas import TaskBudget
from pydantic import BaseModel


@dataclass
class ScriptedReply:
    """Single scripted response or fault injected into FakeModelProvider."""

    payload: BaseModel | str | dict[str, Any]
    prompt_tokens: int = 120
    completion_tokens: int = 60
    delay_s: float = 0.0
    raise_timeout: bool = False
    finish_reason: str = "stop"


@dataclass
class FakeModelProvider:
    """Scriptable local model substitute returning deterministic typed outputs."""

    model_id: str = "fake-qwen3-4b"
    provider_name: str = "fake"
    _queue: deque[ScriptedReply] = field(default_factory=deque)
    recorded_calls: list[dict[str, Any]] = field(default_factory=list)

    def enqueue(self, *replies: ScriptedReply | BaseModel | str) -> None:
        """Append deterministic replies or fault scripts to the response queue."""
        for item in replies:
            if isinstance(item, ScriptedReply):
                self._queue.append(item)
            else:
                self._queue.append(ScriptedReply(payload=item))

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
        """Return next scripted reply while honoring cancellation and schema validation."""
        if cancel_event is not None and cancel_event.is_set():
            raise ModelCancelledError("Inference cancelled before start.")

        self.recorded_calls.append(
            {
                "messages": list(messages),
                "schema": response_schema.__name__,
                "prompt_version": prompt_version,
                "temperature": temperature,
                "seed": seed,
            }
        )

        if not self._queue:
            raise RuntimeError(f"FakeModelProvider queue exhausted for schema {response_schema.__name__}")

        reply = self._queue.popleft()
        if reply.delay_s > 0:
            elapsed = 0.0
            while elapsed < reply.delay_s:
                if cancel_event is not None and cancel_event.is_set():
                    raise ModelCancelledError("Inference aborted mid-generation.")
                step = min(0.01, reply.delay_s - elapsed)
                await asyncio.sleep(step)
                elapsed += step

        if cancel_event is not None and cancel_event.is_set():
            raise ModelCancelledError("Inference aborted on completion check.")

        if reply.raise_timeout:
            raise ModelTimeoutError("Scripted fake inference timeout.")

        if isinstance(reply.payload, BaseModel):
            raw_text = reply.payload.model_dump_json()
        elif isinstance(reply.payload, dict):
            import json

            raw_text = json.dumps(reply.payload)
        else:
            raw_text = reply.payload

        validated = parse_structured_output(raw_text, response_schema)
        usage = TokenUsage(
            prompt_tokens=reply.prompt_tokens,
            completion_tokens=reply.completion_tokens,
            total_tokens=reply.prompt_tokens + reply.completion_tokens,
        )
        return ModelResponse(
            parsed=validated.model_dump(mode="json"),
            raw_text=raw_text,
            finish_reason=reply.finish_reason,
            usage=usage,
            model_id=self.model_id,
            provider=self.provider_name,
            prompt_version=prompt_version,
        )

    def metadata(self) -> dict[str, Any]:
        return {"provider": self.provider_name, "model_id": self.model_id}
