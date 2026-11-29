# PalBot 官方技术专论与底层能力手册（PalBot Guide）

> **时效说明**：专题一至专题四是 2026-11-11 前后的快照，之后新增的插话附件、后台任务、长输出落盘、Skills、临时目录和语音转写尚未写入，文中代码片段可能已与实现不一致，细节以源码和 `docs/decisions/` 为准。专题五随代码维护。产品稳定后统一重写。

> **手册定位**：本文档库是 PalBot 核心底层能力的**系统级技术专论（Deep Dive Handbook）**。  
> 与面向敏捷迭代的工单卡片（`docs/tasks/`）不同，本手册按**知识体系（Knowledge System）**分册，深入剖析 Agent 底层架构的设计哲学、开源溯源、翻车场景与 1:1 源码机械锚定。

---

## 知识体系分册索引

| 分册编号 | 专题名称 | 解决的核心痛点与知识体系 | 对应核心代码 |
|---|---|---|---|
| **[专题一](01-response-stream-demuxer.md)** | **[Responses API 流式事件解复用与装配引擎](01-response-stream-demuxer.md)** | 解决多路 SSE 事件乱序穿插、思考/正文流式平滑渲染与中途异常安全中断 | [`src/palbot/core/stream.py`](../../src/palbot/core/stream.py)<br>[`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py)<br>[`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) |
| **[专题二](02-turn-atomicity-wire.md)** | **[通信协议清洗与回合原子性（Wire Protocol & Atomicity）](02-turn-atomicity-wire.md)** | 解决中转站代理池切换报 400、消息 ID 剥离、Prompt Cache 命中与回合原子落盘 | [`src/palbot/context/wire.py`](../../src/palbot/context/wire.py)<br>[`src/palbot/core/agent.py`](../../src/palbot/core/agent.py) |
| **[专题三](03-async-input-steer.md)** | **[多线程异步输入与中途插话控制流（Async Steer & Input Queue）](03-async-input-steer.md)** | 解决模型长耗时时终端阻塞、实现忙碌秒回、中途随时纠错与安全边界注入 | [`src/palbot/input.py`](../../src/palbot/input.py)<br>[`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py)<br>[`src/palbot/channels/cli.py`](../../src/palbot/channels/cli.py) |
| **[专题四](04-session-self-healing.md)** | **[单窗口持久化、未配对调用修复与崩溃自愈（Session Resilience）](04-session-self-healing.md)** | 解决单窗口长生命周期记忆、JSONL 追加写、未配对调用修复与坏推理容错 | [`src/palbot/context/session.py`](../../src/palbot/context/session.py)<br>[`src/palbot/context/wire.py`](../../src/palbot/context/wire.py) |
| **[专题五](05-security-and-permissions.md)** | **[工作区沙箱限制、人机审批与安全防线（Security Guardrails & Human-in-the-Loop）](05-security-and-permissions.md)** | 区分工具审批与文件访问范围，说明敏感路径、输出隐藏和 TUI 审批 | [`src/palbot/tooling/tools.py`](../../src/palbot/tooling/tools.py)<br>[`src/palbot/channels/tui.py`](../../src/palbot/channels/tui.py)<br>[`src/palbot/tooling/security.py`](../../src/palbot/tooling/security.py)<br>[`src/palbot/tooling/sandbox.py`](../../src/palbot/tooling/sandbox.py) |

---

## 编写原则与质量规范

本手册所有技术专论严格遵守以下五大原则：
1. **痛感先行（Problem-First）**：绝不抛出悬空的概念，必须先复现没有该设计时的具体翻车现场与系统崩溃日志；
2. **开源溯源（OSS Patterns）**：技术对齐业界标杆（`Codex`、`Hermes-Agent`、`Pi`、`Comma`、`OpenCode`），讲清工业界方案取舍；
3. **架构可视化（Architecture with Mermaid）**：必须配备高密度的时序图与状态机转移图，降低认知负荷；
4. **1:1 机械锚定**：将理论概念精确对齐到 PalBot 的 Python 模块、类名、函数名与字段；
5. **常见陷阱与 FAQ**：沉淀真实踩坑经验与边界防御机制。
