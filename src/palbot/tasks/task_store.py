"""SQLite 任务账本，仅由持有实例锁的后端写入。"""

import json
import os
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from uuid import uuid4

from palbot.tasks.task_schema import (
    ACTIVE_JOB_STATES,
    ACTIVE_RUN_STATES,
    V1_SCHEMA,
    V1_SCHEMA_V11,
    V1_SCHEMA_V12,
    V1_SCHEMA_VERSION,
    message_schema,
)
from palbot.tasks.worker_documents import INITIAL_DOCUMENTS, create_task_directory

WORKER_LIMIT = 5
_PAGE_SIZE = 20


class TaskStoreError(ValueError):
    """可直接告知秘书的任务登记或查询错误。"""


def resolve_workspace(path: Path) -> Path:
    """核实已存在且可进入的真实目录。"""
    try:
        root = path.resolve(strict=True)
        accessible = root.is_dir() and os.access(root, os.X_OK)
    except (OSError, RuntimeError, ValueError) as exc:
        raise TaskStoreError(f"工作目录不可用：{path}（{exc}）") from exc
    if not accessible:
        raise TaskStoreError(f"工作目录必须是可访问的已有目录：{path}")
    return root


def repository_key(path: Path) -> str:
    """归一 Git 共同目录，非 Git 项目使用绑定目录本身。"""
    root = resolve_workspace(path)
    try:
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


def _workspace_path(task: sqlite3.Row) -> str:
    return task["repo_path"] or task["task_dir"]


def _initial_document_locations(task_dir: str, source_meta: str | None) -> dict[str, str]:
    try:
        meta = json.loads(source_meta) if source_meta is not None else None
    except (ValueError, RecursionError):
        return {}
    if (not isinstance(meta, dict) or meta.get("operation") != "delegate"
            or "requested_repo_path" not in meta or meta["requested_repo_path"] is not None):
        return {}
    folder = Path(task_dir)
    return {key: str(folder / relative) for _, key, relative, _ in INITIAL_DOCUMENTS}


def _workspace_keys(task: sqlite3.Row) -> set[str]:
    path = _workspace_path(task)
    key = task["repo_key"]
    if key is None:
        try:
            key = repository_key(Path(path))
        except TaskStoreError:
            # 旧目录可能已不存在。仍保留已登记的路径，启动时再报告真实错误。
            key = path
    return {path, key}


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
    source_meta: dict | None = None, state: str = "pending",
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
        " VALUES (?,?,?,?,?,?,?,?,?) RETURNING message_id", (dedupe_key, *values, state),
    ).fetchone()[0]


