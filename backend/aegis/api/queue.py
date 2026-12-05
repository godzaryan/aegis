"""Bounded asyncio job queue enforcing Stage A single-worker serialization and clean cancellation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

from aegis.contracts.errors import ErrorCode


class QueueFullError(RuntimeError):
    """Raised when pending task queue exceeds Stage A bounded limit."""

    def __init__(self, max_pending: int) -> None:
        super().__init__(f"Task queue saturated (max_pending={max_pending}).")
        self.code = ErrorCode.INTERNAL_ERROR


class TaskWorkerQueue:
    """Serializes active task execution behind one async worker while tracking handles for cancel."""

    def __init__(self, *, max_pending: int = 32) -> None:
        self.max_pending = max_pending
        self._worker_lock = asyncio.Lock()
        self._active_tasks: dict[UUID, asyncio.Task[None]] = {}
        self._pending_count = 0

    @property
    def active_count(self) -> int:
        return len(self._active_tasks)

    def submit(self, task_id: UUID, coro_factory: Callable[[], Awaitable[None]]) -> None:
        if self._pending_count >= self.max_pending:
            raise QueueFullError(self.max_pending)

        existing = self._active_tasks.get(task_id)
        if existing is not None and not existing.done():
            return

        self._pending_count += 1

        async def _runner() -> None:
            try:
                async with self._worker_lock:
                    await coro_factory()
            finally:
                self._pending_count = max(0, self._pending_count - 1)
                self._active_tasks.pop(task_id, None)

        bg = asyncio.create_task(_runner(), name=f"aegis-worker-{task_id.hex[:8]}")
        self._active_tasks[task_id] = bg

    async def wait_for(self, task_id: UUID, *, timeout_s: float = 5.0) -> None:
        task = self._active_tasks.get(task_id)
        if task is not None and not task.done():
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout_s)

    async def cancel_worker(self, task_id: UUID) -> bool:
        task = self._active_tasks.get(task_id)
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            return True
        return False

    async def drain(self, *, timeout_s: float = 5.0) -> None:
        pending = [t for t in self._active_tasks.values() if not t.done()]
        if not pending:
            return
        for t in pending:
            t.cancel()
        await asyncio.wait(pending, timeout=timeout_s)
