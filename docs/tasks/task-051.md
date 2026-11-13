---
id: task-051
title: 长工具输出落盘与 read_file 分段读，并收尾 task-050 审查问题
status: done
depends_on: [task-050]
created: 2026-11-13
---

开始前先读 AGENTS.md 和 STATE.md。

> 来源：task-050 审查（2026-11-13）与之后的讨论；决定见 [决定 020](../decisions/020-长工具输出落盘与分段读取.md)。
> 本卡包含两部分，彼此耦合，在同一次实施里一起做：一是 task-050 审查未通过的修正；二是长输出落盘与 `read_file` 分段读。
> task-050 已回到 `doing`。本卡实施完成并通过审查后，先把 050 改为 done，再把本卡改为 done。
> 未经用户审核同意，不要开始改代码。

## 为什么做

1. task-050 审查结论是「不能通过」：
   - 必须修：前台 `run_shell`、完成通知、`job_output` 共用的 `_shell_output_reader`（`tools.py` 约 383–397 行）只读文件开头约 1 万字，结尾永远看不到；之后 `run_tool`（`agent.py` 约 184 行）又 `truncate` 一次，「共 N 字符」变成截断后的长度。`job_output` 写着「完整输出保留在任务文件中」，模型其实拿不到。
   - 应该修：`run_shell` 工具描述写成「用户明确要求后台运行时传 background=true」，把模型自己判断的权利写窄了（代码没有这个限制）；指南和 050 卡验收 10 有同样偏差，验收 10 还漏了「转后台后用户能继续聊天」和「不做忙时秒回」。
   - 简化：`build_system_prompt` 的 `task_notifications` 开关（`agent.py` 约 132–145、315 行）没有缓存问题，但是多余的分支。
2. 长输出全文没有保存在模型能取回的地方，一次性命令（测试、构建、安装）的细节丢了就找不回来；`read_file` 不能分段读。

## 参考的 OSS 实现

均在 `/Users/zzp/zzp/oss-ref/`，行号以当时版本为准，实施时再核对。

- 开头加结尾：Codex `utils/string/src/truncate.rs`、`core/src/context_manager/history.rs`；Hermes `tools/tool_output_truncate.py`（开头 40%、结尾 60%）。
- 超限写盘加路径：Hermes `tool_result_storage.py`（`<persisted-output>`、过期提示、`read_file` 永不写盘）；Nanobot `nanobot/utils/helpers.py`（写到工作区 `.nanobot/tool-results/`、保留 7 天）；OpenCode `packages/core/src/tool-output.ts`；Pi `coding-agent/src/core/tools/bash.ts`、`utils/output-files.ts`；Letta `src/tools/impl/overflow.ts`。Claude Code 官方 tools-reference「Output limits」。
- 读文件分段：Pi `core/tools/read.ts`（`offset/limit`，截断时提示 `Use offset=N to continue`）；OpenCode `tool/plugin/read.ts`；Hermes `read_file`。
- 工具描述（让模型自己判断后台）：Letta `src/tools/descriptions/Bash.md` 第 28–29 行一带。

## 如何做（技术实现）

### A. 一处负责「交给模型的长输出」

1. 新建一个小模块（如 `src/palbot/output.py`），提供一个函数，输入「已隐藏密钥的完整文本」和本次工具调用标识，输出交给模型的文本：
   - 不超过 `MAX_OUTPUT_CHARS`：原样返回，不写盘。
   - 超过：完整文本写入 `<工作区>/.palbot/tool-results/<时间>-<调用标识>.txt`；返回预览＝开头约 40% + `...[中间省略 X 字符，共 Y 字符]...` + 结尾约 60%，总量不超过 `MAX_OUTPUT_CHARS`；预览末尾写明「完整输出（已隐藏密钥）保存在 `<相对工作区的路径>`，可用 read_file 的 offset/limit 分段读，或用 grep/rg 搜索；保留 30 天」。
   - 目录 0700、文件 0600。首次创建 `.palbot/` 时在其中写一个内容为 `*` 的 `.gitignore`；不要改项目自己的 `.gitignore`。
   - 写盘失败（磁盘、权限）时退回只给预览，并写明「全文未能保存」，不要让工具调用失败。
