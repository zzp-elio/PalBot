import argparse
import signal
import sys
from contextlib import ExitStack
from os import close, pipe, read, write
from pathlib import Path


def _run_telegram(dotenv_path: Path | None = None) -> None:
    stopping = False
    with ExitStack() as resources:
        read_fd, write_fd = pipe()
        resources.callback(close, read_fd)
        resources.callback(close, write_fd)

        def request_stop(_signum: int, _frame: object) -> None:
            nonlocal stopping
            if not stopping:
                stopping = True
                # 管道记住提前到达的信号，也能唤醒正在等待的主线程。
                write(write_fd, b"\0")

        def channel_stopped() -> None:
            # 渠道线程只报告一次退出，ExitStack 会先回收线程再关闭管道。
            if not stopping:
                write(write_fd, b"\1")

        for signum in (signal.SIGTERM, signal.SIGINT):
            previous = signal.signal(signum, request_stop)
            resources.callback(signal.signal, signum, previous)

        from palbot.channels.telegram import open_telegram
        from palbot.runtime import open_runtime

        if stopping:
            return
        context = (
            open_runtime("telegram") if dotenv_path is None
            else open_runtime("telegram", dotenv_path=dotenv_path)
        )
        runtime = resources.enter_context(context)
        try:
            if stopping:
                return
            telegram, notice = resources.enter_context(open_telegram(runtime))
            if telegram is None:
                raise SystemExit(notice)
            for warning in runtime.skill_warnings:
                print(f"技能告警：{warning}")
            if stopping:
                return
            runtime.start(telegram.view)
            if stopping:
                return
            print("PalBot Telegram 启动中。按 Ctrl+C 退出。")
            telegram.start(on_unexpected_exit=channel_stopped)
            if read(read_fd, 1) == b"\1" and not stopping:
                raise SystemExit(1)
        finally:
            runtime.stop()


def main() -> None:
    """保留原交互入口，另提供可与后端并行的只读历史。"""
    parser = argparse.ArgumentParser(prog="palbot")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--telegram", action="store_true", help="只运行 Telegram 私聊，不启动 TUI")
    modes.add_argument("--cli", action="store_true", help="启动兼容 CLI")
    modes.add_argument(
        "--history", action="store_true", help="只读查看会话，可与另一 Telegram 进程并行",
    )
    parser.add_argument("--history-file", type=Path, metavar="绝对路径",
                        help="配合 --history 读取指定 JSONL；省略时使用 HOME 中的会话配置")
    parser.add_argument("--env-file", type=Path, metavar="绝对路径",
                        help="仅供 --telegram 指定密钥环境文件；普通配置仍从 HOME 读取")
    args = parser.parse_args()
    if args.history_file is not None:
        if not args.history:
            parser.error("--history-file 需要与 --history 一起使用")
        if not args.history_file.is_absolute():
            parser.error("--history-file 需要绝对路径")
    if args.env_file is not None:
        if not args.telegram:
            parser.error("--env-file 需要与 --telegram 一起使用")
        if not args.env_file.is_absolute():
            parser.error("--env-file 需要绝对路径")
    if args.history:
        from palbot.channels.tui import run_history_viewer

        run_history_viewer(args.history_file)
    elif args.telegram:
        _run_telegram(args.env_file)
    elif args.cli or not sys.stdin.isatty():
        from palbot.channels.cli import main as cli_main

        cli_main()
    else:
        from palbot.channels.tui import main as tui_main

        tui_main()


if __name__ == "__main__":
    main()
