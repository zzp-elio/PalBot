---
id: task-091
title: 新环境三份启动正文必需与已有目录仅启动prompt
status: done
depends_on: [task-090]
created: 2026-11-25
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

用户t1209真实派工发送`repo_path:"", agents_md:"", progress_md:""`，被空路径硬拒；秘书随后声称“省略也失败”，但隔离源码复现证明真正省略可以登记。t1211明确：**新环境准备好，已有环境不干涉；新环境三份正文必须由秘书提供，缺少就清楚报错，而不是程序用默认正文凑齐。** t1213进一步纠正：已有目录**不允许填写**AGENTS.md、初始进度和首张任务卡内容，秘书只能给启动prompt；已有项目一般有这些文档，但不能假定一定有。t1212/t1214要求把该合同写进本卡后继续，执行者不得自行改设计。

本卡依据[决定042](../decisions/042-新环境三份启动正文必需.md)，局部纠正040/041的“新环境正文可默认”及“已有目录误传初始化正文就忽略”部分；[既有设计](../PalBot-Worker-Workspace-and-Secretary-Control-Design.md)其他边界不变。088–090完成历史与089当时“忽略合法正文”的实现事实保留，不被改写成从未发生。本卡是一次完整创建合同修正，不是全面工具重构。

当前核对基线`53105b362e978f7d01a9ae56664de4949c3f49c5`：`tasks.py:20–28,58–72,157–174`区分路径与分发；`task_store.py:249–333,593–620`负责受理/回执/查询；`worker_documents.py:10–37`仍有默认正文；`tools.py:1197–1269`有本地可选string schema。截图不能证明上游为何输出空串，SDK/strict猜测不是确定根因，也不是本卡改全局接口的依据。

**作废约定**：此前box `palbot-delegate-empty-path-20261125/fix-prompt.txt`提出的“空正文用默认”不得实施；本卡及042才是新环境正文合同。此前复现观察不擦除。

## 参考的 OSS 实现

复用[四项目控制流程核查](../research/task-067-oss-control-flows.md)已有版本、绝对路径与逐行证据，不重新扫全仓；只读参考根`/Users/zzp/zzp/oss-ref/`：
- OpenMausBot `7117517`，OM2/OM3，`server/runtime/runtime.ts:78–124,312–435`：validate/canStart在真实run前，受理事实与执行分开；不照搬其恢复框架。
- OpenClaw `f77032845`，OC2/OC3，`docs/tools/subagents/tool-reference.md:260–300,510–545`：无效创建参数在创建前拒绝；受理/投递/完成不同，回执不是已完成。
- Comma `66ab3dc`，CM1/CM2：前台组织与后台执行分工；不引入额外调度层。
- Hermes `1fcc57e6`，HE1/HE2，`tools/delegate_tool.py:552–668`：参数与返回效果明确；不照搬线程池或同步回退。

这些证据支持“创建前校验、返回执行事实、主管接手”，**三份正文必需是用户t1211的产品决定，task_md分离由t1218批准，不伪称OSS已有相同接口**。

## 如何做（技术实现）

### 1. 唯一分支与输入合同

| 输入 | 新环境（用户未明确指定已有目录） | 已有环境（用户明确指定已有目录） |
|---|---|---|
| `title` / `description` | 沿用原必填非空文字合同，不扩大校验 | 同左 |
| `repo_path` | 秘书正常调用省略；空串/纯空白也统一为未指定，进入新环境分支 | 填真实非空目录；保留现有相对路径解析/真实目录校验，不要求Git |
| `agents_md` | **必需**，string且strip后非空，写`AGENTS.md` | **禁止出现**（含空串/纯空白/非空正文）；不是忽略后成功 |
| `progress_md` | **必需**，string且strip后非空，写`PROGRESS.md` | **禁止出现**（含空串/纯空白/非空正文）；不是忽略后成功 |
| `task_md` | **必需**，string且strip后非空，完整首卡原文写`docs/tasks/task-001.md`；格式为软约定 | **禁止出现**（含空串/纯空白/非空正文）；不是忽略后成功 |
| `message` | **必需**，string且strip后非空，仅作启动prompt/第一班instruction，不写成首卡 | **仍必需**，仅作启动prompt，不写项目首卡，不要求项目已有三文档 |

已有环境只允许`title`/`description`/`repo_path`/`message`四个字段。`message`仍必需，仅作启动prompt，不落用户项目的首卡，不初始化模板，不覆盖已有文件，也不假定目录里一定有AGENTS、进度或任务卡；有则Worker按已有约定工作，没有就按prompt工作。

**禁止填写的可验收合同：** 一旦进入已有目录分支（真实非空且可访问的`repo_path`），只要参数对象里**出现**`agents_md`、`progress_md`或`task_md`（不论空串、纯空白还是非空正文），必须在创建目录、写入用户目录、任务/班次/消息新行和调度wake之前一次报错，说明出现的初始化字段必须省略、已有目录只写启动prompt，以及**本次未创建任务、未新增排队、未写入用户目录**。不得再“忽略后成功登记”。多个禁填字段出现时一次列全。类型错误与显式null沿用原合同（出现则必须是string，null不是合法省略），不要把类型错误伪装成本条业务错误，也不把其他类型当作“未出现”。

不自动把秘书当前repo当用户已有环境；不看目录是否空来猜分支。非空不存在/非目录/实际不可访问路径如实拒绝，不能静默改成新目录或创建替代目录。不增加`mode`、`first_card`、null输入合同或新工具，不拆`delegate_task`。schema仍可保持`agents_md`/`progress_md`/`task_md`为optional string，但说明、system和few-shot必须写清：**已有目录不要传这三个初始化字段**。只对repo_path的空白string归一为新环境。

程序用strip判断三初始化正文及message有无内容；**有效非空正文原样保存，含前后空白和CRLF**，不新增运行期Markdown解析或文档门禁。秘书参考§5完整示例准备三篇文档，结构可按实际任务调整（t1216软约定）：AGENTS为静态工作约定，PROGRESS为状态/卡索引的事实来源，task_md为带YAML头、原因/依据/做法/文件/验收/边界/备注的完整首卡，不是几句随口要求。离线验证示例结构与互链，不等于程序运行时深度检查正文。新增task_md专门承载首卡，message只交Worker作为启动prompt/第一班instruction；不再把message写入首卡。Worker不拥有秘书聊天历史，必要背景/材料必须写清；秘书不编机器ID/动态目录。

### 2. 创建前检查、可行动错误、运行中不设文档gate

