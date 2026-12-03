"""Production Custom Async FSM orchestrator (`run`, `resume`, `cancel`)."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from aegis.ai.agents.pipeline import deterministic_preflight_route
from aegis.ai.budgets.manager import BudgetExceededError, BudgetManager
from aegis.ai.contracts_bridge import (
    ActionRequest,
    ActionStatus,
    ApprovalDecision,
    ErrorCode,
    EventType,
    ScopeSpec,
    SSEEvent,
    TaskState,
    ToolBrokerProtocol,
    Verdict,
    WorkflowStateStoreProtocol,
)
from aegis.ai.graph.edges import is_recoverable_failure, validate_transition
from aegis.ai.graph.nodes import (
    build_bind_step_messages,
    build_plan_messages,
    build_repair_messages,
    materialize_action_request,
)
from aegis.ai.graph.state import WorkflowState
from aegis.ai.memory.store import MemoryManager
from aegis.ai.prompts.registry import PromptMode
from aegis.ai.providers.base import ModelCancelledError, ModelProvider, ProviderError
from aegis.ai.retrieval.fts_store import KnowledgeIndex
from aegis.ai.retrieval.repo_context import RepoContextRetriever
from aegis.ai.schemas import (
    MacroStep,
    RepairDecisionOutput,
    StepBindingOutput,
    StepOutcomeRecord,
    TaskBudget,
    TurnPlanOutput,
)
from aegis.tools.verification.final.aggregator import FinalVerifier


class WorkflowRunner:
    """Policy-governed, rolling-horizon Async FSM with single-worker inference queue."""

    def __init__(
        self,
        *,
        provider: ModelProvider,
        broker: ToolBrokerProtocol,
        store: WorkflowStateStoreProtocol,
        final_verifier: FinalVerifier | None = None,
        inference_lock: asyncio.Lock | None = None,
        knowledge_index: KnowledgeIndex | None = None,
        repo_retriever: RepoContextRetriever | None = None,
        memory_manager: MemoryManager | None = None,
        prompt_mode: PromptMode = "unified",
        max_prompt_chars: int = 11000,
    ) -> None:
        self.provider = provider
        self.broker = broker
        self.store = store
        self.final_verifier = final_verifier or FinalVerifier()
        # Shared single inference queue prevents VRAM/RAM thrashing across concurrent tasks.
        self.inference_lock = inference_lock or asyncio.Lock()
        self.knowledge_index = knowledge_index
        self.repo_retriever = repo_retriever
        self.memory_manager = memory_manager or MemoryManager()
        self.prompt_mode: PromptMode = prompt_mode
        self.max_prompt_chars = max_prompt_chars
        self._cancel_events: dict[UUID, asyncio.Event] = {}

    def _cancel_event_for(self, task_id: UUID) -> asyncio.Event:
        return self._cancel_events.setdefault(task_id, asyncio.Event())

    async def _is_cancelled(self, wf: WorkflowState) -> bool:
        if wf.cancelled or self._cancel_event_for(wf.task_id).is_set():
            return True
        if await self.store.is_cancelled(wf.task_id):
            wf.cancelled = True
            self._cancel_event_for(wf.task_id).set()
            return True
        return False

    async def _emit(
        self,
        wf: WorkflowState,
        event_type: EventType,
        payload: dict[str, Any],
        step_id: UUID | None = None,
    ) -> None:
        wf.event_counter += 1
        await self.store.append_event(
            SSEEvent(
                event_id=wf.event_counter,
                task_id=wf.task_id,
                step_id=step_id,
                type=event_type,
                payload=payload,
            )
        )

    async def _transition(
        self,
        wf: WorkflowState,
        target: TaskState,
        detail: dict[str, Any] | None = None,
    ) -> None:
        wf.state = validate_transition(wf.state, target)
        await self.store.save_checkpoint(wf.task_id, wf.model_dump(mode="json"))
        await self._emit(wf, EventType.TASK_STATE, {"state": wf.state.value, **(detail or {})})

    async def _call_model(
        self,
        wf: WorkflowState,
        budgets: BudgetManager,
        messages: list[dict[str, str]],
        schema: type,
        prompt_version: str = "v1",
    ) -> Any:
        budgets.check_wall_time()
        budgets.check_token_allowance()
        cancel_ev = self._cancel_event_for(wf.task_id)
        async with self.inference_lock:
            if await self._is_cancelled(wf):
                raise ModelCancelledError("Cancelled while waiting for inference lock.")
            resp = await self.provider.generate(
                messages,
                schema,
                wf.budget,
                cancel_event=cancel_ev,
                prompt_version=prompt_version,
            )
        budgets.record_tokens(resp.usage.prompt_tokens, resp.usage.completion_tokens)
        return schema.model_validate(resp.parsed)

    async def _finalize(self, wf: WorkflowState, terminal: TaskState) -> WorkflowState:
        if wf.state != terminal:
            await self._transition(wf, terminal)
        wf.final_report = await self.final_verifier.evaluate(
            task_id=wf.task_id,
            requested=wf.user_intent,
            final_state=wf.state,
            outcomes=wf.step_outcomes,
            scope=wf.confirmed_scope,
            broker=None if wf.cancelled else self.broker,
        )
        await self.store.save_checkpoint(wf.task_id, wf.model_dump(mode="json"))
        return wf

    async def run(
        self,
        task_id: UUID,
        user_intent: str,
        confirmed_scope: ScopeSpec,
        *,
        budget: TaskBudget | None = None,
        retrieved_docs: list[dict[str, Any]] | None = None,
    ) -> WorkflowState:
        """Start a new task from RECEIVED through planning, execution, and verification."""
        wf = WorkflowState(
            task_id=task_id,
            user_intent=user_intent,
            confirmed_scope=confirmed_scope,
            budget=budget or TaskBudget(),
        )
        await self.store.save_checkpoint(task_id, wf.model_dump(mode="json"))
        return await self._plan_and_execute(wf, retrieved_docs=retrieved_docs)

    async def cancel(self, task_id: UUID) -> WorkflowState | None:
        """Idempotently mark a task cancelled and abort any waiting/streaming work."""
        self._cancel_event_for(task_id).set()
        raw = await self.store.load_checkpoint(task_id)
        if raw is None:
            return None
        wf = WorkflowState.model_validate(raw)
        if wf.state in {TaskState.COMPLETED, TaskState.FAILED, TaskState.PARTIAL, TaskState.CANCELLED}:
            return wf
        wf.cancelled = True
        await self._transition(wf, TaskState.CANCELLED, {"reason": "user_cancelled"})
        return await self._finalize(wf, TaskState.CANCELLED)

    async def resume(
        self,
        task_id: UUID,
        approval: ApprovalDecision | None = None,
        *,
        retrieved_docs: list[dict[str, Any]] | None = None,
    ) -> WorkflowState:
        """Resume from persisted checkpoint (approval, scope edit, or crash recovery)."""
        raw = await self.store.load_checkpoint(task_id)
        if raw is None:
            raise ValueError(f"No checkpoint found for task_id={task_id}")
        wf = WorkflowState.model_validate(raw)

        if await self._is_cancelled(wf):
            return await self._finalize(wf, TaskState.CANCELLED)

        # Crash-recovery guard: never blindly replay an uncertain in-flight write!
        if wf.state == TaskState.EXECUTING and wf.uncertain_inflight_step_id is not None:
            req = wf.pending_request
            wf.uncertain_inflight_step_id = None
            wf.pending_request = None
            wf.pending_approval_hash = None
            wf.errors.append("Recovered after crash during in-flight EXECUTING state.")
            if req is not None:
                wf.step_outcomes.append(
                    StepOutcomeRecord(
                        step_id=req.step_id,
                        goal="Uncertain interrupted action",
                        tool_id=req.tool_id,
                        executed=False,
                        action_status=ActionStatus.PARTIAL.value,
                        verification_verdict=Verdict.CANNOT_VERIFY,
                        reason="Process interrupted mid-execution; refused automatic write replay.",
                    )
                )
            return await self._finalize(wf, TaskState.PARTIAL)

        if wf.state == TaskState.AWAITING_APPROVAL:
            if approval is None:
                return wf
            if approval.decision == "reject":
                wf.pending_request = None
                wf.pending_approval_hash = None
                wf.errors.append("User rejected R2 action approval.")
                return await self._finalize(wf, TaskState.BLOCKED)
            if approval.decision == "modify_scope":
                if approval.modified_scope is None:
                    wf.errors.append("modify_scope missing modified_scope payload.")
                    return await self._finalize(wf, TaskState.FAILED)
                wf.confirmed_scope = approval.modified_scope
                wf.pending_request = None
                wf.pending_approval_hash = None
                budgets = BudgetManager(wf.budget, wf.usage)
                try:
                    budgets.record_replan()
                except BudgetExceededError as exc:
                    wf.errors.append(str(exc))
                    return await self._finalize(wf, TaskState.FAILED)
                await self._transition(wf, TaskState.SCOPED, {"scope_modified": True})
                return await self._plan_from_scoped(wf, retrieved_docs=retrieved_docs)

            # approve_once: validate canonical hash match before transition to READY -> EXECUTING
            if wf.pending_request is None or approval.action_hash != wf.pending_approval_hash:
                wf.errors.append("Stale approval: action_hash mismatch.")
                wf.pending_request = None
                wf.pending_approval_hash = None
                return await self._finalize(wf, TaskState.BLOCKED)

            await self._transition(wf, TaskState.READY)
            return await self._advance_loop(wf, active_approval=approval)

        if wf.state in {TaskState.COMPLETED, TaskState.FAILED, TaskState.PARTIAL, TaskState.CANCELLED, TaskState.BLOCKED}:
            return wf

        # Recover cleanly if crash happened after step completion or observation
        if wf.state == TaskState.VERIFIED:
            wf.current_step_index += 1
            if wf.current_step_index < len(wf.macro_steps):
                await self._transition(wf, TaskState.NEXT_STEP)
            else:
                return await self._finalize(wf, TaskState.COMPLETED)
        elif wf.state == TaskState.OBSERVED:
            await self._transition(wf, TaskState.POLICY_CHECK)
        elif wf.state == TaskState.SCOPED:
            return await self._plan_from_scoped(wf, retrieved_docs=retrieved_docs)

        return await self._advance_loop(wf)

    async def _plan_and_execute(
        self,
        wf: WorkflowState,
        *,
        retrieved_docs: list[dict[str, Any]] | None = None,
    ) -> WorkflowState:
        if await self._is_cancelled(wf):
            return await self._finalize(wf, TaskState.CANCELLED)

        await self._transition(wf, TaskState.CLASSIFIED)
        await self._transition(wf, TaskState.SCOPED)
        return await self._plan_from_scoped(wf, retrieved_docs=retrieved_docs)

    async def _plan_from_scoped(
        self,
        wf: WorkflowState,
        *,
        retrieved_docs: list[dict[str, Any]] | None = None,
    ) -> WorkflowState:
        budgets = BudgetManager(wf.budget, wf.usage)
        capabilities = await self.broker.list_capabilities()
        allowed_tool_ids = {c["tool_id"] for c in capabilities if "tool_id" in c}
        domain_hint = deterministic_preflight_route(wf.user_intent, wf.confirmed_scope)
        if retrieved_docs is None and self.knowledge_index is not None:
            search_domain = domain_hint if domain_hint in {"windows", "coding"} else None
            retrieved_docs = self.knowledge_index.search(wf.user_intent, domain=search_domain, top_k=3)

        repo_context: dict[str, Any] | None = None
        if (
            self.repo_retriever is not None
            and domain_hint in {"coding", "combined"}
            and wf.confirmed_scope.paths
        ):
            repo_context = await self.repo_retriever.get_context(
                task_id=wf.task_id,
                repo_root=wf.confirmed_scope.paths[0],
                commit_hash="workingtree",
                query=wf.user_intent,
            )

        plan_msgs, prompt_ver = build_plan_messages(
            user_intent=wf.user_intent,
            confirmed_scope=wf.confirmed_scope,
            capabilities=capabilities,
            retrieved_docs=retrieved_docs,
            observations=self.memory_manager.trim_short_term(wf.observations),
            preferences=self.memory_manager.export_preferences(),
            repo_context=repo_context,
            prompt_mode=self.prompt_mode,
            domain_hint=domain_hint,
            max_prompt_chars=self.max_prompt_chars,
        )

        try:
            plan: TurnPlanOutput = await self._call_model(
                wf,
                budgets,
                plan_msgs,
                TurnPlanOutput,
                prompt_version=prompt_ver,
            )
        except ModelCancelledError:
            return await self._finalize(wf, TaskState.CANCELLED)
        except (ProviderError, BudgetExceededError) as exc:
            wf.errors.append(str(exc))
            await self._emit(wf, EventType.TASK_ERROR, {"code": ErrorCode.MODEL_ERROR.value, "msg": str(exc)})
            return await self._finalize(wf, TaskState.FAILED)

        wf.intent_kind = plan.intent_kind
        if plan.intent_kind == "ambiguous":
            wf.clarifying_questions = list(plan.clarifying_questions)
            wf.errors.append("Ambiguous intent; clarification required before acting.")
            return await self._finalize(wf, TaskState.BLOCKED)
        if plan.intent_kind == "unsupported":
            wf.errors.append(plan.unsupported_reason or "Task unsupported by registered capabilities.")
            return await self._finalize(wf, TaskState.BLOCKED)
        if not plan.macro_steps:
            wf.clarifying_questions = list(plan.clarifying_questions)
            wf.errors.append(
                plan.unsupported_reason
                or "Planner produced zero executable steps; refusing silent completion."
            )
            return await self._finalize(wf, TaskState.BLOCKED)

        # Reject invented / unregistered tools before planning succeeds.
        for step in plan.macro_steps:
            if allowed_tool_ids and step.tool_id not in allowed_tool_ids:
                wf.errors.append(f"Planner proposed unknown tool_id={step.tool_id!r}.")
                await self._emit(
                    wf,
                    EventType.TASK_ERROR,
                    {"code": ErrorCode.UNSUPPORTED.value, "tool_id": step.tool_id},
                )
                return await self._finalize(wf, TaskState.BLOCKED)

        wf.macro_steps = plan.macro_steps
        wf.current_step_index = 0
        await self._transition(wf, TaskState.PLANNED)
        await self._emit(
            wf,
            EventType.PLAN_READY,
            {"step_count": len(wf.macro_steps), "intent_kind": wf.intent_kind},
        )
        return await self._advance_loop(wf)

    async def _advance_loop(
        self,
        wf: WorkflowState,
        *,
        active_approval: ApprovalDecision | None = None,
    ) -> WorkflowState:
        budgets = BudgetManager(wf.budget, wf.usage)
        capabilities = await self.broker.list_capabilities()
        allowed_tool_ids = {c["tool_id"] for c in capabilities if "tool_id" in c}

        while wf.current_step_index < len(wf.macro_steps):
            if await self._is_cancelled(wf):
                return await self._finalize(wf, TaskState.CANCELLED)

            step = wf.macro_steps[wf.current_step_index]

            # Verify all declared DAG dependencies passed before advancing to this step.
            passed_ids = {
                o.step_id for o in wf.step_outcomes if o.verification_verdict == Verdict.PASS
            }
            unmet_deps = [dep for dep in step.depends_on if dep not in passed_ids]
            if unmet_deps:
                wf.errors.append(f"Step {step.step_id} blocked by unmet dependencies: {unmet_deps}")
                return await self._finalize(wf, TaskState.BLOCKED)

            # Build or reuse pending_request (for READY/POLICY_CHECK after approval or resume)
            if wf.state == TaskState.READY and wf.pending_request is not None:
                req = wf.pending_request
            else:
                if wf.state != TaskState.POLICY_CHECK:
                    await self._transition(wf, TaskState.POLICY_CHECK, {"step_id": str(step.step_id)})
                try:
                    budgets.check_action_allowance()
                    req, err = await self._bind_step_request(
                        wf, budgets, step, allowed_tool_ids, capabilities
                    )
                except ModelCancelledError:
                    return await self._finalize(wf, TaskState.CANCELLED)
                except (ProviderError, BudgetExceededError) as exc:
                    wf.errors.append(str(exc))
                    terminal = TaskState.PARTIAL if wf.step_outcomes else TaskState.FAILED
                    return await self._finalize(wf, terminal)

                if req is None:
                    wf.errors.append(err or "Failed to bind step request.")
                    return await self._finalize(wf, TaskState.BLOCKED)

                # Pause cleanly for R2 approval or dry_run preview
                if req.requires_approval and not req.dry_run and active_approval is None:
                    wf.pending_request = req
                    wf.pending_approval_hash = req.canonical_action_hash()
                    await self._transition(wf, TaskState.AWAITING_APPROVAL)
                    await self._emit(
                        wf,
                        EventType.APPROVAL_REQUIRED,
                        {
                            "step_id": str(req.step_id),
                            "tool_id": req.tool_id,
                            "action_hash": wf.pending_approval_hash,
                            "args": req.args,
                        },
                        step_id=req.step_id,
                    )
                    return wf

                await self._transition(wf, TaskState.READY)

            if await self._is_cancelled(wf):
                return await self._finalize(wf, TaskState.CANCELLED)

            try:
                budgets.record_action()
            except BudgetExceededError as exc:
                wf.errors.append(str(exc))
                return await self._finalize(wf, TaskState.PARTIAL if wf.step_outcomes else TaskState.FAILED)

            # Checkpoint uncertain_inflight_step_id BEFORE calling broker (crash safety)
            wf.pending_request = req
            wf.uncertain_inflight_step_id = req.step_id
            await self._transition(wf, TaskState.EXECUTING, {"step_id": str(req.step_id)})
            await self._emit(
                wf,
                EventType.STEP_STARTED,
                {"tool_id": req.tool_id, "dry_run": req.dry_run},
                step_id=req.step_id,
            )

            approval_to_use = active_approval
            active_approval = None
            result, verification = await self.broker.execute(req, approval=approval_to_use)
            wf.uncertain_inflight_step_id = None
            wf.pending_request = None
            wf.pending_approval_hash = None

            wf.observations.append(
                {
                    "step_id": str(req.step_id),
                    "tool_id": req.tool_id,
                    "status": result.status.value,
                    "observation": result.observation,
                    "error_code": result.error_code.value if result.error_code else None,
                    "verdict": verification.verdict.value if verification else None,
                }
            )
            if result.stdout_ref:
                wf.evidence_refs.append(result.stdout_ref)
            if verification:
                wf.evidence_refs.extend(verification.evidence_refs)

            await self._transition(wf, TaskState.OBSERVED)
            await self._emit(
                wf,
                EventType.STEP_RESULT,
                {"status": result.status.value, "error_code": result.error_code.value if result.error_code else None},
                step_id=req.step_id,
            )
            if verification is not None:
                await self._emit(
                    wf,
                    EventType.VERIFICATION_RESULT,
                    {"verdict": verification.verdict.value, "reason": verification.reason},
                    step_id=req.step_id,
                )

            # If broker asked for approval on an action that wasn't flagged upfront, transition cleanly.
            if result.error_code == ErrorCode.NEEDS_APPROVAL:
                wf.pending_request = req
                wf.pending_approval_hash = req.canonical_action_hash()
                await self._transition(wf, TaskState.POLICY_CHECK)
                await self._transition(wf, TaskState.AWAITING_APPROVAL)
                await self._emit(
                    wf,
                    EventType.APPROVAL_REQUIRED,
                    {"step_id": str(req.step_id), "tool_id": req.tool_id, "action_hash": wf.pending_approval_hash},
                    step_id=req.step_id,
                )
                return wf

            if result.status == ActionStatus.OK and verification is not None and verification.verdict == Verdict.PASS:
                changed = [c.target for c in result.side_effects]
                refs = ([result.stdout_ref] if result.stdout_ref else []) + list(verification.evidence_refs)
                wf.step_outcomes.append(
                    StepOutcomeRecord(
                        step_id=req.step_id,
                        goal=step.goal,
                        tool_id=req.tool_id,
                        executed=True,
                        action_status=result.status.value,
                        verification_verdict=verification.verdict,
                        evidence_refs=refs,
                        changed_files=changed,
                        reason=verification.reason,
                    )
                )
                await self._transition(wf, TaskState.VERIFIED)
                wf.current_step_index += 1
                if wf.current_step_index < len(wf.macro_steps):
                    await self._transition(wf, TaskState.NEXT_STEP)
                continue

            # Failure path: distinguish non-recoverable security/unsupported blocks vs bounded retry
            if not is_recoverable_failure(result, verification) or not budgets.can_retry_step(str(step.step_id)):
                verdict = (
                    verification.verdict
                    if verification is not None
                    else (Verdict.CANNOT_VERIFY if result.status == ActionStatus.PARTIAL else Verdict.FAIL)
                )
                wf.step_outcomes.append(
                    StepOutcomeRecord(
                        step_id=req.step_id,
                        goal=step.goal,
                        tool_id=req.tool_id,
                        executed=(result.status != ActionStatus.BLOCKED),
                        action_status=result.status.value,
                        verification_verdict=verdict,
                        reason=result.message or (verification.reason if verification else "Failed"),
                    )
                )
                if result.status == ActionStatus.BLOCKED and not wf.step_outcomes[:-1]:
                    return await self._finalize(wf, TaskState.BLOCKED)
                terminal = TaskState.PARTIAL if any(o.verification_verdict == Verdict.PASS for o in wf.step_outcomes) else TaskState.FAILED
                return await self._finalize(wf, terminal)

            # Bounded retry / repair
            attempt_no = budgets.record_step_retry(str(step.step_id))
            await self._transition(wf, TaskState.RETRY_BOUNDED, {"attempt": attempt_no})
            try:
                repair: RepairDecisionOutput = await self._call_model(
                    wf,
                    budgets,
                    build_repair_messages(
                        step=step,
                        confirmed_scope=wf.confirmed_scope,
                        failure_observation=wf.observations[-1],
                        attempt_number=attempt_no,
                        capabilities=capabilities,
                        max_prompt_chars=self.max_prompt_chars,
                    ),
                    RepairDecisionOutput,
                )
            except ModelCancelledError:
                return await self._finalize(wf, TaskState.CANCELLED)
            except (ProviderError, BudgetExceededError) as exc:
                wf.errors.append(str(exc))
                return await self._finalize(wf, TaskState.FAILED)

            if repair.decision == "abort":
                wf.errors.append(repair.diagnosis)
                wf.step_outcomes.append(
                    StepOutcomeRecord(
                        step_id=req.step_id,
                        goal=step.goal,
                        tool_id=req.tool_id,
                        executed=True,
                        action_status=result.status.value,
                        verification_verdict=verification.verdict if verification else Verdict.FAIL,
                        reason=repair.diagnosis,
                    )
                )
                return await self._finalize(wf, TaskState.FAILED)

            if repair.decision == "replan":
                if not budgets.can_replan():
                    wf.errors.append("Replan budget exhausted.")
                    return await self._finalize(wf, TaskState.FAILED)
                budgets.record_replan()
                await self._transition(wf, TaskState.REPLAN_BOUNDED)
                await self._transition(wf, TaskState.SCOPED, {"replan_reason": repair.diagnosis})
                return await self._plan_from_scoped(wf)

            if repair.revised_tool_id:
                if allowed_tool_ids and repair.revised_tool_id not in allowed_tool_ids:
                    wf.errors.append(f"Repair proposed unknown tool_id={repair.revised_tool_id!r}.")
                    return await self._finalize(wf, TaskState.BLOCKED)
                step.tool_id = repair.revised_tool_id
            if repair.revised_args:
                step.proposed_args = dict(repair.revised_args)
                step.requires_live_binding = False
            elif repair.needs_reobserve:
                step.requires_live_binding = True

        return await self._finalize(wf, TaskState.COMPLETED)

    async def _bind_step_request(
        self,
        wf: WorkflowState,
        budgets: BudgetManager,
        step: MacroStep,
        allowed_tool_ids: set[str],
        capabilities: list[dict[str, Any]],
    ) -> tuple[ActionRequest | None, str | None]:
        """Materialize concrete ActionRequest JIT without inventing tools."""
        tool_id = step.tool_id
        args = dict(step.proposed_args)
        dry_run = step.dry_run
        requires_approval = False

        if step.requires_live_binding or not args:
            bound: StepBindingOutput = await self._call_model(
                wf,
                budgets,
                build_bind_step_messages(
                    step=step,
                    confirmed_scope=wf.confirmed_scope,
                    observations=wf.observations,
                    capabilities=capabilities,
                    max_prompt_chars=self.max_prompt_chars,
                ),
                StepBindingOutput,
            )
            if bound.cannot_bind_reason:
                return None, bound.cannot_bind_reason
            tool_id = bound.tool_id
            args = dict(bound.args)
            dry_run = dry_run or bound.dry_run
            requires_approval = bound.requires_approval_hint

        if allowed_tool_ids and tool_id not in allowed_tool_ids:
            return None, f"Blocked unknown tool_id={tool_id!r} during JIT binding."

        attempt = wf.usage.retries_by_step.get(str(step.step_id), 0)
        req = materialize_action_request(
            task_id=wf.task_id,
            step=step,
            tool_id=tool_id,
            args=args,
            scope=wf.confirmed_scope,
            attempt=attempt,
            dry_run=dry_run,
            requires_approval=requires_approval,
        )
        return req, None
