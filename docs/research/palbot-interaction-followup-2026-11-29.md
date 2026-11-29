# PalBot 真实使用反馈：显式记忆、按需召回与 Commentary

2026-11-29（北京时间）。PalBot 基线 [e811177](https://github.com/zzp-elio/PalBot/commit/e8111777096a96542974012c951e2811c9389103)，MIRIX 固定版本 [9077e4b](https://github.com/Mirix-AI/MIRIX/tree/9077e4b229dd8f61c5703b431a97788c6b61acfb)。本轮依据用户反馈和远端源码只读核对，未运行测试、未访问正式记忆库或本机 oss-ref。

## 源码证据与取舍

- PalBot [memory.py:190–205](../../src/palbot/memory.py#L190-L205) 的 MemoryClient.add 使用 POST /memory/add_sync、固定 owner/meta_agent 和 conversation，收到 processed 才返回；[memory_sync.py:305–364](../../src/palbot/memory_sync.py#L305-L364) 按 Target/EOF 和 8K 检查、顺序读取。MIRIX [rest_api.py:2333–2390](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py#L2333-L2390) 接受非空 messages；[2980–3068](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py#L2980-L3068) 运行 Meta agent 后返回 processed 和 warnings。已有[V1设计](palbot-mirix-memory-v1.md)及[验收](palbot-mirix-memory-v1-validation.md)说明正常回执不是完备提取保证。显式记忆复用同一薄适配与现有后台线程；无需等待普通阈值或直接写数据库。不假设同一 Meta Agent 并发安全。
- PalBot [memory.py:47–52,405–440](../../src/palbot/memory.py#L405-L440) 的辅助调用强制 search_memory；[tools.py:1537–1549](../../src/palbot/tools.py#L1537-L1549) 只收 query。复用现有单次规划调用，扩展为 search/skip 两种合法决策，无需再调用判断模型。V1 验收中自动等待 7.391s、21.702s 为单次样本，不是总体平均。跳过仅节省实际检索，不消除规划延迟；不预先承诺性能收益。
- PalBot [runtime.py:868–871](../../src/palbot/runtime.py#L868-L871) 把完整正文与 phase 传给 view.text，commentary 不计入 final_text；[stream.py:235–267](../../src/palbot/stream.py#L235-L267) 在 output_item.done 按槽位交付完整 message；[telegram.py:211–225,640–694](../../src/palbot/telegram.py#L211-L225) 未注册 text 回调，却已有有限 FIFO 和发送路径。补薄入口，复用原生 phase，不转发 reasoning 或逐 delta；保留 send_user_message。适用的既有 OSS 对照：[task-060](../tasks/task-060.md) 与[决定025](../decisions/025-回合中途正文工具不复制历史消息.md)（Codex persistent_mode.md/user_messaging.rs 中途正文与最终答复分离；此处不是复制该工具的同步回执合同）。
- MIRIX [rest_api.py:5867–6128](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/mirix/server/rest_api.py#L5867-L6128) GET /memory/components 按 user_id/memory_type/limit 返回各组件 total_count 与 items；Core 列表仍受内部读取限制，Vault 含 secret_value，不能无筛选公开结果。Neo4j V7Anchor/V7Fact 另用只读查询。开发者按正式配置在本机查看即可，暂不开发管理 UI；不清空真实历史或故意触发大压缩。

本轮优先修 Telegram，再显式记忆，最后按需召回。既有 OSS 证据不足的实现细节（特别是后台提交生命周期和中转工具 schema 支持）由本机 Codex 在认领前核实适用的 oss-ref 项目及固定版本，补证据到本页；若与批准的轻量合同冲突，先说明再改，不冒充已检查本地源码。
