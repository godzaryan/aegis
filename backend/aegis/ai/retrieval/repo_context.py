"""Broker-routed repository context retrieval with commit-hash invalidation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from aegis.ai.contracts_bridge import (
    ActionRequest,
    ActionStatus,
    RiskLevel,
    ScopeSpec,
    ToolBrokerProtocol,
)
from aegis.ai.prompts.security import wrap_untrusted_data


@dataclass
class RepoContextRetriever:
    """Fetches README/tree/symbols strictly via R0 broker tools and caches by commit hash."""

    broker: ToolBrokerProtocol
    _cache: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)

    async def get_context(
        self,
        *,
        task_id: UUID,
        repo_root: str,
        commit_hash: str,
        query: str | None = None,
    ) -> dict[str, Any]:
        """Return redacted, untrusted-wrapped repo metadata invalidated on commit change."""
        cache_key = (repo_root.lower(), commit_hash)
        if cache_key in self._cache:
            return self._cache[cache_key]

        # Evict stale commits for same repo_root automatically
        stale_keys = [k for k in self._cache if k[0] == repo_root.lower() and k[1] != commit_hash]
        for k in stale_keys:
            del self._cache[k]

        safe_commit = (commit_hash or "workingtree")[:12]
        scope = ScopeSpec(paths=[repo_root])
        inspect_req = ActionRequest(
            task_id=task_id,
            tool_id="repo_inspect",
            args={"repo_root": repo_root},
            scope=scope,
            risk=RiskLevel.READ,
            idempotency_key=f"repo-inspect-{safe_commit}",
        )
        res, _ = await self.broker.execute(inspect_req)
        obs = res.observation if res.status == ActionStatus.OK else {}

        readme_raw = str(obs.get("readme", ""))
        safe_readme = wrap_untrusted_data(source=f"{repo_root}:README", content=readme_raw) if readme_raw else ""

        symbols_obs: dict[str, Any] = {}
        if query:
            sym_req = ActionRequest(
                task_id=task_id,
                tool_id="search_symbols",
                args={"repo_root": repo_root, "query": query},
                scope=scope,
                risk=RiskLevel.READ,
                idempotency_key=f"repo-sym-{safe_commit}",
            )
            sym_res, _ = await self.broker.execute(sym_req)
            if sym_res.status == ActionStatus.OK:
                symbols_obs = sym_res.observation

        payload = {
            "repo_root": repo_root,
            "commit_hash": commit_hash,
            "tree": obs.get("tree", []),
            "readme_untrusted": safe_readme,
            "symbols_untrusted": wrap_untrusted_data(
                source=f"{repo_root}:symbols",
                content=str(symbols_obs),
            )
            if symbols_obs
            else "",
        }
        self._cache[cache_key] = payload
        return payload
