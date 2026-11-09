"""命令行聊天窗口：读一行 → 跑一个回合 → 打印回复。"""

import hashlib
import os
import queue
import threading
from pathlib import Path

import openai
from dotenv import load_dotenv
from openai import OpenAI

from palbot.agent import StreamIncompleteError, agent_loop
from palbot.config import load_config
from palbot.input import (
    drain_queue_steer,
    drain_queued_inputs,
    flush_pending_tty_input,
    input_reader,
    suppress_echo,
)
from palbot.session import append_items, load_history, repair_unpaired_calls

try:
    from palbot.tools import set_permission_mode, set_sandbox_terminal, set_workspace
except ImportError:  # pragma: no cover
    set_workspace = None
    set_permission_mode = None
    set_sandbox_terminal = None


def main() -> None:
    load_dotenv()  # 把 .env 里的变量读进环境变量
    config = load_config()
    if set_workspace is not None:
        set_workspace(config.workspace_dir)
    if set_permission_mode is not None:
        set_permission_mode(config.permission_mode)
    if set_sandbox_terminal is not None:
        set_sandbox_terminal(config.sandbox_terminal)
    client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    session_path = Path(os.environ.get("PALBOT_SESSION_PATH", "~/.palbot/main.jsonl")).expanduser()
    cache_key = "palbot-" + hashlib.sha256(str(session_path).encode("utf-8")).hexdigest()[:12]
    history = load_history(session_path)
    print(f"已读取 {len(history)} 条历史（{session_path}）")
    print("PalBot 已启动，输入 /exit 退出。")

    # 为什么输入用 daemon 后台线程读取、agent 留在主线程：
    # Python 的信号（KeyboardInterrupt）只在主线程分发。agent 留在主线程才能响应 Ctrl+C 中断；
    # 输入线程设为 daemon 可以在主线程退出时随之退出，避免阻止进程关闭。
    input_queue: queue.Queue = queue.Queue()
    reader_thread = threading.Thread(target=input_reader, args=(input_queue,), daemon=True)
    reader_thread.start()

    streaming = False
    reasoning_streaming = False
    should_exit = False

    def save(item: dict) -> None:
        """把单条历史项即时追加写入会话文件，实现来一条写一条。"""
        append_items(session_path, [item])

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

    def drain_steer() -> list[str]:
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
                print(f"  [已接收插话] {msg}")
        return msgs

    while not should_exit:
        # 空闲时优先检查队列中是否有中断前残留的排队输入
        # 为什么 Ctrl+C 后排队的话保留：避免丢失用户在忙碌期间输入的内容，回到空闲后自动补发。
        queued_lines, want_exit = drain_queued_inputs(input_queue)
        if want_exit and not queued_lines:
            break
        if queued_lines:
            print(f"还有 {len(queued_lines)} 条排队的输入，将合并作为下一条发送")
            lines = queued_lines
            if want_exit:
                should_exit = True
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
                        continue
            except KeyboardInterrupt:
                # 空闲时按 Ctrl+C 退出
                break

            if should_exit or first_item is None:
                break

            lines = [first_item]
            # 取出伴随第一条同时在队列中的其余已有输入
            more_lines, want_exit = drain_queued_inputs(input_queue)
            lines.extend(more_lines)
            if want_exit:
                should_exit = True

        # 多行排队输入原子合并为单条规范 user 消息记录并写盘
        if lines:
            user_item = {"role": "user", "content": "\n".join(lines)}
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