沿现有coordinator→store→独占建目录→登记Task/首Run/首instruction→唤调度器：
1. 归一路径并保留现有参数类型边界。新建请求的三初始化正文与message校验必须在目录创建、任务/班次/消息新行和调度wake之前；不能先自动生成空环境再报缺材料。
2. 对新环境一次收集`agents_md/progress_md/task_md/message`所有缺失或空白项。即使message缺失，也不能在分发处先抛KeyError而遮住其他缺项。title/description合同不扩大；错误类型如实提示。
3. 对已有目录一次检查参数中是否出现`agents_md`、`progress_md`或`task_md`。出现则复用原ToolResult/TaskStoreError文本路径返回可行动错误，例如：`已有目录只需启动prompt（message），不要填写初始化正文。请省略 agents_md、progress_md、task_md 后重新调用delegate_task。本次未创建任务、未新增排队，也未写入用户目录。` 只出现其中一个时只列该字段。不能返回编造task/run ID，不能假称已排队，不能先写用户目录再报错。
4. 新环境缺材料同样复用原错误文本路径，不造错误平台：一次列出具体字段、文件用途（message为启动要求）、补齐非空正文后重新delegate，以及**本次未创建任务、未新增排队**。不能返回编造task/run ID，不能假称已在运行。
5. 新环境校验通过才原样落三正文，成功后才可调度queued；删除新建流程的默认AGENTS/PROGRESS兜底，不在其他层偷偷补回默认。已有目录校验通过后不写用户目录任何模板或初始化正文。真实文件写入错误沿原路径返回，不假成功。
6. 新建请求的task_md需贯穿coordinator/store/worker_documents及现有首次delegate来源元数据，与启动message分开保存/比较，用于原幂等重放判定；不新增表/列。首Run的instruction.body保持message，不注入整张首卡代替prompt。原去重/重放继续使用，空串/纯空白repo_path与省略语义一致，应在现有请求元数据比较前归一。同一已成功操作重放返回原事实，不重新初始化；历史已成功创建也不因本卡新门槛被追溯失效。续做send、进程重启不重新走三正文创建校验，修改过的业务文件不覆盖。

**创建门槛只检查材料是否存在，不是运行文档资格检查。** 不恢复check_work/check_final/repair；Worker后续不写进度、不更新卡、没有Run/link仍可用文件/Shell、正常求助并交回结果；无result.md强制。秘书依据实际证据提醒/纠偏。

### 3. 固定的成功回执与查询方案

保留原有真实字段，不另造Task/Run状态；本卡模型输入新增task_md，输出仍只新增一个定位对象`initial_documents`（不是模型输入字段）：

```json
{
  "initial_documents": {
    "agents_path": "/示意实际任务目录/AGENTS.md",
    "progress_path": "/示意实际任务目录/PROGRESS.md",
    "first_task_path": "/示意实际任务目录/docs/tasks/task-001.md"
  }
}
```

- `delegate_task`新环境成功回执与`get_task`快照都给该对象三个绝对真实路径；已有环境给`{}`，不暗示已有目录必须有这三文件。
- 用已有首次delegate受信`source_meta.requested_repo_path`（键存在且为None表示系统分配）及已登记task_dir派生；复用现有instruction记录，不新增表/列/模式字段。历史记录缺可信创建标记时给`{}`但保留已有可信目录，不猜、不迁移。查询不创建/扫描/校验文档；这三个是初始分配位置，不保证文件后来没被Worker移动或删除。
- 保留`task_id/sub_id/run_id/message_id/status/task_dir/workspace_path/blocked_by_run_id/blocked_by_status`。task_dir为Task自有资料根；workspace_path为Worker实际文件相对路径/Shell初始cwd。新环境两者相同；已有环境不同，不能混淆。
- 保留coordinator原`scheduler_ready`与相应`queue_reason`/无调度器时`acknowledgement`：只按实际分支给，不发明队列序号或启动保证。queued只表示已登记排队，不等于running；重放回执可已是其他真实状态。`scheduler_ready`仅表示调度器已接线，不等于Worker已开始。
- `get_task`继续给active_run/queued_run/latest_run等真实run快照、待处理指令/现有progress/history字段，不能假造另一个顶层run_id取代当前结构。history_path只读有界、缺文档不失败和现有单job输出边界不变。无需扩send回执或新增工具让模型猜路径。
- 验收程序实际生成这些定位，不由secretary/few-shot拼接动态机器路径。秘书获目录后按需read/edit/write/bash查成果/补材料，send仍只`task_id/message`续原Task；不直接改后台账本。

### 4. 三层说明与实际装配

- system：讲“先判断用户是否明确已有目录→新环境按§5准备格式完整的三文档/已有环境仅prompt→看真实回执→按需检查、补材料/send→结果接手”，并在agent.py现有秘书instructions装配完整示例。可修创建错误由秘书补齐再调，不直接转发给用户；不隐式自动重试，不代替用户新增授权。
- description：讲delegate何时新建、何时应send原Task、创建效果/失败无新增登记、可信目录回执；send不换目录；queued/stopping/completed含义准确，run_result completed仅本班自然结束，正文可能在求助，由秘书判断继续/问用户/交付。
- schema：计划五工具总输入字段由当前15增为16；delegate由6增为7（repo_path可省略）。本地仍required=`title/description/message`，repo_path/agents_md/progress_md/task_md为optional string；**结构可选不等于业务总可省**：新环境三初始化正文条件必需，message两环境仍必需；已有目录必须省略三初始化正文、只传启动prompt。这些条件必须写入模型看得见的字段description，不能写“已有目录误传则忽略”，也不能写“省略三正文用默认”。每个delegate字段简短讲填法/空白/条件/效果及所承载文档职责，task_md描述完整首卡职责及参考system示例，message描述始终是独立启动prompt；不在description再复制全文。五工具其余说明保持准确，不重写无关工具。
- 将下面三个短完整few-shot以及已有目录禁止填写初始化正文的反例（可精炼文字，合同不可变）实际装进秘书模型收到的instructions/现有提示装配，不只是写在docs。schema说明放工具实际定义，不造提示平台；不全局调整strict/nullable/SDK。假模型抓取真实请求验证，不把上游strict猜测写成定论。

### 5. 完整文档few-shot：按PalBot分工适配，不再示范几句随口要求

**参考依据和适用区别。** 已实际读取本仓库`AGENTS.md:1–5,46–88`（静态核心、目录、阅读顺序、卡头和七个章节）、`STATE.md:1–9,56起`（进度单一事实源、当前焦点和任务索引）、`task-087:1–66`（现行格式正例）及`task-067:1–29`（只研究不实施的边界；这是历史卡，不用其较早结构替代现行规范）。没有独立模板文件，当前模板规定写在AGENTS.md。通用借鉴为“静态约定/唯一状态源/可执行卡+验收”三层；PalBot本身的STATE.md在Worker新环境映射为既定PROGRESS.md，**不另造第二份STATE**。

