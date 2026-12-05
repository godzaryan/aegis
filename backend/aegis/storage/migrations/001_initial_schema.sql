-- Project AEGIS initial SQLite WAL schema (ADR-006).
-- All values updated via parameterized SQL; UTC ISO-8601 timestamps; immutable audit history.

CREATE TABLE IF NOT EXISTS workspace (
    id TEXT PRIMARY KEY,
    root_path TEXT NOT NULL,
    label TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task (
    id TEXT PRIMARY KEY,
    user_intent TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    workspace_id TEXT REFERENCES workspace(id) ON DELETE SET NULL,
    retention_policy TEXT NOT NULL DEFAULT 'standard',
    idempotency_key TEXT UNIQUE,
    cancelled INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    final_report_json TEXT
);

CREATE TABLE IF NOT EXISTS step (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    plan_index INTEGER NOT NULL,
    tool_id TEXT NOT NULL,
    goal TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    request_hash TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    inputs_json TEXT NOT NULL,
    expected_outcomes_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(task_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS approval (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    step_id TEXT,
    action_hash TEXT NOT NULL,
    nonce TEXT NOT NULL UNIQUE,
    scope_json TEXT NOT NULL,
    tool_id TEXT NOT NULL DEFAULT '',
    args_json TEXT NOT NULL DEFAULT '{}',
    decision TEXT,
    status TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS execution (
    id TEXT PRIMARY KEY,
    step_id TEXT NOT NULL,
    task_id TEXT NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    attempt_number INTEGER NOT NULL DEFAULT 0,
    input_hash TEXT NOT NULL,
    before_ref TEXT,
    after_ref TEXT,
    stdout_ref TEXT,
    stderr_ref TEXT,
    screenshot_ref TEXT,
    test_report_ref TEXT,
    result_json TEXT NOT NULL,
    verification_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifact (
    sha256 TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    redaction_class TEXT NOT NULL DEFAULT 'redacted',
    size INTEGER NOT NULL,
    consent_required INTEGER NOT NULL DEFAULT 0,
    retained INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS capability (
    id TEXT PRIMARY KEY,
    tool_id TEXT NOT NULL UNIQUE,
    version TEXT NOT NULL,
    supported_builds_json TEXT NOT NULL,
    adapter TEXT NOT NULL,
    risk TEXT NOT NULL,
    verifier TEXT NOT NULL,
    args_schema_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'supported',
    description TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS repo_index (
    repo_id TEXT NOT NULL,
    commit_hash TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, commit_hash)
);

CREATE TABLE IF NOT EXISTS benchmark_run (
    id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    params_json TEXT NOT NULL,
    hardware_json TEXT NOT NULL,
    task_set TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    csv_ref TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS event (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    event_id INTEGER NOT NULL,
    step_id TEXT,
    schema_version TEXT NOT NULL,
    type TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE(task_id, event_id)
);

CREATE TABLE IF NOT EXISTS job (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE REFERENCES task(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    worker_id TEXT NOT NULL DEFAULT 'single-worker',
    queued_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS checkpoint (
    task_id TEXT PRIMARY KEY REFERENCES task(id) ON DELETE CASCADE,
    snapshot_json TEXT NOT NULL,
    state TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS preference (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'user',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    settings_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_step_task ON step(task_id, plan_index);
CREATE INDEX IF NOT EXISTS idx_event_task ON event(task_id, event_id);
CREATE INDEX IF NOT EXISTS idx_execution_task ON execution(task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_approval_task ON approval(task_id, status);
