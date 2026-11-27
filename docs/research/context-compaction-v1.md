# PalBot 上下文压缩 V1：OSS 对照与证据

- 调研日期：2026-11-27
- PalBot 基线：`ee9476adae3f233a7af6d1ce1271f822269934a4`
- 用途：支持 [决定 044](../decisions/044-上下文压缩与空闲Dream.md) 及 task-101～104 的审查。
- 证据分为评审包的固定远程版本和本地审查。下文保留原包的远程提交定位；七个精确远程提交在本机 clone 中都找不到对象。审查核对的本机版本、位置和 13 仓对照见[本地复查](context-compaction-v1-review-20261127.md#oss-对照和验证范围)。真实服务未实测。

## 一、Pi：JSONL checkpoint、滚动摘要与安全切分

- 仓库：`earendil-works/pi`，commit `e11e983c62107ebe6bebf1fe9cd0ca0966897808`。
- 本机参考：`/Users/zzp/zzp/oss-ref/` 下的 Pi 项目。
- [session-manager.ts](https://github.com/earendil-works/pi/blob/e11e983c62107ebe6bebf1fe9cd0ca0966897808/packages/coding-agent/src/core/session-manager.ts#L91-L99)：`CompactionEntry` 含 `firstKeptEntryId`。同文件 `getLatestCompactionEntry`（372 起）、投影逻辑（473–503 附近）、`buildSessionContext`（579 起）、`appendCompaction`（1283 起）共同构成保留尾部的 checkpoint 机制。事实：append 的记录保存定位标识，恢复按保留起点构建有效历史，原始记录不必重写。Pi 支持分支，PalBot 不需要。
- [compaction.ts](https://github.com/earendil-works/pi/blob/e11e983c62107ebe6bebf1fe9cd0ca0966897808/packages/coding-agent/src/core/compaction/compaction.ts#L123-L130)：默认 `keepRecentTokens: 20000`；`findCutPoint`（433–474 起）按尾部预算选安全边界；生成摘要（644–716 附近）支持 previousSummary。
- 同文件 `estimateContextTokens`（196–223）在有真实 usage 的情况下使用 usage + 后续粗估；`estimateProjectedContextTokens`（226–261）在后续 compaction/context edit 使锚点失效时回退估算；`estimateTokens`（298 起）基于内容和字符计数。
- 适配：采用同 JSONL 内追加 checkpoint、定位原始尾部、迭代摘要；PalBot 的 Responses output item + 工具结果不是 Pi 消息对象，不能复制其 cut 算法。PalBot 直接在自己控制的成功响应边界追加元数据，按完整组切。保留 20K 是软预算。
- 未验证：Pi 实际持久化性能、崩溃恢复实现及真实 token 误差；不以此宣称 PalBot 的 JSONL 能够快速随机访问。V1 不新增索引。

## 二、Codex：真实 usage 锚点与模型可见内容估算

- 仓库：`openai/codex`，commit `afe555b9d3e95b4f58b247212565070f1555bc5d`。
- 本机参考：`/Users/zzp/zzp/oss-ref/` 下的 Codex 项目。
- [context_manager/history.rs](https://github.com/openai/codex/blob/afe555b9d3e95b4f58b247212565070f1555bc5d/codex-rs/core/src/context_manager/history.rs#L1290-L1334)：`get_total_token_usage` 使用最近真实 usage 与未上报增量；`estimated_tokens_since_last_usage` 对后续项估算；`normalize_history` 同时关注调用与结果配对及多模态适配。
- [同文件估算部分](https://github.com/openai/codex/blob/afe555b9d3e95b4f58b247212565070f1555bc5d/codex-rs/core/src/context_manager/history.rs#L1449-L1500)：`estimate_item_token_count_with_audio` 对模型可见字节作粗估；图片成本单独处理，不直接计 base64。其 4 bytes/token 启发值不是精确 tokenizer。
- 适配：日常使用 API 返回 input+output（非累计回合成本），仅切分时粗估 UTF-8 字节与多模态开销。这是 PalBot 为简洁作出的取舍，不是 Codex 算法的完整复现。Codex 会估算未上报增量；PalBot 明确接受滞后。
- 未验证：用户截图的具体闭源桌面界面如何计算窗口、展示刷新时机；不将截图直接等同开源 TUI。1M 为 PalBot 用户假设，并非由 Codex 源码证实。

## 三、OpenCode：估算锚点、局部上下文与工具结果

- 仓库：`anomalyco/opencode`，dev commit `2b8f912c8623a79688e236aa94d1e384fac3a325`。
- 本机参考：`/Users/zzp/zzp/oss-ref/` 下的 OpenCode 项目。
- [compaction.ts](https://github.com/anomalyco/opencode/blob/2b8f912c8623a79688e236aa94d1e384fac3a325/packages/core/src/session/compaction.ts#L1178-L1202)：`estimatePrompt` 定位最近含真实 usage 的 assistant；该响应的 output 已在锚点中，后续本地工具结果没有，因此另估未测消息。代码同时处理 cache read/write 与 reasoning 的统计口径。
- [触发与 checkpoint 说明](https://github.com/anomalyco/opencode/blob/2b8f912c8623a79688e236aa94d1e384fac3a325/packages/core/src/session/compaction.ts#L466-L496)：`due` 基于估算判断，刚完成压缩时不立刻再次触发；后续请求以 user checkpoint 开始。`splitConversation`（1064 起）保留尾部对应 ID。
- 适配：成功压缩后旧 usage 失效；合成 user 摘要作为历史前缀；接受 PalBot 不进行日常增量估算的差异。不直接照搬 OpenCode 供应商特定 cache 统计公式，Responses API 的 input 已含 cached tokens。
- 未验证：OpenCode V2 数据库与其全部后端路径，不将之作为本期存储迁移依据。

## 四、Letta：三种陪伴型 Prompt，不是同一个默认实现

- 仓库：`letta-ai/letta-code`，commit `4d5928b1d0c80790cca0de1a57745c7268ea157c`。
- 本机参考：`/Users/zzp/zzp/oss-ref/letta-code`。
- [compaction-prompt-patterns.md](https://github.com/letta-ai/letta-code/blob/4d5928b1d0c80790cca0de1a57745c7268ea157c/src/skills/builtin/self-configuration/references/compaction-prompt-patterns.md#L31-L106)：官方自配置参考文档，明确用于定制 compaction_settings.prompt。31–58 为陪伴连续性版本（目标、反复话题、交流经历、重要细节、语气、反馈、情感语境、检索提示，500 词）；61–82 为陪伴兼工作交接版本（更强调任务状态、错误修复，500 词）；85–106 为精简陪伴版（300 词）。109 起提供调优建议。
- 适配：秘书不围绕单一任务筛选，保留多主题交流、用户反馈、共同经历、未完成承诺、指代及恢复线索。用户信息未来更多进入画像/记忆库；V1 未接入，不能假定已迁移。工作细节可由 Worker 文档承担，仍需保留相关语境。PalBot 不要求八个章节、500 词或模型主观情绪。
- 证据边界：这是官方自定义模板示例，不证明所有 Letta 产品默认使用，更不证明陪伴效果最优。长期记忆提取提示词可借鉴但本期不开发。

## 五、Nanobot：信息保留与允许重复

- 仓库：`HKUDS/nanobot`，commit `8d3a1ba6b65a515840fdd27fdef87005ed3a48a0`。
- 本机参考：`/Users/zzp/zzp/oss-ref/` 下 nanobot。
- [consolidator_archive.md](https://github.com/HKUDS/nanobot/blob/8d3a1ba6b65a515840fdd27fdef87005ed3a48a0/nanobot/templates/agent/consolidator_archive.md#L5-L43)：5–9 合并规则明确允许保留对当前连续性仍有用的已入长期记忆的事实；11 起保留工作状态；23 起 SNIP 筛选（信号、新颖、重要、持久）；生命周期标签区分稳定、耐久、临时、纠正。
- 适配：允许必要重复、明确纠正优先、当前连续性与长期存储不是互斥；不复制两周持久性门槛、不引入生命周期标签。此前公开调研发现其 Dream/记忆分层思路值得关注，但本轮未再次逐行验证 Dream 调度源码，不作为本期时序实现依据。

## 六、Hermes：滚动更新、失败处理、压缩与隐私

- 仓库：`NousResearch/hermes-agent`，commit `1d15aad1dfa8e9e5fcbd2082cad5666a0907a07d`。
- 本机参考：`/Users/zzp/zzp/oss-ref/` 下 Hermes Agent。
- [context_compressor.py](https://github.com/NousResearch/hermes-agent/blob/1d15aad1dfa8e9e5fcbd2082cad5666a0907a07d/agent/context_compressor.py#L3669-L3810)：`_build_summary_prompt` 将规则和历史数据置于不同消息角色，支持首次与迭代摘要；`_summary_template_sections` 任务导向结构强调进度、约束、错误、技术决策、待解问题、关键上下文与未证实假设。此前调研已读其具体规则，本轮核实函数位置。
- [失败处理](https://github.com/NousResearch/hermes-agent/blob/1d15aad1dfa8e9e5fcbd2082cad5666a0907a07d/agent/context_compressor.py#L3810-L3910)：`_on_summary_failure` 对不同故障分类并可能回退、冷却；1045 附近常量为 600 秒的无辅助供应商冷却。PalBot 不复刻 Hermes 的完整错误分类；只采用有限重试、monotonic 冷却、失败保护原历史的原则。
- 适配：Worker Prompt 借鉴工程交接；秘书 Prompt 不以 coding 任务为主；分离事实与推测，保护凭据。5 分钟是 PalBot 建议值，不是 Hermes 默认值。
- 未验证：Hermes 具体所有 fallback 路径、真实故障与降级效果。不能以其实现证明 PalBot 任何一次普通文件追加都是事务原子。

## 七、OpenClaw：迭代摘要及长回合前缀

- 仓库：`openclaw/openclaw`，commit `bfc254339d38e55715db0f60d5a00540d30b6085`。
- 本机参考：`/Users/zzp/zzp/oss-ref/` 下 OpenClaw。
- [summary-checkpoint-prompt.ts](https://github.com/openclaw/openclaw/blob/bfc254339d38e55715db0f60d5a00540d30b6085/packages/agent-core/src/harness/compaction/summary-checkpoint-prompt.ts#L33-L116)：33 起首次摘要、47 起增量更新、67 起超长单回合前缀摘要、83 起 `prepareCompactionSummaryRequest` 选择提示词与输出预算。事实：默认结构是任务交接，支持前缀压缩与定制，不是专门陪伴模板。
- 适配：滚动合并旧摘要，长 Worker 回合允许在安全响应组之间压缩；不直接复刻模板。此前调研的 memory flush（[官方文档](https://docs.openclaw.ai/concepts/compaction)）支持压缩前记忆整理思路，但本轮未固定版本再核实完整调用链，本期不引入此功能。

## 八、PalBot 本地约束与证据回看

固定基线源码：[session.py](https://github.com/zzp-elio/PalBot/blob/ee9476adae3f233a7af6d1ce1271f822269934a4/src/palbot/session.py#L59-L144)、[agent.py](https://github.com/zzp-elio/PalBot/blob/ee9476adae3f233a7af6d1ce1271f822269934a4/src/palbot/agent.py#L845-L1055)、[stream.py](https://github.com/zzp-elio/PalBot/blob/ee9476adae3f233a7af6d1ce1271f822269934a4/src/palbot/stream.py#L260-L282)、[runtime.py](https://github.com/zzp-elio/PalBot/blob/ee9476adae3f233a7af6d1ce1271f822269934a4/src/palbot/runtime.py#L493-L636)、[worker_main.py](https://github.com/zzp-elio/PalBot/blob/ee9476adae3f233a7af6d1ce1271f822269934a4/src/palbot/worker_main.py#L118-L190)、[task_messages.py](https://github.com/zzp-elio/PalBot/blob/ee9476adae3f233a7af6d1ce1271f822269934a4/src/palbot/task_messages.py#L184-L287)、[wire.py](https://github.com/zzp-elio/PalBot/blob/ee9476adae3f233a7af6d1ce1271f822269934a4/src/palbot/wire.py#L238-L336)。

- `append_durable_item` 在锁内全量扫描按 message_id 检查重复，现阶段即使优化 checkpoint 查找也不会消除所有存储开销。原文不能复制进标记后。
- `load_history` 会修复孤儿 call，`read_history_readonly` 有坏行统计；新增 metadata 必须被两个路径正确识别，不改变原始 item 的含义。
- `response.completed` 后顺序提交 done_items，之后才执行工具，所有输出之后才 drain steer。由程序产生 boundary 比猜测历史类型更可靠。
- Worker 本班临时 user 运行信息不落盘，直接按 history 内存下标持久化会失配，需分离动态上下文。
- `_pending_v1()` 有冷却筛选，`AgentInbox.pending` 会跳过准备中的消息，空结果不代表真的空闲；Dream 应使用收件人范围内未完消息状态。
- 当前 stream 仅保存输入和缓存 usage；输出 usage 与有效性需补。最近 usage 是测量值，不是下一请求精确 token 数。超长工具结果已有落盘预览（决定 020）；多个工具结果仍可能累积，保留上下文超限兜底。

## 九、本地单用户 V1 的取舍

Pi 的 checkpoint 证明可以使用稳定引用和原文后缀。PalBot 另外需要处理本地写入结果不确定；写入闸门和重启已能恢复坐标。相比 DSH 的表面事件流、Comma 的提交栅栏，PalBot 的单会话执行者不需要引入额外的提交协议。 [本地版本与反例](context-compaction-v1-review-20261127.md)

Codex、OpenCode 的完整方案会估计真实用量之后的增量，PalBot 只保留真实用量锚点，接受下一请求大小的滞后。没有安全切点或材料本身过大时保留原文并按策略报错；Letta 和 OpenCode 的多级降级暂留作后续证据。

OpenMausBot 和 open-duet 展示了等待、让行和时限的不同选择。PalBot 当前让 Dream 与普通请求靠 Inbox 串行；第一次失败再检查来信，减少无谓重试。原文保留与当前步骤已有 ID 足以覆盖 V1 主要场景，未被该步骤观察到的早期位置来信仍有风险。候选比较只需保证真实收到完整响应组，异常走已有中断路径。 [修订后的决定](../decisions/044-上下文压缩与空闲Dream.md)
