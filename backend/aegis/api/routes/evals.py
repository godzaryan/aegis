"""Evaluation run persistence and real DB metrics routes (`POST /eval/runs`, `GET /metrics`)."""

from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, status

from aegis.api.dependencies import ContainerDep, require_session
from aegis.contracts import EvalRunRequest, EvalRunResponse, MetricsResponse

router = APIRouter(tags=["eval"])


@router.post(
    "/eval/runs",
    response_model=EvalRunResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_session)],
)
async def create_eval_run(
    body: EvalRunRequest,
    container: ContainerDep,
) -> EvalRunResponse:
    row = await container.store.catalog.record_benchmark_run(
        model=body.model,
        params=body.params,
        hardware=body.hardware,
        task_set=body.task_set,
        metrics=body.metrics,
        csv_ref=body.csv_ref,
    )
    return EvalRunResponse(
        run_id=str(row["id"]),
        model=str(row["model"]),
        task_set=str(row["task_set"]),
        metrics=json.loads(str(row["metrics_json"])),
        csv_ref=row["csv_ref"],
        created_at=datetime.fromisoformat(str(row["created_at"])),
    )


@router.get("/metrics", response_model=MetricsResponse, dependencies=[Depends(require_session)])
async def get_metrics(container: ContainerDep) -> MetricsResponse:
    data = await container.store.catalog.get_metrics_summary()
    return MetricsResponse.model_validate(data)
