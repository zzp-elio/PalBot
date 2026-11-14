"""命令行聊天窗口：读一行 → 跑一个回合 → 打印回复。"""

from __future__ import annotations

import hashlib
import logging
import queue
import threading

import openai
from openai import OpenAI

from palbot.agent import RequestHistory, StreamIncompleteError, agent_loop
from palbot.config import load_config, load_environment
from palbot.input import (
    QueuedInput,
    drain_queue_steer,
    drain_queued_inputs,
    flush_pending_tty_input,
    input_reader,
    suppress_echo,
)
from palbot.jobs import ShellJobs, TaskInbox, TaskNotification
from palbot.logs import app_logging, event, setup_logging
from palbot.media import DEFAULT_MEDIA_DIR, create_multimodal_message
from palbot.output import clean_tool_results, prepare_tmp_dir
from palbot.session import append_items, load_history, repair_unpaired_calls
from palbot.skills import prepare_skills
from palbot.stt import prepare_transcriber

try:
    from palbot.tools import (
        ApprovalDecision,
        ApprovalRequest,
        approval_session_description,
        get_permission_mode,
        is_sandbox_terminal_enabled,
        set_approval_handler,
        set_permission_mode,
        set_sandbox_terminal,
        set_workspace,
    )
except ImportError:  # pragma: no cover
    approval_session_description = None
    get_permission_mode = None
    is_sandbox_terminal_enabled = None
    set_approval_handler = None
    set_permission_mode = None
    set_sandbox_terminal = None
    set_workspace = None


logger = logging.getLogger(__name__)


def cli_approval_handler(request: ApprovalRequest) -> ApprovalDecision:
    """展示实际授权范围并返回用户选择。"""
    print(f"\n⚠️  [操作审批申请]\n  {request.display}")
    print(approval_session_description(request))
    prompt = "是否允许？ [y] 允许本次 / [a] 本会话允许 / [n] 拒绝 (默认 n): "
    try:
        choice = input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return "reject"
    if choice == "y":
        return "once"
    if choice == "a":
        return "session"
    return "reject"


