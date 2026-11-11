---
id: task-015
title: 工作区沙箱限制与通配符分级权限控制（含 macOS 原生 Seatbelt）
status: done
depends_on: [task-014]
created: 2026-11-06
---

开始前先读 AGENTS.md 和 STATE.md。

## 为什么做

1. **审批疲劳与安全虚设的矛盾**：若任何只读命令（`ls`, `git status`）都频繁弹窗打扰用户，根据工业界实测（Anthropic 统计达 93%）用户会陷入“无脑点允许”的审批疲劳；但若完全不防，大模型在写代码时一旦发生幻觉（如 `rm -rf target /` 中的多余空格）或遭遇间接提示词注入（Prompt Injection），可能造成不可逆的宿主机破坏。
2. **拒绝过度设计，借鉴 OpenCode 极简模式匹配**：调研表明重型 AST 词法分析器代码沉重、难以维护；而 OpenCode (`Wildcard.ts`) 仅用 14 行代码，通过首尾锚定的通配符模式匹配（`^pattern$`）配合管道切分，既消灭了模糊正则误杀问题（如 `git commit -m "fix rm"` 不会被误杀），又简单直白、极易理解与维护。
3. **敏感凭证防窃取需求**：即使处于只读白名单放行状态，也绝不能放行读取 `.env`、AWS credentials、SSH 私钥（`id_rsa`）或会话持久化审计文件（`*.jsonl`），但需要留出 `.env.example` 供模型读取配置结构。
4. **终端执行缺乏系统内核级兜底**：若仅在 Python 应用层做检查，模型在工作区内生成恶意 Python 脚本并调用终端执行，即可轻易穿透应用层逻辑。必须为终端提供轻量、免容器依赖的操作系统内核级防护（借鉴 `nanobot` 的 macOS 原生 Seatbelt 沙箱）。

## 参考的 OSS 实现

1. **`opencode` (`packages/core/src/util/wildcard.ts` 与 `permissions.mdx`)**：
   - 极简通配符模式匹配：把 `*` 替换为 `.*`，`?` 替换为 `.`，首尾严格锚定 `^...$`；
   - 规则按序评估，“后匹配者优先”（Last Match Wins），未命中默认 `ask`；
   - 敏感文件默认拦截规则：`read: {"*": "allow", "*.env": "deny", "*.env.*": "deny", "*.env.example": "allow"}`。
2. **`nanobot` (`nanobot/agent/tools/sandbox.py`)**：
   - macOS 平台使用原生内置的 `/usr/bin/sandbox-exec`；
   - 默认禁止一切 `(deny default)`，文件写权限严格限定在工作区 `(allow file-read* file-write* (subpath ws))`；
   - 拦截宿主应用数据与家目录，环境变量强制重定向 `HOME={ws}` 和 `TMPDIR={ws}`；
   - 显式允许 `process*`, `sysctl-read`, `mach*`, `network*`，保证动态链接库、DNS 解析、Git 与开发工具链正常工作。

## 如何做（技术实现）

### 1. 架构解耦：三档权限模式与终端物理沙箱正交解耦
- **权限审批模式（Permission Mode）**：
  - `manual`（Request Review）：所有命令与工具调用必须审批；
  - `default`（Default）：工作区只读操作（`git status`, `ls`, `cat` 等）自动放行；涉及修改或未知命令唤起审批；
  - `turbo`（Turbo）：所有命令自动放行，但受硬编码的 Safety Floor（自杀性命令绝对底线）刚性制约；
- **终端物理沙箱开关（`sandbox_terminal: bool`）**：
  - 独立开关，开启后为 `run_shell` 命令套上 macOS Seatbelt 外壳，在内核层封锁工作区外部写权限。

### 2. 路径守门器（`PathGuard`）与敏感文件防护
- 所有文件路径使用 `Path.resolve()` 解析为真实物理绝对路径，阻断符号链接穿透与 `..` 越界；
- **敏感文件黑名单**（即使在只读模式下也拒绝直接读取）：
  - `.env`, `*.env`, `*.env.local` 等（但放行 `*.env.example`）；
  - 私钥证书：`id_rsa`, `id_ed25519`, `*.pem`, `*.key`；
  - 会话审计落盘：`*.jsonl`；
  - 版本控制内部元数据：`.git`。

