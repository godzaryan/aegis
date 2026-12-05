"""Task lifecycle routes: POST /tasks, GET /tasks/{id}, SSE /events, /approve, /cancel, /export."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from aegis.api.dependencies import AegisContainer, ContainerDep, require_session
from aegis.api.queue import QueueFullError
from aegis.contracts import (
    ApprovalDecision,
    ApprovalError,
    ApprovalSummary,
    ApproveTaskRequest,
    CancelTaskResponse,
    CreateTaskRequest,
    EventType,
    ScopeSpec,
    SSEEvent,
    TaskExportResponse,
    TaskSnapshotOut,
    TaskState,
)
from aegis.contracts.states import TERMINAL_STATES

router = APIRouter(tags=["tasks"])


async def _build_snapshot(container: AegisContainer, task_id: UUID) -> TaskSnapshotOut:
    row = await container.store.tasks.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Task {task_id} not found.")
    steps = await container.store.tasks.get_task_steps(task_id)
    snap = await container.store.load_checkpoint(task_id) or {}
    pending_row = await container.store.approvals.get_pending_for_task(task_id)

    pending_summary = None
    if pending_row is not None:
        pending_summary = ApprovalSummary(
            approval_id=UUID(str(pending_row["id"])),
            action_hash=str(pending_row["action_hash"]),
            nonce=str(pending_row["nonce"]),
            expires_at=datetime.fromisoformat(str(pending_row["expires_at"])),
            tool_id=str(pending_row["tool_id"]),
            args=json.loads(str(pending_row["args_json"])),
            status=str(pending_row["status"]),
        )

    final_report = None
    if row["final_report_json"]:
        final_report = json.loads(str(row["final_report_json"]))
    elif isinstance(snap.get("final_report"), dict):
        final_report = snap["final_report"]

    errors: list[str] = list(snap.get("errors") or [])
    if not errors and row["error_message"]:
        errors = [str(row["error_message"])]

    return TaskSnapshotOut(
        task_id=UUID(str(row["id"])),
        user_intent=str(row["user_intent"]),
        state=TaskState(str(row["state"])),
        scope=ScopeSpec.model_validate_json(str(row["scope_json"])),
        workspace_id=row["workspace_id"],
        created_at=datetime.fromisoformat(str(row["created_at"])),
        updated_at=datetime.fromisoformat(str(row["updated_at"])),
        cancelled=bool(int(row["cancelled"])),
        steps=steps,
        plan=list(snap.get("macro_steps") or []),
        pending_approval=pending_summary,
        final_report=final_report,
        errors=errors,
    )


@router.post(
    "/tasks",
    response_model=TaskSnapshotOut,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_session)],
)
async def create_task(
    body: CreateTaskRequest,
    container: ContainerDep,
) -> TaskSnapshotOut:
    # Validate scope paths if workspace_id supplied
    eff_scope = body.scope
    if body.workspace_id:
        ws = await container.store.catalog.get_workspace(body.workspace_id)
        if ws is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Workspace {body.workspace_id!r} not found.",
            )
        if not eff_scope.paths:
            eff_scope = eff_scope.model_copy(update={"paths": [str(ws["root_path"])]})

    candidate_id = uuid4()
    row = await container.store.tasks.create_task(
        task_id=candidate_id,
        user_intent=body.user_intent,
        scope=eff_scope,
        workspace_id=body.workspace_id,
        idempotency_key=body.idempotency_key,
    )
    actual_id = UUID(str(row["id"]))

    if actual_id == candidate_id:
        await container.store.append_event(
            SSEEvent(
                event_id=1,
                task_id=actual_id,
                type=EventType.TASK_STATE,
                payload={"state": TaskState.RECEIVED.value},
            )
        )
        try:
            container.queue.submit(
                actual_id,
                lambda: container.runner.run(actual_id, body.user_intent, eff_scope),
            )
        except QueueFullError as exc:
            await container.store.tasks.mark_cancelled(actual_id)
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc

    return await _build_snapshot(container, actual_id)


@router.get("/tasks/{task_id}", response_model=TaskSnapshotOut, dependencies=[Depends(require_session)])
async def get_task(
    task_id: UUID,
    container: ContainerDep,
    wait_ms: int = Query(default=0, ge=0, le=5000),
) -> TaskSnapshotOut:
    if wait_ms > 0:
        try:
            await container.queue.wait_for(task_id, timeout_s=wait_ms / 1000.0)
        except TimeoutError:
            pass
    return await _build_snapshot(container, task_id)


@router.get(
    "/tasks/{task_id}/events",
    response_class=EventSourceResponse,
    dependencies=[Depends(require_session)],
)
async def stream_task_events(
    task_id: UUID,
    container: ContainerDep,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    follow: bool = Query(default=True),
) -> AsyncIterator[ServerSentEvent]:
    task = await container.store.tasks.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Task {task_id} not found.")

    try:
        after_id = int(last_event_id) if last_event_id else 0
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Last-Event-ID header.") from exc

    sub_q = container.store.events.subscribe(task_id)
    last_sent = after_id
    try:
        replay = await container.store.events.get_events_after(task_id, after_event_id=after_id)
        for ev in replay:
            last_sent = max(last_sent, ev.event_id)
            yield ServerSentEvent(
                id=str(ev.event_id),
                event=ev.type.value,
                data=ev.model_dump(mode="json"),
            )

        current = await container.store.tasks.get_task(task_id)
        if not follow or (current and TaskState(str(current["state"])) in TERMINAL_STATES):
            while not sub_q.empty():
                ev = sub_q.get_nowait()
                if ev.event_id > last_sent:
                    last_sent = ev.event_id
                    yield ServerSentEvent(id=str(ev.event_id), event=ev.type.value, data=ev.model_dump(mode="json"))
            return

        while True:
            try:
                ev = await asyncio.wait_for(sub_q.get(), timeout=1.0)
            except TimeoutError:
                cur = await container.store.tasks.get_task(task_id)
                if cur and TaskState(str(cur["state"])) in TERMINAL_STATES:
                    break
                yield ServerSentEvent(comment="keepalive")
                continue
            if ev.event_id <= last_sent:
                continue
            last_sent = ev.event_id
            yield ServerSentEvent(
                id=str(ev.event_id),
                event=ev.type.value,
                data=ev.model_dump(mode="json"),
            )
            if ev.type == EventType.TASK_STATE:
                st_str = ev.payload.get("state")
                if st_str in {s.value for s in TERMINAL_STATES}:
                    break
    finally:
        container.store.events.unsubscribe(task_id, sub_q)


@router.post("/tasks/{task_id}/approve", response_model=TaskSnapshotOut, dependencies=[Depends(require_session)])
async def approve_task(
    task_id: UUID,
    body: ApproveTaskRequest,
    container: ContainerDep,
) -> TaskSnapshotOut:
    task_row = await container.store.tasks.get_task(task_id)
    if task_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Task {task_id} not found.")
    if await container.store.is_cancelled(task_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cancelled task cannot accept approvals.")
    if body.decision == "modify_scope" and body.modified_scope is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="modified_scope payload is required when decision='modify_scope'.",
        )

    pending = await container.store.approvals.get_pending_for_task(task_id)
    if pending is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No pending approval challenge for task.")
    if str(pending["id"]) != str(body.approval_id) or str(pending["nonce"]) != body.nonce:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval ID or nonce mismatch.")
    if str(pending["action_hash"]) != body.action_hash:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Stale approval: action_hash mismatch.")

    decision = ApprovalDecision(
        approval_id=body.approval_id,
        action_hash=body.action_hash,
        decision=body.decision,
        modified_scope=body.modified_scope,
        nonce=body.nonce,
        expires_at=datetime.fromisoformat(str(pending["expires_at"])),
    )

    try:
        await container.runner.resume(task_id, approval=decision)
    except ApprovalError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message) from exc

    return await _build_snapshot(container, task_id)


@router.post("/tasks/{task_id}/cancel", response_model=CancelTaskResponse, dependencies=[Depends(require_session)])
async def cancel_task(
    task_id: UUID,
    container: ContainerDep,
) -> CancelTaskResponse:
    row = await container.store.tasks.mark_cancelled(task_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Task {task_id} not found.")

    await container.queue.cancel_worker(task_id)
    await container.runner.cancel(task_id)

    performed_effects: list[dict[str, Any]] = []
    for exe in await container.store.tasks.get_task_executions(task_id):
        res_obj = json.loads(str(exe["result_json"]))
        for se in res_obj.get("side_effects") or []:
            performed_effects.append(se)

    updated = await container.store.tasks.get_task(task_id)
    final_state = TaskState(str(updated["state"])) if updated else TaskState.CANCELLED
    return CancelTaskResponse(
        task_id=task_id,
        state=final_state,
        cancellation_acknowledged=True,
        performed_side_effects=performed_effects,
        message="Cancellation recorded; no further actions will be scheduled.",
    )


@router.get("/tasks/{task_id}/export", response_model=TaskExportResponse, dependencies=[Depends(require_session)])
async def export_task_audit(
    task_id: UUID,
    container: ContainerDep,
) -> TaskExportResponse:
    count, jsonl = await container.store.export_task_audit_jsonl(task_id)
    if count == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Task {task_id} not found.")
    return TaskExportResponse(task_id=task_id, redacted=True, record_count=count, jsonl=jsonl)
