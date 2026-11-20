"""将任务产物冻结到后端私有目录，旧版本按已登记的字节读取。"""

import hashlib
import json
import os
import shutil
import sqlite3
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
from typing import Any, BinaryIO
from uuid import uuid4

from palbot.security import is_sensitive_path
from palbot.session import sync_directory
from palbot.task_messages import check_run, insert_message
from palbot.task_store import TaskStore, TaskStoreError


class ArtifactUnavailable(TaskStoreError):
    """账本指向的固定字节或报告不再可验证。"""


def report_can_start(db: sqlite3.Connection, task_id: str, run_id: str) -> bool:
    """按同一份任务账本检查正式报告是否仍可发出。"""
    return bool(db.execute(
        "SELECT 1 FROM tasks t JOIN runs r USING(task_id)"
        " WHERE t.task_id=? AND r.run_id=? AND t.status='open' AND r.status='running'"
        " AND NOT EXISTS (SELECT 1 FROM task_messages m JOIN task_inbox i USING(message_id)"
        " WHERE m.task_id=t.task_id AND m.target='worker'"
        " AND m.kind IN ('requirement','continue','answer','stop','note')"
        " AND (m.run_id IS NULL OR m.run_id=r.run_id))", (task_id, run_id),
    ).fetchone())


@contextmanager
def _read_regular(path: Path) -> Iterator[BinaryIO]:
    """逐层打开规范路径，避免目录在校验后被替换为符号链接。"""
    folder_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, folder_flags)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, folder_flags, dir_fd=fd)
            os.close(fd)
            fd = child
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path.name, flags, dir_fd=fd), "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise TaskStoreError("成果必须是普通文件，且不能是硬链接")
            yield file
    finally:
        os.close(fd)


