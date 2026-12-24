from __future__ import annotations

import pytest

from backend.app.errors import AppError
from backend.app.models import CancelRequest, SchedulePolicy, TaskCreate, TaskStatus


def submit(service, name: str, gpu_count: int, auto: bool = False, duration: int = 60):
    return service.create_task(
        TaskCreate(name=name, gpu_count=gpu_count, auto_complete=auto, duration_seconds=duration)
    )[0]


def test_initial_cluster_topology(service):
    cluster = service.get_cluster()
    assert [(n["name"], n["total_gpus"], n["free_gpus"]) for n in cluster["nodes"]] == [
        ("node-a", 4, 4),
        ("node-b", 2, 2),
    ]
    assert cluster["summary"]["allocated_gpus"] == 0
    assert cluster["summary"]["utilization"] == 0


def test_no_cross_node_split_even_when_total_free_is_enough(service):
    # Occupy 3 GPUs on node-a and 1 on node-b => two separate 1-GPU gaps, 2 GPUs total.
    a = submit(service, "job-a", 3)
    service.set_node_cordon("node-a", True)
    b = submit(service, "job-b", 1)
    service.set_node_cordon("node-a", False)
    assert (a["node_name"], a["gpu_indices"]) == ("node-a", [0, 1, 2])
    assert (b["node_name"], b["gpu_indices"]) == ("node-b", [0])

    c = submit(service, "needs-two-single-node", 2)
    assert c["status"] == TaskStatus.QUEUED
    assert c["gpu_indices"] == []
    assert "单节点空闲不足" in c["queue_reason"]
    cluster = service.get_cluster()
    assert cluster["summary"]["free_gpus"] == 2
    assert cluster["summary"]["allocated_gpus"] == 4


def test_impossible_gpu_request_is_rejected_explicitly(service):
    with pytest.raises(AppError) as exc_info:
        submit(service, "too-large", 5)
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "GPU_COUNT_EXCEEDS_NODE_CAPACITY"


def test_best_fit_places_into_tightest_fitting_node(service):
    # Occupy 1 GPU on node-a only, leaving node-a=3 free and node-b=2 free.
    service.set_node_cordon("node-b", True)
    first = submit(service, "occupy-node-a", 1)
    assert first["node_name"] == "node-a"
    service.set_node_cordon("node-b", False)

    # Best-Fit picks node-b (0 GPUs left after placement) over node-a (1 GPU left).
    best_fit = submit(service, "two-gpus", 2)
    assert best_fit["node_name"] == "node-b"
    assert best_fit["gpu_indices"] == [0, 1]


def test_strict_fifo_head_of_line_blocking_vs_best_fit_backfill(service):
    service.set_node_cordon("node-b", True)
    submit(service, "node-a-3", 3)  # node-a has 1 free GPU
    service.set_node_cordon("node-b", False)
    fill_b = submit(service, "node-b-2", 2)
    assert fill_b["node_name"] == "node-b" and fill_b["status"] == TaskStatus.RUNNING

    service.set_policy(SchedulePolicy.STRICT_FIFO)
    head = submit(service, "head-needs-2", 2)
    tail = submit(service, "tail-needs-1", 1)
    assert head["status"] == TaskStatus.QUEUED
    assert tail["status"] == TaskStatus.QUEUED
    assert "阻塞" in tail["queue_reason"]

    cluster = service.set_policy(SchedulePolicy.BEST_FIT_BACKFILL)
    assert service.get_task(head["id"])["status"] == TaskStatus.QUEUED
    promoted_tail = service.get_task(tail["id"])
    assert promoted_tail["status"] == TaskStatus.RUNNING
    assert (promoted_tail["node_name"], promoted_tail["gpu_indices"]) == ("node-a", [3])
    assert cluster["summary"]["queued_tasks"] == 1
    assert cluster["summary"]["running_tasks"] == 3


