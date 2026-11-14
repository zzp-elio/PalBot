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

import hashlib
import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any

from openai import OpenAI
from rich.console import Group
from rich.markdown import Markdown
from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static
from textual.worker import Worker, WorkerState

from palbot.agent import RequestHistory, StreamIncompleteError, agent_loop
from palbot.config import available_dotenv_names, load_config, load_environment
from palbot.input import QueuedInput, drain_queue_steer, drain_queued_inputs, merge_queued_inputs
from palbot.jobs import ShellJobs, TaskInbox, TaskNotification
from palbot.logs import app_logging, setup_logging
from palbot.logs import event as log_event
from palbot.media import (
    DEFAULT_MEDIA_DIR,
    SUPPORTED_AUDIO_EXTS,
    SUPPORTED_MEDIA_EXTS,
    create_multimodal_message,
)
from palbot.output import clean_tool_results, prepare_tmp_dir
from palbot.session import append_items, load_history
from palbot.skills import prepare_skills
from palbot.stream import REFUSAL_PREFIX
from palbot.stt import Transcriber, prepare_transcriber
from palbot.turn_control import TurnControl, TurnInterrupted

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
    ApprovalRequest = None
    approval_session_description = None
    get_permission_mode = None
    is_sandbox_terminal_enabled = None
    set_approval_handler = None
    set_permission_mode = None
    set_sandbox_terminal = None
    set_workspace = None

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
                    dim = f" | {part['width']}x{part['height']}" if part.get("width") else ""
                    size = f" | {part['size_bytes'] // 1024}KB" if part.get("size_bytes") else ""
                    parts.append(f"[bold #f59e0b]🖼️ [图片: {fname}{dim}{size}][/bold #f59e0b]\n")
                elif p_type == "input_audio":
                    fname = part.get("file_name", "音频")
                    size = f" | {part['size_bytes'] // 1024}KB" if part.get("size_bytes") else ""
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
        if self.is_file_op:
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


class TaskFinished(Message):
    def __init__(self, notice: TaskNotification) -> None:
        super().__init__()
        self.notice = notice


