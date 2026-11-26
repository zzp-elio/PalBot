"""从可信父进程接收许可，运行一班 Worker。"""

import hashlib
import json
import logging
import os
import socket
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from palbot.agent import agent_loop
from palbot.logs import ToolResult
from palbot.session import append_items, load_history
from palbot.tool_context import ToolContext, WorkerToolHooks
from palbot.tools import _shell_secret_values
from palbot.turn_control import TurnControl, TurnInterrupted
from palbot.worker_progress import PREVIEW_BYTES, preview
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
        self.rounds = 0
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
            self.closed.set()
            self.changed.set()
            # SDK 卡在请求建立时也不能让父端失联的 Worker 永久存活。
            watchdog = threading.Timer(1.2, os._exit, args=(1,))
            watchdog.daemon = True
            watchdog.start()
            self.control.cancel()

    def before_request(self) -> None:
        self.rounds += 1
        self.rpc("progress", stage="request", rounds=self.rounds)

    def visible_delta(self, _text: str) -> None:
        now = time.monotonic()
        if now - self._last_visible_tick >= 0.5:
            self._last_visible_tick = now
            self.rpc("visible_activity")

    def visible_text(self, text: str, _phase: str | None) -> None:
        self.rpc("visible_text", text=preview(text, self._preview_secrets, 1024))

    def reasoning_summary(self, text: str) -> None:
        """只转发完成项的公开摘要，避免混入流式推理增量。"""
        if text.strip():
            self.rpc("reasoning_summary", text=preview(text, self._preview_secrets))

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
        raw["protected_paths"] = tuple(map(Path, raw.get("protected_paths", ())))
        worker = ToolContext(**raw)
        session = Path(start["session"])
        self.run_inbox(start["model"], session, worker, client_factory)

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

        def web_tool(tool: str, arguments: dict, call_id: str) -> ToolResult:
            return ToolResult(**self.rpc("web_tool", tool=tool, arguments=arguments,
                                         call_id=call_id))

        def tool_started(call_id: str, tool: str, args: str) -> None:
            nonlocal current_call, current_args
            current_call, current_args = call_id, args
            self.rpc("progress", stage="tool", label=tool, call_id=call_id)

        hooks = WorkerToolHooks(
            shell_rpc=shell_tool, web_rpc=web_tool, write_permit=lambda: self.rpc("write_permit"),
            spawn_subagent=lambda instruction: self.rpc("spawn_subagent", instruction=instruction),
        )
        location = {
            "task_id": worker.task_id, "sub_id": worker.sub_id, "run_id": worker.run_id,
            "workspace_path": str(worker.workspace), "task_dir": str(worker.task_dir),
            "agents_path": str(worker.workspace / "AGENTS.md"),
        }
        if worker.workspace == worker.task_dir:
            location["progress_path"] = str(worker.task_dir / "PROGRESS.md")
            location["first_card_path"] = str(worker.task_dir / "docs/tasks/task-001.md")
        context = {
            "role": "user",
            "content": "本班运行信息\n" + json.dumps(location, ensure_ascii=False),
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
                    session_path=session, before_request=before_request, on_tool_start=tool_started,
                    on_reasoning_summary=self.reasoning_summary,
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