PalBot开发卡的OSS版本/本地仓库、pytest/ruff、提交及决定索引是项目特定要求，不强塞每个普通研究/文件任务；其依据章节在非编码任务可写“参考资料与依据”。编码任务仍遵循目标项目现有规范，不借适配删掉它们。下面给出完整可复用结构，秘书可按任务调整，不强制章节；不能拿message里的几句话代替task_md首卡材料。程序仍对正文只作已定类型/非空与分支出现性检查，**这些格式靠秘书指令遵循与示例引导，离线验收仅核官方示例/装配质量，不增加运行时Markdown深度校验或文档gate**。

**实现装配位置已定：** 在`src/palbot/agent.py`现有“已装任务工具的秘书”instructions拼接中放这组可读完整文档及调用流程；工具description/schema只简要说明字段条件、文件职责和“新环境task_md承载完整首卡，message仅启动prompt；格式参考系统示例”。不在system和description各复制一遍全文，只新增已批准task_md字段，不再新增prompt字段，不拆工具或创建提示平台。只在秘书装配，Worker/无后台工具分支不误装秘书示例。

#### 例A：用户要一份归档建议，未指定已有目录——完整新环境

这是一般文件产物任务，不是让每个Worker套PalBot开发工程。日期`2026-11-25`仅为示例编卡日，实际秘书填写真实当日（Asia/Shanghai）；不填写伪造TaskID/RunID或开始/完成时间。`task-001`是目录内文档卡号，不是后台TaskID。初始卡和进度都为todo，不声称已开工或已生成产物。

**AGENTS.md ← agents_md（完整正文）**

```markdown
# 文件归档建议 · AGENTS.md

> 静态工作约定。当前进度只记在 [PROGRESS.md](PROGRESS.md)，具体行动和验收写在 [任务卡](docs/tasks/task-001.md)，不要把运行日志堆进本文件。

## 1. 目标与工作边界

为个人文档提出可执行的归档方法，只产出建议，不实施真实文件迁移。
只在程序分配的工作目录内读写本任务材料；不访问用户真实文件、不移动或删除文件、不外发。

## 2. 目录职责

- `AGENTS.md`：本环境长期工作约定。
- `PROGRESS.md`：当前状态、任务索引、阻碍和产物的单一事实来源。
- `docs/tasks/`：任务卡，写清原因、依据、步骤、文件范围和验收。
- `ARCHIVE_PLAN.md`：本轮计划交付的归档建议，不存在时不能声称已生成。

## 3. 阅读和执行顺序

每次接手先读本文件，再读PROGRESS.md中的当前任务卡。
先核对范围与所需信息，确认没有阻碍后，把当前卡和进度索引同时从todo改为doing，再开始执行。
同一目标按当前任务卡继续，不擅自另起目标。材料不足时写明缺什么并向秘书求助，不猜用户数据。

## 4. 状态维护

任务卡使用id/title/status/depends_on/created头部；状态为todo、doing、done或blocked，进度索引必须与卡片一致。
有实质推进时更新当前步骤、阻碍与产物；不编造TaskID、RunID、开始或完成时间，也不写“待补Run”等占位要求。
遇到阻碍记blocked及原因；自检通过才逐项勾选验收并标done，交秘书核对。文档状态不是程序Run状态，不靠改文档冒充运行完成。

## 5. 依据与交付

区分明确要求、通用示例与未经核实的假设；没有读过的来源不要当成证据。
只处理本卡列出的文件。交付时给出实际产物路径、核心结论、验收依据及剩余问题；如果无法完成，就直接如实说明，不为凑交付编造结果。
```

**PROGRESS.md ← progress_md（完整正文）**

```markdown
# 文件归档建议 · PROGRESS.md

> 本环境工作状态的单一事实来源；任务卡status与下面索引同步维护。此处记录工作事实，不替代程序的排队/运行状态。

## 当前焦点

启动材料已由秘书编写，Worker尚未开始执行。当前卡为 [task-001](docs/tasks/task-001.md)，状态todo。

## 任务索引

| 任务 | 状态 | 目标 |
|---|---|---|
| [task-001](docs/tasks/task-001.md) | todo | 比较两种归档方式并给出建议 |

## 已知情况与下一步

- 已知：本轮只做通用方案，不掌握用户真实文件清单，不应声称已扫描目录。
- 下一步1：读AGENTS.md和当前卡，确认范围后同步改为doing。
- 下一步2：比较按年份、按主题归档，写明取舍和虚构文件名示例。
- 下一步3：按卡自检，更新验收、状态和下面产物表，再向秘书交接。

## 阻碍与待确认

目前没有必须由用户补充的信息，可以按通用场景开始。
若发现必须访问真实文件才能继续，先说明原因和所需范围，等待秘书处理，不自行扩展访问。

## 产物与验收记录

| 产物 | 当前情况 | 验收依据 |
|---|---|---|
| `ARCHIVE_PLAN.md` | 计划产出，尚未生成 | 尚未自检；以task-001验收清单为准 |
```

**docs/tasks/task-001.md ← task_md（完整正文，不是几句话prompt）**

```markdown
---
id: task-001
title: 比较两种个人文档归档方式并写出建议
status: todo
depends_on: []
created: 2026-11-25
---

开始前先读 [AGENTS.md](../../AGENTS.md) 和 [PROGRESS.md](../../PROGRESS.md)。

## 为什么做

用户需要能直接理解和采用的归档方法，但本轮没有授权处理真实文件。先比较方案、讲清取舍，避免把“给建议”误做成文件迁移。

## 参考资料与依据

依据秘书明确给出的目标：比较按年份与按主题归档，只写方案。
没有真实文件清单或已核验的外部资料；下面使用的文件名必须明确标为虚构示例。不需要为这个普通文件方案捏造OSS项目、版本或引用。

## 如何做

1. 在不访问真实用户文件的前提下，比较两种方法的适用情形、查找成本和维护成本。
2. 推荐一种主方案，给出至少三个虚构文件名和相应的示意位置；写明何时适合另一种方法。
3. 整理实际迁移前应确认的清单，特别说明备份、重复文件和可撤销步骤；本轮不执行迁移。
4. 对照下方验收自检，并同步更新本卡与PROGRESS.md。

## 要创建或修改的文件

- 创建`ARCHIVE_PLAN.md`：比较、推荐、虚构示例及风险说明。
- 更新本卡：真实状态与验收勾选。
- 更新`PROGRESS.md`：当前步骤、阻碍和实际产物。
- 不修改AGENTS.md约定，不创建无关文件。

## 验收标准

- [ ] 有两种方法的比较，并明确推荐及适用边界。
- [ ] 至少三个文件名/位置示例，且标明是虚构，不声称已读取真实目录。
- [ ] 有迁移前的备份、重复文件和撤销注意事项；没有实际移动、删除或外发。
- [ ] 实际检查ARCHIVE_PLAN.md内容，记录检查依据；本卡与PROGRESS.md状态、产物描述一致。

## 不要做的事

不访问真实用户文件，不联网搜集个人信息，不实施迁移或外发，不增加自动整理脚本或其他目标，不伪造完成证据。

## 备注

依赖为空，可以按本卡范围开始。若缺少必要信息就记录阻碍并向秘书求助；没有阻碍不必重复请示。交付实际文件路径、摘要和自检结果，由秘书验收。
```

