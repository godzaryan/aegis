"""Trusted tool registration and strict argument schema validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from aegis.contracts.actions import BrokerRiskTier
from aegis.contracts.errors import InvalidRequestError, UnsupportedToolError
from aegis.contracts.ports import DomainAdapterProtocol
from aegis.storage.repositories.catalog import CatalogRepository


@dataclass(frozen=True)
class ToolRegistration:
    """Authoritative domain registration entry (never accepted from model output)."""

    capability_id: str
    tool_id: str
    version: str
    adapter_name: str
    risk_tier: BrokerRiskTier
    args_model: type[BaseModel]
    verifier: str
    adapter: DomainAdapterProtocol
    description: str = ""
    supported_builds: list[str] = field(default_factory=lambda: ["Windows 11"])
    status: Literal["supported", "partial", "unsupported", "manual_only", "unsafe"] = "supported"


class ToolRegistry:
    """In-memory + SQLite-synced registry of approved typed tools and domain adapters."""

    def __init__(self) -> None:
        self._entries: dict[str, ToolRegistration] = {}

    def register(self, entry: ToolRegistration) -> None:
        if entry.args_model.model_config.get("extra") != "forbid":
            raise InvalidRequestError(
                f"Args schema for {entry.tool_id!r} must set ConfigDict(extra='forbid')."
            )
        self._entries[entry.tool_id] = entry

    def get(self, tool_id: str) -> ToolRegistration:
        entry = self._entries.get(tool_id)
        if entry is None or entry.status == "unsupported":
            raise UnsupportedToolError(f"Unknown or unsupported tool_id={tool_id!r}.")
        return entry

    def validate_args(self, tool_id: str, raw_args: dict[str, Any]) -> dict[str, Any]:
        entry = self.get(tool_id)
        try:
            validated = entry.args_model.model_validate(raw_args)
        except ValidationError as exc:
            raise InvalidRequestError(f"Invalid arguments for {tool_id!r}: {exc}") from exc
        return validated.model_dump(mode="python")

    def list_capabilities(self) -> list[dict[str, Any]]:
        return [
            {
                "capability_id": e.capability_id,
                "tool_id": e.tool_id,
                "version": e.version,
                "supported_builds": list(e.supported_builds),
                "adapter": e.adapter_name,
                "risk": e.risk_tier.value,
                "verifier": e.verifier,
                "args_schema": e.args_model.model_json_schema(),
                "status": e.status,
                "description": e.description,
            }
            for e in sorted(self._entries.values(), key=lambda item: item.capability_id)
        ]

    async def sync_to_catalog(self, catalog: CatalogRepository) -> None:
        for cap in self.list_capabilities():
            await catalog.upsert_capability(
                capability_id=cap["capability_id"],
                tool_id=cap["tool_id"],
                version=cap["version"],
                supported_builds=cap["supported_builds"],
                adapter=cap["adapter"],
                risk=cap["risk"],
                verifier=cap["verifier"],
                args_schema=cap["args_schema"],
                status=cap["status"],
                description=cap["description"],
            )
