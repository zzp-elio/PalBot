---
id: task-029
title: 多模态双篮子架构：UI 附件解耦、Codex 风格元数据包络与直发大模型
status: done
depends_on: [task-025, task-027, task-028]
created: 2026-11-09
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **单字符串通道导致中英文词法粘连翻车（痛感现场）**：
   用户在终端中拖入图片路径后紧接着输入中文（例如 `'/Users/zzp/Desktop/孟屯.png'，阅读一下`）。由于终端未在单引号和中文标点间插入空格，Python 标准库 `shlex.split` 遵从 POSIX Shell 规范，将单引号与中文合并为单个 Token：`'/Users/zzp/Desktop/孟屯.png，阅读一下'`。系统检测该文件不存在后静默降级为纯文本，大模型第一轮只拿到死文本，只能迂回调用 `read_file` 工具去磁盘重新读取，破坏了“拖入即看图”的预期体验。
2. **架构违背关注点分离（把汤和药倒在一个碗里）**：
   TUI 与 Agent 接口只设计了一个 `text: str` 独木桥通道，导致后端必须捏着鼻子用正则/切词在字符串中去“猜、切、夹”路径，脆弱易碎；
3. **缺乏图像元数据与上下文锚定（黑盒像素）**：
   OpenAI Responses API 原生的 `input_image` 只接收 Base64 字符串，没有“文件名”或“物理路径”字段。当用户传入多张图片并要求对比时，大模型在没有元数据的情况下无法将人类话里的“第一张图”与底层图像张量精确对齐。

## 参考的 OSS 实现