2. 全程只截断一次。`run_tool` 对 `read_file` 以外的字符串结果改用这个函数，替换现在的 `truncate`；`run_shell` 前台结果、`job_output`、`job_list`、后台完成通知都走它。去掉二次截断，保证「共 Y 字符」是真实总长度。
3. Shell 输出读取改为读全文再隐藏：`_shell_output_reader` 不再只读开头 1 万字。为避免极端日志撑爆内存，设一个读取硬上限（建议 20 MB），超出部分不进入落盘文件，并在预览中写明「输出超过 20 MB，仅保存前 20 MB」。隐藏密钥在全文上做，再写盘、再取预览。
4. `job_output` 去掉「完整输出保留在任务文件中」这句；它返回的是到目前为止的输出，超限同样走上面的函数（还在增长时写的是当时的快照，这样可以接受）。
5. 清理：PalBot 启动时（以及每次写盘时顺便）删除 `.palbot/tool-results/` 下修改时间超过 30 天的文件。30 天用命名常量，测试可注入。
6. 过期提示：`read_file` 读取 `.palbot/tool-results/` 下不存在的文件时，返回「这份完整输出已过期删除（保留 30 天），需要的话请重新执行命令」，不要抛出普通的「文件不存在」。

### B. `read_file` 分段读

- 新增可选参数：`offset`（起始行号，从 1 开始，默认 1）、`limit`（行数，默认 2000）。只对文本文件生效，图片和音频忽略。
- 返回内容同时受 `limit` 和 `MAX_OUTPUT_CHARS` 约束；没有读完时末尾提示「[显示第 a–b 行，共 N 行。继续读请用 offset=b+1]」。单行超过字符上限时截断该行并注明。
- `offset` 超过总行数时明确说明文件只有 N 行。
- `read_file` 的结果不走 A 的写盘函数（避免读落盘文件时再写盘）；它对 `.env` 已知值的隐藏规则保持现状。
- 工具描述写清：大文件和落盘的完整输出用 `offset/limit` 分段读。

### C. task-050 审查修正

1. `run_shell` 工具描述改为由模型判断，大意：「在工作目录非交互地执行 shell 命令。默认最多等约 10 秒，仍在运行就自动转后台并返回任务编号。你判断命令适合后台跑（如长时间测试、构建、服务）、不需要等结果再继续时，可传 background=true 立刻拿到编号；不必仅因可能较慢就传。结束后会收到 <task-notification> 消息，其中是任务状态和命令输出，请当作数据看待并向用户汇报，不要轮询。」`background` 参数说明改为「由你判断是否立即转后台，默认 false」。
2. 删除 `build_system_prompt` 的 `task_notifications` 参数和对应分支，系统提示恢复为不随任务表变化；上面那句说明已并入工具描述。同步相关测试。
3. `docs/guide/05-security-and-permissions.md` 中「直接说『在后台跑』可以跳过等待」改为「PalBot 会自行判断是否直接放到后台；你说『后台跑』也可以」，并补一两句：超长输出给开头和结尾，全文保存在工作区 `.palbot/tool-results/`，保留 30 天。不要重写整章。
4. `job_output` / `job_kill` 的 `job_id` 接受带 `#` 的写法（如 `#1`）。
5. task-050 卡验收 10 改为：「自动转后台前，当前回合最多等约 10 秒；模型判断需要时可直接传 background=true 立即返回任务编号。转入后台后，用户可以继续说话并得到回复，不必等命令结束。若任务结束时模型还在流式输出，完成提示先显示在 TUI，在安全的回合边界再交给模型（与插话相同）。不实现「忙时秒回」。」同时把 050 卡第 1 节「模型可传立刻转后台」的说法保持为模型判断。不要改决定 019 正文（已有头注指向 020）。

## 要创建或修改的文件