这三篇分别填agents_md/progress_md/task_md；另外必填message作为简短启动prompt：`先读AGENTS.md、PROGRESS.md和docs/tasks/task-001.md，按首卡范围完成归档建议并自检，更新进度后向秘书报告实际产物路径与结论；缺必要信息时如实求助。` title/description只作登记摘要，正常省略repo_path。例C完整调用共六字段（title、description、message、agents_md、progress_md、task_md），三正文与上面逐字一致。

例A的完整调用（以下六字段；实际动态目录/ID由程序返回，不填写repo_path）：

```json
{
  "title": "文件归档建议",
  "description": "只比较归档方案并写出建议，不处理真实用户文件。",
  "message": "先读AGENTS.md、PROGRESS.md和docs/tasks/task-001.md，按首卡范围完成归档建议并自检，更新进度后向秘书报告实际产物路径与结论；缺必要信息时如实求助。",
  "agents_md": "# 文件归档建议 · AGENTS.md\n\n> 静态工作约定。当前进度只记在 [PROGRESS.md](PROGRESS.md)，具体行动和验收写在 [任务卡](docs/tasks/task-001.md)，不要把运行日志堆进本文件。\n\n## 1. 目标与工作边界\n\n为个人文档提出可执行的归档方法，只产出建议，不实施真实文件迁移。\n只在程序分配的工作目录内读写本任务材料；不访问用户真实文件、不移动或删除文件、不外发。\n\n## 2. 目录职责\n\n- `AGENTS.md`：本环境长期工作约定。\n- `PROGRESS.md`：当前状态、任务索引、阻碍和产物的单一事实来源。\n- `docs/tasks/`：任务卡，写清原因、依据、步骤、文件范围和验收。\n- `ARCHIVE_PLAN.md`：本轮计划交付的归档建议，不存在时不能声称已生成。\n\n## 3. 阅读和执行顺序\n\n每次接手先读本文件，再读PROGRESS.md中的当前任务卡。\n先核对范围与所需信息，确认没有阻碍后，把当前卡和进度索引同时从todo改为doing，再开始执行。\n同一目标按当前任务卡继续，不擅自另起目标。材料不足时写明缺什么并向秘书求助，不猜用户数据。\n\n## 4. 状态维护\n\n任务卡使用id/title/status/depends_on/created头部；状态为todo、doing、done或blocked，进度索引必须与卡片一致。\n有实质推进时更新当前步骤、阻碍与产物；不编造TaskID、RunID、开始或完成时间，也不写“待补Run”等占位要求。\n遇到阻碍记blocked及原因；自检通过才逐项勾选验收并标done，交秘书核对。文档状态不是程序Run状态，不靠改文档冒充运行完成。\n\n## 5. 依据与交付\n\n区分明确要求、通用示例与未经核实的假设；没有读过的来源不要当成证据。\n只处理本卡列出的文件。交付时给出实际产物路径、核心结论、验收依据及剩余问题；如果无法完成，就直接如实说明，不为凑交付编造结果。\n",
  "progress_md": "# 文件归档建议 · PROGRESS.md\n\n> 本环境工作状态的单一事实来源；任务卡status与下面索引同步维护。此处记录工作事实，不替代程序的排队/运行状态。\n\n## 当前焦点\n\n启动材料已由秘书编写，Worker尚未开始执行。当前卡为 [task-001](docs/tasks/task-001.md)，状态todo。\n\n## 任务索引\n\n| 任务 | 状态 | 目标 |\n|---|---|---|\n| [task-001](docs/tasks/task-001.md) | todo | 比较两种归档方式并给出建议 |\n\n## 已知情况与下一步\n\n- 已知：本轮只做通用方案，不掌握用户真实文件清单，不应声称已扫描目录。\n- 下一步1：读AGENTS.md和当前卡，确认范围后同步改为doing。\n- 下一步2：比较按年份、按主题归档，写明取舍和虚构文件名示例。\n- 下一步3：按卡自检，更新验收、状态和下面产物表，再向秘书交接。\n\n## 阻碍与待确认\n\n目前没有必须由用户补充的信息，可以按通用场景开始。\n若发现必须访问真实文件才能继续，先说明原因和所需范围，等待秘书处理，不自行扩展访问。\n\n## 产物与验收记录\n\n| 产物 | 当前情况 | 验收依据 |\n|---|---|---|\n| `ARCHIVE_PLAN.md` | 计划产出，尚未生成 | 尚未自检；以task-001验收清单为准 |\n",
  "task_md": "---\nid: task-001\ntitle: 比较两种个人文档归档方式并写出建议\nstatus: todo\ndepends_on: []\ncreated: 2026-11-25\n---\n\n开始前先读 [AGENTS.md](../../AGENTS.md) 和 [PROGRESS.md](../../PROGRESS.md)。\n\n## 为什么做\n\n用户需要能直接理解和采用的归档方法，但本轮没有授权处理真实文件。先比较方案、讲清取舍，避免把“给建议”误做成文件迁移。\n\n## 参考资料与依据\n\n依据秘书明确给出的目标：比较按年份与按主题归档，只写方案。\n没有真实文件清单或已核验的外部资料；下面使用的文件名必须明确标为虚构示例。不需要为这个普通文件方案捏造OSS项目、版本或引用。\n\n## 如何做\n\n1. 在不访问真实用户文件的前提下，比较两种方法的适用情形、查找成本和维护成本。\n2. 推荐一种主方案，给出至少三个虚构文件名和相应的示意位置；写明何时适合另一种方法。\n3. 整理实际迁移前应确认的清单，特别说明备份、重复文件和可撤销步骤；本轮不执行迁移。\n4. 对照下方验收自检，并同步更新本卡与PROGRESS.md。\n\n## 要创建或修改的文件\n\n- 创建`ARCHIVE_PLAN.md`：比较、推荐、虚构示例及风险说明。\n- 更新本卡：真实状态与验收勾选。\n- 更新`PROGRESS.md`：当前步骤、阻碍和实际产物。\n- 不修改AGENTS.md约定，不创建无关文件。\n\n## 验收标准\n\n- [ ] 有两种方法的比较，并明确推荐及适用边界。\n- [ ] 至少三个文件名/位置示例，且标明是虚构，不声称已读取真实目录。\n- [ ] 有迁移前的备份、重复文件和撤销注意事项；没有实际移动、删除或外发。\n- [ ] 实际检查ARCHIVE_PLAN.md内容，记录检查依据；本卡与PROGRESS.md状态、产物描述一致。\n\n## 不要做的事\n\n不访问真实用户文件，不联网搜集个人信息，不实施迁移或外发，不增加自动整理脚本或其他目标，不伪造完成证据。\n\n## 备注\n\n依赖为空，可以按本卡范围开始。若缺少必要信息就记录阻碍并向秘书求助；没有阻碍不必重复请示。交付实际文件路径、摘要和自检结果，由秘书验收。\n"
}
```

