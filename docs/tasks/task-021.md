---
id: task-021
title: TUI 提示词缓存命中显示与轻量用量感知
status: done
depends_on: [task-020]
created: 2026-11-06
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **缓存命中数据缺失（轻量补齐感知）**：
   在 CLI 模式中，每次流式结束都会在控制台打印 `[缓存] 命中 x/y tokens`，让用户清晰感知中转站路由命中率与上下文节省情况。
   而在刚构建的 TUI 中，由于后台 Worker 的 stdout 被截断，目前缺少用量数据的直观呈现。
2. **极简主义与聚焦核心能力**：
   用户明确指示：“现在这个已经不错了，我觉得现在能用就行，不需要太复杂，我们要把重心放在核心能力上”。
   因此本任务不搭庞大的计费图表，仅以最直白的一行回调与状态栏轻量标签补齐缓存命中数据。

## 开源产品给予的经验与设计启示

1. **`opencode` (`/Users/zzp/zzp/oss-ref/opencode/packages/tui/src/component/usage.tsx`)**：
   - 核心启示：在状态栏边缘以紧凑文本（如 `tokens / cached`）静默展示，不打扰核心对话，需要时一眼可见。
2. **`nanobot` (`/Users/zzp/zzp/oss-ref/nanobot/nanobot/cli/stream.py`)**：
   - 核心启示：在流收口时通过轻量事件或回调（如 `on_usage(cached, total)`）将用量通知给 UI 层。

## 如何做（技术实现）

### 1. `agent_loop` 增加轻量 `on_usage` 回调通道（`src/palbot/agent.py`）
- 在 `agent_loop` 签名中增加可选参数：`on_usage: Callable[[int, int], None] | None = None`；
- 在接收完流式事件后：
  ```python
  if on_usage is not None:
      on_usage(assembler.usage_cached_tokens, assembler.usage_input_tokens)
  else:
      print(f"  [缓存] 命中 {assembler.usage_cached_tokens}/{assembler.usage_input_tokens} tokens")
  ```

### 2. TUI 轻量呈现缓存数据（`src/palbot/tui.py`）
- 在 `run_agent_turn_worker` 中将 `on_usage` 传入 `agent_loop`；
- 收到用量数据时：
  - 更新底部状态栏：`[dim]● 就绪 | 缓存命中: {cached}/{total} tokens | Ctrl+C: 中断 | Ctrl+Q: 退出[/dim]`；
  - 在视口中挂载轻量单行 `[dim cyan]  [缓存] 命中 {cached}/{total} tokens[/dim cyan]`。

## 要创建或修改的文件

- **修改**：`src/palbot/agent.py`（增加 `on_usage` 回调通道）
- **修改**：`src/palbot/tui.py`（状态栏与视口显示缓存命中信息）
- **修改测试**：`tests/test_agent.py`（增加 `on_usage` 回调单测）
- **修改测试**：`tests/test_tui.py`（验证用量回调与状态栏更新）

## 验收标准

1. `agent_loop` 传入 `on_usage` 时能正确接收 `(cached_tokens, input_tokens)`；未传时平滑打印；
2. TUI 中收到用量时，底部状态栏与视口均正确展示缓存命中数据；
3. `uv run pytest`、`uv run ruff check .`、`python3 scripts/check_tasks.py` 严格全绿。

## 不要做的事

- 不要搭建复杂的统计数据库或分析图表，保持单行直白呈现。
- 不修改 `.env`。

## 备注

- 严格遵循用户“能用就行，把重心放在核心能力上”的指导思想。
