---
id: task-110
title: MIRIX 长期记忆端到端验收与调参
status: done
depends_on: [task-109]
created: 2026-11-28
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

需要确认真实收益、延迟及写读闭环，而非以设计或模拟测试代替运行效果。

## 参考的 OSS 实现

复用 task-106 固定版本 MIRIX 合同、Codex 第一轮报告 §验证记录；DeepSeek Harness `4b399c39a6` 的跨会话写读对照，OpenClaw 的前台等待与来源经验。

证据与适用范围：[审查收口](../research/palbot-mirix-memory-v1-review-resolution.md)、[Codex 第一轮报告](../research/palbot-mirix-memory-v1-independent-review.md)、[详细设计 r2](../research/palbot-mirix-memory-v1.md)。

## 如何做（技术实现）

- 合成会话 A 写入跨日期偏好、项目决策、更正、图片、转写、工具、Worker 汇报；通过 8K/压缩触发写入。在重启或清除短期 Context 后 B 检索，以证据验证长期记忆实际有效。
- 用相同材料比较 Graph-only、Graph+Embedding、再加 BM25；graph-off 对照用独立索引，避免混淆写入差异。默认 graph-on 不变。记录召回、噪声、引用、时态、token/缓存、Query 与检索耗时、首响、add 耗时与积压；测中转强制工具及临时 wire 角色。
- 服务断开、模型错误、压缩中提取、取消/插话、重启恢复实测；核对 procedural 不写入/不暴露，Core 全量、隐私配置及远端模型范围。按观察调整现有预算/开关，不新增机制。

## 要创建或修改的文件

`docs/testing.md`、`docs/deployment/mirix-local.md`、新增 `docs/research/palbot-mirix-memory-v1-validation.md`、相关测试（按实际证据补最小修复并先限定卡范围）、本卡与 STATE。

## 验收标准

- [x] 合成跨重启或压缩的对照至少一条记忆真实写读成功；日期、来源、转写正确；不把 processed 本身当质量证明。
- [x] TUI/Telegram、Worker、压缩与记忆禁用路径回归通过；MIRIX 断开秘书仍正常。
- [x] 有真实延迟、缓存和召回对照记录，明确失败与未验收项；是否调整被动检索/BM25 交用户基于结果决定。
- [x] 全量 pytest、ruff、任务一致性检查；不能把隔离假客户端通过写成真实部署通过。

```sh
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

不自动触发 AutoDream、不回填旧历史、不为了单次评估增加复杂过滤/评分算法。

## 备注

依据[决定 045](../decisions/045-秘书长期记忆接入MIRIX.md)。用户已明确本轮架构取舍；本机核对编号及当前工作树后按 AGENTS.md 一次认领一张卡。实际测试结果尚未产生；不得提前勾选验收项。

全量首轮发现旧生产入口测试和 Worker/Shell 夹具都按既有零参数合同替换 `load_config`。验证修复仅涉及 `src/palbot/config.py`、`src/palbot/runtime.py` 与 `tests/test_config.py`，保留零参数调用，并在构造 Runtime 或启动工具前从继承环境移出 MIRIX 凭据。

真实混合材料批次在 MIRIX 内执行约 185 秒，超过 180 秒的初始后台读超时。按本卡调参范围调整 `src/palbot/memory.py` 的单次 add 超时至 300 秒，并用原 sidecar 重启恢复。前台检索预算独立。

2026-11-28 完成。隔离全量 1053 项通过，ruff、任务一致性与差异检查通过。真实隔离服务完成压缩触发、丢回执后重启恢复、跨会话更正召回、图片/缓存转写/Worker 来源、主动工具配对和服务断开。自动召回等待分别是 21.702 秒与 7.391 秒，保留决定 045 的默认值及开关。图中合并的交流条目正文保留两天的事实时间，结构化时间过滤未验收。对照、用量和边界见 [V1 验收](../research/palbot-mirix-memory-v1-validation.md)。按交接范围在研究索引补验收入口。
