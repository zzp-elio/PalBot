"""SQLite 任务账本，仅由持有实例锁的后端写入。"""

import hashlib
import json
import os
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import mkstemp
from threading import Lock
from typing import Any
from uuid import uuid4

from palbot.session import sync_directory
from palbot.task_schema import (
    APPROVAL_SCHEMA,
    HANDOFF_SCHEMA,
    OBSERVATION_SCHEMA,
    RECOVERY_SCHEMA,
    TELEGRAM_INBOX_SCHEMA,
    TELEGRAM_TURN_SCHEMA,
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


class TaskStore:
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
                f"无法打开或迁移任务账本（{type(exc).__name__}），已拒绝写入",
            ) from exc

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

    @staticmethod
    def _check_integrity(db: sqlite3.Connection) -> None:
        if [row[0] for row in db.execute("PRAGMA quick_check")] != ["ok"]:
            raise TaskStoreError("任务账本校验失败，已拒绝写入")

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
