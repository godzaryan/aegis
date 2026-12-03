"""Verify zero non-loopback network egress attempts across offline AI workflows."""

from __future__ import annotations

import socket
from uuid import uuid4

import pytest
from aegis.ai.contracts_bridge import RiskLevel, ScopeSpec, TaskState
from aegis.ai.graph.workflow import WorkflowRunner
from aegis.ai.providers import EndpointSecurityError, LlamaCppProvider, OllamaProvider
from aegis.ai.providers.fake import FakeModelProvider
from aegis.ai.schemas import MacroStep, TurnPlanOutput
from tests.ai.fakes.harness import FakeBroker, FakeWorkflowStateStore


@pytest.mark.asyncio
async def test_offline_workflow_makes_zero_external_socket_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    external_attempts: list[tuple[str, int]] = []
    orig_create_conn = socket.create_connection

    def guarded_connect(address: tuple[str, int], *args, **kwargs):  # type: ignore[no-untyped-def]
        host = str(address[0])
        if host not in {"127.0.0.1", "localhost", "::1"}:
            external_attempts.append((host, int(address[1])))
            raise AssertionError(f"Blocked external socket connection attempt to {address}")
        return orig_create_conn(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", guarded_connect)

    # Confirm non-loopback provider configs fail before any socket attempt
    for bad in ("https://api.openai.com/v1", "http://8.8.8.8:11434"):
        with pytest.raises(EndpointSecurityError):
            LlamaCppProvider(base_url=bad)
        with pytest.raises(EndpointSecurityError):
            OllamaProvider(base_url=bad)

    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures"])
    provider = FakeModelProvider()
    provider.enqueue(
        TurnPlanOutput(
            intent_kind="windows",
            macro_steps=[
                MacroStep(
                    index=0,
                    goal="List folder",
                    capability_id="win.folder.list",
                    tool_id="folder_list",
                    risk_hint=RiskLevel.READ,
                    requires_live_binding=False,
                    proposed_args={"path": "D:\\Fixtures"},
                )
            ],
        )
    )
    runner = WorkflowRunner(
        provider=provider,
        broker=FakeBroker(task_scopes={task_id: scope.paths}),
        store=FakeWorkflowStateStore(),
    )
    wf = await runner.run(task_id, "List fixtures", scope)
    assert wf.state == TaskState.COMPLETED
    assert external_attempts == []
