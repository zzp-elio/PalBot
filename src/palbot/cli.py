"""兼容命令行入口，回合和历史仍由 Runtime 管理。"""

from __future__ import annotations

import queue
import threading
import time
from contextlib import nullcontext

from palbot.input import drain_queue_steer as drain_queue_steer
from palbot.input import drain_queued_inputs as drain_queued_inputs
from palbot.input import flush_pending_tty_input, input_reader, suppress_echo
from palbot.jobs import TaskNotification
from palbot.runtime import APPROVAL_TIMEOUT, TurnView, open_runtime
from palbot.tools import (
    SEND_USER_MESSAGE,
    ApprovalDecision,
    ApprovalRequest,
    approval_session_description,
    redact_shell_output,
)
from palbot.turn_control import TurnControl


def _approval_prompt(request: ApprovalRequest) -> str:
    print(f"\n⚠️  [操作审批申请]\n  {request.display}")
    print(approval_session_description(request))
    return "是否允许？ [y] 允许本次 / [a] 本会话允许 / [n] 拒绝 (默认 n): "


def _approval_choice(choice: str) -> ApprovalDecision:
    choice = choice.strip().lower()
    if choice == "y":
        return "once"
    if choice == "a":
        return "session"
    return "reject"


def cli_approval_handler(request: ApprovalRequest) -> ApprovalDecision:
    """展示实际授权范围并返回用户选择。"""
    try:
        return _approval_choice(input(_approval_prompt(request)))
    except (EOFError, KeyboardInterrupt):
        return "reject"


def main() -> None:
    with open_runtime("cli") as runtime:
        for warning in runtime.skill_warnings:
            print(f"技能告警：{warning}")
        print(f"已读取 {len(runtime.snapshot())} 条历史（{runtime.session_path}）")
        print("PalBot 已启动，输入 /exit 退出。")

        lines: queue.Queue[str | None] = queue.Queue()
        approvals: queue.Queue[tuple[ApprovalRequest, queue.Queue[str | None]]] = queue.Queue()
        threading.Thread(target=input_reader, args=(lines,), daemon=True).start()
        streaming = False
        reasoning = False

        def end_stream() -> None:
            nonlocal streaming, reasoning
            if streaming or reasoning:
                print()
            streaming = reasoning = False

        def on_delta(delta: str) -> None:
            nonlocal streaming
            if not streaming:
                end_stream()
                print("PalBot> ", end="", flush=True)
                streaming = True
            print(delta, end="", flush=True)

        def on_text(text: str, _phase: str | None) -> None:
            printed = streaming
            end_stream()
            if not printed:
                print(f"PalBot> {text}")

        def on_reasoning(delta: str) -> None:
            nonlocal reasoning
            if not reasoning:
                end_stream()
                print("  [思考] ", end="", flush=True)
                reasoning = True
            print(delta, end="", flush=True)

        def notice(message: str) -> None:
            end_stream()
            print(message)

        def notification(task: TaskNotification) -> None:
            notice(task.text)

        def deliver(text: str, _control: TurnControl | None) -> bool:
            end_stream()
            print(f"PalBot> {redact_shell_output(text, runtime.dotenv_data)}", flush=True)
            return True

        def tool_call(name: str, args: str) -> None:
            if name != SEND_USER_MESSAGE:
                notice(f"  [工具] {name} {args}")

        def approve(request: ApprovalRequest, control: TurnControl) -> ApprovalDecision:
            result: queue.Queue[str | None] = queue.Queue(maxsize=1)
            approvals.put((request, result))
            # 由同一个 stdin 读取线程取回答，避免两个线程争抢终端输入。
            deadline = time.monotonic() + APPROVAL_TIMEOUT
            while not control.cancelled and time.monotonic() < deadline:
                try:
                    return _approval_choice(result.get(timeout=0.1) or "")
                except queue.Empty:
                    pass
            control.raise_if_cancelled()
            return "reject"

        view = TurnView(
            notice=notice, text=on_text, delta=on_delta, finished=end_stream,
            notification=notification, reasoning_delta=on_reasoning, reasoning_done=end_stream,
            approval=approve, tool_call=tool_call, deliver_message=deliver,
            usage=lambda cached, total: notice(f"  [缓存] 命中 {cached}/{total} tokens"),
        )
        runtime.start(view)
        prompt_shown = False
        exiting = False
        pending: queue.Queue[str | None] | None = None
        while not exiting or runtime.busy:
            try:
                if not approvals.empty():
                    request, pending = approvals.get_nowait()
                    if exiting:
                        pending.put(None)
                        pending = None
                    else:
                        print(_approval_prompt(request), end="", flush=True)
                if not exiting and not runtime.busy and not prompt_shown:
                    flush_pending_tty_input()
                    print("你> ", end="", flush=True)
                    prompt_shown = True
                try:
                    with suppress_echo() if runtime.busy and pending is None else nullcontext():
                        line = lines.get(timeout=0.1)
                except queue.Empty:
                    continue
            except KeyboardInterrupt:
                if not runtime.cancel():
                    break
                pending = None
                continue
            if pending is not None:
                pending.put(line)
                pending = None
                if line is not None:
                    continue
            if line is None or line.strip() in ("/exit", "/quit"):
                exiting = True
                continue
            prompt_shown = False
            if text := line.strip():
                if (response := runtime.command(text, view)) is not None:
                    notice(response)
                elif runtime.submit(text, view):
                    notice(f"  [已接收插话] {text}")
