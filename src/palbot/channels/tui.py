"""PalBot 现代终端双视口 TUI（基于 Textual）。

对齐 OpenAI Dots Felipe 与 Claude Code 的终端极客美学：
1. 品牌头部 Header：Felipe 蓝云贝雷帽伴侣搭配精炼的会话元数据（版本、模型名、会话文件路径）；
2. 独立滚动视口 (#chat-scroll)：卡片族群层次分明，左侧重音线（Accent Line）高效区分角色；
3. 多槽位并发卡片渲染：思考槽位与正文槽位（Rich Markdown）物理隔离，独立增量刷新；
4. 工具执行透明化：暗板岩灰工具卡片实时呈现参数与执行结果；
5. 随时插话与队列无缝衔接：干活期间回车发送，立即呈现 [已排队插话]，并在下一轮边界自动交由模型消化；
6. 底部固定 Composer：提示符 '❯ ' 与光标绝对稳定，内置方向键（↑ / ↓）输入历史回放栈。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import sys
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from openai import OpenAI
from rich.console import Group
from rich.markdown import Markdown
from rich.text import Text
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Button, Input, Label, Static

from palbot.config import available_dotenv_names, load_history_path
from palbot.context.session import read_history_readonly
from palbot.core.stream import REFUSAL_PREFIX
from palbot.core.turn_control import TurnControl
from palbot.logs import event as log_event
from palbot.logs import redact_log_text
from palbot.media.store import (
    SUPPORTED_AUDIO_EXTS,
    SUPPORTED_MEDIA_EXTS,
)
from palbot.media.stt import Transcriber
from palbot.runtime import APPROVAL_TIMEOUT, Runtime, TurnView, open_runtime
from palbot.tasks.jobs import TaskNotification
from palbot.tooling.tools import (
    MESSAGE_DELIVERED,
    SEND_USER_MESSAGE,
    ApprovalDecision,
    ApprovalRequest,
    approval_session_description,
    get_permission_mode,
    is_sandbox_terminal_enabled,
    redact_shell_output,
    wait_for_message_delivery,
)

logger = logging.getLogger(__name__)

TUI_CSS = """
Screen {
    layout: vertical;
    background: #18181b;
    color: #f4f4f5;
}

#header-bar {
    dock: top;
    height: 5;
    background: #18181b;
    border-bottom: solid #27272a;
    padding: 0 1;
    content-align: left middle;
}

#header-title {
    color: #f4f4f5;
    text-style: bold;
}

#header-meta {
    color: #71717a;
}

#chat-scroll {
    height: 1fr;
    overflow-y: scroll;
    padding: 1 2;
}

.chat-card {
    margin: 1 0;
    padding: 0 1;
}

.user-card {
    background: #27272a;
    border-left: thick #38bdf8;
    color: #f4f4f5;
    padding: 0 1;
}

.assistant-card {
    background: transparent;
    color: #f4f4f5;
    padding: 0 0;
}

.reasoning-card {
    background: #202023;
    border-left: thick #f59e0b;
    color: #d4d4d8;
    padding: 0 1;
}

.tool-card {
    background: #1c1f26;
    border-left: thick #60a5fa;
    color: #cbd5e1;
    padding: 0 1;
}

.interjection-card {
    background: #231c2b;
    border-left: thick #c084fc;
    color: #e9d5ff;
    padding: 0 1;
}

.system-notice-card {
    background: #27272a;
    border-left: thick #f97316;
    color: #fdba74;
    padding: 0 1;
}

.cache-card {
    margin: 0 0 1 0;
    padding: 0 1;
    color: #6ee7b7;
}

#composer-container {
    dock: bottom;
    height: auto;
    background: #18181b;
    border-top: solid #27272a;
    padding: 0 1;
}

#composer-input-row {
    height: 3;
    align: left middle;
}

#prompt-symbol {
    color: #38bdf8;
    text-style: bold;
    width: 2;
    height: 3;
    content-align: center middle;
}

#prompt-input {
    width: 1fr;
    border: none;
    background: #27272a;
    color: #fafafa;
    margin: 0 0;
}

#prompt-input:focus {
    border: none;
    background: #27272a;
}

#dictation-button {
    width: 10;
    min-width: 10;
    margin-left: 1;
}

#status-bar {
    height: 1;
    color: #71717a;
    padding: 0 1;
}

#attachment-tray {
    height: auto;
    max-height: 3;
    padding: 0 1;
    margin-bottom: 0;
    align: left middle;
    display: none;
}

.attachment-pill {
    height: 1;
    min-width: 6;
    margin-right: 1;
    margin-top: 0;
    margin-bottom: 0;
    background: #1e293b;
    color: #38bdf8;
    border: none;
    padding: 0 1;
}

.attachment-pill:hover {
    background: #334155;
    color: #f87171;
}

ApprovalModal {
    align: center middle;
    background: rgba(0, 0, 0, 0.7);
}

#approval-dialog {
    width: 76;
    height: auto;
    background: #1f2024;
    border: solid #eab308;
    padding: 1 2;
}

#approval-title {
    color: #facc15;
    text-style: bold;
    margin-bottom: 1;
}

#approval-subtitle {
    color: #a1a1aa;
    margin-bottom: 1;
}

#approval-cmd-box {
    background: #121214;
    border: solid #3f3f46;
    color: #38bdf8;
    padding: 1;
    margin-bottom: 1;
    max-height: 8;
    overflow-y: scroll;
}

#approval-save-info {
    color: #facc15;
    max-height: 8;
    overflow-y: scroll;
    margin-bottom: 1;
}

#approval-actions-row {
    height: 3;
    align: center middle;
}

#approval-actions-row Button {
    margin: 0 1;
}
"""


def extract_text_content(content: Any) -> str:
    """从消息或推理中提取纯文本与多模态徽章（兼容纯字符串、部件列表与字典嵌套）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                p_type = part.get("type")
                if p_type == "input_image":
                    fname = part.get("file_name", "图片")
                    width, height = part.get("width"), part.get("height")
                    dim = f" | {width}x{height}" if width and height else ""
                    size_bytes = part.get("size_bytes")
                    size = f" | {size_bytes // 1024}KB" if type(size_bytes) is int else ""
                    parts.append(f"[bold #f59e0b]🖼️ [图片: {fname}{dim}{size}][/bold #f59e0b]\n")
                elif p_type == "input_audio":
                    fname = part.get("file_name", "音频")
                    size_bytes = part.get("size_bytes")
                    size = f" | {size_bytes // 1024}KB" if type(size_bytes) is int else ""
                    parts.append(f"[bold #10b981]🎵 [音频: {fname}{size}][/bold #10b981]\n")
                elif p_type == "refusal":
                    refusal = part.get("refusal")
                    if isinstance(refusal, str) and refusal:
                        parts.append(f"{REFUSAL_PREFIX}{refusal}")
                else:
                    text = part.get("text")
                    if isinstance(text, str):
                        parts.append(text)
        return "".join(parts).strip()
    if isinstance(content, dict):
        if content.get("type") == "refusal" and isinstance(content.get("refusal"), str):
            refusal = content["refusal"]
            return f"{REFUSAL_PREFIX}{refusal}" if refusal else ""
        text = content.get("text")
        if isinstance(text, str):
            return text
    return ""


