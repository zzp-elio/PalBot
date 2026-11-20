"""用同一账本保存 Telegram 接收、准备及交接证据。"""

import json
import time
from pathlib import Path
from typing import Any

from palbot.task_store import TaskStore

# Telegram 长时间没有消息后可以重新分配 update_id。
_CURSOR_MAX_AGE = 6 * 24 * 60 * 60


class TelegramInbox:
    def __init__(self, store: TaskStore) -> None:
        self.store = store

    def offset(self, scope: str) -> int | None:
        with self.store._database() as db:
            row = db.execute("SELECT * FROM telegram_cursors WHERE scope=?", (scope,)).fetchone()
        if row is not None and time.time() - row["recorded_at"] < _CURSOR_MAX_AGE:
            return row["next_offset"]
        return None

    def receive(self, scope: str, update_id: int, envelope: dict[str, Any] | None) -> bool:
        """原子接受 envelope 和下次可确认的 offset。非 owner 只推进游标。"""
        now = time.time()
        with self.store._write() as db:
            cursor = db.execute("SELECT * FROM telegram_cursors WHERE scope=?", (scope,)).fetchone()
            if cursor and now - cursor["recorded_at"] < _CURSOR_MAX_AGE:
                if update_id < cursor["next_offset"]:
                    return False
            accepted = False
            seen = db.execute(
                "SELECT 1 FROM telegram_envelopes WHERE scope=? AND update_id=?",
                (scope, update_id),
            ).fetchone()
            if envelope is not None and seen is None:
                message_id = envelope.get("input_id")
                if message_id is None or db.execute(
                    "INSERT OR IGNORE INTO telegram_inputs(message_id) VALUES (?)", (message_id,),
                ).rowcount:
                    accepted = bool(db.execute(
                        "INSERT OR IGNORE INTO telegram_envelopes"
                        " (scope,update_id,message_id,envelope,state) VALUES (?,?,?,?,'accepted')",
                        (scope, update_id, message_id, json.dumps(envelope, ensure_ascii=False)),
                    ).rowcount)
            db.execute(
                "INSERT INTO telegram_cursors VALUES (?,?,?) ON CONFLICT(scope) DO UPDATE SET"
                " next_offset=excluded.next_offset,recorded_at=excluded.recorded_at",
                (scope, update_id + 1, now),
            )
            return accepted

    def contains(self, message_id: str) -> bool:
        with self.store._database() as db:
            return db.execute("SELECT 1 FROM telegram_envelopes WHERE message_id=?",
                              (message_id,)).fetchone() is not None

    def prepare(self, ids: tuple[str, ...], attachments: list[Path]) -> bool:
        """整批媒体可用后一次公布，保留附件及输入顺序。"""
        with self.store._write() as db:
            for mid in ids:
                row = db.execute("SELECT state FROM telegram_envelopes WHERE message_id=?",
                                 (mid,)).fetchone()
                if row is None or row[0] not in ("accepted", "preparing"):
                    return False
            db.executemany(
                "UPDATE telegram_envelopes SET state='ready',attachments=? WHERE message_id=?",
                [(json.dumps([str(path) for path in attachments]), mid) for mid in ids],
            )
            return True

    def handoff(self, ids: tuple[str, ...]) -> bool:
        """仅当前已经准备完成的输入可交给 Runtime 一次。"""
        if not ids or len(ids) != len(set(ids)):
            return False
        with self.store._write() as db:
            for mid in ids:
                row = db.execute("SELECT state FROM telegram_envelopes WHERE message_id=?",
                                 (mid,)).fetchone()
                if row is None or row[0] != "ready":
                    return False
            db.executemany("UPDATE telegram_envelopes SET state='handed' WHERE message_id=?",
                           [(mid,) for mid in ids])
        return True

    def mark(self, ids: tuple[str, ...], state: str, error: str | None = None) -> None:
        with self.store._write() as db:
            db.executemany(
                "UPDATE telegram_envelopes SET state=?,error=? WHERE message_id=?"
                " AND state IN ('accepted','preparing','ready')",
                [(state, error, mid) for mid in ids],
            )

    def mark_callback(self, scope: str, update_id: int) -> None:
        with self.store._write() as db:
            db.execute(
                "UPDATE telegram_envelopes SET state='handled'"
                " WHERE scope=? AND update_id=? AND message_id IS NULL",
                (scope, update_id),
            )

    def clear_consumed_payloads(self) -> None:
        """仅在处理回执和已同步历史均存在时，移除收件中的重复负载。"""
        with self.store._write() as db:
            db.execute(
                "UPDATE telegram_envelopes SET state='handled',envelope='{}',attachments=NULL"
                " WHERE message_id IN (SELECT i.message_id FROM telegram_inputs i"
                " JOIN request_telegram_inputs q USING(message_id)"
                " JOIN request_attempts r USING(attempt_id)"
                " WHERE i.history_written_at IS NOT NULL AND r.handled_at IS NOT NULL)"
                " AND (envelope!='{}' OR attachments IS NOT NULL)",
            )
            db.execute(
                "UPDATE telegram_envelopes SET envelope='{}' WHERE state='handled'"
                " AND message_id IS NULL AND envelope!='{}'",
            )

    def unhandled(self, scope: str, *, excluding: int | None = None) -> list[dict[str, Any]]:
        with self.store._database() as db:
            return [dict(row) for row in db.execute(
                "SELECT e.update_id,e.message_id,e.envelope,e.state,e.error,"
                " i.history_written_at,a.status AS request_status FROM telegram_envelopes e"
                " JOIN telegram_inputs i USING(message_id)"
                " LEFT JOIN request_attempts a ON a.rowid=(SELECT MAX(latest.rowid)"
                " FROM request_telegram_inputs j JOIN request_attempts latest USING(attempt_id)"
                " WHERE j.message_id=i.message_id)"
                " WHERE e.scope=? AND (? IS NULL OR e.update_id!=?)"
                " AND e.state!='handled' AND NOT EXISTS ("
                " SELECT 1 FROM request_telegram_inputs h JOIN request_attempts r USING(attempt_id)"
                " WHERE h.message_id=i.message_id AND r.handled_at IS NOT NULL)"
                " ORDER BY e.rowid DESC LIMIT 20", (scope, excluding, excluding),
            )]
