"""可靠任务消息与输入处理回执，复用唯一 TaskStore 的事务。"""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from palbot.context.session import append_durable_item
from palbot.input import merge_queued_inputs
from palbot.tasks.jobs import TaskNotification
from palbot.tasks.task_store import TaskStoreError, V1TaskStore, _insert_agent_message
from palbot.tooling.tool_context import JobOwner


@dataclass(frozen=True)
class AgentMessage:
    message_id: int
    dedupe_key: str
    sender_id: str
    kind: str
    content: dict
    task_id: str | None
    run_id: str | None
    source_meta: dict | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "AgentMessage":
        return cls(row["message_id"], row["dedupe_key"], row["sender_id"], row["kind"],
                   json.loads(row["content"]), row["task_id"], row["run_id"],
                   json.loads(row["source_meta"]) if row["source_meta"] else None)

    def history_item(self) -> dict:
        """从不可变内容生成独立、可重复交接的历史项。"""
        text = self.content["text"]
        if self.kind == "user_input":
            content = text
            if media := self.content.get("media"):
                content = [*media]
                if text:
                    content.append({"type": "input_text", "text": text})
            item = {"role": "user", "content": content}
            if self.source_meta and self.source_meta.get("reply"):
                item["telegram_reply"] = self.source_meta["reply"]
        else:
            # 归属由可信字段标注。指令可能重绑到下一班，历史身份与正文保持不变。
            origin = f"{self.kind} | 来源 {self.sender_id}"
            if self.task_id is not None:
                origin += f" | 任务 {self.task_id}"
            if self.run_id is not None and self.kind in (
                "run_started", "run_result", "job_result", "subagent_result",
            ):
                origin += f" | 班次 {self.run_id}"
            if self.kind in ("run_started", "run_result"):
                origin += f" | 状态 {self.content['run_status']}"
            if self.kind == "job_result":
                origin += f" | 作业 {self.content['job_id']}"
            if self.kind == "subagent_result":
                origin += f" | 子助手 {self.content['subagent_id']} | 状态 {self.content['status']}"
            if self.kind == "cron_due":
                origin += f" | 定时规则 {self.content['cron_id']}"
            item = TaskNotification(f"{origin}\n{text}").history_item()
        item["message_id"] = self.history_id
        return item

    @property
    def history_id(self) -> str:
        """按 Inbox 去重键复用耐久会话身份。"""
        return _history_id(self.dedupe_key)


def user_payload(item: dict) -> dict:
    """共用现有多模态组装，SQLite 保存原文和本地媒体引用。"""
    content = item["content"]
    if isinstance(content, str):
        return {"text": content}
    return {
        "text": "\n".join(part["text"] for part in content if part["type"] == "input_text"),
        "media": [part for part in content if part["type"] != "input_text"],
    }


def _history_id(dedupe_key: str) -> str:
    return "inbox-v1:" + hashlib.sha256(dedupe_key.encode()).hexdigest()


def _from_inbox(item: dict) -> bool:
    identity = item.get("message_id")
    return isinstance(identity, str) and identity.startswith("inbox-v1:")


def _is_inbox_user(item: dict) -> bool:
    return (_from_inbox(item) and item.get("role") == "user"
            and not item.get("input_source") and not item.get("interrupted")
            and not item.get("telegram_reply"))


def _annotate_interrupted(item: dict) -> dict:
    if not (_from_inbox(item) and item.get("interrupted")):
        return item
    notice = "这条输入所属的秘书回合已中断。以下原文供回顾，按当前新输入决定下一步。"
    content = item["content"]
    if isinstance(content, list):
        content = [{"type": "input_text", "text": notice}, *content]
    else:
        content = f"{notice}\n{content}"
    return {**item, "content": content}


def merge_inbox_user_items(history: list[dict]) -> list[dict]:
    """只合并请求副本中的连续真人输入，历史仍按来源逐条保存。"""
    output = []
    for is_inbox_user, group in groupby(history, key=_is_inbox_user):
        batch = list(group)
        if not is_inbox_user:
            output.extend(_annotate_interrupted(item) for item in batch)
            continue
        if len(batch) == 1:
            output.extend(batch)
            continue
        texts, media = [], []
        image_count = audio_count = 0
        for item in batch:
            content = item["content"]
            if isinstance(content, str):
                texts.append(content)
                continue
            for block in content:
                if block["type"] == "input_text":
                    texts.append(block["text"])
                elif block["type"] == "input_image":
                    image_count += 1
                    media.append({**block, "label": f"[Image #{image_count}]"})
                else:
                    audio_count += 1
                    media.append({**block, "label": f"[Audio #{audio_count}]"})
        text = merge_queued_inputs(texts).text
        if media and text:
            media.append({"type": "input_text", "text": text})
        output.append({**batch[0], "content": media or text})
    return output


