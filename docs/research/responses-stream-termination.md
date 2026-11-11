# Responses 流终止、拒答与中断：参考实现及证据

调研时间：2026-11-10。范围为本机 `/Users/zzp/zzp/oss-ref/` 的当前检出和项目 `.venv`，不代表上游最新版本。主要观察表中涉及的源码检出均无本地改动。路径及行号相对于各项目根目录；commit 用于定位当时的代码。这里记录的是观察结果，PalBot 的约定见 [task-031](../tasks/task-031.md)。

## 主要观察与证据

| 项目与版本 | 可核对的证据 | 观察与适用范围 |
|---|---|---|
| Pi `d57c2d21916eaad1158031526ac6ec860eae5f14` | `packages/ai/src/api/openai-responses-shared.ts:717-725,798-816` 的 `slot.block.text += event.delta`；`packages/agent/src/agent-loop.ts:254-268` 的 `message.stopReason === "error"` 和 `return` | 把 `refusal.delta` 发为文本增量；区分流失败及缺失终止事件；agent loop 对 `error` / `aborted` 提前返回而不执行工具。两处一起看，不能仅凭解析器推断工具执行规则。 |
| Codex `529d965d80a36f7b5d9d9ab218d88daf41106748` | `codex-rs/codex-api/src/sse/responses.rs:379-384,446-490` 的 `parse_failed_response`、`incomplete_details` 和 `if reason != "interrupted"` | 从失败事件解析错误，从 incomplete 读取 reason；`content_filter` 特判，`interrupted` 也有单独处理。Codex 的全部 incomplete 策略不等同于 PalBot。 |
| OpenClaw `f77032845236b5f6093c81b12be9bc4bbf69c3da` | `packages/ai/src/transports/openai-responses-stream-internal.ts:427-441,686-716` 的 `lastPart = { type: "refusal", refusal: "" }` | 将拒答存入类型为 `refusal` 的内容块；分别处理 completed、incomplete 和 failed。其 terminal recovery 逻辑比本卡范围更广。 |
| Nanobot `955b1edd9938fea1480e331178bbdce7301b75e2` | `nanobot/providers/openai_responses/parsing.py:420-447,544-575` 的 `elif event_type == "response.refusal.delta"` 和 `_remaining_refusal_text(...)` | 实时发送拒答增量，并在 `refusal.done` 和终止输出中补齐漏掉的文字；completed / incomplete 都记录结束原因，error / failed 抛异常。 |
| OpenMausBot `7117517bcfb6e4e688ba6bb02db8fda68e6fe828` | `server/drivers/openai-responses.ts:136-145,199-230` 的 `case "response.refusal.delta"`、`say(delta, event.item_id)` 和 `throw failure(event)` | 正文和拒答增量走显示回调；根据 incomplete 的 reason 标记结束原因；failed / error 转成异常。 |
| OpenCode `893e8dc43f05e872d4cac603486ce8a7181170fa` | `packages/ai/src/protocols/open-responses.ts:912-920,934-937,1456-1463,1515-1517` 的 `TERMINAL_TYPES` 集合、`onOutputTextDelta(state, event, event.item_id)` | 将四种事件视为终止事件；拒答按文本处理；其解析器把 incomplete 作为带结束原因的结束，与 PalBot 的“非 completed 不执行工具”约定不同。 |
| Comma `66ab3dc92475005aea9afd123df36a28e4ef86ab` | `systems/apps/salix_llm/lib/salix_llm/site_proxy.ex:515-522,643-655` 的 `get_in(event, ["response", "error"])` | 在代理层识别流内 error 和 response.failed，并从 response 中提取错误；completed 转为正常结束。这里只考察了代理层，不能推断整个 agent 的结算策略。 |
| Hermes `1fcc57e6d23052e46265efc30b57c7e9a971e08b` | `agent/turn_recovery_codex.py:31-66` 的 `drop_unverified_replay(messages, api_messages)` | 有针对失效推理密文的恢复步骤，但其分级重试和就地修改历史不同于 PalBot。不能据此推断流内错误也应重试。 |
| Letta Code `233c0034492b9782c9bec01002226b891e514745` | `src/agent/turn-recovery-policy.ts:65-78` 的 `"invalid_encrypted_content"`；`src/websocket/app-server-openai-responses.ts:779,796` 的 `emit?.({ type: "response.failed", response: failed })` | 前者将 `invalid_encrypted_content` 列为不可重试 provider 错误模式；后者是发出 failed / completed 事件的服务端代码，并非消费端处理依据。 |

