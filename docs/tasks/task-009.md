---
id: task-009
title: 回传推理 + 固定 prompt_cache_key
status: todo
depends_on: [task-008]
created: 2026-11-05
---

开始前先读 AGENTS.md、STATE.md、`docs/tasks/task-003.md`、`docs/decisions/001-使用OpenAI-Responses-API.md`，以及 `src/palbot/agent.py`、`src/palbot/cli.py`、`tests/test_agent.py`。

## 为什么做

有两个问题，2026-11-05 都用中转站（模型 `gpt-6-luna`）实测过：

1. **工具调用那几轮，缓存经常不命中。** 同一个脚本第一次跑，工具调用那两轮命中 0；第二次跑同样的对话，又全部命中。请求开头的部分没有变（`instructions` 和工具列表每轮都一样，history 只往后追加），所以不是我们的前缀变了。推测是中转站把请求分给了不同的上游机器，缓存没对上。加上固定的 `prompt_cache_key` 之后测了两次，工具调用那几轮全部命中。OpenAI 官方提示缓存文档的说法是：这个参数会影响请求的分配，让共用前缀的请求更容易落到同一份缓存上，能提高命中率，但**不保证**命中。
2. **推理没有回传。** task-003 为了避开 400，把推理项整个丢掉了。代价有两个：模型看不到自己之前的推理，多轮工具调用时效果可能变差；推理摘要也一起丢了，没法给人看。这次实测：
   - 同一会话里拿到的真实推理项，原样回传、或者去掉 `id` 再回传，都成功；
   - 只发 `type` 和 `encrypted_content`、不带 `summary` 字段，报 400，提示缺少 `summary`；
   - 发一段伪造的 `encrypted_content`，报 400，错误码 `invalid_encrypted_content`。

   所以推理项是可以回传的。task-003 那次 400，推测是加密内容来自别的上游账号，现场已经没法复现。

## 设计（已与用户讨论确定）

1. **固定 `prompt_cache_key`**：`cli.py` 用会话文件路径算一个名字：`"palbot-" + sha256(str(session_path))` 的前 12 位十六进制，传给 `agent_loop`，`agent_loop` 原样放进 `responses.create(prompt_cache_key=...)`。
   - 为什么用会话路径算：同一个会话重启后名字不变，缓存能接上；以后子 agent 用别的会话文件，自然得到别的名字，不会互相挤。直接写死一个字符串也行，但用路径算一样简单。
   - `agent_loop` 新增参数 `cache_key: str`，放在 `*` 后面做**仅限关键字参数**，**不设默认值**。理由：位置参数已经有 5 个，再加容易传错位置；不设默认值，理由和 `on_item` 一样，忘了传要立刻报错。
2. **请求参数**：在现有基础上加 `include=["reasoning.encrypted_content"]` 和 `reasoning={"summary": "auto"}`，`store=False` 不变。
   - 为什么要 `include`：`store=False` 时服务器不保存推理，不要回加密内容就没东西可回传。
   - 为什么要 `summary`：不加的话推理项里只有加密内容，没有能给人看的文字。
3. **推理项照常落盘**：去掉 `agent.py` 里 `if item.type != "reasoning"` 的过滤，`response.output` 里的每一项都按原顺序 `model_dump(exclude_none=True)` 后追加进 history 并调用 `on_item`。
   - 为什么保持原顺序：推理项后面必须紧跟它产生的那一项（message 或 function_call），否则 API 会报 "reasoning without following item"（Pi `packages/ai/src/api/transform-messages.ts:216-221` 的注释）。
4. **发送前转换：`to_wire` 和 `build_input`**（都写在 `agent.py`）：

   ```python
   LOCAL_KEYS = ("interrupted",)  # 只存本地、不发给 API 的字段；task-010 会用到 interrupted
   STALE_MARKER = {"type": "reasoning_stale"}  # 只存本地的标记项，见第 5 条

   def to_wire(item: dict) -> dict:
       """返回一份新的 dict：去掉 LOCAL_KEYS；如果是推理项，再去掉 id。"""

   def build_input(history: list[dict]) -> list[dict]:
       """history -> 发给 API 的 input：跳过标记项和作废的推理项，其余逐条 to_wire。"""
   ```

   - `responses.create(input=build_input(history), ...)`，不再直接传 history。
   - 为什么"全存、发送前再筛"：history 和会话文件存给人看、给以后的界面用，发给模型的是另一份副本。Hermes 也是这样，`agent/message_metadata.py:46` 列出只存本地的字段，`:142-144` 发送前去掉。
   - 为什么去掉推理项的 `id`：我们设了 `store=False`，服务器不保存东西，这个 `id` 对它没用；Hermes 回放推理项时同样去掉 `id`（`agent/codex_responses_adapter.py:538`）。实测去掉后回传正常。
   - **不能改动 history 本身**，只能返回新的 dict。理由：history 就是落盘和显示的那份。
   - 为什么现在就建成通用的：task-010 的 `interrupted` 字段、以后其他本地字段都在这里统一去掉，不用每张卡各写一套。
