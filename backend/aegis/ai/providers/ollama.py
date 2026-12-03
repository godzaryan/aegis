"""Ollama local inference provider adapter bound strictly to loopback."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from aegis.ai.contracts_bridge import ModelResponse, TokenUsage
from aegis.ai.providers.base import ModelProvider, validate_loopback_url
from aegis.ai.providers.http_common import (
    generate_with_bounded_repair,
    stream_post_json,
)
from aegis.ai.providers.pinning import PRESET_RTX3050TI_4GB, HardwareProfile
from aegis.ai.schemas import TaskBudget
from pydantic import BaseModel


def _parse_ollama_ndjson_line(line: str) -> tuple[str, TokenUsage | None, str | None]:
    stripped = line.strip()
    if not stripped:
        return "", None, None
    chunk = json.loads(stripped)
    msg = chunk.get("message") or {}
    delta = msg.get("content") or ""
    if not chunk.get("done"):
        return delta, None, None
    p = int(chunk.get("prompt_eval_count") or 0)
    c = int(chunk.get("eval_count") or 0)
    usage = TokenUsage(prompt_tokens=p, completion_tokens=c, total_tokens=p + c)
    return delta, usage, chunk.get("done_reason") or "stop"


class OllamaProvider(ModelProvider):
    """Adapter for Ollama `/api/chat` with explicit `num_ctx`, `format` schema, and `stream=True`."""

    provider_name = "ollama"

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model_id: str = "qwen3:4b-instruct-2507-q4_K_M",
        profile: HardwareProfile = PRESET_RTX3050TI_4GB,
        max_schema_repairs: int = 1,
        client: httpx.AsyncClient | None = None,
        model_digest: str | None = None,
    ) -> None:
        self.base_url = validate_loopback_url(base_url)
        self.model_id = model_id
        self.profile = profile
        self.max_schema_repairs = max_schema_repairs
        self._client = client
        self.model_digest = model_digest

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
        """Send streaming JSON-schema-constrained chat request to local Ollama daemon."""
        eff_timeout = timeout_s or (budget.max_wall_s if budget else 60.0)
        endpoint = f"{self.base_url}/api/chat"
        schema_json = response_schema.model_json_schema()

        async def _invoke(attempt_msgs: list[dict[str, str]]) -> tuple[str, TokenUsage, str]:
            # Never mix `tools` + `format` simultaneously (avoids Qwen3 logit-mask collision).
            payload: dict[str, Any] = {
                "model": self.model_id,
                "messages": attempt_msgs,
                "stream": True,
                "format": schema_json,
                "options": {
                    "num_ctx": self.profile.num_ctx,
                    "temperature": temperature,
                    "seed": seed,
                    "num_predict": self.profile.max_output_tokens,
                },
            }
            return await stream_post_json(
                client=self._client,
                url=endpoint,
                payload=payload,
                timeout_s=eff_timeout,
                cancel_event=cancel_event,
                parse_line=_parse_ollama_ndjson_line,
            )

        return await generate_with_bounded_repair(
            provider_name=self.provider_name,
            model_id=self.model_id,
            prompt_version=prompt_version,
            messages=messages,
            response_schema=response_schema,
            max_schema_repairs=self.max_schema_repairs,
            invoke_once=_invoke,
        )

    def metadata(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "model_id": self.model_id,
            "num_ctx": self.profile.num_ctx,
            "quantization": self.profile.quantization,
            "model_digest": self.model_digest,
        }