### 3. 通配符命令分类器（`CommandClassifier`）与 Safety Floor
- 参考 OpenCode，按 `;`、`&&`、`||` 拆解复合命令，确保每个子命令独立受检；
- 采用 `fnmatch` 通配符模式匹配：
  - **白名单放行（`allow`）**：`git *`（除 push/commit 以外的常见只读，或精细匹配 `git status*`, `git diff*`, `git log*`）、`ls *`、`pwd`、`cat *`、`grep *`、`head *`、`tail *`；
  - **Safety Floor 绝对底线（`deny`）**：`rm -rf /*`, `rm -rf ~*`, `diskutil erase*`, `mkfs*`, `> /dev/*`；
  - **未匹配项**：默认返回 `ask`。
- 会话白名单缓存：当用户在审批卡片选择 `[a] 记住此类命令` 时，将该命令模式加入当前会话内存白名单。

### 4. macOS 原生 Seatbelt 沙箱（`wrap_seatbelt`）
- 借鉴 `nanobot`，在 macOS 上自动生成轻量 SBPL profile；
- 调用 `/usr/bin/sandbox-exec -p "<profile>" /usr/bin/env HOME=<ws> TMPDIR=<ws> sh -c "cd <ws> && <command>"`；
- 限制只有工作区可写，禁止写入系统及用户家目录。

### 5. 交互式审批与工具接入
- 在 `src/palbot/tools.py` 的各个工具中统一接入权限检查；
- 当遇到 `ask` 决策时，在 TUI 中展示审批卡片，支持 `[y] 允许本次`, `[a] 记住`, `[n] 拒绝`。

## 要创建或修改的文件

- **创建**：`src/palbot/security.py`（实现 `PathGuard`、`CommandClassifier`、`WildcardMatcher` 与会话审批缓存）
- **创建**：`src/palbot/sandbox.py`（实现 macOS Seatbelt 包装器 `wrap_seatbelt`）
- **修改**：`src/palbot/config.py`（增加 `workspace_dir`, `permission_mode`, `sandbox_terminal` 配置项）
- **修改**：`src/palbot/tools.py`（接入 `PathGuard`、`CommandClassifier`、环境变量脱敏与 Seatbelt）
- **修改**：`src/palbot/tui/app.py`（集成交互式审批卡片组件）
- **新增测试**：`tests/test_security.py`（全面覆盖路径逃逸、敏感文件屏蔽、通配符命令匹配、Safety Floor 拦截、Seatbelt 命令包装）

## 验收标准

1. **敏感文件防泄漏**：尝试读取 `.env`、`~/.ssh/id_rsa` 时被直接拦截报错；读取 `.env.example` 正常放行。
2. **符号链接与路径逃逸防御**：`../` 逃逸或指向外部的软链接全部被拦截在工作区内。
3. **通配符命令匹配与管道切分**：
   - `echo hi; rm -rf /` 能精准切分并在后半段触发 Safety Floor 拒绝；
   - `git commit -m "fix rm"` 不会被误杀，正常按 `git *` 或只读规则放行；
   - 未知命令（如 `pytest tests/`）在 Default 模式下返回 `ask` 待人工审批。
4. **Turbo 模式安全底线**：即使在 Turbo 模式下，自杀性命令（如 `rm -rf /`）依然绝对阻断。
5. **Seatbelt 沙箱包装**：开启终端沙箱时，命令被正确包装进 `/usr/bin/sandbox-exec` 并重定向 `HOME`/`TMPDIR`。
6. **测试与规范验证**：`uv run pytest tests/test_security.py` 及全量测试全绿，`python3 scripts/check_tasks.py` 检查通过。

## 不要做的事

- 不要引入复杂的 AST 语法分析树或分词状态机，保持 OpenCode 风格的极简通配符模式匹配。
- 不要引入 Docker、Podman 或 MicroVM 虚拟机，保持本地原生毫秒级响应。
- 不要为每一条命令都死板弹窗，保留会话级白名单记忆以消灭审批疲劳。

## 备注

- **未来演进（LLM 审批模型 / Assisted Permissions）**：正如大厂最新趋势（如截图中的 Auto/Preview 和 Assisted Permissions），后续可在路线图中增加“专职审批模型（LLM Judge / Evaluator Agent）”，在工具调用前进行动态语义风险评估，与本卡的静态通配符/沙箱规则无缝衔接。
- 后续替代：Seatbelt 规则见 task-034 / 决定 007。task-028 移除了 `*.jsonl` 拦截。子进程环境和输出隐藏见 task-033 / 决定 006。会话授权见 task-038 / 决定 011。当前 TUI 文件为 `src/palbot/tui.py`。
