---
id: task-053
title: 临时文件放进工作区 .palbot/tmp：系统提示告知路径、沙箱 TMPDIR 指向它、启动清理过期文件
status: done
depends_on: [task-052]
created: 2026-11-13
---

开始前先读 AGENTS.md 和 STATE.md。

> 行号以 PalBot `48e7482` 加 task-052 未提交改动为准，实施时再核对。
> 未经用户审核同意，不要开始改代码。

## 为什么做

1. 实测：读简历 PDF 时，模型用 shell 把页面渲染成 `/tmp/resume-page.png`，再用 `read_file` 看图。这样有三个问题：
   - `/tmp` 是全机共用目录，含个人信息的中间文件留在那里，PalBot 也不删；
   - 沙箱开启时，`read_file` 只能读工作区（`tools.py` `safe_path` 第二层），Seatbelt 也没有给 `/tmp` 写权限，这条路走不通；
   - 重启后 `/tmp` 被清空，事后无法追溯模型当时看到的是什么。
2. 系统提示（`agent.py:28` `SYSTEM_PROMPT`）没有告诉模型临时文件该放哪里，所以它只能按习惯用 `/tmp`。
3. 沙箱内 `TMPDIR` 被设为工作区根目录（`sandbox.py:204` `TMPDIR={ws}`），`mktemp` 之类的命令会把临时文件直接散落在工作区根目录，可能被 git 看到。
4. 工作区里已经有 `.palbot/`（`output.py:36-46`）：权限 0700，里面放一个内容为 `*` 的 `.gitignore`，已有 30 天过期清理。临时文件放进 `.palbot/tmp/` 能直接复用这些机制。

## 如何做（技术实现）

### A. 目录准备（`output.py`）

1. 把 `_save` 里「建 `.palbot/`（0700）+ 首次写 `.gitignore`（`*`）」这段（`:40-45`）抽成一个小函数，比如 `ensure_palbot_dir(workspace) -> Path`，`_save` 改为调用它。行为不变。
2. 新增常量 `TMP_DIR = Path(".palbot/tmp")` 和函数 `ensure_tmp_dir(workspace) -> Path`：先调 `ensure_palbot_dir`，再建 `tmp/`（0700）。`tmp` 是符号链接或解析后不在工作区内时报错，做法和 `RESULT_DIR` 的检查一样。
3. 启动时（`cli.py` 和 `tui.py` 里 `clean_tool_results` 旁边）调用 `ensure_tmp_dir`。失败只记日志，不阻止启动。

### B. 启动清理（`output.py`）

1. 启动清理时，同样清理 `.palbot/tmp/` 下修改时间超过 `RESULT_RETENTION_SECONDS`（30 天）的**普通文件**（递归）。符号链接不跟随、不删除；目录不删。
2. 可以扩展 `clean_tool_results`，也可以新增一个同级函数并在同一处调用，二选一，以代码更清楚为准。一切 `OSError` 都吞掉，不影响启动。

### C. 系统提示（`agent.py` `build_system_prompt`）

1. 在身份说明之后、环境变量名之前加一句，路径用工作区解析后的**绝对路径**（用 `get_workspace().resolve()`）：
   「临时文件（如 PDF 渲染出的图片、中间结果）放在 `<绝对路径>/.palbot/tmp/`，不要放 `/tmp`；这个目录不会进 git，30 天后自动清理。」
2. 工作区在一次会话内不变，所以系统提示仍然逐字稳定，不影响缓存。`test_agent.py:65`（空目录时 `build_system_prompt({}) == SYSTEM_PROMPT`）需要相应调整，改成断言包含这句话。

### D. 沙箱 TMPDIR（`sandbox.py`）

1. `wrap_seatbelt` 里 `TMPDIR={ws}` 改为 `TMPDIR={ws}/.palbot/tmp`。`HOME={ws}` 不改。
2. 这个目录在工作区内，Seatbelt 已允许读写，不需要新规则。`.palbot/` 下的会话文件、媒体目录等原有拒绝规则不受影响（实施时核对 `generate_seatbelt_profile` 里对工作区内 `.palbot` 的处理，确认 `tmp/` 可写）。
3. 若执行命令时目录还不存在（比如用户中途删了），`run_shell` 在包装前调用一次 `ensure_tmp_dir`，失败则回退到旧值 `TMPDIR={ws}`。
4. 同步更新 `tests/test_security.py:373` 的断言。

## 要创建或修改的文件

- 修改：`src/palbot/output.py`、`src/palbot/agent.py`、`src/palbot/sandbox.py`、`src/palbot/tools.py`（`run_shell` 调用 `ensure_tmp_dir`）、`src/palbot/cli.py`、`src/palbot/tui.py`。
- 测试：`tests/test_output.py`、`tests/test_agent.py`、`tests/test_security.py`、`tests/test_sandbox_live.py`（必要时）。
- 文档：`docs/guide/05-security-and-permissions.md`（一句话：临时文件目录与沙箱 TMPDIR），STATE.md。

