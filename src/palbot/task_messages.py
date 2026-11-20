"""可靠任务消息与输入处理回执，复用唯一 TaskStore 的事务。"""

import json
import sqlite3
from pathlib import Path
from typing import Any
from uuid import uuid4

from palbot.session import append_durable_item
from palbot.task_store import TaskStore, TaskStoreError


def check_run(db: sqlite3.Connection, task_id: str, run_id: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM runs WHERE task_id=? AND run_id=?", (task_id, run_id),
    ).fetchone()
    if row is None:
        raise TaskStoreError("执行不属于该任务")
    return row


def insert_message(
    db: sqlite3.Connection, task_id: str, message_id: str, *, target: str, source: str,
    kind: str, text: str, attachment_refs: tuple[str, ...] = (), run_id: str | None = None,
    question_id: str | None = None, event_id: str | None = None,
    requirement_revision: int | None = None, report_id: str | None = None,
) -> dict[str, Any]:
    """在调用方的事务里记录消息及待交接项。"""
    sequence = db.execute(
        "SELECT COALESCE(MAX(sequence),0)+1 FROM task_messages WHERE task_id=?", (task_id,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO task_messages (message_id, task_id, run_id, sequence, source, kind, text,"
        " attachment_refs, question_id, event_id, requirement_revision, target, report_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (message_id, task_id, run_id, sequence, source, kind, text, json.dumps(attachment_refs),
         question_id, event_id, requirement_revision, target, report_id),
    )
    db.execute("INSERT INTO task_inbox VALUES (?)", (message_id,))
    return _message(db, message_id)


def _message(db: sqlite3.Connection, message_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT m.*, t.sub_id FROM task_messages m JOIN tasks t USING(task_id) WHERE message_id=?",
        (message_id,),
    ).fetchone()
    if row is None:
        raise TaskStoreError("找不到该任务消息")
    return {**dict(row), "attachment_refs": json.loads(row["attachment_refs"])}


class TaskMessages:
    def __init__(self, store: TaskStore) -> None:
        self.store = store

    def enqueue_task_message(
        self, task_id: str, message_id: str, *, target: str, source: str, kind: str,
        text: str, attachment_refs: tuple[str, ...] = (), run_id: str | None = None,
        question_id: str | None = None,
    ) -> dict[str, Any]:
        """保存任务消息，保存要求本身不会创建新班。"""
        payload = {
            "task_id": task_id, "run_id": run_id, "source": source, "kind": kind,
            "text": text, "attachment_refs": list(attachment_refs), "question_id": question_id,
            "target": target,
        }
        if not message_id or not source or kind not in ("requirement", "answer", "note"):
            raise TaskStoreError("无法受理该任务消息")
        with self.store._write() as db:
            exists = db.execute(
                "SELECT 1 FROM task_messages WHERE message_id=?", (message_id,),
            ).fetchone()
            if exists:
                previous = _message(db, message_id)
                if any(previous[key] != value for key, value in payload.items()):
                    raise TaskStoreError("同一消息标识已用于不同内容")
                return previous
            if not db.execute("SELECT 1 FROM tasks WHERE task_id=?", (task_id,)).fetchone():
                raise TaskStoreError("找不到该任务")
            if run_id is not None:
                check_run(db, task_id, run_id)
            if kind == "answer" or question_id is not None:
                question = db.execute(
                    "SELECT 1 FROM task_reports WHERE report_id=? AND task_id=?"
                    " AND kind='question' AND settled_at IS NOT NULL", (question_id, task_id),
                ).fetchone()
                if kind != "answer" or target != "worker" or question is None:
                    raise TaskStoreError("答复必须关联本任务已结算的原问题")
            revision = None
            if kind == "requirement":
                revision = db.execute(
                    "SELECT MAX(revision)+1 FROM task_requirements WHERE task_id=?", (task_id,),
                ).fetchone()[0]
                db.execute("INSERT INTO task_requirements VALUES (?,?,?)",
                           (task_id, revision, text))
            return insert_message(
                db, task_id, message_id, target=target, source=source, kind=kind, text=text,
                attachment_refs=attachment_refs, run_id=run_id, question_id=question_id,
                requirement_revision=revision,
            )

    def pending(self, target: str, *, task_id: str | None = None) -> list[dict[str, Any]]:
        """按入队顺序查看待交接消息，读取不消费。"""
        if target == "worker" and task_id is None:
            raise TaskStoreError("工人收件必须指定任务")
        with self.store._database() as db:
            ids = db.execute(
                "SELECT m.message_id FROM task_inbox i JOIN task_messages m USING(message_id)"
                " WHERE m.target=? AND (? IS NULL OR m.task_id=?) ORDER BY m.rowid",
                (target, task_id, task_id),
            ).fetchall()
            return [_message(db, row[0]) for row in ids]

    def write_history(
        self, path: Path, history_id: str, source_message_ids: tuple[str, ...], item: dict,
    ) -> dict:
        """先持久绑定交接目标，再同步 JSONL，最后确认并移除待交接项。"""
        if not history_id or not source_message_ids or len(set(source_message_ids)) != len(
            source_message_ids
        ):
            raise TaskStoreError("会话交接需要唯一且有序的来源标识")
        path = path.resolve()
        stamped = {**item, "message_id": history_id, "source_message_ids": list(source_message_ids)}
        stamped.pop("recorded_at", None)
        payload = json.dumps(stamped, sort_keys=True, ensure_ascii=False)
        digest = self.store._digest(payload)
        with self.store._write() as db:
            rows = [_message(db, source) for source in source_message_ids]
            targets = {(row["target"], row["task_id"] if row["target"] == "worker" else None)
                       for row in rows}
            if len(targets) != 1:
                raise TaskStoreError("不能合并不同收件人的消息")
            cohort = db.execute(
                "SELECT message_id FROM task_messages WHERE history_id=?", (history_id,),
            ).fetchall()
            if cohort and {row[0] for row in cohort} != set(source_message_ids):
                raise TaskStoreError("同一会话交接的来源不同")
            for row in rows:
                if row["history_id"] is not None and (
                    row["history_id"], row["history_path"], row["history_digest"]
                ) != (history_id, str(path), digest):
                    raise TaskStoreError("消息已有不同的会话交接目标")
            if all(row["history_written_at"] is not None for row in rows):
                return stamped
            db.execute(
                "INSERT OR IGNORE INTO history_handoffs VALUES (?,?,?)",
                (history_id, str(path), payload),
            )
            db.executemany(
                "UPDATE task_messages SET history_path=?, history_id=?, history_digest=?"
                " WHERE message_id=?",
                [(str(path), history_id, digest, source) for source in source_message_ids],
            )
        append_durable_item(path, stamped)
        with self.store._write() as db:
            db.executemany(
                "UPDATE task_messages SET accepted_at=COALESCE(accepted_at,CURRENT_TIMESTAMP),"
                " history_written_at=COALESCE(history_written_at,CURRENT_TIMESTAMP)"
                " WHERE message_id=?", [(source,) for source in source_message_ids],
            )
            db.executemany("DELETE FROM task_inbox WHERE message_id=?",
                           [(source,) for source in source_message_ids])
            db.execute("DELETE FROM history_handoffs WHERE history_id=?", (history_id,))
        return stamped

    def recover_history_handoffs(self) -> None:
        """从账本恢复待写会话内容，只完成交接，不发起模型请求。"""
        with self.store._database() as db:
            pending = db.execute("SELECT * FROM history_handoffs ORDER BY rowid").fetchall()
        for row in pending:
            item = json.loads(row["item"])
            self.write_history(
                Path(row["path"]), row["history_id"], tuple(item["source_message_ids"]), item,
            )
        with self.store._database() as db:
            telegram = db.execute(
                "SELECT DISTINCT history_path,history_id,item FROM telegram_inputs"
                " WHERE history_id IS NOT NULL AND history_written_at IS NULL",
            ).fetchall()
        for path, identity, raw in telegram:
            item = json.loads(raw)
            self.write_telegram_history(
                Path(path), identity, tuple(item["source_message_ids"]), item,
            )

    def accept_telegram(self, ids: tuple[str, ...]) -> bool:
        """登记即将交给秘书的输入，不下载或重放旧更新。"""
        if not ids or len(set(ids)) != len(ids):
            return False
        with self.store._write() as db:
            if any(db.execute("SELECT 1 FROM telegram_inputs WHERE message_id=?", (mid,)).fetchone()
                   for mid in ids):
                return False
            db.executemany("INSERT INTO telegram_inputs (message_id) VALUES (?)",
                           [(mid,) for mid in ids])
        return True

    def unhandled_telegram_ids(self) -> set[str]:
        """启动时只给这些旧输入留查阅线索，不再把原正文交给模型处理。"""
        with self.store._database() as db:
            return {row[0] for row in db.execute(
                "SELECT t.message_id FROM telegram_inputs t"
                " WHERE t.history_written_at IS NOT NULL AND NOT EXISTS ("
                " SELECT 1 FROM request_telegram_inputs i JOIN request_attempts a USING(attempt_id)"
                " WHERE i.message_id=t.message_id AND a.handled_at IS NOT NULL)",
            )}

    def write_telegram_history(
        self, path: Path, identity: str, ids: tuple[str, ...], item: dict,
    ) -> dict:
        """先记录待写内容，JSONL 同步后才标记已写入。"""
        path = path.resolve()
        stamped = {**item, "message_id": identity, "source_message_ids": list(ids)}
        stamped.pop("recorded_at", None)
        raw = json.dumps(stamped, ensure_ascii=False, sort_keys=True)
        with self.store._write() as db:
            for mid in ids:
                row = db.execute(
                    "SELECT * FROM telegram_inputs WHERE message_id=?", (mid,),
                ).fetchone()
                if row is None or (row["history_id"] is not None and (
                    row["history_id"], row["history_path"], row["item"],
                ) != (identity, str(path), raw)):
                    raise TaskStoreError("Telegram 输入与原会话交接不符")
                db.execute("UPDATE telegram_inputs SET history_id=?, history_path=?, item=?"
                           " WHERE message_id=?", (identity, str(path), raw, mid))
        append_durable_item(path, stamped)
        with self.store._write() as db:
            db.executemany(
                "UPDATE telegram_inputs SET history_written_at=COALESCE("
                " history_written_at,CURRENT_TIMESTAMP) WHERE message_id=?",
                [(mid,) for mid in ids],
            )
        return stamped

    def start_request(
        self, attempt_id: str, source_message_ids: tuple[str, ...], *, telegram: bool = False,
    ) -> bool:
        """先写请求意图，只有新意图返回 True，允许调用方首次发请求。"""
        if not attempt_id or not source_message_ids or len(set(source_message_ids)) != len(
            source_message_ids
        ):
            raise TaskStoreError("请求尝试需要稳定 ID 和原消息序列")
        with self.store._write() as db:
            existing = db.execute(
                "SELECT 1 FROM request_attempts WHERE attempt_id=?", (attempt_id,),
            ).fetchone()
            previous = db.execute(
                "SELECT message_id FROM all_request_inputs WHERE attempt_id=? ORDER BY position",
                (attempt_id,),
            ).fetchall()
            if existing is not None:
                if [row[0] for row in previous] != list(source_message_ids):
                    raise TaskStoreError("请求标识与原输入冲突")
                return False
            recipients = set()
            for source in source_message_ids:
                message = db.execute(
                    "SELECT *, 'secretary' AS target FROM telegram_inputs WHERE message_id=?",
                    (source,),
                ).fetchone() if telegram else _message(db, source)
                if message is None or message["history_written_at"] is None:
                    raise TaskStoreError("输入尚未写入会话")
                recipients.add((message["target"], message["history_path"]))
                blocked = db.execute(
                    "SELECT 1 FROM all_request_inputs JOIN request_attempts USING(attempt_id)"
                    " WHERE message_id=? AND (status IN ('started','unknown')"
                    " OR handled_at IS NOT NULL OR EXISTS (SELECT 1 FROM task_effects e"
                    " WHERE e.attempt_id=request_attempts.attempt_id AND e.status!='finished'))",
                    (source,),
                ).fetchone()
                if blocked:
                    raise TaskStoreError("输入已有未结算请求或已处理")
            if len(recipients) != 1:
                raise TaskStoreError("请求不能混入其他会话的消息")
            db.execute("INSERT INTO request_attempts (attempt_id,status) VALUES (?,'started')",
                       (attempt_id,))
            table = "request_telegram_inputs" if telegram else "request_inputs"
            db.executemany(
                f"INSERT INTO {table} VALUES (?,?,?)",
                [(attempt_id, source, pos) for pos, source in enumerate(source_message_ids)],
            )
        return True

    def finish_request(self, attempt_id: str, *, status: str = "finished") -> None:
        """记录模型请求结束、失败或取消。"""
        if status not in ("finished", "failed", "cancelled"):
            raise TaskStoreError("无效的请求结算状态")
        with self.store._write() as db:
            changed = db.execute(
                "UPDATE request_attempts SET status=?"
                " WHERE attempt_id=? AND status IN ('started',?)",
                (status, attempt_id, status),
            ).rowcount
            if not changed:
                raise TaskStoreError("请求不存在或已有不同的结算")

    def begin_effect(self, attempt_id: str, call_id: str, params_digest: str) -> str | None:
        """在执行副作用前保存意图。已有尝试返回 None，调用方不得重放。"""
        if not call_id or not params_digest:
            raise TaskStoreError("工具效果缺少稳定标识")
        with self.store._write() as db:
            old = db.execute(
                """
                SELECT DISTINCT e.params_digest FROM task_effects e
                WHERE e.call_id=? AND (e.attempt_id=? OR EXISTS (
                    SELECT 1 FROM all_request_inputs own
                    JOIN all_request_inputs other USING(message_id)
                    WHERE own.attempt_id=? AND other.attempt_id=e.attempt_id
                ))
                """, (call_id, attempt_id, attempt_id),
            ).fetchall()
            if old:
                if any(row[0] != params_digest for row in old):
                    raise TaskStoreError("工具调用标识与原参数冲突")
                return None
            attempt = db.execute(
                "SELECT status, handled_at FROM request_attempts WHERE attempt_id=?", (attempt_id,),
            ).fetchone()
            if attempt is None or attempt["status"] != "finished" or attempt["handled_at"]:
                raise TaskStoreError("本次请求尚无可执行工具或已完成处理")
            effect_id = self.store._digest(attempt_id, call_id)
            db.execute(
                "INSERT INTO task_effects (effect_id,attempt_id,call_id,params_digest,status)"
                " VALUES (?,?,?,?,'started')", (effect_id, attempt_id, call_id, params_digest),
            )
            return effect_id

    def finish_effect(self, effect_id: str, result_ref: str) -> None:
        """保存一次工具的已确认结果引用。"""
        if not result_ref:
            raise TaskStoreError("工具结算需要持久结果引用")
        with self.store._write() as db:
            changed = db.execute(
                "UPDATE task_effects SET status='finished',result_ref=? WHERE effect_id=?"
                " AND (status='started' OR (status='finished' AND result_ref=?))",
                (result_ref, effect_id, result_ref),
            ).rowcount
            if not changed:
                raise TaskStoreError("工具效果不存在或不能安全结算")

    def mark_handled(
        self, attempt_id: str, result_ref: str, *, outbox_ids: tuple[str, ...] = (),
    ) -> None:
        """确认完整回合已持久化，调用方提供持久结果和必要出站意图的 ID。"""
        if not result_ref:
            raise TaskStoreError("缺少耐久的回合结果")
        with self.store._write() as db:
            for outbox_id in outbox_ids:
                if not db.execute(
                    "SELECT 1 FROM task_outbox WHERE outbox_id=?", (outbox_id,),
                ).fetchone():
                    raise TaskStoreError("必要出站意图尚未保存")
            unresolved = db.execute(
                "SELECT 1 FROM all_request_inputs own"
                " JOIN all_request_inputs other USING(message_id)"
                " JOIN task_effects e ON e.attempt_id=other.attempt_id"
                " WHERE own.attempt_id=? AND e.status!='finished'", (attempt_id,),
            ).fetchone()
            if unresolved:
                raise TaskStoreError("工具结果尚未结算")
            changed = db.execute(
                "UPDATE request_attempts SET result_ref=?,"
                " handled_at=COALESCE(handled_at,CURRENT_TIMESTAMP)"
                " WHERE attempt_id=? AND status='finished'"
                " AND (handled_at IS NULL OR result_ref=?)",
                (result_ref, attempt_id, result_ref),
            ).rowcount
            if not changed:
                raise TaskStoreError("请求尚未完成或结果冲突")

    def recover_interrupted(self) -> None:
        """启动时只记未知事实，不再次请求模型或执行工具。"""
        with self.store._write() as db:
            db.execute("UPDATE request_attempts SET status='unknown' WHERE status='started'")
            db.execute("UPDATE task_effects SET status='unknown' WHERE status='started'")

    def receipt(self, message_id: str) -> dict[str, Any]:
        """查看输入的会话、请求尝试和效果记录。"""
        with self.store._database() as db, db:
            db.execute("BEGIN")
            result = _message(db, message_id)
            attempts = db.execute(
                "SELECT a.* FROM request_attempts a JOIN all_request_inputs i USING(attempt_id)"
                " WHERE i.message_id=? ORDER BY a.rowid", (message_id,),
            ).fetchall()
            result["attempts"] = [
                {**dict(a), "source_message_ids": [
                    row[0] for row in db.execute(
                        "SELECT message_id FROM all_request_inputs"
                        " WHERE attempt_id=? ORDER BY position",
                        (a["attempt_id"],),
                    )
                ], "effects": [
                    dict(effect) for effect in db.execute(
                        "SELECT * FROM task_effects WHERE attempt_id=? ORDER BY rowid",
                        (a["attempt_id"],),
                    )
                ]} for a in attempts
            ]
            result["handled"] = any(a["handled_at"] is not None for a in attempts)
            return result


class TurnReceipts:
    """把一个活动回合的模型和工具边界连到 071 的处理回执。"""

    def __init__(self, messages: TaskMessages, *, telegram: bool = False) -> None:
        self.messages = messages
        self.telegram = telegram
        self.identity = uuid4().hex
        self.sources: list[str] = []
        self.attempts: list[str] = []
        self.active: str | None = None
        self.effects: dict[str, str] = {}
        self.result_ref: str | None = None
        self.completed = False

    def before_request(self) -> None:
        if not self.sources:
            return
        attempt = f"{self.identity}:request:{len(self.attempts)}"
        if not self.messages.start_request(attempt, tuple(self.sources), telegram=self.telegram):
            raise TaskStoreError("已发起的请求不能重放")
        self.active = attempt
        self.attempts.append(attempt)

    def request_ready(self) -> None:
        if self.active:
            self.messages.finish_request(self.active)
            self.active = None

    def before_effect(self, call_id: str, tool: str, args: str) -> bool:
        if not self.attempts:
            return True
        digest = self.messages.store._digest(tool, args)
        effect = self.messages.begin_effect(self.attempts[-1], call_id, digest)
        if effect is None:
            return False
        self.effects[call_id] = effect
        return True

    def effect_saved(self, call_id: str, item: dict) -> None:
        effect = self.effects.pop(call_id, None)
        if effect is not None:
            self.messages.finish_effect(effect, item["message_id"])

    def finish(self, *, status: str, handle: bool = True) -> None:
        if self.active:
            self.messages.finish_request(self.active, status=status)
            self.active = None
        self.completed = status == "finished"
        if handle:
            self.mark_handled()

    def mark_handled(self) -> None:
        if self.completed and self.result_ref and not self.effects:
            for attempt in self.attempts:
                self.messages.mark_handled(attempt, self.result_ref)