## 本机 SDK 证据

- 本机 `openai` 版本为 `3.45.0`。`.venv/lib/python3.11/site-packages/openai/types/responses/response_output_item_added_event.py` 的 `item` 包含类型判别信息；`response_refusal_delta_event.py` 有 `delta` 和 `output_index`；`response_output_refusal.py` 的拒答正文键为 `refusal`。可用 `uv run python -c 'from openai.types.responses import ResponseOutputRefusal; print(ResponseOutputRefusal.model_fields)'` 核对。Python 小版本目录以本机实际环境为准。
- 上述命令在本机输出的字段摘要为 `refusal: str`、`type: Literal['refusal']`；完整原始输出还包含 Pydantic 字段元数据。
- `.venv/lib/python3.11/site-packages/openai/_streaming.py:63-118,131-137`：流读完时关闭 response，`Stream.close()` 可主动释放连接。提前在终止事件处停止读取时，PalBot 显式调用 close。SDK 目录在不同环境中可能变化。

### task-031 复核补充

- SDK `openai.types.responses.response.Response` 的 `error` 和 `incomplete_details` 都是可选字段（本机 `response.py:361-364`）；Pi 上述 `openai-responses-shared.ts:802-811` 在缺少 error 时读取 `details.reason`。这说明可以保留该字段，**不证明真实服务一定会同时返回 failed 和截断原因**。
- SDK `response_output_message_param.py:13-35` 区分 `output_text` 和 `refusal`，并要求完整输出消息的 id、status；`easy_input_message_param.py:13-28` 允许 `role="assistant"` 与字符串内容。PalBot 因此在本地保留半截内容的类型，回传时使用普通助手字符串，避免把增量当完整快照。该做法的本地行为由 `tests/test_stream_lifecycle.py::test_interrupted_refusal_preserves_types_and_replays_plain_text` 验证，尚未对所有第三方服务做实测。
- SDK `_streaming.py:131-137` 的 `close()` 调用 response 的 close；假流让关闭操作抛出 `OSError` 后，可复现它盖住原有中断。`tests/test_stream_lifecycle.py::test_close_failure_does_not_replace_stream_outcome` 覆盖修复后行为；没有证据表明真实服务中这种收尾异常经常发生。

## 扫描范围与限制

曾在全部本地参考项目中，对 `*.py`、`*.ts`、`*.rs`、`*.ex`、`*.exs` 搜索 `response.refusal.delta`、`response.incomplete`、`response.failed`、`response.completed` 和 `invalid_encrypted_content`，排除了 `node_modules`、vendor 和部分测试目录。其余检出版本为：open-duet `601282f77d9d6566929d62572400daf88e0c230c`、deepseek-harness `fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159`、dsh-superagent-prototype `8c32a9dc5d72c033816c6a8110b37f40cf94fba4`。该范围内 open-duet 与 dsh-superagent-prototype 无上述精确匹配；deepseek-harness 的匹配不在本问题的流解析器中。这只是检索结果，**不能证明这些项目没有其他名称或间接实现**。

## PalBot 约定与未验证项

- 根据已审核的 task-031，PalBot 只在 `response.completed` 后执行工具；失败、截断或中断时按槽位保存已完成正文和半截正文，丢弃所有推理及工具调用。这是 PalBot 的选择，不是以上所有项目的共同规则。
- 本机代码与假客户端测试验证了事件字段和结算行为；没有据此声称所有模型或中转站都严格遵循同样的事件顺序。
- task-031 不实现 TUI 中真正停止后台工作的 Ctrl+C，相关体验留给 task-032。
