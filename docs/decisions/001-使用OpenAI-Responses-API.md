# 001 使用 OpenAI Responses API

- 状态：已采纳
- 日期：2026-11-04

## 背景

对应 AGENTS.md 需求 10（模型无关）。task-002 最初用 Chat Completions（`/v1/chat/completions`）。
实测中转站上游的推理模型报错：带工具调用时不支持 `reasoning_effort`，要求改用 `/v1/responses` 或关闭推理。
关闭推理会让模型多步规划变弱，而 agent 恰恰需要"边想边调工具"。

## 调研了哪些项目

- OpenAI 官方文档：推理模型的推理状态只能通过 Responses API 的 reasoning item 在多轮之间传递；Chat Completions 没有对应字段。
- DeepSeek 等模型用自定义的 `reasoning_content` 字段解决同一问题，但这不是通用标准。

## 选项

1. Chat Completions + 关闭推理：改动最小，但模型变弱。
2. Responses API：推理和工具可以同时开；消息格式要改成 item 列表，且服务方必须支持 `/v1/responses`。

## 决定

选 2。用户的中转站支持 `/v1/responses`。调用时 `store=False`（对话由我们自己保存，便于以后做压缩），
并 `include=["reasoning.encrypted_content"]`，把加密的推理内容原样存进 history、下一轮带回。

## 后果

- 换到只支持 Chat Completions 的服务（如部分国产模型）时，需要再写一个决定记录。
- 实测（2026-11-04）：一次回合内连续两次工具调用、以及跨回合追问都正常。

## 2026-11-05 修订：不再回传加密推理项

### 400 报错原因
第三方中转站可能会将连续请求转发到不同的上游账号或组织。`reasoning` 项中的 `encrypted_content` 与原账号绑定加密，一旦换了账号上游便无法解密校验，报错：
`The encrypted conversation context could not be validated ... You can also start a new conversation.`

### 调整与取舍
- 去掉 `include=["reasoning.encrypted_content"]` 参数，并不再将 `reasoning` 项追加进 `history`（只保留 `message` 和 `function_call` 等其他项），保留 `store=False`。
- **代价与取舍**：跨轮丢失推理上下文，工具调用前后模型需重新思考；但彻底解决了中转站因跨账号校验失败导致的 400 报错，保证了工具调用的稳定性。

## 2026-11-05 再修订：恢复推理回传与固定 prompt_cache_key

### 实测发现（2026-11-05）
1. **推理回传**：在中转站（模型 `gpt-6-luna`）上实测验证：原样回传或去掉 `id` 回传均能成功；不带 `summary` 报 400（缺 summary）；伪造 `encrypted_content` 报 400（`invalid_encrypted_content`）。task-003 当时的 400 报错推测是上游换账号导致的。
2. **缓存命中率**：多轮工具调用时缓存经常不命中，推测是中转站将请求路由到不同上游机器。加上固定 `prompt_cache_key`（由会话路径 SHA256 前 12 位生成）后实测工具调用各轮全部命中。

### 调整与保底方案
1. **恢复推理回传与落盘**：请求带上 `include=["reasoning.encrypted_content"]` 与 `reasoning={"summary": "auto"}`，推理项原样落盘并在终端显示 `[思考]` 摘要。
2. **发送前转换**：发送给 API 前通过 `to_wire` 统一剔除本地控制字段（如 `interrupted`）及推理项的 `id`（`store=False` 下对服务器无意义），不修改本地 history。
3. **回传失败保底机制**：若捕获到 `code == "invalid_encrypted_content"` 的 `BadRequestError`（跨账号导致无法解密）：
   - 往 history 追加 `{"type": "reasoning_stale"}` 并落盘，持久化记录旧推理失效；
   - `build_input` 跳过最后一个标记之前的所有旧推理项（标记本身也不发送），仅重试一次；
   - 保证后续新产生的推理项仍可正常回传。

