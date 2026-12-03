"""Base model provider interface, loopback security enforcement, and schema parsing."""

from __future__ import annotations

import asyncio
import ipaddress
import re
from abc import ABC, abstractmethod
from typing import Any, TypeVar
from urllib.parse import urlparse

from aegis.ai.contracts_bridge import ModelResponse
from aegis.ai.schemas import TaskBudget
from pydantic import BaseModel, ValidationError

TModel = TypeVar("TModel", bound=BaseModel)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class ProviderError(Exception):
    """Base typed exception raised by local model providers."""


class EndpointSecurityError(ProviderError):
    """Raised when a provider URL targets a non-loopback host or invalid scheme."""


class ModelSchemaError(ProviderError):
    """Raised when model output fails strict JSON/Pydantic validation."""


class ModelTimeoutError(ProviderError):
    """Raised when inference exceeds configured timeout."""


class ProviderConnectionError(ProviderError):
    """Raised when local inference server is unreachable on loopback."""


class ProviderHTTPError(ProviderError):
    """Raised when local inference server returns HTTP 4xx/5xx or malformed stream frames."""


class ModelCancelledError(ProviderError):
    """Raised when an in-flight inference call is aborted due to task cancellation."""


def validate_loopback_url(url: str) -> str:
    """Ensure local model endpoints resolve strictly to loopback addresses.

    Prevents silent cloud fallback or data exfiltration via hostname spoofing.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise EndpointSecurityError(f"Unsupported scheme {parsed.scheme!r}; expected http/https.")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise EndpointSecurityError(f"Missing hostname in endpoint URL: {url!r}")
    if host == "localhost":
        return url.rstrip("/")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError as exc:
        raise EndpointSecurityError(
            f"Non-loopback host {host!r} denied; only localhost/127.0.0.1/::1 allowed."
        ) from exc
    if not ip.is_loopback:
        raise EndpointSecurityError(f"Non-loopback IP {host!r} denied; local-only invariant violated.")
    return url.rstrip("/")


def strip_non_json_wrappers(raw_text: str) -> str:
    """Strip Qwen3 `<think>` blocks or markdown code fences before JSON validation."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text).strip()
    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return cleaned


def parse_structured_output(raw_text: str, schema: type[TModel]) -> TModel:
    """Strictly parse raw LLM text against a Pydantic v2 schema."""
    cleaned = strip_non_json_wrappers(raw_text)
    if not cleaned:
        raise ModelSchemaError("Model returned empty output when JSON was required.")
    try:
        return schema.model_validate_json(cleaned)
    except ValidationError as exc:
        raise ModelSchemaError(f"Output failed schema {schema.__name__}: {exc}") from exc


class ModelProvider(ABC):
    """Common async interface shared by `fake.py`, `ollama.py`, and `llamacpp.py`."""

    provider_name: str = "base"

    @abstractmethod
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
        """Generate a schema-validated response without executing any tool."""
        ...

    def metadata(self) -> dict[str, Any]:
        """Return pinned provider/model provenance metadata for audit logs."""
        return {"provider": self.provider_name}
