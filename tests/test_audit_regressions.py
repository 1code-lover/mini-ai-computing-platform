from __future__ import annotations

import random
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.db import Database
from backend.app.errors import AppError
from backend.app.main import create_app
from backend.app.models import SchedulePolicy, TaskCreate, TaskStatus
from backend.app.service import TaskService, iso_now, parse_iso
from tests.conftest import RecordingExecutor


def test_auto_executor_false_disables_timers_and_recovery_autocomplete(tmp_path: Path):
    db_path = str(tmp_path / "no-auto.db")
    executor1 = RecordingExecutor()
    settings = Settings(database_path=db_path, auto_executor=False)
    service = TaskService(settings, executor1)
    service.startup()
    task, _ = service.create_task(
        TaskCreate(name="manual-due-to-config", gpu_count=2, auto_complete=True, duration_seconds=5)
    )
    assert task["status"] == "RUNNING"
    assert executor1.started == []

    overdue = (parse_iso(iso_now()) - timedelta(hours=2)).isoformat(timespec="microseconds")
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE tasks SET started_at = ? WHERE id = ?", (overdue, task["id"]))

    executor2 = RecordingExecutor()
    restarted = TaskService(settings, executor2)
    restarted.startup()
    try:
        # Global executor disabled means even overdue simulated timers stay manual until explicit action.
        assert restarted.get_task(task["id"])["status"] == "RUNNING"
        assert executor2.started == []
        completed = restarted.complete_task(task["id"])
        assert completed["status"] == "COMPLETED" and completed["gpu_indices"] == []
    finally:
        restarted.shutdown()
        service.shutdown()


def test_timer_callback_after_shutdown_does_not_mutate_database(tmp_path: Path, recording_executor):
    service = TaskService(
        Settings(database_path=str(tmp_path / "shutdown.db"), auto_executor=True), recording_executor
    )
    service.startup()
    task, _ = service.create_task(
        TaskCreate(name="in-flight-callback", gpu_count=1, auto_complete=True, duration_seconds=30)
    )
    callback = recording_executor.callbacks[task["id"]]
    service.shutdown()

    callback(task["id"])
    assert service.get_task(task["id"])["status"] == TaskStatus.RUNNING


def test_concurrent_cold_start_initialization_never_raises_locked_or_duplicates_meta(tmp_path: Path):
    for round_index in range(5):
        db_path = tmp_path / f"cold-start-{round_index}.db"
        workers = 24
        barrier = threading.Barrier(workers)

        def worker(_: int, path: Path = db_path, gate: threading.Barrier = barrier) -> None:
            gate.wait(timeout=5)
            Database(str(path)).initialize()

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(worker, range(workers)))

        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
            assert conn.execute("SELECT COUNT(*) FROM schema_meta").fetchone()[0] == 1
            pk_cols = [row["pk"] for row in conn.execute("PRAGMA table_info(schema_meta)").fetchall()]
            assert 1 in pk_cols
            assert conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0] == 2


def test_legacy_schema_meta_without_primary_key_is_migrated(tmp_path: Path):
    db_path = tmp_path / "legacy-meta.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE schema_meta (version INTEGER NOT NULL)")
        conn.executemany("INSERT INTO schema_meta (version) VALUES (?)", [(1,), (1,)])

    Database(str(db_path)).initialize()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_meta").fetchone()[0] == 1
        assert any(row[5] for row in conn.execute("PRAGMA table_info(schema_meta)").fetchall())
    # Running initialize again after closing prior connections must not reinsert metadata.
    Database(str(db_path)).initialize()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_meta").fetchone()[0] == 1


def test_unknown_json_fields_are_rejected_and_api_root_never_returns_spa(client: TestClient):
    typo = client.post(
        "/api/v1/tasks",
        json={"name": "typo", "gpu_count": 1, "auto_complate": False},
    )
    assert typo.status_code == 422 and typo.json()["error"]["code"] == "VALIDATION_ERROR"
    assert client.get("/api/v1/tasks").json()["total"] == 0
    assert (
        client.patch("/api/v1/cluster/policy", json={"policy": "STRICT_FIFO", "extra": 1}).status_code == 422
    )

    api_root = client.get("/api")
    assert api_root.status_code == 404 and api_root.headers["content-type"].startswith("application/json")
    assert client.get("/api/v1/cluster").headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/v1/cluster").headers["x-frame-options"] == "DENY"