#### 例B：用户明确指定已有目录——只给启动prompt

`/Users/example/ready-folder`仅路径示意，实际取用户指定且可访问目录。这里只能是以下四字段：

```json
{
  "title": "已有目录说明摘要",
  "description": "只读整理用户明确指定项目的说明材料。",
  "repo_path": "/Users/example/ready-folder",
  "message": "先查看这个已有工作目录的现有约定和说明文件（有则遵循，没有也正常），摘要主要内容并给依据路径。只读，不初始化或补模板、不修改文件。不假设已有AGENTS、进度或任务卡；必要信息缺失就如实说明。"
}
```

这里message不是首卡，不落项目文件；禁止带agents_md/progress_md/task_md。已有项目的格式/流程遵循其自身约定，有则读，没有不初始化。成功时initial_documents为{}，后续补充用真实task_id向原Task send。

#### 例C：漏材料后，补成同一套完整三文档再调用

不合格的首次调用（只是反例，不是首卡写法示范）：

```json
{
  "title": "文件归档建议",
  "description": "只比较归档方案并写出建议，不处理真实用户文件。",
  "message": "请给出归档建议。",
  "repo_path": "",
  "agents_md": "",
  "progress_md": ""
}
```

应收到可行动错误：`新环境启动材料不完整：agents_md（AGENTS.md：工作约定）、progress_md（PROGRESS.md：初始进度）、task_md（docs/tasks/task-001.md：首卡）；请补齐非空正文后重新delegate。本次未创建任务、未新增排队。` message也缺失/空白时同次列出message（启动prompt）。没有TaskID可续，秘书不声称已排队，也不让用户替它写普通任务材料。

修正调用如下，三正文就是例A的完整原文（此JSON由原文生成，不用“同上”占位或另造简短首卡）：

```json
{
  "title": "文件归档建议",
  "description": "只比较归档方案并写出建议，不处理真实用户文件。",
  "agents_md": "# 文件归档建议 · AGENTS.md\n\n> 静态工作约定。当前进度只记在 [PROGRESS.md](PROGRESS.md)，具体行动和验收写在 [任务卡](docs/tasks/task-001.md)，不要把运行日志堆进本文件。\n\n## 1. 目标与工作边界\n\n为个人文档提出可执行的归档方法，只产出建议，不实施真实文件迁移。\n只在程序分配的工作目录内读写本任务材料；不访问用户真实文件、不移动或删除文件、不外发。\n\n## 2. 目录职责\n\n- `AGENTS.md`：本环境长期工作约定。\n- `PROGRESS.md`：当前状态、任务索引、阻碍和产物的单一事实来源。\n- `docs/tasks/`：任务卡，写清原因、依据、步骤、文件范围和验收。\n- `ARCHIVE_PLAN.md`：本轮计划交付的归档建议，不存在时不能声称已生成。\n\n## 3. 阅读和执行顺序\n\n每次接手先读本文件，再读PROGRESS.md中的当前任务卡。\n先核对范围与所需信息，确认没有阻碍后，把当前卡和进度索引同时从todo改为doing，再开始执行。\n同一目标按当前任务卡继续，不擅自另起目标。材料不足时写明缺什么并向秘书求助，不猜用户数据。\n\n## 4. 状态维护\n\n任务卡使用id/title/status/depends_on/created头部；状态为todo、doing、done或blocked，进度索引必须与卡片一致。\n有实质推进时更新当前步骤、阻碍与产物；不编造TaskID、RunID、开始或完成时间，也不写“待补Run”等占位要求。\n遇到阻碍记blocked及原因；自检通过才逐项勾选验收并标done，交秘书核对。文档状态不是程序Run状态，不靠改文档冒充运行完成。\n\n## 5. 依据与交付\n\n区分明确要求、通用示例与未经核实的假设；没有读过的来源不要当成证据。\n只处理本卡列出的文件。交付时给出实际产物路径、核心结论、验收依据及剩余问题；如果无法完成，就直接如实说明，不为凑交付编造结果。\n",
  "progress_md": "# 文件归档建议 · PROGRESS.md\n\n> 本环境工作状态的单一事实来源；任务卡status与下面索引同步维护。此处记录工作事实，不替代程序的排队/运行状态。\n\n## 当前焦点\n\n启动材料已由秘书编写，Worker尚未开始执行。当前卡为 [task-001](docs/tasks/task-001.md)，状态todo。\n\n## 任务索引\n\n| 任务 | 状态 | 目标 |\n|---|---|---|\n| [task-001](docs/tasks/task-001.md) | todo | 比较两种归档方式并给出建议 |\n\n## 已知情况与下一步\n\n- 已知：本轮只做通用方案，不掌握用户真实文件清单，不应声称已扫描目录。\n- 下一步1：读AGENTS.md和当前卡，确认范围后同步改为doing。\n- 下一步2：比较按年份、按主题归档，写明取舍和虚构文件名示例。\n- 下一步3：按卡自检，更新验收、状态和下面产物表，再向秘书交接。\n\n## 阻碍与待确认\n\n目前没有必须由用户补充的信息，可以按通用场景开始。\n若发现必须访问真实文件才能继续，先说明原因和所需范围，等待秘书处理，不自行扩展访问。\n\n## 产物与验收记录\n\n| 产物 | 当前情况 | 验收依据 |\n|---|---|---|\n| `ARCHIVE_PLAN.md` | 计划产出，尚未生成 | 尚未自检；以task-001验收清单为准 |\n",
  "message": "先读AGENTS.md、PROGRESS.md和docs/tasks/task-001.md，按首卡范围完成归档建议并自检，更新进度后向秘书报告实际产物路径与结论；缺必要信息时如实求助。",
  "task_md": "---\nid: task-001\ntitle: 比较两种个人文档归档方式并写出建议\nstatus: todo\ndepends_on: []\ncreated: 2026-11-25\n---\n\n开始前先读 [AGENTS.md](../../AGENTS.md) 和 [PROGRESS.md](../../PROGRESS.md)。\n\n## 为什么做\n\n用户需要能直接理解和采用的归档方法，但本轮没有授权处理真实文件。先比较方案、讲清取舍，避免把“给建议”误做成文件迁移。\n\n## 参考资料与依据\n\n依据秘书明确给出的目标：比较按年份与按主题归档，只写方案。\n没有真实文件清单或已核验的外部资料；下面使用的文件名必须明确标为虚构示例。不需要为这个普通文件方案捏造OSS项目、版本或引用。\n\n## 如何做\n\n1. 在不访问真实用户文件的前提下，比较两种方法的适用情形、查找成本和维护成本。\n2. 推荐一种主方案，给出至少三个虚构文件名和相应的示意位置；写明何时适合另一种方法。\n3. 整理实际迁移前应确认的清单，特别说明备份、重复文件和可撤销步骤；本轮不执行迁移。\n4. 对照下方验收自检，并同步更新本卡与PROGRESS.md。\n\n## 要创建或修改的文件\n\n- 创建`ARCHIVE_PLAN.md`：比较、推荐、虚构示例及风险说明。\n- 更新本卡：真实状态与验收勾选。\n- 更新`PROGRESS.md`：当前步骤、阻碍和实际产物。\n- 不修改AGENTS.md约定，不创建无关文件。\n\n## 验收标准\n\n- [ ] 有两种方法的比较，并明确推荐及适用边界。\n- [ ] 至少三个文件名/位置示例，且标明是虚构，不声称已读取真实目录。\n- [ ] 有迁移前的备份、重复文件和撤销注意事项；没有实际移动、删除或外发。\n- [ ] 实际检查ARCHIVE_PLAN.md内容，记录检查依据；本卡与PROGRESS.md状态、产物描述一致。\n\n## 不要做的事\n\n不访问真实用户文件，不联网搜集个人信息，不实施迁移或外发，不增加自动整理脚本或其他目标，不伪造完成证据。\n\n## 备注\n\n依赖为空，可以按本卡范围开始。若缺少必要信息就记录阻碍并向秘书求助；没有阻碍不必重复请示。交付实际文件路径、摘要和自检结果，由秘书验收。\n"
}
```

