---
id: task-090
title: 多源进度证据与秘书跨工具主管说明收口
status: done
depends_on: [task-089]
created: 2026-11-24
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

按用户t1195保留进度软约定、真实目录和本Task公开JSONL只读兜底，按t1196–1199完善秘书跨工具使用说明。t1203已删除目录重绑和多job聚合，不把用户指出的局限自动扩大为新的进度系统。依据[设计§0、§6.5–6.7](../PalBot-Worker-Workspace-and-Secretary-Control-Design.md)及[041](../decisions/041-秘书工作环境需求溯源与精简.md)；必须等精简后的089完成并经Mika审查，先读其真实接口。

## 参考的 OSS 实现

复用[四项目控制流程核查](../research/task-067-oss-control-flows.md)的版本、绝对路径和原文证据，不重复全仓调研；参考根 `/Users/zzp/zzp/oss-ref/` 只读：
- OpenMausBot `7117517`：OM2/OM3 的 validate/canStart→run、OM1/OM4 的原任务追加与结果回接；借鉴执行事实与主管处理分层，不照搬其恢复状态。
- Comma `66ab3dc`：CM1/CM2 的前台组织与执行分工；不引入其额外调度层。
- OpenClaw `f77032845`：`docs/tools/subagents/tool-reference.md:260–300,510–545`（OC2/OC3），受理、投递与完成不同；不能把回执说成已完成。
- Hermes `1fcc57e6`：`tools/delegate_tool.py:552–668`（HE1/HE2），明确派生/控制的参数和返回；不照搬线程池、同步回退或恢复框架。
只复用这些已核实机制；两类目录和秘书初始化正文是本项目已讨论的产品选择，不伪称上述项目都有同样接口。

## 如何做（技术实现）

### 保留现有进度与输出边界，补用户明确提出的只读兜底

- get_task原task_id/include_recent/include_output及默认false不变；程序提供真实班次/待处理指令、内存活动、可选进度文件和最终正文。缺PROGRESS不失败、不补文件；秘书可按真实workspace查已有进度/产物/diff，没有统一格式也正常。
- 保留task_dir/workspace_path，按实际Runtime历史根与Task/sub_id派生可信history_path供本Task查询，不让模型猜或拼其他会话路径。文件尚未创建如实说明，不失败；不新增DB列/表、工具、history服务。
- 精确本Task会话只读，按需取有限公开片段，复用现有公开记录格式/脱敏；不读reasoning/加密内容，不写/删/修补会话，不调用可能修历史的load_history，不为这点造通用历史平台。
- 尾部不完整行忽略；同Worker历史可跨run，结合已有时间/输入/结果判断，不假定每行都有run_id。模型完整响应/工具结束才落相应记录，长请求/Shell可能很久无新增；不当心跳/百分比，不自动判死或恢复。
- **不扩get_task多job聚合，不新增running_jobs[].output_tail**。include_output继续只有既有单项有界尾部；说明它看不全所有后台job。秘书通用job工具不越owner，需要更多情况让Worker自己查并回报，不造跨owner查询/kill接口。

### 收口三层说明，不能只加口号

- system讲秘书主动检查/补材料/提醒/原目录续做与结果接手；工具description讲具体效果及何时不用；schema全部字段含义/填法/默认/可选准确一致。预计五任务工具15字段（原13+两正文），以精简后的实际注册为准，send无repo_path，不造返回字段的输入协议。
- 核对串用read_file/write_file/edit_file/run_shell的真实参数、cwd/范围与边界，不全仓重写无关工具。例子2–3个完整正常场景，说明实际目录→查证据→补材料/send→结果被处理，不机械规定每次先查、全扫描或频繁轮询。
- 保留可信ID、send执行授权、仅记会话不send、中间状态不逐条推送、queued/stopping/自然completed与求助的准确解释；通知/历史不产生新用户授权，Bash可检查成果但不能改任务账本冒充执行控制。
- 捕获两入口共享Runtime的实际秘书instructions/schema，用假渠道即可；Worker/无任务工具分支不误装秘书能力。静态/假模型通过不保证真实NLU学会主管判断。

## 要创建或修改的文件

- tasks.py、必要worker_runtime.py/v1_runtime.py：真实history_path来源及现有查询准确说明；不扩jobs聚合/新watcher。
- tools.py、必要security.py/tool_context.py和可复用公开会话格式化小函数：精确历史只读与有界公开视图，不改通用历史写入协议或做权限平台。
- agent.py及相关工具描述/schema；变化相关tests/test_task_tool_guidance.py、agent/tools/runtime/session/权限只读分支测试；复用已有夹具。
- 本卡与STATE状态、必要用法文档。不需要新长设计或额外新卡。

