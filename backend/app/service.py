from __future__ import annotations

import logging
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from . import repository as repo
from .config import Settings
from .db import Database
from .errors import AppError
from .executor import MockExecutor, TaskExecutor
from .models import (
    POLICY_CATALOG,
    SchedulePolicy,
    TaskStatus,
)

logger = logging.getLogger(__name__)


def utc_now_dt() -> datetime:
    return datetime.now(UTC)


def iso_now() -> str:
    return utc_now_dt().isoformat(timespec="microseconds")


def parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class TaskService:
    """Transactional scheduler and task state machine.

    All state transitions, GPU slot reservations, and queue re-scheduling run in a
    single BEGIN IMMEDIATE SQLite transaction. Executor timers are synchronized
    after commit while still holding the in-process service lock.
    """

    def __init__(self, settings: Settings, executor: TaskExecutor | None = None) -> None:
        self.settings = settings
        self.db = Database(settings.database_path)
        self.executor: TaskExecutor = executor or MockExecutor()
        self._lock = threading.RLock()
        self._closed = False

    def startup(self) -> None:
        if self._closed:
            raise RuntimeError("A closed TaskService cannot be restarted; create a new instance.")
        self.db.initialize()
        with self._lock:
            active_timers: list[tuple[str, float]] = []
            with self.db.transaction() as conn:
                now_dt = utc_now_dt()
                now = now_dt.isoformat(timespec="microseconds")
                for row in repo.list_running(conn):
                    started_at = parse_iso(row["started_at"] or row["created_at"])
                    elapsed = (now_dt - started_at).total_seconds()
                    auto_enabled = bool(self.settings.auto_executor and row["auto_complete"])
                    if auto_enabled and elapsed >= row["duration_seconds"]:
                        self._finish_running(
                            conn,
                            row,
                            TaskStatus.COMPLETED,
                            now,
                            "服务重启恢复：模拟执行时间已到，任务完成",
                            event_message=f"任务 {row['name']} 在服务恢复时确认完成并释放资源",
                        )
                    else:
                        if auto_enabled:
                            active_timers.append((row["id"], max(0.05, row["duration_seconds"] - elapsed)))
                        recovery_note = (
                            f"剩余模拟时长 {max(0, round(row['duration_seconds'] - elapsed))}s"
                            if auto_enabled
                            else "等待手动完成"
                        )
                        repo.add_event(
                            conn,
                            task_id=row["id"],
                            event_type="TASK_RECOVERED",
                            from_status=TaskStatus.RUNNING.value,
                            to_status=TaskStatus.RUNNING.value,
                            node_name=row["node_name"],
                            message=f"服务启动恢复运行中任务（{recovery_note}）",
                            created_at=now,
                        )
                starts = self._schedule(conn, now)
            for task_id, remaining in active_timers:
                self.executor.start(task_id, remaining, self._handle_auto_complete)
            self._start_timers(starts)

    def shutdown(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self.executor.shutdown()

    # ------------------------------------------------------------------ tasks
    def create_task(self, payload: Any, idempotency_key: str | None = None) -> tuple[dict[str, Any], bool]:
        key = self._normalize_idempotency_key(idempotency_key)
        now = iso_now()
        starts: list[tuple[str, float]] = []
        with self._lock:
            with self.db.transaction() as conn:
                max_node_gpus = max(n["total_gpus"] for n in repo.list_nodes(conn))
                if payload.gpu_count > max_node_gpus:
                    raise AppError(
                        422,
                        "GPU_COUNT_EXCEEDS_NODE_CAPACITY",
                        f"任务申请 {payload.gpu_count} 卡，但单节点最多只有 {max_node_gpus} 卡；"
                        "本系统不支持跨节点拆分 GPU。",
                        {"max_single_node_gpus": max_node_gpus},
                    )
                if key:
                    existing = repo.get_task_by_idempotency(conn, key)
                    if existing is not None:
                        expected_fields = (
                            payload.name,
                            payload.gpu_count,
                            payload.duration_seconds,
                            payload.auto_complete,
                            payload.command,
                        )
                        actual_fields = (
                            existing["name"],
                            existing["gpu_count"],
                            existing["duration_seconds"],
                            bool(existing["auto_complete"]),
                            existing["command"],
                        )
                        if expected_fields != actual_fields:
                            raise AppError(
                                409,
                                "IDEMPOTENCY_CONFLICT",
                                "同一个 Idempotency-Key 已用于不同的任务参数。",
                            )
                        return self._serialize_one(conn, existing), False

                task_id = str(uuid.uuid4())
                message = "任务已提交，等待调度"
                repo.insert_task(
                    conn,
                    task_id=task_id,
                    name=payload.name,
                    gpu_count=payload.gpu_count,
                    duration_seconds=payload.duration_seconds,
                    auto_complete=payload.auto_complete,
                    command=payload.command,
                    message=message,
                    now=now,
                    idempotency_key=key,
                )
                repo.add_event(
                    conn,
                    task_id=task_id,
                    event_type="TASK_SUBMITTED",
                    to_status=TaskStatus.QUEUED.value,
                    message=f"提交任务 {payload.name}（申请 {payload.gpu_count} 卡，不跨节点拆分）",
                    created_at=now,
                )
                starts = self._schedule(conn, now)
                row = repo.get_task(conn, task_id)
                result = self._serialize_one(conn, row)
            self._start_timers(starts)
            return result, True

    def list_tasks(
        self,
        *,
        statuses: list[TaskStatus] | None = None,
        node: str | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        with self._lock, self.db.reader() as conn:
            rows, total = repo.list_tasks(
                conn,
                statuses=statuses,
                node=node,
                query=query.strip() if query else None,
                limit=limit,
                offset=offset,
            )
            return self._serialize_many(conn, rows), total

    def get_task(self, task_id: str) -> dict[str, Any]:
        with self._lock, self.db.reader() as conn:
            row = repo.get_task(conn, task_id)
            if row is None:
                raise AppError(404, "TASK_NOT_FOUND", "任务不存在。")
            return self._serialize_one(conn, row)

    def complete_task(
        self,
        task_id: str,
        *,
        expected_version: int | None = None,
        source: str = "manual",
    ) -> dict[str, Any]:
        now = iso_now()
        with self._lock:
            with self.db.transaction() as conn:
                row = repo.get_task(conn, task_id)
                if row is None:
                    raise AppError(404, "TASK_NOT_FOUND", "任务不存在。")
                if row["status"] == TaskStatus.COMPLETED.value:
                    return self._serialize_one(conn, row)
                if row["status"] != TaskStatus.RUNNING.value:
                    raise AppError(
                        409,
                        "INVALID_STATE_TRANSITION",
                        f"只有 RUNNING 状态的任务可以完成，当前状态为 {row['status']}。",
                    )
                self._check_version(row, expected_version)
                actor_label = "自动执行器" if source == "executor" else "手动操作"
                self._finish_running(
                    conn,
                    row,
                    TaskStatus.COMPLETED,
                    now,
                    "模拟执行完成，GPU 资源已释放",
                    event_message=f"任务完成（{actor_label}），释放 GPU 资源",
                )
                starts = self._schedule(conn, now)
                updated = repo.get_task(conn, task_id)
                result = self._serialize_one(conn, updated)
            self.executor.cancel(task_id)
            self._start_timers(starts)
            return result

    def cancel_task(
        self,
        task_id: str,
        *,
        expected_version: int | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        now = iso_now()
        with self._lock:
            with self.db.transaction() as conn:
                row = repo.get_task(conn, task_id)
                if row is None:
                    raise AppError(404, "TASK_NOT_FOUND", "任务不存在。")
                if row["status"] == TaskStatus.CANCELED.value:
                    return self._serialize_one(conn, row)
                if row["status"] == TaskStatus.COMPLETED.value:
                    raise AppError(409, "INVALID_STATE_TRANSITION", "已完成的任务不能取消。")
                self._check_version(row, expected_version)
                previous = row["status"]
                self._finish_running(
                    conn,
                    row,
                    TaskStatus.CANCELED,
                    now,
                    f"任务已取消（{reason}）" if reason else "任务已取消，资源已释放",
                    event_message=f"取消{('运行中' if previous == 'RUNNING' else '排队中')}任务"
                    f"{f'：{reason}' if reason else ''}",
                )
                starts = self._schedule(conn, now)
                updated = repo.get_task(conn, task_id)
                result = self._serialize_one(conn, updated)
            self.executor.cancel(task_id)
            self._start_timers(starts)
            return result

    # ---------------------------------------------------------------- cluster
    def get_cluster(self) -> dict[str, Any]:
        with self._lock, self.db.reader() as conn:
            return self._cluster_from_conn(conn)

    def set_policy(self, policy: SchedulePolicy) -> dict[str, Any]:
        now = iso_now()
        with self._lock:
            with self.db.transaction() as conn:
                old_value = repo.get_setting(conn, "schedule_policy", SchedulePolicy.BEST_FIT_BACKFILL.value)
                if old_value != policy.value:
                    repo.set_setting(conn, "schedule_policy", policy.value)
                    repo.add_event(
                        conn,
                        event_type="POLICY_CHANGED",
                        from_status=None,
                        to_status=None,
                        message=f"调度策略从 {old_value} 切换为 {policy.value}",
                        created_at=now,
                    )
                    starts = self._schedule(conn, now)
                else:
                    starts = []
            self._start_timers(starts)
            return self.get_cluster()

    def set_node_cordon(self, node_name: str, cordoned: bool) -> dict[str, Any]:
        now = iso_now()
        with self._lock:
            with self.db.transaction() as conn:
                node = repo.get_node(conn, node_name)
                if node is None:
                    raise AppError(404, "NODE_NOT_FOUND", f"节点 {node_name} 不存在。")
                changed = bool(node["cordoned"]) != cordoned
                if changed:
                    repo.set_node_cordon(conn, node_name, cordoned)
                    repo.add_event(
                        conn,
                        event_type="NODE_CORDONED" if cordoned else "NODE_UNCORDONED",
                        node_name=node_name,
                        message=(
                            f"节点 {node_name} 已隔离（cordon）：保留现有任务，不再分配新任务"
                            if cordoned
                            else f"节点 {node_name} 已恢复调度"
                        ),
                        created_at=now,
                    )
                    starts = self._schedule(conn, now)
                else:
                    starts = []
            self._start_timers(starts)
            return self.get_cluster()

    def list_events(self, *, limit: int = 50, task_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self.db.reader() as conn:
            rows = repo.list_events(conn, limit=limit, task_id=task_id)
            return [
                {
                    "id": row["id"],
                    "task_id": row["task_id"],
                    "task_name": row["task_name"],
                    "event_type": row["event_type"],
                    "from_status": row["from_status"],
                    "to_status": row["to_status"],
                    "node_name": row["node_name"],
                    "message": row["message"],
                    "created_at": row["created_at"],
                }
                for row in rows
            ]

    # --------------------------------------------------------------- internal
    def _handle_auto_complete(self, task_id: str) -> None:
        with self._lock:
            if self._closed:
                return
            self._complete_after_timer_callback(task_id)

    def _complete_after_timer_callback(self, task_id: str) -> None:
        try:
            self.complete_task(task_id, source="executor")
        except AppError as exc:
            if exc.status_code not in {404, 409}:
                logger.warning("Auto completion failed for %s: %s", task_id, exc.message)
        except Exception:
            logger.exception("Unexpected error completing simulated task %s", task_id)

    def _start_timers(self, starts: list[tuple[str, float]]) -> None:
        if not self.settings.auto_executor:
            return
        for task_id, duration in starts:
            self.executor.start(task_id, duration, self._handle_auto_complete)

    def _schedule(self, conn: sqlite3.Connection, now: str) -> list[tuple[str, float]]:
        policy = SchedulePolicy(
            repo.get_setting(conn, "schedule_policy", SchedulePolicy.BEST_FIT_BACKFILL.value)
        )
        nodes = repo.list_nodes(conn)
        used_by_node = repo.used_indices_by_node(conn)
        for node in nodes:
            used_by_node.setdefault(node["name"], set())

        starts: list[tuple[str, float]] = []
        for task in repo.list_queued(conn):
            feasible: list[tuple[int, str, list[int]]] = []
            for node in nodes:
                if node["cordoned"]:
                    continue
                used = used_by_node[node["name"]]
                free_indices = [i for i in range(node["total_gpus"]) if i not in used]
                if len(free_indices) >= task["gpu_count"]:
                    residual = len(free_indices) - task["gpu_count"]
                    feasible.append((residual, node["name"], free_indices[: task["gpu_count"]]))

            if not feasible:
                if policy == SchedulePolicy.STRICT_FIFO:
                    # Strict FIFO intentionally stops at the first unschedulable head.
                    break
                # Backfill: keep scanning smaller tasks that fit remaining single-node slots.
                continue

            _, node_name, chosen = min(feasible, key=lambda item: (item[0], item[1]))
            repo.mark_running(conn, task["id"], node_name, chosen, now)
            repo.insert_allocations(conn, task["id"], node_name, chosen, now)
            used_by_node[node_name].update(chosen)
            gpu_text = "、".join(str(i) for i in chosen)
            repo.add_event(
                conn,
                task_id=task["id"],
                event_type="TASK_SCHEDULED",
                from_status=TaskStatus.QUEUED.value,
                to_status=TaskStatus.RUNNING.value,
                node_name=node_name,
                message=f"调度到 {node_name}（GPU {gpu_text}），策略 {policy.value}",
                created_at=now,
            )
            if task["auto_complete"]:
                starts.append((task["id"], task["duration_seconds"]))
        return starts

    def _finish_running(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        target: TaskStatus,
        now: str,
        task_message: str,
        event_message: str,
    ) -> None:
        previous = row["status"]
        released = repo.delete_allocations(conn, row["id"])
        repo.mark_terminal(conn, row["id"], target, now, task_message)
        repo.add_event(
            conn,
            task_id=row["id"],
            event_type="TASK_COMPLETED" if target == TaskStatus.COMPLETED else "TASK_CANCELED",
            from_status=previous,
            to_status=target.value,
            node_name=row["node_name"],
            message=f"{event_message}（释放 {released} 张 GPU）",
            created_at=now,
        )

    def _cluster_from_conn(self, conn: sqlite3.Connection) -> dict[str, Any]:
        allocations = repo.list_allocations(conn)
        by_node: dict[str, list[sqlite3.Row]] = {}
        for alloc in allocations:
            by_node.setdefault(alloc["node_name"], []).append(alloc)

        node_items: list[dict[str, Any]] = []
        total_gpus = allocated_gpus = available_gpus = cordoned_gpus = 0
        for node in repo.list_nodes(conn):
            node_allocs = {row["gpu_index"]: row for row in by_node.get(node["name"], [])}
            cordoned = bool(node["cordoned"])
            slots = []
            for index in range(node["total_gpus"]):
                alloc = node_allocs.get(index)
                slots.append(
                    {
                        "index": index,
                        "allocated": alloc is not None,
                        "task_id": alloc["task_id"] if alloc else None,
                        "task_name": alloc["task_name"] if alloc else None,
                    }
                )
            allocated = len(node_allocs)
            free = node["total_gpus"] - allocated
            node_items.append(
                {
                    "name": node["name"],
                    "total_gpus": node["total_gpus"],
                    "allocated_gpus": allocated,
                    "free_gpus": free,
                    "available_gpus": 0 if cordoned else free,
                    "cordoned": cordoned,
                    "slots": slots,
                }
            )
            total_gpus += node["total_gpus"]
            allocated_gpus += allocated
            available_gpus += 0 if cordoned else free
            cordoned_gpus += node["total_gpus"] if cordoned else 0

        counts = repo.status_counts(conn)
        policy_value = SchedulePolicy(
            repo.get_setting(conn, "schedule_policy", SchedulePolicy.BEST_FIT_BACKFILL.value)
        )
        return {
            "nodes": node_items,
            "summary": {
                "total_gpus": total_gpus,
                "allocated_gpus": allocated_gpus,
                "free_gpus": total_gpus - allocated_gpus,
                "available_gpus": available_gpus,
                "cordoned_gpus": cordoned_gpus,
                "utilization": round(allocated_gpus / total_gpus, 4) if total_gpus else 0.0,
                "queued_tasks": counts.get(TaskStatus.QUEUED.value, 0),
                "running_tasks": counts.get(TaskStatus.RUNNING.value, 0),
                "completed_tasks": counts.get(TaskStatus.COMPLETED.value, 0),
                "canceled_tasks": counts.get(TaskStatus.CANCELED.value, 0),
            },
            "policy": policy_value,
            "policies": [
                {"value": p, "label": label, "description": description}
                for p, (label, description) in POLICY_CATALOG.items()
            ],
            "updated_at": iso_now(),
        }

    def _serialize_one(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        return self._serialize_many(conn, [row])[0]

    def _serialize_many(self, conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
        indices_map = repo.allocation_indices_by_task(conn, [row["id"] for row in rows])
        queued_ids = [row["id"] for row in rows if row["status"] == TaskStatus.QUEUED.value]
        queue_positions = repo.queue_positions_for(conn, queued_ids)
        policy = SchedulePolicy(
            repo.get_setting(conn, "schedule_policy", SchedulePolicy.BEST_FIT_BACKFILL.value)
        )

        node_availability: list[int] = []
        if any(row["status"] == TaskStatus.QUEUED.value for row in rows):
            used = repo.used_indices_by_node(conn)
            node_availability = [
                node["total_gpus"] - len(used.get(node["name"], set()))
                for node in repo.list_nodes(conn)
                if not node["cordoned"]
            ]
        max_available = max(node_availability, default=0)

        items: list[dict[str, Any]] = []
        for row in rows:
            status = TaskStatus(row["status"])
            position = queue_positions.get(row["id"])
            queue_reason = None
            if status == TaskStatus.QUEUED:
                if max_available < row["gpu_count"]:
                    queue_reason = (
                        f"单节点空闲不足：需求 {row['gpu_count']} 卡，"
                        f"当前非隔离节点最大空闲 {max_available} 卡"
                    )
                elif policy == SchedulePolicy.STRICT_FIFO and position and position > 1:
                    queue_reason = f"严格 FIFO 排队第 {position} 位（受前方队首任务阻塞）"
                else:
                    queue_reason = f"队列第 {position} 位，等待调度器触发"
            items.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "gpu_count": row["gpu_count"],
                    "status": status,
                    "node_name": row["node_name"],
                    "gpu_indices": indices_map.get(row["id"], []),
                    "duration_seconds": row["duration_seconds"],
                    "auto_complete": bool(row["auto_complete"]),
                    "command": row["command"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "started_at": row["started_at"],
                    "finished_at": row["finished_at"],
                    "version": row["version"],
                    "message": row["message"],
                    "queue_position": position,
                    "queue_reason": queue_reason,
                }
            )
        return items

    @staticmethod
    def _check_version(row: sqlite3.Row, expected_version: int | None) -> None:
        if expected_version is not None and row["version"] != expected_version:
            message = (
                f"任务已被其他操作更新（当前版本 {row['version']}，"
                f"请求版本 {expected_version}），请刷新后重试。"
            )
            raise AppError(409, "VERSION_CONFLICT", message)

    @staticmethod
    def _normalize_idempotency_key(key: str | None) -> str | None:
        if key is None:
            return None
        cleaned = key.strip()
        if not cleaned:
            return None
        if len(cleaned) > 128 or any(ord(ch) < 33 for ch in cleaned):
            raise AppError(422, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key 须为 1-128 位可打印非空白字符。")
        return cleaned
