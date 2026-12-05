"""FastAPI endpoint, SSE replay, auth/Origin/CSRF, offline docs, and live Uvicorn tests."""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from aegis.api.app import create_app
from aegis.api.security import validate_bind_host
from aegis.contracts import TaskState


def _unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _auth_headers(token: str) -> dict[str, str]:
    return {"X-AEGIS-Token": token, "Origin": "http://127.0.0.1:5173"}


@asynccontextmanager
async def _client_for(app: FastAPI) -> Any:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            yield client


@pytest.mark.asyncio
async def test_health_offline_docs_auth_origin_and_malformed_json(tmp_path: Path) -> None:
    token = "test-session-token-123456"
    app = create_app(data_dir=tmp_path / "data", session_token=token)

    with pytest.raises(ValueError, match="loopback"):
        validate_bind_host("0.0.0.0")

    async with _client_for(app) as client:
        h = await client.get("/health")
        assert h.status_code == 200
        assert h.json()["bind_host"] == "127.0.0.1"
        assert h.json()["storage_wal"] is True

        docs = await client.get("/docs")
        assert docs.status_code == 200
        assert "cdn." not in docs.text.lower()
        assert "https://" not in docs.text.lower()
        assert "/openapi.json" in docs.text

        spec = await client.get("/openapi.json")
        assert spec.status_code == 200
        assert "/tasks" in spec.json()["paths"]

        # Auth & origin protections
        assert (await client.post("/tasks", json={"user_intent": "List"})).status_code == 401
        assert (
            await client.post(
                "/tasks",
                json={"user_intent": "List"},
                headers={"X-AEGIS-Token": "wrong-token"},
            )
        ).status_code == 401
        assert (
            await client.post(
                f"/tasks?token={token}",
                json={"user_intent": "List"},
                headers={"X-AEGIS-Token": token},
            )
        ).status_code == 400
        assert (
            await client.post(
                "/tasks",
                json={"user_intent": "List"},
                headers={"X-AEGIS-Token": token, "Origin": "https://attacker.invalid"},
            )
        ).status_code == 403

        # Malformed JSON / extra fields rejected 422
        bad_res = await client.post(
            "/tasks",
            content="{not-json",
            headers={**_auth_headers(token), "Content-Type": "application/json"},
        )
        assert bad_res.status_code == 422
        extra_res = await client.post(
            "/tasks",
            json={"user_intent": "List", "extra_hack": 1},
            headers=_auth_headers(token),
        )
        assert extra_res.status_code == 422