## 验收标准

- [x] get缺进度/历史暂未创建仍给真实任务事实和路径，不自动初始化或改用户目录；两查询开关及既有单项输出格式保持，没有多job新协议。
- [x] 合成JSONL只读有界输出公开消息/调用/结果，处理半行/跨run，不输出隐藏推理/加密内容、不修写历史、不因文件不增长自动重启；不能访问未登记的其他会话路径。
- [x] 实际模型请求收到三层一致说明与全部真实字段，send无换目录参数/例子；书记已装/未装任务工具及Worker角色边界正确，不用硬词大全冒充工作流。
- [x] 在原目录复用前卡闭环证据，补必要假模型/真实临时工具串联：get→查进度/成果或公开会话→按需补材料→send→run_result秘书处理；不为凑数重跑完整理论故障矩阵。
- [x] owner/权限/工具配对/Inbox与必要停止相关回归保留；交付明确真实NLU/TG/用户终端/部署未验，不自动实际试用或切换。

### 测试边界

只做变化相关隔离回归、ruff、`uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py`和`git diff --check`，不机械全量。使用既有uv、白名单公开源/资源（含builtin skill）临时副本及独立HOME/DB/历史，假模型/渠道，受控临时Worker/Shell设时限finally清理。不安装依赖，不读真实秘密/用户技能/日志会话任务库/assert，不碰运行实例。不把假模型接线当真实NLU验证。

## 不要做的事

保留现五表/五秘书任务工具、统一Inbox、稳定Worker进程、SharedShellJobs唯一执行管理者、五席/同Task/同工作区互斥、停写确认和任务级重启。不得新增迁移、Outbox、请求级恢复/重放、自动重试/巡检器、复杂材料许可、额外沙箱、一次性助手或隐式轮数限制。不强制result.md，不以文档格式阻断执行/求助。不改未涉及的R2/旧卡正文，不扩大为全局权限或提示工程平台。

保护所有既有dirty、未跟踪规划和index；不读写assert/、.env/真实配置秘密、用户技能、真实日志/会话/任务库，不操作现有实例。只使用现有uv环境的白名单源码/公开资源临时副本，独立HOME/DB/历史，离线假模型/渠道；受控临时Worker/Shell设时限并finally清理，仅核对自建PID。不安装依赖、不启动真实模型/TG/Bot、不部署/切库。

## 备注

2026-11-25（Asia/Shanghai）：按t1203精简计划，status仍todo；历史卡里多job聚合、重绑验收和16字段要求已撤掉。当前只是改卡，未实施090。

本卡完成记录必须区分“旧范围开发声明”和“本次精简后实际测试”；写真实变更、接口、命令及pass/fail/skip、未测事项和进程清理，完成交Mika审查，不commit/push、不自动下一卡或启动Codex。保留所有无关dirty/index，不整卡回滚，不reset/rewrite088提交。

已按用户授权认领，HEAD 与 089 审查交接基线 `f640d77f7bd036fbdf1fc2d0f6a4b5f923147ec0` 一致。原工作区、未跟踪规划和索引已留存核对快照。实际 Runtime 在 `runtime.py`，用于给监督器和查询提供同一历史根。`task_store.py` 仅复用现有 sub_id 唯一索引核实历史文件归属。复用 `session.py` 的记录解析和 089 主管闭环及两入口测试。

### 执行记录

- `get_task` 新增任务级回执 `history_path` 和 `history_available`。路径由 Runtime 与监督器共用的实际历史根和账本中的 `sub_id` 派生，已测自定义根。查询只核实普通文件是否可打开，缺文件返回路径与 false，仍给出原任务事实。保留长 final 截断时的班次级 `history_path` 兼容回执，并使其指向同一路径。两查询开关、进度和 final 预览以及现有单项作业输出语义沿用。
- 秘书用 `read_file` 读取精确的已登记 Worker 路径。普通文件视图与权限模式沿用。公开会话查看从最近 64 KiB 的文件尾段取完整记录，每页最多 20 条，每条最多 400 字符。offset 从最新公开记录数起，页内按记录先后展示，下一页仍限于尾段。仅呈现消息正文、工具调用及公开参数、工具结果与配对线索，沿用脱敏。忽略半行、坏行、推理和加密字段。跨班次结合时间和班次事实判断。检查前后文件指纹一致，未调用历史加载修补路径。
- 访问例外只用于 `read_file` 的公开视图。文件工具拒绝未登记路径、旧根和链接别名。底层只读打开拒绝符号链接、硬链接和非普通文件。写入、编辑、Shell 显式路径和原文件投递均未获得例外。manual 与沙箱仍生效，Shell 沿原审批和沙箱规则核对业务文件。
- 假客户端在 TUI 本地回合和 Telegram 适配器均捕获了实际 instructions 与 schema。五个任务工具仍有 15 个输入字段，Worker 与无任务工具回合没有公开历史说明。临时 Worker 两班复用了固定目录和自定义历史根。秘书从 `get_task` 获取路径，读会话和草稿，补写并修订材料，经真实临时 Shell 核对，续原任务，再读跨两班记录与产物并接手第二条 `run_result`。088 的初始化/缺文档回归、089 的原目录续做、现有停止、Inbox 和作业属主回归通过。

