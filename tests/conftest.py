from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.service import TaskService


class RecordingExecutor:
    """Deterministic executor test double: tests trigger completion explicitly."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.started: list[tuple[str, float]] = []
        self.callbacks: dict[str, Callable[[str], None]] = {}
        self.canceled: list[str] = []
        self.closed = False

    def start(self, task_id: str, delay_seconds: float, callback: Callable[[str], None]) -> None:
        with self.lock:
            self.started.append((task_id, delay_seconds))
            self.callbacks[task_id] = callback

    def cancel(self, task_id: str) -> None:
        with self.lock:
            self.canceled.append(task_id)
            self.callbacks.pop(task_id, None)

    def shutdown(self) -> None:
        with self.lock:
            self.closed = True
            self.callbacks.clear()

    def fire(self, task_id: str) -> None:
        with self.lock:
            callback = self.callbacks[task_id]
        callback(task_id)


@pytest.fixture
def recording_executor() -> RecordingExecutor:
    return RecordingExecutor()


@pytest.fixture
def service(tmp_path: Path, recording_executor: RecordingExecutor):
    settings = Settings(database_path=str(tmp_path / "service.db"), auto_executor=True)
    svc = TaskService(settings, recording_executor)
    svc.startup()
    yield svc
    svc.shutdown()


@pytest.fixture
def client(tmp_path: Path, recording_executor: RecordingExecutor):
    settings = Settings(database_path=str(tmp_path / "api.db"), auto_executor=True)
    app = create_app(settings, recording_executor)
    with TestClient(app) as test_client:
        test_client.recording_executor = recording_executor  # type: ignore[attr-defined]
        yield test_client