@pytest.mark.asyncio
async def test_mock_vertical_slice_sse_replay_approvals_cancel_and_persistence(tmp_path: Path) -> None:
    token = "secret-session-tok-abc"
    data_dir = tmp_path / "data"
    app = create_app(data_dir=data_dir, session_token=token)
    hdrs = _auth_headers(token)

    async with _client_for(app) as client:
        # 1. Read task completes & streams monotonic SSE + reconnect Last-Event-ID replay
        r1 = await client.post(
            "/tasks",
            json={
                "user_intent": "List files in D:\\Fixtures\\Downloads sk-secret1234567890abcdef",
                "scope": {"paths": ["D:\\Fixtures\\Downloads"]},
                "idempotency_key": "idem-task-read-1",
            },
            headers=hdrs,
        )
        assert r1.status_code == 202
        tid1 = r1.json()["task_id"]

        # Duplicate idempotency key returns same task without creating a duplicate job
        r1_dup = await client.post(
            "/tasks",
            json={
                "user_intent": "List files in D:\\Fixtures\\Downloads",
                "scope": {"paths": ["D:\\Fixtures\\Downloads"]},
                "idempotency_key": "idem-task-read-1",
            },
            headers=hdrs,
        )
        assert r1_dup.json()["task_id"] == tid1

        snap1 = await client.get(f"/tasks/{tid1}?wait_ms=2000", headers=hdrs)
        assert snap1.status_code == 200
        assert snap1.json()["state"] == TaskState.COMPLETED.value

        sse_all = await client.get(f"/tasks/{tid1}/events?follow=false", headers=hdrs)
        assert sse_all.status_code == 200
        assert "event: task.state" in sse_all.text
        ids_all = [int(line.split(":", 1)[1].strip()) for line in sse_all.text.splitlines() if line.startswith("id:")]
        assert ids_all == sorted(ids_all) and len(ids_all) >= 4

        sse_replay = await client.get(
            f"/tasks/{tid1}/events?follow=false",
            headers={**hdrs, "Last-Event-ID": str(ids_all[1])},
        )
        ids_replay = [int(line.split(":", 1)[1].strip()) for line in sse_replay.text.splitlines() if line.startswith("id:")]
        assert ids_replay == [i for i in ids_all if i > ids_all[1]]

        # Redacted export never leaks secrets
        exp = await client.get(f"/tasks/{tid1}/export", headers=hdrs)
        assert exp.status_code == 200
        assert "sk-secret1234567890abcdef" not in exp.json()["jsonl"]

        # 2. R2 approval flow: AWAITING_APPROVAL -> approve_once -> COMPLETED (no replay)
        r2 = await client.post(
            "/tasks",
            json={
                "user_intent": "Bulk move report.pdf into Archives",
                "scope": {"paths": ["D:\\Fixtures\\Downloads"]},
            },
            headers=hdrs,
        )
        tid2 = r2.json()["task_id"]
        snap2 = await client.get(f"/tasks/{tid2}?wait_ms=2000", headers=hdrs)
        assert snap2.json()["state"] == TaskState.AWAITING_APPROVAL.value
        pend = snap2.json()["pending_approval"]
        assert pend is not None

        app_ok = await client.post(
            f"/tasks/{tid2}/approve",
            json={
                "approval_id": pend["approval_id"],
                "action_hash": pend["action_hash"],
                "decision": "approve_once",
                "nonce": pend["nonce"],
            },
            headers=hdrs,
        )
        assert app_ok.status_code == 200
        assert app_ok.json()["state"] == TaskState.COMPLETED.value

        # Replay of consumed approval fails closed 409
        app_replay = await client.post(
            f"/tasks/{tid2}/approve",
            json={
                "approval_id": pend["approval_id"],
                "action_hash": pend["action_hash"],
                "decision": "approve_once",
                "nonce": pend["nonce"],
            },
            headers=hdrs,
        )
        assert app_replay.status_code == 409

        # 3. Rejected R2 flow -> BLOCKED
        r3 = await client.post(
            "/tasks",
            json={"user_intent": "Bulk move files", "scope": {"paths": ["D:\\Fixtures\\Downloads"]}},
            headers=hdrs,
        )
        tid3 = r3.json()["task_id"]
        pend3 = (await client.get(f"/tasks/{tid3}?wait_ms=2000", headers=hdrs)).json()["pending_approval"]
        rej = await client.post(
            f"/tasks/{tid3}/approve",
            json={
                "approval_id": pend3["approval_id"],
                "action_hash": pend3["action_hash"],
                "decision": "reject",
                "nonce": pend3["nonce"],
            },
            headers=hdrs,
        )
        assert rej.status_code == 200 and rej.json()["state"] == TaskState.BLOCKED.value

        # 4. Modify scope flow invalidates prior challenge & generates new scope challenge
        r4 = await client.post(
            "/tasks",
            json={"user_intent": "Bulk move files", "scope": {"paths": ["D:\\Fixtures\\Downloads"]}},
            headers=hdrs,
        )
        tid4 = r4.json()["task_id"]
        pend4 = (await client.get(f"/tasks/{tid4}?wait_ms=2000", headers=hdrs)).json()["pending_approval"]
        mod = await client.post(
            f"/tasks/{tid4}/approve",
            json={
                "approval_id": pend4["approval_id"],
                "action_hash": pend4["action_hash"],
                "decision": "modify_scope",
                "modified_scope": {"paths": ["D:\\Fixtures\\Downloads\\SafeSub"]},
                "nonce": pend4["nonce"],
            },
            headers=hdrs,
        )
        assert mod.status_code == 200
        assert mod.json()["pending_approval"]["action_hash"] != pend4["action_hash"]

        # 5. Supporting endpoints: capabilities, workspaces, evals, metrics, settings, artifacts, preferences
        caps = await client.get("/capabilities", headers=hdrs)
        assert any(c["tool_id"] == "folder_list" for c in caps.json())

        ws = await client.post("/workspaces", json={"root": str(tmp_path / "repo")}, headers=hdrs)
        assert ws.status_code == 201
        ws_id = ws.json()["workspace_id"]
        assert (await client.get(f"/workspaces/{ws_id}/diff", headers=hdrs)).status_code == 200

        ev_run = await client.post(
            "/eval/runs",
            json={"model": "qwen3-4b-instruct-2507", "task_set": "dev10", "metrics": {"pass": 10}},
            headers=hdrs,
        )
        assert ev_run.status_code == 201
        metrics = (await client.get("/metrics", headers=hdrs)).json()
        assert metrics["total_tasks"] >= 4 and metrics["total_benchmark_runs"] == 1

        # Settings cannot weaken R4 or offline_only
        assert (
            await client.patch("/settings", json={"allow_r4_forbidden": True}, headers=hdrs)
        ).status_code == 403
        assert (
            await client.patch("/settings", json={"retention_days": 14}, headers=hdrs)
        ).json()["retention_days"] == 14

        prefs = await client.get("/memory/preferences", headers=hdrs)
        assert prefs.status_code == 200 and (await client.delete("/memory/preferences", headers=hdrs)).status_code == 200

        # Artifact consent check
        sha_sens = await app.state.container.store.save_artifact(b"sensitive", "screenshot", consent_required=True)
        assert (await client.get(f"/artifacts/{sha_sens}", headers=hdrs)).status_code == 403
        assert (
            await client.get(f"/artifacts/{sha_sens}", headers={**hdrs, "X-AEGIS-Consent": "true"})
        ).status_code == 200
        assert (
            await client.delete(f"/artifacts/{sha_sens}", headers={**hdrs, "X-AEGIS-Consent": "true"})
        ).status_code == 200


