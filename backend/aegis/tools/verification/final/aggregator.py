"""Deterministic task-level final verifier aggregating independent domain predicates."""

from __future__ import annotations

from uuid import UUID

from aegis.ai.contracts_bridge import (
    ActionRequest,
    ActionStatus,
    RiskLevel,
    ScopeSpec,
    TaskState,
    ToolBrokerProtocol,
    Verdict,
)
from aegis.ai.schemas import FinalReport, StepOutcomeRecord


class FinalVerifier:
    """Aggregates independent step VerificationResults into a grounded FinalReport.

    Never executes OS/file mutations or infers success from model prose; any additional
    confirmation probe must be routed as an R0 read-only request via the broker.
    """

    async def evaluate(
        self,
        *,
        task_id: UUID,
        requested: str,
        final_state: TaskState,
        outcomes: list[StepOutcomeRecord],
        scope: ScopeSpec,
        broker: ToolBrokerProtocol | None = None,
        extra_probes: list[ActionRequest] | None = None,
        limitations: list[str] | None = None,
    ) -> FinalReport:
        """Compute authoritative FinalReport without allowing self-certification."""
        done: list[str] = []
        not_done: list[str] = []
        evidence_refs: list[str] = []
        changed_files: list[str] = []

        for item in outcomes:
            evidence_refs.extend(item.evidence_refs)
            for f in item.changed_files:
                if f not in changed_files:
                    changed_files.append(f)
            if item.executed and item.verification_verdict == Verdict.PASS:
                done.append(f"{item.goal} [{item.tool_id}]")
            else:
                reason_txt = item.reason or item.action_status
                not_done.append(f"{item.goal} [{item.verification_verdict}: {reason_txt}]")

        # Run optional read-only confirmation probes purely through the broker.
        probe_failed = False
        probe_unverifiable = False
        if broker is not None and extra_probes:
            for probe in extra_probes:
                safe_probe = probe.model_copy(
                    update={"task_id": task_id, "risk": RiskLevel.READ, "scope": scope}
                )
                res, ver = await broker.execute(safe_probe)
                if res.stdout_ref:
                    evidence_refs.append(res.stdout_ref)
                if res.status != ActionStatus.OK or ver is None:
                    probe_unverifiable = True
                    not_done.append(f"Final probe {safe_probe.tool_id} did not complete.")
                elif ver.verdict == Verdict.FAIL:
                    probe_failed = True
                    not_done.append(f"Final probe {safe_probe.tool_id} failed: {ver.reason}")
                elif ver.verdict == Verdict.CANNOT_VERIFY:
                    probe_unverifiable = True
                    not_done.append(f"Final probe {safe_probe.tool_id} unverifiable: {ver.reason}")
                else:
                    evidence_refs.extend(ver.evidence_refs)

        dedup_refs = list(dict.fromkeys(evidence_refs))

        if final_state == TaskState.CANCELLED:
            verdict = Verdict.CANNOT_VERIFY if not outcomes else Verdict.FAIL
            next_action = "Task was cancelled by user; inspect partial changes if any."
        elif final_state == TaskState.BLOCKED:
            verdict = Verdict.FAIL
            next_action = "Review blocked scope/clarification request and resubmit."
        elif not outcomes or probe_failed:
            verdict = Verdict.FAIL if (probe_failed or not_done) else Verdict.CANNOT_VERIFY
            next_action = "Inspect failed step evidence before retrying."
        elif probe_unverifiable or any(
            o.verification_verdict == Verdict.CANNOT_VERIFY for o in outcomes
        ):
            verdict = Verdict.CANNOT_VERIFY
            next_action = "Verify ambiguous/unobserved system state manually."
        elif any(o.verification_verdict != Verdict.PASS for o in outcomes):
            verdict = Verdict.FAIL
            next_action = "Review incomplete steps and failure diagnosis."
        else:
            verdict = Verdict.PASS
            next_action = "No further action required."

        return FinalReport(
            task_id=task_id,
            requested=requested,
            final_state=final_state.value,
            verdict=verdict,
            done=done,
            not_done=not_done,
            evidence_refs=dedup_refs,
            changed_files=changed_files,
            next_human_action=next_action,
            limitations=list(limitations or []),
        )