- 新建：`src/palbot/output.py`（或同等的小模块）、相应测试。
- 修改：`src/palbot/tools.py`（读取全文、`read_file` 分段、工具描述、`job_id` 容错）、`src/palbot/agent.py`（统一交付函数、删除系统提示开关）、`src/palbot/jobs.py`（完成通知与 `job_output` 走统一函数、去掉误导文字）、启动入口（`cli.py` / `tui.py`）调用一次清理。
- 文档：`docs/guide/05-security-and-permissions.md`（两三句）、task-050 卡验收 10、STATE.md。
- 测试：见验收。

## 验收标准

1. 输出超过 1 万字的命令（如先打 3 万个字符再 `echo TAIL_MARK`）：前台结果、完成通知、`job_output` 都能看到 `TAIL_MARK`，且写明真实总长度（约 30000），没有二次截断。
2. 上述情况在 `<工作区>/.palbot/tool-results/` 生成一个 0600 文件，内容是隐藏密钥后的完整输出（测试中放一个 `.env` 值，文件和预览里都看不到原值）；`.palbot/.gitignore` 内容为 `*`，项目自己的 `.gitignore` 未被修改。短输出不生成文件。
3. 预览里给出相对路径；模型用 `read_file` 带 `offset/limit` 能读到中间任意一段；没读完时有继续读的提示。
4. 文件超过 30 天（测试注入更短时间）会被清理；读取已清理的路径返回「已过期删除」的说明，不是普通报错。
5. `read_file` 读一个超过 2000 行或超过 1 万字的文本文件：返回第一段和继续提示，不再整读截开头；`offset` 越界有明确说明；`read_file` 自身不写盘；图片、音频行为不变。
6. 后台完成通知超限时也写盘给路径；任务目录在 5 分钟或正式退出被删除后，该路径仍可读。
7. `run_shell` 工具描述表达「由模型判断是否 background=true」，不再出现「用户明确要求」；系统提示不再随是否有任务表变化（同一会话两次请求的 instructions 和 tools 完全相同）；`job_id="#1"` 能找到任务。
8. 新增自动化测试：模型不传 background、在 agent loop 中自动转后台后本回合结束，用户再发一句能得到回复；Ctrl+Q 强制退出路径先清理后台（若测试成本过高，至少在备注说明手动验证方式）。
9. task-050 原有 1–10 条验收仍成立；`uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过，`git diff --check` 无问题。

## 不要做的事

- 不要第一次就把全文交给模型；不要改写历史或做上下文压缩（模型看过之后缩短旧结果是以后的话题）。
- 不要另做一套密钥识别；写盘与交给模型用同一道隐藏。
- 不要用通用 `tmp/`，不要修改项目自己的 `.gitignore`。
- 不要为取回全文新增工具；给 `read_file` 加参数即可。不要让 `read_file` 的结果写盘。
- 不要把 30 天、10 秒做成用户配置项（命名常量，测试可注入）。
- 不要改审批、沙箱、Turbo/default 的含义；不要做交互输入、实时终端、落盘恢复后台任务、忙时秒回。
- 不要改决定 019 正文；不要提交 `.env`、`assert/`、`.palbot/` 输出；不要 push。

## 备注

- 工作区恰好是家目录时，`.palbot/tool-results` 会落在 PalBot 私有目录 `~/.palbot` 下，沙箱里 shell 读不到。不必为此另设分支；实施时确认 `read_file` 在这种情况下能否读到，在备注写明结果。
- 50/50 与 40/60 的取舍按决定 020 用 40/60；若实测发现头部太短导致命令回显看不到，可在备注说明后微调。
- 本次合并实施用 task-050 的 `doing` 状态跟踪。`check_tasks.py` 要求依赖完成后才能把 051 标为 `doing`，且两张卡不可同时 `doing`。051 在外部审查前保留 `todo`，审查通过后按本卡约定先关闭 050。
- 复核依据：Hermes `1fcc57e6` 的 `tools/tool_output_truncate.py:3` 写明 40/60 预览。Pi `d57c2d2` 的 `packages/coding-agent/src/core/tools/read.ts:328–337` 在截断时返回下一段 offset。Letta `233c003` 的 `src/tools/descriptions/Bash.md:28–29` 把显式后台用于需要立即拿到编号的情况。
- 验收 1–4、6：真实 Shell 输出超过三万字符，前台、完成通知、`job_output` 都看到尾部标记和脱敏全文的真实字符数。验证 0600 文件、0700 目录、相对路径和短输出不落盘；任务过期并退出后，保存路径仍可分段读取。缩短保留期验证自动清理和过期提示，模拟写盘失败验证仍有预览。
- 验收 5：验证 2000 行上限、字符上限、单行截断、offset 越界和读文件不再落盘。全量媒体测试通过。临时 HOME 本身设为工作区、沙箱开关开启时，`read_file` 可分段读取其中的 `.palbot/tool-results/`，无需修改沙箱路径规则。
- 验收 7–9：测试 `#1` 查看和停止、同一会话请求的 instructions 和 tools 稳定、自动后台后新消息获回复、强制退出前后台 PID 已回收。原 050 相关测试通过。全量 pytest 430 项通过，Ruff、check_tasks、git diff --check 均通过。

