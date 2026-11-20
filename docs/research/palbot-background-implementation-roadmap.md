# 后台任务完整实施路线与验收映射

## 需求→卡→可验收证据

| 需求/审查遗留 | 主责卡（前卡基础仍有效） | 必须能证明的结果 | 081 测试证据及用户说明 |
| --- | --- | --- | --- |
| task/worker/run分离、交后可跟 | 070、074、075 | reopen后身份相同，新run不同；交付不关闭任务。 | [正常链](../../tests/test_background_workflow.py#L261) · [旧排队接手](../../tests/test_background_workflow.py#L573) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 前台不被长活占住 | 073、074、076 | 阻塞假Worker时另一用户消息仍被秘书处理，无同步回退。 | [满载仍聊天](../../tests/test_background_workflow.py#L261) · [五席实测](../../tests/test_worker_concurrency.py#L104) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 默认任务目录/外部项目绑定 | 070、072、073、076 | 非项目活不落源码树；同Git仓别名/worktree共用席位。 | [Git共同目录](../../tests/test_task_scheduler.py#L38) · [默认任务空间](../../tests/test_task_store.py#L30) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 权限、角色与默认Shell边界 | 072、073、038 | 默认Turbo不套沙箱，缺Seatbelt不拒绝默认Shell；经受控工具伪造投递/跨任务/DB路径失败，本任务报告可写。此断言不覆盖任意Shell目录访问。 | [角色/文件工具](../../tests/test_worker_tools.py) · [默认Shell](../../tests/test_worker_sandbox.py) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 模型client/锁/事件循环不误复用 | 073、074 | 新解释器不走open_runtime、不拿主锁/历史、不另起TG，独立client。 | [新解释器与假端点](../../tests/test_worker_e2e.py#L144) · [握手拒绝](../../tests/test_worker_process.py#L207) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 循环返回不是交付 | 073、074 | 无report正常return、失败、取消均不冒充delivery，调用结果配对。 | [Worker结算及配对](../../tests/test_worker_loop.py#L149) · [真实取消结果](../../tests/test_agent.py#L1563) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| Shell/spool归属和返回 | 073、074 | 后台结果回原run，模型停笔不释放有作业的席位。 | [所属作业回流](../../tests/test_worker_jobs.py#L11) · [持续写仍持席](../../tests/test_worker_concurrency.py#L180) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 结果TTL可靠交接 | 071、073、078 | 跨过旧五分钟仍能核验被引用结果，ACK失败不删。 | [超TTL归属结果](../../tests/test_worker_jobs.py#L24) · [引用清理](../../tests/test_task_retention.py) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| 协作停手与兜底 | 073、074、075 | 普通暂停不kill；未读只显示正在停；强停确认停写才让下班进仓。 | [协作清理](../../tests/test_worker_jobs.py#L53) · [正常停手与回滚](../../tests/test_background_workflow.py#L261) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 父退出/僵尸/组长先死 | 073、078 | 临时Mac夹具中受控后代停写；身份不明不盲kill、不放席位。 | [父退出](../../tests/test_worker_process.py#L332) · [身份及残留写入矩阵](../../tests/test_task_recovery.py) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| 追加和run结束竞态 | 071、075 | 旧版按旧要求标清，新消息仍在原任务，继续才开下一班。 | [正式报告窗口](../../tests/test_task_followups.py#L160) · [无报告结束窗口](../../tests/test_task_followups.py#L290) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| needs_input、精确答复 | 072、074、075 | 原question关联正确；已暂停收到答案只保存。 | [原生引用](../../tests/test_background_workflow.py#L261) · [暂停或收起只存](../../tests/test_worker_e2e.py#L358) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 批准≠普通选择 | 072、075 | 普通文字不能批准；重复/过期/改参数批准都不放行。 | [单次批准](../../tests/test_worker_approvals.py) · [暂停/撤回/过期](../../tests/test_task_control_races.py) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 已知外发前新要求门禁 | 072、075、077 | 同批未开始的已识别外发让出边界，纯读不误停，Shell边界写明。 | [外发门禁与结果配对](../../tests/test_worker_effect_boundary.py#L54) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 五班/第六排队/公平性 | 076 | 满载仍能聊天，队头同仓阻塞不拖其它项目，服务限流只延新开工。 | [五席公平与同仓](../../tests/test_worker_concurrency.py) · [原子认领与限流](../../tests/test_task_scheduler.py#L98) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| checkpoint与交付固定版本 | 071、074、078 | 新文件覆盖/崩溃后旧版仍可读，DB不引用半成品。 | [同班检查点和固定旧版](../../tests/test_task_artifacts.py#L86) · [重启选真实可用版](../../tests/test_task_recovery.py#L135) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| 内部可靠消息和持久ACK | 071、073、075 | 前后崩溃都不丢不重交，消息状态不是“模型已理解”。 | [JSONL同步与DB失败](../../tests/test_task_messages.py#L98) · [报告恢复](../../tests/test_worker_process.py#L292) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| Telegram入站确认/媒体 | 077 | 落盘与游标顺序正确，磁盘满不越过未确认输入，鉴权先于落盘下载。 | [ACK与offset](../../tests/test_telegram_durable_inbox.py#L44) · [磁盘满与媒体](../../tests/test_telegram_durable_inbox.py#L149) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| 秘书重要汇报/忙时排队 | 071、074、077 | 各任务结果问题不串，用户优先；普通进展不触发额外回合。 | [冷却与失败恢复](../../tests/test_worker_monitor.py#L107) · [六任务成果归属](../../tests/test_worker_concurrency.py#L104) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| outbox未知结果/分段文件 | 071、074、077 | 先sending再发，回执丢失不盲重发，部分成功按分段记。 | [前缀成功/后段未知](../../tests/test_telegram_durable_outbox.py#L19) · [文件已发未记回执](../../tests/test_telegram_durable_outbox.py#L55) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| 重启不自动继续/旧消息回放 | 070、073、074、078 | 恢复后模型/工具调用数为0，明确新继续才接原人。 | [重启无模型/工具重放](../../tests/test_task_recovery.py#L266) · [新指令只接一班](../../tests/test_background_workflow.py#L573) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| 历史迁移/旧任务保留清理 | 078、081 | 原main和媒体仍可查，清临时负载不损坏续做证据。 | [账本迁移](../../tests/test_task_migrations.py) · [引用保留](../../tests/test_task_retention.py) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| 当前步骤/近期交流/工具尾部 | 073基础、079完整 | 查询不扫整份JSONL、不唤Worker，有界脱敏，不含内部推理。 | [短锁多班查询](../../tests/test_worker_progress.py#L63) · [公开预览与尾部边界](../../tests/test_worker_progress.py#L118) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 慢/错误循环不误杀 | 079 | 持续正常输出不提醒，同类异常去重只提醒，不自动改计划。 | [指纹耐久去重/解除再提醒](../../tests/test_worker_monitor.py#L69) · [输出正常更新](../../tests/test_worker_progress.py#L118) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| 模型不可用仍能查/强停 | 074基础、077完善、079丰富 | owner任务按钮直接调协调器，旧run按钮不误停新班。 | [模型及媒体受阻仍可控制](../../tests/test_telegram_task_controls.py#L21) · [旧班号失效](../../tests/test_worker_e2e.py#L230) · [日常](../guide/06-background-workflow.md#日常交代和查证) |
| TUI共同历史、不搞复杂混入口 | 080 | viewer仅文件读取、不写修复/不跑模型；原交互TUI仍可独占使用。 | [只读并行查看](../../tests/test_history_viewer.py) · [历史读取](../../tests/test_session_readonly.py) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| 常驻配置稳定与退出 | 已有069、可选082 | 显式路径不靠偶然cwd；不自动装服务，任务恢复规则不变。 | [既有退出回归](../../tests/test_telegram.py) · [082 可选部署](../tasks/task-082.md) · [恢复](../guide/06-background-workflow.md#重启补交接和历史) |
| 不限轮与错误处置 | 已有068、073、079、081 | >50仍能结束/取消，API失败不新造无限重试，轮数与进度可见。 | [秘书超过50轮正常返回](../../tests/test_agent.py#L349) · [Worker不限轮与显式取消](../../tests/test_worker_loop.py) · [重跑](../guide/06-background-workflow.md#重跑离线全链) |
| 自然语言找旧事和选择何时派工 | 070、074、075、081 | 假模型工具决策测程序路径，另列人工对话评估；不把前者冒充理解能力证明。 | [假模型全链及四句交代](../../tests/test_background_workflow.py) · [手测](../guide/06-background-workflow.md#发布前人工检查) |

## 081 实现与验收证据

上方末列回指真实测试和用户步骤。081 的两条新增场景通过生产 `open_runtime`、持久 Telegram 收件和出站、真实临时 Worker 与受管 Shell 验证。前卡故障注入在同一源码基线回归，当前卡和结果见 [task-081](../tasks/task-081.md)。四句日常交代由假模型选择工具，测试程序接线。模型如何找昨天的任务和判断何时派工见[人工检查](../guide/06-background-workflow.md#发布前人工检查)。

| 对应验收 | 实际状态或副作用判据 |
| --- | --- |
| R1、R12 · 四句交代、只读辅助 | [正常链](../../tests/test_background_workflow.py)检查正文、附件顺序、task/sub、轮次与真实格式 reply_to，确保答复不入审批。另用旧代际排队和重复消息证明未授权零执行、新继续只开一班。[080 查看器](../../tests/test_history_viewer.py)验证关闭查看器时假后端仍持锁。 |
| R2 · 三段报告 | [报告边界](../../tests/test_task_artifacts.py)与 [Worker 对账](../../tests/test_worker_process.py)分别断言报告提交前无正式交付、ACK 之后核实停写再补结算且保留暂停/收起、结算之后只补原事件。固定快照同步失败不会返回有效引用。 |
| R3 · 停服 | [五班关停](../../tests/test_worker_concurrency.py)阻塞 Telegram 关闭，检查全部在跑 Worker 先停、排队不启动、账本在交接后最后关闭；[启动竞态](../../tests/test_worker_process.py)确认停止请求与握手交错。 |
| R4 · 可查现场 | [运行进度](../../tests/test_worker_e2e.py)验证等待模型、结束待答、同班保存检查点。[只读查询](../../tests/test_worker_progress.py)对多班采用独立短锁，限定公开预览和 Shell 尾部。 |
| R5 · 入站 ACK 和媒体 | [持久接收](../../tests/test_telegram_durable_inbox.py)记录每次拉取 offset，先后注入库故障，校验 owner 信封和文件失败。[媒体受阻控制](../../tests/test_telegram_task_controls.py)实测独立查看和停当前班，原正文不被当作附件标题。 |
| R6 · 三段输入 | [输入回执](../../tests/test_worker_e2e.py)、[重启恢复](../../tests/test_task_recovery.py)检查历史写入后、模型请求后、工具效果后三处的不同事实，未处理输入在恢复后不入模，已发生副作用不重放。 |
| R7 · 原问题与审批 | [任务竞态](../../tests/test_task_control_races.py)、[工具审批](../../tests/test_worker_approvals.py)分别检查待答/晚到/暂停交错，否决/过期不执行，原任务的合格批准在符合条件的后继班只消费一次。三条继续窗口/批准回归见 [续做测试](../../tests/test_task_followups.py) 与任务竞态。 |
| R8 · 双图、检查点、旧版 | [正常链](../../tests/test_background_workflow.py)对真实相册入口的顺序和 Worker 模型收到的图像字节、两次交付和重发旧版比对。[078 级联回退](../../tests/test_task_recovery.py)核对详情、`checkpoint_id`、真实 Worker 的固定副本，并核对指定旧版。 |
| R9、R11 · Shell 边界与席位 | [默认 Turbo/无沙箱](../../tests/test_worker_sandbox.py)下无害 Shell 可运行，伪造任务和不属本班作业被拒绝。[所属作业](../../tests/test_worker_jobs.py)与[父进程及组身份夹具](../../tests/test_task_recovery.py)核实强停、未确认停写和组长先退；[并发](../../tests/test_worker_concurrency.py)核实实际写盘的旧作业挡同仓、其他仓可进。 |
| R10 · 冷却、去重与外发 | [监控](../../tests/test_worker_monitor.py)验证同类提醒耐久去重、解除后再出现才提醒、五次额度后推进假时钟 60 秒、无需新输入、普通 note 不触发额外轮。[outbox](../../tests/test_telegram_durable_outbox.py)检查分段成功前缀和 unknown 在恢复后不盲发。 |
| R13 · 部署配置 | [082](../tasks/task-082.md)记录可选部署范围，保留原配置入口。081 不做服务安装或部署配置变更。 |
