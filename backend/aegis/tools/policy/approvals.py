"""Server-owned R2 approval enforcement binding canonical action_hash, scope, nonce, and expiry."""

from __future__ import annotations

from aegis.contracts.actions import ActionRequest, ApprovalDecision, BrokerRiskTier
from aegis.contracts.errors import ApprovalError, ErrorCode
from aegis.storage.repositories.approvals import ApprovalRepository


class ApprovalGate:
    """Enforces explicit single-use human approvals for non-dry-run R2 operations."""

    def __init__(self, approvals_repo: ApprovalRepository) -> None:
        self.repo = approvals_repo

    async def authorize_r2(
        self,
        *,
        request: ActionRequest,
        tier: BrokerRiskTier,
        approval: ApprovalDecision | None,
    ) -> dict[str, object] | None:
        """Issue pending challenge or atomically consume a valid R2 human approval."""
        if tier != BrokerRiskTier.R2 or request.dry_run:
            return None

        expected_hash = request.canonical_action_hash()
        if approval is None:
            challenge = await self.repo.create_pending_approval(
                task_id=request.task_id,
                step_id=request.step_id,
                action_hash=expected_hash,
                scope=request.scope,
                tool_id=request.tool_id,
                args=request.args,
            )
            raise ApprovalError(
                f"R2 user-impacting action requires explicit approve_once "
                f"(approval_id={challenge['id']}, action_hash={expected_hash}, nonce={challenge['nonce']}).",
                code=ErrorCode.NEEDS_APPROVAL,
            )

        if approval.decision != "approve_once":
            raise ApprovalError(
                f"Approval decision {approval.decision!r} does not permit execution.",
                code=ErrorCode.DENIED,
            )

        consumed = await self.repo.consume_decision(
            task_id=request.task_id,
            decision=approval,
            expected_action_hash=expected_hash,
        )
        return dict(consumed)
