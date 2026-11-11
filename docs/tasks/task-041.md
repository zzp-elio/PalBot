---
id: task-041
title: 文档整批更新（guide/05 重写、testing、STATE 路线图、README、guide 与 research 索引、已完成卡追加备注）
status: done
depends_on: [task-040]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 决定编号：011 = task-038，012 = task-037（TUI 外部文本），013 = task-039（依赖目录证书），014 = task-040（git branch）。

> 优先级：**P1**。来源：Mika 的文档过时检查（2026-11-11 13:30，共 63 条）和 task-036 审查里的文档问题。下面已剔除被 b20cbed 之前的提交解决、或会被 task-037~040 改变的条目，剩下的整理成清单。
> **以 task-040 完成后的代码为准**：动手前把每一条都对着当时的代码重新核对一遍；行号可能漂移，以文件中的原文为准。如果某条已经不成立，在本卡备注里写明跳过及原因，不要硬改。
> 本卡只改文档（外加一行代码注释 C1），不改任何代码逻辑。**决定文件的正文一律不改**；已完成任务卡只在「备注」末尾追加。

## 为什么做

guide/05 整篇还是 task-015 时代的方案（环境变量清洗、`deny mach-lookup`、`tui/app.py`、「本会话记住此类命令」），和现在的代码几乎都对不上；testing.md 写着「88 个测试、11 个模块」；STATE 路线图还挂着已经做完的「权限控制」；README 说 `uv run palbot` 是 CLI，实际默认是 TUI。新人或 Codex 照着这些文档理解系统，会被带偏。

## 参考的 OSS 实现

- 现行行为的依据：决定 005（协作式中断）、006（环境变量与输出隐藏）、007（Seatbelt 路径）、008 和 013（证书与敏感路径）、009 和 014（复合命令与 git branch）、011（只记完整命令、本会话）；task-034~040 的卡与 `docs/research/task-034~036` 调研记录。
- guide 里需要讲沙箱规则顺序时，直接引用 `docs/tasks/task-034.md` 的规则表和 `src/palbot/sandbox.py`，不另写一份容易漂移的副本。
- 本卡是文档整理，不涉及新的技术方案，不需要再查 OSS。
- 2026-11-11 追加了 task-037/038 复审（Mika）发现的文档尾巴：L3、L4、L5（见 E、H、I、J 各节标「复审追加」的条目）。L2（shell 侧 `.env.example` 豁免大小写）是代码改动，放在 task-043。

## 如何做（技术实现）

### A. guide/05-security-and-permissions.md：整篇重写

旧文对应审计条目 G5-0 ~ G5-10。重写后的结构建议：威胁模型 → 两层分工（mode 管动作、沙箱管范围）→ 各层规则 → 边界与已知不防的事 → 代码位置表。必须写到：

1. **mode 管动作**：manual / default / Turbo 三种模式各自对 Shell 和文件工具的处理；default 下文件工具对非敏感路径直接放行，**包括工作区外**；mode 不区分工作区内外。
2. **沙箱管范围**：默认关闭（`config.py`）；开启后 Shell 走 Seatbelt，文件工具由 `safe_path` 限制在工作区内；规则顺序引用 task-034 的规则表；HOME/TMPDIR 重定向到工作区、`PALBOT_SANDBOX_READ_PATHS`、`~/.palbot` 屏蔽与媒体目录只读、会话路径冲突时拒绝运行；`.venv`/`site-packages`/`.cache` 下 `.pem` 的例外（决定 013）。
3. **Shell 审批**（决定 009、014）：复合命令按 `&&`、`||`、`;`、`|` 拆段逐段判断，最后命中的规则生效；重定向、`$(`、反引号、换行、未闭合引号一律审批；危险参数例外；`git branch` 只读白名单；带引号的危险参数仍审批。
4. **安全底线**：按 `SAFETY_FLOOR_PATTERNS` 和 `SENSITIVE_COMMAND_REGEXES` 的实际清单写，在所有模式（含 Turbo）下对整串和每一段检查；**不要写能挡住 osascript**（它不在底线里）。
5. **记住**（决定 011）：只记完整命令（去首尾空白后一字不差）、只在本会话内存里、重启或换工作区即清空；manual 模式也能用；底线先于记忆。写一句「`~/.palbot/permissions/` 已不再使用，可手动删除」（如果 038 已写在决定 011 里，这里链接过去即可）。
6. **敏感文件**：按 `is_sensitive_path` 的实际规则写（`.env*` 放行 `.env.example`、`.git`/`.ssh` 目录、`id_*`、`.pem`/`.key`，**不分大小写**，见 038）。写清 shell 侧和文件工具的差别：`run_shell` 的敏感检测只覆盖 `.env*`、`~/.ssh`、`id_*`、`/etc/passwd` 等（`SENSITIVE_COMMAND_REGEXES`），**不含 `.pem`/`.key`/`.git`**，`cat k.PEM`、`cat .GIT/config` 在 default 下放行，靠沙箱；`.env.example` 的 shell 豁免在 task-043 后不分大小写。
7. **环境变量**（决定 006）：子进程继承完整环境，`run_shell` 输出按原值隐藏成 `[已隐藏:NAME]`；挡不住编码、写文件、联网发送。
8. **边界（必须写明，不夸大）**：
   - 沙箱只管文件路径，**不管网络和 mach/IPC**，联网发送和借系统服务做事都挡不住（删掉旧文「deny mach-lookup 内核级绝缘」的说法）；
   - 沙箱关闭时，default 下文件工具可写工作区外的非敏感文件（包括 `~/.zshrc`、`~/.palbot` 下的会话文件）；
   - **M3**：default 下 `cat .e*`、`head .env*`、`grep -r KEY .` 不会被拦，沙箱关时 shell 展开后能读到 `.env`；Shell 读 `.env` 的防护靠沙箱，沙箱关时只是尽力而为（task-040 备注）；
   - 已继承的环境变量、已存在的硬链接，沙箱都管不了。
