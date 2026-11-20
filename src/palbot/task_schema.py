"""任务账本从 070 首版升级时使用的追加表。"""

HANDOFF_SCHEMA = """
CREATE TABLE task_messages (
    message_id TEXT PRIMARY KEY NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    run_id TEXT REFERENCES runs(run_id),
    sequence INTEGER NOT NULL,
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    attachment_refs TEXT NOT NULL,
    question_id TEXT REFERENCES task_reports(report_id),
    event_id TEXT UNIQUE,
    report_id TEXT REFERENCES task_reports(report_id),
    requirement_revision INTEGER,
    target TEXT NOT NULL CHECK (target IN ('secretary', 'worker')),
    history_path TEXT,
    history_id TEXT,
    history_digest TEXT,
    history_written_at TEXT,
    accepted_at TEXT,
    UNIQUE (task_id, sequence)
);
CREATE INDEX task_messages_history ON task_messages(history_id);
CREATE TABLE task_inbox (
    message_id TEXT PRIMARY KEY NOT NULL REFERENCES task_messages(message_id)
);
CREATE TABLE history_handoffs (
    history_id TEXT PRIMARY KEY NOT NULL,
    path TEXT NOT NULL,
    item TEXT NOT NULL
);
CREATE TABLE request_attempts (
    attempt_id TEXT PRIMARY KEY NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('started', 'finished', 'failed', 'cancelled', 'unknown')),
    result_ref TEXT,
    handled_at TEXT
);
CREATE TABLE request_inputs (
    attempt_id TEXT NOT NULL REFERENCES request_attempts(attempt_id),
    message_id TEXT NOT NULL REFERENCES task_messages(message_id),
    position INTEGER NOT NULL,
    PRIMARY KEY (attempt_id, position),
    UNIQUE (attempt_id, message_id)
);
CREATE INDEX request_inputs_message ON request_inputs(message_id);
CREATE TABLE task_effects (
    effect_id TEXT PRIMARY KEY NOT NULL,
    attempt_id TEXT NOT NULL REFERENCES request_attempts(attempt_id),
    call_id TEXT NOT NULL,
    params_digest TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('started', 'finished', 'unknown')),
    result_ref TEXT,
    UNIQUE (attempt_id, call_id)
);
CREATE TABLE task_artifacts (
    artifact_id TEXT PRIMARY KEY NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    requirement_revision INTEGER NOT NULL,
    creator TEXT NOT NULL,
    name TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    FOREIGN KEY (task_id, requirement_revision) REFERENCES task_requirements(task_id, revision)
);
CREATE TABLE task_reports (
    report_id TEXT PRIMARY KEY NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    kind TEXT NOT NULL CHECK (kind IN ('note', 'delivery', 'question', 'stopped')),
    text TEXT NOT NULL,
    requirement_revision INTEGER NOT NULL,
    artifact_ids TEXT NOT NULL,
    params_digest TEXT NOT NULL,
    settled_at TEXT,
    FOREIGN KEY (task_id, requirement_revision) REFERENCES task_requirements(task_id, revision)
);
CREATE UNIQUE INDEX task_terminal_report ON task_reports(run_id) WHERE kind != 'note';
CREATE INDEX task_reports_by_task ON task_reports(task_id);
CREATE TABLE task_deliveries (
    delivery_id TEXT PRIMARY KEY NOT NULL REFERENCES task_reports(report_id),
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    version INTEGER NOT NULL,
    UNIQUE (task_id, version)
);
CREATE TABLE task_outbox (
    outbox_id TEXT PRIMARY KEY NOT NULL,
    source_message_id TEXT UNIQUE REFERENCES task_messages(message_id),
    params_digest TEXT NOT NULL
);
CREATE TABLE task_outbox_parts (
    outbox_id TEXT NOT NULL REFERENCES task_outbox(outbox_id),
    part INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('text', 'file')),
    payload TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending', 'sending', 'sent', 'definite_failure',
                                          'unknown')),
    claim_id TEXT,
    receipt TEXT,
    retry_at REAL,
    PRIMARY KEY (outbox_id, part)
);
"""

