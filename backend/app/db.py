from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .models import SchedulePolicy

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def is_sqlite_lock_error(exc: sqlite3.OperationalError) -> bool:
    message = str(exc).lower()
    return "locked" in message or "busy" in message


class Database:
    """Small SQLite helper with explicit transactions, WAL and retry-safe cold start."""

    def __init__(self, path: str) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        # Do not override synchronous here: SQLite defaults to FULL, which is safer for a resource ledger.
        return conn

    def initialize(self) -> None:
        """Initialize schema and seed rows safely across concurrent processes.

        PRAGMA journal_mode=WAL and executescript run outside explicit transactions in
        SQLite, so two cold starters can transiently race before BEGIN IMMEDIATE.
        A bounded retry on lock/busy errors handles both that window and first WAL switch.
        """
        if self.path != ":memory:":
            Path(self.path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        deadline = time.monotonic() + 15.0
        attempt = 0
        while True:
            conn = self.connect()
            try:
                mode_row = conn.execute("PRAGMA journal_mode = WAL").fetchone()
                if mode_row is not None and str(mode_row[0]).lower() != "wal":
                    raise RuntimeError(f"Failed to enable WAL journal mode: {mode_row[0]}")
                conn.executescript(schema_sql)
                conn.execute("BEGIN IMMEDIATE")
                self._migrate_schema_meta(conn)
                conn.execute("INSERT OR IGNORE INTO schema_meta (version) VALUES (1)")
                conn.executemany(
                    "INSERT INTO nodes (name, total_gpus, cordoned) VALUES (?, ?, 0) "
                    "ON CONFLICT(name) DO NOTHING",
                    [("node-a", 4), ("node-b", 2)],
                )
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('schedule_policy', ?) "
                    "ON CONFLICT(key) DO NOTHING",
                    (SchedulePolicy.BEST_FIT_BACKFILL.value,),
                )
                conn.commit()
                return
            except sqlite3.OperationalError as exc:
                if conn.in_transaction:
                    conn.rollback()
                if not is_sqlite_lock_error(exc) or time.monotonic() >= deadline:
                    raise
                attempt += 1
                time.sleep(min(0.02 * (2 ** min(attempt, 4)), 0.25))
            finally:
                conn.close()

    @staticmethod
    def _migrate_schema_meta(conn: sqlite3.Connection) -> None:
        """Upgrade v1.0 schema_meta tables that lacked a primary key."""

        columns = conn.execute("PRAGMA table_info(schema_meta)").fetchall()
        version_col = next((row for row in columns if row["name"] == "version"), None)
        if version_col is None:
            raise RuntimeError("schema_meta is missing version column")
        if version_col["pk"]:
            return
        conn.execute("ALTER TABLE schema_meta RENAME TO schema_meta_legacy")
        conn.execute("CREATE TABLE schema_meta (version INTEGER PRIMARY KEY CHECK (version = 1))")
        conn.execute("INSERT OR IGNORE INTO schema_meta (version) VALUES (1)")
        conn.execute("DROP TABLE schema_meta_legacy")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            # Write transactions are serialized by SQLite's write lock; busy_timeout handles contention.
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
