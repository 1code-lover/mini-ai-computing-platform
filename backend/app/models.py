from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TaskStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    CANCELED = "CANCELED"


class SchedulePolicy(StrEnum):
    BEST_FIT_BACKFILL = "BEST_FIT_BACKFILL"
    STRICT_FIFO = "STRICT_FIFO"


POLICY_CATALOG: dict[SchedulePolicy, tuple[str, str]] = {
    SchedulePolicy.BEST_FIT_BACKFILL: (
        "Best-Fit + 回填",
        "按提交顺序扫描队列，跳过暂时无足够单节点资源的任务；节点选择放入后剩余空闲卡最少者。",
    ),
    SchedulePolicy.STRICT_FIFO: (
        "严格 FIFO",
        "严格按提交先后调度，队首任务无法放入单节点时停止本轮调度，公平但可能阻塞后续小任务。",
    ),
}


def _clean_text(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} 不能为空")
    if any(ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"{field_name} 不能包含控制字符")
    return cleaned


class RequestModel(BaseModel):
    # Reject misspelled fields such as `auto_complate` instead of silently using defaults.
    model_config = ConfigDict(extra="forbid")


class TaskCreate(RequestModel):
    name: str = Field(min_length=1, max_length=80, examples=["llm-sft-exp-01"])
    gpu_count: int = Field(ge=1, le=1024, examples=[2])
    auto_complete: bool = Field(default=True, description="是否按模拟时长自动完成")
    duration_seconds: int = Field(default=30, ge=1, le=86400, description="模拟运行时长（秒）")
    command: str = Field(default="python train.py", max_length=500)

    @field_validator("name", "command")
    @classmethod
    def validate_text(cls, value: str, info: Any) -> str:
        return _clean_text(value, info.field_name)


class TaskActionRequest(RequestModel):
    expected_version: int | None = Field(default=None, ge=1)


class CancelRequest(RequestModel):
    expected_version: int | None = Field(default=None, ge=1)
    reason: str | None = Field(default=None, max_length=200)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_text(value, "取消原因")


class PolicyUpdate(RequestModel):
    policy: SchedulePolicy


class NodeUpdate(RequestModel):
    cordoned: bool


class SlotInfo(BaseModel):
    index: int
    allocated: bool
    task_id: str | None = None
    task_name: str | None = None


class NodeInfo(BaseModel):
    name: str
    total_gpus: int
    allocated_gpus: int
    free_gpus: int
    available_gpus: int
    cordoned: bool
    slots: list[SlotInfo]


class ClusterSummary(BaseModel):
    total_gpus: int
    allocated_gpus: int
    free_gpus: int
    available_gpus: int
    cordoned_gpus: int
    utilization: float
    queued_tasks: int
    running_tasks: int
    completed_tasks: int
    canceled_tasks: int


class PolicyInfo(BaseModel):
    value: SchedulePolicy
    label: str
    description: str


class ClusterResponse(BaseModel):
    nodes: list[NodeInfo]
    summary: ClusterSummary
    policy: SchedulePolicy
    policies: list[PolicyInfo]
    updated_at: str


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=False)

    id: str
    name: str
    gpu_count: int
    status: TaskStatus
    node_name: str | None
    gpu_indices: list[int]
    duration_seconds: int
    auto_complete: bool
    command: str
    created_at: str
    updated_at: str
    started_at: str | None
    finished_at: str | None
    version: int
    message: str
    queue_position: int | None = None
    queue_reason: str | None = None


class TaskListResponse(BaseModel):
    items: list[TaskOut]
    total: int
    limit: int
    offset: int


class EventOut(BaseModel):
    id: int
    task_id: str | None
    task_name: str | None
    event_type: str
    from_status: str | None
    to_status: str | None
    node_name: str | None
    message: str
    created_at: str


class EventListResponse(BaseModel):
    items: list[EventOut]
