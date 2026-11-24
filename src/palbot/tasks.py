"""秘书任务工具的输入校验与任务账本协调。"""

import json
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from palbot.input import QuestionReply
from palbot.task_artifacts import TaskArtifacts
from palbot.task_messages import TaskMessages, insert_message
from palbot.task_outbox import OutboxPart, TaskOutbox
from palbot.task_store import StopTarget, TaskStore, TaskStoreError, V1TaskStore
from palbot.tools import _shell_secret_values
from palbot.worker_approvals import WorkerApprovals
from palbot.worker_progress import preview

if TYPE_CHECKING:
    from palbot.task_notifications import TaskDispatch, V1TaskDispatch

NOT_SCHEDULED = "已登记，本阶段尚未接通后台执行。"


class TaskCoordinator:
    def __init__(self, store: TaskStore, *, artifact_root: Path | None = None) -> None:
        self.store = store
        self.generation = uuid4().hex
        self.messages = TaskMessages(store)
        self.artifacts = TaskArtifacts(store, artifact_root)
        self.outbox = TaskOutbox(store)
        self.approvals = WorkerApprovals(store, self.generation)
        self.dispatch: TaskDispatch | None = None

    def delegate_task(
        self, *, session_path: Path | None, call_id: str, workspace: Path,
        title: str, goal: str, repo_path: str | None = None, attachments: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """为秘书登记一件新任务，保留固定负责人。"""
        if session_path is None or not call_id:
            raise TaskStoreError("缺少秘书会话或工具调用标识")
        if not isinstance(title, str) or not title.strip():
            raise TaskStoreError("title 必须是非空文字")
        if not isinstance(goal, str) or not goal.strip():
            raise TaskStoreError("goal 必须是非空文字")
        repo = None
        if repo_path is not None:
            if not isinstance(repo_path, str) or not repo_path.strip() or "\0" in repo_path:
                raise TaskStoreError("repo_path 必须是合法的目录路径")
            try:
                repo = workspace / Path(repo_path.strip()).expanduser()
            except RuntimeError as exc:
                raise TaskStoreError("无法解析 repo_path") from exc
        receipt = self.store.register_task(
            scope=str(session_path.resolve()), intent_id=call_id, generation=self.generation,
            title=title.strip(), goal=goal.strip(), repo_path=repo, attachment_refs=attachments,
            record_initial=self.dispatch is not None,
        )
        if self.dispatch is not None:
            if receipt["execution"] == "queued":
                # 登记已经提交。附加的状态查询失败时，仍须如实返回受理回执。
                try:
                    receipt["queue_reason"] = self.dispatch.queue_reason(receipt["run_id"])
                except (sqlite3.Error, TaskStoreError):
                    pass
            self.dispatch.wake.set()
        return {**receipt, "scheduler_ready": self.dispatch is not None,
                "message": "已受理，请查看班次状态。" if self.dispatch else NOT_SCHEDULED}

    def list_tasks(self, query: str = "", offset: int = 0) -> dict[str, Any]:
        """搜索已有任务，空查询列出最近登记的任务。"""
        if not isinstance(query, str):
            raise TaskStoreError("query 必须是文字")
        if type(offset) is not int or not 0 <= offset <= 2**63 - 1:
            raise TaskStoreError("offset 必须是有效的非负整数")
        result = self.store.list_tasks(query.strip(), offset=offset)
        if self.dispatch is not None:
            for row in result["tasks"]:
                row["progress"] = self.dispatch.progress(row)
        return {**result, "scheduler_ready": self.dispatch is not None}

    def get_worker_progress(
        self, *, sub_id: str | None = None, task_id: str | None = None,
        run_id: str | None = None, include_recent: bool = False, include_output: bool = False,
    ) -> dict[str, Any]:
        """按可信归属读当前班及少量持久事实，保留旧 task_id 调用。"""
        identities = (sub_id, task_id, run_id)
        if (sub_id is None and task_id is None) or any(
            value is not None and (not isinstance(value, str) or not value.strip())
            for value in identities
        ) or any(type(flag) is not bool for flag in (include_recent, include_output)):
            raise TaskStoreError("请提供有效的 Sub-ID 或任务 ID、班次及布尔选项")
        with self.store._database() as db, db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT t.task_id,t.sub_id,t.title,t.status,r.run_id,r.status AS execution,"
                " r.outcome,r.started_at,r.ended_at,o.snapshot"
                " FROM tasks t JOIN runs r ON r.run_id=(SELECT run_id FROM runs"
                " WHERE task_id=t.task_id ORDER BY rowid DESC LIMIT 1)"
                " LEFT JOIN worker_observations o ON o.run_id=r.run_id"
                " WHERE (? IS NULL OR t.sub_id=?) AND (? IS NULL OR t.task_id=?)"
                " AND (? IS NULL OR r.run_id=?)",
                (sub_id, sub_id, task_id, task_id, run_id, run_id),
            ).fetchone()
            if row is None:
                raise TaskStoreError("任务、工人或当前班次不匹配")
            task = dict(row)
            task_id, run_id = task["task_id"], task["run_id"]
            pending = db.execute(
                "SELECT COUNT(*) FROM task_messages m JOIN task_inbox USING(message_id)"
                " WHERE m.task_id=? AND m.target='worker' AND (m.run_id IS NULL OR m.run_id=?)",
                (task_id, run_id),
            ).fetchone()[0]
            checkpoint = db.execute(
                "SELECT r.report_id AS checkpoint_id,r.kind AS source,r.text FROM task_reports r"
                " WHERE r.task_id=? AND r.settled_at IS NOT NULL AND r.artifact_ids!='[]'"
                " AND (r.kind='note' OR EXISTS (SELECT 1 FROM task_deliveries"
                " WHERE delivery_id=r.report_id AND task_id=r.task_id))"
                " AND NOT EXISTS (SELECT 1 FROM recovery_issues i WHERE i.task_id=r.task_id"
                " AND ((i.kind='delivery' AND i.reference=r.report_id) OR (i.kind='artifact'"
                " AND i.reference IN (SELECT value FROM json_each(CASE WHEN"
                " json_valid(r.artifact_ids) THEN r.artifact_ids ELSE '[]' END)))))"
                " ORDER BY r.rowid DESC LIMIT 1", (task_id,),
            ).fetchone()
            issues = db.execute(
                "SELECT kind,detail FROM recovery_issues WHERE task_id=?"
                " ORDER BY rowid DESC LIMIT 3",
                (task_id,),
            ).fetchall()
            last_valid_delivery = db.execute(
                "SELECT version FROM task_deliveries d WHERE task_id=?"
                " AND EXISTS (SELECT 1 FROM recovery_issues i"
                " WHERE i.task_id=d.task_id AND i.kind='delivery')"
                " AND NOT EXISTS (SELECT 1 FROM recovery_issues i WHERE i.kind='delivery'"
                " AND i.reference=d.delivery_id) ORDER BY version DESC LIMIT 1", (task_id,),
            ).fetchone()
            instruction = None
            if include_recent and pending:
                instruction = db.execute(
                    "SELECT message_id,text FROM task_messages m JOIN task_inbox USING(message_id)"
                    " WHERE m.task_id=? AND m.target='worker' AND m.source='secretary'"
                    " AND (m.run_id IS NULL OR m.run_id=?) ORDER BY m.sequence DESC LIMIT 1",
                    (task_id, run_id),
                ).fetchone()
        raw = task.pop("snapshot")
        recorded = json.loads(raw) if raw else {}
        if self.dispatch is not None:
            progress = self.dispatch.progress(
                task, recorded=recorded, include_recent=include_recent,
                include_output=include_output,
            )
        else:
            progress = {**recorded, "stage": task["execution"], "live": False,
                        "freshness": "last_recorded", "running_jobs": []}
            if task["execution"] in ("running", "starting"):
                progress["stage"] = "unconfirmed"
        secrets = _shell_secret_values(None, self.dispatch.environment) if self.dispatch else {}
        progress["pending_messages"] = pending
        progress["stop_requested"] = progress.get("stop_requested", False) or (
            task["status"] in ("paused", "closed") and task["execution"] in ("starting", "running")
        )
        progress["awaiting_answer"] = task["status"] == "needs_input"
        if not include_recent:
            progress.pop("latest_instruction", None)
        elif instruction is not None:
            progress["latest_instruction"] = {
                "message_id": instruction["message_id"], "delivery": "queued",
                "text": preview(instruction["text"], secrets),
            }
        if checkpoint is not None:
            task["last_checkpoint"] = {
                **dict(checkpoint), "text": preview(checkpoint["text"], secrets),
                "bytes_checked": False,
            }
        else:
            task["last_checkpoint"] = None
        if issues:
            task["recovery_issues"] = [dict(issue) for issue in issues]
        if last_valid_delivery:
            task["last_valid_delivery"] = dict(last_valid_delivery)
        return {**task, "title": preview(task["title"], secrets), "progress": progress}

    def get_task(self, task_id: str) -> dict[str, Any]:
        """按任务 ID 查原目标、负责人和执行记录。"""
        if not isinstance(task_id, str) or not task_id.strip():
            raise TaskStoreError("task_id 必须是非空文字")
        record = self.store.get_task(task_id.strip())
        if record is None:
            raise TaskStoreError("找不到该任务")
        detail = {
            **record, "scheduler_ready": self.dispatch is not None,
            "deliveries": self.artifacts.deliveries(record["task_id"]),
            "last_checkpoint": self.artifacts.latest_checkpoint(record["task_id"]),
        }
        issues = self.store.recovery_issues(record["task_id"])
        if issues:
            detail["recovery_issues"] = issues
            unavailable = {issue["reference"] for issue in issues if issue["kind"] == "delivery"}
            if unavailable:
                for delivery in detail["deliveries"]:
                    delivery["verified"] = delivery["delivery_id"] not in unavailable
                detail["last_valid_delivery"] = next(
                    (row for row in reversed(detail["deliveries"]) if row["verified"]),
                    None,
                )
        unconfirmed = self.artifacts.unconfirmed_artifacts(record["task_id"])
        if unconfirmed:
            detail["unconfirmed_artifacts"] = unconfirmed
            detail["unconfirmed_artifacts_message"] = "找到已登记产物，交付尚未确认。"
        if self.dispatch is not None:
            detail["progress"] = self.dispatch.progress(record)
            with self.store._database() as db:
                stage = detail["progress"]["stage"]
                if (
                    record["status"] == "open" and stage in ("ended", "unconfirmed")
                    and self.store._has_pending_continue(db, record["task_id"], record["run_id"])
                ):
                    detail["continuation_blocked"] = (
                        "已保存继续请求，等待核实原班和所属作业停写。"
                        if stage == "unconfirmed" else
                        "已保存继续请求，未安排后继班。请核对本班结果后明确继续。"
                    )
                (latest_revision,) = db.execute(
                    "SELECT MAX(revision) FROM task_requirements WHERE task_id=?",
                    (record["task_id"],),
                ).fetchone()
                detail["requirement_revision"] = latest_revision
                if detail["deliveries"]:
                    covered = detail["deliveries"][-1]["requirement_revision"]
                    detail["requirements_after_delivery"] = [dict(row) for row in db.execute(
                        "SELECT revision,text FROM task_requirements WHERE task_id=?"
                        " AND revision>? ORDER BY revision", (record["task_id"], covered),
                    )]
                approval = db.execute(
                    "SELECT a.request_id,a.tool,a.decision,a.expires_at,a.consumed_at,"
                    " m.text AS unused_reason FROM worker_approvals a LEFT JOIN task_messages m"
                    " ON m.message_id='unused-approval:' || a.request_id"
                    " WHERE a.task_id=? ORDER BY a.rowid DESC LIMIT 1", (record["task_id"],),
                ).fetchone()
                if approval:
                    detail["approval"] = {
                        **dict(approval),
                        "expired": approval["expires_at"] <= self.approvals.clock(),
                    }
                question = db.execute(
                    "SELECT report_id AS question_id,text FROM task_reports"
                    " WHERE task_id=? AND run_id=? AND kind='question' AND settled_at IS NOT NULL",
                    (record["task_id"], record["run_id"]),
                ).fetchone()
                detail["question"] = dict(question) if question else None
                detail["notifications"] = [dict(row) for row in db.execute(
                    "SELECT m.event_id,p.part,p.status FROM task_outbox_parts p"
                    " JOIN task_outbox o USING(outbox_id) JOIN task_messages m"
                    " ON m.message_id=o.source_message_id WHERE m.task_id=?"
                    " ORDER BY o.rowid DESC,p.part LIMIT 20", (record["task_id"],),
                )]
        return detail

    def control_task(
        self, task_id: str, action: str, *, intent_id: str, message: str = "",
        attachments: tuple[str, ...] = (), question_id: str | None = None,
    ) -> dict[str, Any]:
        """同事务处理材料和明确的任务意图。"""
        if action not in ("message", "continue", "pause", "close", "answer"):
            raise TaskStoreError("无效的任务操作")
        if not isinstance(message, str) or not intent_id or (
            action in ("message", "answer") and not (message.strip() or attachments)
        ) or (question_id is not None and action != "answer"):
            raise TaskStoreError("缺少消息或可信意图标识")
        if action == "continue" and self.dispatch is not None:
            self.dispatch.reconcile_task(task_id)
        digest = self.store._digest(action, task_id, message, question_id, *attachments)
        with self.store._write() as db:
            if previous := self.store._replay(db, "task-control", intent_id, digest):
                return self.store._receipt(db, previous)
            latest = db.execute(
                "SELECT r.*,t.status AS task_status FROM runs r JOIN tasks t USING(task_id)"
                " WHERE task_id=? ORDER BY r.rowid DESC LIMIT 1", (task_id,),
            ).fetchone()
            if latest is None:
                raise TaskStoreError("找不到该任务")
            run_id = latest["run_id"]
            stopping = action in ("pause", "close")
            active = latest["status"] in ("starting", "running")
            desired_stop = "closed" if (
                action == "close" or latest["task_status"] == "closed"
            ) else "paused"
            notify_stop = stopping and active and latest["task_status"] != desired_stop
            revision = None
            if (message or attachments) and action != "answer":
                revision = db.execute(
                    "SELECT MAX(revision)+1 FROM task_requirements WHERE task_id=?", (task_id,),
                ).fetchone()[0]
                db.execute("INSERT INTO task_requirements VALUES (?,?,?)",
                           (task_id, revision, message))
            if action == "answer":
                report = db.execute(
                    "SELECT run_id,settled_at FROM task_reports WHERE report_id=? AND task_id=?"
                    " AND kind='question'", (question_id, task_id),
                ).fetchone()
                if report is None:
                    raise TaskStoreError("答复必须定位原问题")
                if (
                    latest["task_status"] == "needs_input" and report["run_id"] == run_id
                    and report["settled_at"] is not None
                ):
                    db.execute("UPDATE tasks SET status='open' WHERE task_id=?", (task_id,))
                    run_id = self.store._continue_run(db, task_id, self.generation)
            elif action == "continue" and not active:
                run_id = self.store._continue_run(db, task_id, self.generation)
                if run_id != latest["run_id"]:
                    self.approvals.bind_saved_decision(db, task_id, latest["run_id"], run_id)
            elif stopping:
                db.execute("UPDATE tasks SET status=? WHERE task_id=?",
                           (desired_stop, task_id))
                if latest["status"] == "queued":
                    db.execute(
                        "UPDATE runs SET status='ended',outcome='stopped_before_start',"
                        " ended_at=CURRENT_TIMESTAMP WHERE run_id=?", (run_id,),
                    )
            if message or attachments or action == "continue":
                kind = "answer" if action == "answer" else "requirement"
                if (
                    action == "continue" and active and latest["task_status"] == "open"
                    and latest["generation"] == self.generation
                ):
                    kind = "continue"
                text = message
                if action == "continue" and not text:
                    text = "请继续处理原任务。"
                insert_message(
                    db, task_id, f"task-control:{intent_id}", target="worker", source="secretary",
                    kind=kind, text=text, attachment_refs=attachments,
                    question_id=question_id,
                    requirement_revision=revision,
                )
            if notify_stop:
                insert_message(
                    db, task_id, f"{run_id}:stop:{desired_stop}",
                    target="worker", source="secretary",
                    kind="stop", text="请停下新工作、清理所属作业、保存进度并报告 stopped。",
                    run_id=run_id,
                )
            db.execute("INSERT INTO task_intents VALUES (?,?,?,?)",
                       ("task-control", intent_id, digest, run_id))
            receipt = self.store._receipt(db, run_id)
        if self.dispatch is not None:
            if notify_stop:
                self.dispatch.signal_pause(run_id)
            self.dispatch.wake.set()
        return receipt

    def question_for_reply(self, owner: int, message_id: int) -> tuple[str, str] | None:
        """原消息回执与已结算的普通问题绑定。"""
        with self.store._database() as db:
            row = db.execute(
                "SELECT m.task_id,m.question_id FROM task_outbox_parts p"
                " JOIN task_outbox o USING(outbox_id)"
                " JOIN task_messages m ON m.message_id=o.source_message_id"
                " WHERE p.status='sent' AND p.kind='text' AND p.receipt=?"
                " AND m.kind='question'", (f"tg:{owner}:{message_id}",),
            ).fetchone()
            return tuple(row) if row else None

    def run_live_tool(
        self, name: str, args: dict, *, intent_id: str, attachments: tuple[str, ...],
        question_replies: tuple[QuestionReply, ...] = (),
    ) -> dict:
        """模型只能从当前输入选择附件，不能提供任意文件路径。"""
        if self.dispatch is None:
            raise TaskStoreError("任务执行入口未启用")
        if name == "get_worker_progress":
            if set(args) - {"sub_id", "task_id", "run_id", "include_recent", "include_output"}:
                raise TaskStoreError("无效的进度查询参数")
            return self.get_worker_progress(**args)
        if name == "send_task_delivery":
            if set(args) != {"task_id", "delivery_id", "artifact_id"}:
                raise TaskStoreError("发送固定成果需要任务、交付和成果 ID")
            self.artifacts.resolve_delivery_artifact(**args)
            outbox_id = self.outbox.enqueue(
                f"task-file:{intent_id}", (OutboxPart("file", args),),
            )
            return {"outbox_id": outbox_id, "message": "已安排发送固定成果，等待 Telegram 回执。"}
        params = dict(args)
        refs = self.select_attachments(params.pop("attachment_indices", None), attachments)
        if set(params) - {
            "task_id", "action", "message", "question_id",
        }:
            raise TaskStoreError("无效的任务参数或重复附件")
        if name == "send_worker_message":
            params["action"] = "message"
        action = params.get("action")
        if action in ("pause", "close"):
            # 引用可以帮助定位任务，停手请求无需作为原问题的答复登记。
            params.pop("question_id", None)
        if action == "answer" and question_replies:
            matched = {reply.question_id for reply in question_replies
                       if reply.task_id == params.get("task_id")}
            if not matched:
                raise TaskStoreError("答复任务与当前 Telegram 引用不符")
            if params.get("question_id") is None and len(matched) == 1:
                params["question_id"] = next(iter(matched))
            elif params.get("question_id") not in matched:
                raise TaskStoreError("请使用当前 Telegram 引用的原问题 ID")
        return self.control_task(
            **params, intent_id=intent_id, attachments=refs,
        )

    @staticmethod
    def select_attachments(
        indices: list[int] | None, attachments: tuple[str, ...],
    ) -> tuple[str, ...]:
        if indices is None:
            return attachments
        if not isinstance(indices, list) or any(
            type(index) is not int or not 1 <= index <= len(attachments) for index in indices
        ) or len(set(indices)) != len(indices):
            raise TaskStoreError("附件编号须唯一且指向当前输入")
        return tuple(attachments[i-1] for i in sorted(indices))