成功回执queued只说明已登记，秘书按真实目录/状态汇报；有需要才按workspace_path/initial_documents查看。得到结果后核产物和卡的验收，而不是仅见completed就交差；求助先处理，正常长请求会话不增长不等于卡死。

#### 反例D：已有目录出现初始化正文字段——必须删掉再重调

```json
{
  "title": "已有目录说明摘要",
  "description": "只读整理用户明确指定项目的说明材料。",
  "repo_path": "/Users/example/ready-folder",
  "message": "先查看这个已有工作目录的现有约定和说明文件（有则遵循，没有也正常），摘要主要内容并给依据路径。只读，不初始化或补模板、不修改文件。不假设已有AGENTS、进度或任务卡；必要信息缺失就如实说明。",
  "task_md": ""
}
```

即使值为空串，也必须报错：`已有目录只需启动prompt（message），请省略task_md。本次未创建任务、未新增排队，也未写入用户目录。` 空白/非空、agents_md/progress_md单独或三个初始化字段任意组合出现同理，一次列全。秘书去掉禁填字段后按例B重调，不忽略后登记，不借此改项目文档。这个禁填反例也要进入实际秘书instructions。

## 要创建或修改的文件

- `src/palbot/tasks.py`：路径空白归一、新task_md从模型参数贯穿coordinator到store、delegate边界、完整缺项错误、回执/查询定位接线。
- `src/palbot/task_store.py`：创建前材料校验/既有幂等、首次来源与initial_documents查询派生，接收/保存task_md并与启动message分离；不改数据库结构/生命周期。
- `src/palbot/worker_documents.py`：仅新建agents_md/progress_md/task_md三正文原样落盘，首卡不再取message，不再默认正文；不恢复运行文档门槛。
- `src/palbot/tools.py`、`src/palbot/agent.py`：delegate字段说明与system/few-shot实际装配。优先现有字符串/函数，不新增框架；其余模块仅真实必要时在本卡备注说明，不擅自扩设计。
- 定向测试：已有`tests/test_task_tool_guidance.py`、`tests/test_v1_store.py`及实际相关tasks/runtime/agent文件；复用当前假模型/渠道/临时Worker夹具，不做新评测平台。
- 本卡实施记录、STATE及必要对应设计/决定实施状态。040/041与088–090历史正文不重写；变更决定另行说明。

## 验收标准

按矩阵逐项留证，不用机械全量掩盖关键反例。除特别标注，验证应走实际`agent.run_tool→coordinator→store`，不能仅测新helper。

| 场景 | 必须观察到 |
|---|---|
| 截图三空串（message非空） | repo归新环境；一次列agents_md/progress_md/task_md缺项、用途、补法及本次未新增任务/排队；Task/Run/Message数、task_root子目录及wake均无新增，**不是queued成功** |
| 空串或纯空白repo+三初始化正文及message齐 | 自动分配成功，默认cwd/文件相对根是实际workspace，三文档字节正确、首instruction仅为message且首卡逐字等于task_md、可信ID/路径回执完整 |
| 真省略repo+三初始化正文及message齐 | 同样成功；省略/空/空白repo同一受信operation_id等价重放不重复创建 |
| 任缺一/多份/全缺/各纯空白 | 一次列出所有缺失/空白三初始化正文字段，另独立覆盖message缺失/空白；无目录/新行/排队；不自动补默认 |
| title/description、错误类型/显式null、非空坏路径 | 原必填/类型/真实路径规则仍有效；无静默新建或假成功；不扩大为全接口新合同 |
| 非空正文含首尾空白与CRLF | 原字节落AGENTS/PROGRESS/首卡；不strip保存、不解析卡格式/Run/link |
| 已有空目录、非Git目录、已有文件，且不传三初始化正文 | 只传title/description/repo_path/message即可成功；不初始化、不覆盖、不查模板；缺AGENTS/进度/任务卡不阻止正常执行和自然求助 |
| 已有目录且参数出现agents_md、progress_md或task_md（空串/纯空白/非空，单独或同时） | 创建前一次可行动报错，说明出现的初始化字段必须省略、只写启动prompt，本次未创建/未排队、未写入用户目录；用户目录原文件字节不变，Task/Run/Message与wake无新增，**不是忽略后queued** |
| 顺序/幂等/续做重启 | task_md实际贯穿coordinator/store/现有source_meta与初始化，首instruction.body只等于message；新请求task_md差异按现有去重冲突语义判断，旧成功记录不因缺新字段失效；材料校验先于创建，落盘成功先于可调度queued；已有成功调用重放返回事实，不覆盖；send/重启不重新校验三正文，不重复初始化 |
| 回执与get | 实际task/run/目录/现有队列字段正确，initial_documents新环境三真实绝对路径/已有环境{}；查询不生成/补文档，文件缺失仍保留任务事实与路径 |
| 运行后删掉/改写进度或首卡 | 正常工具、自然求助/最终正文仍可用；无check_work/check_final/repair或result.md要求 |
| 临时完整执行链 | 假模型驱动真实受控临时Worker/文件工具写WORKER_RESULT.txt并核物理内容；同Task run_result进入秘书Inbox并被秘书回合读取/处理，可信ID贯穿，不只mock coordinator成功 |
| 模型真正看到的内容 | 捕获实际秘书请求instructions/tools，定位其中完整三正文及对应有效调用；解析首卡id/title/status/depends_on/created，核初始todo与PROGRESS当前卡链接/索引一致、三文档相对链接可达、产物初始未生成；核AGENTS静态职责/阅读顺序、PROGRESS起点/下一步/阻碍/产物、官方首卡示例七类适用章节与未勾选验收。不能只断言存在几个词。新增task_md在schema为optional string、在新环境业务必需；新环境有效调用六字段，三文档映射到agents_md/progress_md/task_md，独立message确为首instruction；例B仅四字段、C修正为同套完整文档、D禁填及原required准确；Worker/未装任务工具分支不误装秘书示例 |
| 保留边界 | send仍task_id/message；原停止/同目录互斥/Inbox归班/公开JSONL只读有界与单job输出相关回归不倒退，无目录重绑/多job聚合 |