本次最终隔离定向回归 **354 通过、0 失败、0 跳过**，52.54 秒。3 条警告来自既有假 Telegram 限流用例的 PTB 类型弃用提示。较早的会话/文件权限专项 39 通过、0 失败、0 跳过，计入重叠验证。首次 ruff 发现两处新增长行，换行后通过。

```sh
sh scripts/test_background_workflow.sh tests/test_session_readonly.py tests/test_tools.py
sh scripts/test_background_workflow.sh tests/test_agent.py tests/test_history_viewer.py \
  tests/test_security.py tests/test_session.py tests/test_session_readonly.py tests/test_skills.py \
  tests/test_task_scheduler.py tests/test_task_tool_guidance.py tests/test_tools.py \
  tests/test_user_file.py tests/test_v1_entrypoints.py tests/test_v1_inbox.py tests/test_v1_jobs.py \
  tests/test_v1_runtime.py tests/test_v1_store.py tests/test_v1_worker.py tests/test_v1_workflow.py \
  tests/test_worker_sandbox.py tests/test_worker_tools.py
uv run --offline --no-sync --no-env-file ruff check .
uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py
git diff --check -- . ':!assert'
git diff --check --cached -- . ':!assert'
git diff --no-index --check /dev/null docs/tasks/task-090.md
```

- 测试和静态检查使用已有 uv、白名单源码及公开内置资源副本、独立 HOME/DB/历史。回归运行带 IP/DNS 审计。ruff、90 卡一致性及差异检查通过。最终测试副本和工作区的 13 个变更源码/测试文件逐字节一致。核对已有改动、083/090 规划、088/089 历史和索引，仍保留原交接 HEAD。
- 最终进程见证在 `/private/var/folders/6c/p2f4zfhd5j7623ts8sskzvl80000gn/T/palbot-workflow.LFDLBfpW/guard/pids`。311 条自建启动记录、95 个进程组均无残留，首轮专项 14 条启动记录、10 个进程组也均已退出。
- 未跑全量。真实模型的主管判断、真实 Telegram、Bot、用户终端、部署及切库未验。保留工作区等 Mika 独立审查。

## Mika独立审查（2026-11-25，Asia/Shanghai，t1206 / MIK-16）

结论：090按现卡与041范围通过，仅正常本地精确提交、不push；本轮末卡，不新增卡/功能，不启动实例。

- 已核Runtime/监督器使用同一真实history_root，get_task给Task可信history_path/history_available；缺文件不失败、不创建目录或文档。read_file只对登记Worker的精确路径给公开尾段，限制读取窗口/页数/单条大小；消息、调用/结果与配对线索可见，推理/加密/坏行/半行不转发，不调用load_history或修补入口。
- 已核只读例外不扩至写/edit/Shell/原文件发送、未登记路径或全workers目录；manual/沙箱和原敏感边界保留。旧进度/last-job、15输入字段、send仅task_id/message及088/089正常链保持。
- 18个变化相关仓库模块独立隔离353通过、0失败、0跳过，3条既有PTB弃用警告；包含自定义历史根、真实临时Worker两班与受管Shell、秘书读会话/草稿→补写修订材料→send原Task原目录→第二run_result唤秘书并处理，以及TUI/TG假渠道实际模型请求的instructions/schema。
- 另2条独立反例通过：未配对调用/半行只读检查不修写、不改变排队班或重启；历史根被替换为链接时get保留事实但正文不泄露。仅审查临时反例先格式化了长行，未修改仓库源码/测试。ruff、任务一致性、候选提交树新增链接/diff检查见审查收据。
- 所有测试用已有uv、白名单公开源/资源（含builtin Skill）、独立HOME/DB/历史与IP/DNS审计，假模型/渠道；受控临时Worker/Shell设时限finally清理，仅核自建PID/组均已退出。
- 未机械全量、未验真实模型NLU/TG/Bot/用户终端、未部署切库；模型可见说明和假模型接线通过，不等于保证真实模型判断。保留全部无关dirty/083/规划/assert/index，未读真实数据或启动Codex。完整报告与各轮原始证据在box `/workspace/palbot-090-review-20261125/`。
