"""Telegram 游标与统一 Inbox 之间的短事务。"""

import json
import sqlite3
import time
from dataclasses import dataclass

from palbot.tasks.coordinator import V1TaskCoordinator
from palbot.tasks.task_store import V1TaskStore, _insert_agent_message, _json_payload

_CURSOR_MAX_AGE = 6 * 24 * 60 * 60


@dataclass(frozen=True)
class Receipt:
    accepted: bool = False
    stop: dict | None = None
    message_id: int | None = None
    outcome: str = "ignored"
    state: str | None = None


def _offset(cursor: sqlite3.Row | None, now: float) -> int | None:
    if cursor is None:
        return None
    try:
        age = now - float(cursor["last_update_at"])
    except (TypeError, ValueError):
        return None
    return cursor["next_offset"] if 0 <= age < _CURSOR_MAX_AGE else None


class TelegramInbox:
    def __init__(self, store: V1TaskStore, tasks: V1TaskCoordinator | None = None) -> None:
        self.store = store
        self.tasks = tasks

    def offset(self, scope: str) -> int | None:
        with self.store._database() as db:
            cursor = db.execute("SELECT * FROM telegram_cursors WHERE scope=?", (scope,)).fetchone()
        return _offset(cursor, time.time())

    def receive(self, scope: str, update_id: int, envelope: dict | None) -> Receipt:
        """顺序提交接收前缀。停止意图与控制去重在同一事务内持久化。"""
        now = time.time()
        with self.store._write() as db:
            cursor = db.execute("SELECT * FROM telegram_cursors WHERE scope=?", (scope,)).fetchone()
            if (offset := _offset(cursor, now)) is not None and update_id < offset:
                return Receipt(outcome="old_offset")
            receipt = Receipt()
            if envelope is not None:
                key = f"tg:{scope}:{envelope['source_id']}"
                previous = db.execute(
                    "SELECT message_id FROM agent_messages WHERE dedupe_key=?", (key,),
                ).fetchone()
                if previous is None:
                    control = envelope["kind"] == "control"
                    initial = "preparing" if envelope["media"] else "pending"
                    if control:
                        initial = "handled"
                    message_id = _insert_agent_message(
                        db, dedupe_key=key, sender_id="user", recipient_id="secretary",
                        kind="control" if control else "user_input", state=initial,
                        content={"text": envelope["text"]},
                        source_meta={"scope": scope, **envelope["meta"]},
                    )
                    result = None
                    if target := envelope.get("stop"):
                        result = (self.tasks.stop_from_channel(db, *target) if self.tasks
                                  else {"status": "not_running"})
                    receipt = Receipt(True, result, message_id, "accepted", initial)
                else:
                    receipt = Receipt(message_id=previous["message_id"], outcome="duplicate")
            db.execute(
                "INSERT INTO telegram_cursors VALUES (?,?,?) ON CONFLICT(scope) DO UPDATE SET"
                " next_offset=excluded.next_offset,last_update_at=excluded.last_update_at",
                (scope, update_id + 1, now),
            )
            return receipt

    def preparing(self, scope: str) -> list[dict]:
        with self.store._database() as db:
            rows = db.execute(
                "SELECT message_id,content,source_meta FROM agent_messages WHERE"
                " recipient_id='secretary' AND kind='user_input' AND state='preparing'"
                " AND json_extract(source_meta,'$.scope')=? ORDER BY message_id", (scope,),
            ).fetchall()
        return [{"id": row["message_id"], **json.loads(row["content"]),
                 **json.loads(row["source_meta"])} for row in rows]

    def prepare(self, inputs: list[tuple[int, dict]], *, album_first: int | None = None) -> int:
        """媒体已耐久保存后才公开整批，取消时不复活 failed 条目。"""
        with self.store._write() as db:
            return db.executemany(
                "UPDATE agent_messages SET state='pending',content=?,"
                " source_meta=json_set(source_meta,'$.album_first',?)"
                " WHERE message_id=? AND state='preparing'",
                [(_json_payload(content), album_first, mid) for mid, content in inputs],
            ).rowcount

    def fail(self, ids: list[int], reason: str) -> int:
        with self.store._write() as db:
            return db.executemany(
                "UPDATE agent_messages SET state='failed',error_summary=?"
                " WHERE message_id=? AND state='preparing'", [(reason, mid) for mid in ids],
            ).rowcount