5. **回传失败的保底**：调用 `responses.create` 时如果捕获到 `openai.BadRequestError` 且 `e.code == "invalid_encrypted_content"`：
   1. 往 history 追加一条 `{"type": "reasoning_stale"}`，并调用 `on_item` 落盘；
   2. 用新的 `build_input(history)` **重试一次**。`build_input` 会跳过**最后一个标记之前**的所有推理项，标记本身也不发；
   3. 重试还失败，或者是别的错误码，就照常抛出去，由 `cli.py` 打印"请求失败"。

   - 为什么是"作废旧推理"而不是"这次去掉再发"：只在这一次去掉的话，下一次请求还会带上那些旧推理，又会报错，等于以后每次都要去掉。加一个标记，旧推理以后就都不发了，标记之后新产生的推理照常回传，代价只有一次。
   - 为什么用一条标记项，而不是给每个推理项加 `"stale": true`：会话文件只追加不改（task-007），已经写进文件的那几行改不了。追加一行标记就能把"这之前的推理都作废"这件事存下来，重启后照样有效。
   - 前面有推理、后面没有（或反过来）是合法的：推理项本来就是可选的，task-003 之后我们一直一条推理都没发，请求都正常。
   - 报错原因是推测：Hermes 的注释说加密推理和发出它的账号绑定，别的账号解不开会报 `invalid_encrypted_content`（`agent/codex_responses_adapter.py:56-62`、`:530-534`）。我们没有在中转站上验证过"换账号"这件事。
   - 代价：作废后请求开头变了，这一次缓存会不命中。
6. **显示推理摘要**：处理 `response.output` 时，碰到推理项，把 `summary` 里各段 `text` 用换行拼起来；非空就 `print(f"  [思考] {text}")`，和现有的 `[工具]`、`[缓存]` 日志同一种写法；为空就什么都不打。
   - 为什么从收完整的推理项里取：实测中转站的摘要有时有、有时为空，所以只按拿到的完整推理项显示，有就显示。
7. **旧会话文件兼容**：以前的 JSONL 里没有推理项，照常能读、能发，不需要迁移。
8. **在 `docs/decisions/001-使用OpenAI-Responses-API.md` 末尾追加"2026-11-05 再修订"**：恢复推理回传，写清楚上面的实测结果和第 5 条的保底办法，取代 task-003 的"不回传推理"。

## 要创建或修改的文件

```
src/palbot/agent.py
src/palbot/cli.py
tests/test_agent.py
docs/decisions/001-使用OpenAI-Responses-API.md
docs/tasks/task-009.md
STATE.md
```

## 验收标准

- [ ] `agent_loop` 签名为 `agent_loop(client, model, history, on_item, on_text, *, cache_key)`，`cache_key` 没有默认值
- [ ] `responses.create` 带上 `prompt_cache_key`、`include=["reasoning.encrypted_content"]`、`reasoning={"summary": "auto"}`、`store=False`，`input` 是 `build_input(history)`
- [ ] 推理项按原顺序进入 history 并经过 `on_item` 落盘
- [ ] 关键位置写上"为什么"的中文注释：为什么固定 cache key、为什么发送前去掉 `id` 和本地字段、为什么用标记项而不是改旧行、为什么只重试一次
- [ ] `tests/test_agent.py` 的 `FakeClient` 记录每次 `create` 收到的参数，并能按预设抛出异常
- [ ] 现有测试改为：history 类型顺序是 `["user", "reasoning", "function_call", "function_call_output", "message"]`，`saved == history[1:]`；第二次请求的 `input` 里推理项没有 `id`，保留 `summary` 和 `encrypted_content`
- [ ] 新增测试：`prompt_cache_key` 原样传给了 `create`
- [ ] 新增测试：`build_input` 去掉 `interrupted` 字段，且调用后 history 本身没有变
- [ ] 新增测试：第一次 `create` 抛出 `code="invalid_encrypted_content"` 的 `BadRequestError`，第二次正常返回。断言一共调了 2 次；`saved` 里有 `{"type": "reasoning_stale"}`；第二次的 `input` 里没有推理项，也没有标记项
- [ ] 新增测试：标记之后新产生的推理项照常出现在下一次请求的 `input` 里
- [ ] 新增测试：其他错误码的 `BadRequestError` 不重试，`create` 只调 1 次，异常抛给调用方
- [ ] 新增测试：推理项 `summary` 非空时输出里有 `[思考]`（用 `capsys`），为空时没有
- [ ] 手动验证：连续发几句需要工具的话，工具调用那几轮的 `[缓存]` 大多能命中；会话文件里能看到推理项
- [ ] `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过
- [ ] 完成后把本卡和 `STATE.md` 的状态改成 `done`

## 测试命令

```bash
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要做流式输出（task-010）、插话（task-011）、并行执行工具
- 不要改 history 里已有的项，`to_wire` 和 `build_input` 只返回副本
- 不要改 `session.py`，不要回头修改会话文件里已经写好的行
- 不要对 `invalid_encrypted_content` 以外的错误重试，也不要重试超过一次
- 不要用 `store=True` 或 `previous_response_id`
- 不要加类、Protocol、配置开关
- 不要在 `agent.py` 里 import `session`
- 不要 git commit，不要修改或提交 `.env`

## 备注

- 构造测试用的 `BadRequestError`：当前 openai 版本依赖的是 `httpx2`，不是 `httpx`。写法：`openai.BadRequestError("bad", response=httpx2.Response(400, request=httpx2.Request("POST", "https://x")), body={"code": "invalid_encrypted_content", "message": "..."})`，它的 `.code` 会取自 `body["code"]`。
- `agent.py` 里用户自己加的注释 `# u means usage` 保留。
