# 048 Telegram 原生 Commentary 展示

- 状态：已采纳
- 日期：2026-11-29

## 背景与证据

实际使用 Telegram 只看到最终回复。Runtime 已在 view.text(text, phase) 传递原生 commentary，且排除在 final_text 外；Telegram TurnView 未接 text。见[源码核对](../research/palbot-interaction-followup-2026-11-29.md)、[决定025](025-回合中途正文工具不复制历史消息.md)的中途正文设计与既有 OSS 依据。

## 决定

为 Telegram 当前回合的 TurnView 注册完整正文回调；仅 phase == commentary 的非空正文在 message 完成时进入已有有界出站队列，按现有发送和脱敏路径投递，不等最终答复，不逐 token 发送，不停止 typing 或结束回合。最终正文照原 reply 路径，不把普通非 commentary 正文提前转发。沿用已有历史及流中断语义：原生正文可能在整个 response 成功落盘前已显示，不做撤回或重放；不复制 message、不按正文去重、不跨入口广播。不修改 TUI、send_user_message 工具合同和权限。沿用日志 V2，区分排队与 API 回执。

## 实施

task-117。只补已有入口，不新增通用消息系统。