- [x] 上述矩阵与相关既有回归通过；受新合同影响的原新建测试补真实小三正文，保留专门坏参测试，**不得用全局autouse自动补正文掩盖缺参入口**。旧“空PROGRESS原样0字节/漏正文默认成功”断言按新合同调整，非空正文原样测试保留。
- [x] 实际请求捕获加官方示例结构/互链核对：不仅查字符串，须把示例调用agents_md/progress_md/task_md三个string与system完整文档逐字核对，解析首卡frontmatter与依赖/日期类型，核PROGRESS状态/卡号一致及阅读顺序。它们是离线示例/装配验收，不能变成运行时格式gate；不做整段文案快照/硬词大全，不宣称真实NLU必然遵守。
- [x] 用现有uv、公开源码/资源白名单副本（含builtin skill）、独立HOME/DB/history、假模型/渠道；不装依赖。真实临时Worker/Shell只属测试，设超时及finally清理，仅核自己PID/组。
- [x] 跑变化相关定向pytest、ruff（实际改动Python）、`uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py`与`git diff --check`；不机械全量，不启动真实模型/TG/Bot，不以假模型证明真实NLU/TG体验。
- [x] 记录实际命令、pass/fail/skip、未测、临时夹具/既有失败区别、清理结果、变更路径/契约及Mika待审；卡/STATE同步完成状态后保留工作区，不提交/推送/自动下一步。

## 不要做的事

不实现旧默认正文fix-prompt；不让执行者把“材料必需”改回默认兜底，或把“已有目录禁止填写初始化正文”改回“误传则忽略后成功”。无新表/状态/工具/mode/null/Outbox/重试或巡检器、请求恢复平台、全局schema/strict/SDK重构。无send目录重绑、多job聚合或泛化权限框架；不猜上游原因，不把更多提示长度当可靠性证明。

不强制所有任务是代码工程；秘书参考完整示例并可按任务调整结构（软约定），但不让AGENTS/进度/首卡成为程序运行文档考试。不要求模型手填机器Run，不用运行时链接/更新次数检查阻断工作，也不强制result.md。不自动猜当前repo，不对已有目录套模板。继续使用原5表/5工具/统一Inbox/长期Worker/SharedShellJobs/停止确认。

保护全部既有dirty/index/083/规划；不读写assert/、.env/真实秘密配置、用户skills、真实任务目录/会话/日志/数据库，不碰真实实例/部署切库。只改本卡相关范围。遇真实阻断先如实记录并向用户/Mika说明，不自行变更已定设计或代替用户扩授权。

## 备注

- t1211/t1212已明确新环境三正文必需；t1213/t1214将已有目录由“误传忽略”纠正为“禁止填写初始化正文，只给启动prompt”；t1215要求参考PalBot实际结构写完整AGENTS/进度/首卡few-shot，不能把首卡简化为几句话。t1216确认格式软约定；t1217/t1218批准task_md与启动message分离，替代此前复用message的方案。本轮只修订卡/决定/设计索引，**未实施源码或测试、未启动执行者、未commit/push**。用户把本卡正文和启动提示贴到聊天转交后，由Codex/Antigravity认领实施，完成交Mika独立审查；一次只本卡。
- 依赖090仅复用其真实目录/权限与历史边界；不要求新能力。旧null兼容是已有存储兼容，不等于新增模型null输入。
- 实施记录（执行者追加）：改动/关键决定核对；逐项矩阵证据；命令与pass/fail/skip；未验真实NLU/终端/TG；自建进程清理；无关dirty/index保护。设计有真正不可行之处先报告，不自行替换方案。

### 2026-11-25 实施记录（待 Mika 独立审查）

- `tasks.py`、`task_store.py` 和 `worker_documents.py` 接通 `task_md`，与独立启动 `message` 分别记入首次创建来源和指令正文。空串、纯空白和省略路径归为同一新环境请求。新建先收集缺项，三份非空正文按原字节落盘后才登记并唤醒。已有目录要求只传四字段，出现任一初始化字段即拒绝。既有去重、首班登记事务与目录写失败回收沿用原实现。
- `delegate_task` 与 `get_task` 返回 `initial_documents`。系统分配环境按可信创建记录提供三个初始绝对路径。已有目录或缺可信记录给空对象。路径仍可用于定位曾分配的位置，查询不补写文件。send、班次控制、五表及会话和作业边界保持原合同。
- `agent.py`、`tools.py` 把实际秘书 instructions 与五工具 16 个输入字段对齐。秘书说明包含完整三正文、新建六字段、已有目录四字段、漏填纠正和禁填反例。Worker 和未装任务工具的分支没有这些示例。受影响的回归用例逐个补齐创建材料，保留坏参断言。

