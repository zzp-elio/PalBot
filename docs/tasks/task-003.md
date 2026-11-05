---
id: task-003
title: 修复中转站下加密推理回传导致的 400
status: done
depends_on: [task-002]
created: 2026-11-05
---

开始前先读 AGENTS.md 和 STATE.md。

## 目标

修复模型调了一次工具后，下一轮 `client.responses.create` 报错 400（`The encrypted conversation context could not be validated`）的 bug。
在中转站环境下，不同请求可能会被路由到不同上游账号，绑账号的加密推理无法校验通过。改为不在 history 里保存和回传 reasoning 项，去掉 `include=["reasoning.encrypted_content"]`。

## 要创建或修改的文件

```
src/palbot/agent.py
tests/test_agent.py
docs/decisions/001-使用OpenAI-Responses-API.md
docs/tasks/task-003.md
STATE.md
```

## 接口

无外部公开接口变更。
- `agent_loop(client, model: str, history: list[dict]) -> str`：调用 `client.responses.create` 时去掉 `include=["reasoning.encrypted_content"]` 参数，保留 `store=False`；追加回 `history` 的输出项过滤掉 `type == "reasoning"`，只保留 `message`、`function_call` 等其他类型。

## 验收标准

- [x] `src/palbot/agent.py` 去掉 `include=["reasoning.encrypted_content"]` 参数，保持 `store=False`，且不把 `reasoning` 输出项放入 `history`
- [x] 改动尽量几行内，不加新函数、新类、重试逻辑或开关
- [x] `tests/test_agent.py` 断言 `history` 里不再有 reasoning 项（kinds 变成 `["user", "function_call", "function_call_output", "message"]`），删掉检查 `encrypted_content` 的断言，更新 `call_id` 索引断言
- [x] `docs/decisions/001-使用OpenAI-Responses-API.md` 末尾追加“2026-11-05 修订”说明原因与取舍
- [x] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [x] 验证通过后将本卡与 `STATE.md` 的状态改为 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要加新函数、新类、重试逻辑或配置开关
- 不要 git commit
- 不要修改 `.env`

## 备注

- 跨轮丢失加密推理项后，模型在工具调用前后需重新思考，这是为了中转站稳定性做出的取舍。