## 验收标准

1. **目录**：对一个空工作区调用 `ensure_tmp_dir`，生成 `.palbot/tmp/`（0700），并且 `.palbot/.gitignore` 内容为 `*`；再调用一次不报错，已有 `.gitignore` 不被改写。`tmp` 是符号链接时报错。`_save` 原有测试不改也全部通过。
2. **清理**：`tmp/` 下放三个文件：31 天前的普通文件（在子目录里）、1 天前的普通文件、31 天前修改时间的符号链接。清理后只有第一个被删，子目录本身保留，符号链接和它指向的文件都还在。
3. **系统提示**：`build_system_prompt` 含 `.palbot/tmp/` 的绝对路径和「不要放 `/tmp`」；同一工作区调用两次结果逐字相同；有 skill 时，清单仍在末尾。
4. **沙箱**：`wrap_seatbelt` 生成的命令含 `TMPDIR=<ws>/.palbot/tmp`。macOS 实测：沙箱内 `mktemp` 生成的文件落在 `<ws>/.palbot/tmp/` 下；`touch /tmp/x` 仍然失败；读 `~/.palbot/main.jsonl` 仍然失败。
5. **启动**：CLI 和 TUI 启动后工作区里有 `.palbot/tmp/`；目录建不出来（比如 `.palbot` 是只读的）时照常启动，日志里有一条告警。
6. **端到端（手动，写进备注）**：真实模型下说「把 xxx.pdf 第 1 页渲染成图片看一下，告诉我上面有什么」，模型把图片写进 `<ws>/.palbot/tmp/`，用 `read_file` 读取并描述内容；`git status` 看不到这张图。分别在沙箱关、开两种情况下各跑一次（渲染工具缺失时，用 macOS 自带的 `sips` 或 `qlmanage` 也算）。
7. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过，`git diff --check` 无问题。

## 不要做的事

- 不要在沙箱关闭时改 `run_shell` 的环境变量（不设 `TMPDIR`），只靠系统提示引导。
- 不要拦截或改写模型写到 `/tmp` 的命令；不要在 `read_file` 上为 `/tmp` 开例外。
- 不要新增配置项（目录位置和保留天数都用常量）。
- 不要安装 poppler 或任何新依赖；不要做 PDF 专用工具或 skill。
- 不要改 `HOME={ws}`；不要动 `~/.palbot/permissions/*.json`、`.env`、`assert/`；不要提交 `.palbot/` 输出；不要 push。

## 备注

- 清理沿用 30 天，和工具输出落盘一致（决定 020）。临时文件可能含隐私，以后如果觉得 30 天太长，再单独讨论。
- 沙箱关闭时，模型仍然可能不听提示、写到 `/tmp`，这一版接受。
- 同步 `tests/test_skills.py` 中对旧系统提示的断言。启动目录与清理测试集中在 `tests/test_output.py`。

### 实现与验收（2026-11-13）

- `output.py` 复用工作区私有目录准备逻辑，加入临时目录创建和启动清理。`cli.py`、`tui.py` 在日志初始化后调用。`agent.py` 提示绝对路径，`tools.py` 和 `sandbox.py` 在 Seatbelt 路径上使用该目录。权限指南同步说明。
- 验收 1：自动测试确认工作区 `.palbot/` 和 `tmp/` 为 0700，首次忽略规则为 `*`，重复调用保留原内容，符号链接报错，原有输出存盘测试通过。
- 验收 2：启动清理删去子目录内 31 天前的普通文件，保留 1 天前的文件、目录、符号链接及其外部目标。
- 验收 3：自动测试确认系统提示包含绝对路径和不用 `/tmp` 的说明，同工作区提示稳定，技能清单仍在末尾。
- 验收 4：规则包装含新 `TMPDIR`。真 Seatbelt 下使用 `mktemp "$TMPDIR/palbot.XXXXXX"` 创建文件，外部临时目录和会话文件仍受限。macOS 无参数的 `mktemp` 会优先尝试 Darwin 用户临时目录，使用显式模板才能验证新路径。目录被删时重建，准备失败时回退到工作区根目录，沙箱关闭时保留继承的 `TMPDIR`。
- 验收 5：临时工作区启动 CLI 和 TUI 均创建临时目录。用同名文件阻止创建时，两入口均完成启动并记录一次 `tmp.prepare_failed`。
- 验收 6：使用真实模型、合成 PDF 和临时 Git 仓库分别验证沙箱关、开两种情况。提供机器上已有的 `pdftoppm` 命令前缀，由模型选择输出路径。两次均经一次审批把 PNG 写进工作区 `.palbot/tmp/`，模型再用 `read_file` 看图，识别蓝色矩形和红色圆形。`git status --porcelain --untracked-files=all` 未列出临时图。沙箱打开时通过现有只读工具链配置提供渲染器，未安装依赖。
- 验收 7：pytest 459 项通过，Ruff、两种入口的 check_tasks 和 git diff --check 均通过。
