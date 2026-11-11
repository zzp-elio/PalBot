---
id: task-026
title: TUI 交互式审批弹窗接入、/mode 动态权限与 /sandbox 沙箱开关
status: done
depends_on: [task-015, task-020]
created: 2026-11-09
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **审批卡片前端接入缺失（痛感现场）**：
   在 task-015 中，底层 `security.py` 和 `tools.py` 已经实现了三档权限模式（manual / default / turbo）与 `ask` 拦截逻辑。但在 `src/palbot/tui.py` 中尚未注册 `approval_handler`。当模型在 default 模式下尝试执行非只读命令（如截图中的 `bash -lc '...'` 获取截屏尺寸）时，由于前端没有注册弹窗审批处理函数，直接被兜底抛出 `权限拦截：操作需要用户审批，当前处于未授权状态`，用户在界面上根本看不到任何提示框或授权选项。
2. **缺乏运行时动态切模与沙箱开关机制**：
   - 目前权限模式与沙箱开关仅能在启动前通过 `.env` 或环境变量（`PALBOT_PERMISSION_MODE`, `PALBOT_SANDBOX_TERMINAL`）设定；
   - 用户在对话中如果希望临时切入 `turbo`（全速放行），或者开启/关闭操作系统级沙箱（`/sandbox on/off`），无法在 TUI 中一键切换，必须重启程序；
   - 物理沙箱作为独立于审批模式的系统级防线（如用户所期望的 `Turbo + 沙箱` 组合：既不频繁弹窗打扰，又有操作系统内核守住文件写权限），应当作为一等公民在 TUI 中支持直观查看与快捷控制。

## 参考的 OSS 实现

1. **`opencode` (`packages/tui/src/routes/session/permission.tsx`)**：
   - 当遇到需要审批的操作时，在 TUI 挂载独立的 `PermissionPrompt` 卡片；
   - 提供快捷按键：`[y] Once`, `[a] Always for session`, `[n] Reject`。
2. **`Claude Code` / `Codex` 沙箱独立开关设计**：
   - 权限模式（决定是否弹窗问人）与终端物理沙箱（决定操作系统内核写权限范围）正交解耦，用户可以在全速运行（Allow all / Turbo）的同时独立保持 `Sandboxing for terminal: ON`。
3. **`Textual` 原生 `ModalScreen` 机制**：
   - 利用 Textual 的 `app.push_screen(ModalScreen)` 实现遮罩层居中弹窗；
   - 利用 `threading.Event` 跨线程唤醒：后台 worker 线程在等待用户按键时阻塞，用户按键后 `event.set()`，worker 线程立即恢复执行并返回审批结果。

## 如何做（技术实现）

### 1. 实现 TUI 交互式审批弹窗组件（`ApprovalModal`）
- 继承 Textual 的 `ModalScreen`，使用半透明遮罩背景与卡片边框；
- 卡片内容：
  - 显示提示标题：`⚠️ 工具执行审批申请`；
  - 高亮显示待执行的完整 Shell 命令；
  - 提示快捷操作说明：
    - 按 `[y]`：允许本次执行（Allow Once）；
    - 按 `[a]`：本会话记住此类命令模式（Always Remember for this session）；
    - 按 `[n]` 或 `[Esc]`：拒绝执行（Deny）。
- 按键处理后通过 `self.dismiss(result)` 关闭弹窗。

### 2. 线程安全的审批桥接器（`TuiApprovalBridge`）
- 在 `PalBotApp` 初始化时，注册 `set_approval_handler(self._request_tool_approval)`；
- `_request_tool_approval(command: str) -> bool`：
  - 由后台 worker 线程调用；
  - 创建 `threading.Event()` 和结果字典 `decision = {"approved": False}`；
  - 调用 `self.call_from_thread(self.push_screen, ApprovalModal(...))` 打开弹窗；
  - `event.wait()` 挂起 worker 线程，等待用户在主 UI 线程按下选择；
  - 若用户选择 `[a]`，调用 `get_approval_memory().remember(pattern)` 记录会话白名单；
  - 返回 `approved` 布尔值，由 `run_shell` 继续执行或返回权限拒绝。

### 3. TUI `/mode` 权限切换与 `/sandbox` 沙箱控制
- 在 `handle_input_submitted` 中拦截以下斜杠命令：
  - **权限模式切换**：
    - `/mode`：查看当前权限模式与沙箱状态；
    - `/mode <manual|default|turbo>`：切换到指定模式；
    - `/turbo`：快速切换至 turbo 模式；
    - `/default`：快速切换至 default 模式；
    - `/manual`：快速切换至 manual 模式；
  - **终端沙箱控制**：
    - `/sandbox`：切换沙箱状态（开 -> 关，关 -> 开）；
    - `/sandbox on` / `/sandbox off`：显式开启或关闭 macOS 原生 Seatbelt 沙箱；
- 每次切换后调用 `set_permission_mode(...)` 或 `set_sandbox_terminal(...)`，并在聊天流中挂载一条清晰的系统提示卡片，反馈生效状态。

## 要创建或修改的文件

- **修改**：`src/palbot/tui.py`（增加 `ApprovalModal` 弹窗、注册审批处理回调、增加 `/mode` 及 `/sandbox` 系列斜杠命令解析）
- **新增测试**：`tests/test_tui_approval.py`（验证审批回调触发、`threading.Event` 跨线程同步、`/mode` 切换与 `/sandbox` 开关控制）

## 验收标准

1. **运行时弹窗交互**：在 default 模式下触发非只读命令（如 `bash -lc ...` 或 `pytest`）时，TUI 正确弹出居中卡片，不再直接报错“当前处于未授权状态”。
2. **按键响应与执行流转**：
   - 按 `[y]`：命令正常放行并执行；
   - 按 `[n]`：命令被拦截，返回 `权限拒绝：用户拒绝了该命令的执行`；
   - 按 `[a]`：命令放行，且后续同类命令不再弹窗。
3. **斜杠命令热切换**：
   - 输入 `/mode turbo` 或 `/turbo`，TUI 立即切换模式，之后运行非只读命令不再弹窗；
   - 输入 `/sandbox on` 或 `/sandbox off`，TUI 立即切换终端物理沙箱状态并给出系统反馈。
4. **测试与规范验证**：全量测试全绿，`python3 scripts/check_tasks.py` 检查通过。

## 不要做的事

- 不要阻塞 Textual 主 UI 线程（必须使用 `threading.Event` 跨线程同步，UI 线程保持响应）。
- 不破坏现有的输入历史和插话捕获逻辑。

## 备注

- 将“沙箱”与“审批模式”同时以直观斜杠命令呈现，彻底打通人机交互审核与内核防护闭环。
- 旧版同类命令记忆与返回布尔值的审批回调已先后由 task-036 / 决定 010、task-038 / 决定 011 替代。
