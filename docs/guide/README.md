# PalBot 使用与技术指南

首次安装：[AI 安装指南](../deployment/ai-setup.md) · [Telegram 接入](../deployment/telegram-setup.md) · [MIRIX 安装与接入](../deployment/mirix-setup.md)。

- [后台任务与入口](06-background-workflow.md)覆盖派工、续做、停写和从旧任务库切换。
- [权限与沙箱](05-security-and-permissions.md)、[Telegram 独立运行](../deployment/telegram-headless.md)和 [MIRIX 部署](../deployment/mirix-local.md)供配置和排障。
- [测试与验收](../testing.md)给出完整隔离回归和联机诊断入口。

## 技术背景


专题一至四保留早期实现背景。当前接线见[源码目录与验收](../research/palbot-v1-package-layout-plan.md)，业务取舍见[决定索引](../decisions/README.md)。

| 分册编号 | 专题名称 | 解决的核心痛点与知识体系 | 对应核心代码 |
|---|---|---|---|
| **[专题一](01-response-stream-demuxer.md)** | **[Responses API 流式事件解复用与装配引擎](01-response-stream-demuxer.md)** | 解决多路 SSE 事件乱序穿插、思考/正文流式平滑渲染与中途异常安全中断 | [`src/palbot/core/stream.py`](../../src/palbot/core/stream.py)<br>[`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py)<br>[`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) |
| **[专题二](02-turn-atomicity-wire.md)** | **[通信协议清洗与回合原子性（Wire Protocol & Atomicity）](02-turn-atomicity-wire.md)** | 解决中转站代理池切换报 400、消息 ID 剥离、Prompt Cache 命中与回合原子落盘 | [`src/palbot/context/wire.py`](../../src/palbot/context/wire.py)<br>[`src/palbot/core/agent.py`](../../src/palbot/core/agent.py) |
| **[专题三](03-async-input-steer.md)** | **[多线程异步输入与中途插话控制流（Async Steer & Input Queue）](03-async-input-steer.md)** | 解决模型长耗时时终端阻塞、实现忙碌秒回、中途随时纠错与安全边界注入 | [`src/palbot/input.py`](../../src/palbot/input.py)<br>[`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py)<br>[`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) |
| **[专题四](04-session-self-healing.md)** | **[单窗口持久化、未配对调用修复与崩溃自愈（Session Resilience）](04-session-self-healing.md)** | 解决单窗口长生命周期记忆、JSONL 追加写、未配对调用修复与坏推理容错 | [`src/palbot/context/session.py`](../../src/palbot/context/session.py)<br>[`src/palbot/context/wire.py`](../../src/palbot/context/wire.py) |
| **[专题五](05-security-and-permissions.md)** | **[工作区沙箱限制、人机审批与安全防线（Security Guardrails & Human-in-the-Loop）](05-security-and-permissions.md)** | 区分工具审批与文件访问范围，说明敏感路径、输出隐藏和 TUI 审批 | [`src/palbot/tooling/tools.py`](../../src/palbot/tooling/tools.py)<br>[`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py)<br>[`src/palbot/tooling/security.py`](../../src/palbot/tooling/security.py)<br>[`src/palbot/tooling/sandbox.py`](../../src/palbot/tooling/sandbox.py) |