def _existing_media_path(token: str) -> Path | None:
    # 先试原字面路径，避免误改文件名本身含有的反斜线。
    candidates = (token, token.replace(r"\ ", " ")) if r"\ " in token else (token,)
    for candidate in candidates:
        try:
            if candidate.startswith("file://"):
                url = urlsplit(candidate)
                if url.netloc not in ("", "localhost") or url.query or url.fragment:
                    continue
                candidate = unquote(url.path)
                if not candidate.startswith("/"):
                    continue
            path = Path(candidate).expanduser()
            if path.suffix.lower() in SUPPORTED_MEDIA_EXTS and path.is_file():
                return path
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def _media_paths(text: str) -> list[Path]:
    text = text.strip()
    # 含多行正文的粘贴应交给 Input 处理，不能只消费首行的路径。
    if not text or "\n" in text or "\r" in text:
        return []
    if path := _existing_media_path(text.strip("'\" ")):
        return [path]
    try:
        tokens = shlex.split(text)
    except ValueError:
        return []

    paths = []
    for token in tokens:
        path = _existing_media_path(token)
        if path is None:
            return []
        paths.append(path)
    return paths


class HistoryInput(Input):
    """支持上下方向键（↑ / ↓）回溯历史输入的增强终端输入框。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.history: list[str] = []
        self._cursor: int = -1
        self._draft: str = ""

    def record_history(self, text: str) -> None:
        """记录一条提交的用户输入。"""
        stripped = text.strip()
        if stripped and (not self.history or self.history[-1] != stripped):
            self.history.append(stripped)
        self._cursor = -1
        self._draft = ""

    def _on_paste(self, event: events.Paste) -> None:
        app = self.app
        if isinstance(app, PalBotApp) and (paths := _media_paths(event.text)):
            app._stage_attachments(paths)
            # Textual 还会遍历父类处理器，须阻止 Input 默认插入。
            event.prevent_default()
            event.stop()

    def on_key(self, event: events.Key) -> None:
        """处理 Up/Down 历史回放导航。"""
        if not self.history:
            return

        if event.key == "up":
            if self._cursor == -1:
                self._draft = self.value
                self._cursor = len(self.history) - 1
            elif self._cursor > 0:
                self._cursor -= 1
            self.value = self.history[self._cursor]
            self.cursor_position = len(self.value)
            event.prevent_default()
            event.stop()
        elif event.key == "down":
            if self._cursor == -1:
                return
            if self._cursor < len(self.history) - 1:
                self._cursor += 1
                self.value = self.history[self._cursor]
            else:
                self._cursor = -1
                self.value = self._draft
            self.cursor_position = len(self.value)
            event.prevent_default()
            event.stop()


class UserMessageCard(Static):
    """用户输入消息卡片。"""

    def __init__(self, content: str) -> None:
        header = Text.from_markup("[bold #38bdf8]❯ 你[/bold #38bdf8]\n")
        body = Text(content)
        super().__init__(Text.assemble(header, body), classes="chat-card user-card")


PALBOT_BADGE = (
    "[bold #38bdf8]☁️ [/bold #38bdf8]"
    "[bold black on #f4f4f5] PalBot [/bold black on #f4f4f5]"
)


class AssistantMessageCard(Static):
    """助手正文卡片：流式期间增量刷新，收口时 Markdown 美化。"""

    def __init__(self, initial_text: str = "") -> None:
        self.text_buffer = initial_text
        self._completed = False
        self._last_paint_time: float = 0.0
        super().__init__("", classes="chat-card assistant-card")
        self._render_view()

    def _render_view(self) -> None:
        header = Text.from_markup(f"{PALBOT_BADGE}\n")
        if self._completed:
            if self.text_buffer.strip():
                try:
                    self.update(Group(header, Markdown(self.text_buffer)))
                except Exception:
                    log_event(logger, "render.markdown_fallback", level=logging.DEBUG,
                              exc_info=True, stack_only=True)
                    body = Text(self.text_buffer)
                    self.update(Text.assemble(header, body))
            else:
                self.update(Text.assemble(header, Text("...")))
        else:
            body = Text(self.text_buffer if self.text_buffer else "...")
            self.update(Text.assemble(header, body))

    def append_delta(self, delta: str) -> None:
        self.text_buffer += delta
        now = time.monotonic()
        # 首个 token、较长文本块或时间间隔达到 30ms（约 30 FPS）时刷新重绘
        if len(delta) > 5 or (now - self._last_paint_time >= 0.03):
            self._last_paint_time = now
            self._render_view()

    def mark_completed(self, final_text: str | None = None) -> None:
        if final_text is not None:
            self.text_buffer = final_text
        self._completed = True
        self._render_view()


class ReasoningCard(Static):
    """思考槽位卡片：实时展示模型推理思考过程，与正文完全物理隔离。"""

    def __init__(self, initial_text: str = "") -> None:
        self.text_buffer = initial_text
        self._completed = False
        self._expanded = True  # 默认不折叠，保持完整思考过程可见
        self._last_paint_time: float = 0.0
        super().__init__("", classes="chat-card reasoning-card")
        self._render_view()

    def _render_view(self) -> None:
        if not self._completed:
            tag = Text.from_markup("[bold #fbbf24]⚡ 正在推理思考...[/bold #fbbf24]\n")
            body = Text(
                self.text_buffer if self.text_buffer else "正在分析推演中...",
                style="dim",
            )
            self.update(Text.assemble(tag, body))
        else:
            char_count = len(self.text_buffer)
            expand_hint = "▼ 点击收起思考" if self._expanded else "▶ 点击展开思考"
            tag_markup = (
                f"[dim #fbbf24]⚡ 推理思考完成 ({char_count} 字 · {expand_hint})[/dim #fbbf24]"
            )
            if self._expanded:
                tag = Text.from_markup(f"{tag_markup}\n")
                body = Text(self.text_buffer, style="dim")
                self.update(Text.assemble(tag, body))
            else:
                self.update(Text.from_markup(tag_markup))

    def on_click(self) -> None:
        """点击切换思考过程展开/折叠。"""
        if self._completed:
            self._expanded = not self._expanded
            self._render_view()

    def append_delta(self, delta: str) -> None:
        self.text_buffer += delta
        now = time.monotonic()
        if len(delta) > 5 or (now - self._last_paint_time >= 0.03):
            self._last_paint_time = now
            self._render_view()

    def mark_completed(self) -> None:
        self._completed = True
        self._render_view()


class ToolCallCard(Static):
    """工具调用与执行反馈卡片。"""

    def __init__(self, tool_name: str, arguments: str, result: str | None = None) -> None:
        super().__init__(
            self._format(tool_name, arguments, result),
            classes="chat-card tool-card",
        )

    def _format(self, name: str, args: str, res: Any | None) -> Text:
        body = Text.assemble((f"🛠️ 工具 · {name}", "bold #93c5fd"))
        if args and args != "{}":
            body.append(f"\n↳ 参数: {args}", style="dim #94a3b8")
        if res is not None:
            if isinstance(res, (list, dict)):
                res_text = extract_text_content(res)
            else:
                res_text = str(res)
            preview = res_text[:200] + ("..." if len(res_text) > 200 else "")
            body.append(f"\n↳ 结果: {preview}", style="dim #86efac")
        return body


class InterjectionCard(Static):
    """插话排队反馈卡片。"""

    def __init__(self, content: str) -> None:
        super().__init__(
            Text.assemble(("↳ [已排队插话]", "bold #c084fc"), " ", content),
            classes="chat-card interjection-card",
        )


class SystemNoticeCard(Static):
    """系统提示或警告卡片。markup=True 仅用于代码内固定提示。"""

    def __init__(self, notice: str, *, markup: bool = False) -> None:
        content = (
            Text(f"! {notice}", style="bold orange3")
            if not markup else f"[bold orange3]! {notice}[/bold orange3]"
        )
        super().__init__(content, classes="chat-card system-notice-card")


class CacheStatsCard(Static):
    """提示词缓存命中与用量展示卡片。"""

    def __init__(self, cached: int, total: int) -> None:
        pct = f"{(cached / total * 100):.1f}%" if total > 0 else "0.0%"
        super().__init__(
            Text(f"⚡ [提示词缓存] 命中 {cached}/{total} tokens ({pct})", style="dim #6ee7b7"),
            classes="chat-card cache-card",
        )


class ApprovalModal(ModalScreen[str]):
    """交互式权限审批弹窗。"""

    BINDINGS = [
        Binding("y", "allow_once", "允许本次", show=True),
        Binding("a", "remember_session", "本会话允许", show=False),
        Binding("n", "deny", "拒绝", show=True),
        Binding("escape", "deny", "取消", show=False),
        Binding("ctrl+c", "interrupt_turn", "中断", show=False),
    ]

    def __init__(self, request: ApprovalRequest) -> None:
        super().__init__()
        self.request = request
        self.command = request.display
        self.is_file_op = request.tool != "run_shell"

    def compose(self) -> ComposeResult:
        if self.request.tool == "browser_action":
            title = "浏览器操作审批"
            subtitle = "请在 Chrome 核对标签组、页面和操作。"
        elif self.is_file_op:
            title = "⚠️  文件操作审批"
            subtitle = "PalBot 正在申请以下文件操作，请核对："
        else:
            title = "⚠️  工具执行安全审批申请"
            subtitle = "PalBot 请求在终端执行以下命令，请核对："
        with Vertical(id="approval-dialog"):
            yield Label(title, id="approval-title")
            yield Static(subtitle, id="approval-subtitle")
            yield Static(Text(self.command), id="approval-cmd-box")
            yield Static(
                Text(approval_session_description(self.request)), id="approval-save-info",
            )
            with Horizontal(id="approval-actions-row"):
                yield Button(Text("允许本次 [y]"), variant="success", id="btn-allow-once")
                if self.request.tool != "browser_action":
                    yield Button(Text("本会话允许 [a]"), variant="primary", id="btn-remember")
                yield Button(Text("拒绝执行 [n]"), variant="error", id="btn-deny")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-allow-once":
            self.action_allow_once()
        elif event.button.id == "btn-remember":
            self.action_remember_session()
        else:
            self.action_deny()

    def action_allow_once(self) -> None:
        self.dismiss("once")

    def action_remember_session(self) -> None:
        self.dismiss("session")

    def action_deny(self) -> None:
        self.dismiss("reject")

    def action_interrupt_turn(self) -> None:
        self.app.action_interrupt_or_quit()


def _user_message_text(arguments: object) -> str:
    if not isinstance(arguments, str):
        return ""
    try:
        args = json.loads(arguments)
    except ValueError:
        return ""
    text = args.get("text") if isinstance(args, dict) else None
    return text if isinstance(text, str) and text.strip() else ""


def _completed_message(text: str) -> AssistantMessageCard:
    card = AssistantMessageCard()
    card.mark_completed(text)
    return card


async def _mount_history_cards(
    scroll: VerticalScroll, history: Sequence[dict], *,
    on_user_text: Callable[[str], None] | None = None,
    redact_delivery: Callable[[str], str] = redact_log_text,
) -> None:
    """以相同的消息和工具卡片重现已落盘历史。"""
    message_calls: dict[str, object] = {}
    shown_messages: set[str] = set()
    for raw_entry in history:
        item = raw_entry.get("item", raw_entry) if isinstance(raw_entry, dict) else {}
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        item_type = item.get("type")

        if item.get("input_source") == "task_notification":
            await scroll.mount(SystemNoticeCard(TaskNotification.from_history(item).text))
        elif role == "user":
            user_text = extract_text_content(content)
            if user_text:
                await scroll.mount(UserMessageCard(user_text))
                if on_user_text is not None:
                    on_user_text(user_text)
        elif role == "assistant":
            bot_text = extract_text_content(content)
            if bot_text.strip():
                card = AssistantMessageCard()
                await scroll.mount(card)
                card.mark_completed(bot_text)
        elif item_type == "reasoning":
            summary = item.get("summary", [])
            reasoning_text = extract_text_content(summary)
            if reasoning_text:
                rcard = ReasoningCard(reasoning_text)
                await scroll.mount(rcard)
                rcard.mark_completed()
        elif item_type == "function_call":
            name = item.get("name", "unknown")
            args = item.get("arguments", "{}")
            if name == SEND_USER_MESSAGE:
                call_id = item.get("call_id")
                if isinstance(call_id, str):
                    message_calls[call_id] = args
                continue
            await scroll.mount(ToolCallCard(name, args))
        elif item_type == "function_call_output":
            output = item.get("output", "")
            call_id = item.get("call_id")
            if isinstance(call_id, str) and call_id in message_calls:
                if (
                    call_id not in shown_messages and isinstance(output, str)
                    and output.startswith(MESSAGE_DELIVERED)
                    and (text := _user_message_text(message_calls[call_id]))
                ):
                    shown_messages.add(call_id)
                    await scroll.mount(_completed_message(redact_delivery(text)))
                continue
            await scroll.mount(ToolCallCard("结果回传", "", output))


class TurnUpdate(Message):
    """将本入口的展示回调排进 Textual 消息队列。"""

    def __init__(self, callback: Callable, args: tuple) -> None:
        super().__init__()
        self.callback = callback
        self.args = args


_RECORDING_LIMIT_SECONDS = 180
_RECORDING_CLOSE_TIMEOUT = 3


class _MicrophoneError(Exception):
    """可以直接显示给用户的麦克风错误。"""


@dataclass
class _Dictation:
    draft: str
    cursor: int
    session_path: Path
    phase: str = "starting"
    cancelled: bool = False
    stop: threading.Event = field(default_factory=threading.Event)
    ready: threading.Event = field(default_factory=threading.Event)
    audio: Future[tuple[bytes, int]] = field(default_factory=Future)
    poll_timer: Timer | None = None
    limit_timer: Timer | None = None
    deadline: float = 0
    transcription: Future[tuple[str | None, str]] | None = None


def _record_microphone(recording: _Dictation) -> tuple[bytes, int]:
    try:
        import sounddevice
    except (ImportError, OSError) as exc:
        hint = "；Linux 可安装 libportaudio2" if sys.platform.startswith("linux") else ""
        raise _MicrophoneError(f"无法加载 PortAudio{hint}") from exc

    try:
        device = sounddevice.query_devices(kind="input")
    except (ValueError, sounddevice.PortAudioError) as exc:
        raise _MicrophoneError("找不到麦克风，请连接或启用默认输入设备") from exc

    rate = round(device["default_samplerate"])
    pcm = bytearray()
    limit = rate * _RECORDING_LIMIT_SECONDS * 2

    def capture(data: Any, _frames: int, _time: Any, _status: Any) -> None:
        if not recording.stop.is_set():
            pcm.extend(bytes(data)[:limit - len(pcm)])

    if recording.stop.is_set():
        return b"", rate
    try:
        stream = sounddevice.RawInputStream(
            samplerate=rate, channels=1, dtype="int16", callback=capture,
        )
        try:
            if not recording.stop.is_set():
                stream.start()
                recording.ready.set()
                if not recording.stop.wait(_RECORDING_LIMIT_SECONDS):
                    recording.stop.set()
        finally:
            # 即使 CoreAudio 卡在 close，守护线程也不会拦住 UI 或进程退出。
            stream.close(ignore_errors=False)
    except (OSError, sounddevice.PortAudioError) as exc:
        hint = (
            "；请在系统设置 → 隐私与安全性 → 麦克风中允许当前终端"
            if sys.platform == "darwin" else "；请检查默认输入设备和麦克风权限"
        )
        raise _MicrophoneError(f"麦克风打开或关闭失败{hint}") from exc
    return bytes(pcm), rate


def _capture_dictation(recording: _Dictation) -> None:
    try:
        recording.audio.set_result(_record_microphone(recording))
    except Exception as exc:
        recording.audio.set_exception(exc)


class PalBotApp(App):
    """PalBot 现代双视口 TUI 应用主程序。"""

    CSS = TUI_CSS
    TITLE = "PalBot"
    SUB_TITLE = "你的常驻 AI 伙伴"
    BINDINGS = [
        Binding("ctrl+c", "interrupt_or_quit", "中断/退出", show=False),
        Binding("ctrl+q", "quit_app", "退出", show=False),
        Binding("escape", "cancel_dictation", "取消听写", show=False),
    ]

    def __init__(
        self,
        client: OpenAI | None = None,
        model: str = "fake-model",
        history: list[dict[str, Any]] | None = None,
        session_path: Path | None = None,
        cache_key: str = "palbot-default",
        dotenv_data: dict[str, str | None] | None = None,
        sandbox_read_paths: tuple[str, ...] = (),
        skill_warnings: list[str] | None = None,
        transcriber: Transcriber | None = None,
        *,
        runtime: Runtime | None = None,
        telegram_notice: str | None = None,
        start_telegram: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.runtime = runtime or Runtime(
            client, model, session_path or Path.home() / ".palbot" / "main.jsonl",
            history if history is not None else [],
            cache_key=cache_key, dotenv_data=dotenv_data, sandbox_read_paths=sandbox_read_paths,
            skill_warnings=skill_warnings, transcriber=transcriber,
        )
        self._owns_runtime = runtime is None
        self.telegram_notice = telegram_notice
        self.start_telegram = start_telegram
        self._dictation: _Dictation | None = None
        self._microphone_error: str | None = None
        self._force_exit_scheduled = False
        self._current_assistant_card: AssistantMessageCard | None = None
        self._message_calls: set[str] = set()
        self._current_reasoning_card: ReasoningCard | None = None
        self._last_cached_tokens: int | None = None
        self._last_total_tokens: int | None = None
        self.pending_attachments: list[Path] = []
        self._handling_input_change: bool = False
        self.turn_view = TurnView(
            user_item=self._post_turn_update(self._mount_user_item),
            item=self._post_turn_update(self._mount_turn_item),
            started=self._post_turn_update(self._refresh_default_status),
            finished=self._post_turn_update(self._on_turn_completed),
            notice=self._post_turn_update(self._mount_notice),
            notification=self._post_turn_update(self._show_task_notification),
            text=self._post_turn_update(self._handle_text_done),
            delta=self._post_turn_update(self._handle_text_delta),
            reasoning_delta=self._post_turn_update(self._handle_reasoning_delta),
            reasoning_done=self._post_turn_update(self._handle_reasoning_done),
            usage=self._post_turn_update(self._handle_usage),
            approval=self._request_tool_approval,
            deliver_message=self._deliver_user_message,
        )

    def _post_turn_update(self, callback: Callable) -> Callable:
        def post(*args: object) -> None:
            self.post_message(TurnUpdate(callback, args))
        return post

    @on(TurnUpdate)
    def _apply_turn_update(self, update: TurnUpdate) -> None:
        # 回合线程可能在 Textual 已拆掉主界面后才交回完成事件。
        if self.query("#status-bar"):
            update.callback(*update.args)

    def on_unmount(self) -> None:
        self._discard_dictation()
        self.runtime.stop()
        if self._owns_runtime:
            self.runtime.close()

    @property
    def is_busy(self) -> bool:
        return self.runtime.busy

    def _request_tool_approval(
        self, request: ApprovalRequest, control: TurnControl,
    ) -> ApprovalDecision:
        """由回合线程等待 TUI 审批，界面关闭或超时时拒绝。"""
        done = threading.Event()
        abandoned = threading.Event()
        choice: ApprovalDecision = "reject"
        modal = ApprovalModal(request)

        def on_dismiss(action: ApprovalDecision | None) -> None:
            nonlocal choice
            choice = action or "reject"
            done.set()

        def show_modal() -> None:
            if not abandoned.is_set() and not control.cancelled:
                self.push_screen(modal, on_dismiss)

        def close_modal() -> None:
            if self.screen is modal:
                self.pop_screen()

        # 消息入队后即可等待，避免界面退出时卡在同步 UI 调用。
        if not self.post_message(TurnUpdate(show_modal, ())):
            return "reject"
        try:
            deadline = time.monotonic() + APPROVAL_TIMEOUT
            while not control.cancelled and time.monotonic() < deadline:
                if done.wait(0.1):
                    return choice
            control.raise_if_cancelled()
            return "reject"
        finally:
            abandoned.set()
            if not done.is_set():
                self.post_message(TurnUpdate(close_modal, ()))

    def _status_mode_tag(self) -> str:
        mode = get_permission_mode()
        is_sb = is_sandbox_terminal_enabled()
        sb = "沙箱:开" if is_sb else "沙箱:关"
        return f"[{mode} · {sb}]"

    def _refresh_default_status(self) -> None:
        if self.runtime.stopping:
            self._update_status_bar("[bold yellow]● 正在停止...[/bold yellow]")
            return
        if self.is_busy:
            self._update_status_bar("[bold #38bdf8]● 正在思考并执行任务...[/bold #38bdf8]")
            return
        tag = self._status_mode_tag()
        status_line = (
            f"[dim]● 就绪 | {tag} | "
            f"/mode /sandbox · Enter 发送 · ↑/↓ 历史 · Ctrl+C 中断[/dim]"
        )
        self._update_status_bar(status_line)

    def compose(self) -> ComposeResult:
        # 1. 顶部 Header 状态条（OpenAI Dots Felipe 蓝云贝雷帽吉祥物）
        with Vertical(id="header-bar"):
            yield Label(
                Text.assemble(
                    Text.from_markup(
                        "[#71717a] ▄[#a1a1aa]●[/]   [/][#38bdf8]▄▄[/]  "
                        "[bold white]PalBot[/bold white] [bold #38bdf8]v0.1.0[/bold #38bdf8] · "
                        "你的常驻 AI 伙伴\n"
                        "[#52525b]◢███[/][#38bdf8]███▄[/]  "
                    ),
                    (f"{self.runtime.model} · 随时待命\n", "dim"),
                    Text.from_markup("[#38bdf8]█[bold black] ● ● [/bold black]█[/]   "),
                    (
                        f"{self.runtime.session_path} · {len(self.runtime.snapshot())} 条上下文",
                        "dim",
                    ),
                ),
                id="header-title",
            )
            yield Label(
                "[#38bdf8]▀█████▀[/]   [bold black on #f4f4f5] PalBot [/bold black on #f4f4f5]",
                id="header-meta",
            )

        # 2. 中间独立消息滚动视口
        yield VerticalScroll(id="chat-scroll")

        # 3. 底部常驻 Docked Composer 与状态栏
        with Vertical(id="composer-container"):
            yield Horizontal(id="attachment-tray")
            with Horizontal(id="composer-input-row"):
                yield Label("❯", id="prompt-symbol")
                yield HistoryInput(
                    placeholder="输入指令，按 Enter 提交（随时支持插话，↑/↓ 历史回溯）...",
                    id="prompt-input",
                )
                reason = self._dictation_unavailable()
                button = Button("录音", id="dictation-button", disabled=reason is not None)
                button.can_focus = False
                button.active_effect_duration = 0
                button.tooltip = reason or "开始语音听写"
                yield button
            yield Label(
                "[dim]● 就绪 | Enter 发送 · ↑/↓ 历史 · 随时插话 · Ctrl+C 中断[/dim]",
                id="status-bar",
            )

    async def on_mount(self) -> None:
        """应用挂载后加载主会话，并聚焦输入框。"""
        await self._render_history(self.runtime.snapshot(), restore_input=True)
        if self.telegram_notice:
            self._mount_notice(self.telegram_notice)
        self.query_one("#prompt-input", HistoryInput).focus()
        self._refresh_default_status()
        self.runtime.start(self.turn_view)
        if self.start_telegram is not None:
            self.start_telegram()

    async def _render_history(self, history: list[dict], *, restore_input: bool = False) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        inp = self.query_one("#prompt-input", HistoryInput)
        names = available_dotenv_names(self.runtime.dotenv_data)
        if names:
            await scroll.mount(SystemNoticeCard(f"命令可使用的环境变量：{', '.join(names)}"))
        if self.runtime.skill_warnings:
            warnings = "\n".join(self.runtime.skill_warnings)
            await scroll.mount(SystemNoticeCard(f"技能告警：\n{warnings}"))

        await _mount_history_cards(
            scroll, history, on_user_text=inp.record_history if restore_input else None,
            redact_delivery=lambda text: redact_shell_output(text, self.runtime.dotenv_data),
        )

        scroll.scroll_end(animate=False)

    def _dictation_unavailable(self) -> str | None:
        if self._microphone_error:
            return self._microphone_error
        transcriber = self.runtime.transcriber
        reason = transcriber.unavailable_reason() if transcriber else "provider_none"
        return {
            "provider_none": "本地语音转写已关闭",
            "model_missing": "本地语音模型未安装，请重启 PalBot 下载",
        }.get(reason)

    @on(Button.Pressed, "#dictation-button")
    def handle_dictation_button(self) -> None:
        """切换麦克风录音，草稿留在输入框里。"""
        if self._dictation:
            if self._dictation.phase == "recording":
                self._stop_dictation()
            return
        if reason := self._dictation_unavailable():
            self._update_status_bar(Text(reason))
            return
        inp = self.query_one("#prompt-input", HistoryInput)
        recording = _Dictation(inp.value, inp.cursor_position, self.runtime.session_path)
        self._dictation = recording
        inp.disabled = True
        self._show_dictation_phase("starting", "录音", disabled=True)
        recording.poll_timer = self.set_interval(0.05, self._poll_dictation)
        threading.Thread(target=_capture_dictation, args=(recording,), daemon=True).start()

    def _show_dictation_phase(self, phase: str, label: str, *, disabled: bool) -> None:
        assert self._dictation is not None
        self._dictation.phase = phase
        button = self.query_one("#dictation-button", Button)
        button.label = label
        button.disabled = disabled
        button.tooltip = "点此停止录音，或按 Esc 取消" if phase == "recording" else None
        self._refresh_default_status()

    def _stop_dictation(self) -> None:
        if (recording := self._dictation) is None or recording.phase not in (
            "starting", "recording",
        ):
            return
        recording.stop.set()
        recording.deadline = time.monotonic() + _RECORDING_CLOSE_TIMEOUT
        self._show_dictation_phase("stopping", "停止", disabled=True)

    def action_cancel_dictation(self) -> None:
        """Esc 丢弃当前录音，或放弃尚未返回的听写结果。"""
        if (recording := self._dictation) is None:
            return
        recording.cancelled = True
        if recording.phase == "transcribing":
            self._finish_dictation("已取消听写")
        else:
            self._stop_dictation()
            self._refresh_default_status()

    def _poll_dictation(self) -> None:
        if (recording := self._dictation) is None:
            return
        if recording.phase == "transcribing":
            self._poll_transcription(recording)
            return
        if recording.audio.done():
            self._finish_capture(recording)
        elif recording.phase == "starting" and recording.ready.is_set():
            self._show_dictation_phase("recording", "停止", disabled=False)
            recording.limit_timer = self.set_timer(_RECORDING_LIMIT_SECONDS, self._stop_dictation)
        elif recording.phase == "stopping" and time.monotonic() >= recording.deadline:
            self._microphone_error = "关闭麦克风超时，请重启 PalBot 后再试"
            self._finish_dictation(self._microphone_error)

    def _finish_capture(self, recording: _Dictation) -> None:
        if recording.cancelled:
            self._finish_dictation("已取消听写")
            return
        try:
            pcm, rate = recording.audio.result()
        except Exception as exc:
            log_event(logger, "dictation.capture_failed", level=logging.WARNING,
                      exc_info=True, stack_only=True)
            self._microphone_error = (
                str(exc) if isinstance(exc, _MicrophoneError) else "录音失败，请检查麦克风"
            )
            self._finish_dictation(self._microphone_error)
            return
        if not pcm:
            self._finish_dictation("没有录到声音")
            return
        assert self.runtime.transcriber is not None
        try:
            recording.transcription = self.runtime.transcriber.submit_dictation(pcm, rate)
        except RuntimeError:
            self._finish_dictation("无法启动听写转写")
            return
        recording.deadline = time.monotonic() + self.runtime.transcriber.timeout_s
        self._show_dictation_phase("transcribing", "转写中", disabled=True)

    def _poll_transcription(self, recording: _Dictation) -> None:
        future = recording.transcription
        assert future is not None
        if time.monotonic() >= recording.deadline:
            self._finish_dictation("听写转写超时，已恢复草稿")
        elif future.done():
            try:
                text, reason = future.result()
            except Exception:
                log_event(logger, "dictation.transcribe_failed", level=logging.WARNING,
                          exc_info=True, stack_only=True)
                text, reason = None, "error"
            if text:
                self._finish_dictation("听写完成，按 Enter 发送", text)
            elif text is not None:
                self._finish_dictation("未识别到语音")
            else:
                message = {
                    "provider_none": "本地语音转写已关闭",
                    "model_missing": "本地语音模型未安装",
                    "decode_failed": "录音解码失败",
                }.get(reason, "听写转写失败")
                self._finish_dictation(message)

    def _discard_dictation(self) -> None:
        if (recording := self._dictation) is None:
            return
        self._dictation = None
        recording.stop.set()
        for timer in (recording.poll_timer, recording.limit_timer):
            if timer is not None:
                timer.stop()
        if recording.transcription is not None:
            # 排队的任务可以丢弃，已启动的任务自行释放 WAV。
            recording.transcription.cancel()

    def _finish_dictation(self, message: str, text: str = "") -> None:
        recording = self._dictation
        assert recording is not None
        self._discard_dictation()
        button = self.query_one("#dictation-button", Button)
        reason = self._dictation_unavailable()
        button.label = "录音"
        button.disabled = reason is not None
        button.tooltip = reason or "开始语音听写"
        inp = self.query_one("#prompt-input", HistoryInput)
        inp.disabled = False
        inp.focus()
        if self.runtime.session_path == recording.session_path and inp.value == recording.draft:
            # Focus 默认选中全文，等它处理完再恢复光标并插入。
            inp.call_after_refresh(self._insert_dictation, inp, recording, text)
        self._update_status_bar(Text(f"● {message}"))

    def _insert_dictation(self, inp: HistoryInput, recording: _Dictation, text: str) -> None:
        if (
            self._dictation is None and not self._exit
            and self.runtime.session_path == recording.session_path and inp.value == recording.draft
        ):
            inp.cursor_position = recording.cursor
            if text:
                inp.insert_text_at_cursor(text)

    def _refresh_attachment_tray(self) -> None:
        """刷新多模态待发附件托盘显示。"""
        try:
            tray = self.query_one("#attachment-tray", Horizontal)
        except Exception:
            log_event(logger, "attachment.tray_unavailable", level=logging.DEBUG,
                      exc_info=True, stack_only=True)
            return
        tray.remove_children()
        if not self.pending_attachments:
            tray.styles.display = "none"
            return
        tray.styles.display = "block"
        for p in self.pending_attachments:
            ext = p.suffix.lower()
            icon = "🎵" if ext in SUPPORTED_AUDIO_EXTS else "🖼️"
            btn = Button(
                Text(f"{icon} {p.name} ✕"),
                classes="attachment-pill",
            )
            btn.can_focus = False
            btn.attachment_path = p
            tray.mount(btn)

    def _stage_attachments(self, paths: list[Path]) -> None:
        for path in paths:
            if path not in self.pending_attachments:
                self.pending_attachments.append(path)
        self._refresh_attachment_tray()
        self._refresh_attachment_status()

    def _refresh_attachment_status(self) -> None:
        if not self.pending_attachments:
            self._refresh_default_status()
            return
        path = self.pending_attachments[-1]
        icon = "🎵" if path.suffix.lower() in SUPPORTED_AUDIO_EXTS else "🖼️"
        count = len(self.pending_attachments)
        detail = f"{icon} {path.name}"
        if count > 1:
            detail = f"{count} 个附件 · {detail}"
        self._update_status_bar(
            Text(f"● 已暂存附件: {detail}（输入指令后按 Enter 发送）", style="#38bdf8")
        )

    @on(Button.Pressed, ".attachment-pill")
    def handle_remove_attachment(self, event: Button.Pressed) -> None:
        """点击待发附件胶囊卡片上的 ✕ 移除附件。"""
        target_path = getattr(event.button, "attachment_path", None)
        if target_path and target_path in self.pending_attachments:
            self.pending_attachments.remove(target_path)
            self._refresh_attachment_tray()
            self._refresh_attachment_status()
            self.query_one("#prompt-input").focus()

    @on(Input.Submitted, "#prompt-input")
    async def handle_input_submitted(self, event: Input.Submitted) -> None:
        if self._dictation is not None:
            return
        raw_text = event.value.strip()
        event.input.value = ""
        scroll = self.query_one("#chat-scroll", VerticalScroll)

        # 终端逐字注入路径或用户手动输入时，仍可按 Enter 暂存。
        if paths := _media_paths(raw_text):
            self._stage_attachments(paths)
            return
        if raw_text.startswith(("/image ", "/attach ", "/audio ")):
            _, argument = raw_text.split(maxsplit=1)
            if path := _existing_media_path(argument.strip("'\" ")):
                self._stage_attachments([path])
                return

        attachments = list(self.pending_attachments)
        self.pending_attachments.clear()
        self._refresh_attachment_tray()

        if not raw_text and not attachments:
            return

        text = raw_text
        inp = self.query_one("#prompt-input", HistoryInput)
        if text:
            inp.record_history(text)

        # 退出命令快速响应
        if text in ("/exit", "/quit"):
            if self.is_busy:
                self.runtime.finish_then(self._post_turn_update(self.exit))
                await scroll.mount(SystemNoticeCard("本回合结束后退出。"))
            else:
                self.exit()
            return

        if text == "/refresh":
            self.runtime.mark_spoke(self.turn_view)
            if self.is_busy:
                self._mount_notice("请在本回合结束后刷新。")
                return
            history = self.runtime.snapshot()
            await scroll.remove_children()
            await self._render_history(history)
            self._refresh_default_status()
            return

        if text and (notice := self.runtime.command(text, self.turn_view)) is not None:
            self._mount_notice(notice)
            self._refresh_default_status()
            return

        queued = self.runtime.submit(text, self.turn_view, attachments)
        if queued:
            preview = " ".join([text, *(p.name for p in attachments)]).strip()
            await scroll.mount(InterjectionCard(preview))
            scroll.scroll_end(animate=True)
            if self.runtime.stopping:
                self._update_status_bar("[bold yellow]● 正在停止，消息已排队...[/bold yellow]")
            else:
                self._update_status_bar(
                    "[bold #c084fc]⚡ 已捕获插话，将在本轮操作收尾处交由模型消化...[/bold #c084fc]"
                )
        else:
            self._refresh_default_status()

    def _mount_user_item(self, item: dict) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.mount(UserMessageCard(extract_text_content(item["content"])))
        scroll.scroll_end(animate=True)

    def _mount_turn_item(self, item: dict) -> None:
        if item.get("type") == "function_call":
            if item.get("name") == SEND_USER_MESSAGE:
                self._message_calls.add(item.get("call_id", ""))
                return
            self._mount_tool_call(item.get("name", ""), item.get("arguments", "{}"))
        elif item.get("type") == "function_call_output":
            call_id = item.get("call_id", "")
            if call_id in self._message_calls:
                self._message_calls.discard(call_id)
                return
            self._mount_tool_result(item.get("output", ""))

    def _completed_user_message(self, text: str) -> AssistantMessageCard:
        return _completed_message(redact_shell_output(text, self.runtime.dotenv_data))

    def _deliver_user_message(self, text: str, control: TurnControl | None) -> bool:
        confirmation: Future[bool] = Future()

        async def mount() -> None:
            if confirmation.cancelled() or (control is not None and control.cancelled):
                confirmation.cancel()
                return
            try:
                if self._current_assistant_card is not None:
                    self._current_assistant_card.mark_completed()
                    self._current_assistant_card = None
                card = self._completed_user_message(text)
                await self.query_one("#chat-scroll", VerticalScroll).mount(card)
                self._stick_to_bottom()
            except Exception as exc:
                if confirmation.set_running_or_notify_cancel():
                    confirmation.set_exception(exc)
                return
            if confirmation.set_running_or_notify_cancel():
                confirmation.set_result(True)
            else:
                await card.remove()

        if not self.post_message(events.Callback(mount)):
            return False
        return wait_for_message_delivery(confirmation, control)

    # --- UI 线程更新调度器 ---

    def _stick_to_bottom(self) -> None:
        """智能视口跟随：仅当滚动条在视口底部附近时自动滚到底部，尊重用户向上翻看历史的自由。"""
        try:
            scroll = self.query_one("#chat-scroll", VerticalScroll)
            if scroll.scroll_y >= max(0, scroll.max_scroll_y - 3):
                scroll.scroll_end(animate=False)
        except Exception:
            log_event(logger, "render.scroll_unavailable", level=logging.DEBUG,
                      exc_info=True, stack_only=True)
            pass

    def _handle_reasoning_delta(self, delta: str) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        if self._current_reasoning_card is None:
            self._current_reasoning_card = ReasoningCard(delta)
            scroll.mount(self._current_reasoning_card)
        else:
            self._current_reasoning_card.append_delta(delta)
        self._stick_to_bottom()

    def _handle_reasoning_done(self) -> None:
        if self._current_reasoning_card is not None:
            self._current_reasoning_card.mark_completed()
            self._current_reasoning_card = None
        self._stick_to_bottom()

    def _handle_text_delta(self, delta: str) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        if self._current_assistant_card is None:
            self._current_assistant_card = AssistantMessageCard(delta)
            scroll.mount(self._current_assistant_card)
        else:
            self._current_assistant_card.append_delta(delta)
        self._stick_to_bottom()

    def _handle_text_done(self, text: str, phase: str | None) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        if self._current_assistant_card is None:
            self._current_assistant_card = AssistantMessageCard(text)
            scroll.mount(self._current_assistant_card)
        self._current_assistant_card.mark_completed(text)
        self._current_assistant_card = None
        self._stick_to_bottom()

    def _mount_tool_call(self, name: str, args: str) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.mount(ToolCallCard(name, args))
        self._stick_to_bottom()

    def _mount_tool_result(self, result: str) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.mount(ToolCallCard("执行结果", "", result))
        self._stick_to_bottom()

    def _mount_notice(self, notice: str) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.mount(SystemNoticeCard(notice))
        self._stick_to_bottom()

    def _show_task_notification(self, notice: TaskNotification) -> None:
        self._mount_notice(notice.text)

    def _handle_usage(self, cached: int, total: int) -> None:
        self._last_cached_tokens = cached
        self._last_total_tokens = total
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.mount(CacheStatsCard(cached, total))
        self._stick_to_bottom()
        if self.is_busy:
            return
        pct = f"{(cached / total * 100):.1f}%" if total > 0 else "0.0%"
        tag = self._status_mode_tag()
        status_line = (
            f"[dim]● 就绪 | {tag} | 缓存: {cached}/{total} tokens ({pct}) | "
            f"Enter 发送 · ↑/↓ 历史 · Ctrl+C 中断[/dim]"
        )
        self._update_status_bar(status_line)

    def _update_status_bar(self, text: str | Text) -> None:
        if recording := self._dictation:
            voice_status = {
                "starting": "正在打开麦克风 · Esc 取消",
                "recording": "正在录音 · 最长 3 分钟 · Esc 取消",
                "stopping": "已取消听写，正在释放麦克风" if recording.cancelled else "正在停止录音",
                "transcribing": "正在转写 · Esc 取消",
            }[recording.phase]
            if isinstance(text, str):
                text = f"● {voice_status} | {text}"
            else:
                text = Text.assemble(f"● {voice_status} | ", text)
        self.query_one("#status-bar", Label).update(text)

    def _on_turn_completed(self) -> None:
        if self._current_assistant_card is not None:
            self._current_assistant_card.mark_completed()
            self._current_assistant_card = None
        if self._current_reasoning_card is not None:
            self._current_reasoning_card.mark_completed()
            self._current_reasoning_card = None
        if self.is_busy or self._last_total_tokens is None or self._last_cached_tokens is None:
            self._refresh_default_status()
        else:
            pct = (
                self._last_cached_tokens / self._last_total_tokens * 100
                if self._last_total_tokens > 0 else 0.0
            )
            self._update_status_bar(
                f"[dim]● 就绪 | {self._status_mode_tag()} | "
                f"缓存: {self._last_cached_tokens}/{self._last_total_tokens} tokens ({pct:.1f}%) | "
                "Enter 发送 · ↑/↓ 历史 · Ctrl+C 中断[/dim]"
            )

    def action_interrupt_or_quit(self) -> None:
        """Ctrl+C 忙碌时中断本回合，空闲时退出。"""
        if not self.is_busy:
            self.exit()
        elif self.runtime.cancel():
            self._refresh_default_status()

    def action_quit_app(self) -> None:
        """Ctrl+Q 请求停止后退出，约三秒后强制退出。"""
        if self._dictation is not None:
            self._finish_dictation("已取消听写")
        if not self.is_busy:
            self.exit()
            return
        self.runtime.finish_then(self._post_turn_update(self.exit))
        self.action_interrupt_or_quit()
        if not self._force_exit_scheduled:
            self._force_exit_scheduled = True
            self.set_timer(3, self._force_quit)

    def _force_quit(self) -> None:
        """先让界面恢复终端；阻塞线程未退出时再结束进程。"""
        self.runtime.jobs.close()
        self.exit()
        if self.is_busy:
            watchdog = threading.Timer(0.25, os._exit, args=(0,))
            watchdog.daemon = True
            watchdog.start()


class HistoryViewerApp(App):
    """独立只读窗口，生命周期仅属于本地界面。"""

    CSS = TUI_CSS + """
    #history-controls { height: 3; align: left middle; }
    #history-readonly { width: 1fr; }
    #history-status { height: auto; padding: 0 1; color: #a1a1aa; }
    """
    TITLE = "PalBot · 只读历史"
    BINDINGS = [
        Binding("ctrl+r", "refresh_history", "刷新", show=False),
        Binding("ctrl+c", "quit", "退出", show=False),
        Binding("ctrl+q", "quit", "退出", show=False),
    ]

    def __init__(self, session_path: Path) -> None:
        super().__init__()
        self.session_path = session_path
        self._shown: tuple[dict, ...] | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="header-bar"):
            yield Label(Text(self.TITLE), id="header-title")
            yield Label(Text(str(self.session_path)), id="header-meta")
        yield VerticalScroll(id="chat-scroll")
        with Vertical(id="composer-container"):
            with Horizontal(id="history-controls"):
                yield Label("只读，不能发送指令 · Ctrl+R 刷新 · Ctrl+Q 退出", id="history-readonly")
                yield Button("刷新", id="history-refresh")
            yield Static(id="history-status", markup=False)

    async def on_mount(self) -> None:
        await self.action_refresh_history()
        self.query_one("#chat-scroll", VerticalScroll).focus()

    @on(Button.Pressed, "#history-refresh")
    async def refresh_button(self) -> None:
        await self.action_refresh_history()

    async def action_refresh_history(self) -> None:
        result = await asyncio.to_thread(read_history_readonly, self.session_path)
        status = self.query_one("#history-status", Static)
        if result.error:
            previous = " · 仍显示上次读取的历史" if self._shown else ""
            status.update(Text(result.error + previous))
            return
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        if result.items != self._shown:
            reading_offset = scroll.scroll_y
            follow = self._shown is None or reading_offset >= scroll.max_scroll_y - 2
            await scroll.remove_children()
            await _mount_history_cards(scroll, result.items)
            self._shown = result.items
            if follow:
                scroll.scroll_end(animate=False)
            else:
                scroll.scroll_to(y=reading_offset, animate=False)

        notes = [f"已读取 {len(result.items)} 条历史" if result.items else "没有历史"]
        if result.bad_lines:
            notes.append(f"跳过 {result.bad_lines} 条损坏记录")
        if result.partial_tail:
            notes.append("末行尚未写完整，稍后刷新")
        status.update(Text(" · ".join(notes)))


def run_history_viewer(session_path: Path | None = None) -> None:
    """读取所选会话并运行只读 TUI。"""
    path = session_path if session_path is not None else load_history_path()
    HistoryViewerApp(path).run()


def main() -> None:
    """在一个 Runtime 内运行 TUI 和已配置的 Telegram 长轮询。"""
    from palbot.channels.telegram import open_telegram

    with open_runtime("tui") as runtime:
        def report(notice: str) -> None:
            app.turn_view.notice(notice)

        with open_telegram(runtime, report) as (telegram, notice):
            app = PalBotApp(
                runtime=runtime, telegram_notice=notice,
                start_telegram=telegram.start if telegram is not None else None,
            )
            app.run()


if __name__ == "__main__":
    main()
