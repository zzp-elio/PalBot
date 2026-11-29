---
id: task-123
title: 纯文字链路与媒体存储解耦
status: todo
depends_on: [task-122]
created: 2026-11-29
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

体检 F3 的纯文本入箱故障之外，独立复审发现 wire.to_wire/build_input 也无条件构造 MediaStore。仅修入箱仍可能无法发起模型请求。文字交互不应依赖无关媒体目录。

## 参考的 OSS 实现

复用 [多模态调研](../research/multimodal-agent-design.md)、[体检报告](../research/palbot-v1-engineering-audit.md)、决定004/022 已有惰性注水/原始引用与双篮子合同。按 AGENTS 复查相关 oss-ref 的媒体存取边界（已有充分证据可复用，缺口补版本/路径）。不移植其他媒体框架。

## 如何做（技术实现）

核对 media.py:146–155,157–260,309–322，wire.py:238–335，compaction.py:362–378。优先评估 MediaStore 构造仅持有路径、实际保存时初始化目录的最小方案，或等价惰性 I/O；先核实 durable=True 的构造防符号链接、写入 _publish、目录 fsync、Telegram 媒体及既有调用者/测试。如果保留 eager durable 验证更简单，则保持该路径；不可弱化已有防重定向和原子发布。纯文字、文本工具结果、压缩摘要及普通请求投影不需要目录可写/可创建。真实历史含媒体的读取失败应沿既有缺失/异常处理，不承诺损坏资产恢复；不把实际附件失败悄悄转为纯文本成功。核查 STT、TTS、memory_sync、Worker、TUI/Telegram 是否有相同无条件 I/O 阻断该合同，仅修直接相关路径。不重设 Runtime.submit 布尔语义，不扩大为整个多模态输入 UX 改造（待重试附件 UI 如需改另议）。

## 要创建或修改的文件

src/palbot/media.py、wire.py；必要的直接相关调用方 runtime.py/agent.py/telegram_media.py/stt.py 等须在本卡备注说明具体原因；tests/test_media.py、test_wire.py、test_v1_runtime.py、test_v1_entrypoints.py、test_telegram_media.py 或实际对应模块；本卡、STATE.md、必要 README。

## 验收标准

- [ ] 合成媒体目录被普通文件占用或创建失败时，纯文本从真实持久 Inbox/JSONL 到 fake Responses API 完整回合并收到回复；不能只测 create_multimodal_message。至少覆盖本地和 Telegram 纯文本共享投影，既有文字历史及压缩投影不因无关媒体 I/O 失败。
- [ ] 合法附件实际保存时创建目录，已有资产引用仍可读；实际附件保存失败明确报告、无伪成功；durable 保存、符号链接拒绝、fsync、Telegram 媒体恢复、STT 和多模态格式回归通过。
- [ ] 121–123 累计隔离全量、Ruff、任务一致性、diff 检查通过或诚实记录失败及重跑。各卡独立提交，最后报告 3 个 SHA、全量结果及是否存在实际回归。不触碰正式服务。

每卡运行对应隔离定向回归、Ruff、任务一致性与 diff 检查；三卡全部完成后统一运行隔离全量（不要求每卡重复全量），记录实际失败与限制，禁止隐藏偶发失败：

```sh
sh scripts/test_background_workflow.sh tests
uv run --no-sync --offline --no-env-file ruff check .
uv run --no-sync --offline --no-env-file python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不重构多模态架构、添加媒体数据库或改变文件格式、附件大小策略、历史修复、压缩、记忆及权限协议；不顺手清理旧 Runtime 或改 F4/R1/R2。

## 备注

依据[决定049](../decisions/049-V1工程收口首批故障隔离.md)。本批完成后由 ChatGPT 复审，再确定历史遗留清理卡。
