---
id: task-004
title: 打印每次请求的提示词缓存命中
status: done
depends_on: [task-003]
created: 2026-11-05
---

开始前先读 AGENTS.md 和 STATE.md。

## 目标

在 `agent_loop` 每次调用 `client.responses.create` 返回后，打印这一次请求的提示词缓存命中情况（`  [缓存] 命中 {cached}/{input} tokens`），方便观察提示词缓存是否生效。中转站可能不返回 usage 或 input_tokens_details，需做安全容错。

## 要创建或修改的文件

```
src/palbot/agent.py
docs/tasks/task-004.md
STATE.md
```

## 接口

无外部公开接口变更。
- `agent_loop(client, model: str, history: list[dict]) -> str`：每次拿到 `response` 后打印一行 `  [缓存] 命中 {cached}/{input} tokens`。

## 验收标准

- [x] 在 `agent.py` 的 `agent_loop` 里，每次拿到 `response` 后打印一行 `  [缓存] 命中 {cached}/{input} tokens`
- [x] 容错处理：使用 `getattr` 安全获取 `usage`、`input_tokens` 和 `cached_tokens`，取不到时为 0，不报错
- [x] 改动在 5 行以内，不加新函数、新类、新模块或开关
- [x] `tests/test_agent.py` 现有测试无需修改且直接通过
- [x] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [x] 验证通过后将本卡与 `STATE.md` 的状态改为 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要加新函数、新类、新模块或开关配置
- 不要 git commit
- 不要修改 `.env`

## 备注

- `tests/test_agent.py` 中的 `FakeClient` 不包含 `usage` 属性，通过安全容错即可静默兼容，输出 `  [缓存] 命中 0/0 tokens`。
