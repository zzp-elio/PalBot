---
id: task-042
title: 待讨论事项汇总（备忘卡：日志、输出隐藏长度下限、/permissions、插话附件、全局状态等）
status: todo
depends_on: [task-041]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> ## ⚠️ 本卡只是备忘，不是实施卡
> **每一项都要先和用户讨论、拍板，再拆成单独的任务卡去做。Codex 不要直接实施本卡里的任何一项**，也不要把本卡改成 doing / done。
> 某一项拆出新卡后，在本卡对应条目后面注明「→ task-0NN」。全部拆完后，由用户决定本卡的状态。

> 优先级：P2。来源：用户 2026-11-11 的要求（日志）、Mika 的多次审查（S14/S16/S19/S20、task-036 审查的低等级问题）。行号已于 2026-11-11 对 b20cbed 核实（038 提交 3743f07 后已更新受影响的行号），拆卡时以当时的代码为准。

## 为什么做

这些事都不紧急，或者需要先讨论方向，但不记下来就会忘。集中放在一张卡里，避免散落在对话和审查报告里（审查报告在 Mika 的工作区，Codex 看不到）。

## 条目

### 1. 日志系统（用户明确要求，优先讨论）

→ [task-044](task-044.md)（2026-11-11 拍板，决定 015）

- **要求**：Agent 运行时的关键事件要落日志，能在事后掌握全流程、及时捕获异常。用户点名**必须记录** `reasoning_stale`（`invalid_encrypted_content`）这类事件。
- **现状**：PalBot 没有调试日志；`invalid_encrypted_content` 只在 `agent.py:180-186` 被捕获，生成 `wire.py:21-26` 的 `reasoning_stale` 墓碑写进会话历史，然后重试一次。用户观察到它**触发频率很高**（例如 2026-11-11 15:25 的会话里出现过）。
- **还要查的**：为什么频繁出现。常见原因有三类：中途换了模型或账号 / Key（中转站代理池切换）、请求参数前后不一致、本地历史被改过。先只读查清触发时机，再决定是修复还是只记录。
- **已有调研**：之前在对话中调研过 OpenCode、Pi、Codex、Hermes、nanobot 的调试日志做法，**结论还没写进 `docs/research/`**，讨论前先补成调研笔记（带 commit 和文件行号）。
- **讨论方式**：用户要求一层一层讲解（日志写到哪、记哪些事件、级别、轮转、敏感信息怎么处理），拍板后再写决定和任务卡。

### 2. `run_shell` 输出隐藏值的最小长度

→ [task-045](task-045.md)（2026-11-12 拍板，决定 016；根因按配置分离处理，不再做隐藏长度下限）

- **问题**：`redact_shell_output`（`tools.py:303` 起）对 `.env` 里**所有非空值**按原文替换。如果某个值很短（比如 `1`、`true`、`dev`），输出里所有同样的字符都会被换成 `[已隐藏:NAME]`，输出就乱了。
- **参考**：Hermes `agent/redact.py:404-415` `_looks_like_opaque_credential`（少于 12 个字符的值不当作密钥，长值再看字符组成）；Codex `codex-rs/secrets/src/sanitizer.rs:15` `redact_secrets` 按已知密钥格式的正则匹配，而不是按值替换。
- **待定**：最小长度取多少；名字明确是密钥的变量（`*_API_KEY` 等）是否不受长度限制。

- **2026-11-12 讨论（尚未拆卡）**：根因不是「最短隐藏长度」，而是 `.env` 里密钥和普通配置混放。已拍板：
  - `.env` 只放不想让别人拿到的内容：`PALBOT_API_KEY`、`TELEGRAM_BOT_TOKEN`、`OWNER_ID`（身份信息也留在 `.env`）。
  - 普通设置（模型、审批模式、沙箱、工作区、日志级别等）放到 `~/.palbot/config.toml`。
  - `config.py` 继续当读取器：读 TOML + 读 `.env`，校验并合成 `Config`；用户不改这个 `.py`。
  - 格式用 TOML（与 Codex 相同；Python 3.11+ 自带 `tomllib`；可写注释）。先只做一个文件，不做 Codex 那种多层合并。
  - `PALBOT_BASE_URL` 仍是灰区（普通地址进 TOML，私有中转可留在 `.env`），拆卡时再定。
  - 日志「隐藏 `.env` 里出现过的全部值」在此约束下成立，不再需要长度下限和 `_CONFIG_FIELDS` 例外名单。task-044 审查里的这个问题一并在这里解决。

