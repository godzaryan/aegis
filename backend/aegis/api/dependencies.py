"""FastAPI dependency container binding SQLite storage, PolicyBroker, bounded queue, and workflow runner."""

from __future__ import annotations

import inspect
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, Request

from aegis.api.queue import TaskWorkerQueue
from aegis.api.security import LocalAuthGuard, generate_session_token
from aegis.contracts.ports import WorkflowRunnerProtocol
from aegis.storage.db import DatabaseManager
from aegis.storage.store import SQLiteWorkflowStateStore
from aegis.tools.policy import PolicyBroker, ToolRegistry


def _default_mock_factory(
    store: SQLiteWorkflowStateStore,
    registry: ToolRegistry,
    broker: PolicyBroker,
) -> WorkflowRunnerProtocol:
    repo_root = Path(__file__).resolve().parents[3]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from fixtures.mock.adapters import MockWorkflowRunner, register_mock_tools  # type: ignore[import-not-found]

    register_mock_tools(registry)
    return MockWorkflowRunner(store=store, broker=broker)


@dataclass
class AegisContainer:
    """Application dependency container initialized once per FastAPI lifespan."""

    data_dir: Path
    db: DatabaseManager
    store: SQLiteWorkflowStateStore
    registry: ToolRegistry
    broker: PolicyBroker
    queue: TaskWorkerQueue
    auth: LocalAuthGuard
    _runner_factory: Callable[[SQLiteWorkflowStateStore, ToolRegistry, PolicyBroker], WorkflowRunnerProtocol]
    _runner: WorkflowRunnerProtocol | None = None
    step_delay_s: float = 0.0
    diff_provider: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    _mock_mode: bool = True

    @property
    def runner(self) -> WorkflowRunnerProtocol:
        return self.ensure_runner()

    def ensure_runner(self) -> WorkflowRunnerProtocol:
        if self._runner is None:
            runner = self._runner_factory(self.store, self.registry, self.broker)
            if self._mock_mode and hasattr(runner, "step_delay_s"):
                runner.step_delay_s = self.step_delay_s  # type: ignore[attr-defined]
            self._runner = runner
        return self._runner

    async def close_runner(self) -> None:
        runner = self._runner
        if runner is None:
            return
        self._runner = None
        for attr in ("aclose", "close"):
            fn = getattr(runner, attr, None)
            if callable(fn):
                res = fn()
                if inspect.isawaitable(res):
                    await res
                break

    @classmethod
    def create(
        cls,
        *,
        data_dir: Path | str,
        session_token: str | None = None,
        allowed_origins: list[str] | None = None,
        runner_factory: Callable[
            [SQLiteWorkflowStateStore, ToolRegistry, PolicyBroker], WorkflowRunnerProtocol
        ]
        | None = None,
        register_tools_fn: Callable[[ToolRegistry], Any] | None = None,
        max_pending_jobs: int = 32,
        step_delay_s: float = 0.0,
        lazy_runner: bool = False,
    ) -> AegisContainer:
        root = Path(data_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)
        db = DatabaseManager(root / "aegis.db")
        store = SQLiteWorkflowStateStore(db, root / "artifacts")
        registry = ToolRegistry()
        if register_tools_fn is not None:
            register_tools_fn(registry)
        broker = PolicyBroker(registry=registry, store=store)
        token = session_token or generate_session_token()
        origins = allowed_origins or [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ]
        auth = LocalAuthGuard(token, allowed_origins=origins)
        queue = TaskWorkerQueue(max_pending=max_pending_jobs)

        mock_mode = runner_factory is None
        eff_factory = runner_factory or _default_mock_factory

        container = cls(
            data_dir=root,
            db=db,
            store=store,
            registry=registry,
            broker=broker,
            queue=queue,
            auth=auth,
            _runner_factory=eff_factory,
            _runner=None,
            step_delay_s=step_delay_s,
            _mock_mode=mock_mode,
        )
        if not lazy_runner:
            container.ensure_runner()
        return container


def get_container(request: Request) -> AegisContainer:
    container: AegisContainer = request.app.state.container
    return container


def require_session(
    request: Request,
    container: Annotated[AegisContainer, Depends(get_container)],
) -> str:
    return container.auth.verify_token(
        request,
        x_aegis_token=request.headers.get("x-aegis-token"),
        authorization=request.headers.get("authorization"),
    )


ContainerDep = Annotated[AegisContainer, Depends(get_container)]


@dataclass
class RuntimeConfig:
    """Explicit runtime binding config preventing unreviewed non-loopback binds."""

    host: str = "127.0.0.1"
    port: int = 8000
    allowed_origins: list[str] = field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ]
    )
