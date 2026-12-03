-- Schema extracted from 5d638c2673aa1225c0b0c909615cf440389a7dcd (v1 creation plus v2/v3 migrations and chat tables).
BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    knowledge_base_id TEXT NOT NULL,
    operation TEXT NOT NULL CHECK (
        operation IN ('init', 'query', 'ingest', 'update', 'lint')
    ),
    idempotency_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    request_json TEXT NOT NULL,
    config_snapshot_json TEXT NOT NULL,
    execution_status TEXT NOT NULL CHECK (
        execution_status IN (
            'queued', 'starting', 'running', 'cancel_requested',
            'completed', 'failed', 'cancelled', 'interrupted'
        )
    ),
    stage TEXT NOT NULL,
    outcome TEXT CHECK (
        outcome IS NULL OR outcome IN ('PASS', 'PARTIAL', 'BLOCKED', 'FAIL')
    ),
    change_id TEXT,
    change_status TEXT,
    review_execution_status TEXT CHECK (
        review_execution_status IS NULL OR review_execution_status IN (
            'NOT_RUN', 'RUNNING', 'COMPLETED', 'INVALID'
        )
    ),
    review_decision TEXT CHECK (
        review_decision IS NULL OR review_decision IN ('PASS', 'REVISE', 'REJECT')
    ),
    human_decision_ref TEXT,
    publication_ref TEXT,
    cancel_requested_at TEXT,
    lease_owner TEXT,
    lease_expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    UNIQUE (knowledge_base_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_runs_status_created
    ON runs (execution_status, created_at);

CREATE TABLE IF NOT EXISTS run_events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    cursor INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    stage TEXT NOT NULL,
    level TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (run_id, cursor)
);

CREATE INDEX IF NOT EXISTS idx_run_events_run_cursor
    ON run_events (run_id, cursor);

PRAGMA user_version = 1;
COMMIT;

ALTER TABLE runs ADD COLUMN workspace_state TEXT;
ALTER TABLE runs ADD COLUMN workspace_ref TEXT;
ALTER TABLE runs ADD COLUMN workspace_plan_json TEXT;
ALTER TABLE runs ADD COLUMN query_result_json TEXT;
CREATE TABLE query_workers (worker_id TEXT PRIMARY KEY, expires_at TEXT NOT NULL);
CREATE TABLE chat_sessions (
    chat_id TEXT PRIMARY KEY, knowledge_base_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE chat_turns (
    run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
    chat_id TEXT NOT NULL REFERENCES chat_sessions(chat_id),
    turn INTEGER NOT NULL, acp_session_id TEXT, cwd TEXT,
    preview TEXT NOT NULL DEFAULT '', UNIQUE(chat_id, turn)
);
CREATE INDEX idx_chat_kb ON chat_sessions(knowledge_base_id, created_at);
PRAGMA user_version = 3;