def test_release_on_complete_and_cancel_triggers_next_scheduling(service):
    a = submit(service, "run-a", 4)  # node-a
    b = submit(service, "run-b", 2)  # node-b
    assert (a["node_name"], b["node_name"]) == ("node-a", "node-b")
    big_queued = submit(service, "queued-3", 3)
    small_queued = submit(service, "queued-1", 1)
    assert big_queued["status"] == small_queued["status"] == TaskStatus.QUEUED

    # Canceling node-b frees exactly 2 GPUs: small task backfills, 3-GPU task still waits.
    canceled_b = service.cancel_task(b["id"], reason="实验配置写错")
    assert canceled_b["status"] == TaskStatus.CANCELED
    assert service.get_task(big_queued["id"])["status"] == TaskStatus.QUEUED
    promoted_small = service.get_task(small_queued["id"])
    assert promoted_small["status"] == TaskStatus.RUNNING
    assert (promoted_small["node_name"], promoted_small["gpu_indices"]) == ("node-b", [0])

    # Completing node-a releases 4 GPUs and immediately schedules the 3-GPU waiter.
    completed_a = service.complete_task(a["id"])
    assert completed_a["status"] == TaskStatus.COMPLETED
    promoted_big = service.get_task(big_queued["id"])
    assert promoted_big["status"] == TaskStatus.RUNNING
    assert promoted_big["node_name"] == "node-a"
    assert service.get_cluster()["summary"]["allocated_gpus"] == 4


def test_terminal_state_machine_idempotency_and_version_conflict(service):
    running = submit(service, "manual-run", 2)  # fills node-b (2 GPUs)
    submit(service, "manual-fill-a", 4)  # fills node-a (4 GPUs)
    queued = submit(service, "manual-queue", 2)

    with pytest.raises(AppError) as complete_queued_exc:
        service.complete_task(queued["id"])
    assert complete_queued_exc.value.code == "INVALID_STATE_TRANSITION"

    with pytest.raises(AppError) as version_exc:
        service.complete_task(running["id"], expected_version=running["version"] + 99)
    assert version_exc.value.code == "VERSION_CONFLICT"

    canceled = service.cancel_task(running["id"])
    again = service.cancel_task(running["id"], expected_version=999)
    assert canceled["version"] == again["version"]
    assert canceled["gpu_indices"] == []
    with pytest.raises(AppError):
        service.complete_task(running["id"])
    assert service.get_task(queued["id"])["status"] == TaskStatus.RUNNING

    completed = service.complete_task(queued["id"])
    with pytest.raises(AppError):
        service.cancel_task(completed["id"], reason="too late")


def test_cordon_keeps_running_jobs_and_blocks_new_placement(service):
    running = submit(service, "keep-running", 3)  # node-a only, 1 GPU free on node-a
    service.set_node_cordon("node-a", True)
    assert service.get_task(running["id"])["status"] == TaskStatus.RUNNING
    next_job = submit(service, "avoid-cordoned-node", 2)  # fills node-b
    assert next_job["node_name"] == "node-b"

    third = submit(service, "queued-due-cordon", 1)
    assert third["status"] == TaskStatus.QUEUED
    service.set_node_cordon("node-a", False)
    promoted = service.get_task(third["id"])
    assert promoted["status"] == TaskStatus.RUNNING
    assert promoted["node_name"] == "node-a"


def test_idempotency_key_prevents_duplicate_creation_and_rejects_payload_mismatch(service):
    payload = TaskCreate(name="retry-safe", gpu_count=2, auto_complete=False)
    first, created_first = service.create_task(payload, "req-001")
    second, created_second = service.create_task(payload, "req-001")
    assert created_first is True and created_second is False
    assert first["id"] == second["id"]

    with pytest.raises(AppError) as exc_info:
        service.create_task(TaskCreate(name="other", gpu_count=1), "req-001")
    assert exc_info.value.code == "IDEMPOTENCY_CONFLICT"


def test_executor_callback_completes_and_promotes_atomically(service, recording_executor):
    first = submit(service, "auto-4", 4, auto=True, duration=45)
    second = submit(service, "auto-next", 4, auto=True, duration=10)
    assert first["status"] == TaskStatus.RUNNING
    assert second["status"] == TaskStatus.QUEUED
    assert recording_executor.started == [(first["id"], 45)]

    recording_executor.fire(first["id"])
    assert service.get_task(first["id"])["status"] == TaskStatus.COMPLETED
    promoted = service.get_task(second["id"])
    assert promoted["status"] == TaskStatus.RUNNING
    assert (promoted["node_name"], promoted["gpu_indices"]) == ("node-a", [0, 1, 2, 3])

    # Late duplicate callback is harmless.
    service.complete_task(first["id"])
    assert service.get_cluster()["summary"]["allocated_gpus"] == 4


def test_cancel_request_model_strips_reason():
    assert CancelRequest(reason="  OOM  ").reason == "OOM"