1. **`codex` (`/Users/zzp/zzp/oss-ref/codex`)**：
   - **双篮子状态管理**：[`codex-rs/tui/src/bottom_pane/chat_composer/attachment_state.rs`](file:///Users/zzp/zzp/oss-ref/codex/codex-rs/tui/src/bottom_pane/chat_composer/attachment_state.rs) 维护专用的 `AttachmentState`，将 `local_images: Vec<LocalImageAttachment>` 与输入文本物理隔离；
   - **多图有序排布**：[`codex-rs/tui/src/chatwidget/input_submission.rs`](file:///Users/zzp/zzp/oss-ref/codex/codex-rs/tui/src/chatwidget/input_submission.rs#L293-L305) 提交时永远优先追加全部 `local_images`，最后才追加用户的 `UserInput::Text`；
   - **XML 标签三明治包络**：[`codex-rs/protocol/src/models.rs`](file:///Users/zzp/zzp/oss-ref/codex/codex-rs/protocol/src/models.rs#L2040-L2056) 生成 `<image name=[Image #1] path="...">`、`input_image` 与 `</image>`，实现人类输入占位符、图像元数据与模型视觉特征的 1:1 绝对机械锚定。
2. **`nanobot` (`/Users/zzp/zzp/oss-ref/nanobot`)**：
   - [`nanobot/tui/src/composer/composer-draft.ts`](file:///Users/zzp/zzp/oss-ref/nanobot/tui/src/composer/composer-draft.ts#L32-L80) 的 `ComposerDraft` 明确规范：“让大段文本和图片负载完全远离可编辑的输入框表面”，提交时通过 `draft.expand()` 取文本、`draft.media()` 取图片列表。
3. **`opencode` (`/Users/zzp/zzp/oss-ref/opencode`)**：
   - [`packages/tui/src/component/prompt/index.tsx`](file:///Users/zzp/zzp/oss-ref/opencode/packages/tui/src/component/prompt/index.tsx#L1447-L1515) 在输入层拦截 paste/drop，就地分流为 `files` 附件数组与纯文本指令。

## 如何做（技术实现）

### 1. TUI 交互层：双篮子解耦与输入拦截 (`src/palbot/tui.py`)
- **状态物理隔离**：在 `PalBotApp` 中维护附件篮子 `self.pending_attachments: list[Path] = []`；
- **附件托盘（Attachment Tray）**：
  - 在输入区域上方挂载轻量级容器 `AttachmentTray`；
  - 动态渲染已暂存的附件胶囊卡片（例如 `[🖼️ 孟屯.png ✕]`），支持点击 `✕` 移除；
- **拖拽与输入即时分流**：
  - 监听输入变更（`on_input_changed`）：当识别到文本中包含被拖入或粘贴进来的本地多模态文件绝对/相对路径（`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.wav`, `.mp3` 等）时，立即从输入框内清除该路径文本，将解析后的 `Path` 追加至 `pending_attachments`，并刷新托盘显示；
  - 输入框聚焦保持纯文字输入状态，不受长路径污染；
- **回车提交打包**：
  - 调用 `agent.step(prompt_text, attachments=self.pending_attachments)`；
  - 提交后自动重置清空 `pending_attachments` 与托盘。

### 2. Agent 与多模态装配层：强类型入参 (`src/palbot/media.py`, `src/palbot/agent.py`)
- 升级 `agent.step(text: str, attachments: list[Path | str] | None = None)` 契约；
- 重构 `create_multimodal_message(text: str, attachments: list[Path | str] | None = None, ...)`：
  - 若传入了显式 `attachments` 列表：直接走强类型多模态分拣，将各文件存入 `MediaStore`（CAS 不变哈希），杜绝文本切分；
  - 若 `attachments` 为空（兼容纯 CLI/测试）：使用健壮的路径正则抽取器替代脆弱的 `shlex.split`，兼容带引号、中文标点粘连等场景。

### 3. Wire 传输协议序列化：Codex 风格标签包络 (`src/palbot/wire.py`)
- 对 `input_image` 块采用 Codex 规范在发往 Responses API 前组装为：
  1. `{"type": "input_text", "text": f'<image name="[Image #{i}]" path="{abs_path}">'}`
  2. `{"type": "input_image", "image_url": f"data:{mime};base64,{b64}", "detail": "auto"}`
  3. `{"type": "input_text", "text": "</image>"}`
- 对 `input_audio` 块组装为：
  1. `{"type": "input_text", "text": f'<audio name="[Audio #{i}]" path="{abs_path}">'}`
  2. `{"type": "input_audio", "data": b64, "format": "wav"}`
  3. `{"type": "input_text", "text": "</audio>"}`
- **顺序严格遵从注意力末尾偏置**：所有 `<image>` / `<audio>` 附件包络排在最前，用户的提问文本（`prompt_text`）排在最后，模型第 0 轮直读多模态。

## 要创建或修改的文件

- 修改：`src/palbot/media.py`（支持显式 `attachments` 列表传入、正则路径抽取健壮兜底）
- 修改：`src/palbot/agent.py`（`step` 原生支持 `attachments` 参数透传）
- 修改：`src/palbot/wire.py`（序列化阶段注入 Codex 风格 `<image>` / `<audio>` 标签包络）
- 修改：`src/palbot/tui.py`（增加 `AttachmentTray` 托盘组件、拖拽输入拦截与分流）
- 创建：`tests/test_multimodal_dual_basket.py`（覆盖双篮子组装、中文粘连解耦、Codex 标签包络与多图顺序验证）

## 验收标准

1. **中文粘连 100% 免疫**：
   - 拖入或输入 `'/path/test.png'，阅读一下` 时，图片进附件篮子，`"阅读一下"` 进文字篮子，绝不发生词法粘连翻车；
2. **直发模型零工具调用**：
   - 携带附件提交后，发给大模型的第 0 轮消息体内直接包含 Base64 `input_image`；大模型直接开口解答，不调用 `read_file` 工具；
3. **多图标签机械锚定**：
   - 传入多张图片时，在 Responses API 的 `content` 中按顺序生成 `<image name="[Image #1]" ...>`、`<image name="[Image #2]" ...>`，且排在用户文本前方；
4. **TUI 附件托盘交互友好**：
   - 拖入图片后，路径文本不残留在输入框；上方实时浮现 `[🖼️ filename.png ✕]`；
   - 点击 `✕` 可成功将图片移出待发附件列表；
5. **单测全面通过**：
   - `uv run pytest tests/test_multimodal_dual_basket.py` 覆盖单图、多图、音频与中英文混排测试，现有 115 个测试全绿无回退。

## 不要做的事

- 不在系统底层引入沉重的全局跨进程剪贴板常驻轮询器，保持轻量级事件驱动；
- 不修改 `security.py` 中的沙箱权限与工作区规则；
- 不提前引入视频（video）等当前未定型的重型多模态格式。

## 备注

- 状态为 `todo`，等待正在施工的 `task-028` 完成后，由用户审核批准再开工。