APPROVAL_SCHEMA = """
CREATE TABLE worker_approvals (
    request_id TEXT PRIMARY KEY NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    old_run_id TEXT NOT NULL REFERENCES runs(run_id),
    successor_run_id TEXT UNIQUE REFERENCES runs(run_id),
    call_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    params TEXT NOT NULL,
    policy_revision TEXT NOT NULL,
    permission_mode TEXT NOT NULL,
    sandbox_terminal INTEGER NOT NULL,
    expires_at REAL NOT NULL,
    ready_at REAL,
    decision TEXT CHECK (decision IN ('once','reject')),
    consumed_at REAL,
    UNIQUE (old_run_id, call_id),
    UNIQUE (old_run_id)
);
"""

WORKER_SCHEMA = """
CREATE TABLE worker_executions (
    run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
    nonce TEXT NOT NULL,
    repo_key TEXT,
    pid INTEGER,
    stopped INTEGER NOT NULL DEFAULT 0,
    outcome TEXT,
    approval_id TEXT,
    checkpoint_id TEXT,
    revision INTEGER NOT NULL
);
CREATE TABLE worker_jobs (
    run_id TEXT NOT NULL REFERENCES worker_executions(run_id),
    job_id TEXT NOT NULL,
    call_id TEXT NOT NULL,
    pid INTEGER NOT NULL,
    output_path TEXT NOT NULL,
    stopped INTEGER NOT NULL DEFAULT 0,
    exit_code INTEGER,
    summary TEXT,
    PRIMARY KEY (run_id, job_id)
);
CREATE TABLE worker_report_calls (
    report_id TEXT PRIMARY KEY NOT NULL,
    payload TEXT NOT NULL
);
"""

TELEGRAM_TURN_SCHEMA = """
CREATE TABLE telegram_inputs (
    message_id TEXT PRIMARY KEY NOT NULL,
    history_id TEXT,
    history_path TEXT,
    item TEXT,
    history_written_at TEXT
);
CREATE TABLE request_telegram_inputs (
    attempt_id TEXT NOT NULL REFERENCES request_attempts(attempt_id),
    message_id TEXT NOT NULL REFERENCES telegram_inputs(message_id),
    position INTEGER NOT NULL,
    PRIMARY KEY (attempt_id, position),
    UNIQUE (attempt_id, message_id)
);
CREATE VIEW all_request_inputs AS
    SELECT * FROM request_inputs UNION ALL SELECT * FROM request_telegram_inputs;
"""

TELEGRAM_INBOX_SCHEMA = """
CREATE TABLE telegram_cursors (
    scope TEXT PRIMARY KEY NOT NULL,
    next_offset INTEGER NOT NULL,
    recorded_at REAL NOT NULL
);
CREATE TABLE telegram_envelopes (
    scope TEXT NOT NULL,
    update_id INTEGER NOT NULL,
    message_id TEXT UNIQUE REFERENCES telegram_inputs(message_id),
    envelope TEXT NOT NULL,
    state TEXT NOT NULL
        CHECK (state IN ('accepted','preparing','ready','handed','handled','failed')),
    attachments TEXT,
    error TEXT,
    PRIMARY KEY (scope, update_id)
);
"""

RECOVERY_SCHEMA = """
CREATE TABLE recovery_issues (
    kind TEXT NOT NULL,
    reference TEXT NOT NULL,
    task_id TEXT REFERENCES tasks(task_id),
    run_id TEXT REFERENCES runs(run_id),
    detail TEXT NOT NULL,
    PRIMARY KEY (kind, reference)
);
CREATE INDEX recovery_issues_by_task ON recovery_issues(task_id);
"""

OBSERVATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS worker_observations (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES worker_executions(run_id),
    snapshot TEXT NOT NULL,
    active_alert TEXT
);
"""
