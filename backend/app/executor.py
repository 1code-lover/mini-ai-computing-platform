from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Protocol


class TaskExecutor(Protocol):
    def start(self, task_id: str, delay_seconds: float, callback: Callable[[str], None]) -> None:
        """Start (or replace) a simulated execution timer."""

    def cancel(self, task_id: str) -> None:
        """Stop a simulated execution timer without firing its callback."""

    def shutdown(self) -> None:
        """Cancel all active timers and release resources."""


class MockExecutor:
    """Daemon timer based lifecycle simulator; never runs real GPU workloads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._timers: dict[str, tuple[object, threading.Timer]] = {}
        self._closed = False

    def start(self, task_id: str, delay_seconds: float, callback: Callable[[str], None]) -> None:
        token = object()

        def runner() -> None:
            with self._lock:
                current = self._timers.get(task_id)
                if current is None or current[0] is not token:
                    return
                self._timers.pop(task_id, None)
            # Never call back into TaskService while holding the executor lock.
            callback(task_id)

        timer = threading.Timer(max(0.05, float(delay_seconds)), runner)
        timer.daemon = True
        with self._lock:
            if self._closed:
                return
            previous = self._timers.pop(task_id, None)
            self._timers[task_id] = (token, timer)
        if previous is not None:
            previous[1].cancel()
        timer.start()

    def cancel(self, task_id: str) -> None:
        with self._lock:
            entry = self._timers.pop(task_id, None)
        if entry is not None:
            entry[1].cancel()

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            entries = list(self._timers.values())
            self._timers.clear()
        for _, timer in entries:
            timer.cancel()