9. 弹窗类名写 `ApprovalModal`（`tui.py`），按钮写 038 之后的实际文字；文中所有 `src/palbot/tui/app.py` 改为 `src/palbot/tui.py`。

### B. STATE.md

- S1：「当前焦点」改成如实的现状：001~040 的完成情况一句话即可，删掉过时的分卡描述（034/035/036 那几行已被 038~040 改变）。
- S6：路线图删掉「调研并实现：权限控制」（已由 015/026/028/033~040 覆盖），改为一行「权限相关的后续事项见 task-042」。
- S8：「上下文压缩与 prompt cache」改成「上下文压缩」（prompt cache 已由 004/009/021 完成）。
- S9：「崩溃恢复」改成「崩溃恢复（进程级；会话层的未配对调用修复与逐条落盘已由 005/007 完成）」。
- S10：「以后再做：并行执行工具」和「以后再做：我记得 Response API 支持什么 tool 并行？」合并成一行。
- 路线图其他用户写的条目**原样保留**，不改措辞。

### C. AGENTS.md

- A1：「目录约定」代码块补两行：`docs/guide/  # 技术专论（可直接修改，以代码为准）`、`docs/testing.md  # 测试说明`；再补 `README.md`。只加行，不改其他内容。

### D. README.md

- R1：`uv run palbot  # 运行 PalBot CLI` 改成「启动 PalBot（默认 TUI；加 `--cli` 用命令行；stdin 不是终端时自动用 CLI）」（依据 `src/palbot/__main__.py:8-15`）。
- R2：加一句「先把 `.env.example` 复制为 `.env` 并填写三项必填配置，可选项见 `.env.example`」。

### E. docs/decisions/README.md（规则说明，不是决定本身，可以改）

- D1：规则补一句「局部替代」的写法，和 AGENTS.md 第 30 行一致：新写决定，旧决定开头加一行「已被 NNN（局部）取代」，旧正文和状态行不动。
- D2：示例文件名 `001-事件处理与秒回.md` 换成真实的 `001-使用OpenAI-Responses-API.md`。
- D10（复审追加 L4）：决定 003、009 的开头说明仍写「审批记忆已由 010 局部替代」，而 010 已被 011 取代。按规则**只在 003、009 开头再加一行**「其中审批记忆部分：010 已被 [011](011-审批记忆只记完整命令且仅本会话.md) 取代」，不改原有开头行和正文。这是本卡对 `docs/decisions/0*.md` 唯一允许的改动（见验收 4）。

### F. docs/guide/README.md、guide/01、guide/03、guide/04

- G1（guide/README :16）：死链 `src/palbot/tui/app.py` 改为 `src/palbot/tui.py`；专题五的代码列补 `security.py`、`sandbox.py`。专题五的痛点描述里「环境变量脱敏」「跨进程借刀杀人」改成和重写后的 guide/05 一致。
- G2（guide/README :12、:14）：渲染和输入只列了 `cli.py`，补上 `tui.py`（默认入口）。
- G01-1（guide/01 :231）：「当前 TUI 的 Ctrl+C 还不会真正停止后台线程，留给 task-032」改为「Ctrl+C 的协作式取消已由 task-032 实现，见决定 005」。
- G01-2（guide/01 :5、:174、:272-274、:283）：在第一次提到 `cli.py` 渲染层的地方注明「TUI（`tui.py`）用同样的回调接口」，不必逐处改。
- G03-1（guide/03 :47-71、:250 附近）：在开头加一段说明：「本篇讲的是 `--cli` 入口；TUI 里 agent 跑在 worker 线程（`tui.py` 的 `@work(thread=True)`），Ctrl+C 靠 `TurnControl` 协作式取消，见决定 005」。「Agent 核心执行循环必须留在主线程」这一结论注明只对 CLI 成立。
- G03-2（guide/03 :17、:33）：`run_command` 改为 `run_shell`。
- G04-1（guide/04 :5、:245）：会话路径引导处补上 `tui.py`。

