"""SQLite 任务账本，仅由持有实例锁的后端写入。"""

import hashlib
import json
import os
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkstemp
from threading import Lock
from typing import Any
from uuid import uuid4

from palbot.session import sync_directory
from palbot.task_schema import (
    ACTIVE_JOB_STATES,
    ACTIVE_RUN_STATES,
    APPROVAL_SCHEMA,
    HANDOFF_SCHEMA,
    OBSERVATION_SCHEMA,
    RECOVERY_SCHEMA,
    TELEGRAM_INBOX_SCHEMA,
    TELEGRAM_TURN_SCHEMA,
    V1_SCHEMA,
    V1_SCHEMA_VERSION,
    WORKER_SCHEMA,
)

_SCHEMA_VERSION = 9
WORKER_LIMIT = 5
_PAGE_SIZE = 20
_SCHEMA = """
CREATE TABLE tasks (
    task_id TEXT PRIMARY KEY NOT NULL,
    sub_id TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'needs_input', 'paused', 'closed')),
    task_dir TEXT NOT NULL,
    repo_path TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE runs (
    run_id TEXT PRIMARY KEY NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    generation TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('delegate', 'continue')),
    status TEXT NOT NULL CHECK (status IN ('queued', 'starting', 'running', 'ended')),
    started_at TEXT,
    ended_at TEXT,
    outcome TEXT,
    CHECK (status != 'queued' OR started_at IS NULL)
);
CREATE UNIQUE INDEX one_current_run ON runs(task_id) WHERE status != 'ended';
CREATE INDEX runs_by_task ON runs(task_id);
CREATE TABLE task_requirements (
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    revision INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (task_id, revision)
);
CREATE TABLE task_intents (
    scope TEXT NOT NULL,
    intent_id TEXT NOT NULL,
    params_digest TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    PRIMARY KEY (scope, intent_id)
);
"""
_TASK_COLUMNS = """
    t.task_id, t.sub_id, t.title, t.status, t.task_dir, t.repo_path, t.created_at,
    r.run_id, r.status AS execution, r.outcome, req.text AS goal
"""
_TASK_JOINS = """
    FROM tasks t
    JOIN task_requirements req ON req.task_id = t.task_id AND req.revision = 1
    JOIN runs r ON r.run_id = (
        SELECT run_id FROM runs WHERE task_id = t.task_id ORDER BY rowid DESC LIMIT 1
    )
"""
_REPOSITORY_BUSY = """
    EXISTS (
        SELECT 1 FROM runs other LEFT JOIN worker_executions e USING(run_id)
        JOIN tasks owner ON owner.task_id=other.task_id
        WHERE other.status IN ('starting','running')
          AND (e.repo_key=t.repo_key OR (e.repo_key IS NULL AND owner.repo_path IS NOT NULL))
    )
"""
_ACTIVE_WORKERS = """
    SELECT run_id FROM runs WHERE status IN ('starting','running')
"""


class TaskStoreError(ValueError):
    """可直接告知秘书的任务登记或查询错误。"""


def repository_key(path: Path) -> str:
    """归一 Git 共同目录，非 Git 项目使用绑定目录本身。"""
    try:
        root = path.resolve(strict=True)
        if not root.is_dir():
            raise TaskStoreError("repo_path 必须是可访问的已有目录")
        # 调用方的 GIT_DIR 等设置不应改变所选项目的身份。
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            env={key: os.environ[key] for key in ("PATH", "HOME") if key in os.environ}
            | {"LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=2, check=False,
        )
        if result.returncode == 0:
            return str((root / result.stdout.removesuffix("\n")).resolve(strict=True))
        if result.stderr.startswith("fatal: not a git repository"):
            return str(root)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        raise TaskStoreError("无法核实项目仓库") from exc
    raise TaskStoreError("无法核实项目仓库")