- **2026-11-12 补记**：已拆为 [task-045](task-045.md)。`base_url` 已定放进 TOML（决定 016）；若不想写在 TOML 里，仍可通过环境变量回退。上一段「仍是灰区，拆卡时再定」是拆卡前的记录，已由 016 取代。

### 3. `/permissions`：查看本会话已允许的命令

- task-038 之后「记住」只在本会话内存里。需要讨论是否做一个斜杠命令，列出本会话已允许的完整命令和文件操作，并能撤销某一条。参考 Codex 的会话审批缓存（`core/src/tools/sandboxing.rs:72-115`）、OpenMausBot 的管理界面（`src/components/CommandAllowlistDialog.tsx`）。

- **2026-11-12 讨论结论**：不做查看和撤销本会话记住的命令（退出重开即清空）。删除 `/permissions` 和 `/permission` 别名，只留 `/mode`。→ [task-049](task-049.md)

### 4. S14：忙碌时插话会丢掉附件

- `tui.py:1016-1020`：Agent 忙碌时，插话只把 `text` 放进 `input_queue`；如果只发了附件没写字，就只发出文件名拼成的字符串（`" ".join(p.name for p in attachments)`）。附件本身没有进入模型输入（`attachments` 在 `:865-866` 已经从 `pending_attachments` 取出并清空）。
- 待定：忙碌时附件是排队到下一轮，还是插话也支持多模态。

- **2026-11-12 讨论结论**：要做。插话也把附件带上，模型和空闲时一样能看到文件。→ [task-046](task-046.md)

### 5. S16：`tools.py` 模块级全局状态

- `tools.py:66-70`：`_WORKSPACE`、`_PERMISSION_MODE`、`_SANDBOX_TERMINAL`、`_APPROVAL_MEMORY`、`_APPROVAL_HANDLER` 五个模块级可变变量，`set_workspace` 等函数用 `global` 改写。和 AGENTS.md 第 41 行「不使用模块级可变全局状态」冲突。
- 现在只有一个 UI、一个会话，问题不大；以后接 Telegram / 微信 / QQ 多个渠道时，模式、记忆、沙箱、审批回调需要**按会话隔离**。等真正开始做多渠道时再改（三次法则）。

- **2026-11-12 讨论结论**：不做全局变量重构。产品是一个后台、多扇门、同一份对话（同步聊天记录）。共享模式、工作区、「记住」和历史是目标，不是问题。多渠道时要注意：审批界面按当时使用的入口呈现；各前端进同一条队列、一次只跑一个回合。这些等真正做多渠道时再处理。

### 6. S19：`agent.py` 直接 `print`

→ `:276` 并入 [task-044](task-044.md)；`:202`、`:248` 仍待讨论

- `agent.py:202`（`[思考]`）、`:248`（`[缓存]`）、`:276`（`[工具]`）在没有传回调时直接 `print`。多 UI 时应全部改成回调，核心循环不碰终端。和第 5 条一起讨论。

- **2026-11-12 讨论结论**：不做。TUI 已用回调显示思考过程和缓存命中，用户能看到的那个提示没有问题。核心里剩下的后备打印用户看不见，不影响使用。

### 7. S20：`.gitignore` 行尾注释无效

→ 并入 [task-044](task-044.md)

- `.gitignore:9`：`.palbot/          # 本地运行时数据（预留）`。gitignore 不支持行尾注释，整行会变成一条带空格和 `#` 的模式，匹配不到 `.palbot/`。修法很小：把注释挪到上一行。
- `.env.example` 变量偏少的问题已基本解决：现在 `config.py` 和 `cli.py` 读的 `PALBOT_*` 变量（API_KEY、BASE_URL、MODEL、WORKSPACE、PERMISSION_MODE、SANDBOX_TERMINAL、SANDBOX_READ_PATHS、SESSION_PATH）在 `.env.example` 里都有。拆卡时再核对一次即可。

