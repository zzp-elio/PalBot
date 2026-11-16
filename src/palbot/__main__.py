import argparse
import sys


def _wait_for_interrupt() -> None:
    from threading import Event

    Event().wait()


def _run_telegram() -> None:
    from palbot.runtime import open_runtime
    from palbot.telegram import open_telegram

    with open_runtime("telegram") as runtime, open_telegram(runtime) as (telegram, notice):
        if telegram is None:
            raise SystemExit(notice)
        for warning in runtime.skill_warnings:
            print(f"技能告警：{warning}")
        runtime.start(telegram.view)
        telegram.start()
        print("PalBot Telegram 已启动。按 Ctrl+C 退出。")
        try:
            _wait_for_interrupt()
        except KeyboardInterrupt:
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
