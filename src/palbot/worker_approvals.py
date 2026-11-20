"""Worker 单次审批和后继班登记，使用既有任务账本。"""

import math
import sqlite3
import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from palbot.task_messages import insert_message
from palbot.task_store import TaskStore, TaskStoreError
from palbot.tool_context import WORKER_FILE_TOOLS, ToolContext, WorkerOperation


def _active_run(db: sqlite3.Connection, worker: ToolContext) -> sqlite3.Row:
    row = db.execute(
        "SELECT t.status AS task_status,t.task_dir,t.repo_path,r.status,r.generation"
        " FROM tasks t JOIN runs r USING(task_id)"
        " WHERE t.task_id=? AND t.sub_id=? AND r.run_id=?",
        (worker.task_id, worker.sub_id, worker.run_id),
    ).fetchone()
    if row is None or row["status"] != "running" or (
        row["task_dir"], row["repo_path"]
    ) != (str(worker.task_dir), str(worker.repo_path) if worker.repo_path is not None else None):
        raise TaskStoreError("审批上下文与当前任务或班次不匹配")
    return row


def _policy(worker: ToolContext) -> tuple[str, str, bool]:
    return worker.policy_revision, worker.permission_mode, worker.sandbox_terminal


def _request(db: sqlite3.Connection, task_id: str, request_id: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM worker_approvals WHERE task_id=? AND request_id=?",
        (task_id, request_id),
    ).fetchone()
    if row is None:
        raise TaskStoreError("审批请求不属于该任务")
    return row


def _clear_notice(db: sqlite3.Connection, request_id: str) -> None:
    message_id = f"permission:{request_id}"
    db.execute(
        "UPDATE task_messages SET accepted_at=COALESCE(accepted_at,CURRENT_TIMESTAMP)"
        " WHERE message_id=? AND history_id IS NULL", (message_id,),
    )
    db.execute(
        "DELETE FROM task_inbox WHERE message_id IN (SELECT message_id FROM task_messages"
        " WHERE message_id=? AND history_id IS NULL)", (message_id,),
    )


def _unused_notice(db: sqlite3.Connection, request: sqlite3.Row, reason: str) -> None:
    event_id = f"unused-approval:{request['request_id']}"
    if not db.execute("SELECT 1 FROM task_messages WHERE message_id=?", (event_id,)).fetchone():
        insert_message(
            db, request["task_id"], event_id, target="secretary", source="worker",
            kind="failure",
            text=f"原批准的 {request['tool']} 未执行。{reason} 如需执行，请重新审批。",
            run_id=request["successor_run_id"] or request["old_run_id"], event_id=event_id,
        )


