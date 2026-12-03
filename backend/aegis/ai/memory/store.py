"""Three-tier bounded memory manager (short-term, project, opt-in preferences)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from aegis.ai.prompts.security import redact_secrets
from pydantic import BaseModel, ConfigDict, Field


class PreferenceEntry(BaseModel):
    """Opt-in user preference entry exposed via Tanisha's GET/DELETE /memory/preferences."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=64)
    value: str = Field(min_length=1, max_length=256)
    version: int = Field(default=1, ge=1)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    opt_in: bool = True


class ProjectMemoryEntry(BaseModel):
    """Confirmed repository metadata invalidated when git commit/worktree changes."""

    model_config = ConfigDict(extra="forbid")

    repo_root: str
    commit_hash: str
    confirmed_test_command: str | None = None
    architecture_summary: str = ""
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class MemoryManager:
    """Manages short-term context trimming, project memory, and opt-in preferences."""

    def __init__(self, *, short_term_max_items: int = 6) -> None:
        self.short_term_max_items = short_term_max_items
        self._project: dict[str, ProjectMemoryEntry] = {}
        self._preferences: dict[str, PreferenceEntry] = {}

    def trim_short_term(self, observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Bound active context observations so prompts never overflow num_ctx=4096."""
        return observations[-self.short_term_max_items :]

    def set_project_memory(self, entry: ProjectMemoryEntry) -> None:
        """Store confirmed repository facts without sensitive secrets."""
        clean = entry.model_copy(
            update={"architecture_summary": redact_secrets(entry.architecture_summary)}
        )
        self._project[entry.repo_root.lower()] = clean

    def get_project_memory(self, repo_root: str, current_commit: str) -> ProjectMemoryEntry | None:
        """Return project memory only if commit_hash matches current worktree."""
        entry = self._project.get(repo_root.lower())
        if entry is None or entry.commit_hash != current_commit:
            self._project.pop(repo_root.lower(), None)
            return None
        return entry

    def set_preference(self, *, key: str, value: str, opt_in: bool) -> PreferenceEntry:
        """Persist preference strictly on explicit opt-in; never store secrets/screenshots."""
        if not opt_in:
            raise ValueError("Long-term preference storage requires explicit opt_in=True.")
        lowered = value.lower()
        if any(marker in lowered for marker in ("data:image", "screenshot", "base64", "password", "api_key")):
            raise ValueError("Refused to store screenshot or credential-like string in preference memory.")
        clean_val = redact_secrets(value)
        prev = self._preferences.get(key)
        entry = PreferenceEntry(
            key=key,
            value=clean_val,
            version=(prev.version + 1) if prev else 1,
            opt_in=True,
        )
        self._preferences[key] = entry
        return entry

    def export_preferences(self) -> list[dict[str, Any]]:
        """Return exportable preference records for user inspection."""
        return [entry.model_dump(mode="json") for entry in self._preferences.values()]

    def delete_preference(self, key: str | None = None) -> int:
        """Delete one preference key or clear all opt-in preferences."""
        if key is None:
            count = len(self._preferences)
            self._preferences.clear()
            return count
        return 1 if self._preferences.pop(key, None) is not None else 0