class _TaskDatabase:
    def __init__(self, db_path: Path, task_root: Path) -> None:
        self.db_path = db_path
        self.task_root = task_root.parent.resolve() / task_root.name
        self._write_lock = Lock()
        self._closed = False
        db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        existing = os.path.lexists(db_path)
        if existing and (db_path.is_symlink() or not db_path.is_file()
                         or db_path.stat().st_size == 0):
            raise TaskStoreError("任务账本为空或不是普通文件，已拒绝写入")
        if not existing and any(os.path.lexists(db_path.with_name(db_path.name + suffix))
                                for suffix in ("-wal", "-shm", "-journal", ".backups")):
            raise TaskStoreError("任务账本主文件缺失，保留现有日志以供恢复")
        try:
            with self._database() as db:
                self._open_schema(db, existing=existing)
        except (sqlite3.Error, OSError) as exc:
            raise TaskStoreError(
                f"无法打开任务账本（{type(exc).__name__}），已拒绝写入",
            ) from exc

    @staticmethod
    def _check_integrity(db: sqlite3.Connection) -> None:
        if [row[0] for row in db.execute("PRAGMA quick_check")] != ["ok"]:
            raise TaskStoreError("任务账本校验失败，已拒绝写入")

    @contextmanager
    def _database(self) -> Iterator[sqlite3.Connection]:
        if self._closed:
            raise TaskStoreError("任务账本已关闭")
        # 每个调用使用当前线程自己的连接。
        with closing(sqlite3.connect(self.db_path, timeout=1.0)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            yield db

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock, self._database() as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def close(self) -> None:
        """等正在提交的写入结算，并阻止后续操作。"""
        with self._write_lock:
            self._closed = True


class TaskStore(_TaskDatabase):
    @property
    def backup_root(self) -> Path:
        """库旁的私有迁移备份目录。"""
        return self.db_path.parent.resolve() / f"{self.db_path.name}.backups"

    def _backup(self, db: sqlite3.Connection, version: int) -> None:
        self.backup_root.mkdir(mode=0o700, exist_ok=True)
        if self.backup_root.is_symlink() or not self.backup_root.is_dir():
            raise TaskStoreError("迁移备份目录不可用")
        fd, name = mkstemp(prefix=".migration-", dir=self.backup_root)
        os.close(fd)
        temporary = Path(name)
        try:
            # SQLite 备份 API 包含已提交 WAL，不能仅复制主库文件。
            with closing(sqlite3.connect(temporary)) as backup:
                db.backup(backup)
                self._check_integrity(backup)
            with temporary.open("rb") as file:
                os.fsync(file.fileno())
            target = self.backup_root / f"v{version}-to-v{_SCHEMA_VERSION}-{uuid4().hex}.sqlite"
            temporary.rename(target)
            sync_directory(self.backup_root)
            sync_directory(self.backup_root.parent)
        finally:
            temporary.unlink(missing_ok=True)

    def _open_schema(self, db: sqlite3.Connection, *, existing: bool) -> None:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if not 0 <= version <= _SCHEMA_VERSION or (version == 0 and existing):
            raise TaskStoreError(f"不支持的任务账本版本：{version}")
        if existing:
            self._check_integrity(db)
        if 0 < version < _SCHEMA_VERSION:
            self._backup(db, version)
        if version == _SCHEMA_VERSION:
            self._validate_schema(db)
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise TaskStoreError("任务账本无法启用 WAL")
        if version == _SCHEMA_VERSION:
            return

        repositories = {}
        if 0 < version < 6:
            for (path,) in db.execute(
                "SELECT DISTINCT repo_path FROM tasks WHERE repo_path IS NOT NULL",
            ).fetchall():
                try:
                    repositories[path] = repository_key(Path(path))
                except TaskStoreError:
                    repositories[path] = None
        schema = (_SCHEMA if version == 0 else "")
        schema += HANDOFF_SCHEMA if version < 2 else ""
        schema += APPROVAL_SCHEMA if version < 3 else ""
        schema += WORKER_SCHEMA if version < 4 else ""
        schema += TELEGRAM_TURN_SCHEMA if version < 5 else ""
        if version < 6:
            schema += """
            ALTER TABLE tasks ADD COLUMN repo_key TEXT;
            CREATE INDEX runs_dispatch ON runs(generation,status);
            CREATE INDEX runs_active_workers ON runs(status)
                WHERE status IN ('starting','running');
            """
        schema += TELEGRAM_INBOX_SCHEMA if version < 7 else ""
        schema += RECOVERY_SCHEMA if version < 8 else ""
        schema += OBSERVATION_SCHEMA
        # DDL、数据升级、约束校验和版本标记一起提交。失败留原库及独立备份。
        with db:
            db.executescript(f"BEGIN IMMEDIATE; {schema}")
            if version < 6:
                db.executemany("UPDATE tasks SET repo_key=? WHERE repo_path=?",
                               ((key, path) for path, key in repositories.items()))
                db.execute(
                    "UPDATE worker_executions SET repo_key=(SELECT t.repo_key"
                    " FROM runs r JOIN tasks t USING(task_id)"
                    " WHERE r.run_id=worker_executions.run_id)"
                    " WHERE run_id IN (SELECT run_id FROM runs WHERE status!='ended')",
                )
            self._validate_schema(db)
            db.execute(f"PRAGMA user_version={_SCHEMA_VERSION}")

    @staticmethod
    def _validate_schema(db: sqlite3.Connection) -> None:
        # foreign_key_check 也能发现引用不存在的表。另核对无外键引用的表、视图和调度列。
        for table in (
            "tasks", "runs", "task_requirements", "task_intents", "task_messages", "task_inbox",
            "history_handoffs", "request_attempts", "request_inputs", "task_effects",
            "task_artifacts", "task_reports", "task_deliveries", "task_outbox",
            "task_outbox_parts", "worker_approvals", "worker_executions", "worker_jobs",
            "worker_report_calls", "telegram_inputs", "request_telegram_inputs",
            "all_request_inputs", "telegram_cursors", "telegram_envelopes", "recovery_issues",
        ):
            db.execute(f"SELECT 1 FROM {table} LIMIT 0")
        db.execute("SELECT repo_key FROM tasks LIMIT 0")
        db.execute("SELECT snapshot,active_alert FROM worker_observations LIMIT 0")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise TaskStoreError("任务账本引用不一致，已拒绝写入")

    @staticmethod
    def _record_recovery_issue(
        db: sqlite3.Connection, kind: str, reference: str, detail: str, *,
        task_id: str | None = None, run_id: str | None = None,
    ) -> None:
        db.execute(
            "INSERT INTO recovery_issues VALUES (?,?,?,?,?)"
            " ON CONFLICT(kind,reference) DO UPDATE SET detail=excluded.detail"
            " WHERE detail!=excluded.detail",
            (kind, reference, task_id, run_id, detail),
        )

    def recovery_issues(self, task_id: str | None = None) -> list[dict[str, Any]]:
        """查看启动对账缺口，保留原报告及文件。"""
        with self._database() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM recovery_issues WHERE task_id IS ? ORDER BY rowid", (task_id,),
            )]

    def retained_paths(self) -> frozenset[Path]:
        """通用临时文件清理避开已登记的媒体、消息、会话和作业引用。"""
        with self._database() as db, db:
            db.execute("BEGIN")
            texts = db.execute(
                "SELECT attachment_refs FROM task_messages"
                " UNION SELECT attachments FROM telegram_envelopes WHERE attachments IS NOT NULL",
            ).fetchall()
            paths = db.execute(
                "SELECT output_path FROM worker_jobs UNION SELECT history_path FROM task_messages"
                " UNION SELECT history_path FROM telegram_inputs"
                " UNION SELECT path FROM history_handoffs",
            ).fetchall()
        paths = {Path(row[0]) for row in paths if row[0]}
        for (raw,) in texts:
            paths.update(Path(value) for value in json.loads(raw) if isinstance(value, str))
        db_path = self.db_path.resolve()
        paths.update(db_path.with_name(db_path.name + suffix)
                     for suffix in ("", "-wal", "-shm", "-journal"))
        return frozenset(path for path in paths if path.is_absolute())

    @staticmethod
    def _digest(*parts: str | None) -> str:
        payload = json.dumps(parts, ensure_ascii=True).encode()
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def _replay(
        db: sqlite3.Connection, scope: str, intent_id: str, digest: str,
    ) -> str | None:
        if not scope or not intent_id:
            raise TaskStoreError("缺少受信任的操作标识")
        row = db.execute(
            "SELECT params_digest, run_id FROM task_intents WHERE scope=? AND intent_id=?",
            (scope, intent_id),
        ).fetchone()
        if row is None:
            return None
        if row["params_digest"] != digest:
            raise TaskStoreError("同一操作标识已用于不同参数")
        return row["run_id"]

    @staticmethod
    def _insert_run(db: sqlite3.Connection, task_id: str, generation: str, source: str) -> str:
        run_id = uuid4().hex
        db.execute(
            "INSERT INTO runs (run_id, task_id, generation, source, status)"
            " VALUES (?, ?, ?, ?, 'queued')",
            (run_id, task_id, generation, source),
        )
        return run_id

    @staticmethod
    def _receipt(db: sqlite3.Connection, run_id: str) -> dict[str, Any]:
        return dict(db.execute(
            "SELECT t.task_id, t.sub_id, t.status, r.run_id, r.status AS execution"
            " FROM runs r JOIN tasks t ON t.task_id=r.task_id WHERE r.run_id=?",
            (run_id,),
        ).fetchone())

    def register_task(
        self, *, scope: str, intent_id: str, generation: str, title: str, goal: str,
        repo_path: Path | None = None, attachment_refs: tuple[str, ...] = (),
        record_initial: bool = False,
    ) -> dict[str, Any]:
        """原子登记目标、固定负责人和首班，并按调用身份去重。"""
        digest = self._digest(
            "delegate", title, goal, str(repo_path) if repo_path else None, *attachment_refs,
        )
        canonical_repo = key = repo_error = None
        if repo_path is not None:
            # 路径解析可能访问慢文件系统，在事务之外完成。
            try:
                resolved = repo_path.resolve(strict=True)
                if resolved.is_dir():
                    canonical_repo = str(resolved)
            except (OSError, RuntimeError):
                pass
            if canonical_repo is not None:
                try:
                    key = repository_key(Path(canonical_repo))
                except TaskStoreError as exc:
                    repo_error = exc

        with self._write() as db:
            if previous := self._replay(db, scope, intent_id, digest):
                return self._receipt(db, previous)
            if repo_error is not None:
                raise repo_error
            if repo_path is not None and canonical_repo is None:
                raise TaskStoreError("repo_path 必须是可访问的已有目录")
            task_id, sub_id = uuid4().hex, uuid4().hex
            db.execute(
                "INSERT INTO tasks (task_id,sub_id,title,status,task_dir,repo_path,repo_key)"
                " VALUES (?,?,?,'open',?,?,?)",
                (task_id, sub_id, title, str(self.task_root / task_id), canonical_repo, key),
            )
            db.execute("INSERT INTO task_requirements VALUES (?, 1, ?)", (task_id, goal))
            run_id = self._insert_run(db, task_id, generation, "delegate")
            db.execute("INSERT INTO task_intents VALUES (?, ?, ?, ?)",
                       (scope, intent_id, digest, run_id))
            if attachment_refs or record_initial:
                from palbot.task_messages import insert_message

                insert_message(
                    db, task_id, f"{run_id}:initial-material", target="worker", source="secretary",
                    kind="requirement", text=goal, attachment_refs=attachment_refs,
                    requirement_revision=1,
                )
            return self._receipt(db, run_id)

    def queue_continue(
        self, task_id: str, *, scope: str, intent_id: str, generation: str, message: str = "",
    ) -> dict[str, Any]:
        """记录一次由后端确认的新继续意图，本方法只排队。"""
        if not generation:
            raise TaskStoreError("缺少当前调度代际")
        digest = self._digest("continue", task_id, message)
        with self._write() as db:
            if previous := self._replay(db, scope, intent_id, digest):
                return self._receipt(db, previous)
            run_id = self._continue_run(db, task_id, generation)
            if message:
                db.execute(
                    "INSERT INTO task_requirements (task_id, revision, text)"
                    " SELECT ?, MAX(revision)+1, ? FROM task_requirements WHERE task_id=?",
                    (task_id, message, task_id),
                )
            db.execute("INSERT INTO task_intents VALUES (?, ?, ?, ?)",
                       (scope, intent_id, digest, run_id))
            return self._receipt(db, run_id)

    def _continue_run(
        self, db: sqlite3.Connection, task_id: str, generation: str,
    ) -> str:
        """在同一写事务中重用未启动班或创建后继班。"""
        task = db.execute("SELECT status FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if task is None:
            raise TaskStoreError("找不到该任务")
        if task["status"] == "needs_input":
            raise TaskStoreError("任务在等待原问题的答复")
        current = db.execute(
            "SELECT run_id, status, generation, started_at FROM runs"
            " WHERE task_id=? AND status != 'ended'", (task_id,),
        ).fetchone()
        if current is not None and (
            current["status"] != "queued"
            or not current["generation"]
            or current["started_at"] is not None
        ):
            raise TaskStoreError("上一班尚未确认停止，不能安排新一班")
        if current is not None and current["generation"] == generation:
            run_id = current["run_id"]
        else:
            if current is not None:
                db.execute(
                    "UPDATE runs SET status='ended', outcome='superseded_before_start',"
                    " ended_at=CURRENT_TIMESTAMP WHERE run_id=?", (current["run_id"],),
                )
            run_id = self._insert_run(db, task_id, generation, "continue")
        # 调度同时检查班次和任务，继续应在同一个事务里恢复可调度状态。
        db.execute("UPDATE tasks SET status='open' WHERE task_id=?", (task_id,))
        return run_id

    @staticmethod
    def _has_pending_continue(db: sqlite3.Connection, task_id: str, run_id: str) -> bool:
        """查找原班未交接的明确继续，普通材料没有派工授权。"""
        return db.execute(
            "SELECT 1 FROM task_messages m JOIN task_inbox USING(message_id)"
            " JOIN task_intents i ON m.message_id='task-control:' || i.intent_id"
            " WHERE m.task_id=? AND m.kind='continue' AND i.scope='task-control' AND i.run_id=?",
            (task_id, run_id),
        ).fetchone() is not None

    def _queue_pending_continue(
        self, db: sqlite3.Connection, task_id: str, run_id: str, generation: str | None,
    ) -> None:
        """在已核实停写的结算事务中，用未交接的授权排一次后继班。"""
        if not generation:
            return
        eligible = db.execute(
            "SELECT 1 FROM runs r JOIN tasks t USING(task_id)"
            " WHERE r.run_id=? AND r.task_id=? AND r.generation=? AND t.status='open'"
            " AND r.status='ended' AND r.outcome IN ('reported_delivery','completed_no_report')"
            " AND NOT EXISTS (SELECT 1 FROM runs later"
            " WHERE later.task_id=r.task_id AND later.rowid>r.rowid)",
            (run_id, task_id, generation),
        ).fetchone()
        if eligible and self._has_pending_continue(db, task_id, run_id):
            self._continue_run(db, task_id, generation)

    def active_worker_ids(self) -> set[str]:
        """包含握手预占和停写待核对的班。"""
        with self._database() as db:
            return {row[0] for row in db.execute(_ACTIVE_WORKERS)}

    def task_for_run(self, run_id: str) -> str | None:
        """把 Telegram 短按钮上的班次标识还原为任务归属。"""
        with self._database() as db:
            row = db.execute("SELECT task_id FROM runs WHERE run_id=?", (run_id,)).fetchone()
            return row[0] if row else None

    @staticmethod
    def _launch_blocker(db: sqlite3.Connection, task_id: str) -> str | None:
        row = db.execute(
            "SELECT CASE WHEN t.repo_path IS NOT NULL AND t.repo_key IS NULL"
            " THEN 'repository_unavailable' WHEN t.repo_key IS NOT NULL AND " + _REPOSITORY_BUSY +
            " THEN 'repository_busy' WHEN (SELECT COUNT(*) FROM (" + _ACTIVE_WORKERS + "))>=?"
            " THEN 'capacity' END FROM tasks t WHERE task_id=?",
            (WORKER_LIMIT, task_id),
        ).fetchone()
        return row[0] if row else None

    def queue_reason(self, run_id: str, generation: str) -> str | None:
        with self._database() as db:
            run = db.execute("SELECT * FROM runs WHERE run_id=? AND status='queued'",
                             (run_id,)).fetchone()
            if run is None:
                return None
            if run["generation"] != generation:
                return "previous_generation"
            return self._launch_blocker(db, run["task_id"])

    def next_worker(self, generation: str) -> dict[str, Any] | None:
        """依入队序选最早可运行班。同仓阻塞项不占执行席位。"""
        with self._database() as db:
            row = db.execute(
                "SELECT r.run_id,t.*,a.request_id,a.permission_mode,a.policy_revision,"
                " a.sandbox_terminal FROM runs r JOIN tasks t USING(task_id)"
                " LEFT JOIN worker_approvals a ON a.successor_run_id=r.run_id"
                " WHERE r.generation=? AND r.status='queued' AND t.status='open'"
                " AND (t.repo_path IS NULL OR (t.repo_key IS NOT NULL AND NOT " + _REPOSITORY_BUSY +
                ")) AND (SELECT COUNT(*) FROM (" + _ACTIVE_WORKERS + "))<?"
                " ORDER BY r.rowid LIMIT 1", (generation, WORKER_LIMIT),
            ).fetchone()
        return dict(row) if row else None

    def list_tasks(self, query: str, *, offset: int = 0) -> dict[str, Any]:
        """按字面搜索任务，按最近登记的顺序逐页返回简要信息。"""
        term = query.casefold()
        with self._database() as db:
            db.create_function("casefold", 1, str.casefold)
            rows = db.execute(
                """
                SELECT t.task_id, t.sub_id, substr(t.title,1,100) AS title, t.status,
                       substr(req.text,1,150) AS goal_preview, r.status AS execution,
                       r.run_id,r.outcome,t.created_at
                """ + _TASK_JOINS + """
                WHERE instr(casefold(t.title), ?) OR instr(casefold(req.text), ?)
                   OR t.task_id=? OR t.sub_id=? OR ?=''
                ORDER BY t.rowid DESC LIMIT ? OFFSET ?
                """,
                (term, term, term, term, term, _PAGE_SIZE + 1, offset),
            ).fetchall()
        return {
            "tasks": [dict(row) for row in rows[:_PAGE_SIZE]],
            "next_offset": offset + _PAGE_SIZE if len(rows) > _PAGE_SIZE else None,
        }

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        """读取指定任务及最近一班记录。"""
        with self._database() as db:
            row = db.execute(
                "SELECT " + _TASK_COLUMNS + _TASK_JOINS + " WHERE t.task_id=?", (task_id,),
            ).fetchone()
        return dict(row) if row is not None else None


@dataclass(frozen=True)
class StopTarget:
    """一次停止操作在事务中选定的班次，重试原样传回。"""

    task_id: str
    run_id: str | None
    queued_run_id: str | None


def _json_payload(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _insert_agent_message(
    db: sqlite3.Connection, *, dedupe_key: str, sender_id: str, recipient_id: str,
    kind: str, content: dict, task_id: str | None = None, run_id: str | None = None,
    source_meta: dict | None = None,
) -> int:
    """在生产者事务内登记输入。来源和归属由可信调用方填写。"""
    payload = _json_payload(content)
    meta = _json_payload(source_meta) if source_meta is not None else None
    values = sender_id, recipient_id, kind, payload, task_id, run_id, meta
    previous = db.execute(
        "SELECT message_id,sender_id,recipient_id,kind,content,task_id,run_id,source_meta"
        " FROM agent_messages WHERE dedupe_key=?", (dedupe_key,),
    ).fetchone()
    if previous is not None:
        if tuple(previous)[1:] != values:
            raise TaskStoreError("同一消息标识已用于不同参数")
        return previous["message_id"]
    return db.execute(
        "INSERT INTO agent_messages"
        " (dedupe_key,sender_id,recipient_id,kind,content,task_id,run_id,source_meta,state)"
        " VALUES (?,?,?,?,?,?,?,?,'pending') RETURNING message_id", (dedupe_key, *values),
    ).fetchone()[0]


class V1TaskStore(_TaskDatabase):
    """R2 五表。仅打开显式的新库路径，不回退到旧库。"""

    def _open_schema(self, db: sqlite3.Connection, *, existing: bool) -> None:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if (existing and version != V1_SCHEMA_VERSION) or (not existing and version != 0):
            raise TaskStoreError(f"不支持的 V1 任务账本版本：{version}")
        if existing:
            self._check_integrity(db)
            expected = {" ".join(stmt.split()) for stmt in V1_SCHEMA.split(";") if stmt.strip()}
            actual = {" ".join(sql.split()) for (sql,) in db.execute(
                "SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL AND name!='sqlite_sequence'",
            )}
            if actual != expected or db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise TaskStoreError("V1 任务账本结构或外键不一致，已拒绝写入")
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise TaskStoreError("任务账本无法启用 WAL")
        if not existing:
            with db:
                db.executescript(f"BEGIN IMMEDIATE; {V1_SCHEMA}")
                db.execute(f"PRAGMA user_version={V1_SCHEMA_VERSION}")

    @staticmethod
    def _call_key(operation_id: str) -> str:
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise TaskStoreError("缺少可信操作标识")
        return f"task-call:{operation_id}"

    @staticmethod
    def _task(db: sqlite3.Connection, task_id: str) -> sqlite3.Row:
        task = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if task is None:
            raise TaskStoreError("找不到该任务")
        return task

    @staticmethod
    def _run(db: sqlite3.Connection, run_id: str) -> sqlite3.Row:
        run = db.execute("SELECT * FROM task_runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            raise TaskStoreError("找不到该班次")
        return run

    @staticmethod
    def _queued(db: sqlite3.Connection, task_id: str) -> str | None:
        row = db.execute(
            "SELECT run_id FROM task_runs WHERE task_id=? AND status='queued'", (task_id,),
        ).fetchone()
        return row["run_id"] if row else None

    @staticmethod
    def _active(db: sqlite3.Connection, task_id: str) -> sqlite3.Row | None:
        return db.execute(
            f"SELECT * FROM task_runs WHERE task_id=? AND status IN ({ACTIVE_RUN_STATES})",
            (task_id,),
        ).fetchone()

    @staticmethod
    def _new_run(db: sqlite3.Connection, task_id: str) -> str:
        run_id = uuid4().hex
        db.execute(
            "INSERT INTO task_runs (run_id,task_id,status) VALUES (?,?,'queued')",
            (run_id, task_id),
        )
        return run_id

    @staticmethod
    def _reuse_unread(db: sqlite3.Connection, task_id: str, run_id: str) -> None:
        db.execute(
            "UPDATE agent_messages SET run_id=? WHERE task_id=? AND kind='instruction'"
            " AND state='pending' AND run_id IN (SELECT run_id FROM task_runs"
            " WHERE task_id=? AND status='failed')", (run_id, task_id, task_id),
        )

    @staticmethod
    def _instruction(
        db: sqlite3.Connection, task: sqlite3.Row, run_id: str, key: str, message: str,
        source_meta: dict,
    ) -> int:
        return _insert_agent_message(
            db, dedupe_key=key, sender_id="secretary", recipient_id=f"worker:{task['sub_id']}",
            kind="instruction", content={"text": message}, task_id=task["task_id"],
            run_id=run_id, source_meta=source_meta,
        )

    def _call_receipt(self, db: sqlite3.Connection, msg: sqlite3.Row) -> dict:
        task = self._task(db, msg["task_id"])
        run = self._run(db, msg["run_id"])
        active = self._active(db, task["task_id"])
        blocker = active if run["status"] == "queued" else None
        return {
            "task_id": task["task_id"], "sub_id": task["sub_id"], "run_id": run["run_id"],
            "message_id": msg["message_id"], "status": run["status"],
            "blocked_by_run_id": blocker["run_id"] if blocker else None,
            "blocked_by_status": blocker["status"] if blocker else None,
        }

    @staticmethod
    def _previous_call(db: sqlite3.Connection, key: str) -> sqlite3.Row | None:
        return db.execute(
            "SELECT * FROM agent_messages WHERE dedupe_key=?", (key,),
        ).fetchone()

    def _delegate_replay(
        self, db: sqlite3.Connection, key: str, title: str, description: str,
        message: str, meta: dict,
    ) -> dict | None:
        row = self._previous_call(db, key)
        if row is None:
            return None
        if (row["kind"] != "instruction" or row["source_meta"] != _json_payload(meta)
                or row["content"] != _json_payload({"text": message})):
            raise TaskStoreError("同一操作标识已用于不同参数")
        task = self._task(db, row["task_id"])
        if (task["title"], task["description"]) != (title, description):
            raise TaskStoreError("同一操作标识已用于不同参数")
        return self._call_receipt(db, row)

    def delegate(
        self, *, operation_id: str, title: str, description: str, message: str,
        repo_path: Path | None = None,
    ) -> dict:
        """同一事务受理长期任务、首班和首条指令。"""
        key = self._call_key(operation_id)
        if any(not isinstance(value, str) or not value.strip()
               for value in (title, description, message)):
            raise TaskStoreError("title、description 和 message 必须是非空文字")
        requested_repo = os.path.abspath(repo_path) if repo_path is not None else None
        meta = {"operation": "delegate", "requested_repo_path": requested_repo}
        # 重试原调用时即使绑定目录后来移走，也应返回已提交的事实。
        with self._database() as db, db:
            db.execute("BEGIN")
            if receipt := self._delegate_replay(db, key, title, description, message, meta):
                return receipt
        canonical = repo_key = None
        if repo_path is not None:
            try:
                canonical = repo_path.resolve(strict=True)
            except (OSError, RuntimeError, ValueError) as exc:
                raise TaskStoreError("repo_path 必须是可访问的已有目录") from exc
            repo_key = repository_key(canonical)
        with self._write() as db:
            if receipt := self._delegate_replay(db, key, title, description, message, meta):
                return receipt
            task_id, sub_id = uuid4().hex, uuid4().hex
            db.execute(
                "INSERT INTO tasks (task_id,sub_id,title,description,task_dir,repo_path,repo_key)"
                " VALUES (?,?,?,?,?,?,?)",
                (task_id, sub_id, title, description, str(self.task_root / task_id),
                 str(canonical) if canonical is not None else None, repo_key),
            )
            run_id = self._new_run(db, task_id)
            self._instruction(db, self._task(db, task_id), run_id, key, message, meta)
            return self._call_receipt(db, self._previous_call(db, key))

    def send_worker_message(self, task_id: str, message: str, *, operation_id: str) -> dict:
        """与关闭接收边界使用同一个写事务，消息只归当前班或唯一后继。"""
        key = self._call_key(operation_id)
        if not isinstance(message, str) or not message.strip():
            raise TaskStoreError("message 必须是非空文字")
        meta = {"operation": "send"}
        with self._write() as db:
            if row := self._previous_call(db, key):
                if (row["task_id"] != task_id or row["kind"] != "instruction"
                        or row["source_meta"] != _json_payload(meta)
                        or row["content"] != _json_payload({"text": message})):
                    raise TaskStoreError("同一操作标识已用于不同参数")
                return self._call_receipt(db, row)
            task = self._task(db, task_id)
            active = self._active(db, task_id)
            if active is not None and active["status"] in ("starting", "running"):
                run_id = active["run_id"]
            else:
                run_id = self._queued(db, task_id) or self._new_run(db, task_id)
            self._reuse_unread(db, task_id, run_id)
            self._instruction(db, task, run_id, key, message, meta)
            return self._call_receipt(db, self._previous_call(db, key))

    def claim_next_run(self, *, generation: str, nonce: str) -> dict | None:
        """在真实启动前占席。调用方先完成启动对账，随后负责目录闸门和握手。"""
        if not generation or not nonce:
            raise TaskStoreError("认领班次需要可信代际和启动标识")
        with self._write() as db:
            count = db.execute(
                f"SELECT count(*) FROM task_runs WHERE status IN ({ACTIVE_RUN_STATES})",
            ).fetchone()[0]
            if count >= WORKER_LIMIT:
                return None
            row = db.execute(
                "SELECT r.run_id FROM task_runs r JOIN tasks t USING(task_id)"
                " WHERE r.status='queued' AND NOT EXISTS ("
                " SELECT 1 FROM task_runs other JOIN tasks owner USING(task_id)"
                f" WHERE other.status IN ({ACTIVE_RUN_STATES})"
                " AND (owner.task_id=t.task_id OR owner.repo_key=t.repo_key))"
                " ORDER BY r.created_at,r.rowid LIMIT 1",
            ).fetchone()
            if row is None:
                return None
            run_id = row["run_id"]
            db.execute(
                "UPDATE task_runs SET status='starting',generation=?,worker_nonce=?,"
                " worker_stop_confirmed=0 WHERE run_id=?", (generation, nonce, run_id),
            )
            run = self._run(db, run_id)
            return {"task": dict(self._task(db, run["task_id"])), "run": dict(run)}

    def record_worker_process(self, run_id: str, *, nonce: str, pid: int) -> None:
        """spawn 后先登记自己的子进程；停止先到时仍须追踪到确认退出。"""
        with self._write() as db:
            recorded = db.execute(
                "UPDATE task_runs SET worker_pid=? WHERE run_id=? AND worker_nonce=?"
                " AND status IN ('starting','stopping') AND worker_pid IS NULL",
                (pid, run_id, nonce),
            ).rowcount
            if recorded != 1:
                raise TaskStoreError("无法登记本班 Worker 子进程")

    def mark_run_started(self, run_id: str, *, nonce: str, pid: int) -> bool:
        """可信握手完成后检查放行闸门。停止事务若已提交则拒绝许可。"""
        if type(pid) is not int or pid <= 0 or not nonce:
            raise TaskStoreError("缺少可信 Worker 身份")
        with self._write() as db:
            return db.execute(
                "UPDATE task_runs SET status='running',worker_pid=?,started_at=CURRENT_TIMESTAMP"
                " WHERE run_id=? AND status='starting' AND worker_nonce=?"
                " AND (worker_pid IS NULL OR worker_pid=?)", (pid, run_id, nonce, pid),
            ).rowcount == 1

    @staticmethod
    def _has_live_jobs(db: sqlite3.Connection, run_id: str) -> bool:
        return db.execute(
            f"SELECT 1 FROM shell_jobs WHERE run_id=? AND status IN ({ACTIVE_JOB_STATES}) LIMIT 1",
            (run_id,),
        ).fetchone() is not None

    def begin_finishing(self, run_id: str, final_response: str) -> bool:
        """正文已耐久时尝试关闸。仍有消息或活作业则保持运行。"""
        if not isinstance(final_response, str):
            raise TaskStoreError("最终正文必须是文字")
        with self._write() as db:
            run = self._run(db, run_id)
            if run["status"] == "finishing":
                if run["final_response"] != final_response:
                    raise TaskStoreError("最终正文已确认")
                return True
            if run["status"] != "running" or self._has_live_jobs(db, run_id):
                return False
            if db.execute(
                "SELECT 1 FROM agent_messages WHERE run_id=? AND state='pending'"
                " AND kind IN ('instruction','job_result') LIMIT 1", (run_id,),
            ).fetchone() is not None:
                return False
            db.execute(
                "UPDATE task_runs SET status='finishing',final_response=? WHERE run_id=?",
                (final_response, run_id),
            )
            return True

    def _settle(
        self, db: sqlite3.Connection, run: sqlite3.Row, status: str, error_summary: str | None,
    ) -> int:
        run_id, task_id = run["run_id"], run["task_id"]
        db.execute(
            "UPDATE task_runs SET status=?,finished_at=CURRENT_TIMESTAMP,error_summary=?,"
            " worker_stop_confirmed=1 WHERE run_id=?", (status, error_summary, run_id),
        )
        states = "('pending','processing')" if status == "stopped" else "('processing')"
        db.execute(
            f"UPDATE agent_messages SET state=?,error_summary=? WHERE run_id=?"
            f" AND state IN {states} AND kind IN ('instruction','job_result')",
            ("handled" if status == "completed" else "interrupted", error_summary, run_id),
        )
        if status == "failed":
            db.execute(
                "UPDATE agent_messages SET state='interrupted',error_summary=?"
                " WHERE run_id=? AND kind='job_result' AND state='pending'",
                (error_summary, run_id),
            )
            if successor := self._queued(db, task_id):
                self._reuse_unread(db, task_id, successor)
        sub_id = self._task(db, task_id)["sub_id"]
        text = run["final_response"] if status == "completed" else (error_summary or "")
        return _insert_agent_message(
            db, dedupe_key=f"run:{run_id}:terminal", sender_id=f"worker:{sub_id}",
            recipient_id="secretary", kind="run_result", task_id=task_id, run_id=run_id,
            content={"text": text, "run_status": status},
        )

    def settle_run(
        self, run_id: str, status: str, *, stop_confirmed: bool,
        error_summary: str | None = None,
    ) -> int:
        """由 085 监督器在可信停写证据成立后调用，返回唯一结果消息 ID。"""
        allowed = {
            "completed": ("finishing",), "stopped": ("stopping",),
            "failed": ("starting", "running", "finishing", "unconfirmed"),
        }
        if status not in allowed or stop_confirmed is not True:
            raise TaskStoreError("班次结算需要可信停写确认")
        if status != "completed" and (not isinstance(error_summary, str) or not error_summary):
            raise TaskStoreError("请提供实际停止或失败原因")
        with self._write() as db:
            run = self._run(db, run_id)
            if run["status"] == status:
                if run["error_summary"] != error_summary:
                    raise TaskStoreError("班次已按不同结果结算")
                return db.execute(
                    "SELECT message_id FROM agent_messages WHERE dedupe_key=?",
                    (f"run:{run_id}:terminal",),
                ).fetchone()[0]
            if run["status"] not in allowed[status] or self._has_live_jobs(db, run_id):
                raise TaskStoreError("当前班次或作业状态不能结算")
            return self._settle(db, run, status, error_summary)

    def request_stop(
        self, task_id: str, *, cancel_queued: bool = True, target: StopTarget | None = None,
    ) -> dict:
        """关闭具体班次闸门并按选定范围取消排队，进程停止由调用方执行。"""
        if type(cancel_queued) is not bool:
            raise TaskStoreError("cancel_queued 必须是布尔值")
        with self._write() as db:
            self._task(db, task_id)
            if target is None:
                active = self._active(db, task_id)
                queued = self._queued(db, task_id)
                target = StopTarget(task_id, active["run_id"] if active else queued,
                                    queued if active and cancel_queued else None)
            if target.task_id != task_id:
                raise TaskStoreError("停止绑定不属于该任务")
            run = self._run(db, target.run_id) if target.run_id else None
            successor = self._run(db, target.queued_run_id) if target.queued_run_id else None
            if any(row is not None and row["task_id"] != task_id for row in (run, successor)):
                raise TaskStoreError("停止绑定不属于该任务")
            cancelled = []
            for row in (run, successor):
                if row is not None and row["status"] == "queued":
                    self._settle(db, row, "stopped", "已取消未启动的班次")
                    cancelled.append(row["run_id"])
                elif row is not None and row["status"] == "stopped" and not row["worker_nonce"]:
                    cancelled.append(row["run_id"])
            state = "not_running"
            if run is not None:
                state = self._run(db, run["run_id"])["status"]
                if state in ("starting", "running", "finishing"):
                    db.execute("UPDATE task_runs SET status='stopping' WHERE run_id=?",
                               (run["run_id"],))
                    state = "stopping"
            return {
                "target": target, "run_id": target.run_id, "status": state,
                "cancelled_run_ids": cancelled, "queued_run_id": self._queued(db, task_id),
            }

    def active_worker_ids(self) -> set[str]:
        """包括身份待核实的班次，调度直到停写前继续保留占用。"""
        with self._database() as db:
            return {row[0] for row in db.execute(
                f"SELECT run_id FROM task_runs WHERE status IN ({ACTIVE_RUN_STATES})",
            )}

    def note_unconfirmed(self, run_id: str, detail: str) -> None:
        """已保存的最终回复及停止意图仍可在之后核实结算。"""
        with self._write() as db:
            db.execute(
                "UPDATE task_runs SET status=CASE WHEN status IN ('starting','running')"
                " THEN 'unconfirmed' ELSE status END,error_summary=? WHERE run_id=?"
                f" AND status IN ({ACTIVE_RUN_STATES})",
                (detail, run_id),
            )

    def queue_reason(self, run_id: str) -> str | None:
        with self._database() as db, db:
            db.execute("BEGIN")
            run = self._run(db, run_id)
            if run["status"] != "queued":
                return None
            task = self._task(db, run["task_id"])
            active = self._active(db, task["task_id"])
            if active is not None:
                return "previous_run"
            if task["repo_key"] is not None and db.execute(
                "SELECT 1 FROM task_runs r JOIN tasks t USING(task_id)"
                f" WHERE r.status IN ({ACTIVE_RUN_STATES}) AND t.repo_key=? LIMIT 1",
                (task["repo_key"],),
            ).fetchone():
                return "repository_busy"
            if db.execute(
                f"SELECT count(*) FROM task_runs WHERE status IN ({ACTIVE_RUN_STATES})",
            ).fetchone()[0] >= WORKER_LIMIT:
                return "capacity"
        return None

    def get_run(self, run_id: str) -> dict:
        """读取单班事实，供可信生产者核对所属执行。"""
        with self._database() as db:
            return dict(self._run(db, run_id))

    def get_task(self, task_id: str) -> dict:
        """只读获取任务、活动班、排队班及最近班。"""
        with self._database() as db, db:
            db.execute("BEGIN")
            task = self._task(db, task_id)
            pending = db.execute(
                "SELECT count(*) FROM agent_messages WHERE task_id=?"
                " AND kind='instruction' AND state='pending'", (task_id,),
            ).fetchone()[0]
            last_finished = db.execute(
                "SELECT * FROM task_runs WHERE task_id=? AND finished_at IS NOT NULL"
                " ORDER BY finished_at DESC,rowid DESC LIMIT 1", (task_id,),
            ).fetchone()
            return {**dict(task), **self._task_runs(db, task_id),
                    "pending_instruction_count": pending,
                    "last_finished_run": dict(last_finished) if last_finished else None}

    def _task_runs(self, db: sqlite3.Connection, task_id: str) -> dict:
        active = self._active(db, task_id)
        queued = self._queued(db, task_id)
        latest = db.execute(
            "SELECT * FROM task_runs WHERE task_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        return {"active_run": dict(active) if active else None,
                "queued_run": dict(self._run(db, queued)) if queued else None,
                "latest_run": dict(latest) if latest else None}

    def list_tasks(self, query: str, *, offset: int = 0) -> dict:
        """按长期任务信息搜索并分页。"""
        with self._database() as db, db:
            db.execute("BEGIN")
            rows = db.execute(
                "SELECT * FROM tasks WHERE instr(lower(title),lower(?))>0"
                " OR instr(lower(description),lower(?))>0 OR task_id=? OR sub_id=?"
                " OR ?='' ORDER BY created_at DESC,rowid DESC LIMIT ? OFFSET ?",
                (query, query, query, query, query, _PAGE_SIZE + 1, offset),
            ).fetchall()
            tasks = []
            for task in rows[:_PAGE_SIZE]:
                brief = {key: task[key] for key in ("task_id", "sub_id", "title")}
                for key, run in self._task_runs(db, task["task_id"]).items():
                    brief[key] = {"run_id": run["run_id"], "status": run["status"]} if run else None
                tasks.append(brief)
            return {
                "tasks": tasks,
                "next_offset": offset + _PAGE_SIZE if len(rows) > _PAGE_SIZE else None,
            }
