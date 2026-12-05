"""Capability registry routes exposing typed supported/partial/unsupported/unsafe catalogs."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from aegis.api.dependencies import ContainerDep, require_session
from aegis.contracts import CapabilityOut

router = APIRouter(tags=["capabilities"])


@router.get("/capabilities", response_model=list[CapabilityOut], dependencies=[Depends(require_session)])
async def list_capabilities(container: ContainerDep) -> list[CapabilityOut]:
    caps = await container.broker.list_capabilities()
    return [CapabilityOut.model_validate(c) for c in caps]
