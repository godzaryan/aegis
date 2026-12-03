"""Contract parity tests between OllamaProvider and LlamaCppProvider using mocked loopback HTTP."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
import respx
from aegis.ai.providers import (
    PRESET_I3_8GB_CPU,
    PRESET_RTX3050TI_4GB,
    EndpointSecurityError,
    IntegrityError,
    LlamaCppProvider,
    ModelCancelledError,
    ModelSchemaError,
    OllamaProvider,
    compute_file_sha256,
    verify_pinned_sha256,
)
from aegis.ai.schemas import StepBindingOutput


def _valid_binding_json() -> str:
    return json.dumps(
        {
            "tool_id": "folder_create",
            "args": {"path": "D:\\Fixtures\\Images"},
            "dry_run": False,
            "requires_approval_hint": False,
            "cannot_bind_reason": None,
        }
    )


def _sse_stream(text: str) -> bytes:
    mid = len(text) // 2
    lines = [
        f"data: {json.dumps({'choices': [{'delta': {'content': text[:mid]}, 'finish_reason': None}]})}\n\n",
        f"data: {json.dumps({'choices': [{'delta': {'content': text[mid:]}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 50, 'completion_tokens': 25}})}\n\n",
        "data: [DONE]\n\n",
    ]
    return "".join(lines).encode("utf-8")


def _ndjson_stream(text: str) -> bytes:
    mid = len(text) // 2
    lines = [
        json.dumps({"message": {"content": text[:mid]}, "done": False}) + "\n",
        json.dumps(
            {
                "message": {"content": text[mid:]},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 50,
                "eval_count": 25,
            }
        )
        + "\n",
    ]
    return "".join(lines).encode("utf-8")


@pytest.mark.asyncio
@respx.mock
async def test_llamacpp_and_ollama_satisfy_identical_contract_parity() -> None:
    expected_json = _valid_binding_json()
    respx.post("http://127.0.0.1:8081/v1/chat/completions").mock(
        return_value=httpx.Response(200, content=_sse_stream(expected_json))
    )
    respx.post("http://127.0.0.1:11434/api/chat").mock(
        return_value=httpx.Response(200, content=_ndjson_stream(expected_json))
    )

    messages = [{"role": "user", "content": "Bind folder_create"}]
    llama = LlamaCppProvider(profile=PRESET_RTX3050TI_4GB)
    ollama = OllamaProvider(profile=PRESET_RTX3050TI_4GB)

    r_llama = await llama.generate(messages, StepBindingOutput)
    r_ollama = await ollama.generate(messages, StepBindingOutput)

    assert r_llama.parsed == r_ollama.parsed
    assert r_llama.usage.total_tokens == 75
    assert r_ollama.usage.total_tokens == 75
    assert r_llama.provider == "llamacpp"
    assert r_ollama.provider == "ollama"

    # Verify Ollama payload explicitly sends num_ctx and format (and NO mixed tools key)
    ollama_req_payload = json.loads(respx.calls[1].request.content.decode("utf-8"))
    assert ollama_req_payload["options"]["num_ctx"] == 4096
    assert "format" in ollama_req_payload
    assert "tools" not in ollama_req_payload


@pytest.mark.asyncio
@respx.mock
async def test_bounded_json_repair_recovers_on_second_try_and_fails_on_persistent_bad_json() -> None:
    route = respx.post("http://127.0.0.1:8081/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(200, content=_sse_stream("{broken_json")),
            httpx.Response(200, content=_sse_stream(_valid_binding_json())),
        ]
    )
    llama = LlamaCppProvider(max_schema_repairs=1)
    resp = await llama.generate([{"role": "user", "content": "bind"}], StepBindingOutput)
    assert resp.parsed is not None
    assert resp.parsed["tool_id"] == "folder_create"
    assert route.call_count == 2
    assert resp.usage.total_tokens == 150

    # Persistent failure raises ModelSchemaError after exhausting 1 repair
    respx.post("http://127.0.0.1:11434/api/chat").mock(
        return_value=httpx.Response(200, content=_ndjson_stream("not json at all"))
    )
    ollama = OllamaProvider(max_schema_repairs=1)
    with pytest.raises(ModelSchemaError):
        await ollama.generate([{"role": "user", "content": "bind"}], StepBindingOutput)


@pytest.mark.asyncio
@respx.mock
async def test_streaming_providers_abort_on_cancel_event() -> None:
    cancel_ev = asyncio.Event()
    cancel_ev.set()
    respx.post("http://127.0.0.1:8081/v1/chat/completions").mock(
        return_value=httpx.Response(200, content=_sse_stream(_valid_binding_json()))
    )
    llama = LlamaCppProvider()
    with pytest.raises(ModelCancelledError):
        await llama.generate([{"role": "user", "content": "hi"}], StepBindingOutput, cancel_event=cancel_ev)


def test_providers_reject_non_loopback_and_pin_sha256(tmp_path: Path) -> None:
    with pytest.raises(EndpointSecurityError):
        LlamaCppProvider(base_url="https://api.example.com")
    with pytest.raises(EndpointSecurityError):
        OllamaProvider(base_url="http://10.0.0.5:11434")

    artifact = tmp_path / "model.gguf"
    artifact.write_bytes(b"fake-gguf-weights")
    digest = compute_file_sha256(artifact)
    assert verify_pinned_sha256(artifact, digest) == digest

    with pytest.raises(IntegrityError):
        verify_pinned_sha256(artifact, "0" * 64)

    assert PRESET_I3_8GB_CPU.num_ctx == 2048
    assert PRESET_RTX3050TI_4GB.kv_cache_type == "q8_0"
