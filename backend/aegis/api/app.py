"""FastAPI application factory with lifespan migrations, crash reconciliation, CORS, and offline docs."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from aegis.api.dependencies import AegisContainer
from aegis.api.routes import capabilities, evals, system, tasks, workspaces
from aegis.api.security import validate_bind_host
from aegis.contracts.ports import WorkflowRunnerProtocol
from aegis.storage.store import SQLiteWorkflowStateStore
from aegis.tools.policy import PolicyBroker, ToolRegistry


def create_app(
    *,
    data_dir: Path | str | None = None,
    session_token: str | None = None,
    allowed_origins: list[str] | None = None,
    runner_factory: Callable[[SQLiteWorkflowStateStore, ToolRegistry, PolicyBroker], WorkflowRunnerProtocol]
    | None = None,
    register_tools_fn: Callable[[ToolRegistry], Any] | None = None,
    step_delay_s: float = 0.0,
) -> FastAPI:
    """Create a loopback-hardened FastAPI application configured for local execution."""
    eff_data_dir = Path(
        data_dir
        or os.environ.get("AEGIS_DATA_DIR")
        or Path(__file__).resolve().parents[3] / "local_data" / "aegis"
    )
    eff_origins = allowed_origins or [
        o.strip()
        for o in os.environ.get(
            "AEGIS_ALLOWED_ORIGINS",
            "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:8000,http://localhost:8000",
        ).split(",")
        if o.strip()
    ]
    container = AegisContainer.create(
        data_dir=eff_data_dir,
        session_token=session_token,
        allowed_origins=eff_origins,
        runner_factory=runner_factory,
        register_tools_fn=register_tools_fn,
        step_delay_s=step_delay_s,
        lazy_runner=True,
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        await container.store.initialize()
        await container.store.reconcile_inflight_tasks()
        container.ensure_runner()
        await container.registry.sync_to_catalog(container.store.catalog)
        try:
            yield
        finally:
            await container.queue.drain()
            await container.close_runner()
            await container.db.close()

    fastapi_app = FastAPI(
        title="Project AEGIS Backend API",
        version="0.1.0",
        description="Local-first multi-agent backend, SQLite WAL storage, and deterministic policy broker.",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    fastapi_app.state.container = container

    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=eff_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Last-Event-ID", "X-AEGIS-Consent", "X-AEGIS-Token"],
    )

    fastapi_app.include_router(system.router)
    fastapi_app.include_router(tasks.router)
    fastapi_app.include_router(capabilities.router)
    fastapi_app.include_router(workspaces.router)
    fastapi_app.include_router(evals.router)
    return fastapi_app


def get_default_bind_config() -> tuple[str, int]:
    host = validate_bind_host(os.environ.get("AEGIS_HOST", "127.0.0.1"))
    port = int(os.environ.get("AEGIS_PORT", "8000"))
    return host, port


app = create_app()
