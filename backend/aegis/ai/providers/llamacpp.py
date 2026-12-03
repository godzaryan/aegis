"""llama.cpp (`llama-server.exe`) loopback OpenAI-compatible provider adapter."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
from aegis.ai.contracts_bridge import ModelResponse, TokenUsage
from aegis.ai.providers.base import ModelProvider, validate_loopback_url
from aegis.ai.providers.http_common import (
    generate_with_bounded_repair,
    stream_post_json,
)
from aegis.ai.providers.pinning import (
    PRESET_RTX3050TI_4GB,
    HardwareProfile,
    verify_pinned_sha256,
)
from aegis.ai.schemas import TaskBudget
from pydantic import BaseModel


def _parse_openai_sse_line(line: str) -> tuple[str, TokenUsage | None, str | None]:
    stripped = line.strip()
    if not stripped or not stripped.startswith("data:"):
        return "", None, None
    data = stripped[5:].strip()
    if data == "[DONE]":
        return "", None, "stop"
    chunk = json.loads(data)
    choices = chunk.get("choices") or []
    delta_txt = ""
    finish_reason = None
    if choices:
        choice = choices[0]
        delta_txt = (choice.get("delta") or {}).get("content") or ""
        finish_reason = choice.get("finish_reason")
    usage_obj = chunk.get("usage")
    usage = None
    if isinstance(usage_obj, dict):
        p = int(usage_obj.get("prompt_tokens", 0))
        c = int(usage_obj.get("completion_tokens", 0))
        usage = TokenUsage(prompt_tokens=p, completion_tokens=c, total_tokens=p + c)
    return delta_txt, usage, finish_reason


class LlamaCppProvider(ModelProvider):
    """Adapter for prebuilt `llama-server.exe` bound strictly to loopback."""

    provider_name = "llamacpp"

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8081",
        model_id: str | None = None,
        profile: HardwareProfile = PRESET_RTX3050TI_4GB,
        max_schema_repairs: int = 1,
        enable_thinking: bool = False,
        client: httpx.AsyncClient | None = None,
        pinned_binary_path: Path | None = None,
        pinned_binary_sha256: str | None = None,
        pinned_model_path: Path | None = None,
        pinned_model_sha256: str | None = None,
    ) -> None:
        self.base_url = validate_loopback_url(base_url)
        self.profile = profile
        self.model_id = model_id or profile.model_id
        self.max_schema_repairs = max_schema_repairs
        self.enable_thinking = enable_thinking
        self._client = client
        self.binary_sha256 = (
            verify_pinned_sha256(pinned_binary_path, pinned_binary_sha256)
            if pinned_binary_path and pinned_binary_sha256
            else pinned_binary_sha256
        )
        self.model_sha256 = (
            verify_pinned_sha256(pinned_model_path, pinned_model_sha256)
            if pinned_model_path and pinned_model_sha256
            else pinned_model_sha256
        )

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
        """Send streaming JSON-schema-constrained chat request to `llama-server`."""
        eff_timeout = timeout_s or (budget.max_wall_s if budget else 60.0)
        endpoint = f"{self.base_url}/v1/chat/completions"
        schema_json = response_schema.model_json_schema()

        async def _invoke(attempt_msgs: list[dict[str, str]]) -> tuple[str, TokenUsage, str]:
            payload: dict[str, Any] = {
                "model": self.model_id,
                "messages": attempt_msgs,
                "stream": True,
                "stream_options": {"include_usage": True},
                "temperature": temperature,
                "seed": seed,
                "max_tokens": self.profile.max_output_tokens,
                "chat_template_kwargs": {"enable_thinking": self.enable_thinking},
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": response_schema.__name__, "schema": schema_json},
                },
            }
            return await stream_post_json(
                client=self._client,
                url=endpoint,
                payload=payload,
                timeout_s=eff_timeout,
                cancel_event=cancel_event,
                parse_line=_parse_openai_sse_line,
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
            "quantization": self.profile.quantization,
            "num_ctx": self.profile.num_ctx,
            "kv_cache_type": self.profile.kv_cache_type,
            "binary_sha256": self.binary_sha256,
            "model_sha256": self.model_sha256,
        }