class V1TaskCoordinator:
    """R2 五工具协调器。可信调用身份由秘书循环注入。"""

    def __init__(self, store: V1TaskStore) -> None:
        self.store = store
        self.generation = uuid4().hex
        self.dispatch: V1TaskDispatch | None = None

    def delegate_task(
        self, title: str, description: str, message: str, repo_path: str | None = None, *,
        operation_id: str, workspace: Path,
    ) -> dict:
        repo = None
        if repo_path is not None:
            if not isinstance(repo_path, str) or not repo_path.strip() or "\0" in repo_path:
                raise TaskStoreError("repo_path 必须是合法的目录路径")
            try:
                repo = workspace / Path(repo_path.strip()).expanduser()
            except RuntimeError as exc:
                raise TaskStoreError("无法解析 repo_path") from exc
        result = self.store.delegate(operation_id=operation_id, title=title,
                                     description=description, message=message, repo_path=repo)
        if self.dispatch is None:
            return {**result, "scheduler_ready": False, "acknowledgement": NOT_SCHEDULED}
        self.dispatch.wake.set()
        return {**result, "scheduler_ready": True,
                "queue_reason": self._queue_reason(result["run_id"])}

    def send_worker_message(self, task_id: str, message: str, *, operation_id: str) -> dict:
        result = self.store.send_worker_message(task_id, message, operation_id=operation_id)
        if self.dispatch is not None:
            self.dispatch.notify_input(result["run_id"])
            result["queue_reason"] = self._queue_reason(result["run_id"])
        return result

    def _queue_reason(self, run_id: str) -> str | None:
        try:
            return self.dispatch.queue_reason(run_id)
        except (sqlite3.Error, TaskStoreError):
            # 登记已提交，附加信息失败不应让调用方认为可再次派工。
            return None

    def list_tasks(self, query: str = "", offset: int = 0) -> dict:
        if not isinstance(query, str):
            raise TaskStoreError("query 必须是文字")
        if type(offset) is not int or not 0 <= offset <= 2**63 - 1:
            raise TaskStoreError("offset 必须是有效的非负整数")
        return self.store.list_tasks(query.strip(), offset=offset)

    def get_task(
        self, task_id: str, include_recent: bool = False, include_output: bool = False,
    ) -> dict:
        if not isinstance(task_id, str) or not task_id.strip():
            raise TaskStoreError("task_id 必须是非空文字")
        if any(type(flag) is not bool for flag in (include_recent, include_output)):
            raise TaskStoreError("include_recent 和 include_output 必须是布尔值")
        task = self.store.get_task(task_id)
        if self.dispatch is None:
            if include_recent or include_output:
                task["progress_available"] = False
            return task
        from palbot.worker_runtime import read_worker_progress

        live = None
        if (active := task["active_run"]) is not None:
            live = self.dispatch.live_progress(
                active["run_id"], include_recent=include_recent, include_output=include_output,
            )
        if (queued := task["queued_run"]) is not None:
            queued["queue_reason"] = self.dispatch.queue_reason(queued["run_id"])
        secrets = _shell_secret_values(None, self.dispatch.environment)
        for key in ("active_run", "latest_run", "last_finished_run"):
            if (run := task[key]) is not None and run["final_response"] is not None:
                response = run["final_response"]
                run["final_response"] = preview(response, secrets, 4096)
                if len(response.encode()) > 4096:
                    run["final_response_truncated"] = True
                    run["history_path"] = str(
                        self.store.db_path.parent.resolve() / "workers" / f"{task['sub_id']}.jsonl",
                    )
        return {**task, "live_progress": live, "progress_document": read_worker_progress(
            Path(task["task_dir"]), secrets,
        )}

    def stop_task_run(
        self, task_id: str, cancel_queued: bool = True, *, target: StopTarget | None = None,
    ) -> dict:
        if self.dispatch is not None:
            return self.dispatch.request_stop(task_id, cancel_queued=cancel_queued, target=target)
        return self.store.request_stop(task_id, cancel_queued=cancel_queued, target=target)

    def run_tool(
        self, name: str, args: dict, *, operation_id: str | None, workspace: Path,
        stop_targets: dict[str, StopTarget] | None,
    ) -> dict:
        """工具参数与可信标识分开，停止的重复交付保留原班次绑定。"""
        if name == "list_tasks":
            return self.list_tasks(**args)
        if name == "get_task":
            return self.get_task(**args)
        if not operation_id:
            raise TaskStoreError("缺少可信工具调用标识")
        if name == "delegate_task":
            return self.delegate_task(**args, operation_id=operation_id, workspace=workspace)
        if name == "send_worker_message":
            return self.send_worker_message(**args, operation_id=operation_id)
        if name != "stop_task_run":
            raise TaskStoreError("未知任务工具")
        target = stop_targets.get(operation_id) if stop_targets is not None else None
        result = self.stop_task_run(**args, target=target)
        binding = result.pop("target")
        if stop_targets is not None:
            stop_targets[operation_id] = binding
        return result