### G. docs/testing.md

- T1（:18）：「全套 88 个测试耗时约 1 秒」改成不写死数字，例如「全套测试数秒内跑完，数量以 `uv run pytest` 输出为准」。
- T2（:24 起的表）：「11 个测试模块」改为实际数量（现在 `tests/` 下有 21 个 `test_*.py`，以 040 完成后为准），表里补齐缺的模块：`test_security`、`test_sandbox`、`test_sandbox_live`（需要 macOS sandbox-exec）、`test_tui_approval`、`test_turn_control`、`test_media`、`test_tools_multimodal`、`test_wire_multimodal`、`test_multimodal_dual_basket`。每行一句话说清测什么。
- T3（:34，test_tools 那一行）：「防 `../../etc/passwd`、防读写工作区外任意目录」改为「mode 和沙箱分开管：敏感文件任何模式都拒；工作区外路径只在沙箱开启时拒」。
- T4（:54）：`python3 scripts/check_tasks.py` 改为 `uv run python scripts/check_tasks.py`。

### H. docs/research/README.md

- RR1（:3）：参考项目列表改成「见各篇」，或补全（nanobot、letta-code、Pi、OpenCode、sandbox-runtime、OpenClaw、Open Duet、OpenMausBot、Comma 等实际用过的）。
- RR2：索引补上漏掉的：`agent-permissions-and-security.md`、`multimodal-agent-design.md`、`pi-agent-loop.md`、`session-write-timing.md`、`single-window-persistence.md`。
- RR6（复审追加 L4）：索引补上 `task-037-textual-markup.md`（task-037 / 决定 012）、`task-038-session-approvals.md`（task-038 / 决定 011），以及 039、040 完成时新增的调研记录。

### I. 已完成任务卡：只在「备注」末尾追加，不改正文

- TK1（task-015）：追加一行：「后续被取代的部分：Seatbelt 规则 → task-034 / 决定 007；拦截 `*.jsonl` → task-028 已去掉；环境变量清洗 → task-033 / 决定 006；会话白名单记忆 → task-038 / 决定 011；文中的 `tui/app.py` 实际是 `src/palbot/tui.py`」。
- TK2（task-026）：追加：「『本会话记住此类命令』与 `handler -> bool` 已先后被 task-036（决定 010）、task-038（决定 011）取代」。
- TK3（task-028）：在现有两条备注后再追加：「按父目录通配符记忆外部路径已被 task-036 删除；当前记忆规则见 task-038 / 决定 011」。
- TK7（task-035）：追加「记忆部分见 task-036、task-038」。如果 task-040 已在 035 备注里追加了 M2 那行，这里只补记忆这一句。
- task-034、task-036：分别检查 task-039、task-038 是否已追加「已被取代 / 已修复」的说明；没有就补一行，有就不动。
- TK8（复审追加 L5，task-037）：备注里 Codex 写的「证书和 git branch 修复由 task-038 重新排期」不准确。**只在备注末尾追加**一行更正：「更正（2026-11-11 复审）：证书（M1）和 git branch（M2）修复卡是 task-039、task-040；037 漏掉的附件文件名、顶栏路径见 task-043。」不改原句。

### J. 一行代码注释

- C1（`src/palbot/tools.py:4`）：「所有文件与 Shell 操作均受工作区沙箱与分级权限控制机制约束。」改为「文件与 Shell 操作先按权限模式判断；沙箱默认关闭，开启后 Shell 走 Seatbelt，文件工具限制在工作区内。」只改这一行注释。
- C2（复审追加 L3，`src/palbot/security.py` 模块文档字符串第 6 行）：「文件工具放行非敏感路径，审批记忆沿用既有优先级」改为「文件工具放行非敏感路径；本会话精确授权（决定 011）只覆盖需要询问的操作，安全底线和明确拒绝优先」。只改这一行注释，不动代码。

## 要创建或修改的文件

- A~J 所列文件、STATE.md 及本任务卡。
- 复审的 014 版本说明移到 research，决定正文保持已提交版本。

## 验收标准

