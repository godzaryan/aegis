"""System routes: /health, offline zero-CDN /docs, /settings, /artifacts/{sha256}, /memory/preferences."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import HTMLResponse

from aegis.api.dependencies import ContainerDep, require_session
from aegis.contracts import (
    ArtifactDeleteResponse,
    HealthResponse,
    InvalidRequestError,
    PreferenceOut,
    ScopeViolationError,
    SettingsPatchRequest,
    SettingsResponse,
)

router = APIRouter(tags=["system"])
_DOCS_HTML_PATH = Path(__file__).resolve().parents[1] / "static" / "docs.html"


@router.get("/health", response_model=HealthResponse, summary="Readiness and SQLite WAL status")
async def get_health(container: ContainerDep) -> HealthResponse:
    wal = await container.db.verify_wal_enabled()
    return HealthResponse(status="ok", bind_host="127.0.0.1", storage_wal=wal)


@router.get("/docs", response_class=HTMLResponse, include_in_schema=False)
async def offline_docs() -> HTMLResponse:
    """Serve zero-CDN local OpenAPI explorer HTML (no external requests in offline mode)."""
    html = _DOCS_HTML_PATH.read_text(encoding="utf-8")
    return HTMLResponse(content=html, status_code=status.HTTP_200_OK)


@router.get("/settings", response_model=SettingsResponse, dependencies=[Depends(require_session)])
async def get_settings(container: ContainerDep) -> SettingsResponse:
    return await container.store.catalog.get_settings()


@router.patch("/settings", response_model=SettingsResponse, dependencies=[Depends(require_session)])
async def patch_settings(
    body: SettingsPatchRequest,
    container: ContainerDep,
) -> SettingsResponse:
    try:
        return await container.store.catalog.patch_settings(body)
    except ScopeViolationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.message) from exc


@router.get("/artifacts/{sha256}", dependencies=[Depends(require_session)])
async def get_artifact(
    sha256: str,
    container: ContainerDep,
    x_aegis_consent: bool = Header(default=False, alias="X-AEGIS-Consent"),
) -> Response:
    try:
        found = await container.store.artifacts.get_artifact(sha256, consent_granted=x_aegis_consent)
    except ScopeViolationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.message) from exc
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Artifact not found.")
    meta, raw_bytes = found
    return Response(
        content=raw_bytes,
        media_type="application/octet-stream",
        headers={"X-AEGIS-Artifact-Kind": str(meta["kind"]), "X-AEGIS-SHA256": str(meta["sha256"])},
    )


@router.delete(
    "/artifacts/{sha256}",
    response_model=ArtifactDeleteResponse,
    dependencies=[Depends(require_session)],
)
async def delete_artifact(
    sha256: str,
    container: ContainerDep,
    x_aegis_consent: bool = Header(default=False, alias="X-AEGIS-Consent"),
) -> ArtifactDeleteResponse:
    try:
        deleted, msg = await container.store.artifacts.delete_artifact(sha256, consent_granted=x_aegis_consent)
    except ScopeViolationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.message) from exc
    except InvalidRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
    return ArtifactDeleteResponse(sha256=sha256.lower(), deleted=True, message=msg)


@router.get("/memory/preferences", response_model=list[PreferenceOut], dependencies=[Depends(require_session)])
async def list_preferences(container: ContainerDep) -> list[PreferenceOut]:
    rows = await container.store.catalog.list_preferences()
    return [PreferenceOut.model_validate(r) for r in rows]


@router.delete("/memory/preferences", dependencies=[Depends(require_session)])
async def delete_preferences(
    container: ContainerDep,
    key: str | None = Query(default=None),
) -> dict[str, Any]:
    deleted = await container.store.catalog.delete_preferences(key)
    return {"deleted": deleted, "key": key}