class AgentInbox:
    """按可信接收者与班次读取 SQLite；单 Agent 回合内只认领自己的输入。"""

    def __init__(
        self, store: V1TaskStore, recipient_id: str = "secretary", *, run_id: str | None = None,
    ) -> None:
        if recipient_id == "secretary":
            if run_id is not None:
                raise TaskStoreError("秘书 Inbox 不绑定 Worker 班次")
        elif not recipient_id.startswith("worker:") or not run_id:
            raise TaskStoreError("Worker Inbox 必须绑定身份和班次")
        self.store = store
        self.recipient_id = recipient_id
        self.run_id = run_id

    def _scope(self) -> tuple[str, tuple[str, ...]]:
        if self.run_id is None:
            return "recipient_id=?", (self.recipient_id,)
        return "recipient_id=? AND run_id=?", (self.recipient_id, self.run_id)

    def _check_consumer(self, db: sqlite3.Connection) -> None:
        if self.run_id is None:
            return
        run = self.store._run(db, self.run_id)
        task = self.store._task(db, run["task_id"])
        if run["status"] != "running" or self.recipient_id != f"worker:{task['sub_id']}":
            raise TaskStoreError("当前 Worker 班次不能接收输入")

    def enqueue_user(
        self, dedupe_key: str, text: str, *, media: list[dict] | None = None,
        source_meta: dict | None = None,
    ) -> int:
        """记录原文及已准备的本地媒体引用，文件内容不进入 SQLite。"""
        if self.run_id is not None or not dedupe_key or not (text.strip() or media):
            raise TaskStoreError("无法受理用户输入")
        content = {"text": text}
        if media:
            content["media"] = media
        with self.store._write() as db:
            return _insert_agent_message(
                db, dedupe_key=dedupe_key, sender_id="user", recipient_id=self.recipient_id,
                kind="user_input", content=content, source_meta=source_meta,
            )

    def pending(self, *, user_only: bool = False, limit: int = -1) -> list[AgentMessage]:
        """读取输入顺序，跳过未准备或已认领的项。"""
        scope, params = self._scope()
        kind_filter = " AND kind='user_input'" if user_only else ""
        with self.store._database() as db, db:
            db.execute("BEGIN")
            self._check_consumer(db)
            rows = db.execute(
                f"SELECT * FROM agent_messages AS inbox WHERE {scope}"
                f" AND state='pending' AND kind!='control'{kind_filter}"
                " AND NOT EXISTS (SELECT 1 FROM agent_messages AS earlier"
                " WHERE earlier.recipient_id=inbox.recipient_id AND earlier.state='preparing'"
                " AND earlier.message_id<COALESCE(json_extract(inbox.source_meta,'$.album_first'),"
                " inbox.message_id)"
                " AND json_extract(earlier.source_meta,'$.scope')="
                " json_extract(inbox.source_meta,'$.scope'))"
                " ORDER BY COALESCE(json_extract(source_meta,'$.album_first'),message_id),"
                " COALESCE(json_extract(source_meta,'$.remote_id'),message_id) LIMIT ?",
                (*params, limit),
            ).fetchall()
            return [AgentMessage.from_row(row) for row in rows]

    def has_pending_user(self) -> bool:
        """判断秘书是否还在等待处理真人输入。"""
        with self.store._database() as db:
            return db.execute(
                "SELECT 1 FROM agent_messages WHERE recipient_id=? AND state='pending'"
                " AND kind='user_input' LIMIT 1", (self.recipient_id,),
            ).fetchone() is not None

    def has_unfinished(self) -> bool:
        """判断本收件箱是否在准备、等待或处理有效输入。"""
        scope, params = self._scope()
        with self.store._database() as db:
            return db.execute(
                f"SELECT 1 FROM agent_messages WHERE {scope} AND kind!='control' "
                "AND state IN ('preparing','pending','processing') LIMIT 1", params,
            ).fetchone() is not None

    def write_history(
        self, path: Path, message: AgentMessage, *,
        on_durable: Callable[[dict], None] | None = None,
    ) -> dict:
        """先幂等落盘，再确认历史已写。任何重试都保留原消息身份。"""
        scope, params = self._scope()
        with self.store._database() as db, db:
            db.execute("BEGIN")
            self._check_consumer(db)
            row = db.execute(
                f"SELECT * FROM agent_messages WHERE {scope} AND message_id=?"
                " AND state='pending' AND dedupe_key=?", (*params, message.message_id,
                                                        message.dedupe_key),
            ).fetchone()
            if row is None:
                raise TaskStoreError("消息不在本班次的待处理输入中")
        item = AgentMessage.from_row(row).history_item()
        append_durable_item(path, item)
        if on_durable is not None:
            on_durable(item)
        with self.store._write() as db:
            written = db.execute(
                "UPDATE agent_messages SET history_written_time_at="
                " COALESCE(history_written_time_at,CURRENT_TIMESTAMP)"
                f" WHERE {scope} AND message_id=? AND state='pending'",
                (*params, message.message_id),
            )
            if written.rowcount != 1:
                raise TaskStoreError("消息在历史写入后已改变归属或状态")
        return item

    def claim(self, message_ids: list[int]) -> None:
        """只认领本轮实际使用且已写入历史的输入。"""
        if not message_ids:
            return
        scope, params = self._scope()
        with self.store._write() as db:
            self._check_consumer(db)
            for message_id in message_ids:
                claimed = db.execute(
                    "UPDATE agent_messages SET state='processing'"
                    f" WHERE {scope} AND message_id=? AND state='pending'"
                    " AND history_written_time_at IS NOT NULL", (*params, message_id),
                )
                if claimed.rowcount != 1:
                    raise TaskStoreError("输入尚未交接历史或已被处理")

    def finish(self, message_ids: list[int], *, error_summary: str | None = None) -> int:
        """秘书历史耐久后结算当前认领批次。Worker 输入随 Run 结算。"""
        if not message_ids:
            return 0
        if self.run_id is not None:
            raise TaskStoreError("Worker 输入由所属班次结算")
        state = "handled" if error_summary is None else "interrupted"
        with self.store._write() as db:
            return db.executemany(
                "UPDATE agent_messages SET state=?,error_summary=?"
                " WHERE recipient_id=? AND message_id=? AND state='processing'",
                ((state, error_summary, self.recipient_id, mid) for mid in message_ids),
            ).rowcount

    def recover_interrupted(self) -> int:
        """秘书重启只消费 pending，上次 processing 留作中断事实。"""
        if self.run_id is not None:
            raise TaskStoreError("Worker 由监督器恢复，不能从 Inbox 自动重启")
        with self.store._write() as db:
            return db.execute(
                "UPDATE agent_messages SET state='interrupted',error_summary='秘书回合异常中断'"
                " WHERE recipient_id=? AND state='processing'", (self.recipient_id,),
            ).rowcount

    def interrupted_history_ids(self) -> set[str]:
        """在请求副本中区分中断的旧输入和当前新指令。"""
        scope, params = self._scope()
        with self.store._database() as db:
            return {_history_id(key) for (key,) in db.execute(
                f"SELECT dedupe_key FROM agent_messages WHERE {scope} AND state='interrupted'"
                " AND history_written_time_at IS NOT NULL", params,
            )}


