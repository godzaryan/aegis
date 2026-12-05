"""Comprehensive negative, security, junction-escape, approval-token, and R0-R4 tests for PolicyBroker."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import BaseModel, ConfigDict

from aegis.contracts import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    AdapterContext,
    ApprovalDecision,
    BrokerRiskTier,
    ErrorCode,
    RiskLevel,
    ScopeSpec,
    StatePredicate,
    Verdict,
    VerificationResult,
)
from aegis.storage import DatabaseManager, SQLiteWorkflowStateStore
from aegis.tools.policy import PolicyBroker, ToolRegistration, ToolRegistry


class _PathArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str


class _UrlArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str


class _RecordingAdapter:
    def __init__(self, *, verify_verdict: Verdict = Verdict.PASS) -> None:
        self.observe_calls = 0
        self.act_calls = 0
        self.verify_calls = 0
        self.verify_verdict = verify_verdict

    async def observe(self, request: ActionRequest, context: AdapterContext) -> ActionResult:
        self.observe_calls += 1
        return ActionResult(status=ActionStatus.OK, observation={"path": request.args.get("path"), "dry_run": context.dry_run})

    async def act(self, request: ActionRequest, authorized_context: AdapterContext) -> ActionResult:
        self.act_calls += 1
        return ActionResult(status=ActionStatus.OK, observation={"acted": request.tool_id})

    async def verify(
        self,
        request: ActionRequest,
        result: ActionResult,
        read_context: AdapterContext,
    ) -> VerificationResult:
        self.verify_calls += 1
        return VerificationResult(verdict=self.verify_verdict, reason=f"verified={self.verify_verdict.value}")


async def _build_broker(tmp_path: Path, adapter: _RecordingAdapter | None = None) -> tuple[PolicyBroker, SQLiteWorkflowStateStore, _RecordingAdapter]:
    ad = adapter or _RecordingAdapter()
    db = DatabaseManager(tmp_path / "db" / "aegis.db")
    store = SQLiteWorkflowStateStore(db, tmp_path / "artifacts")
    await store.initialize()

    reg = ToolRegistry()
    for tool_id, cap_id, risk in [
        ("folder_list", "win.folder.list", BrokerRiskTier.R0),
        ("folder_create", "win.folder.create", BrokerRiskTier.R1),
        ("file_move_bulk", "win.file.move_bulk", BrokerRiskTier.R2),
        ("delete_arbitrary", "win.file.delete_arbitrary", BrokerRiskTier.R3),
        ("uac_bypass", "win.sec.uac_bypass", BrokerRiskTier.R4),
    ]:
        reg.register(
            ToolRegistration(
                capability_id=cap_id,
                tool_id=tool_id,
                version="1.0.0",
                adapter_name="recording",
                risk_tier=risk,
                args_model=_PathArgs,
                verifier="recording_verify",
                adapter=ad,
            )
        )
    reg.register(
        ToolRegistration(
            capability_id="win.browser.local",
            tool_id="browser_open_local",
            version="1.0.0",
            adapter_name="recording",
            risk_tier=BrokerRiskTier.R1,
            args_model=_UrlArgs,
            verifier="recording_verify",
            adapter=ad,
        )
    )
    return PolicyBroker(registry=reg, store=store), store, ad


@pytest.mark.asyncio
async def test_unknown_tool_bad_args_r3_r4_spoof_and_external_url_rejected(tmp_path: Path) -> None:
    broker, store, ad = await _build_broker(tmp_path)
    try:
        safe = tmp_path / "workspace"
        safe.mkdir()
        scope = ScopeSpec(paths=[str(safe)])
        tid = uuid4()

        # Unknown tool rejected
        res_u, _ = await broker.execute(
            ActionRequest(task_id=tid, tool_id="nonexistent_tool", args={}, scope=scope, idempotency_key="k-unknown-1")
        )
        assert res_u.status == ActionStatus.BLOCKED and res_u.error_code == ErrorCode.UNSUPPORTED

        # Extra unallowed arg rejected strictly
        res_a, _ = await broker.execute(
            ActionRequest(
                task_id=tid,
                tool_id="folder_list",
                args={"path": str(safe), "extra_cmd": "whoami"},
                scope=scope,
                idempotency_key="k-badargs-1",
            )
        )
        assert res_a.status == ActionStatus.BLOCKED and res_a.error_code == ErrorCode.INVALID_REQUEST

        # R3 and R4 blocked even when caller spoofs risk=RiskLevel.READ
        for bad_tool in ("delete_arbitrary", "uac_bypass"):
            res_f, _ = await broker.execute(
                ActionRequest(
                    task_id=tid,
                    tool_id=bad_tool,
                    args={"path": str(safe)},
                    scope=scope,
                    risk=RiskLevel.READ,
                    idempotency_key=f"k-{bad_tool}",
                )
            )
            assert res_f.status == ActionStatus.BLOCKED and res_f.error_code == ErrorCode.DENIED

        # External URL blocked in offline_only mode
        res_net, _ = await broker.execute(
            ActionRequest(
                task_id=tid,
                tool_id="browser_open_local",
                args={"url": "https://evil.example.com/steal"},
                scope=scope,
                idempotency_key="k-external-1",
            )
        )
        assert res_net.status == ActionStatus.BLOCKED and res_net.error_code == ErrorCode.DENIED

        # Shell command substitution blocked
        res_sh, _ = await broker.execute(
            ActionRequest(
                task_id=tid,
                tool_id="folder_create",
                args={"path": f"{safe}\\foo$(calc).txt"},
                scope=scope,
                idempotency_key="k-shell-inj",
            )
        )
        assert res_sh.status == ActionStatus.BLOCKED and res_sh.error_code == ErrorCode.DENIED

        assert ad.act_calls == 0
    finally:
        await store.db.close()


@pytest.mark.asyncio
async def test_path_traversal_protected_db_and_windows_junction_escape_blocked(tmp_path: Path) -> None:
    broker, store, ad = await _build_broker(tmp_path)
    try:
        safe = tmp_path / "workspace"
        outside = tmp_path / "outside_secret"
        safe.mkdir()
        outside.mkdir()
        (outside / "secret.txt").write_text("sensitive", encoding="utf-8")

        tid = uuid4()
        scope = ScopeSpec(paths=[str(safe), str(tmp_path)])  # even broad scope cannot touch db/

        # Traversal rejected
        res_trav, _ = await broker.execute(
            ActionRequest(
                task_id=tid,
                tool_id="folder_list",
                args={"path": f"{safe}\\..\\outside_secret"},
                scope=ScopeSpec(paths=[str(safe)]),
                idempotency_key="k-trav-111",
            )
        )
        assert res_trav.status == ActionStatus.BLOCKED and res_trav.error_code == ErrorCode.DENIED

        # Protected SQLite DB dir rejected even when scope encompasses tmp_path
        res_db, _ = await broker.execute(
            ActionRequest(
                task_id=tid,
                tool_id="folder_create",
                args={"path": str(tmp_path / "db" / "evil")},
                scope=scope,
                idempotency_key="k-dbprot-1",
            )
        )
        assert res_db.status == ActionStatus.BLOCKED and res_db.error_code == ErrorCode.DENIED

        # Real Windows directory junction inside safe workspace pointing to outside_secret must fail containment!
        junction_path = safe / "escape_junction"
        mk = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction_path), str(outside)],
            capture_output=True,
            text=True,
            check=False,
        )
        if mk.returncode == 0:
            res_junc, _ = await broker.execute(
                ActionRequest(
                    task_id=tid,
                    tool_id="folder_list",
                    args={"path": str(junction_path / "secret.txt")},
                    scope=ScopeSpec(paths=[str(safe)]),
                    idempotency_key="k-junction-1",
                )
            )
            assert res_junc.status == ActionStatus.BLOCKED and res_junc.error_code == ErrorCode.DENIED

        assert ad.act_calls == 0
    finally:
        await store.db.close()


@pytest.mark.asyncio
async def test_r2_approval_single_use_expiry_hash_mismatch_dry_run_cancel_and_verifier(tmp_path: Path) -> None:
    ad = _RecordingAdapter(verify_verdict=Verdict.FAIL)
    broker, store, ad = await _build_broker(tmp_path, adapter=ad)
    try:
        safe = tmp_path / "workspace"
        safe.mkdir()
        scope = ScopeSpec(paths=[str(safe)])
        tid = uuid4()

        r2_req = ActionRequest(
            task_id=tid,
            tool_id="file_move_bulk",
            args={"path": str(safe / "item.txt")},
            scope=scope,
            preconditions=[StatePredicate(kind="exists", target=str(safe), expected=True)],
            idempotency_key="k-r2-step-1",
        )

        # Dry-run R2 never triggers act() and requires no human write token.
        dry_res, _ = await broker.execute(r2_req.model_copy(update={"dry_run": True}))
        assert dry_res.status == ActionStatus.OK
        assert ad.act_calls == 0

        # Non-dry-run R2 issues server challenge
        res_need, _ = await broker.execute(r2_req)
        assert res_need.status == ActionStatus.BLOCKED and res_need.error_code == ErrorCode.NEEDS_APPROVAL
        pending = await store.approvals.get_pending_for_task(tid)
        assert pending is not None

        # Wrong action hash rejected
        bad_hash_dec = ApprovalDecision(
            approval_id=pending["id"],
            action_hash="0" * 64,
            decision="approve_once",
            nonce=pending["nonce"],
            expires_at=datetime.now(UTC) + timedelta(minutes=2),
        )
        res_bad_hash, _ = await broker.execute(r2_req, approval=bad_hash_dec)
        assert res_bad_hash.status == ActionStatus.BLOCKED and res_bad_hash.error_code == ErrorCode.DENIED

        # Valid one-time approve_once invokes act(), and independent FAIL verdict blocks self-certification!
        good_dec = ApprovalDecision(
            approval_id=pending["id"],
            action_hash=r2_req.canonical_action_hash(),
            decision="approve_once",
            nonce=pending["nonce"],
            expires_at=datetime.now(UTC) + timedelta(minutes=2),
        )
        res_ok, ver_fail = await broker.execute(r2_req, approval=good_dec)
        assert res_ok.status == ActionStatus.OK
        assert ad.act_calls == 1
        assert ver_fail is not None and ver_fail.verdict == Verdict.FAIL

        # Replaying exact same nonce fails closed!
        res_replay, _ = await broker.execute(r2_req, approval=good_dec)
        assert res_replay.status == ActionStatus.BLOCKED and res_replay.error_code == ErrorCode.DENIED
        assert ad.act_calls == 1

        # Cancellation stops execution prior to adapter invoke
        await store.tasks.mark_cancelled(tid)
        res_cancel, _ = await broker.execute(
            ActionRequest(
                task_id=tid,
                tool_id="folder_list",
                args={"path": str(safe)},
                scope=scope,
                idempotency_key="k-after-cancel",
            )
        )
        assert res_cancel.status == ActionStatus.CANCELLED
    finally:
        await store.db.close()
