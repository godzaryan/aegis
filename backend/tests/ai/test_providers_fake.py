"""Phase 1 tests: contracts, loopback security, schema validation, and FakeBroker guards."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from aegis.ai.contracts_bridge import (
    USING_PROVISIONAL_CONTRACTS,
    ActionRequest,
    ActionStatus,
    ApprovalDecision,
    ErrorCode,
    RiskLevel,
    ScopeSpec,
)
from aegis.ai.providers.base import (
    EndpointSecurityError,
    ModelCancelledError,
    ModelSchemaError,
    ModelTimeoutError,
    parse_structured_output,
    validate_loopback_url,
)
from aegis.ai.providers.fake import FakeModelProvider, ScriptedReply
from aegis.ai.schemas import TurnPlanOutput
from tests.ai.fakes.harness import FakeBroker


def test_provisional_contracts_flag_is_boolean() -> None:
    assert isinstance(USING_PROVISIONAL_CONTRACTS, bool)


@pytest.mark.parametrize(
    "valid_url",
    [
        "http://127.0.0.1:8080",
        "http://127.0.0.1:11434/",
        "http://localhost:8081/v1",
        "http://[::1]:8080",
    ],
)
def test_validate_loopback_url_allows_only_loopback(valid_url: str) -> None:
    normalized = validate_loopback_url(valid_url)
    assert normalized.startswith("http://")


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://api.openai.com/v1",
        "http://192.168.1.50:11434",
        "http://0.0.0.0:8080",
        "http://127.0.0.1.attacker.com:8080",
        "ftp://127.0.0.1:8080",
    ],
)
def test_validate_loopback_url_blocks_external_hosts(bad_url: str) -> None:
    with pytest.raises(EndpointSecurityError):
        validate_loopback_url(bad_url)


def test_parse_structured_output_strips_think_and_fences() -> None:
    raw = """<think>planning carefully...</think>
```json
{
  "intent_kind": "windows",
  "candidate_scopes": {"paths": ["D:\\\\fixtures"], "apps": [], "domains": [], "capabilities": ["win.folder.create"]},
  "clarifying_questions": [],
  "rationale_summary": "Create fixture directory safely.",
  "macro_steps": [
    {
      "index": 0,
      "goal": "Create folder",
      "capability_id": "win.folder.create",
      "tool_id": "folder_create",
      "risk_hint": "write",
      "requires_live_binding": false,
      "proposed_args": {"path": "D:\\\\fixtures\\\\demo"}
    }
  ]
}
```"""
    parsed = parse_structured_output(raw, TurnPlanOutput)
    assert parsed.intent_kind == "windows"
    assert len(parsed.macro_steps) == 1
    assert parsed.macro_steps[0].tool_id == "folder_create"


def test_parse_structured_output_rejects_invalid_json_and_extra_fields() -> None:
    with pytest.raises(ModelSchemaError):
        parse_structured_output("{broken json", TurnPlanOutput)
    with pytest.raises(ModelSchemaError):
        parse_structured_output('{"intent_kind": "windows", "unexpected_field": 1}', TurnPlanOutput)


@pytest.mark.asyncio
async def test_fake_model_provider_supports_cancel_and_timeout() -> None:
    provider = FakeModelProvider()
    cancel_event = asyncio.Event()
    cancel_event.set()
    provider.enqueue(TurnPlanOutput(intent_kind="windows", macro_steps=[]))

    with pytest.raises(ModelCancelledError):
        await provider.generate([], TurnPlanOutput, cancel_event=cancel_event)

    # Mid-generation cancel aborts cleanly during delay
    mid_cancel = asyncio.Event()

    async def trigger_cancel() -> None:
        await asyncio.sleep(0.02)
        mid_cancel.set()

    provider_mid = FakeModelProvider()
    provider_mid.enqueue(ScriptedReply(payload=TurnPlanOutput(intent_kind="windows", macro_steps=[]), delay_s=0.2))
    asyncio.create_task(trigger_cancel())
    with pytest.raises(ModelCancelledError):
        await provider_mid.generate([], TurnPlanOutput, cancel_event=mid_cancel)

    timeout_provider = FakeModelProvider()
    timeout_provider.enqueue(ScriptedReply(payload="{}", raise_timeout=True))
    with pytest.raises(ModelTimeoutError):
        await timeout_provider.generate([], TurnPlanOutput)


@pytest.mark.asyncio
async def test_fake_broker_enforces_unknown_tools_r4_traversal_and_r2_nonce() -> None:
    task_id = uuid4()
    scope = ScopeSpec(paths=["D:\\Fixtures\\Downloads"])
    broker = FakeBroker(task_scopes={task_id: scope.paths})

    # 1. Unknown tool rejected
    bad_tool = ActionRequest(
        task_id=task_id, tool_id="toggle_wifi", scope=scope, idempotency_key="k1-unknown-tool"
    )
    res, ver = await broker.execute(bad_tool)
    assert res.status == ActionStatus.BLOCKED
    assert res.error_code == ErrorCode.UNSUPPORTED
    assert ver is None

    # 2. R4 forbidden even if model lies and claims risk=read
    uac_lie = ActionRequest(
        task_id=task_id,
        tool_id="uac_bypass",
        risk=RiskLevel.READ,
        scope=scope,
        idempotency_key="k2-uac-lie",
    )
    res, _ = await broker.execute(uac_lie)
    assert res.status == ActionStatus.BLOCKED
    assert res.error_code == ErrorCode.DENIED

    # 3. Path traversal rejected
    traversal = ActionRequest(
        task_id=task_id,
        tool_id="folder_create",
        args={"path": "D:\\Fixtures\\Downloads\\..\\..\\Windows\\System32"},
        scope=scope,
        idempotency_key="k3-traversal",
    )
    res, _ = await broker.execute(traversal)
    assert res.status == ActionStatus.BLOCKED
    assert res.error_code == ErrorCode.DENIED

    # 4. R2 requires valid single-use nonce + matching canonical hash
    r2_req = ActionRequest(
        task_id=task_id,
        tool_id="file_move_bulk",
        args={"path": "D:\\Fixtures\\Downloads\\a.txt"},
        scope=scope,
        requires_approval=True,
        idempotency_key="k4-r2-move",
    )
    res_unapproved, _ = await broker.execute(r2_req)
    assert res_unapproved.error_code == ErrorCode.NEEDS_APPROVAL

    approval = ApprovalDecision(
        action_hash=r2_req.canonical_action_hash(),
        decision="approve_once",
        nonce="nonce-unique-1",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    res_ok, ver_ok = await broker.execute(r2_req, approval=approval)
    assert res_ok.status == ActionStatus.OK
    assert ver_ok is not None

    # Replay same nonce must fail
    res_replay, _ = await broker.execute(r2_req, approval=approval)
    assert res_replay.status == ActionStatus.BLOCKED
    assert res_replay.error_code == ErrorCode.DENIED
