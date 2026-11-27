---
id: task-102
title: 共享压缩引擎、安全切分与双角色 Prompt
status: done
depends_on: [task-101]
created: 2026-11-27
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

闭合边界可以定位安全切点，还需要将原文、滚动摘要和当前请求分开。切分必须保留约 20K 近期原文、完整工具批次与本次已知待处理输入；模型总结失败时应继续使用旧投影。

## 参考的 OSS 实现

- 本机 Pi `8d94085` 的 `packages/coding-agent/src/core/compaction/compaction.ts` 中 `findCutPoint` 按近期预算保留尾部，本机 OpenClaw `ef006253e` 的 `packages/agent-core/src/harness/compaction/summary-checkpoint-prompt.ts` 支持滚动摘要与长回合前缀。
- 本机 Letta `5ea8ffc` 的 `compaction-prompt-patterns.md` 提供陪伴模板，Hermes `04be1bc0` 的 `agent/context_compressor.py::_build_summary_prompt` 提供工作交接参考。实现使用决定 044 中的原版双 Prompt。 [文件与行号](../research/context-compaction-v1-review-20261127.md#oss-对照和验证范围)

## 如何做（技术实现）

1. 从原文尾部按完整响应组估算约 20K，整组向前扩。保留最后完整组及开口尾部。切点严格向前推进，保留原顺序、配对和多模态整项。若本步入口给出的稳定消息 ID 会被切掉，前移到安全边界或放弃。估算仅在压缩路径使用，材料与预算忽略密文和 base64，图片用粗略预算，音频用已有转写或占位。
2. 流式摘要使用当前配置的模型和 SDK，instructions 放原版角色 Prompt，结构化数据放上一份摘要、逐出原文、必要的近期参考。保留中断事实、引用原文与来源，旧附件用已有信息，复用凭据脱敏和现有取消机制。无业务工具；关闭 SDK 自动重试，不写普通 UI、历史和用量。
3. 检查终止快照、正文和正向空间收益。拒答、截断、工具项、空输出、无收益等按失败处理。通过时只追加一条检查点，耐久写入后才更新投影和清空用量。写入结果不确定沿用 101 的会话故障处理。请求投影在普通 merge/wire 之后插入最新合成 user 摘要。

## 要创建或修改的文件

- 新增 `src/palbot/compaction.py`、`src/palbot/prompts/secretary_compaction.md`、`src/palbot/prompts/worker_compaction.md`。根据实际资源打包结果，必要时小改 `pyproject.toml`；必要时复用/调整 `session.py`、`wire.py` 的已有入口。
- 新增 `tests/test_compaction.py`，需要时补下列相关测试。同步本卡和 `STATE.md`。

## 验收标准

- [x] 最近三组分别为 5K、7K、9K 时保留约 21K。用整批多工具、重复/缺失/逆序或跨切点工具 ID、巨大末组等夹具验证安全边界和无合法点行为。
- [x] 已在靠前位置的当前消息 ID 能使切点前移或本次放弃。不为切分读数据库、不引入历史交付跟踪。
- [x] 假模型核对双 Prompt、独立请求、无业务工具、取消和脱敏；中断、引用、图片及音频引用在摘要材料中保留必要事实，无二次 ASR、原始附件负载或密文。拒答、截断、空摘要、工具项、无收益不发布候选。
- [x] 两次压缩后请求的首条 `role=user` 是最新摘要，原文和稳定 Inbox ID 保持，重启得到同一投影。近期多模态、stale reasoning 和正常真人输入合并/时间标注沿用原行为。安装包能从任意 cwd 读取双 Prompt。

```sh
uv run pytest tests/test_compaction.py tests/test_session_compaction.py tests/test_wire.py tests/test_wire_multimodal.py
uv run ruff check .
uv run python scripts/check_tasks.py
git diff --check
```

## 不要做的事

本卡不启用生产触发，不引入 tokenizer、压缩专用供应商或模型配置、递归分段、凭据识别框架、长期记忆或相关接口。

## 备注

- [决定 044](../decisions/044-上下文压缩与空闲Dream.md) §2、§4–5。2026-11-27 定向 62 项通过，ruff、任务一致性和差异检查通过。离线构建 wheel 并从任意工作目录读取两套 Prompt 成功。
- 本卡回归包含 `test_wire.py`。把 101 已确认的基线行序断言收窄为固定时间说明在系统提示中恰好出现一次，保留无动态时钟断言，适配既有语音说明。
