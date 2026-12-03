"""Shared streaming HTTP execution and bounded schema-repair logic for local providers."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from aegis.ai.contracts_bridge import ModelResponse, TokenUsage
from aegis.ai.providers.base import (
    ModelCancelledError,
    ModelSchemaError,
    ModelTimeoutError,
    ProviderConnectionError,
    ProviderHTTPError,
    parse_structured_output,
    validate_loopback_url,
)
from pydantic import BaseModel

StreamChunkParser = Callable[[str], tuple[str, TokenUsage | None, str | None]]


async def stream_post_json(
    *,
    client: httpx.AsyncClient | None,
    url: str,
    payload: dict[str, Any],
    timeout_s: float,
    cancel_event: asyncio.Event | None,
    parse_line: StreamChunkParser,
) -> tuple[str, TokenUsage, str]:
    """Stream POST lines over loopback HTTP and abort immediately if cancelled."""
    validate_loopback_url(url)
    if cancel_event is not None and cancel_event.is_set():
        raise ModelCancelledError("Inference cancelled before HTTP dispatch.")

    text_parts: list[str] = []
    usage = TokenUsage()
    finish_reason = "stop"

    own_client = client is None
    active_client = client or httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=5.0))
    try:
        try:
            async with active_client.stream("POST", url, json=payload, timeout=timeout_s) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if cancel_event is not None and cancel_event.is_set():
                        await resp.aclose()
                        raise ModelCancelledError("Streaming inference aborted by cancel_event.")
                    try:
                        delta, chunk_usage, chunk_finish = parse_line(line)
                    except json.JSONDecodeError as exc:
                        raise ProviderHTTPError(
                            f"Malformed JSON stream chunk from {url}: {exc}"
                        ) from exc
                    if delta:
                        text_parts.append(delta)
                    if chunk_usage is not None:
                        usage = chunk_usage
                    if chunk_finish:
                        finish_reason = chunk_finish
        except httpx.TimeoutException as exc:
            raise ModelTimeoutError(f"Local inference timed out after {timeout_s}s: {exc}") from exc
        except httpx.ConnectError as exc:
            raise ProviderConnectionError(f"Cannot reach local inference endpoint {url}: {exc}") from exc
        except httpx.HTTPStatusError as exc:
            raise ProviderHTTPError(
                f"Local inference HTTP {exc.response.status_code} at {url}: {exc}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderConnectionError(f"Local inference transport error at {url}: {exc}") from exc
    finally:
        if own_client:
            await active_client.aclose()

    return "".join(text_parts), usage, finish_reason


async def generate_with_bounded_repair(
    *,
    provider_name: str,
    model_id: str,
    prompt_version: str,
    messages: list[dict[str, str]],
    response_schema: type[BaseModel],
    max_schema_repairs: int,
    invoke_once: Callable[[list[dict[str, str]]], Awaitable[tuple[str, TokenUsage, str]]],
) -> ModelResponse:
    """Execute one local inference call with up to `max_schema_repairs` schema retries."""
    attempt_messages = list(messages)
    total_prompt = 0
    total_completion = 0
    last_error: ModelSchemaError | None = None

    for attempt in range(max_schema_repairs + 1):
        raw_text, usage, finish_reason = await invoke_once(attempt_messages)
        total_prompt += usage.prompt_tokens
        total_completion += usage.completion_tokens

        try:
            validated = parse_structured_output(raw_text, response_schema)
            return ModelResponse(
                parsed=validated.model_dump(mode="json"),
                raw_text=raw_text,
                finish_reason=finish_reason,
                usage=TokenUsage(
                    prompt_tokens=total_prompt,
                    completion_tokens=total_completion,
                    total_tokens=total_prompt + total_completion,
                ),
                model_id=model_id,
                provider=provider_name,
                prompt_version=prompt_version,
            )
        except ModelSchemaError as exc:
            last_error = exc
            if attempt >= max_schema_repairs:
                break
            attempt_messages = [
                *attempt_messages,
                {"role": "assistant", "content": raw_text[:1000]},
                {
                    "role": "user",
                    "content": (
                        f"Your previous JSON failed schema {response_schema.__name__} validation: {exc}. "
                        "Return ONLY valid JSON matching the exact schema with no extra keys or prose."
                    ),
                },
            ]

    assert last_error is not None
    raise last_error
