"""可恢复的出站记录，发送由调用方提供的 transport 执行。"""

import json
import stat
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from palbot.task_store import TaskStore, TaskStoreError


@dataclass(frozen=True)
class OutboxPart:
    kind: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class SendResult:
    status: str
    receipt: str
    retry_at: float | None = None


class TaskOutbox:
    def __init__(self, store: TaskStore) -> None:
        self.store = store

    def enqueue(
        self, outbox_id: str, parts: tuple[OutboxPart, ...], *,
        source_message_id: str | None = None,
    ) -> str:
        """同事务写出站意图和来源回执，清除已交接的待办。"""
        if not outbox_id or not parts or any(part.kind not in ("text", "file") for part in parts):
            raise TaskStoreError("出站意图需要稳定 ID 和有效分段")
        serialized = [(part.kind, json.dumps(part.payload, sort_keys=True)) for part in parts]
        digest = self.store._digest(source_message_id, *(
            self.store._digest(kind, payload) for kind, payload in serialized
        ))
        with self.store._write() as db:
            old = db.execute(
                "SELECT * FROM task_outbox WHERE outbox_id=? OR source_message_id=?",
                (outbox_id, source_message_id),
            ).fetchall()
            if old:
                if len(old) != 1 or old[0]["params_digest"] != digest:
                    raise TaskStoreError("出站意图与原记录冲突")
                return old[0]["outbox_id"]
            if source_message_id is not None:
                source = db.execute(
                    "SELECT target,history_id,accepted_at FROM task_messages WHERE message_id=?",
                    (source_message_id,),
                ).fetchone()
                if source is None or source["target"] != "secretary" or (
                    source["history_id"] is not None and source["accepted_at"] is None
                ):
                    raise TaskStoreError("仅可接收已核验的秘书待办")
            db.execute("INSERT INTO task_outbox VALUES (?,?,?)",
                       (outbox_id, source_message_id, digest))
            db.executemany(
                "INSERT INTO task_outbox_parts (outbox_id,part,kind,payload,status)"
                " VALUES (?,?,?,?,'pending')",
                [(outbox_id, i, kind, payload)
                 for i, (kind, payload) in enumerate(serialized)],
            )
            if source_message_id is not None:
                db.execute(
                    "UPDATE task_messages SET accepted_at=COALESCE(accepted_at,CURRENT_TIMESTAMP)"
                    " WHERE message_id=?", (source_message_id,),
                )
                db.execute("DELETE FROM task_inbox WHERE message_id=?", (source_message_id,))
        return outbox_id

    def claim_outbox(self, outbox_id: str, *, now: float) -> dict[str, Any] | None:
        """耐久领取首个未送达分段。未知结果阻止自动发送后续分段。"""
        with self.store._write() as db:
            row = db.execute(
                "SELECT * FROM task_outbox_parts WHERE outbox_id=? AND status!='sent'"
                " ORDER BY part LIMIT 1", (outbox_id,),
            ).fetchone()
            if row is None:
                return None
            if row["status"] != "pending" and not (
                row["status"] == "definite_failure" and row["retry_at"] is not None
                and row["retry_at"] <= now
            ):
                return None
            claim_id = uuid4().hex
            db.execute(
                "UPDATE task_outbox_parts SET status='sending',claim_id=?,"
                " receipt=NULL,retry_at=NULL"
                " WHERE outbox_id=? AND part=?", (claim_id, outbox_id, row["part"]),
            )
            return {**dict(row), "status": "sending", "claim_id": claim_id,
                    "receipt": None, "retry_at": None, "payload": json.loads(row["payload"])}

    def complete_outbox(
        self, outbox_id: str, part: int, claim_id: str, result: SendResult,
    ) -> None:
        """结算本次领取，旧领取不能覆盖恢复结果或新重试。"""
        if (
            result.status not in ("sent", "definite_failure", "unknown")
            or not result.receipt
            or (result.retry_at is not None and result.status != "definite_failure")
        ):
            raise TaskStoreError("无效的出站结算")
        with self.store._write() as db:
            row = db.execute(
                "SELECT * FROM task_outbox_parts WHERE outbox_id=? AND part=? AND claim_id=?",
                (outbox_id, part, claim_id),
            ).fetchone()
            if row is None:
                raise TaskStoreError("出站领取已失效")
            if row["status"] != "sending":
                if (row["status"], row["receipt"], row["retry_at"]) == (
                    result.status, result.receipt, result.retry_at,
                ):
                    return
                raise TaskStoreError("出站领取已有不同结算")
            db.execute(
                "UPDATE task_outbox_parts SET status=?,receipt=?,retry_at=?"
                " WHERE outbox_id=? AND part=?",
                (result.status, result.receipt, result.retry_at, outbox_id, part),
            )

    def recover_sending(self) -> None:
        """在独占启动期处理上次未结算的发送，不调用发送端。"""
        with self.store._write() as db:
            db.execute(
                "UPDATE task_outbox_parts SET status='unknown',receipt='发送结果待核对'"
                " WHERE status='sending'",
            )

    def send_next(
        self, outbox_id: str, *, now: float, transport: Callable[[OutboxPart], SendResult],
    ) -> SendResult | None:
        """事务提交后才调用发送端，异常保守记录为未知。"""
        claimed = self.claim_outbox(outbox_id, now=now)
        if claimed is None:
            return None
        try:
            result = transport(OutboxPart(claimed["kind"], claimed["payload"]))
        except Exception:
            result = SendResult("unknown", "发送端异常，结果待核对")
        self.complete_outbox(outbox_id, claimed["part"], claimed["claim_id"], result)
        return result

    def parts(self, outbox_id: str) -> list[dict[str, Any]]:
        """按原始顺序返回分段状态和回执。"""
        with self.store._database() as db:
            return [dict(row) for row in db.execute(
                "SELECT part,kind,status,receipt,retry_at FROM task_outbox_parts"
                " WHERE outbox_id=? ORDER BY part", (outbox_id,),
            )]

    def ready(self, *, now: float) -> list[str]:
        """仅返回首个未结算分段现在可以发送的出站项。"""
        with self.store._database() as db:
            return [row[0] for row in db.execute(
                "SELECT p.outbox_id FROM task_outbox_parts p JOIN task_outbox o USING(outbox_id)"
                " WHERE (p.status='pending' OR (p.status='definite_failure' AND p.retry_at<=?))"
                " AND NOT EXISTS (SELECT 1 FROM task_outbox_parts earlier"
                " WHERE earlier.outbox_id=p.outbox_id AND earlier.part<p.part"
                " AND earlier.status!='sent') ORDER BY o.rowid", (now,),
            )]

    def clear_sent_payloads(self, outbox_id: str) -> int:
        """仅清已送达分段的副本，保留去重回执和任务产物。"""
        with self.store._write() as db:
            return db.execute(
                "UPDATE task_outbox_parts SET payload=NULL"
                " WHERE outbox_id=? AND status='sent' AND payload IS NOT NULL", (outbox_id,),
            ).rowcount

    def retain_payloads(self, spool_root: Path, *, cutoff: float) -> None:
        """独占启动时回收未被引用的过期出站副本。收据与分段顺序保留。"""
        with self.store._write() as db:
            db.execute("UPDATE task_outbox_parts SET payload=NULL WHERE status='sent'")
            refs = {
                spool for (payload,) in db.execute(
                    "SELECT payload FROM task_outbox_parts"
                    " WHERE kind='file' AND payload IS NOT NULL",
                )
                if isinstance(spool := json.loads(payload).get("spool"), str)
            }
        retained = self.store.retained_paths() | {spool_root / name for name in refs}
        with suppress(OSError, RuntimeError):
            if not spool_root.is_dir() or spool_root.resolve() != spool_root:
                return
            for folder in spool_root.iterdir():
                if (not folder.name.startswith("tg:file:")
                        or folder.is_symlink() or not folder.is_dir()):
                    continue
                for file in folder.iterdir():
                    with suppress(OSError):
                        info = file.lstat()
                        if (file not in retained and stat.S_ISREG(info.st_mode)
                                and info.st_nlink == 1 and info.st_mtime < cutoff):
                            file.unlink()
                with suppress(OSError):
                    folder.rmdir()

    def reject_unavailable_deliveries(self) -> None:
        """保留旧回执，停止尚未发出的损坏交付通知。"""
        with self.store._write() as db:
            db.execute(
                "UPDATE task_outbox_parts SET status='definite_failure',retry_at=NULL,"
                " receipt='固定交付成果待核对'"
                " WHERE (status='pending' OR (status='definite_failure' AND retry_at IS NOT NULL))"
                " AND outbox_id IN (SELECT o.outbox_id FROM task_outbox o"
                " JOIN task_messages m ON m.message_id=o.source_message_id"
                " JOIN recovery_issues i ON i.kind='delivery' AND i.reference=m.report_id)",
            )

    def unresolved(self) -> list[dict[str, Any]]:
        """供 owner 核对未确认的外发，不展示正文或附件路径。"""
        with self.store._database() as db:
            return [dict(row) for row in db.execute(
                "SELECT outbox_id,part,status,receipt FROM task_outbox_parts"
                " WHERE status!='sent' ORDER BY rowid DESC LIMIT 20",
            )]

    def cancel_pending(self, outbox_id: str) -> None:
        """主动取消后只封存未尝试的段，保留既有远端证据。"""
        with self.store._write() as db:
            db.execute(
                "UPDATE task_outbox_parts SET status='definite_failure',"
                " receipt='发送前取消' WHERE outbox_id=? AND status='pending'",
                (outbox_id,),
            )
