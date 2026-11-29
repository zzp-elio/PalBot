---
id: task-118
title: 秘书异步 remember 显式记忆
status: done
depends_on: [task-117]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户明确要求记住的信息目前仍要等普通 8K 触发或压缩；同步 API 可能耗时几十秒，不能阻塞秘书。

## 参考的 OSS 实现

本机 oss-ref/MIRIX 固定 9077e4b，mirix/server/rest_api.py:2333–2390,2980–3068 的 messages 与 add_sync/processed 合同，已有[V1接入设计](../research/palbot-mirix-memory-v1.md)、[真实验收](../research/palbot-mirix-memory-v1-validation.md)和[本轮源码核对](../research/palbot-interaction-followup-2026-11-29.md)。复用 PalBot MemorySync 的后台单消费者及现有工具调用配对；认领前核对适用 OSS 后台记忆提交方式和 MIRIX 同 Meta 并发边界，若证据不足补本轮调研。不要将 /memory/raw 当成已分类长期记忆写入。

## 如何做（技术实现）

- 秘书专用 remember(content)（非空有界字符串，faithful 用户原意，明确要求才使用），仅 memory 可用且同步消费者接受时注册/调用。Harness 持有配置，继续现有脱敏；不接受模型指定用户、记忆类型、端点。用户当前原话已在耐久历史；构造 user role 的独立材料，保留可得的真实时间和来源，不为原话生成虚构时间。
- 工具只把请求交给现有 MemorySync 后台线程并唤醒，立即返回已安排/未安排；不等 add_sync。复用一个消费者，在当前在途 HTTP 结束后优先处理显式请求，不重置普通退避/游标或因显式请求饿死普通同步。明确处理有限容量、停机、失败与简单有限重试；用现有 Event/锁和小型内存待办即可，不为它新建 SQLite 表、额外进程或可靠队列。若正在退出或暂停不可受理，返回明确失败。
- 独立 add([user material])，conversation，收到 processed 只记正常回执；请求标识、长度、开始/回执/失败/退出丢弃用 V2 日志关联，不记录记忆正文。用户最终答复不得把已安排说成已成功提取。不额外安排成功通知；未完成的临时待办重启不重放，原始用户对话仍按普通同步可覆盖。
- 显式请求完全不推进普通 Cursor/Target，普通 8K/32K/强制提取合同不变；允许后续原文重复提取。工具本身的 call/output 正常持久化并在普通记忆导出与估算两处成对排除（同时核查批次边界对工具配对的约束）；保留用户原话。Core 刷新时机不变，Worker/短助手不暴露。
- 提示词说明工具只用于明确记住请求，诚实反馈异步状态。工具日志按记忆敏感参数例外处理，保留长度。

## 要创建或修改的文件

src/palbot/{tools,agent,runtime,memory,memory_sync}.py、现有 secretary memory prompt（以树中真实路径为准）、必要的 logs.py；tests/{test_memory,test_memory_sync,test_agent,test_logs,test_memory_passive}.py 或实际已有对应模块；README.md、调研、本卡、STATE.md。

## 验收标准

- [x] 用阻塞假 add 证明工具立即返回，后台收到单条材料，未达 8K 也触发。并存普通批次时没有同一 Meta 并发调用，显式写入前后 Cursor/Target 不变且普通待办继续处理。
- [x] 检查工具结果明确为安排而非完成；关闭/失败/满/退出有诚实状态，重试有界，服务失败不阻塞秘书。正常回执和失败可在日志区分，正文/凭据不落运行日志。
- [x] 工具只在秘书记忆可用时存在；参数异常不提交；正常历史只有成对调用/结果，导出不把 remember 工具包络再送入，但保留原始用户消息；语音估算、32K 配对、重启和压缩同步既有测试通过。

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不改 MIRIX 服务、记忆分类、Core 时机、普通 Cursor/Target 协议；不引入新持久化队列、exactly-once 或任务系统；不在真实库写测试记忆。

## 备注

依据[决定047](../decisions/047-显式记忆与按需被动召回.md)。临时待办不保证跨退出立即提取，是异步轻量实现的明确取舍；用户原话仍落盘。

验收。隔离全量 1081 项通过，消费者存活判断补充后记忆同步定向 26 项通过。用阻塞 add 验证先答复、后回执，单线程交替处理两类写入，普通 Cursor 和 Target 未被显式写入推进。显式待办最多等待 8 条，HTTP 429 间隔一秒最多重试一次，未知回执不重放。
