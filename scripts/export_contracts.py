"""Export canonical OpenAPI spec, Pydantic JSON Schemas, and sample SSE trace to `docs/contracts/`."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from aegis.api.app import create_app
from aegis.contracts import (
    ActionRequest,
    ActionResult,
    ApprovalDecision,
    SSEEvent,
    VerificationResult,
)
from fastapi.testclient import TestClient


async def _generate_sample_sse(repo_root: Path) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(data_dir=Path(tmp) / "data", session_token="export-sample-token")
        with TestClient(app) as client:
            hdrs = {"X-AEGIS-Token": "export-sample-token"}
            r = client.post(
                "/tasks",
                json={
                    "user_intent": "Bulk move report.pdf into Archives",
                    "scope": {"paths": ["D:\\Fixtures\\Downloads"]},
                },
                headers=hdrs,
            )
            tid = r.json()["task_id"]
            snap = client.get(f"/tasks/{tid}?wait_ms=2000", headers=hdrs).json()
            pend = snap["pending_approval"]
            if pend:
                client.post(
                    f"/tasks/{tid}/approve",
                    json={
                        "approval_id": pend["approval_id"],
                        "action_hash": pend["action_hash"],
                        "decision": "approve_once",
                        "nonce": pend["nonce"],
                    },
                    headers=hdrs,
                )
            sse = client.get(f"/tasks/{tid}/events?follow=false", headers=hdrs)
            return sse.text


def export_all(repo_root: Path, *, check_only: bool = False) -> bool:
    out_dir = repo_root / "docs" / "contracts"
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(data_dir=Path(tmp) / "openapi_data", session_token="openapi-token")
        openapi_spec = app.openapi()

    files_to_write: dict[Path, str] = {
        out_dir / "openapi.json": json.dumps(openapi_spec, indent=2) + "\n",
        out_dir / "action_request.schema.json": json.dumps(ActionRequest.model_json_schema(), indent=2) + "\n",
        out_dir / "action_result.schema.json": json.dumps(ActionResult.model_json_schema(), indent=2) + "\n",
        out_dir / "verification_result.schema.json": json.dumps(VerificationResult.model_json_schema(), indent=2) + "\n",
        out_dir / "approval_decision.schema.json": json.dumps(ApprovalDecision.model_json_schema(), indent=2) + "\n",
        out_dir / "sse_event.schema.json": json.dumps(SSEEvent.model_json_schema(), indent=2) + "\n",
    }

    if not check_only:
        sample_sse = asyncio.run(_generate_sample_sse(repo_root))
        files_to_write[out_dir / "sample_sse_stream.txt"] = sample_sse

    drift = False
    for path, content in files_to_write.items():
        if check_only:
            if not path.is_file() or path.read_text(encoding="utf-8") != content:
                print(f"Schema drift detected in {path}")
                drift = True
        else:
            path.write_text(content, encoding="utf-8")
            print(f"Wrote {path.relative_to(repo_root)}")
    return not drift


def main() -> int:
    parser = argparse.ArgumentParser(description="Export or verify AEGIS OpenAPI and JSON Schemas.")
    parser.add_argument("--check", action="store_true", help="Fail if committed schemas differ from code.")
    args = parser.parse_args()
    repo_root = Path(__file__).resolve().parents[1]
    ok = export_all(repo_root, check_only=args.check)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