class WorkerApprovals:
    def __init__(
        self, store: TaskStore, generation: str, *, clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.generation = generation
        self.clock = clock

    def request(
        self, worker: ToolContext, call_id: str, operation: WorkerOperation, *, expires_at: float,
    ) -> str:
        """保存待收尾的审批。此时还不通知秘书或改变任务状态。"""
        if (
            not call_id or operation.tool not in WORKER_FILE_TOOLS | {"run_shell"}
            or not math.isfinite(expires_at)
        ):
            raise TaskStoreError("审批请求参数无效")
        with self.store._write() as db:
            current = _active_run(db, worker)
            if current["generation"] != self.generation:
                raise TaskStoreError("上一代执行不能创建新审批")
            previous = db.execute(
                "SELECT * FROM worker_approvals WHERE old_run_id=?", (worker.run_id,),
            ).fetchone()
            expected = (call_id, operation.tool, operation.params, *_policy(worker))
            if previous is not None:
                actual = tuple(previous[key] for key in (
                    "call_id", "tool", "params", "policy_revision", "permission_mode",
                    "sandbox_terminal",
                ))
                if actual != expected:
                    raise TaskStoreError("本班已有不同的审批请求")
                return previous["request_id"]
            if expires_at <= self.clock():
                raise TaskStoreError("审批请求已经过期")
            request_id = uuid4().hex
            db.execute(
                "INSERT INTO worker_approvals (request_id,task_id,old_run_id,call_id,tool,"
                " params,policy_revision,permission_mode,sandbox_terminal,expires_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (request_id, worker.task_id, worker.run_id, *expected, expires_at),
            )
            return request_id

    def decide(self, task_id: str, request_id: str, choice: str) -> str | None:
        """可信用户通道提交批准或拒绝，早到时只记决定。"""
        if choice not in ("once", "reject"):
            raise TaskStoreError("Worker 仅支持批准本次或拒绝")
        with self.store._write() as db:
            request = _request(db, task_id, request_id)
            if request["decision"] is not None:
                if request["decision"] == choice:
                    return request["successor_run_id"] if choice == "once" else None
                if choice != "reject" or request["consumed_at"] is not None:
                    raise TaskStoreError("此审批已有不同决定或已经使用")
                db.execute("UPDATE worker_approvals SET decision='reject' WHERE request_id=?",
                           (request_id,))
                db.execute(
                    "UPDATE runs SET status='ended',outcome='approval_revoked_before_start',"
                    " ended_at=CURRENT_TIMESTAMP WHERE run_id=? AND status='queued'",
                    (request["successor_run_id"],),
                )
                _clear_notice(db, request_id)
                return None
            if request["expires_at"] <= self.clock():
                raise TaskStoreError("审批已过期")
            db.execute("UPDATE worker_approvals SET decision=? WHERE request_id=?",
                       (choice, request_id))
            return self._advance(db, _request(db, task_id, request_id))

    def expire(self, task_id: str, request_id: str) -> bool:
        """由协调器在到期后释放本审批的待答状态，保留原记录。"""
        with self.store._write() as db:
            request = _request(db, task_id, request_id)
            if request["expires_at"] > self.clock():
                return False
            self._advance(db, request)
            return True

    def expire_waiting(self) -> None:
        """释放已过期的本代待审批任务，不重新询问或启动。"""
        with self.store._database() as db:
            expired = db.execute(
                "SELECT a.task_id,a.request_id FROM worker_approvals a JOIN tasks t USING(task_id)"
                " JOIN runs r ON r.run_id=a.old_run_id WHERE t.status='needs_input'"
                " AND a.ready_at IS NOT NULL AND a.successor_run_id IS NULL AND a.expires_at<=?"
                " AND r.generation=? AND r.rowid="
                " (SELECT MAX(rowid) FROM runs WHERE task_id=t.task_id)",
                (self.clock(), self.generation),
            ).fetchall()
        for task_id, request_id in expired:
            self.expire(task_id, request_id)

    def complete_old_run(
        self, task_id: str, request_id: str, *, confirm_exit: Callable[[str, str], bool],
    ) -> str | None:
        """确认旧班和后台作业都退出，再公开问题或排一次后继班。"""
        with self.store._database() as db:
            request = _request(db, task_id, request_id)
        if request["ready_at"] is None and not confirm_exit(task_id, request["old_run_id"]):
            return None
        with self.store._write() as db:
            request = _request(db, task_id, request_id)
            if request["ready_at"] is None:
                # 报告签收和审批收尾不能各自结束同一班。
                terminal = db.execute(
                    "SELECT kind,settled_at FROM task_reports WHERE run_id=? AND kind!='note'",
                    (request["old_run_id"],),
                ).fetchone()
                if terminal is not None:
                    if terminal["settled_at"] is not None and terminal["kind"] == "stopped":
                        return None
                    raise TaskStoreError("旧班已有正式报告，先结算该报告")
                changed = db.execute(
                    "UPDATE runs SET status='ended',outcome='awaiting_input',"
                    " ended_at=CURRENT_TIMESTAMP WHERE task_id=? AND run_id=? AND status='running'",
                    (task_id, request["old_run_id"]),
                ).rowcount
                if not changed:
                    raise TaskStoreError("旧班已发生其他结算，审批待核对")
                db.execute("UPDATE worker_approvals SET ready_at=? WHERE request_id=?",
                           (self.clock(), request_id))
                db.execute(
                    "UPDATE tasks SET status='needs_input' WHERE task_id=? AND status='open'",
                    (task_id,),
                )
            return self._advance(db, _request(db, task_id, request_id))

    def _advance(self, db: sqlite3.Connection, request: sqlite3.Row) -> str | None:
        if request["successor_run_id"] is not None:
            return request["successor_run_id"]
        if request["ready_at"] is None:
            return None
        task_id, request_id = request["task_id"], request["request_id"]
        task_status = db.execute("SELECT status FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        latest = db.execute(
            "SELECT run_id,generation FROM runs WHERE task_id=? ORDER BY rowid DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        if (
            task_status[0] != "needs_input" or latest["run_id"] != request["old_run_id"]
            or latest["generation"] != self.generation
        ):
            return None
        if request["expires_at"] <= self.clock() or request["decision"] == "reject":
            db.execute("UPDATE tasks SET status='open' WHERE task_id=?", (task_id,))
            _clear_notice(db, request_id)
            return None
        if request["decision"] is None:
            event_id = f"permission:{request_id}"
            if not db.execute("SELECT 1 FROM task_messages WHERE message_id=?",
                              (event_id,)).fetchone():
                insert_message(
                    db, task_id, event_id, target="secretary", source="worker",
                    kind="permission", text=f"Worker 请求批准 {request['tool']}（{request_id}）",
                    run_id=request["old_run_id"], event_id=event_id,
                )
            return None
        run_id = self.store._insert_run(db, task_id, self.generation, "continue")
        db.execute("UPDATE worker_approvals SET successor_run_id=? WHERE request_id=?",
                   (run_id, request_id))
        db.execute("UPDATE tasks SET status='open' WHERE task_id=?", (task_id,))
        _clear_notice(db, request_id)
        return run_id

    def authorize(
        self, worker: ToolContext, call_id: str, operation: WorkerOperation,
        needs_approval: bool, *, approval_id: str | None = None, ttl: float = 300,
    ) -> str | None:
        """供可信执行器绑定的入口。检查原操作或创建待审批请求。"""
        if approval_id is not None:
            if not self.consume(worker, approval_id, operation):
                raise TaskStoreError("原单次审批已失效、已使用或与操作不匹配")
            return None
        with self.store._database() as db:
            if _active_run(db, worker)["generation"] != self.generation:
                raise TaskStoreError("执行不属于当前调度代际")
        if not needs_approval:
            return None
        return self.request(worker, call_id, operation, expires_at=self.clock() + ttl)

    def approval_for_display(self, task_id: str, request_id: str) -> dict[str, Any] | None:
        """待旧班收尾并确认仍需用户决定后，取出可信的展示参数。"""
        with self.store._database() as db:
            row = _request(db, task_id, request_id)
            task = db.execute(
                "SELECT t.status,r.generation FROM tasks t JOIN runs r USING(task_id)"
                " WHERE t.task_id=? ORDER BY r.rowid DESC LIMIT 1", (task_id,),
            ).fetchone()
        if (
            row["ready_at"] is None or row["decision"] is not None
            or row["expires_at"] <= self.clock() or task["status"] != "needs_input"
            or task["generation"] != self.generation
        ):
            return None
        return dict(row)

    def consume(self, worker: ToolContext, request_id: str, operation: WorkerOperation) -> bool:
        """只允许同任务、指定后继班、原策略和原操作消费一次。"""
        with self.store._write() as db:
            state = _active_run(db, worker)
            row = _request(db, worker.task_id, request_id)
            if (
                row["successor_run_id"] != worker.run_id or row["decision"] != "once"
                or row["consumed_at"] is not None or row["expires_at"] <= self.clock()
                or state["task_status"] != "open" or state["generation"] != self.generation
                or (row["policy_revision"], row["permission_mode"], row["sandbox_terminal"])
                != _policy(worker)
                or (row["tool"], row["params"]) != (operation.tool, operation.params)
            ):
                return False
            db.execute("UPDATE worker_approvals SET consumed_at=? WHERE request_id=?",
                       (self.clock(), request_id))
            return True

    def get(self, task_id: str, request_id: str) -> dict[str, Any]:
        """供秘书端核对原操作参数及当前审批状态。"""
        with self.store._database() as db:
            return dict(_request(db, task_id, request_id))

    def bind_saved_decision(
        self, db: sqlite3.Connection, task_id: str, previous_run_id: str, run_id: str,
    ) -> None:
        """只从原申请班或确认未启动的后继班接回尚未消费的批准。"""
        request = db.execute(
            "SELECT a.*,old.generation AS approval_generation,old.status AS old_status,"
            " prev.generation AS previous_generation,prev.status AS previous_status,"
            " prev.outcome,prev.started_at,e.run_id AS execution_run"
            " FROM worker_approvals a JOIN runs old ON old.run_id=a.old_run_id"
            " JOIN runs prev ON prev.run_id=? LEFT JOIN worker_executions e ON e.run_id=prev.run_id"
            " WHERE a.task_id=? AND a.decision='once' AND a.consumed_at IS NULL"
            " AND a.ready_at IS NOT NULL AND (a.successor_run_id=prev.run_id"
            " OR (a.successor_run_id IS NULL AND a.old_run_id=prev.run_id))",
            (previous_run_id, task_id),
        ).fetchone()
        if request is None:
            return
        if request["expires_at"] <= self.clock():
            reason = "批准已过期。"
        elif (
            request["approval_generation"] != self.generation
            or request["previous_generation"] != self.generation
        ):
            reason = "批准来自上次运行。"
        elif request["old_status"] != "ended" or request["previous_status"] != "ended" or (
            request["successor_run_id"] is not None and (
                request["outcome"] != "stopped_before_start"
                or request["started_at"] is not None or request["execution_run"] is not None
            )
        ):
            reason = "无法确认原后继班从未启动。"
        else:
            db.execute("UPDATE worker_approvals SET successor_run_id=? WHERE request_id=?",
                       (run_id, request["request_id"]))
            return
        _unused_notice(db, request, reason)

    def note_unused_successor(self, db: sqlite3.Connection, run_id: str) -> bool:
        """已尝试启动的后继班结束时，解释为何不会自动重试原批准。"""
        request = db.execute(
            "SELECT * FROM worker_approvals WHERE successor_run_id=?"
            " AND decision='once' AND consumed_at IS NULL", (run_id,),
        ).fetchone()
        if request is None:
            return False
        reason = ("批准已过期。" if request["expires_at"] <= self.clock()
                  else "后继班已结束，原批准未通过执行前检查或未到达执行步骤。")
        _unused_notice(db, request, reason)
        return True
