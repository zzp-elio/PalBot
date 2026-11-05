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
