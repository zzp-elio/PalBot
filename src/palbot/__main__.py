import sys

from palbot.cli import main as cli_main
from palbot.tui import main as tui_main


def main() -> None:
    """双模入口：默认启动现代 Textual TUI；传入 --cli 或非交互终端管道时平滑降级为 CLI REPL。"""
    if "--cli" in sys.argv:
        sys.argv.remove("--cli")
        cli_main()
    elif not sys.stdin.isatty():
        cli_main()
    else:
        tui_main()


if __name__ == "__main__":
    main()