def test_operational_error_classification_and_internal_error_shape(
    tmp_path: Path, recording_executor, monkeypatch
):
    app = create_app(Settings(database_path=str(tmp_path / "errors.db")), recording_executor)
    with TestClient(app, raise_server_exceptions=False) as http:
        target = app.state.service

        def raise_busy():
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(target, "get_cluster", raise_busy)
        busy = http.get("/api/v1/health")
        assert busy.status_code == 503 and busy.json()["error"]["code"] == "DATABASE_BUSY"

        def raise_broken_schema():
            raise sqlite3.OperationalError("no such table: tasks")

        monkeypatch.setattr(target, "get_cluster", raise_broken_schema)
        broken = http.get("/api/v1/health")
        assert broken.status_code == 500 and broken.json()["error"]["code"] == "DATABASE_ERROR"
        assert broken.json()["error"]["details"] is None

        def raise_secret():
            raise RuntimeError("sensitive-internal-detail")

        monkeypatch.setattr(target, "get_cluster", raise_secret)
        internal = http.get("/api/v1/health")
        assert internal.status_code == 500
        assert internal.json()["error"]["code"] == "INTERNAL_ERROR"
        assert "sensitive-internal-detail" not in internal.text


def test_queue_position_query_handles_large_queue_pages(service):
    submit_args = dict(auto_complete=False, duration_seconds=60)
    service.create_task(TaskCreate(name="fill-a", gpu_count=4, **submit_args))
    service.create_task(TaskCreate(name="fill-b", gpu_count=2, **submit_args))
    submitted = []
    for index in range(40):
        task, _ = service.create_task(TaskCreate(name=f"q-{index}", gpu_count=4, **submit_args))
        assert task["status"] == TaskStatus.QUEUED
        submitted.append((task["id"], index + 1))

    first_page, total = service.list_tasks(statuses=[TaskStatus.QUEUED], limit=5, offset=0)
    assert total == 40
    expected_rank = dict(submitted)
    assert all(item["queue_position"] == expected_rank[item["id"]] for item in first_page)
    positions = [item["queue_position"] for item in first_page]
    assert positions == [40, 39, 38, 37, 36]  # API list shows newest in the same status first

    last_page, _ = service.list_tasks(statuses=[TaskStatus.QUEUED], limit=10, offset=35)
    assert [item["queue_position"] for item in last_page] == [5, 4, 3, 2, 1]


def test_randomized_state_machine_preserves_ledger_invariants(tmp_path: Path, recording_executor):
    service = TaskService(Settings(database_path=str(tmp_path / "random.db")), recording_executor)
    service.startup()
    rng = random.Random(20261224)
    ids: list[str] = []
    try:
        for step in range(800):
            action = rng.choice(["create", "complete", "cancel", "callback", "policy", "cordon"])
            try:
                if action == "create":
                    task, _ = service.create_task(
                        TaskCreate(
                            name=f"rand-{step}",
                            gpu_count=rng.randint(1, 4),
                            auto_complete=rng.choice([True, False]),
                            duration_seconds=rng.randint(1, 30),
                        )
                    )
                    ids.append(task["id"])
                elif ids:
                    task_id = rng.choice(ids)
                    if action == "complete":
                        service.complete_task(task_id, expected_version=rng.choice([None, 1, 2, 3]))
                    elif action == "cancel":
                        service.cancel_task(task_id, expected_version=rng.choice([None, 1, 2]))
                    elif action == "callback":
                        if task_id in recording_executor.callbacks:
                            recording_executor.fire(task_id)
                if action == "policy":
                    service.set_policy(rng.choice(list(SchedulePolicy)))
                elif action == "cordon":
                    service.set_node_cordon(rng.choice(["node-a", "node-b"]), rng.choice([True, False]))
            except AppError as exc:
                assert exc.status_code in {404, 409}

            with sqlite3.connect(tmp_path / "random.db") as conn:
                conn.row_factory = sqlite3.Row
                non_running_alloc = conn.execute(
                    "SELECT COUNT(*) FROM tasks t JOIN gpu_allocations a ON t.id = a.task_id "
                    "WHERE t.status != 'RUNNING'"
                ).fetchone()[0]
                assert non_running_alloc == 0
                slots = conn.execute("SELECT node_name, gpu_index, task_id FROM gpu_allocations").fetchall()
                assert len({(s["node_name"], s["gpu_index"]) for s in slots}) == len(slots)
                for task in conn.execute(
                    "SELECT id, gpu_count, node_name FROM tasks WHERE status = 'RUNNING'"
                ).fetchall():
                    held = [
                        s for s in slots if s["task_id"] == task["id"] and s["node_name"] == task["node_name"]
                    ]
                    assert len(held) == task["gpu_count"]
                for node, capacity in (("node-a", 4), ("node-b", 2)):
                    assert sum(1 for s in slots if s["node_name"] == node) <= capacity
    finally:
        service.shutdown()