1. 上面 A~J 每一条在本卡备注里标「已改 / 跳过（原因）」。
2. guide/05 里每个关于行为的说法，都能在当前代码或决定 005~014（012 是 TUI 外部文本按字面渲染，属 task-037） 里找到依据；不出现 `tui/app.py`、`deny mach-lookup`、「清洗子进程环境变量」「本会话记住此类命令」「总是允许」这些旧说法（`rg` 检查）。
3. `rg -n "tui/app.py" docs README.md` 无结果；`rg -n "run_command" docs/guide` 无结果。
4. `git diff --stat` 里决定文件（`docs/decisions/0*.md`）**只有 003、009 各在开头加的一行（D10）**，其他决定没有任何改动；已完成任务卡的 diff 只出现在「备注」末尾。
5. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 全部通过（本卡不改代码逻辑，测试数应与 040 完成时相同）。

## 不要做的事

- 不改功能逻辑或测试，不重写已完成卡的历史正文。

## 备注

剔除的审计条目及原因（供核对，不要再做）：

- **已解决**：S4（修复卡 037~040 已建）、S5（036 已提交，不再是半成品）、D3（003 正文已恢复为原文，只保留开头说明；357bbba 那次按约定不追溯）、D8（两条「用户确认」用户已当面确认，保留）、RR3（agent-permissions-and-security.md 开头已加过时说明）、G3（「Comma」在 `oss-ref/comma` 存在，不是错误）。
- **会被 038 改变，由 038 负责**：D9（决定 010 被 011 取代）、C2~C4（审批回调签名、`remember_session` 命名已由 038 处理；**security.py 模块注释 038 没改，已转回本卡 J 节 C2**）、task-036 的「已被取代」备注。
- **由 039 / 040 负责**：S2、D6、RR4、TK6 的 034 部分（M1）；S3、D7、RR5、TK6 的 035 部分（M2）。
- **转到 task-042（待讨论）**：S7（路线图补待办）、A2（模块级全局状态）、C5（`.gitignore` 行尾注释）。
- **按审计建议不改**：D4（003 状态行，开头说明已写清替代关系，状态行属于正文，不动）、D5（003 历史正文）、TK4（task-034 行号漂移，历史卡正常现象）、TK5（task-034「035 负责」措辞，历史记录）。

### 逐项验收

| 清单 | 结果 |
|---|---|
| A1–A9 | 已改。指南分别说明 mode、Seatbelt、逐段审批、底线、本会话精确授权、敏感路径、环境值、保护边界和实际弹窗。PEM 例外以 039 复审后的决定 013 为准。 |
| B（S1、S6、S8、S9、S10） | 已改。更新焦点，路线图其余条目保留。 |
| C（A1） | 已改。目录约定补入 guide、testing 和 README。 |
| D（R1、R2） | 已改。补三项配置和 TUI/CLI 入口说明。 |
| E（D1、D2、D10） | 已改。更新规则示例，003、009 各追加一行替代说明。014 版本说明移到 research，决定正文恢复为 `62f1e13` 的版本。 |
| F（G1、G2、G01-1、G01-2、G03-1、G03-2、G04-1） | 已改。修正索引链接、回调、Ctrl+C、CLI 主线程范围、工具名称和会话入口。 |
| G（T1–T4） | 已改。实际有 20 个测试模块，表格逐项与 `tests/test_*.py` 核对一致。去掉旧耗时与旧命令，修正文件工具范围。 |
| H（RR1、RR2、RR6） | 已改。索引覆盖所有调研文件，039、040 分别指向 034、035 调研里的对应章节。 |
| I（TK1、TK2、TK3、TK7、TK8） | 已改。五张已完成卡均只追加备注。034、036 已有对应说明，跳过重复追加。 |
| J（C1、C2） | 已改。AST 比对确认两处差异仅为模块文档字符串。 |

- 现行指南和 README 的旧 TUI 路径、指南里的旧工具名及 guide/05 的旧术语均已清除。全量 `docs/` 检索仍命中 task-015 的历史正文及本卡原审计文字，按历史保留规则处理。新增相对链接的目标文件均存在。
- 全量 pytest **333 项通过**，与 task-040 一致。Ruff、`check_tasks` 和 `git diff --check` 均通过。

### 复审补充

1. 014 版本说明移到 research。决定正文与 `62f1e13` 逐字一致。Homebrew Git 2.49.0 和 Apple Git 2.54.0 的只读对照样本结果一致。[调研记录](../research/task-035-shell-permissions.md#决定-014-的-git-版本说明)
2. guide/05 补充 Turbo 无法拆段时的底线检查边界，并指向 task-042 第 9 条。用无害的命令替换和换行样本实测审批判定。
3. guide/05 开头新增导读与 10 条命令对照表，原正文置于细则。前三个模式列均调用当前判定函数验证，沙箱列使用临时工作区实测并引用 task-039 的联网安装结果。
4. 全量 pytest 333 项通过，Ruff、`check_tasks` 和 `git diff --check` 均通过。
