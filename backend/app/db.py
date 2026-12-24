from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .models import SchedulePolicy

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Database:
    """Small SQLite helper with explicit transactions and WAL enabled."""

    def __init__(self, path: str) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        return conn

    def initialize(self) -> None:
        if self.path != ":memory:":
            Path(self.path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            conn.execute("BEGIN IMMEDIATE")
            conn.executemany(
                "INSERT INTO nodes (name, total_gpus, cordoned) VALUES (?, ?, 0) "
                "ON CONFLICT(name) DO NOTHING",
                [("node-a", 4), ("node-b", 2)],
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('schedule_policy', ?) ON CONFLICT(key) DO NOTHING",
                (SchedulePolicy.BEST_FIT_BACKFILL.value,),
            )
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            # Write transactions are serialized by SQLite's RESERVED/EXCLUSIVE lock.
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def reader(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()
