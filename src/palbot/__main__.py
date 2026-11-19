import argparse
import signal
import sys
from contextlib import ExitStack
from os import close, pipe, read, write


def _run_telegram() -> None:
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

        for signum in (signal.SIGTERM, signal.SIGINT):
            previous = signal.signal(signum, request_stop)
            resources.callback(signal.signal, signum, previous)

        from palbot.runtime import open_runtime
        from palbot.telegram import open_telegram

        if stopping:
            return
        runtime = resources.enter_context(open_runtime("telegram"))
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
            telegram.start()
            print("PalBot Telegram 已启动。按 Ctrl+C 退出。")
            read(read_fd, 1)
        finally:
            runtime.stop()


def main() -> None:
    """默认打开 TUI，也可只运行 Telegram 或兼容 CLI。"""
    parser = argparse.ArgumentParser(prog="palbot")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--telegram", action="store_true", help="只运行 Telegram 私聊，不启动 TUI")
    modes.add_argument("--cli", action="store_true", help="启动兼容 CLI")
    args = parser.parse_args()
    if args.telegram:
        _run_telegram()
    elif args.cli or not sys.stdin.isatty():
        from palbot.cli import main as cli_main

        cli_main()
    else:
        from palbot.tui import main as tui_main

        tui_main()


if __name__ == "__main__":
    main()