def record_job_result(db: sqlite3.Connection, job_id: str, text: str) -> int:
    """供 085 在后台作业结算事务中登记结果，属主取自同库作业和班次。"""
    job = db.execute("SELECT * FROM shell_jobs WHERE job_id=?", (job_id,)).fetchone()
    if job is None or not job["background"] or job["status"] not in (
        "completed", "failed", "stopped",
    ):
        raise TaskStoreError("只有已结算的后台作业可以发送结果")
    run_id, recipient_id = job["run_id"], job["owner_agent_id"]
    task_id = None
    if run_id is not None:
        run = V1TaskStore._run(db, run_id)
        task_id = run["task_id"]
        task = V1TaskStore._task(db, task_id)
        if recipient_id != f"worker:{task['sub_id']}" or run["status"] not in (
            "starting", "running", "stopping",
        ):
            raise TaskStoreError("后台作业不属于可接收结果的原班次")
    return _insert_agent_message(
        db, dedupe_key=f"job:{job_id}:terminal", sender_id="system:shell",
        recipient_id=recipient_id, kind="job_result", task_id=task_id, run_id=run_id,
        content={"job_id": job_id, "text": text},
    )


def record_subagent_result(
    db: sqlite3.Connection, subagent_id: str, status: str, text: str,
    *, parent: JobOwner | None = None,
) -> int:
    """只给派出短跑的父级登记结果，不借用 Shell 作业。"""
    recipient = "secretary"
    state = "pending"
    if parent is not None:
        run = V1TaskStore._run(db, parent.run_id)
        task = V1TaskStore._task(db, run["task_id"])
        if parent.task_id != run["task_id"] or parent.sub_id != task["sub_id"]:
            raise TaskStoreError("子助手结果与原班次不符")
        recipient = f"worker:{parent.sub_id}"
        if run["status"] not in ("running", "stopping"):
            state = "interrupted"
    return _insert_agent_message(
        db, dedupe_key=f"subagent:{subagent_id}:terminal",
        sender_id=f"system:subagent:{subagent_id}",
        recipient_id=recipient, kind="subagent_result", state=state,
        task_id=None if parent is None else parent.task_id,
        run_id=None if parent is None else parent.run_id,
        content={"subagent_id": subagent_id, "status": status, "text": text},
    )


def record_cron_due(db: sqlite3.Connection, cron_id: str, due_at: str, instruction: str) -> int:
    """为这一触发时刻登记秘书系统输入。"""
    return _insert_agent_message(
        db, dedupe_key=f"cron:{cron_id}:{due_at}", sender_id="system:cron",
        recipient_id="secretary", kind="cron_due",
        content={"cron_id": cron_id, "due_at": due_at,
                 "text": f"定时规则 {cron_id} 已到期（{due_at}）。\n{instruction}"},
    )