| 验收项 | 实际证据 |
|---|---|
| 截图三空串、缺一/多份/全缺、每项空白、独立 message 缺失 | 由 `agent.run_tool` 进入真实协调器和 SQLite。一次核对字段、用途及重调提示，Task/Run/Message、目录和 wake 均无新增。 |
| 空串/空白/省略 repo，原文写入和去重 | 三个分支分别首建，再用同一可信操作 ID 交叉重放。核 CRLF、首尾空白与任意非空正文的字节，核首次来源中的 `task_md` 及首指令仅等于 `message`。实际 wake 回调观察到三文档与事务已就绪。 |
| 错误类型、null、必填项、坏路径和写入失败 | 保留类型拒绝。检查不存在、文件路径及模拟不可访问目录，无替代初始化。模拟正文写失败，无任务、入队或 wake，本次独占目录回收，已有占用目录字节保留。 |
| 已有空目录、已有非 Git 文档和全部禁填条件 | 四字段调用在临时目录成功，所有原文件保持字节，任务材料目录为空。对三字段分别及组合输入空串、纯空白和正文，确认只列实际出现的禁填项，目录、账本和 wake 无新增。已有目录缺或空的启动要求另有断言。 |
| 历史兼容、约束未倒退 | 以旧来源元数据验证无 `task_md` 的成功记录可重放。已有目录移走后的同参重放仍返回原事实。新请求改变 `task_md` 触发同标识冲突。初始位置保留，缺可信标记返回空对象，文档删除或改写后查询、send、重启不补、不覆盖。现有停止、互斥、Inbox、公开 JSONL 与一项作业输出回归通过。 |
| 完整运行链 | 假模型驱动真实临时 Worker 和 Shell，空白 repo 分配的新目录为文件相对根和 Shell cwd。Worker 在真实文件工具写出 `WORKER_RESULT.txt`，核物理字节，秘书收到同 Task/Run 的结果后以实际工具读取产物。另核文档删掉后能继续和自然求助，以及原 Task 续班。 |
| 实际模型请求 | 从真实发请求参数解析调用对象和三份范文，逐字对照正文，核 YAML 字段/日期/依赖类型、初始 todo、互链、阅读顺序、未生成产物及七类章节和待勾选验收。用其中 C/D 调用走实际工具校验与纠正入口。 |

最终相关回归 **398 通过、0 失败、0 跳过**，47.75 秒，三条已有的 PTB 弃用警告。命令如下。

```sh
sh scripts/test_background_workflow.sh \
  tests/test_agent.py tests/test_history_viewer.py tests/test_security.py \
  tests/test_session.py tests/test_session_readonly.py tests/test_skills.py \
  tests/test_task_scheduler.py tests/test_task_tool_guidance.py tests/test_tools.py \
  tests/test_user_file.py tests/test_v1_entrypoints.py tests/test_v1_inbox.py \
  tests/test_v1_jobs.py tests/test_v1_runtime.py tests/test_v1_store.py \
  tests/test_v1_worker.py tests/test_v1_workflow.py tests/test_worker_sandbox.py \
  tests/test_worker_tools.py
uv run --offline --no-sync --no-env-file ruff check \
  src/palbot/{agent,tasks,task_store,tools,worker_documents}.py \
  tests/{test_task_tool_guidance,test_tools,test_v1_inbox,test_v1_entrypoints,test_v1_runtime,test_v1_jobs,test_v1_workflow,test_v1_store,test_v1_worker}.py
uv run --offline --no-sync --no-env-file python -I scripts/check_tasks.py
git diff --check -- . ':!assert'
git diff --cached --check -- . ':!assert'
```

- 首次定向运行（guidance、store、Worker 正常链、缺文档和旧任务重启）为 66 通过、1 失败、0 跳过。失败来自新测试把进度到 AGENTS 的纯文本阅读提示误当成 Markdown 链接要求。已按官方示例逐一核对真实链接，原范文保留。其后相关回归先 395 通过，再补独立空白和 Shell cwd 断言后最终 398 通过。初版 ruff 的超长行已修正。最终 ruff、91 卡一致性及 diff 检查通过，未跟踪本卡及 042 另查空白。
- 现有测试脚本使用公开白名单副本（含 builtin skill）、临时 HOME/DB/历史、假模型和假渠道，阻断 IP/DNS 及原工作区私有路径。最终夹具 `palbot-workflow.zNqT3eU5/guard/pids` 记录 317 个 PID、95 个自建进程组，结束后逐一检查均无存活。前两次夹具分别为 82 PID/18 组、317 PID/95 组，也无存活。最终受测源码和用例与工作区逐字节一致。
- 未跑机械全量，未验真实模型对正文和场景的理解、真实 Telegram、用户终端或部署。未读取真实秘密、任务数据或 `assert/`，未启动生产实例、安装依赖、暂存、提交或推送。基线 `53105b362e978f7d01a9ae56664de4949c3f49c5`，已有规划和索引保留。工作区留给 Mika 独立审查，后续卡未认领。

### 2026-11-26 MIK-18：Mika 独立审查

- 对实际diff独立核对coordinator→store→三文件初始化、独立首instruction、现有source_meta与去重、可信initial_documents及真实模型请求装配；新环境三材料与message创建前校验，已有目录出现三初始化字段即拒绝。格式只靠提示示例，无运行文档gate；未恢复换目录/多job等扩展。
- 独立隔离回归169项、另2条审查反例，合计171通过/0失败/0跳过：V1 store/worker/runtime/inbox/jobs/entrypoints/workflow及guidance为122通过，agent/只读会话与两条独立反例48通过，秘书业务目录default/manual/敏感边界1通过。两条独立反例覆盖全部材料含message缺失一次报清且零副作用、已有目录任一字段空白仍禁传，以及无YAML任意非空正文与CRLF原样保存/首prompt首卡分离/文档改写删除后的同操作重放不覆盖。
- 实际执行的临时Worker/Shell写WORKER_RESULT.txt并经同Task/Run Inbox交秘书读取；captured实际请求中的16字段、完整三文档与A/B/C/D调用、首卡YAML/互链/todo均核验。此为假模型接线验证，不是真实NLU保证。
- 变化14个Python文件ruff通过；工作区与待提交树的check_tasks/link/diff另检。3条PTB既有弃用警告，无独立测试失败或跳过。Codex实施记录中的398通过及其早期测试修正仅作实施方报告，不当作本轮独立计数。
- 使用现有uv与公开资源临时副本（含builtin skill）、独立HOME/DB/history、假模型/渠道及IP/DNS/原路径审计限制，不安装依赖。首次相关回归结束后自建进程见证无残留；2026-11-26收尾时再核无palbot-workflow残留进程。未读真实秘密/会话/任务库/用户skills/assert，未启动真实模型/TG/Bot或操作实例、部署。
- 审查通过。2026-11-25夜间因Mac暂时不可达中断提交，2026-11-26按原快照核并发后继续收尾：精确本地正常提交本卡及必要042设计基线，不push、不开新卡、不自动启动执行者。其余dirty/index/083及规划保护。真实NLU/Telegram/用户终端/长期在线仍未验。
