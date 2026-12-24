from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend.app.config import Settings
from backend.app.models import TaskCreate
from backend.app.service import TaskService
from tests.conftest import RecordingExecutor


def test_concurrent_submissions_across_service_instances_never_overcommit(tmp_path: Path):
    db_path = str(tmp_path / "shared.db")
    services: list[TaskService] = []
    for _ in range(4):
        svc = TaskService(Settings(database_path=db_path), RecordingExecutor())
        svc.startup()
        services.append(svc)

    try:

        def submit_one(index: int):
            svc = services[index % len(services)]
            return svc.create_task(TaskCreate(name=f"concurrent-{index}", gpu_count=2, auto_complete=False))[
                0
            ]

        with ThreadPoolExecutor(max_workers=16) as pool:
            created = list(pool.map(submit_one, range(40)))

        assert len(created) == 40
        for svc in services:
            cluster = svc.get_cluster()
            assert cluster["summary"]["allocated_gpus"] == 6
            assert cluster["summary"]["running_tasks"] == 3
            assert cluster["summary"]["queued_tasks"] == 37
            for node in cluster["nodes"]:
                assert node["allocated_gpus"] <= node["total_gpus"]
                assert sum(1 for slot in node["slots"] if slot["allocated"]) == node["allocated_gpus"]

        # Race manual completion and cancellation against the same running task IDs.
        running_ids = [task["id"] for task in created if task["status"] == "RUNNING"]
        operations = []
        for index, task_id in enumerate(running_ids * 5):
            if index % 2 == 0:
                operations.append((services[index % 4], "complete", task_id))
            else:
                operations.append((services[index % 4], "cancel", task_id))

        def mutate(item):
            from backend.app.errors import AppError

            svc, action, task_id = item
            try:
                if action == "complete":
                    return svc.complete_task(task_id)
                return svc.cancel_task(task_id)
            except AppError as exc:
                # Racing COMPLETED -> CANCELED or CANCELED -> COMPLETED is a documented 409 conflict.
                if exc.status_code == 409 and exc.code == "INVALID_STATE_TRANSITION":
                    return svc.get_task(task_id)
                raise

        with ThreadPoolExecutor(max_workers=15) as pool:
            final_states = list(pool.map(mutate, operations))

        # Exactly one terminal transition wins per task; every follow-up is idempotent/no-op safe.
        assert all(item["status"] in {"COMPLETED", "CANCELED"} for item in final_states)
        final_cluster = services[0].get_cluster()
        assert final_cluster["summary"]["allocated_gpus"] <= 6
        for node in final_cluster["nodes"]:
            assert node["allocated_gpus"] <= node["total_gpus"]
        _, total_running = services[0].list_tasks(statuses=None, limit=200)
        all_tasks = services[0].list_tasks(limit=200)[0]
        expected_allocated = sum(t["gpu_count"] for t in all_tasks if t["status"] == "RUNNING")
        assert expected_allocated == final_cluster["summary"]["allocated_gpus"]
        assert total_running == 40
    finally:
        for svc in services:
            svc.shutdown()


def test_real_timer_auto_completes_and_promotes_queued_task(tmp_path: Path):
    settings = Settings(database_path=str(tmp_path / "timer.db"))
    svc = TaskService(settings)  # Uses the real MockExecutor.
    svc.startup()
    try:
        first, _ = svc.create_task(
            TaskCreate(name="fast-auto", gpu_count=4, auto_complete=True, duration_seconds=1)
        )
        second, _ = svc.create_task(
            TaskCreate(name="queued-auto", gpu_count=4, auto_complete=True, duration_seconds=1)
        )
        assert first["status"] == "RUNNING" and second["status"] == "QUEUED"

        deadline = time.monotonic() + 4
        promoted = False
        while time.monotonic() < deadline:
            if (
                svc.get_task(first["id"])["status"] == "COMPLETED"
                and svc.get_task(second["id"])["status"] == "RUNNING"
            ):
                promoted = True
                break
            time.sleep(0.05)
        assert promoted, "Expected timer completion and next queued task promotion within timeout"
    finally:
        svc.shutdown()
