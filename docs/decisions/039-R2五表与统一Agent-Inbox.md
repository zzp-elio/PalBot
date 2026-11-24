# 039 R2 五表与统一 Agent Inbox

- 状态：已采纳，按 task-084 至 task-086 逐卡实施
- 日期：2026-11-24

以用户已批准的 [R2](../PalBot-Secretary-Worker-V1-Backend-Design-r2.md) 为准。R2 §3–5、§12、§14 定义独立五表库、稳定消息身份、JSONL 耐久交接和任务级恢复。秘书处理人类输入和内部结果时使用同一循环。新库从空路径初始化，原有会话历史可继续使用。机制证据见[四个 OSS 的控制流程核查](../research/task-067-oss-control-flows.md)。

R2 局部替代决定 030–036、038 中冲突的旧任务账本、存档式补充、逐请求回执、固定成果、正式报告、Worker 交互审批、持久 Outbox、旧批次恢复及仅由 Telegram 派工的约定。固定 Worker 身份、同仓排他、进程许可与停写核验、默认 Turbo、可选部署和显式配置来源仍按适用约定执行。038 的文件读取部分以 R2 §11.3 为准。

[084](../tasks/task-084.md) 交付五表、事务和秘书 Inbox，[085](../tasks/task-085.md) 接 Worker 与共享 Shell，[086](../tasks/task-086.md) 接统一入口并退役旧生产路径。真实切库须完整验收后另行授权。
