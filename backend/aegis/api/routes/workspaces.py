"""Workspace registration and redacted diff routes (`POST /workspaces`, `GET /workspaces/{id}/diff`)."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status

from aegis.api.dependencies import ContainerDep, require_session
from aegis.contracts import (
    ScopeViolationError,
    WorkspaceCreateRequest,
    WorkspaceDiffResponse,
    WorkspaceResponse,
)
from aegis.tools.policy.redaction import redact_text

router = APIRouter(tags=["workspaces"])


@router.post(
    "/workspaces",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_session)],
)
async def create_workspace(
    body: WorkspaceCreateRequest,
    container: ContainerDep,
) -> WorkspaceResponse:
    if ".." in body.root.replace("/", "\\").split("\\"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace root traversal forbidden.")
    canonical = Path(os.path.realpath(body.root))
    try:
        container.broker.rules._assert_not_protected(canonical, body.root)
    except ScopeViolationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.message) from exc

    row = await container.store.catalog.create_workspace(root_path=str(canonical), label=body.label)
    return WorkspaceResponse(
        workspace_id=str(row["id"]),
        root_path=str(row["root_path"]),
        label=str(row["label"]),
        created_at=datetime.fromisoformat(str(row["created_at"])),
    )


@router.get(
    "/workspaces/{workspace_id}/diff",
    response_model=WorkspaceDiffResponse,
    dependencies=[Depends(require_session)],
)
async def get_workspace_diff(
    workspace_id: str,
    container: ContainerDep,
) -> WorkspaceDiffResponse:
    ws = await container.store.catalog.get_workspace(workspace_id)
    if ws is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Workspace {workspace_id!r} not found.")

    if container.diff_provider is not None:
        info = container.diff_provider(ws)
        return WorkspaceDiffResponse(
            workspace_id=workspace_id,
            root_path=str(ws["root_path"]),
            diff_summary=redact_text(str(info.get("diff_summary", ""))),
            changed_files=list(info.get("changed_files", [])),
            test_refs=list(info.get("test_refs", [])),
            redacted=True,
        )

    # Read latest recorded repo_index summary if present (never guesses fake git state).
    repo_idx = await container.store.catalog.get_repo_index(workspace_id)
    summary = "No repo diff registered for workspace yet."
    if repo_idx is not None:
        summary = redact_text(f"Indexed commit {repo_idx['commit_hash']}: {repo_idx['metadata_json']}")
    return WorkspaceDiffResponse(
        workspace_id=workspace_id,
        root_path=str(ws["root_path"]),
        diff_summary=summary,
        changed_files=[],
        test_refs=[],
        redacted=True,
    )
