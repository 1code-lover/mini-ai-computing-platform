from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Iterable

from .models import TaskStatus


def get_setting(conn: sqlite3.Connection, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def list_nodes(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT name, total_gpus, cordoned FROM nodes ORDER BY name").fetchall()


def get_node(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute("SELECT name, total_gpus, cordoned FROM nodes WHERE name = ?", (name,)).fetchone()


def set_node_cordon(conn: sqlite3.Connection, name: str, cordoned: bool) -> int:
    cur = conn.execute("UPDATE nodes SET cordoned = ? WHERE name = ?", (int(cordoned), name))
    return cur.rowcount


def list_allocations(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT a.node_name, a.gpu_index, a.task_id, t.name AS task_name "
        "FROM gpu_allocations a JOIN tasks t ON t.id = a.task_id "
        "ORDER BY a.node_name, a.gpu_index"
    ).fetchall()


def allocation_indices_by_task(conn: sqlite3.Connection, task_ids: Iterable[str]) -> dict[str, list[int]]:
    ids = list(task_ids)
    result: dict[str, list[int]] = {task_id: [] for task_id in ids}
    if not ids:
        return result
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT task_id, gpu_index FROM gpu_allocations WHERE task_id IN ({placeholders}) "
        "ORDER BY node_name, gpu_index",
        ids,
    ).fetchall()
    for row in rows:
        result[row["task_id"]].append(row["gpu_index"])
    return result


def list_tasks(
    conn: sqlite3.Connection,
    *,
    statuses: list[TaskStatus] | None = None,
    node: str | None = None,
    query: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[sqlite3.Row], int]:
    clauses: list[str] = []
    params: list[object] = []
    if statuses:
        placeholders = ",".join("?" for _ in statuses)
        clauses.append(f"status IN ({placeholders})")
        params.extend(s.value for s in statuses)
    if node:
        clauses.append("node_name = ?")
        params.append(node)
    if query:
        clauses.append("(name LIKE ? OR id LIKE ?)")
        like = f"%{query}%"
        params.extend([like, like])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total = conn.execute(f"SELECT COUNT(*) AS c FROM tasks {where}", params).fetchone()["c"]
    rows = conn.execute(
        f"SELECT * FROM tasks {where} "
        "ORDER BY CASE status WHEN 'RUNNING' THEN 0 WHEN 'QUEUED' THEN 1 ELSE 2 END, seq DESC "
        "LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return rows, total


def list_queued(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM tasks WHERE status = 'QUEUED' ORDER BY seq ASC").fetchall()


def queue_positions_for(conn: sqlite3.Connection, task_ids: Iterable[str]) -> dict[str, int]:
    """Return 1-based queue positions only for requested task IDs (no full queue rows)."""

    ids = list(dict.fromkeys(task_ids))
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        "WITH ranked AS ("
        "  SELECT id, ROW_NUMBER() OVER (ORDER BY seq ASC) AS pos FROM tasks WHERE status = 'QUEUED'"
        f") SELECT id, pos FROM ranked WHERE id IN ({placeholders})",
        ids,
    ).fetchall()
    return {row["id"]: int(row["pos"]) for row in rows}


def list_running(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM tasks WHERE status = 'RUNNING' ORDER BY seq ASC").fetchall()


def status_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT status, COUNT(*) AS c FROM tasks GROUP BY status").fetchall()
    return {row["status"]: row["c"] for row in rows}


def get_task(conn: sqlite3.Connection, task_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()


def get_task_by_idempotency(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM tasks WHERE idempotency_key = ?", (key,)).fetchone()


def insert_task(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    name: str,
    gpu_count: int,
    duration_seconds: int,
    auto_complete: bool,
    command: str,
    message: str,
    now: str,
    idempotency_key: str | None,
) -> None:
    conn.execute(
        "INSERT INTO tasks "
        "(id, name, gpu_count, status, node_name, duration_seconds, auto_complete, command, "
        "message, created_at, updated_at, version, idempotency_key) "
        "VALUES (?, ?, ?, 'QUEUED', NULL, ?, ?, ?, ?, ?, ?, 1, ?)",
        (
            task_id,
            name,
            gpu_count,
            duration_seconds,
            int(auto_complete),
            command,
            message,
            now,
            now,
            idempotency_key,
        ),
    )


def mark_running(
    conn: sqlite3.Connection, task_id: str, node_name: str, indices: list[int], now: str
) -> None:
    gpu_text = "、".join(str(i) for i in indices)
    cur = conn.execute(
        "UPDATE tasks SET status = 'RUNNING', node_name = ?, started_at = ?, finished_at = NULL, "
        "updated_at = ?, message = ?, version = version + 1 WHERE id = ? AND status = 'QUEUED'",
        (node_name, now, now, f"已分配 {node_name} 的 GPU {gpu_text}", task_id),
    )
    if cur.rowcount != 1:
        raise RuntimeError(f"Concurrent task state change detected for {task_id}")


def mark_terminal(
    conn: sqlite3.Connection,
    task_id: str,
    target: TaskStatus,
    now: str,
    message: str,
) -> None:
    cur = conn.execute(
        "UPDATE tasks SET status = ?, finished_at = ?, updated_at = ?, message = ?, "
        "version = version + 1 WHERE id = ? AND status IN ('QUEUED', 'RUNNING')",
        (target.value, now, now, message, task_id),
    )
    if cur.rowcount != 1:
        raise RuntimeError(f"Concurrent task state change detected for {task_id}")


def insert_allocations(
    conn: sqlite3.Connection,
    task_id: str,
    node_name: str,
    indices: list[int],
    now: str,
) -> None:
    # PRIMARY KEY (node_name, gpu_index) is the final hard guard against GPU double allocation.
    conn.executemany(
        "INSERT INTO gpu_allocations (node_name, gpu_index, task_id, allocated_at) VALUES (?, ?, ?, ?)",
        [(node_name, index, task_id, now) for index in indices],
    )


def delete_allocations(conn: sqlite3.Connection, task_id: str) -> int:
    cur = conn.execute("DELETE FROM gpu_allocations WHERE task_id = ?", (task_id,))
    return cur.rowcount


def add_event(
    conn: sqlite3.Connection,
    *,
    event_type: str,
    message: str,
    created_at: str,
    task_id: str | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
    node_name: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO events "
        "(task_id, event_type, from_status, to_status, node_name, message, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (task_id, event_type, from_status, to_status, node_name, message, created_at),
    )


def list_events(
    conn: sqlite3.Connection,
    *,
    limit: int = 50,
    task_id: str | None = None,
) -> list[sqlite3.Row]:
    where = "WHERE e.task_id = ?" if task_id else ""
    params: list[object] = [task_id] if task_id else []
    params.append(limit)
    return conn.execute(
        "SELECT e.*, t.name AS task_name FROM events e "
        f"LEFT JOIN tasks t ON t.id = e.task_id {where} ORDER BY e.id DESC LIMIT ?",
        params,
    ).fetchall()


def used_indices_by_node(conn: sqlite3.Connection) -> dict[str, set[int]]:
    used: dict[str, set[int]] = defaultdict(set)
    for row in conn.execute("SELECT node_name, gpu_index FROM gpu_allocations").fetchall():
        used[row["node_name"]].add(row["gpu_index"])
    return used