@pytest.mark.asyncio
async def test_cancel_while_running_and_live_uvicorn_loopback_probe(tmp_path: Path) -> None:
    token = "tok-cancel-live-123"
    app = create_app(data_dir=tmp_path / "cancel_data", session_token=token, step_delay_s=0.35)
    hdrs = _auth_headers(token)

    async with _client_for(app) as client:
        r = await client.post(
            "/tasks",
            json={"user_intent": "Create folder Archives", "scope": {"paths": ["D:\\Fixtures\\Downloads"]}},
            headers=hdrs,
        )
        tid = r.json()["task_id"]
        await asyncio.sleep(0.05)
        cancel_res = await client.post(f"/tasks/{tid}/cancel", headers=hdrs)
        assert cancel_res.status_code == 200
        assert cancel_res.json()["state"] == TaskState.CANCELLED.value
        assert cancel_res.json()["cancellation_acknowledged"] is True

    # Real Uvicorn HTTP loopback launch probe on 127.0.0.1:<port>
    port = _unused_loopback_port()
    env = {"AEGIS_DATA_DIR": str(tmp_path / "uvicorn_data"), "PATH": ""}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "aegis.api.app:app", "--host", "127.0.0.1", "--port", str(port)],
        env={**dict(__import__("os").environ), **env},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        ready = False
        async with httpx.AsyncClient() as http:
            for _ in range(40):
                await asyncio.sleep(0.15)
                try:
                    resp = await http.get(f"http://127.0.0.1:{port}/health", timeout=1.0)
                    if resp.status_code == 200:
                        assert json.loads(resp.text)["bind_host"] == "127.0.0.1"
                        docs_resp = await http.get(f"http://127.0.0.1:{port}/docs", timeout=1.0)
                        assert docs_resp.status_code == 200 and "cdn." not in docs_resp.text.lower()
                        ready = True
                        break
                except httpx.HTTPError:
                    continue
        assert ready, f"Uvicorn failed readiness on 127.0.0.1:{port}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        time.sleep(0.05)


@pytest.mark.asyncio
async def test_custom_runner_factory_runs_inside_lifespan_and_closes_on_exit(tmp_path: Path) -> None:
    import threading

    events: list[str] = []
    threads: list[int] = []

    class _DummyRunner:
        def close(self) -> None:
            events.append("closed")

        async def run(self, task_id: Any, user_intent: str, scope: Any) -> Any:
            return None

        async def resume(self, task_id: Any, *, approval: Any = None) -> Any:
            return None

        async def cancel(self, task_id: Any) -> None:
            return None

    def _factory(store: Any, registry: Any, broker: Any) -> Any:
        events.append("created")
        threads.append(threading.get_ident())
        return _DummyRunner()

    token = "tok-lifespan-runner-123"
    app = create_app(data_dir=tmp_path / "lifespan_runner", session_token=token, runner_factory=_factory)
    assert events == []

    async with _client_for(app) as client:
        assert events == ["created"]
        h = await client.get("/health")
        assert h.status_code == 200

    assert events == ["created", "closed"]
    assert len(threads) == 1
