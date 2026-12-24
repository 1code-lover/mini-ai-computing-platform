from typing import Annotated

from fastapi import APIRouter, Query, Request

from ..models import EventListResponse

router = APIRouter(tags=["system"])


@router.get("/healthz", summary="Kubernetes 健康探针")
def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "mini-ai-computing-platform", "version": "1.0.0"}


@router.get("/api/v1/health", summary="应用与数据库连通性检查")
def health(request: Request) -> dict[str, str]:
    # Lightweight database read to fail readiness if the state store is unavailable.
    request.app.state.service.get_cluster()
    return {"status": "ok", "database": "connected"}


@router.get("/api/v1/events", response_model=EventListResponse, summary="查询集群审计事件")
def cluster_events(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> EventListResponse:
    events = request.app.state.service.list_events(limit=limit)
    return EventListResponse.model_validate({"items": events})
