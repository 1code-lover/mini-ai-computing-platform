from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response

from ..models import (
    CancelRequest,
    EventListResponse,
    TaskActionRequest,
    TaskCreate,
    TaskListResponse,
    TaskOut,
    TaskStatus,
)

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


@router.post("", response_model=TaskOut, status_code=201, summary="提交 GPU 任务")
def create_task(
    payload: TaskCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> TaskOut:
    task, created = request.app.state.service.create_task(payload, idempotency_key)
    response.status_code = 201 if created else 200
    return TaskOut.model_validate(task)


@router.get("", response_model=TaskListResponse, summary="分页查询任务")
def list_tasks(
    request: Request,
    status: Annotated[list[TaskStatus] | None, Query(description="可按多个状态筛选")] = None,
    node: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=80, description="按名称或 ID 模糊搜索")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TaskListResponse:
    items, total = request.app.state.service.list_tasks(
        statuses=status,
        node=node,
        query=q,
        limit=limit,
        offset=offset,
    )
    return TaskListResponse(
        items=[TaskOut.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{task_id}", response_model=TaskOut, summary="查询单个任务")
def get_task(task_id: str, request: Request) -> TaskOut:
    return TaskOut.model_validate(request.app.state.service.get_task(task_id))


@router.post("/{task_id}/complete", response_model=TaskOut, summary="手动完成运行中的任务")
def complete_task(
    task_id: str,
    request: Request,
    payload: TaskActionRequest | None = None,
) -> TaskOut:
    task = request.app.state.service.complete_task(
        task_id,
        expected_version=payload.expected_version if payload else None,
        source="manual",
    )
    return TaskOut.model_validate(task)


@router.post("/{task_id}/cancel", response_model=TaskOut, summary="取消排队或运行中的任务")
def cancel_task(
    task_id: str,
    request: Request,
    payload: CancelRequest | None = None,
) -> TaskOut:
    task = request.app.state.service.cancel_task(
        task_id,
        expected_version=payload.expected_version if payload else None,
        reason=payload.reason if payload else None,
    )
    return TaskOut.model_validate(task)


@router.get("/{task_id}/events", response_model=EventListResponse, summary="任务审计事件")
def task_events(
    task_id: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> EventListResponse:
    request.app.state.service.get_task(task_id)
    events = request.app.state.service.list_events(limit=limit, task_id=task_id)
    return EventListResponse.model_validate({"items": events})