class TaskArtifacts:
    def __init__(self, store: TaskStore, root: Path | None = None) -> None:
        self.store = store
        self.root = (root or store.db_path.parent / "task-artifacts").resolve()

    def snapshot(
        self, task_id: str, run_id: str, source: Path, *, revision: int, creator: str,
        validate_source: Callable[[Path], None] | None = None,
    ) -> dict[str, Any]:
        """冻结一个由任务提供的普通文件，先耐久写字节再登记引用。"""
        with self.store._database() as db:
            task = db.execute("SELECT task_dir,repo_path FROM tasks WHERE task_id=?",
                              (task_id,)).fetchone()
            if check_run(db, task_id, run_id)["status"] != "running":
                raise TaskStoreError("只有正在运行的一班可以登记成果")
        # 保留登记时的路径边界，避免任务目录后来被换成指向其他任务的链接。
        task_dir = Path(task["task_dir"])
        work_dir = Path(task["repo_path"]) if task["repo_path"] else task_dir
        try:
            source = (work_dir / source).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise TaskStoreError("找不到可读取的成果文件") from exc
        protected = self.store.db_path.parent.resolve() / self.store.db_path.name
        in_task_dir = source.is_relative_to(task_dir)
        if (
            is_sensitive_path(source) or source.is_relative_to(self.root)
            or (source.parent == protected.parent and source.name in (
                protected.name, protected.name + "-wal", protected.name + "-shm",
            ))
            or (source.is_relative_to((Path.home() / ".palbot").resolve()) and not in_task_dir)
            or (source.is_relative_to(self.store.task_root) and not in_task_dir)
            or not (in_task_dir or source.is_relative_to(work_dir))
        ):
            raise TaskStoreError("成果路径不在本任务允许的目录内")
        if validate_source is not None:
            validate_source(source)
        artifact_id = uuid4().hex
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        sync_directory(self.root.parent)
        dest = self.root / artifact_id
        dest.mkdir(mode=0o700)
        destination = dest / source.name
        digest = hashlib.sha256()
        temporary_path = None
        try:
            with _read_regular(source) as original:
                before = os.fstat(original.fileno())
                with NamedTemporaryFile(dir=dest, delete=False) as temporary:
                    temporary_path = Path(temporary.name)
                    size = 0
                    while chunk := original.read(128 * 1024):
                        temporary.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                    after = os.fstat(original.fileno())
                    if (
                        size != before.st_size or before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns
                        or before.st_ctime_ns != after.st_ctime_ns
                    ):
                        raise TaskStoreError("成果仍在写入，请保存完成后再登记")
                    temporary.flush()
                    os.fsync(temporary.fileno())
                os.replace(temporary_path, destination)
                sync_directory(dest)
                sync_directory(self.root)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
        artifact = {
            "artifact_id": artifact_id, "task_id": task_id, "run_id": run_id,
            "requirement_revision": revision, "creator": creator, "name": source.name,
            "size": size, "sha256": digest.hexdigest(),
        }
        with self.store._write() as db:
            if check_run(db, task_id, run_id)["status"] != "running":
                raise TaskStoreError("原执行已离开，成果待核对")
            db.execute(
                "INSERT INTO task_artifacts (artifact_id,task_id,run_id,requirement_revision,"
                "creator,name,size,sha256) VALUES (:artifact_id,:task_id,:run_id,"
                ":requirement_revision,:creator,:name,:size,:sha256)",
                artifact,
            )
        return artifact

    def _records(
        self, task_id: str, run_id: str, artifact_ids: list[str] | tuple[str, ...],
    ) -> list[dict[str, Any]]:
        if len(set(artifact_ids)) != len(artifact_ids):
            raise TaskStoreError("同一产物引用重复")
        with self.store._database() as db:
            records = []
            for artifact_id in artifact_ids:
                row = db.execute(
                    "SELECT * FROM task_artifacts WHERE task_id=? AND run_id=? AND artifact_id=?",
                    (task_id, run_id, artifact_id),
                ).fetchone()
                if row is None:
                    raise TaskStoreError("成果引用不属于该任务和执行")
                records.append(dict(row))
            return records

    def _verify(self, artifact: dict[str, Any]) -> Path:
        path = self.root / artifact["artifact_id"] / artifact["name"]
        try:
            if not path.is_relative_to(self.root) or path.resolve(strict=True) != path:
                raise ArtifactUnavailable("固定成果路径不合法")
            with _read_regular(path) as file:
                if os.fstat(file.fileno()).st_size != artifact["size"]:
                    raise ArtifactUnavailable("固定成果大小已变更")
                if hashlib.file_digest(file, "sha256").hexdigest() != artifact["sha256"]:
                    raise ArtifactUnavailable("固定成果内容校验失败")
        except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
            raise ArtifactUnavailable("固定成果缺失或不可读") from exc
        except ArtifactUnavailable:
            raise
        except TaskStoreError as exc:
            raise ArtifactUnavailable(str(exc)) from exc
        return path

    def _verify_report(self, report: sqlite3.Row) -> list[dict[str, Any]]:
        task_id, run_id = report["task_id"], report["run_id"]
        try:
            ids = json.loads(report["artifact_ids"])
            if not isinstance(ids, list) or any(not isinstance(identity, str) for identity in ids):
                raise ValueError("无效的成果索引")
            records = self._records(task_id, run_id, ids)
        except ValueError as exc:
            raise ArtifactUnavailable("报告的成果索引无效") from exc
        revision = report["requirement_revision"]
        digest = self.store._digest(task_id, run_id, report["kind"], report["text"],
                                    str(revision), *ids)
        if digest != report["params_digest"]:
            raise ArtifactUnavailable("报告内容校验失败")
        for record in records:
            if record["requirement_revision"] != revision:
                raise ArtifactUnavailable("成果和报告的要求版本不同")
            self._verify(record)
        return records

    def assess_delivery(self, task_id: str, delivery_id: str) -> bool:
        """核验原交付，校验失败时保留版本索引并记录缺口。"""
        with self.store._database() as db:
            report = db.execute(
                "SELECT r.* FROM task_deliveries d JOIN task_reports r ON r.report_id=d.delivery_id"
                " WHERE d.task_id=? AND d.delivery_id=?", (task_id, delivery_id),
            ).fetchone()
        if report is None or report["settled_at"] is None:
            return False
        try:
            self._verify_report(report)
        except ArtifactUnavailable as exc:
            with self.store._write() as db:
                self.store._record_recovery_issue(
                    db, "delivery", delivery_id, str(exc), task_id=task_id, run_id=report["run_id"],
                )
            return False
        with self.store._write() as db:
            db.execute("DELETE FROM recovery_issues WHERE kind='delivery' AND reference=?",
                       (delivery_id,))
        return True

    def recover(self) -> None:
        """启动时核对已登记的固定字节，并单独登记无索引的目录。"""
        with self.store._database() as db:
            artifacts = [dict(row) for row in db.execute("SELECT * FROM task_artifacts")]
            deliveries = db.execute("SELECT task_id,delivery_id FROM task_deliveries").fetchall()
        issues = []
        for artifact in artifacts:
            identity = artifact["artifact_id"]
            try:
                self._verify(artifact)
            except ArtifactUnavailable as exc:
                issues.append(("artifact", identity, str(exc), artifact["task_id"],
                               artifact["run_id"]))
        indexed = {artifact["artifact_id"] for artifact in artifacts}
        if self.root.is_dir() and self.root.resolve() == self.root:
            for entry in self.root.iterdir():
                if entry.name != "telegram-outgoing" and entry.name not in indexed:
                    # 留原字节给人核对，不从文件名推测归属，更不能当作交付。
                    issues.append(("orphan_artifact", entry.name, "没有成果索引，交付尚未确认",
                                   None, None))
        with self.store._write() as db:
            db.execute("DELETE FROM recovery_issues WHERE kind IN ('artifact','orphan_artifact')")
            for kind, reference, detail, task_id, run_id in issues:
                self.store._record_recovery_issue(
                    db, kind, reference, detail, task_id=task_id, run_id=run_id,
                )
        for task_id, delivery_id in deliveries:
            self.assess_delivery(task_id, delivery_id)

    def _report(self, db: sqlite3.Connection, task_id: str, report_id: str) -> sqlite3.Row | None:
        row = db.execute("SELECT * FROM task_reports WHERE report_id=?", (report_id,)).fetchone()
        if row is not None and row["task_id"] != task_id:
            raise TaskStoreError("报告不属于该任务")
        return row

    def commit_run_report(
        self, task_id: str, run_id: str, report_id: str, *, kind: str, text: str,
        revision: int, artifact_ids: tuple[str, ...] = (), recheck_input: bool = False,
    ) -> dict[str, Any]:
        """签收报告。带成果的 note 是检查点，正式报告等待实际退出再结算。"""
        if not report_id or kind not in ("note", "delivery", "question", "stopped"):
            raise TaskStoreError("无效的报告")
        if not text.strip() and not artifact_ids:
            raise TaskStoreError("报告需要正文或有效产物")
        digest = self.store._digest(task_id, run_id, kind, text, str(revision), *artifact_ids)
        for record in self._records(task_id, run_id, artifact_ids):
            if record["requirement_revision"] != revision:
                raise TaskStoreError("成果和报告的要求版本不同")
            self._verify(record)
        with self.store._write() as db:
            previous = self._report(db, task_id, report_id)
            if previous is not None:
                if previous["params_digest"] != digest:
                    raise TaskStoreError("报告标识与原内容冲突")
                return self._report_receipt(previous)
            if check_run(db, task_id, run_id)["status"] != "running":
                raise TaskStoreError("该班未运行或已结束")
            if recheck_input and kind in ("question", "delivery"):
                if not report_can_start(db, task_id, run_id):
                    return {"deferred": True}
            stopping = db.execute("SELECT status FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            if kind == "stopped" and stopping[0] not in ("paused", "closed"):
                raise TaskStoreError("本班没有已记录的停手意图")
            # 正式报告签收后，原班仍可在收尾时留下检查点。
            if kind != "note" and db.execute(
                "SELECT 1 FROM task_reports WHERE run_id=? AND kind!='note'", (run_id,),
            ).fetchone():
                raise TaskStoreError("该班已有正式报告")
            db.execute(
                "INSERT INTO task_reports (report_id,task_id,run_id,kind,text,requirement_revision,"
                "artifact_ids,params_digest,settled_at) VALUES (?,?,?,?,?,?,?, ?,"
                " CASE WHEN ?='note' THEN CURRENT_TIMESTAMP END)",
                (report_id, task_id, run_id, kind, text, revision, json.dumps(artifact_ids),
                 digest, kind),
            )
            return self._report_receipt(self._report(db, task_id, report_id))

    @staticmethod
    def _report_receipt(report: sqlite3.Row) -> dict[str, Any]:
        return {
            "report_id": report["report_id"],
            "run_id": report["run_id"],
            "settled": report["settled_at"] is not None,
            "delivery_id": report["report_id"]
            if report["kind"] == "delivery" and report["settled_at"] is not None else None,
            "checkpoint_id": report["report_id"]
            if report["kind"] == "note" and json.loads(report["artifact_ids"]) else None,
        }

    def reconcile_pending_report(
        self, task_id: str, report_id: str, *, confirm_exit: Callable[[str, str], bool],
        generation: str | None = None,
    ) -> dict[str, Any]:
        """核实原运行和所属作业退出后，一次性写入正式报告和秘书事件。"""
        with self.store._database() as db:
            report = self._report(db, task_id, report_id)
        if report is None:
            raise TaskStoreError("交付尚未确认")
        if report["settled_at"] is not None:
            return self._report_receipt(report)
        run_id = report["run_id"]
        if not confirm_exit(task_id, run_id):
            raise TaskStoreError("原执行或所属作业尚未确认退出")
        records = self._verify_report(report)
        with self.store._write() as db:
            report = self._report(db, task_id, report_id)
            if report["settled_at"] is not None:
                return self._report_receipt(report)
            run = check_run(db, task_id, run_id)
            if run["status"] != "running":
                raise TaskStoreError("原执行状态已改变，报告待核对")
            kind = report["kind"]
            outcome = {"delivery": "reported_delivery", "question": "awaiting_input",
                       "stopped": "stopped"}[kind]
            db.execute(
                "UPDATE runs SET status='ended',outcome=?,ended_at=CURRENT_TIMESTAMP"
                " WHERE run_id=?", (outcome, run_id),
            )
            if kind == "question":
                opened = db.execute(
                    "UPDATE tasks SET status='needs_input' WHERE task_id=? AND status='open'",
                    (task_id,),
                ).rowcount
                # 先到的答案随旧班一起核对，当前代际才可据此开班。
                answered = db.execute(
                    "SELECT 1 FROM task_messages WHERE task_id=? AND question_id=?"
                    " AND kind='answer'",
                    (task_id, report_id),
                ).fetchone()
                if answered:
                    if opened:
                        db.execute("UPDATE tasks SET status='open' WHERE task_id=?", (task_id,))
                        if generation == run["generation"]:
                            self.store._continue_run(db, task_id, generation)
                    db.execute("UPDATE task_reports SET settled_at=CURRENT_TIMESTAMP"
                               " WHERE report_id=?", (report_id,))
                    return self._report_receipt(self._report(db, task_id, report_id))
            event_text = report["text"]
            if kind == "delivery":
                db.execute(
                    "INSERT INTO task_deliveries"
                    " SELECT ?,?,COALESCE(MAX(version),0)+1 FROM task_deliveries WHERE task_id=?",
                    (report_id, task_id, task_id),
                )
                self.store._queue_pending_continue(db, task_id, run_id, generation)
                # 创建事件时固定版本说明，兼容旧版已经写过历史的事件。
                event_text += f"\n本版依据到第 {report['requirement_revision']} 条要求。"
            db.execute("UPDATE task_reports SET settled_at=CURRENT_TIMESTAMP WHERE report_id=?",
                       (report_id,))
            event_id = uuid4().hex
            insert_message(
                db, task_id, event_id, target="secretary", source="worker", kind=kind,
                text=event_text, attachment_refs=tuple(r["artifact_id"] for r in records),
                run_id=run_id, question_id=report_id if kind == "question" else None,
                event_id=event_id, requirement_revision=report["requirement_revision"],
                report_id=report_id,
            )
            return self._report_receipt(self._report(db, task_id, report_id))

    def pending_reports(self) -> list[dict[str, Any]]:
        """列出待核对的签收报告，供独占启动流程按执行身份核验。"""
        with self.store._database() as db:
            return [dict(row) for row in db.execute(
                "SELECT task_id,run_id,report_id,kind FROM task_reports"
                " WHERE settled_at IS NULL ORDER BY rowid",
            )]

    def report_receipt(self, task_id: str, report_id: str) -> dict[str, Any] | None:
        """读取已签收报告的程序回执。"""
        with self.store._database() as db:
            report = self._report(db, task_id, report_id)
            return self._report_receipt(report) if report is not None else None

    def unconfirmed_artifacts(self, task_id: str) -> list[dict[str, Any]]:
        """列出已冻结但还没有任何报告认领的文件，供秘书核对。"""
        with self.store._database() as db, db:
            db.execute("BEGIN")
            artifacts = db.execute(
                "SELECT * FROM task_artifacts WHERE task_id=? ORDER BY rowid", (task_id,),
            ).fetchall()
            report_refs = db.execute(
                "SELECT artifact_ids FROM task_reports WHERE task_id=?", (task_id,),
            ).fetchall()
        referenced = set()
        for (raw,) in report_refs:
            try:
                ids = json.loads(raw)
            except ValueError:
                continue
            if isinstance(ids, list):
                referenced.update(identity for identity in ids if isinstance(identity, str))
        return [dict(row) for row in artifacts if row["artifact_id"] not in referenced]

    def deliveries(self, task_id: str) -> list[dict[str, Any]]:
        """查询正式交付和固定成果元数据。"""
        with self.store._database() as db:
            rows = db.execute(
                "SELECT d.*,r.run_id,r.requirement_revision,r.text,r.artifact_ids"
                " FROM task_deliveries d JOIN task_reports r ON r.report_id=d.delivery_id"
                " WHERE d.task_id=? ORDER BY d.version", (task_id,),
            ).fetchall()
        result = []
        for row in rows:
            detail = dict(row)
            try:
                ids = json.loads(detail.pop("artifact_ids"))
                detail["artifacts"] = self._records(task_id, row["run_id"], ids)
            except (ValueError, TypeError):
                detail["artifacts"] = []
            result.append(detail)
        return result

    def latest_checkpoint(self, task_id: str) -> dict[str, Any] | None:
        """按报告入账顺序返回最近可验证的检查点或正式交付。"""
        with self.store._database() as db:
            # 交付可能在后续收尾检查点之后才结算。字节的先后看报告入账顺序。
            reports = db.execute(
                "SELECT * FROM task_reports WHERE task_id=? AND settled_at IS NOT NULL"
                " AND artifact_ids!='[]' AND (kind='note' OR (kind='delivery' AND EXISTS ("
                " SELECT 1 FROM task_deliveries d"
                " WHERE d.delivery_id=task_reports.report_id AND d.task_id=task_reports.task_id)))"
                " ORDER BY rowid DESC", (task_id,),
            ).fetchall()
        for report in reports:
            try:
                records = self._verify_report(report)
            except ArtifactUnavailable:
                continue
            return {
                "checkpoint_id": report["report_id"], "run_id": report["run_id"],
                "requirement_revision": report["requirement_revision"], "text": report["text"],
                "artifacts": records, "source": report["kind"],
            }
        return None

    def stage_checkpoint(
        self, task_id: str, checkpoint_id: str, task_dir: Path,
    ) -> tuple[Path, ...]:
        """把已核验的固定成果暂存到任务目录，交给原任务 Worker 只读使用。"""
        with self.store._database() as db:
            report = self._report(db, task_id, checkpoint_id)
        if (report is None or report["kind"] not in ("note", "delivery")
                or report["settled_at"] is None):
            raise TaskStoreError("无法读取原检查点")
        records = self._verify_report(report)
        folder = Path(mkdtemp(prefix="checkpoint-", dir=task_dir))
        try:
            results = []
            for record in records:
                parent = folder / record["artifact_id"]
                parent.mkdir(mode=0o700)
                destination = parent / record["name"]
                with _read_regular(self._verify(record)) as original, destination.open("xb") as f:
                    shutil.copyfileobj(original, f)
                with _read_regular(destination) as copied:
                    if hashlib.file_digest(copied, "sha256").hexdigest() != record["sha256"]:
                        raise TaskStoreError("检查点复制后字节未通过校验")
                results.append(destination)
            return tuple(results)
        except BaseException:
            shutil.rmtree(folder)
            raise

    def resolve_delivery_artifact(self, task_id: str, delivery_id: str, artifact_id: str) -> Path:
        """只解析该任务的正式交付所引用的固定文件，发送方仍需查权限。"""
        with self.store._database() as db:
            row = db.execute(
                "SELECT r.run_id,r.artifact_ids FROM task_deliveries d"
                " JOIN task_reports r ON r.report_id=d.delivery_id"
                " WHERE d.task_id=? AND d.delivery_id=?", (task_id, delivery_id),
            ).fetchone()
        if row is None or artifact_id not in json.loads(row["artifact_ids"]):
            raise TaskStoreError("找不到本任务交付中的成果引用")
        (artifact,) = self._records(task_id, row["run_id"], [artifact_id])
        return self._verify(artifact)
