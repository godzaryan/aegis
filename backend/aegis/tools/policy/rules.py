"""Deterministic scope, risk resolution, path canonicalization, junction/symlink & tamper guards."""

from __future__ import annotations

import os
import re
from pathlib import Path, PureWindowsPath
from typing import Any
from urllib.parse import urlparse

from aegis.contracts.actions import ActionRequest, BrokerRiskTier
from aegis.contracts.errors import ScopeViolationError
from aegis.tools.policy.registry import ToolRegistration

_SHELL_INJECTION_RE = re.compile(r"(\$\(|`|\|\||&&|;|\r|\n)")
_PATH_ARG_KEYS = ("path", "target_path", "source_path", "dest_path", "repo_root", "dir_path")
_DEFAULT_PROTECTED_NAMES = (".env", ".git/", ".ssh/", "credentials", "tools/policy", "storage/db.py", "aegis.db")
_WINDOWS_SYSTEM_DIRS = (
    r"c:\windows",
    r"c:\program files",
    r"c:\program files (x86)",
    r"c:\programdata\microsoft",
)


def _canonical_path(raw: str) -> Path:
    """Resolve symlinks and Windows directory junctions along the full path."""
    # Check raw traversal components explicitly before filesystem resolution as defense in depth.
    parts = raw.replace("/", "\\").split("\\")
    if ".." in parts:
        raise ScopeViolationError(f"Path traversal token '..' forbidden in {raw!r}.")
    # os.path.realpath with strict=False on Windows resolves existing reparse/junction prefixes!
    resolved_str = os.path.realpath(raw)
    return Path(resolved_str)


def _is_relative_ci(child: Path, parent: Path) -> bool:
    child_parts = [p.lower() for p in PureWindowsPath(str(child)).parts]
    parent_parts = [p.lower() for p in PureWindowsPath(str(parent)).parts]
    return len(child_parts) >= len(parent_parts) and child_parts[: len(parent_parts)] == parent_parts


class PolicyRules:
    """Server-owned R0-R4 risk enforcement, scope containment, and protected-resource guards."""

    def __init__(
        self,
        *,
        protected_roots: list[Path | str] | None = None,
        offline_only: bool = True,
    ) -> None:
        self.protected_roots: list[Path] = [
            _canonical_path(str(p)) for p in (protected_roots or [])
        ]
        self.offline_only = offline_only

    def resolve_risk_tier(self, registration: ToolRegistration) -> BrokerRiskTier:
        """Ignore model-supplied risk_hint/risk and return authoritative registered R0-R4 tier."""
        return registration.risk_tier

    def _assert_not_protected(self, resolved_target: Path, raw_value: str) -> None:
        lowered_str = str(resolved_target).replace("/", "\\").lower()
        for sys_dir in _WINDOWS_SYSTEM_DIRS:
            if lowered_str == sys_dir or lowered_str.startswith(sys_dir + "\\"):
                raise ScopeViolationError(f"Protected OS directory denied: {raw_value!r}")

        for p_root in self.protected_roots:
            if _is_relative_ci(resolved_target, p_root):
                raise ScopeViolationError(f"Protected runtime/policy resource denied: {raw_value!r}")

        norm_posix = str(resolved_target).replace("\\", "/").lower()
        for marker in _DEFAULT_PROTECTED_NAMES:
            if marker in norm_posix or norm_posix.endswith((".db", ".db-wal", ".db-shm")):
                raise ScopeViolationError(f"Protected config/DB artifact denied: {raw_value!r}")

    def _assert_within_scope_paths(self, resolved_target: Path, allowed_paths: list[str], raw_value: str) -> None:
        if not allowed_paths:
            raise ScopeViolationError("Task scope contains no permitted filesystem roots.")
        canonical_roots = [_canonical_path(root) for root in allowed_paths]
        if not any(_is_relative_ci(resolved_target, root) for root in canonical_roots):
            raise ScopeViolationError(
                f"Resolved path {str(resolved_target)!r} is outside confirmed scope {allowed_paths!r}."
            )

    def _validate_scalar(self, key: str, value: Any) -> None:
        if isinstance(value, str) and _SHELL_INJECTION_RE.search(value):
            raise ScopeViolationError(f"Shell metacharacters forbidden in arg {key!r}.")

    def validate_request(self, request: ActionRequest, registration: ToolRegistration) -> BrokerRiskTier:
        """Validate risk tier, capability scope, paths/junctions, apps, domains, and shell safety."""
        tier = self.resolve_risk_tier(registration)
        if tier == BrokerRiskTier.R4:
            raise ScopeViolationError(f"Tool {request.tool_id!r} is R4 forbidden and always denied.")
        if tier == BrokerRiskTier.R3:
            raise ScopeViolationError(f"Tool {request.tool_id!r} is R3 privileged/irreversible and blocked in MVP.")

        if request.scope.capabilities and registration.capability_id not in request.scope.capabilities:
            raise ScopeViolationError(
                f"Capability {registration.capability_id!r} not enabled in task scope."
            )

        for key, val in request.args.items():
            self._validate_scalar(key, val)
            if isinstance(val, list):
                for item in val:
                    self._validate_scalar(key, item)

        for path_key in _PATH_ARG_KEYS:
            if path_key in request.args and isinstance(request.args[path_key], str):
                raw_path = request.args[path_key]
                resolved = _canonical_path(raw_path)
                self._assert_not_protected(resolved, raw_path)
                self._assert_within_scope_paths(resolved, request.scope.paths, raw_path)

        app_val = request.args.get("app") or request.args.get("app_name")
        if isinstance(app_val, str) and request.scope.apps:
            if app_val.lower() not in {a.lower() for a in request.scope.apps}:
                raise ScopeViolationError(f"App {app_val!r} outside confirmed scope apps {request.scope.apps!r}.")

        url_val = request.args.get("url") or request.args.get("domain")
        if isinstance(url_val, str) and url_val:
            parsed = urlparse(url_val if "://" in url_val else f"http://{url_val}")
            host = (parsed.hostname or "").lower()
            if self.offline_only and host not in {"127.0.0.1", "localhost", "::1"}:
                raise ScopeViolationError(f"External network domain {host!r} blocked in offline-only mode.")
            if request.scope.domains and host not in {d.lower() for d in request.scope.domains}:
                raise ScopeViolationError(f"Domain {host!r} outside confirmed scope domains {request.scope.domains!r}.")

        return tier
