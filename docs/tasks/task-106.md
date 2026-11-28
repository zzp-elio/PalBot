---
id: task-106
title: MIRIX 固定版本部署与薄适配层
status: done
depends_on: [task-105]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

目前秘书没有外部长记忆入口；必须先确认固定版本的真实读写合同，避免在业务路径直接依赖不透明的 SDK。

## 参考的 OSS 实现

MIRIX `9077e4b`：`mirix/server/rest_api.py` 的 add_sync/search、`mirix/client/remote_client.py` 的 POST 重试、`mirix/orm/block.py` 的 scope 查询、`docker-compose.yml` 图 profile。Codex 已本机核对 `/Users/zzp/zzp/oss-ref/MIRIX`；Hermes/OpenClaw 的外部记忆有界请求见第一轮报告 §本机 OSS 对照。

证据与适用范围：[审查收口](../research/palbot-mirix-memory-v1-review-resolution.md)、[Codex 第一轮报告](../research/palbot-mirix-memory-v1-independent-review.md)、[详细设计 r2](../research/palbot-mirix-memory-v1.md)。

## 如何做（技术实现）

- 固定 MIRIX 版本；专用本地实例、PG/Redis/Neo4j，图开启，配置生成模型/Embedding、owner/org/scope、API key、只读 PG DSN；不把密钥写仓库。真实验证 Chat Completions 与 embeddings 是否能用，不能用 Responses 中转可用推断。
- 新建薄 `memory.py` 适配层：Core 无 LIMIT 只读 block，add_sync 的正常回执，search graph union+embedding，BM25 第二次请求可开关，按 type/id 去重、保留事实引用、剔除 procedural/core。接受 partial/processed 语义；不重构 MIRIX。普通 conversation、不传 task tag，默认不传 session_id。已知凭据脱敏；不开发额外分类。
- memory 默认未启用；启用时配置明确。API/数据库连接超时、异常与空结果分别诊断；关闭隐式 POST 重试或薄 REST 单次调用，显式网络重试只交同步模块。

## 要创建或修改的文件

`src/palbot/config.py`、`memory.py`（新增）、`config.example.toml`、`.env.example`、`pyproject.toml`/`uv.lock`（若选 PG 驱动或 HTTP 依赖）、`docs/deployment/mirix-local.md`（新增）、`tests/test_memory.py`、`tests/test_config.py`、本卡与 STATE。

## 验收标准

- [x] disabled 时无网络与数据库访问；配置不含真实密钥，测试不会联网。
- [x] 模拟 >50 合法 Core 块全部返回；不读其他 user/org/scope、删除块；稳定渲染排序。
- [x] fake REST 验证两次检索、去重、graph_fact、procedural 排除、单路失败降级，add 只发一次 POST 且不传全局 occurred_at。
- [x] 固定版本隔离库真实完成一笔合成材料写入/检索/Core 读取（记录真实配置和结果，遇供应商阻塞如实记）；确认图建立与查询，正常 conversation 不产生程序性记忆。

```sh
uv run pytest tests/test_memory.py tests/test_config.py
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不把完整 SDK/服务复制进 PalBot，不增加自研检索算法，不接 Runtime 生命周期，不关图作为最终方案，不提交真实会话。

## 备注

依据[决定 045](../decisions/045-秘书长期记忆接入MIRIX.md)。用户已明确本轮架构取舍；本机核对编号及当前工作树后按 AGENTS.md 一次认领一张卡。实际测试结果尚未产生；不得提前勾选验收项。

2026-11-28 本机验收。`uv run pytest tests/test_memory.py tests/test_config.py` 46 项通过，ruff、任务一致性和差异检查通过。

- 固定 MIRIX `9077e4b` 源码以本机 uv 启动，附加 Neo4j 驱动 `5.28.8`。隔离容器为 PostgreSQL 15.4 / pgvector 0.5.1、Redis Stack 7.4.7、Neo4j 5.26.6。图和 union 开启，嵌入长度 1536。实际使用已有兼容服务的 Chat Completions `gpt-6.1-terra` 和 `text-embedding-3-small`，仅发送合成数据。
- 第一次验证拿到回执、Core 和查找结果，但图实际未写入。日志显示 frame extraction 请求默认 OpenAI 地址并返回 401。按固定源码 `mirix/services/lightrag_extractor.py:39–40` 给 MIRIX 进程设置同一个兼容服务的 `OPENAI_API_BASE`，换全新合成 owner 复验。PG 初次绑定挂载导致数据库未创建，已在隔离库补建并执行官方 `init.sql`。普通 Redis 缺 `FT.CREATE`，复验使用 Redis Stack。
- 最终 add 用时 93.3 秒，检索两路合计 5.1 秒，找到合成的目录标识。日志 `graph-union: 1 flat, 5 graph, 5 graph-only added`，Neo4j 已有合成 owner 的 V7Anchor/V7Fact。PG 结果为 Semantic 2、Episodic 3、Procedural 0。Core `human`、`persona` 两块包含合成偏好，错误 scope 和 org 均为空。只读 DSN 和 API key 未写入仓库。详细部署见 [本机部署](../deployment/mirix-local.md)。