def main() -> None:
    dotenv_data = load_environment()  # 保留原有环境加载，并记录需要隐藏的值。
    config = load_config()
    clean_tool_results(config.workspace_dir)
    setup_logging(dotenv_data, level=config.log_level)
    prepare_tmp_dir(config.workspace_dir)
    for warning in prepare_skills(config.builtin_skills):
        print(f"技能告警：{warning}")
    transcriber = prepare_transcriber(config, DEFAULT_MEDIA_DIR)
    if set_workspace is not None:
        set_workspace(config.workspace_dir)
    if set_permission_mode is not None:
        set_permission_mode(config.permission_mode)
    if set_sandbox_terminal is not None:
        set_sandbox_terminal(config.sandbox_terminal)

    if set_approval_handler is not None:
        set_approval_handler(cli_approval_handler)

    client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    session_path = config.session_path
    cache_key = "palbot-" + hashlib.sha256(str(session_path).encode("utf-8")).hexdigest()[:12]
    history = load_history(session_path)
    request_history = RequestHistory()
    print(f"已读取 {len(history)} 条历史（{session_path}）")
    print("PalBot 已启动，输入 /exit 退出。")

    # 为什么输入用 daemon 后台线程读取、agent 留在主线程：
    # Python 的信号（KeyboardInterrupt）只在主线程分发。agent 留在主线程才能响应 Ctrl+C 中断；
    # 输入线程设为 daemon 可以在主线程退出时随之退出，避免阻止进程关闭。
    input_queue: queue.Queue[QueuedInput | str | None] = queue.Queue()
    reader_thread = threading.Thread(target=input_reader, args=(input_queue,), daemon=True)
    reader_thread.start()

    streaming = False
    reasoning_streaming = False
    should_exit = False
    task_inbox = TaskInbox()

    def save(item: dict) -> None:
        """把单条历史项即时追加写入会话文件，实现来一条写一条。"""
        append_items(session_path, [item])

    def drain_notifications() -> list[TaskNotification]:
        notices = task_inbox.drain()
        for notice in notices:
            print(f"\n{notice.text}")
        return notices

    def save_pending_notifications() -> bool:
        notices = drain_notifications()
        for notice in notices:
            item = notice.history_item()
            history.append(item)
            save(item)
        return bool(notices)

    def consume_notifications() -> bool:
        return save_pending_notifications() and task_inbox.allow_wake()

    def on_reasoning_delta(delta: str) -> None:
        """流式思考增量：首字输出 [思考] 前缀，后续逐字流式刷新。"""
        nonlocal reasoning_streaming
        if not reasoning_streaming:
            print("  [思考] ", end="", flush=True)
            reasoning_streaming = True
        print(delta, end="", flush=True)

    def on_reasoning_done() -> None:
        """思考流闭合：换行并重置状态。"""
        nonlocal reasoning_streaming
        if reasoning_streaming:
            print()
            reasoning_streaming = False

    def on_delta(delta: str) -> None:
        """流式文字增量：逐字输出。"""
        nonlocal streaming, reasoning_streaming
        if reasoning_streaming:
            print()
            reasoning_streaming = False
        if not streaming:
            print("PalBot> ", end="", flush=True)
            streaming = True
        print(delta, end="", flush=True)

    def on_text(text: str, phase: str | None) -> None:
        """整条消息完成：已流式输出过就换行，未流式过则整条打印。"""
        nonlocal streaming, reasoning_streaming
        if reasoning_streaming:
            print()
            reasoning_streaming = False
        if streaming:
            print()
            streaming = False
        else:
            print(f"PalBot> {text}")

    def drain_steer() -> list[QueuedInput]:
        """忙碌时取走排队的插话文本；若用户输入了 /exit 则标记退出但不发给模型。"""
        nonlocal should_exit, streaming, reasoning_streaming
        msgs, want_exit = drain_queue_steer(input_queue)
        if want_exit:
            should_exit = True
        if msgs:
            if reasoning_streaming:
                print()
                reasoning_streaming = False
            if streaming:
                print()
                streaming = False
            for msg in msgs:
                print(f"  [已接收插话] {msg.text}")
        return msgs

    with (
        ShellJobs(task_inbox.put) as jobs,
        app_logging(logger, "cli", config, session_path, len(history)),
    ):
        while not should_exit:
            # 空闲时优先检查队列中是否有中断前残留的排队输入
            # 为什么 Ctrl+C 后排队的话保留：避免丢失用户在忙碌期间输入的内容，回到空闲后自动补发。
            queued_lines, want_exit = drain_queued_inputs(input_queue)
            if want_exit and not queued_lines:
                break
            if queued_lines:
                print(f"还有 {len(queued_lines)} 条排队的输入，将合并作为下一条发送")
                lines = [item.text for item in queued_lines]
                if want_exit:
                    should_exit = True
            elif consume_notifications():
                lines = []
            else:
                # 队列为空、进入等待输入前冲刷终端硬件缓冲，防止流式期间未成行的残余按键污染提示符
                flush_pending_tty_input()
                # 打印提示符，等待新输入
                print("你> ", end="", flush=True)
                # 为什么用带 timeout 的 get 而不是无限阻塞的 get()：
                # 保证主线程等待用户输入时按 Ctrl+C 能立刻被捕获并正常退出。
                first_item = None
                try:
                    while first_item is None:
                        try:
                            item = input_queue.get(timeout=0.5)
                            if item is None or (
                                isinstance(item, str) and item.strip() in ("/exit", "/quit")
                            ):
                                should_exit = True
                                break
                            if isinstance(item, str) and item.strip():
                                first_item = item.strip()
                        except queue.Empty:
                            if consume_notifications():
                                first_item = ""
                except KeyboardInterrupt:
                    # 空闲时按 Ctrl+C 退出
                    break

                if should_exit or first_item is None:
                    break

                # 快速斜杠指令拦截
                if (
                    first_item == "/mode"
                    or first_item.startswith("/mode ")
                    or first_item in ("/turbo", "/default", "/manual", "/sandbox")
                    or first_item.startswith("/sandbox ")
                ):
                    if first_item == "/mode":
                        m = get_permission_mode() if get_permission_mode is not None else "default"
                        s = (
                            "开启 [ON]"
                            if (is_sandbox_terminal_enabled and is_sandbox_terminal_enabled())
                            else "关闭 [OFF]"
                        )
                        print(f"当前审批模式: {m} | 终端沙箱: {s}")
                    elif first_item.startswith("/mode "):
                        tgt = first_item.split(maxsplit=1)[1].strip().lower()
                        if tgt in ("manual", "default", "turbo"):
                            if set_permission_mode is not None:
                                set_permission_mode(tgt)
                            print(f"已切换审批模式为: {tgt}")
                        else:
                            print(f"未知模式: {tgt}，可选: manual | default | turbo")
                    elif first_item == "/turbo":
                        if set_permission_mode is not None:
                            set_permission_mode("turbo")
                        print("已切换至 Turbo 模式：所有命令自动放行（Safety Floor 保底）")
                    elif first_item == "/default":
                        if set_permission_mode is not None:
                            set_permission_mode("default")
                        print("已切换至 Default 模式：只读命令放行，变更与未知命令需人机审批")
                    elif first_item == "/manual":
                        if set_permission_mode is not None:
                            set_permission_mode("manual")
                        print("已切换至 Manual 模式：本会话未授权的工具操作需人工审批")
                    elif first_item == "/sandbox" or first_item.startswith("/sandbox "):
                        parts = first_item.split(maxsplit=1)
                        cur = (
                            is_sandbox_terminal_enabled()
                            if is_sandbox_terminal_enabled is not None
                            else False
                        )
                        valid_on = ("1", "true", "on", "yes", "enable", "open")
                        ns = not cur if len(parts) == 1 else parts[1].strip().lower() in valid_on
                        if set_sandbox_terminal is not None:
                            set_sandbox_terminal(ns)
                        print(f"终端内核沙箱已{'开启 [ON]' if ns else '关闭 [OFF]'}")
                    continue

                lines = [first_item] if first_item else []
                # 取出伴随第一条同时在队列中的其余已有输入
                more_lines, want_exit = drain_queued_inputs(input_queue)
                lines.extend(item.text for item in more_lines)
                if want_exit:
                    should_exit = True

            # 多行排队输入原子合并为单条规范 user 消息记录并写盘
            if lines:
                save_pending_notifications()
                task_inbox.user_spoke()
                full_text = "\n".join(lines)
                try:
                    user_item = create_multimodal_message(full_text)
                except Exception as e:
                    event(logger, "input.attachment_dropped", level=logging.WARNING,
                          exc_info=True, stack_only=True, reason="assembly_error")
                    print(f"  [提示] 媒体读取失败，转为普通文本：{e}")
                    user_item = {"role": "user", "content": full_text}
                history.append(user_item)
                save(user_item)

            try:
                with suppress_echo():
                    agent_loop(
                        client,
                        config.model,
                        history,
                        save,
                        on_text,
                        on_delta,
                        cache_key=cache_key,
                        drain_steer=drain_steer,
                        on_reasoning_delta=on_reasoning_delta,
                        on_reasoning_done=on_reasoning_done,
                        dotenv_data=dotenv_data,
                        sandbox_read_paths=config.sandbox_read_paths,
                        session_path=session_path,
                        request_history=request_history,
                        on_tool_call=lambda name, args: print(f"  [工具] {name} {args}"),
                        jobs=jobs,
                        transcriber=transcriber,
                        drain_notifications=drain_notifications,
                    )
            except openai.APIError as e:
                if reasoning_streaming:
                    print()
                    reasoning_streaming = False
                if streaming:
                    print()
                    streaming = False
                print(f"请求失败：{type(e).__name__}: {e}")
            except StreamIncompleteError:
                if reasoning_streaming:
                    print()
                    reasoning_streaming = False
                if streaming:
                    print()
                    streaming = False
                print("回复不完整，已保存收到的文字")
            except KeyboardInterrupt:
                if reasoning_streaming:
                    print()
                    reasoning_streaming = False
                if streaming:
                    print()
                    streaming = False
                print("\n（已中断本回合）")
                # 中断时为未配对的工具调用生成中断 output，并立即写盘持久化
                for item in repair_unpaired_calls(history, output="用户中断，该工具未执行"):
                    save(item)

            if should_exit:
                break