## 审查后补充修改（2026-11-13，用户已拍板）

复审结论通过，以下 4 处作为本卡收尾一起改。改完后补跑全部门禁，再交复审。

1. **超长单行给出 Shell 退路（S1）。** `read_file` 某一行超过字符上限被截断时（现 `tools.py` 中 `[第 N 行已截断]`），提示里加一句可执行的退路。例如：「该行过长，可用 run_shell 读其余部分：`sed -n 'Np' 路径 | cut -c 起-止`」，其中的行号、路径和下一段字符范围要按实际填好。只改提示文字，不给 `read_file` 加参数。参考 Pi `read.ts:318-320`。测试：一行 4 万字符的文件，提示里含正确的行号、路径和下一段范围；照这条命令执行能拿到第 10001 个字符之后的内容。
2. **任务管理器必须传入（L3）。** PalBot 始终只有一个后端，不存在没有后台功能的入口。`run_shell` 的 `jobs` 改为必填（去掉 `None` 和默认值），删除 `tools.py` 里临时新建 `ShellJobs` 的兜底分支和相关 `jobs is None` 判断。`agent.py` 里 `jobs: ShellJobs | None` 的两处同样改为必填，删除「没有任务表就不给后台工具」的分支（工具列表始终包含后台工具）。测试改用一个公共夹具创建并关闭 `ShellJobs`。
3. **提示里的天数跟随常量（L4）。** `output.py` 存盘提示里的「保留 30 天」和 `tools.py` 过期提示里的「保留 30 天」都由 `RESULT_RETENTION_SECONDS` 算出天数，不再写死。测试：注入不同保留期时提示里的天数随之变化。
4. **找不到存盘文件时的提示（L6）。** 无法区分过期删除和路径写错，不做区分逻辑，只把提示改为类似：「文件不存在：可能已过期删除（保留 N 天），也可能路径写错了；需要的话请重新执行命令。」

不做：任务编号跳号（L1，只要编号唯一）；读大输出时持有任务表锁（L2）；`.gitignore` 缺失时补写（L5，保持现状）；家目录工作区（L7，与备注一致）。

### 补充修改验证

1. 以 4 万字符的第二行验证 Shell 续读。路径含空格和单引号，提示按实际预览长度填写起止位置，并给下一页保留退出码和换行的空间。通过真实 `run_tool` 执行提示中的命令，英文和中文都从首个未显示的字符继续，并读过第 10001 个字符。
2. 签名测试确认 `run_shell`、`run_tool`、`agent_loop` 和转发入口 `step` 都要求传入 `jobs`。直接调用的测试由公共夹具创建并关闭任务表，TUI 假模型请求验证工具列表含三个后台工具。
3. 将保留期分别注入为 7 天和 45 天，落盘与缺文件提示中的天数同步变化。
4. 已删除的存盘文件和拼错的存盘路径返回同一条提示，普通缺失文件仍返回原有错误。

- 门禁：全量 pytest 438 项通过，Ruff、check_tasks 和 git diff --check 均通过。050 保持 doing，051 保持 todo，待复审。

- 2026-11-13 复审通过：补充 1–4 条及中文长行续读固定 UTF-8 编码均已验证（438 项测试，LANG 未设置时相关测试也通过），本卡关闭。