class PalBotApp(App):
    """PalBot 现代双视口 TUI 应用主程序。"""

    CSS = TUI_CSS
    TITLE = "PalBot"
    SUB_TITLE = "你的常驻 AI 伙伴"
    BINDINGS = [
        Binding("ctrl+c", "interrupt_or_quit", "中断/退出", show=False),
        Binding("ctrl+q", "quit_app", "退出", show=False),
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
    ) -> None:
        super().__init__()
        self.client = client
        self.model = model
        self.history: list[dict[str, Any]] = history if history is not None else []
        self.session_path = session_path or Path("~/.palbot/main.jsonl").expanduser()
        self.cache_key = cache_key
        self.dotenv_data = dict(dotenv_data or {})
        self.sandbox_read_paths = sandbox_read_paths
        self.skill_warnings = skill_warnings or []
        self.transcriber = transcriber
        self.request_history = RequestHistory()

        self.input_queue: queue.Queue[QueuedInput | str | None] = queue.Queue()
        self._task_inbox = TaskInbox()
        self._jobs = ShellJobs(self._post_task_notification)
        self._turn_state = "idle"
        self._turn_control: TurnControl | None = None
        self._turn_worker: Worker | None = None
        self._exit_after_turn = False
        self._force_exit_scheduled = False
        self._current_assistant_card: AssistantMessageCard | None = None
        self._current_reasoning_card: ReasoningCard | None = None
        self._last_cached_tokens: int | None = None
        self._last_total_tokens: int | None = None
        self.pending_attachments: list[Path] = []
        self._handling_input_change: bool = False

        if set_approval_handler is not None:
            set_approval_handler(self._request_tool_approval)

    def on_unmount(self) -> None:
        self._jobs.close()
        if set_approval_handler is not None:
            set_approval_handler(None)

    @property
    def is_busy(self) -> bool:
        return self._turn_state != "idle"

    def _request_tool_approval(self, request: ApprovalRequest) -> ApprovalDecision:
        """跨线程安全审批请求。由 worker 线程同步调用，阻塞等待 UI 用户响应。"""
        event = threading.Event()
        result_holder: dict[str, str] = {"action": "reject"}
        control = self._turn_control
        modal = ApprovalModal(request)

        def on_dismiss(action: str | None) -> None:
            result_holder["action"] = action or "reject"
            event.set()

        def show_modal() -> None:
            if control is not None and control.cancelled:
                event.set()
            else:
                self.push_screen(modal, on_dismiss)

        def close_modal() -> None:
            if self.screen is modal:
                self.pop_screen()

        self.call_from_thread(show_modal)
        if control is None:
            event.wait()
        elif not control.wait(event):
            self.call_from_thread(close_modal)
            raise TurnInterrupted()

        action = result_holder["action"]
        if action == "once":
            return "once"
        if action == "session":
            return "session"
        return "reject"

    def _status_mode_tag(self) -> str:
        mode = get_permission_mode() if get_permission_mode is not None else "default"
        is_sb = bool(is_sandbox_terminal_enabled and is_sandbox_terminal_enabled())
        sb = "沙箱:开" if is_sb else "沙箱:关"
        return f"[{mode} · {sb}]"

    def _refresh_default_status(self) -> None:
        if self._turn_state == "stopping":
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
                    (f"{self.model} · 随时待命\n", "dim"),
                    Text.from_markup("[#38bdf8]█[bold black] ● ● [/bold black]█[/]   "),
                    (f"{self.session_path} · {len(self.history)} 条上下文", "dim"),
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
            yield Label(
                "[dim]● 就绪 | Enter 发送 · ↑/↓ 历史 · 随时插话 · Ctrl+C 中断[/dim]",
                id="status-bar",
            )

    async def on_mount(self) -> None:
        """应用挂载后自举加载已有历史记录，并聚焦底部输入框。"""
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        inp = self.query_one("#prompt-input", HistoryInput)

        names = available_dotenv_names(self.dotenv_data)
        if names:
            await scroll.mount(SystemNoticeCard(f"命令可使用的环境变量：{', '.join(names)}"))
        if self.skill_warnings:
            warnings = "\n".join(self.skill_warnings)
            await scroll.mount(SystemNoticeCard(f"技能告警：\n{warnings}"))

        for raw_entry in self.history:
            item = raw_entry.get("item", raw_entry) if isinstance(raw_entry, dict) else {}
            role = item.get("role")
            content = item.get("content")
            item_type = item.get("type")

            if item.get("input_source") == "task_notification":
                await scroll.mount(SystemNoticeCard(TaskNotification.from_history(item).text))
            elif role == "user":
                user_text = extract_text_content(content)
                if user_text:
                    await scroll.mount(UserMessageCard(user_text))
                    inp.record_history(user_text)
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
                await scroll.mount(ToolCallCard(name, args))
            elif item_type == "function_call_output":
                output = item.get("output", "")
                await scroll.mount(ToolCallCard("结果回传", "", output))

        scroll.scroll_end(animate=False)
        inp.focus()
        self._refresh_default_status()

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

    @on(Button.Pressed, ".attachment-pill")
    def handle_remove_attachment(self, event: Button.Pressed) -> None:
        """点击待发附件胶囊卡片上的 ✕ 移除附件。"""
        target_path = getattr(event.button, "attachment_path", None)
        if target_path and target_path in self.pending_attachments:
            self.pending_attachments.remove(target_path)
            self._refresh_attachment_tray()
            self.query_one("#prompt-input").focus()

    @on(Input.Submitted, "#prompt-input")
    async def handle_input_submitted(self, event: Input.Submitted) -> None:
        raw_text = event.value.strip()
        event.input.value = ""
        scroll = self.query_one("#chat-scroll", VerticalScroll)

        # 1. 纯路径直接回车：将文件放入待发附件托盘（双篮子之附件篮子）
        cand_path = raw_text.strip("'\" ")
        try:
            p = Path(cand_path).expanduser()
            if not p.is_file() and r"\ " in cand_path:
                p_cand = Path(cand_path.replace(r"\ ", " ")).expanduser()
                if p_cand.is_file():
                    p = p_cand
            if p.is_file() and p.suffix.lower() in SUPPORTED_MEDIA_EXTS:
                if p not in self.pending_attachments:
                    self.pending_attachments.append(p)
                self._refresh_attachment_tray()
                icon = "🎵" if p.suffix.lower() in SUPPORTED_AUDIO_EXTS else "🖼️"
                self._update_status_bar(
                    Text(
                        f"● 已暂存附件: {icon} {p.name}（请输入指令后按 Enter 发送）",
                        style="#38bdf8",
                    )
                )
                return
        except Exception:
            log_event(logger, "attachment.path_probe_failed", level=logging.DEBUG,
                      exc_info=True, stack_only=True)
            pass

        # 1.1 多文件同时拖拽（Finder 一次性拖入多个媒体文件）
        try:
            import shlex
            tokens = shlex.split(raw_text)
            if len(tokens) > 1:
                cand_paths: list[Path] = []
                for t in tokens:
                    tp = Path(t).expanduser()
                    if not tp.is_file() and r"\ " in t:
                        tp_cand = Path(t.replace(r"\ ", " ")).expanduser()
                        if tp_cand.is_file():
                            tp = tp_cand
                    if tp.is_file() and tp.suffix.lower() in SUPPORTED_MEDIA_EXTS:
                        cand_paths.append(tp)
                    else:
                        break
                if len(cand_paths) == len(tokens):
                    for cp in cand_paths:
                        if cp not in self.pending_attachments:
                            self.pending_attachments.append(cp)
                    self._refresh_attachment_tray()
                    n = len(cand_paths)
                    self._update_status_bar(
                        f"[#38bdf8]● 已暂存 {n} 个附件（输入指令后按 Enter 发送）[/#38bdf8]"
                    )
                    return
        except Exception:
            log_event(logger, "attachment.multi_path_probe_failed", level=logging.DEBUG,
                      exc_info=True, stack_only=True)
            pass

        # 2. /image 或 /attach 命令（无附加提问时仅作为附件暂存）
        if raw_text.startswith(("/image ", "/attach ", "/audio ")):
            parts = raw_text.split(maxsplit=2)
            if len(parts) == 2:
                raw_arg = parts[1].strip("'\" ")
                p = Path(raw_arg).expanduser()
                if not p.is_file() and r"\ " in raw_arg:
                    p_cand = Path(raw_arg.replace(r"\ ", " ")).expanduser()
                    if p_cand.is_file():
                        p = p_cand
                if p.is_file() and p.suffix.lower() in SUPPORTED_MEDIA_EXTS:
                    if p not in self.pending_attachments:
                        self.pending_attachments.append(p)
                    self._refresh_attachment_tray()
                    icon = "🎵" if p.suffix.lower() in SUPPORTED_AUDIO_EXTS else "🖼️"
                    self._update_status_bar(
                        Text(
                            f"● 已暂存: {icon} {p.name}（输入指令后按 Enter 发送）",
                            style="#38bdf8",
                        )
                    )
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
                self._exit_after_turn = True
                await scroll.mount(SystemNoticeCard("本回合结束后退出。"))
            else:
                self.exit()
            return

        # 权限模式查看与切换命令
        if text == "/mode":
            mode = get_permission_mode() if get_permission_mode is not None else "default"
            sb = (
                "开启 (ON)"
                if (is_sandbox_terminal_enabled and is_sandbox_terminal_enabled())
                else "关闭 (OFF)"
            )
            notice = (
                f"🛡️  [bold #38bdf8]权限与物理沙箱状态[/bold #38bdf8]\n"
                f"· 当前审批模式: [bold yellow]{mode}[/bold yellow] "
                f"(manual: 未授权操作需审批 | default: 敏感审批 | turbo: 全速放行)\n"
                f"· 终端内核沙箱: [bold green]{sb}[/bold green] "
                f"(macOS Seatbelt 物理隔离：仅当前工作区可写)\n\n"
                f"快捷命令:\n"
                f"· [bold]/turbo[/bold]    切换至全速模式\n"
                f"· [bold]/default[/bold]  切换至默认安全模式\n"
                f"· [bold]/manual[/bold]   切换至全量审批模式\n"
                f"· [bold]/sandbox[/bold]  开启/关闭终端物理沙箱"
            )
            await scroll.mount(SystemNoticeCard(notice, markup=True))
            scroll.scroll_end(animate=False)
            self._refresh_default_status()
            return

        if text.startswith("/mode "):
            target_mode = text.split(maxsplit=1)[1].strip().lower()
            if target_mode in ("manual", "default", "turbo"):
                if set_permission_mode is not None:
                    set_permission_mode(target_mode)
                desc = {
                    "turbo": "全速放行模式（所有命令自动执行，Safety Floor 保底）",
                    "default": "默认安全模式（只读命令放行，变更及未知命令需审批）",
                    "manual": "全量审批模式（本会话未授权的工具操作需人工审批）",
                }[target_mode]
                await scroll.mount(
                    SystemNoticeCard(
                        f"⚡ 已切换权限模式为 [bold yellow]{target_mode}[/bold yellow]：{desc}",
                        markup=True,
                    )
                )
            else:
                await scroll.mount(
                    SystemNoticeCard(
                        f"⚠️ 未知模式: {target_mode}，可选: manual | default | turbo"
                    )
                )
            scroll.scroll_end(animate=False)
            self._refresh_default_status()
            return

        if text == "/turbo":
            if set_permission_mode is not None:
                set_permission_mode("turbo")
            await scroll.mount(
                SystemNoticeCard(
                    "⚡ 已切换至 [bold yellow]Turbo[/bold yellow] 模式："
                    "所有命令自动放行（Safety Floor 绝对底线保底）。",
                    markup=True,
                )
            )
            scroll.scroll_end(animate=False)
            self._refresh_default_status()
            return

        if text == "/default":
            if set_permission_mode is not None:
                set_permission_mode("default")
            await scroll.mount(
                SystemNoticeCard(
                    "🛡️ 已切换至 [bold yellow]Default[/bold yellow] 模式："
                    "只读命令放行，变更与未知命令需人机审批。",
                    markup=True,
                )
            )
            scroll.scroll_end(animate=False)
            self._refresh_default_status()
            return

        if text == "/manual":
            if set_permission_mode is not None:
                set_permission_mode("manual")
            await scroll.mount(
                SystemNoticeCard(
                    "🔒 已切换至 [bold yellow]Manual[/bold yellow] 模式："
                    "本会话未授权的工具操作需人工审批。",
                    markup=True,
                )
            )
            scroll.scroll_end(animate=False)
            self._refresh_default_status()
            return

        # 终端物理沙箱控制命令
        if text == "/sandbox" or text.startswith("/sandbox "):
            parts = text.split(maxsplit=1)
            current_sb = (
                is_sandbox_terminal_enabled()
                if is_sandbox_terminal_enabled is not None
                else False
            )
            if len(parts) == 1:
                new_state = not current_sb
            else:
                arg = parts[1].strip().lower()
                new_state = arg in ("1", "true", "on", "yes", "enable", "open")

            if set_sandbox_terminal is not None:
                set_sandbox_terminal(new_state)

            if new_state:
                await scroll.mount(
                    SystemNoticeCard(
                        "📦 终端内核沙箱已 [bold green]开启 (ON)[/bold green]："
                        "激活 macOS Seatbelt 物理写隔离，除工作区外全盘禁止写入。",
                        markup=True,
                    )
                )
            else:
                await scroll.mount(
                    SystemNoticeCard(
                        "⚠️ 终端内核沙箱已 [bold red]关闭 (OFF)[/bold red]："
                        "子进程将直接使用当前用户常规权限运行。",
                        markup=True,
                    )
                )
            scroll.scroll_end(animate=False)
            self._refresh_default_status()
            return

        # 1. 若当前 Agent 处于忙碌状态：将输入送入插话队列，界面立即渲染插话反馈
        if self.is_busy:
            self._task_inbox.user_spoke()
            self.input_queue.put(QueuedInput(text, attachments))
            preview = " ".join([text, *(p.name for p in attachments)]).strip()
            await scroll.mount(InterjectionCard(preview))
            scroll.scroll_end(animate=True)
            if self._turn_state == "stopping":
                self._update_status_bar("[bold yellow]● 正在停止，消息已排队...[/bold yellow]")
            else:
                self._update_status_bar(
                    "[bold #c084fc]⚡ 已捕获插话，将在本轮操作收尾处交由模型消化...[/bold #c084fc]"
                )
            return

        # 2. 若当前处于空闲状态：开启新回合
        try:
            if attachments:
                user_item = create_multimodal_message(text, attachments=attachments)
            else:
                user_item = create_multimodal_message(text)
        except ValueError as e:
            # 明确的多模态输入错误（如 macOS 悬浮预览受限、剪贴板无图等）
            await scroll.mount(SystemNoticeCard(str(e)))
            scroll.scroll_end(animate=True)
            self._update_status_bar("[dim]● 输入有误 | 就绪[/dim]")
            return
        except Exception:
            log_event(logger, "input.attachment_dropped", level=logging.WARNING,
                      exc_info=True, stack_only=True, reason="assembly_error",
                      count=len(attachments))
            user_item = {"role": "user", "content": text}

        self._save_pending_notifications()
        self._task_inbox.user_spoke()
        self._turn_state = "running"
        self._turn_control = TurnControl()
        self._current_assistant_card = None
        self._current_reasoning_card = None
        self.history.append(user_item)
        append_items(self.session_path, [user_item])
        display_text = extract_text_content(user_item["content"])
        await scroll.mount(UserMessageCard(display_text))
        scroll.scroll_end(animate=True)

        self._refresh_default_status()
        self._turn_worker = self.run_agent_turn_worker(self._turn_control)

    @work(thread=True)
    def run_agent_turn_worker(self, control: TurnControl) -> None:
        """后台线程 Worker：安全驱动 Agent Loop 并将流式事件通过调度器推向 UI。"""
        if self.client is None:
            self.call_from_thread(
                self._mount_notice,
                "API 客户端未初始化，无法发起网络请求。",
            )
            return

        def save_callback(item: dict[str, Any]) -> None:
            append_items(self.session_path, [item])
            if item.get("type") == "function_call":
                self.call_from_thread(
                    self._mount_tool_call,
                    item.get("name", ""),
                    item.get("arguments", "{}"),
                )
            elif item.get("type") == "function_call_output":
                self.call_from_thread(
                    self._mount_tool_result,
                    item.get("output", ""),
                )

        def on_reasoning_delta(delta: str) -> None:
            self.call_from_thread(self._handle_reasoning_delta, delta)

        def on_reasoning_done() -> None:
            self.call_from_thread(self._handle_reasoning_done)

        def on_delta(delta: str) -> None:
            self.call_from_thread(self._handle_text_delta, delta)

        def on_text(text: str, phase: str | None) -> None:
            self.call_from_thread(self._handle_text_done, text, phase)

        def on_usage(cached: int, total: int) -> None:
            self.call_from_thread(self._handle_usage, cached, total)

        def drain_steer() -> list[QueuedInput]:
            msgs, _ = drain_queue_steer(self.input_queue)
            return msgs

        try:
            agent_loop(
                self.client,
                self.model,
                self.history,
                save_callback,
                on_text,
                on_delta,
                cache_key=self.cache_key,
                drain_steer=drain_steer,
                on_reasoning_delta=on_reasoning_delta,
                on_reasoning_done=on_reasoning_done,
                on_usage=on_usage,
                control=control,
                dotenv_data=self.dotenv_data,
                sandbox_read_paths=self.sandbox_read_paths,
                session_path=self.session_path,
                request_history=self.request_history,
                jobs=self._jobs,
                transcriber=self.transcriber,
                drain_notifications=self._task_inbox.drain,
            )
        except TurnInterrupted:
            self.call_from_thread(self._mount_notice, "已中断本回合。")
        except StreamIncompleteError as e:
            self.call_from_thread(self._mount_notice, str(e))
        except Exception as e:
            self.call_from_thread(self._mount_notice, f"请求异常：{type(e).__name__}: {e}")

    @on(Worker.StateChanged)
    def _handle_turn_worker_state(self, event: Worker.StateChanged) -> None:
        if event.worker is not self._turn_worker:
            return
        if event.state in (WorkerState.SUCCESS, WorkerState.ERROR):
            self._turn_worker = None
            self._turn_control = None
            self._turn_state = "idle"
            self._on_turn_completed()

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

    def _post_task_notification(self, notice: TaskNotification) -> None:
        self._task_inbox.put(notice)
        self.post_message(TaskFinished(notice))

    @on(TaskFinished)
    def _handle_task_finished(self, event: TaskFinished) -> None:
        self._mount_notice(event.notice.text)
        if not self.is_busy and not self._exit_after_turn:
            self._consume_pending_notifications()

    def _save_pending_notifications(self) -> bool:
        notices = self._task_inbox.drain()
        for notice in notices:
            item = notice.history_item()
            self.history.append(item)
            append_items(self.session_path, [item])
        return bool(notices)

    def _consume_pending_notifications(self) -> None:
        if (
            self._save_pending_notifications()
            and self.client is not None
            and self._task_inbox.allow_wake()
        ):
            self._turn_state = "running"
            self._turn_control = TurnControl()
            self._refresh_default_status()
            self._turn_worker = self.run_agent_turn_worker(self._turn_control)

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
        self.query_one("#status-bar", Label).update(text)

    def _on_turn_completed(self) -> None:
        if self._current_assistant_card is not None:
            self._current_assistant_card.mark_completed()
            self._current_assistant_card = None
        if self._current_reasoning_card is not None:
            self._current_reasoning_card.mark_completed()
            self._current_reasoning_card = None
        if self._exit_after_turn:
            self.exit()
            return
        # 检查队列中是否有尚未消化的遗留输入
        queued_inputs, _ = drain_queued_inputs(self.input_queue)
        if queued_inputs:
            combined = merge_queued_inputs(queued_inputs)
            scroll = self.query_one("#chat-scroll", VerticalScroll)
            try:
                user_item = create_multimodal_message(
                    combined.text, attachments=combined.attachments,
                )
            except ValueError as e:
                scroll.mount(SystemNoticeCard(str(e)))
                self._update_status_bar("[dim]● 排队指令有误 | 就绪[/dim]")
                self._consume_pending_notifications()
                return
            except Exception:
                log_event(logger, "input.attachment_dropped", level=logging.WARNING,
                          exc_info=True, stack_only=True, reason="queued_assembly_error")
                if not combined.text:
                    self._refresh_default_status()
                    self._consume_pending_notifications()
                    return
                user_item = {"role": "user", "content": combined.text}
            self._save_pending_notifications()
            self.history.append(user_item)
            append_items(self.session_path, [user_item])
            display_text = extract_text_content(user_item["content"])
            scroll.mount(UserMessageCard(display_text))
            self._turn_state = "running"
            self._turn_control = TurnControl()
            self._update_status_bar("[bold #38bdf8]● 正在执行排队的后续指令...[/bold #38bdf8]")
            self._turn_worker = self.run_agent_turn_worker(self._turn_control)
        else:
            self._consume_pending_notifications()
            if self.is_busy:
                return
            if self._last_total_tokens is not None and self._last_cached_tokens is not None:
                pct = (
                    f"{(self._last_cached_tokens / self._last_total_tokens * 100):.1f}%"
                    if self._last_total_tokens > 0
                    else "0.0%"
                )
                tag = self._status_mode_tag()
                status_text = (
                    f"[dim]● 就绪 | {tag} | "
                    f"缓存: {self._last_cached_tokens}/{self._last_total_tokens} tokens ({pct}) | "
                    f"Enter 发送 · ↑/↓ 历史 · Ctrl+C 中断[/dim]"
                )
                self._update_status_bar(status_text)
            else:
                self._refresh_default_status()

    def action_interrupt_or_quit(self) -> None:
        """Ctrl+C 处理器：忙碌时中断回合，空闲时提示或退出。"""
        if self._turn_state == "idle":
            self.exit()
        elif self._turn_state == "running":
            self._turn_state = "stopping"
            self._update_status_bar("[bold yellow]● 正在停止...[/bold yellow]")
            if self._turn_control is not None:
                self._turn_control.cancel()

    def action_quit_app(self) -> None:
        """Ctrl+Q 请求停止后退出，约三秒后强制退出。"""
        if not self.is_busy:
            self.exit()
            return
        self._exit_after_turn = True
        self.action_interrupt_or_quit()
        if not self._force_exit_scheduled:
            self._force_exit_scheduled = True
            self.set_timer(3, self._force_quit)

    def _force_quit(self) -> None:
        """先让界面恢复终端；阻塞线程未退出时再结束进程。"""
        self._jobs.close()
        self.exit()
        if self.is_busy:
            watchdog = threading.Timer(0.25, os._exit, args=(0,))
            watchdog.daemon = True
            watchdog.start()


