CREATE TABLE IF NOT EXISTS schema_meta (
    version INTEGER NOT NULL
);

INSERT INTO schema_meta (version)
SELECT 1
WHERE NOT EXISTS (SELECT 1 FROM schema_meta);

CREATE TABLE IF NOT EXISTS nodes (
    name TEXT PRIMARY KEY,
    total_gpus INTEGER NOT NULL CHECK (total_gpus > 0),
    cordoned INTEGER NOT NULL DEFAULT 0 CHECK (cordoned IN (0, 1))
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    gpu_count INTEGER NOT NULL CHECK (gpu_count > 0),
    status TEXT NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'CANCELED')),
    node_name TEXT REFERENCES nodes (name),
    duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
    auto_complete INTEGER NOT NULL DEFAULT 1 CHECK (auto_complete IN (0, 1)),
    command TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    idempotency_key TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_idempotency
    ON tasks (idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_tasks_status_seq ON tasks (status, seq);
CREATE INDEX IF NOT EXISTS idx_tasks_node_status ON tasks (node_name, status);

CREATE TABLE IF NOT EXISTS gpu_allocations (
    node_name TEXT NOT NULL,
    gpu_index INTEGER NOT NULL CHECK (gpu_index >= 0),
    task_id TEXT NOT NULL REFERENCES tasks (id),
    allocated_at TEXT NOT NULL,
    PRIMARY KEY (node_name, gpu_index),
    FOREIGN KEY (node_name) REFERENCES nodes (name)
);

CREATE INDEX IF NOT EXISTS idx_allocations_task ON gpu_allocations (task_id);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT REFERENCES tasks (id),
    event_type TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT,
    node_name TEXT,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_id_desc ON events (id DESC);
CREATE INDEX IF NOT EXISTS idx_events_task_id ON events (task_id, id DESC);
