"""终端异步输入采集与插话管道（Terminal Input Plumbing）。

为什么需要后台线程读输入：
1. Python 的信号（如 Ctrl+C 产生的 KeyboardInterrupt）只在主线程分发。
   为了能随时响应用户的 Ctrl+C 中断，Agent 执行必须留在主线程；
2. 如果主线程卡在阻塞读等待，后台工作（如多任务、子 Agent、工具执行）就无法在主线程执行；
3. 将输入放入后台 daemon 线程，读到的行放入线程安全队列 queue.Queue：
   主线程在干活的中途可以随时无阻塞地探测队列（drain_queue_steer），实现随时插话。
   同时 daemon 线程在主线程退出时会自动被操作系统回收，不会阻止进程退出。

终端流式回显隔离与防光标跳动：
- POSIX 终端在规范模式下默认开启 ECHO（回显），用户打字由内核自动打印在当前光标处；
- 模型高速流式吐字（print flush）与用户键盘敲击抢占同一个物理光标，会导致字符交错与光标抖动；
- 在 Agent 执行流式输出期间，通过 suppress_echo() 临时关闭 stdin 的 termios.ECHO，
  让用户按键无声收集在规范行缓冲中，Enter 提交后由后台线程无缝存入队列，彻底杜绝光标暴跳。
"""

import atexit
import contextlib
import logging
import queue
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_initial_term_attrs = None
try:
    if sys.stdin.isatty():
        import termios

        _initial_term_attrs = termios.tcgetattr(sys.stdin.fileno())
except Exception:
    logger.debug("event=terminal.init_failed", exc_info=True)


def _restore_initial_terminal() -> None:
    """进程退出时的最终安全保障：必定还原终端原始属性。"""
    global _initial_term_attrs
    if _initial_term_attrs is not None:
        try:
            import termios

            termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, _initial_term_attrs)
        except Exception:
            logger.debug("event=terminal.restore_failed", exc_info=True)


atexit.register(_restore_initial_terminal)


def set_terminal_echo(enabled: bool) -> None:
    """设置终端 stdin 的回显标志位。非 TTY 或不支持的环境静默忽略。"""
    try:
        if not sys.stdin.isatty():
            return
        fd = sys.stdin.fileno()
        import termios

        attrs = termios.tcgetattr(fd)
        if enabled:
            attrs[3] |= termios.ECHO
        else:
            attrs[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except Exception:
        logger.debug("event=terminal.echo_failed", exc_info=True)


@contextlib.contextmanager
def suppress_echo():
    """在代码块执行期间临时关闭终端回显，并在退出（无论正常还是异常）时严格还原。"""
    saved_attrs = None
    fd = None
    try:
        if sys.stdin.isatty():
            fd = sys.stdin.fileno()
            import termios

            saved_attrs = termios.tcgetattr(fd)
            new_attrs = list(saved_attrs)
            new_attrs[3] &= ~termios.ECHO
            termios.tcsetattr(fd, termios.TCSANOW, new_attrs)
    except Exception:
        logger.debug("event=terminal.suppress_echo_failed", exc_info=True)

    try:
        yield
    finally:
        if saved_attrs is not None and fd is not None:
            try:
                import termios

                termios.tcsetattr(fd, termios.TCSADRAIN, saved_attrs)
            except Exception:
                logger.debug("event=terminal.restore_echo_failed", exc_info=True)


def flush_pending_tty_input() -> None:
    """冲刷底层终端硬件输入缓冲，清除未成行残留的脏字符（借鉴 nanobot）。"""
    try:
        if not sys.stdin.isatty():
            return
        fd = sys.stdin.fileno()
        import termios

        termios.tcflush(fd, termios.TCIFLUSH)
    except Exception:
        logger.debug("event=terminal.flush_failed", exc_info=True)


def input_reader(q: queue.Queue) -> None:
    """后台 daemon 线程执行体：持续从 stdin 读行放入队列，遇到 EOF 时放入 None 并退出。"""
    while True:
        try:
            line = sys.stdin.readline()
            if not line:
                q.put(None)
                break
            q.put(line.rstrip("\r\n"))
        except (EOFError, ValueError):
            q.put(None)
            break


@dataclass(frozen=True)
class QuestionReply:
    task_id: str
    question_id: str
    text: str


@dataclass
class QueuedInput:
    text: str
    attachments: list[Path] = field(default_factory=list)
    source_message_ids: list[str] = field(default_factory=list)
    question_replies: list[QuestionReply] = field(default_factory=list)

    def add_metadata(self, item: dict[str, Any]) -> None:
        """让合并后的会话项仍可区分引用对应的原始输入。"""
        if self.source_message_ids:
            item["source_message_ids"] = self.source_message_ids
        if self.question_replies:
            item["question_replies"] = [asdict(reply) for reply in self.question_replies]


def merge_queued_inputs(items: Iterable[QueuedInput | str]) -> QueuedInput:
    """把同一批输入合成一条消息，分别保留文字和附件的顺序。"""
    texts: list[str] = []
    attachments: list[Path] = []
    source_message_ids: list[str] = []
    question_replies: list[QuestionReply] = []
    for item in items:
        if isinstance(item, QueuedInput):
            attachments.extend(item.attachments)
            source_message_ids.extend(item.source_message_ids)
            question_replies.extend(item.question_replies)
            text = item.text
        else:
            text = item
        if text:
            texts.append(text)
    return QueuedInput("\n".join(texts), attachments, source_message_ids, question_replies)


def drain_queue_steer(q: queue.Queue[QueuedInput | str | None]) -> tuple[list[QueuedInput], bool]:
    """在工具结果闭合后提取插话，沿用普通队列的退出规则。"""
    return drain_queued_inputs(q)


def drain_queued_inputs(q: queue.Queue[QueuedInput | str | None]) -> tuple[list[QueuedInput], bool]:
    """取走已有输入，保留纯附件；遇到 stdin 退出命令或 EOF 时返回退出标记。"""
    inputs: list[QueuedInput] = []
    while True:
        try:
            item = q.get_nowait()
        except queue.Empty:
            return inputs, False
        if item is None or (isinstance(item, str) and item.strip() in ("/exit", "/quit")):
            return inputs, True
        if isinstance(item, str):
            item = QueuedInput(item.strip())
        if item.text.strip() or item.attachments:
            inputs.append(item)
