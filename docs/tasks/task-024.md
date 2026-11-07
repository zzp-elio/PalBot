---
id: task-024
title: 修复 TUI 历史会话结构化 Content 解析与完整内容恢复
status: done
depends_on: [task-023]
created: 2026-11-07
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **历史助手回复变成“...”被吞噬（痛感先行）**：
   用户截图中明确指出，重开 PalBot 终端后，之前的多条历史助手回复均退化为 `...`，无法查看实际回复内容：
   - 产生原因：OpenAI Responses API 持久化到 `~/.palbot/main.jsonl` 的助手消息 `content` 并非纯文本字符串，而是标准的结构化部件列表 `[{"type": "output_text", "text": "..."}]`；
   - 此前 `src/palbot/tui.py` 在 `on_mount` 自举加载历史时，生硬判断 `content if isinstance(content, str) else ""`，导致结构化列表被当成空字符串，`AssistantMessageCard` 降级显示为预设的占位符 `...`。
2. **历史推理与用户多部件内容缺失**：
   - 若用户输入或历史推理项包含结构化部件列表或 `summary` 字段，同样因类型假设单一而丢失；历史中的思考过程未能完整还原到独立思考卡片中。
3. **保持后端零污染铁律**：
   本修复仅限在 `src/palbot/tui.py` 的数据解包与呈现层，核心 Agent Loop、Wire 协议与工具执行零改动。

## 参考的 OSS 实现

1. **`pi` 与 `codex` (`/Users/zzp/zzp/oss-ref/`)**：
   - 消息对象的 `content` 在行业中普遍具备多态性（Polymorphic Content）：兼容 `str` 和 `list[dict]`（包含 `text`、`output_text`、`input_text` 等字段）；
   - 在加载与呈现层提供统一的 `extract_text_content` 提纯管道，将各种持久化结构平滑解包为可读文本。
2. **`palbot/stream.py` 内部规范**：
   - `TurnAssembler` 已有解析结构化输出部件的先例（遍历 `part.get("text")`），TUI 呈现层应当与之对齐。

## 如何做（技术实现）

```mermaid
flowchart LR
    JSONL["main.jsonl 历史持久化数据"] --> Raw["item.content / item.summary"]
    Raw --> Extractor["extract_text_content() 多态提取器"]
    Extractor -->|纯字符串或部件文本提取| Text["规范纯文本字符串"]
    Text --> User["UserMessageCard(text)"]
    Text --> Bot["AssistantMessageCard().mark_completed(text)"]
    Text --> Reason["ReasoningCard(text).mark_completed()"]
```

### 1. 增加多态文本提纯函数 `extract_text_content`
```python
def extract_text_content(content: Any) -> str:
    """从消息或推理中提取纯文本（支持纯字符串、部件列表与字典嵌套）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    if isinstance(content, dict):
        text = content.get("text")
        if isinstance(text, str):
            return text
    return ""
```

### 2. 改造 `PalBotApp.on_mount`
- **User 消息**：使用 `extract_text_content(content)`，若非空则挂载 `UserMessageCard` 并记录到历史栈；
- **Assistant 消息**：使用 `extract_text_content(content)`，若非空则挂载 `AssistantMessageCard` 并调用 `mark_completed(text)`；
- **Reasoning 思考**：检查 `item_type == "reasoning"`，从 `item.get("summary", [])` 提纯 `summary_text`，若非空则挂载 `ReasoningCard` 并调用 `mark_completed()`。

## 要创建或修改的文件

- **修改**：`src/palbot/tui.py`（增加 `extract_text_content` 辅助函数，升级 `on_mount` 自举逻辑）
- **修改测试**：`tests/test_tui.py`（增加结构化列表 content 与历史 reasoning 加载的单元测试）

## 验收标准

1. `tests/test_tui.py` 中测试历史助手回复包含 `[{"type": "output_text", "text": "我是回复内容"}]` 时，能完整渲染文字，绝不出现 `...`；
2. 历史中的推理思考项（`type == "reasoning"`）能正确还原为完成状态的 `ReasoningCard`；
3. 87+ 单元测试全量保持通过；
4. `uv run ruff check .` 与 `python3 scripts/check_tasks.py` 严格全绿；
5. 核心后端代码零修改。

## 不要做的事

- 严禁修改持久化文件写入格式（保持与 OpenAI 官方 Responses API 100% 兼容）。
- 不触碰任何网络请求或流装配逻辑。

## 备注

- 彻底根治“历史记录被吞噬为省略号”的缺陷：
  1. 在 `src/palbot/tui.py` 中引入多态内容提纯函数 `extract_text_content`，平滑兼容纯字符串、部件列表（`[{"type": "output_text", "text": "..."}]`）与字典嵌套；
  2. 升级 `PalBotApp.on_mount`，完整还原历史用户输入、历史助手回复与历史推理卡片（`type == "reasoning"`）；空内容不挂载空占位卡；
  3. 新增 `test_tui_app_mounts_structured_content_and_reasoning_history` 单元测试，全套 88 个测试全绿，Ruff 与任务一致性检查全通过。
