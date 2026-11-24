"""从可信父进程接收许可，运行一班 Worker。"""

import hashlib
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from palbot.agent import StreamIncompleteError, WorkerRunEnded, agent_loop
from palbot.jobs import ShellJob, ShellJobs
from palbot.logs import ToolResult
from palbot.session import append_durable_item, append_items, load_history
from palbot.tool_context import ToolContext, WorkerApprovalPending, WorkerToolHooks
from palbot.tools import _shell_secret_values, execute_worker_tool
from palbot.turn_control import TurnControl, TurnInterrupted
from palbot.worker_progress import ERROR_OUTCOMES, PREVIEW_BYTES, preview
from palbot.worker_protocol import VERSION, receive, send

logger = logging.getLogger(__name__)


def _client() -> Any:
    from openai import OpenAI

    return OpenAI(api_key=os.environ["PALBOT_API_KEY"], base_url=os.environ["PALBOT_BASE_URL"])


class Worker:
    def __init__(self, channel: socket.socket, control_channel: socket.socket, start: dict) -> None:
        self.channel = channel
        self.control_channel = control_channel
        self.identity = {key: start[key] for key in ("version", "run_id", "nonce")}
        self.lock = threading.Lock()
        self.sequence = 0
        self.control = TurnControl()
        self.changed = threading.Event()
        self.closed = threading.Event()
        self.leases: list[socket.socket] = []
        self.lease_lock = threading.Lock()
        self.reported = False
        self.rounds = 0
        self.limit = start["max_rounds"]
        self.terminal_approval: str | None = None
        self.handoff_failed = threading.Event()
        self._last_visible_tick = float("-inf")
        self._preview_secrets = _shell_secret_values(None, os.environ)

    def rpc(self, kind: str, **data: Any) -> Any:
        with self.lock:
            if self.closed.is_set():
                raise EOFError("Worker 已断连")
            self.sequence += 1
            send(self.channel, {**self.identity, "seq": self.sequence, "kind": kind, **data})
            reply = receive(self.channel)
            if reply.get("seq") != self.sequence:
                raise ValueError("Worker 回复顺序错误")
            if "error" in reply:
                raise ValueError(reply["error"])
            return reply["result"]

    def listen(self) -> None:
        try:
            while self.control_channel.recv(1):
                self.changed.set()
        finally:
            with self.lease_lock:
                self.closed.set()
                for lease in self.leases:
                    lease.close()
            self.changed.set()
            # SDK 卡在请求建立时也不能让父端失联的 Worker 永久存活。
            watchdog = threading.Timer(1.2, os._exit, args=(1,))
            watchdog.daemon = True
            watchdog.start()
            self.control.cancel()

    def spawn_shell(
        self, args: Any, *, shell: bool, cwd: Path, env: dict, stdout: Any,
        output: Path, job_id: str, owner: Any, call_id: str, command: str,
    ) -> tuple[subprocess.Popen, socket.socket]:
        if owner is None or owner.run_id != self.identity["run_id"]:
            raise ValueError("缺少受管作业属主")
        read, write = socket.socketpair()
        process = None
        try:
            with self.lease_lock:
                self.control.raise_if_cancelled()
                if self.closed.is_set():
                    raise TurnInterrupted()
                if "PYTHONPATH" in os.environ:
                    # 仅可信启动者显式注入，用于离线夹具及其后代。
                    env = {**env, "PYTHONPATH": os.environ["PYTHONPATH"]}
                process = subprocess.Popen(
                    [sys.executable, "-m", "palbot.worker_shell", str(read.fileno())],
                    pass_fds=(read.fileno(),), start_new_session=True, env=env,
                    stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT,
                )
                read.close()
                self.leases.append(write)
            self.rpc("job_register", pid=process.pid, job_id=job_id,
                     call_id=call_id, output=str(output))
            send(write, {"args": args, "shell": shell, "cwd": str(cwd)})
        except BaseException:
            write.close()
            if process is not None:
                process.wait(timeout=3)
            raise
        finally:
            read.close()
        return process, write

    def handoff_job(self, job: ShellJob) -> None:
        try:
            self.rpc("job_done", job_id=job.id, exit_code=job.exit_code,
                     summary=job.read_output(job.output_path)[:16000], background=job.background)
        except Exception:
            self.handoff_failed.set()
        finally:
            self.changed.set()

    def report(self, _context: ToolContext, call_id: str, data: dict) -> dict:
        if self.reported and data["kind"] != "note":
            raise ValueError("本班的正式报告已签收，收尾时只能保存进度。")
        result = self.rpc("report", call_id=call_id, report=data)
        if not result.get("deferred"):
            self.reported = self.reported or data["kind"] != "note"
        return result

    def before_request(self) -> None:
        if self.limit is not None and self.rounds >= self.limit:
            raise WorkerRunEnded("limit_reached")
        self.rounds += 1
        self.rpc("progress", stage="request", rounds=self.rounds)

    def visible_delta(self, _text: str) -> None:
        now = time.monotonic()
        if now - self._last_visible_tick >= 0.5:
            self._last_visible_tick = now
            self.rpc("visible_activity")

    def visible_text(self, text: str, _phase: str | None) -> None:
        self.rpc("visible_text", text=preview(text, self._preview_secrets, 1024))

    def tool_observed(self, call_id: str, args: str, result: ToolResult) -> None:
        text = result.text if isinstance(result.text, str) else ""
        raw = text.encode("utf-8", errors="replace")
        digest = None
        if isinstance(result.text, str) and len(raw) <= PREVIEW_BYTES:
            digest = hashlib.sha256(raw).hexdigest()
        try:
            normalized = json.dumps(json.loads(args), sort_keys=True)
        except ValueError:
            normalized = args
        self.rpc("tool_observed", call_id=call_id, outcome=result.outcome,
                 error_code=result.error_code, error_type=result.error_type,
                 exit_code=result.exit_code,
                 text=preview(text, self._preview_secrets),
                 call_digest=hashlib.sha256(normalized.encode(errors="replace")).hexdigest(),
                 result_digest=digest)

    def run(self, start: dict, client_factory: Callable[[], Any]) -> None:
        raw = start["context"]
        for name in ("task_dir", "repo_path", "skills_dir"):
            if raw.get(name) is not None:
                raw[name] = Path(raw[name])
        for name in ("protected_paths", "attachment_paths"):
            raw[name] = tuple(map(Path, raw.get(name, ())))
        worker = ToolContext(**raw)
        session = Path(start["session"])
        if worker.inbox_v1:
            self.run_inbox(start["model"], session, worker, client_factory)
            return
        client = client_factory()
        history = load_history(session)
        index = 0
        fresh: list[str] = []

        def save(item: dict) -> None:
            nonlocal index
            index += 1
            append_durable_item(session, {**item, "message_id": f"{worker.run_id}:item:{index}"})

        def inbox(*, closing: bool = False) -> list[str]:
            kinds = []
            while transferred := self.rpc("inbox", closing=closing):
                history.extend(entry["item"] for entry in transferred)
                fresh.extend(mid for entry in transferred for mid in entry["item"][
                    "source_message_ids"
                ])
                kinds.extend(entry["kind"] for entry in transferred)
            return kinds

        def steer() -> list[str]:
            inbox()
            return []

        def before_request() -> None:
            self.before_request()
            inbox()
            self.rpc("model_input", message_ids=fresh)
            fresh.clear()

        if start["goal"]:
            item = {"role": "user", "content": start["goal"]}
            history.append(item)
            save(item)
        hooks = WorkerToolHooks(
            report=self.report,
            before_effect=lambda _ctx, _operation: self.rpc("before_report_effect"),
            authorize=lambda ctx, call, op, ask: self.rpc(
                "authorize", call_id=call, tool=op.tool, params=op.params, ask=ask,
                policy_revision=ctx.policy_revision,
            ),
            current_context=lambda ctx: replace(ctx, **self.rpc("policy")),
        )
        outcome = "completed_no_report"
        cleaning_report = False

        observation: ToolResult | None = None
        tool_args = ""
        current_call = ""

        def observe(result: ToolResult) -> None:
            nonlocal outcome, observation
            observation = result
            if result.outcome in ERROR_OUTCOMES:
                outcome = "failed"

        def before_tool(call_id: str, tool: str, args: str) -> bool:
            nonlocal observation, tool_args, current_call
            observation, tool_args, current_call = None, args, call_id
            self.rpc("progress", stage="tool", label=tool, call_id=call_id)
            return self.rpc("effect_intent", call_id=call_id, tool=tool, args=args)

        def effect_saved(call_id: str, _item: dict) -> None:
            self.rpc("effect_saved", call_id=call_id,
                     result_ref=f"{worker.run_id}:item:{index}")
            if observation is not None:
                self.tool_observed(call_id, tool_args, observation)

        with ShellJobs(
            lambda _notice: self.changed.set(), managed_spawner=self.spawn_shell,
            managed_output=Path(start["output_dir"]), managed_result=self.handoff_job,
        ) as jobs:
            try:
                approved = self.rpc("approved_operation")
                if approved is not None:
                    self.rpc("progress", stage="tool", label=approved["tool"],
                             call_id=approved["request_id"])
                    result = execute_worker_tool(
                        approved["tool"], approved["arguments"], worker=worker,
                        call_id=approved["request_id"], hooks=hooks, jobs=jobs,
                        control=self.control, session_path=session, sandbox_read_paths=(),
                    )
                    text = getattr(result, "text", result)
                    item = {"role": "user", "content": f"原审批操作的执行结果：{text}"}
                    history.append(item)
                    save(item)
                    result = result if isinstance(result, ToolResult) else ToolResult(result)
                    observe(result)
                    self.tool_observed(approved["request_id"], json.dumps(approved["arguments"]),
                                       result)
                while True:
                    inbox()
                    received = []
                    try:
                        agent_loop(
                            client, start["model"], history, save,
                            self.visible_text, self.visible_delta,
                            on_reasoning_delta=lambda _: None,
                            jobs=jobs, cache_key=worker.sub_id, drain_steer=steer,
                            worker=worker, worker_hooks=hooks, control=self.control,
                            session_path=session, before_request=before_request,
                            stop_after_tool=None if cleaning_report else lambda: self.reported,
                            on_tool_result=observe,
                            on_request_ready=lambda: self.rpc("request_ready"),
                            before_effect=before_tool,
                            on_effect_saved=effect_saved,
                        )
                    except WorkerApprovalPending as exc:
                        self.terminal_approval = exc.request_id
                        self.tool_observed(
                            current_call, tool_args, ToolResult("", outcome="pending_approval"),
                        )
                    if self.reported or self.terminal_approval or jobs.has_pending_jobs():
                        self.rpc("progress", stage="waiting_jobs")
                        while jobs.has_pending_jobs():
                            self.control.raise_if_cancelled()
                            self.changed.wait(0.1)
                            self.changed.clear()
                            received.extend(inbox(closing=bool(
                                self.reported or self.terminal_approval
                            )))
                            if "stop" in received:
                                self.terminal_approval = None
                                if self.reported:
                                    cleaning_report = True
                                    item = {"role": "user", "content":
                                            "正式报告已签收。请只收尾已有作业并保存进度。"}
                                    history.append(item)
                                    save(item)
                                break
                    if self.handoff_failed.is_set():
                        raise WorkerRunEnded("failed")
                    if "stop" in received:
                        continue
                    if self.reported or self.terminal_approval:
                        inbox(closing=True)
                        break
                    if not (received + inbox()):
                        break
            except WorkerRunEnded as exc:
                outcome = str(exc)
            except TurnInterrupted:
                outcome = "interrupted"
            except Exception as exc:
                outcome = "failed"
                if not self.closed.is_set():
                    self.rpc("request_error", error_type=type(exc).__name__,
                             outcome="stream_failed" if isinstance(exc, StreamIncompleteError)
                             else "failed")
            if not self.closed.is_set():
                self.rpc("exit", outcome=outcome, approval_id=self.terminal_approval,
                         result_ref=f"{worker.run_id}:item:{index}" if index else None)

    def run_inbox(
        self, model: str, session: Path, worker: ToolContext, client_factory: Callable[[], Any],
    ) -> None:
        history = load_history(session, durable=True)
        seen = {identity for item in history if isinstance(identity := item.get("message_id"), str)}
        current_call = ""
        current_args = ""

        def save(item: dict) -> None:
            append_items(session, [item], durable=True)

        def before_request() -> None:
            self.before_request()
            while batch := self.rpc("inbox"):
                for item in batch:
                    if item["message_id"] not in seen:
                        seen.add(item["message_id"])
                        history.append(item)

        def shell_tool(tool: str, arguments: dict, call_id: str) -> ToolResult:
            return ToolResult(**self.rpc("shell_tool", tool=tool, arguments=arguments,
                                         call_id=call_id))

        def document_gate(operation: Any) -> None:
            self.rpc("document_gate", tool=operation.tool, arguments=operation.arguments)

        def tool_started(call_id: str, tool: str, args: str) -> bool:
            nonlocal current_call, current_args
            current_call, current_args = call_id, args
            self.rpc("progress", stage="tool", label=tool, call_id=call_id)
            return True

        hooks = WorkerToolHooks(shell_rpc=shell_tool, check_work=document_gate)
        repaired = False
        context = {
            "role": "user",
            "content": (
                f"运行班次 {worker.run_id}。规范 {worker.task_dir / 'AGENTS.md'}；"
                f"进度 {worker.task_dir / 'PROGRESS.md'}。"
            ),
            "input_source": "task_notification",
        }
        history.append(context)
        try:
            client = client_factory()
            while True:
                text = agent_loop(
                    client, model, history, save, self.visible_text, self.visible_delta,
                    jobs=None, cache_key=worker.sub_id, drain_steer=lambda: [],
                    worker=worker, worker_hooks=hooks, control=self.control,
                    session_path=session, before_request=before_request, before_effect=tool_started,
                    on_tool_result=lambda result: self.tool_observed(
                        current_call, current_args, result,
                    ),
                )
                while True:
                    self.control.raise_if_cancelled()
                    self.changed.clear()
                    result = self.rpc("final", text=text)
                    action = result["action"]
                    if action == "finish":
                        return
                    if action == "input":
                        break
                    if action == "repair":
                        if repaired:
                            self.rpc("exit", reason="正常结束所需的任务文档未补齐")
                            return
                        repaired = True
                        item = {
                            "role": "user", "content": result["message"],
                            "input_source": "task_notification",
                        }
                        history.append(item)
                        save(item)
                        break
                    self.changed.wait(0.25)
        except (TurnInterrupted, EOFError):
            return
        except Exception as exc:
            if not self.closed.is_set():
                self.rpc("exit", reason=f"Worker 回合中断（{type(exc).__name__}）")


def main(
    fd: int, control_fd: int, run_id: str, nonce: str,
    client_factory: Callable[[], Any] = _client,
) -> None:
    with socket.socket(fileno=fd) as channel, socket.socket(fileno=control_fd) as control:
        channel.settimeout(8)
        send(channel, {"kind": "hello", "version": VERSION, "run_id": run_id,
                       "nonce": nonce, "pid": os.getpid()})
        config = receive(channel)
        if config.get("kind") != "permit":
            return
        if (config.get("version"), config.get("run_id"), config.get("nonce")) != (
            VERSION, run_id, nonce,
        ):
            raise ValueError("Worker 许可身份不符")
        channel.settimeout(None)
        worker = Worker(channel, control, config)
        threading.Thread(target=worker.listen, daemon=True).start()
        worker.run(config, client_factory)


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4])