### 8. task-036 审查里剩下的低等级问题（038 没有消解，039~041 也不处理）

- **文件工具在沙箱关闭时可写工作区外，包括 `~/.palbot`**：default 模式下 `write_file` / `edit_file` 对非敏感路径直接放行（决定 009 边界）。`~/.palbot/main.jsonl`（会话历史）、`~/.zshrc` 这类文件都能被改，且不弹窗。task-034 备注也记录了文件工具没有套用 Seatbelt 的私有目录规则（会话目录放进工作区时 `read_file` 仍可读）。待讨论：文件工具是否对 `~/.palbot`、shell 启动文件等加一组私有路径规则（参考 sandbox-runtime `src/sandbox/sandbox-utils.ts:21-37` 的 `DANGEROUS_FILES`），还是维持「沙箱关 = 信任模式」并在文档里写清楚。
- **`ToolPolicyEvaluator.__init__` 的 `workspace_dir` 别名参数**（038 后在 `security.py:300、303`）在 src 和 tests 里都没有调用方，是兼容残留。038 完成后仍在，拆一张小清理卡。

- **2026-11-12 讨论结论**：要做，见决定 [017](../decisions/017-default下写私有路径需审批.md)。Turbo 不变；default 只收紧写和改（启动脚本、`~/.palbot`），不收紧读。→ [task-047](task-047.md)。`workspace_dir` 别名一并删除。→ [task-049](task-049.md)

### 9. Turbo 下拆不开的命令绕过 Safety Floor（task-037/038 复审 L1，原有问题）

- **现象**：`split_shell_segments` 遇到换行、`$(`、反引号等拆不开时返回 `None`，`evaluate` 只对整串做底线检查，而底线规则（`SAFETY_FLOOR_PATTERNS`）按命令开头锚定。Turbo 下直接放行。复审实测（只调判定函数，不执行）：`echo $(diskutil eraseDisk JHFS+ x disk2)`、`'echo a\nmkfs /dev/x'` 在 turbo = ALLOW（default = ASK）；b20cbed 基线同样 ALLOW，不是 038 引入。`ls; mkfs /dev/x` 这种能拆开的命令三种模式都 DENY，没问题。
- **待定**：二选一或组合——(a) 拆不开时在整串里按命令边界（行首、`;`、`&`、`|`、`\n`、`(`、`` ` ``、`$(` 之后）搜索底线关键词；(b) Turbo 下拆不开的命令降级为 ASK（会让 Turbo 不再「全速」，需用户拍板）。参考 Codex 对 `bash -lc` 的解析（`command_canonicalization.rs`）和 letta-code 的 shell 解析。

- **2026-11-12 讨论结论**：做 (a)，不做 (b)。只补句子里已经写出来的危险词，然后停止；不追其他绕法。防御目标是 LLM 手抖，不是黑客。见决定 [018](../decisions/018-拆不开的命令按边界检查底线.md)。→ [task-048](task-048.md)。未来若用快速审阅模型按意图判断，见 STATE 路线图，不在本条实施。

## 验收

本卡没有代码验收。每个条目和用户讨论后，二选一：

- 拆成新卡：在条目后注明「→ task-0NN」；
- 用户决定不做：在条目后注明「不做（日期，原因）」。

所有条目都有去处后，由用户决定把本卡标成 done。

## 备注

- 本卡不改代码、不写决定。需要新决定的条目，在拆出的卡里写。
- 拆卡顺序建议：1（日志，用户最关心）→ 2（小改动）→ 7（一行修改）→ 其余按需。

- **2026-11-12**：条目均已有去处（拆卡或明确不做）。本卡是否标成 done，由用户决定。建议实施顺序：046（插话附件）→ 047（default 写私有路径）→ 048（底线边界检查）→ 049（清理）；047 与 048 都改 `security.py`，不要并行。