class V1TaskStore:
    """R2 五表。仅打开显式的新库路径，不回退到旧库。"""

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

    def old_confirmed_run_ids(self, keep: int) -> set[str]:
        """按已确认结束的账本顺序，识别可清理诊断文件的班次。"""
        with self._database() as db:
            return {row[0] for row in db.execute(
                "SELECT run_id FROM task_runs WHERE worker_stop_confirmed=1 "
                "AND status IN ('completed','failed','stopped') AND finished_at IS NOT NULL "
                "ORDER BY finished_at DESC, rowid DESC LIMIT -1 OFFSET ?", (keep,),
            )}

    def _check_schema(self, db: sqlite3.Connection, schema: str) -> None:
        self._check_integrity(db)
        expected = {" ".join(stmt.split()) for stmt in schema.split(";") if stmt.strip()}
        actual = {" ".join(sql.split()) for (sql,) in db.execute(
            "SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL AND name!='sqlite_sequence'",
        )}
        if actual != expected or db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise TaskStoreError("V1 任务账本结构或外键不一致，已拒绝写入")

    def _migrate_messages(
        self, db: sqlite3.Connection, old_schema: str, new_schema: str, *, target_version: int,
    ) -> None:
        self._check_schema(db, old_schema)
        sequence = db.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='agent_messages'",
        ).fetchone()
        db.execute("ALTER TABLE agent_messages RENAME TO agent_messages_previous")
        table, *indexes = message_schema(new_schema)
        db.execute(table)
        db.execute("INSERT INTO agent_messages SELECT * FROM agent_messages_previous")
        db.execute("DROP TABLE agent_messages_previous")
        for statement in indexes:
            db.execute(statement)
        if sequence is not None:
            # 即使历史消息曾删除，也不能重新发放用过的 message_id。
            changed = db.execute(
                "UPDATE sqlite_sequence SET seq=max(seq,?) WHERE name='agent_messages'",
                (sequence[0],),
            ).rowcount
            if not changed:
                db.execute("INSERT INTO sqlite_sequence(name,seq) VALUES ('agent_messages',?)",
                           (sequence[0],))
        self._check_schema(db, new_schema)
        db.execute(f"PRAGMA user_version={target_version}")

    def _open_schema(self, db: sqlite3.Connection, *, existing: bool) -> None:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if existing and version in (11, 12):
            with db:
                db.execute("BEGIN IMMEDIATE")
                # 取写锁后重读版本。任一步失败时，整次打开的升级一起回滚。
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 11:
                    self._migrate_messages(db, V1_SCHEMA_V11, V1_SCHEMA_V12, target_version=12)
                    version = 12
                if version == 12:
                    self._migrate_messages(db, V1_SCHEMA_V12, V1_SCHEMA, target_version=13)
                    version = 13
        if (existing and version != V1_SCHEMA_VERSION) or (not existing and version != 0):
            raise TaskStoreError(f"不支持的 V1 任务账本版本：{version}")
        if existing:
            self._check_schema(db, V1_SCHEMA)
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
    def _active_tasks(db: sqlite3.Connection) -> list[sqlite3.Row]:
        return db.execute(
            "SELECT t.* FROM task_runs r JOIN tasks t USING(task_id)"
            f" WHERE r.status IN ({ACTIVE_RUN_STATES})",
        ).fetchall()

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
            "task_dir": task["task_dir"], "workspace_path": _workspace_path(task),
            "blocked_by_run_id": blocker["run_id"] if blocker else None,
            "blocked_by_status": blocker["status"] if blocker else None,
        }

    def _delegate_receipt(self, db: sqlite3.Connection, msg: sqlite3.Row) -> dict:
        receipt = self._call_receipt(db, msg)
        receipt["initial_documents"] = _initial_document_locations(
            receipt["task_dir"], msg["source_meta"],
        )
        return receipt

    @staticmethod
    def _previous_call(db: sqlite3.Connection, key: str) -> sqlite3.Row | None:
        return db.execute(
            "SELECT * FROM agent_messages WHERE dedupe_key=?", (key,),
        ).fetchone()

    def _delegate_replay(
        self, db: sqlite3.Connection, key: str, title: str, description: str,
        message: str | None, meta: dict,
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
        return self._delegate_receipt(db, row)

    def delegate(
        self, *, operation_id: str, title: str, description: str, message: str | None = None,
        repo_path: Path | None = None, agents_md: str | None = None, progress_md: str | None = None,
        task_md: str | None = None,
    ) -> dict:
        """目录准备成功后，在同一事务登记任务、首班及首条指令。"""
        key = self._call_key(operation_id)
        if any(not isinstance(value, str) or not value.strip() for value in (title, description)):
            raise TaskStoreError("title 和 description 必须是非空文字")
        if message is not None and not isinstance(message, str):
            raise TaskStoreError("message 必须是非空文字")
        requested_repo = os.path.abspath(repo_path) if repo_path is not None else None
        documents = {}
        for field, body in (("agents_md", agents_md), ("progress_md", progress_md),
                            ("task_md", task_md)):
            if body is not None:
                if not isinstance(body, str):
                    raise TaskStoreError(f"{field} 必须是字符串")
                documents[field] = body
        if requested_repo is not None and documents:
            raise TaskStoreError(
                f"已有目录只需启动 prompt（message），请省略 {'、'.join(documents)} 后重新调用"
                " delegate_task。本次未创建任务、未新增排队，也未写入用户目录。",
            )
        meta = {"operation": "delegate", "requested_repo_path": requested_repo}
        meta.update(documents)
        # 先识别已提交的调用。旧记录可原样重放，无需补新字段或恢复目录。
        with self._database() as db, db:
            db.execute("BEGIN")
            if receipt := self._delegate_replay(db, key, title, description, message, meta):
                return receipt
        canonical = repo_key = None
        if repo_path is None:
            missing = [f"{field}（{relative}：{purpose}）"
                       for field, _, relative, purpose in INITIAL_DOCUMENTS
                       if not documents.get(field, "").strip()]
            if message is None or not message.strip():
                missing.append("message（启动 prompt）")
            if missing:
                raise TaskStoreError(
                    f"新环境启动材料不完整：{'、'.join(missing)}。"
                    "请补齐非空正文后重新调用 delegate_task。本次未创建任务、未新增排队。",
                )
        else:
            if message is None or not message.strip():
                raise TaskStoreError("message 必须是非空启动 prompt。本次未创建任务、未新增排队。")
            canonical = resolve_workspace(repo_path)
            repo_key = repository_key(canonical)
        with self._write() as db:
            if receipt := self._delegate_replay(db, key, title, description, message, meta):
                return receipt
            task_id, sub_id = uuid4().hex, uuid4().hex
            task_dir = self.task_root / task_id
            # 在既有写事务内先去重、再创建，避免同次调用争抢出两个目录。
            try:
                create_task_directory(task_dir, documents=documents)
            except (OSError, RuntimeError, UnicodeError) as exc:
                raise TaskStoreError(f"无法初始化任务目录 {task_dir}：{exc}") from exc
            if canonical is None:
                canonical, repo_key = task_dir, repository_key(task_dir)
            db.execute(
                "INSERT INTO tasks (task_id,sub_id,title,description,task_dir,repo_path,repo_key)"
                " VALUES (?,?,?,?,?,?,?)",
                (task_id, sub_id, title, description, str(task_dir), str(canonical), repo_key),
            )
            run_id = self._new_run(db, task_id)
            self._instruction(db, self._task(db, task_id), run_id, key, message, meta)
            return self._delegate_receipt(db, self._previous_call(db, key))

    def update_task(
        self, task_id: str, *, operation_id: str, title: str | None = None,
        description: str | None = None,
    ) -> dict:
        """更新任务元数据，操作回执与修改同时提交。"""
        if not isinstance(task_id, str) or not task_id.strip():
            raise TaskStoreError("task_id 必须是非空文字")
        changes = {field: value for field, value in (
            ("title", title), ("description", description),
        ) if value is not None}
        for field, value in changes.items():
            if not isinstance(value, str):
                raise TaskStoreError(f"{field} 必须是字符串")
        if not changes or any(not value.strip() for value in changes.values()):
            raise TaskStoreError("请提供非空 title 和/或 description。本次未修改任何任务。")
        key = self._call_key(operation_id)
        source = {"operation": "update_task"}
        with self._write() as db:
            self._task(db, task_id)
            previous = self._previous_call(db, key)
            if previous is None:
                db.execute(
                    "UPDATE tasks SET title=coalesce(?,title),description=coalesce(?,description)"
                    " WHERE task_id=?", (title, description, task_id),
                )
            # 复用已有消息去重比较，但已处理控制记录不会进入任何 Inbox。
            _insert_agent_message(
                db, dedupe_key=key, sender_id="secretary", recipient_id="secretary",
                kind="control", content=changes, task_id=task_id, source_meta=source,
                state="handled",
            )
            task = self._task(db, task_id)
            return {field: task[field] for field in ("task_id", "title", "description")}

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
            active = self._active_tasks(db)
            if len(active) >= WORKER_LIMIT:
                return None
            candidates = db.execute(
                "SELECT r.run_id,t.* FROM task_runs r JOIN tasks t USING(task_id)"
                " WHERE r.status='queued' ORDER BY r.created_at,r.rowid",
            )
            row = candidates.fetchone()
            if row is not None and active:
                occupied = set().union(*(_workspace_keys(task) for task in active))
                active_ids = {task["task_id"] for task in active}
                while row is not None and (
                    row["task_id"] in active_ids or not occupied.isdisjoint(_workspace_keys(row))
                ):
                    row = candidates.fetchone()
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
            run = db.execute(
                "UPDATE task_runs SET status='running',worker_pid=?,started_at=CURRENT_TIMESTAMP"
                " WHERE run_id=? AND status='starting' AND worker_nonce=?"
                " AND (worker_pid IS NULL OR worker_pid=?) RETURNING task_id",
                (pid, run_id, nonce, pid),
            ).fetchone()
            if run is None:
                return False
            task = self._task(db, run["task_id"])
            _insert_agent_message(
                db, dedupe_key=f"run:{run_id}:started", sender_id=f"worker:{task['sub_id']}",
                recipient_id="secretary", kind="run_started", task_id=task["task_id"],
                run_id=run_id,
                content={"text": f"任务「{task['title']}」的班次已开工。", "run_status": "running"},
            )
            return True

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
                " AND kind IN ('instruction','job_result','subagent_result') LIMIT 1", (run_id,),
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
            f" AND state IN {states} AND kind IN ('instruction','job_result','subagent_result')",
            ("handled" if status == "completed" else "interrupted", error_summary, run_id),
        )
        if status == "failed":
            db.execute(
                "UPDATE agent_messages SET state='interrupted',error_summary=?"
                " WHERE run_id=? AND kind IN ('job_result','subagent_result') AND state='pending'",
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
            return self._request_stop(db, task_id, cancel_queued=cancel_queued, target=target)

    def _request_stop(
        self, db: sqlite3.Connection, task_id: str, *,
        cancel_queued: bool, target: StopTarget | None,
    ) -> dict:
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

    def note_unconfirmed(self, run_id: str, detail: str) -> bool:
        """已保存的最终回复及停止意图仍可在之后核实结算。"""
        with self._write() as db:
            changed = db.execute(
                "UPDATE task_runs SET status=CASE WHEN status IN ('starting','running')"
                " THEN 'unconfirmed' ELSE status END,error_summary=? WHERE run_id=?"
                f" AND status IN ({ACTIVE_RUN_STATES})"
                " AND (status IN ('starting','running') OR error_summary IS NOT ?)",
                (detail, run_id, detail),
            )
            return changed.rowcount > 0

    def queue_reason(self, run_id: str) -> str | None:
        with self._database() as db, db:
            db.execute("BEGIN")
            run = self._run(db, run_id)
            if run["status"] != "queued":
                return None
            task = self._task(db, run["task_id"])
            active = self._active_tasks(db)
            if any(owner["task_id"] == task["task_id"] for owner in active):
                return "previous_run"
            keys = _workspace_keys(task) if active else set()
            if any(not keys.isdisjoint(_workspace_keys(owner)) for owner in active):
                return "repository_busy"
            if len(active) >= WORKER_LIMIT:
                return "capacity"
        return None

    def get_run(self, run_id: str) -> dict:
        """读取单班事实，供可信生产者核对所属执行。"""
        with self._database() as db:
            return dict(self._run(db, run_id))

    def is_task_directory(self, directory: Path) -> bool:
        """按已登记的材料目录精确判断，避免把其他私有目录视为任务目录。"""
        with self._database() as db:
            return db.execute(
                "SELECT 1 FROM tasks WHERE task_dir=?", (str(directory),),
            ).fetchone() is not None

    def is_registered_worker(self, sub_id: str) -> bool:
        """核实会话文件名对应已登记的固定 Worker。"""
        with self._database() as db:
            return db.execute(
                "SELECT 1 FROM tasks WHERE sub_id=?", (sub_id,),
            ).fetchone() is not None

    def get_task(self, task_id: str) -> dict:
        """只读获取任务、活动班、排队班及最近班。"""
        with self._database() as db, db:
            db.execute("BEGIN")
            task = self._task(db, task_id)
            first_instruction = db.execute(
                "SELECT source_meta FROM agent_messages WHERE task_id=?"
                " AND kind='instruction' AND sender_id='secretary' ORDER BY message_id LIMIT 1",
                (task_id,),
            ).fetchone()
            initial_documents = _initial_document_locations(
                task["task_dir"], first_instruction["source_meta"] if first_instruction else None,
            )
            pending = db.execute(
                "SELECT count(*) FROM agent_messages WHERE task_id=?"
                " AND kind='instruction' AND state='pending'", (task_id,),
            ).fetchone()[0]
            last_finished = self._last_finished(db, task_id)
            return {**dict(task), **self._task_runs(db, task_id),
                    "workspace_path": _workspace_path(task),
                    "initial_documents": initial_documents,
                    "pending_instruction_count": pending,
                    "last_finished_run": dict(last_finished) if last_finished else None}

    @staticmethod
    def _last_finished(db: sqlite3.Connection, task_id: str) -> sqlite3.Row | None:
        return db.execute(
            "SELECT * FROM task_runs WHERE task_id=? AND finished_at IS NOT NULL"
            " ORDER BY finished_at DESC,rowid DESC LIMIT 1", (task_id,),
        ).fetchone()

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

    def recent_tasks(self) -> list[dict[str, str]]:
        """按实际活动取五条任务近况，仅用于秘书请求。"""
        with self._database() as db, db:
            db.execute("BEGIN")
            rows = db.execute("""
                SELECT t.task_id,t.title,t.description FROM tasks t
                ORDER BY max(t.created_at,
                    coalesce((SELECT max(max(created_at,coalesce(started_at,''),
                                             coalesce(finished_at,'')))
                              FROM task_runs WHERE task_id=t.task_id),''),
                    coalesce((SELECT max(created_at) FROM agent_messages
                              WHERE task_id=t.task_id),'')
                ) DESC,t.rowid DESC LIMIT 5
            """).fetchall()
            recent = []
            for row in rows:
                task_id = row["task_id"]
                runs = self._task_runs(db, task_id)
                current = (runs["active_run"] or runs["queued_run"]
                           or self._last_finished(db, task_id) or runs["latest_run"])
                description = " ".join(row["description"].split())
                if len(description) > 80:
                    description = description[:80] + "…"
                recent.append({
                    "task_id": task_id, "title": row["title"],
                    "status": current["status"] if current is not None else "尚无班次",
                    "description": description,
                })
            return recent
