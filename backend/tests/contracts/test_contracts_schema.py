"""Schema contract tests verifying determinism, SHA-256 refs, states, events, and bridge compatibility."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from aegis.contracts import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    ApprovalDecision,
    BrokerRiskTier,
    ChangeRecord,
    CreateTaskRequest,
    ErrorCode,
    EventType,
    InvalidRequestError,
    ModelResponse,
    PredicateResult,
    RiskLevel,
    ScopeSpec,
    SSEEvent,
    StatePredicate,
    TaskState,
    TokenUsage,
    Verdict,
    VerificationResult,
    validate_state_transition,
)


def test_canonical_action_hash_matches_deterministic_fields() -> None:
    tid, sid = uuid4(), uuid4()
    req1 = ActionRequest(
        task_id=tid,
        step_id=sid,
        tool_id="folder_create",
        args={"b": 2, "a": 1},
        scope=ScopeSpec(paths=["D:\\Fixtures"]),
        idempotency_key="idem-key-1234",
        dry_run=False,
    )
    req2 = ActionRequest(
        task_id=tid,
        step_id=sid,
        tool_id="folder_create",
        args={"a": 1, "b": 2},
        scope=ScopeSpec(paths=["D:\\Fixtures"]),
        idempotency_key="idem-key-9999",
        risk=RiskLevel.WRITE,
    )
    assert req1.canonical_action_hash() == req2.canonical_action_hash()

    req3 = req1.model_copy(update={"dry_run": True})
    assert req3.canonical_action_hash() != req1.canonical_action_hash()


def test_sha256_artifact_ref_validation_and_normalization() -> None:
    digest = hashlib.sha256(b"artifact-bytes").hexdigest()
    res = ActionResult(
        status=ActionStatus.OK,
        stdout_ref=f"sha256:{digest.upper()}",
        after_ref=digest,
        side_effects=[ChangeRecord(kind="mkdir", target="D:\\Fixtures\\NewDir", reversible=True)],
        reversible=True,
    )
    assert res.stdout_ref == digest
    assert res.after_ref == digest

    with pytest.raises(ValidationError):
        ActionResult(status=ActionStatus.OK, screenshot_ref="C:\\Windows\\system32\\cmd.exe")

    with pytest.raises(ValidationError):
        VerificationResult(verdict=Verdict.PASS, evidence_refs=["not-a-sha256"])


def test_state_machine_and_sse_contract_roundtrip() -> None:
    assert len(TaskState) == 19
    assert len(ErrorCode) == 11
    assert len(EventType) == 8
    assert BrokerRiskTier.R4.value == "R4"

    assert validate_state_transition(TaskState.RECEIVED, TaskState.CLASSIFIED) == TaskState.CLASSIFIED
    assert validate_state_transition(TaskState.POLICY_CHECK, TaskState.AWAITING_APPROVAL) == TaskState.AWAITING_APPROVAL
    with pytest.raises(InvalidRequestError):
        validate_state_transition(TaskState.COMPLETED, TaskState.EXECUTING)

    tid = uuid4()
    ev = SSEEvent(event_id=1, task_id=tid, type=EventType.TASK_STATE, payload={"state": "RECEIVED"})
    reloaded = SSEEvent.model_validate_json(ev.model_dump_json())
    assert reloaded.task_id == tid and reloaded.event_id == 1

    pred = StatePredicate(kind="dir_exists", target="D:\\Fixtures\\Archives", expected=True)
    vr = VerificationResult(
        verdict=Verdict.PASS,
        predicate_results=[PredicateResult(predicate=pred, verdict=Verdict.PASS, actual=True)],
        evidence_refs=[hashlib.sha256(b"ev").hexdigest()],
    )
    assert vr.verdict == Verdict.PASS

    dec = ApprovalDecision(
        action_hash="a" * 64,
        decision="approve_once",
        nonce="nonce-12345678",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    assert dec.decision == "approve_once"

    mr = ModelResponse(parsed={"ok": True}, usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15))
    assert mr.usage.total_tokens == 15

    with pytest.raises(ValidationError):
        CreateTaskRequest(user_intent="List files", unexpected_field=True)  # type: ignore[call-arg]
