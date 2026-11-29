"""V1 五表的 SQLite 结构与状态约束。"""

V1_SCHEMA_VERSION = 13
ACTIVE_RUN_STATES = "'starting','running','finishing','stopping','unconfirmed'"
TERMINAL_RUN_STATES = "'completed','failed','stopped'"
ACTIVE_JOB_STATES = "'starting','running','stopping','unconfirmed'"

# 旧结构独立冻结，避免后续状态枚举变化影响此版本的迁移校验。
V1_SCHEMA_V10 = """
CREATE TABLE tasks (
    task_id TEXT PRIMARY KEY NOT NULL,
    sub_id TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    description TEXT NOT NULL CHECK (length(trim(description)) > 0),
    task_dir TEXT NOT NULL UNIQUE,
    repo_path TEXT,
    repo_key TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((repo_path IS NULL) = (repo_key IS NULL))
);
CREATE TABLE task_runs (
    run_id TEXT PRIMARY KEY NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    status TEXT NOT NULL CHECK (
        status IN ('queued','starting','running','finishing','stopping','unconfirmed',\
'completed','failed','stopped')
    ),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    finished_at TEXT,
    final_response TEXT,
    error_summary TEXT,
    worker_pid INTEGER CHECK (worker_pid > 0),
    worker_nonce TEXT,
    generation TEXT,
    worker_stop_confirmed INTEGER NOT NULL DEFAULT 1 CHECK (worker_stop_confirmed IN (0,1)),
    CHECK ((finished_at IS NOT NULL) = (status IN ('completed','failed','stopped'))),
    CHECK (worker_stop_confirmed = (status IN ('queued','completed','failed','stopped'))),
    CHECK (status != 'queued' OR (started_at IS NULL AND worker_pid IS NULL
        AND worker_nonce IS NULL AND generation IS NULL)),
    CHECK (status NOT IN ('finishing','completed') OR final_response IS NOT NULL)
);
CREATE UNIQUE INDEX one_claimed_run_per_task ON task_runs(task_id)
    WHERE status IN ('starting','running','finishing','stopping','unconfirmed');
CREATE UNIQUE INDEX one_queued_run_per_task ON task_runs(task_id) WHERE status = 'queued';
CREATE INDEX runs_by_task ON task_runs(task_id, created_at, run_id);
CREATE INDEX queued_runs ON task_runs(created_at, run_id) WHERE status = 'queued';
CREATE TABLE agent_messages (
    message_id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key TEXT NOT NULL UNIQUE,
    sender_id TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN (
        'user_input','instruction','run_result','job_result','control'
    )),
    content TEXT NOT NULL,
    source_meta TEXT,
    task_id TEXT REFERENCES tasks(task_id),
    run_id TEXT REFERENCES task_runs(run_id),
    state TEXT NOT NULL CHECK (state IN (
        'preparing','pending','processing','handled','interrupted','failed'
    )),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    history_written_time_at TEXT,
    error_summary TEXT,
    CHECK (run_id IS NULL OR task_id IS NOT NULL),
    CHECK (kind NOT IN ('instruction','run_result') OR run_id IS NOT NULL),
    CHECK (kind = 'control' OR state NOT IN ('processing','handled')
        OR history_written_time_at IS NOT NULL)
);
CREATE INDEX messages_by_recipient ON agent_messages(recipient_id, state, message_id);
CREATE INDEX messages_by_task ON agent_messages(task_id, message_id);
CREATE INDEX messages_by_run ON agent_messages(run_id, state, message_id);
CREATE TABLE shell_jobs (
    job_id TEXT PRIMARY KEY NOT NULL,
    owner_agent_id TEXT NOT NULL,
    run_id TEXT REFERENCES task_runs(run_id),
    command TEXT NOT NULL,
    cwd TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('starting','running','stopping','unconfirmed',\
'completed','failed','stopped')),
    background INTEGER NOT NULL CHECK (background IN (0,1)),
    pid INTEGER CHECK (pid > 0),
    pgid INTEGER CHECK (pgid > 0),
    nonce TEXT,
    output_path TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    finished_at TEXT,
    exit_code INTEGER,
    error_summary TEXT,
    CHECK ((run_id IS NULL) = (owner_agent_id = 'secretary')),
    CHECK ((finished_at IS NOT NULL) = (status IN ('completed','failed','stopped')))
);
CREATE INDEX jobs_by_owner ON shell_jobs(owner_agent_id, background, status);
CREATE INDEX jobs_by_run ON shell_jobs(run_id, status);
CREATE TABLE telegram_cursors (
    scope TEXT PRIMARY KEY NOT NULL,
    next_offset INTEGER,
    last_update_at TEXT
);
"""

V1_SCHEMA_V11 = V1_SCHEMA_V10.replace(
    "'user_input','instruction','run_result','job_result','control'",
    "'user_input','instruction','run_result','job_result','control','run_started'",
).replace("kind NOT IN ('instruction','run_result')",
          "kind NOT IN ('instruction','run_result','run_started')")

V1_SCHEMA_V12 = V1_SCHEMA_V11.replace(
    "'control','run_started'", "'control','run_started','subagent_result'",
).replace(
    "    CHECK (kind = 'control'",
    """    CHECK (kind != 'subagent_result' OR (
        (recipient_id = 'secretary' AND run_id IS NULL AND task_id IS NULL)
        OR (recipient_id GLOB 'worker:?*' AND run_id IS NOT NULL AND task_id IS NOT NULL)
    )),
    CHECK (kind = 'control'""",
)

V1_SCHEMA = V1_SCHEMA_V12.replace(
    "'run_started','subagent_result'", "'run_started','subagent_result','cron_due'",
).replace(
    "    CHECK (kind = 'control'",
    """    CHECK (kind != 'cron_due' OR (
        recipient_id = 'secretary' AND run_id IS NULL AND task_id IS NULL
    )),
    CHECK (kind = 'control'""",
)


def message_schema(schema: str) -> tuple[str, ...]:
    """迁移复用目标版本的表和索引定义，仅重建 Inbox。"""
    return tuple(
        statement.strip() for statement in schema.split(";")
        if statement.lstrip().startswith(
            ("CREATE TABLE agent_messages (", "CREATE INDEX messages_"),
        )
    )
