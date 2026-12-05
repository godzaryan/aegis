"""Verify zero-CDN offline docs, loopback bind rules, and zero external socket calls during mock execution."""

from __future__ import annotations

import socket
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from aegis.api.app import create_app, get_default_bind_config
from fastapi.testclient import TestClient


def main() -> int:
    host, _port = get_default_bind_config()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        print(f"FAIL: Non-loopback bind host {host!r}")
        return 1

    external_attempts: list[tuple[str, object]] = []
    real_create_conn = socket.create_connection

    def _guarded_create_connection(address, *args, **kwargs):
        dest_host = str(address[0]) if isinstance(address, tuple) and address else str(address)
        if dest_host not in {"127.0.0.1", "localhost", "::1"}:
            external_attempts.append((dest_host, address))
            raise RuntimeError(f"Blocked external connection to {dest_host!r}")
        return real_create_conn(address, *args, **kwargs)

    with tempfile.TemporaryDirectory() as tmp, patch("socket.create_connection", _guarded_create_connection):
        app = create_app(data_dir=Path(tmp) / "data", session_token="local-check-token")
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            docs_resp = client.get("/docs")
            assert docs_resp.status_code == 200
            if "cdn." in docs_resp.text.lower() or "https://" in docs_resp.text.lower():
                print("FAIL: Offline /docs HTML references external URL/CDN.")
                return 1
            res = client.post(
                "/tasks",
                json={"user_intent": "List files", "scope": {"paths": ["D:\\Fixtures\\Downloads"]}},
                headers={"X-AEGIS-Token": "local-check-token"},
            )
            assert res.status_code == 202
            tid = res.json()["task_id"]
            snap = client.get(f"/tasks/{tid}?wait_ms=2000", headers={"X-AEGIS-Token": "local-check-token"})
            assert snap.status_code == 200

    if external_attempts:
        print(f"FAIL: External network calls observed: {external_attempts}")
        return 1

    print("PASS: Loopback-only bind, zero-CDN /docs, and 0 external network connections verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