def main() -> None:
    """TUI 主入口。"""
    dotenv_data = load_environment()
    config = load_config()
    clean_tool_results(config.workspace_dir)
    setup_logging(dotenv_data, level=config.log_level)
    prepare_tmp_dir(config.workspace_dir)
    skill_warnings = prepare_skills(config.builtin_skills)
    transcriber = prepare_transcriber(config, DEFAULT_MEDIA_DIR)
    if set_workspace is not None:
        set_workspace(config.workspace_dir)
    if set_permission_mode is not None:
        set_permission_mode(config.permission_mode)
    if set_sandbox_terminal is not None:
        set_sandbox_terminal(config.sandbox_terminal)
    client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    session_path = config.session_path
    cache_key = "palbot-" + hashlib.sha256(str(session_path).encode("utf-8")).hexdigest()[:12]
    history = load_history(session_path)

    app = PalBotApp(
        client=client,
        model=config.model,
        history=history,
        session_path=session_path,
        cache_key=cache_key,
        dotenv_data=dotenv_data,
        sandbox_read_paths=config.sandbox_read_paths,
        skill_warnings=skill_warnings,
        transcriber=transcriber,
    )
    with app._jobs, app_logging(logger, "tui", config, session_path, len(history)):
        app.run()


if __name__ == "__main__":
    main()
