"""Deterministic PolicyBroker gate enforcing PDF p. 4 validation, scope, approvals, execution & verify."""

from __future__ import annotations

from typing import Any

from aegis.contracts.actions import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    ApprovalDecision,
    BrokerRiskTier,
    Verdict,
    VerificationResult,
)
from aegis.contracts.errors import AegisError, ErrorCode
from aegis.contracts.ports import AdapterContext
from aegis.storage.store import SQLiteWorkflowStateStore
from aegis.tools.policy.approvals import ApprovalGate
from aegis.tools.policy.redaction import redact_text
from aegis.tools.policy.registry import ToolRegistry
from aegis.tools.policy.rules import PolicyRules


class PolicyBroker:
    """Implements `ToolBrokerProtocol` as the sole authorized execution path to domain adapters."""

    def __init__(
        self,
        *,
        registry: ToolRegistry,
        store: SQLiteWorkflowStateStore,
        rules: PolicyRules | None = None,
    ) -> None:
        self.registry = registry
        self.store = store
        protected = [store.artifacts.root]
        if store.db.db_path is not None:
            protected.append(store.db.db_path.parent)
        self.rules = rules or PolicyRules(protected_roots=protected)
        self.approvals = ApprovalGate(store.approvals)

    async def list_capabilities(self) -> list[dict[str, Any]]:
        return self.registry.list_capabilities()

    async def execute(
        self,
        request: ActionRequest,
        approval: ApprovalDecision | None = None,
    ) -> tuple[ActionResult, VerificationResult | None]:
        """Execute strict validate -> cancel/idempotency -> scope/risk -> approval -> act -> verify -> persist."""
        # 1. Validate registered tool & strict typed args schema.
        try:
            registration = self.registry.get(request.tool_id)
            validated_args = self.registry.validate_args(request.tool_id, request.args)
            clean_request = request.model_copy(update={"args": validated_args})
        except AegisError as exc:
            return ActionResult(status=ActionStatus.BLOCKED, error_code=exc.code, message=redact_text(exc.message)), None

        # 2. Check durable cancellation & duplicate already-verified write idempotency key.
        if await self.store.is_cancelled(clean_request.task_id):
            return (
                ActionResult(
                    status=ActionStatus.CANCELLED,
                    error_code=ErrorCode.CANCELLED,
                    message="Task cancelled prior to tool execution.",
                ),
                None,
            )

        # 3. Server-owned risk tier, scope containment, junction revalidation & shell safety.
        try:
            tier = self.rules.validate_request(clean_request, registration)
        except AegisError as exc:
            return ActionResult(status=ActionStatus.BLOCKED, error_code=exc.code, message=redact_text(exc.message)), None

        if tier != BrokerRiskTier.R0 and not clean_request.dry_run:
            if await self.store.tasks.has_completed_idempotent_step(
                clean_request.task_id, clean_request.idempotency_key
            ):
                return (
                    ActionResult(
                        status=ActionStatus.BLOCKED,
                        error_code=ErrorCode.DENIED,
                        message="Duplicate idempotent mutating action blocked (no blind replay).",
                    ),
                    None,
                )

        # Build least-privilege contexts for read observation vs authorized mutation.
        read_ctx = AdapterContext(
            task_id=clean_request.task_id,
            step_id=clean_request.step_id,
            scope=clean_request.scope,
            dry_run=True,
            is_cancelled=lambda: self.store.is_cancelled(clean_request.task_id),
            save_artifact=self.store.save_artifact,
        )
        act_ctx = AdapterContext(
            task_id=clean_request.task_id,
            step_id=clean_request.step_id,
            scope=clean_request.scope,
            dry_run=clean_request.dry_run,
            is_cancelled=lambda: self.store.is_cancelled(clean_request.task_id),
            save_artifact=self.store.save_artifact,
        )

        # 4. Observe preconditions read-only before approval/execution when requested.
        if tier != BrokerRiskTier.R0 and clean_request.preconditions:
            pre_obs = await registration.adapter.observe(clean_request, read_ctx)
            if pre_obs.status in {ActionStatus.BLOCKED, ActionStatus.FAILED, ActionStatus.CANCELLED}:
                return (
                    ActionResult(
                        status=ActionStatus.BLOCKED if pre_obs.status == ActionStatus.BLOCKED else ActionStatus.FAILED,
                        error_code=pre_obs.error_code or ErrorCode.PRECONDITION_FAILED,
                        message=redact_text(pre_obs.message or "Precondition observation failed."),
                        observation=pre_obs.observation,
                    ),
                    None,
                )

        # 5. Enforce R2 approval binding canonical action_hash, scope, expiry, and nonce.
        await self.store.tasks.ensure_task_exists(task_id=clean_request.task_id, scope=clean_request.scope)
        try:
            await self.approvals.authorize_r2(request=clean_request, tier=tier, approval=approval)
        except AegisError as exc:
            return ActionResult(status=ActionStatus.BLOCKED, error_code=exc.code, message=redact_text(exc.message)), None

        action_hash = clean_request.canonical_action_hash()
        existing_steps = await self.store.tasks.get_task_steps(clean_request.task_id)
        plan_idx = len(existing_steps)
        await self.store.tasks.upsert_step(
            step_id=clean_request.step_id,
            task_id=clean_request.task_id,
            plan_index=plan_idx,
            tool_id=clean_request.tool_id,
            goal=clean_request.tool_id,
            state="EXECUTING",
            retry_count=0,
            request_hash=action_hash,
            idempotency_key=clean_request.idempotency_key,
            inputs=clean_request.args,
            expected_outcomes=[p.model_dump(mode="json") for p in clean_request.expected_postconditions],
        )

        # 6. Execute approved entry point (`observe` for R0 or dry_run, `act` for authorized R1/R2 writes).
        if tier == BrokerRiskTier.R0 or clean_request.dry_run:
            action_res = await registration.adapter.observe(clean_request, read_ctx)
        else:
            # Revalidate scope paths right before invocation (defense in depth against TOCTOU junctions).
            try:
                self.rules.validate_request(clean_request, registration)
            except AegisError as exc:
                return (
                    ActionResult(status=ActionStatus.BLOCKED, error_code=exc.code, message=redact_text(exc.message)),
                    None,
                )
            action_res = await registration.adapter.act(clean_request, act_ctx)

        if action_res.message:
            action_res = action_res.model_copy(update={"message": redact_text(action_res.message)})

        # 7. Independent read-only verification (never trust executor completion flags alone).
        if action_res.status == ActionStatus.CANCELLED:
            verification = VerificationResult(verdict=Verdict.CANNOT_VERIFY, reason="Cancelled during action.")
        elif action_res.status in {ActionStatus.BLOCKED, ActionStatus.FAILED}:
            verification = VerificationResult(
                verdict=Verdict.FAIL,
                reason=action_res.message or f"Action ended with status={action_res.status.value}.",
            )
        else:
            try:
                verification = await registration.adapter.verify(clean_request, action_res, read_ctx)
            except Exception as exc:  # fail closed if verifier errors
                verification = VerificationResult(
                    verdict=Verdict.CANNOT_VERIFY,
                    reason=redact_text(f"Verifier failed to confirm postconditions: {exc}"),
                )

        # 8. Persist immutable execution evidence + step verification state.
        if clean_request.dry_run:
            step_final_state = "DRY_RUN_PREVIEW"
        elif action_res.status == ActionStatus.OK and verification.verdict == Verdict.PASS:
            step_final_state = "VERIFIED"
        else:
            step_final_state = "OBSERVED"
        prior_execs = await self.store.tasks.get_task_executions(clean_request.task_id)
        attempt_no = sum(1 for e in prior_execs if str(e["step_id"]) == str(clean_request.step_id))
        await self.store.tasks.append_execution(
            task_id=clean_request.task_id,
            step_id=clean_request.step_id,
            attempt_number=attempt_no,
            input_hash=action_hash,
            result=action_res.model_dump(mode="json"),
            verification=verification.model_dump(mode="json"),
        )
        await self.store.tasks.upsert_step(
            step_id=clean_request.step_id,
            task_id=clean_request.task_id,
            plan_index=plan_idx,
            tool_id=clean_request.tool_id,
            goal=clean_request.tool_id,
            state=step_final_state,
            retry_count=attempt_no,
            request_hash=action_hash,
            idempotency_key=clean_request.idempotency_key,
            inputs=clean_request.args,
            expected_outcomes=[p.model_dump(mode="json") for p in clean_request.expected_postconditions],
        )

        return action_res, verification
