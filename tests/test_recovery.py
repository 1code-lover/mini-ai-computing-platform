from __future__ import annotations

import sqlite3
from datetime import timedelta
from pathlib import Path

from backend.app.config import Settings
from backend.app.models import TaskCreate
from backend.app.service import TaskService, iso_now, parse_iso
from tests.conftest import RecordingExecutor


def test_startup_recovers_unexpired_timers_and_reconciles_expired_jobs(tmp_path: Path):
    db_path = str(tmp_path / "recovery.db")
    executor1 = RecordingExecutor()
    first_service = TaskService(Settings(database_path=db_path), executor1)
    first_service.startup()

    running, _ = first_service.create_task(
        TaskCreate(name="long-train", gpu_count=4, auto_complete=True, duration_seconds=120)
    )
    on_node_b, _ = first_service.create_task(
        TaskCreate(name="node-b-expired", gpu_count=2, auto_complete=True, duration_seconds=30)
    )
    queued, _ = first_service.create_task(
        TaskCreate(name="queued-when-full", gpu_count=2, auto_complete=True, duration_seconds=20)
    )
    assert running["node_name"] == "node-a"
    assert on_node_b["node_name"] == "node-b"
    assert queued["status"] == "QUEUED"

    now_dt = parse_iso(iso_now())
    past_started = (now_dt - timedelta(seconds=100)).isoformat(timespec="microseconds")
    overdue_started = (now_dt - timedelta(hours=1)).isoformat(timespec="microseconds")
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE tasks SET started_at = ? WHERE id = ?", (past_started, running["id"]))
        conn.execute("UPDATE tasks SET started_at = ? WHERE id = ?", (overdue_started, on_node_b["id"]))

    # Shutdown cancels local timers only; database intentionally retains RUNNING rows for recovery testing.
    first_service.shutdown()

    executor2 = RecordingExecutor()
    restarted = TaskService(Settings(database_path=db_path), executor2)
    restarted.startup()
    try:
        assert restarted.get_task(on_node_b["id"])["status"] == "COMPLETED"
        assert restarted.get_task(queued["id"])["status"] == "RUNNING"
        assert restarted.get_task(queued["id"])["node_name"] == "node-b"
        restored_running = restarted.get_task(running["id"])
        assert restored_running["status"] == "RUNNING"
        remaining_delays = [delay for task_id, delay in executor2.started if task_id == running["id"]]
        assert len(remaining_delays) == 1 and 15 < remaining_delays[0] <= 20
    finally:
        restarted.shutdown()
