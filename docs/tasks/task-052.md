---
id: task-052
title: Skills 第一版：扫描 ~/.palbot/skills、系统提示列清单、read_file 按需加载、内置 skill-creator
status: done
depends_on: [task-051]
created: 2026-11-13
---

开始前先读 AGENTS.md 和 STATE.md。

> 决定见 [决定 021](../decisions/021-Skills第一版.md)；调研见 [skills-loading](../research/skills-loading.md)、[skills-builtin](../research/skills-builtin.md)。
> 行号以 PalBot `48e7482` 为准，实施时再核对。
> 未经用户审核同意，不要开始改代码。

## 为什么做

1. AGENTS.md 需求 7 要求「可以加载和积累可复用的技能」，现在完全没有：系统提示只有一句身份说明加环境变量名（`agent.py:27`、`:133-142`），模型不知道用户攒了哪些做法，每次都得用户重新交代一遍。
2. 用户希望说一句「把刚才这套流程存成 skill」，PalBot 就能写出一份合规的 skill，下次自动用上。没有统一目录和格式，写出来的东西模型下次也找不到。
3. 开启沙箱后，`read_file` 只能读工作区（`tools.py:200-203`），Seatbelt 拒绝整个 `~/.palbot`（`sandbox.py:141`），skill 放在 `~/.palbot/skills` 会读不到，必须一起处理。

## 参考的 OSS 实现

均在 `/Users/zzp/zzp/oss-ref/`，证据和行号见上面两篇调研。

- **Pi**（`pi/packages/coding-agent/src/core/skills.ts`）：最小实现。frontmatter 校验只告警、缺描述才跳过（`:92-127,329-332`）；`formatSkillsForPrompt`（`:358-388`）生成说明文字 + `<available_skills>` XML，带绝对路径，XML 转义；模型用现有 `read` 工具读。本卡的清单文字照它改成中文。
- **nanobot**（`nanobot/agent/skills.py`、`skill_metadata.py`、`context.py:269-275`）：Python，`yaml.safe_load` 解析 frontmatter；只扫一层；每轮重建系统提示；用现有 `read_file` 激活；`disabled_skills` 关内置。本卡的扫描和每轮重建照它。
- **Codex**（`codex-rs/ext/skills/src/render.rs:23-31,146-195`；`codex-rs/skills/src/lib.rs:62-102` `install_system_skills`）：清单预算（窗口未知时 8000 字符，超了省略并告警）；内置 skill 启动时写入用户目录、可配置关闭。本卡取它的 8000 字符上限。
- **Hermes**（`tools/skills_sync.py`）：内置 skill 拷进 `~/.hermes/skills`，用 `.bundled_manifest` 记录哈希，尊重用户修改和删除。本卡只取「不覆盖用户修改」，用更简单的「不存在才拷」。
- **OpenClaw**（`docs/tools/skills.md:417-427`）：符号链接解析到根目录之外默认不加载。
- **skill-creator 内容**：参考 OpenClaw `skills/skill-creator/SKILL.md`（40 行）、Codex `codex-rs/skills/src/assets/samples/skill-creator/SKILL.md`（229 行）、nanobot `nanobot/skills/skill-creator/SKILL.md`（374 行）。PalBot 版只写成一份纯 Markdown，不带脚本。

## 如何做（技术实现）

### A. 新模块 `src/palbot/skills.py`

只负责「找到 skill、生成清单、安装内置」，不碰工具和审批。

1. `default_skills_dir() -> Path`：返回 `Path.home() / ".palbot" / "skills"`。用函数而不是模块常量，测试改 `HOME` 后能跟着变（`conftest.py` 的 `isolate_palbot_home`）。
2. `@dataclass(frozen=True) class Skill`：`name`、`description`、`path`（`SKILL.md` 的绝对路径）。
3. `load_skills(root: Path) -> tuple[list[Skill], list[str]]`：返回按 `name` 排序的 skill 和告警文字。
   - 只看 `root` 下一层子目录 `<dir>/SKILL.md`；目录不存在返回空。跳过点开头的目录和不是目录的条目。
   - 子目录或 `SKILL.md` 解析后（`resolve()`）不在 `root.resolve()` 之内的，跳过并告警。
   - frontmatter：文件开头 `---` 到下一个 `---` 之间，用 `yaml.safe_load` 解析。没有 frontmatter、解析失败、结果不是映射、`description` 缺失或为空，跳过并告警（告警里写文件路径和原因）。
   - `name` 缺失时用目录名；`name` 不合规（长度 1–64、`^[a-z0-9]+(-[a-z0-9]+)*$`）、和目录名不一致、`description` 超过 1024 字符，只告警，照样加载。
   - 同名（只可能来自 `name` 字段和别的目录名撞上）：按目录名排序先到先得，后者跳过并告警。
   - 多行描述压成一行（连续空白变一个空格），只存 frontmatter，不保留正文。
4. `format_skills_catalog(skills: list[Skill], max_chars: int = MAX_CATALOG_CHARS) -> str`：
   - 没有 skill 返回空字符串。
   - 开头说明（照 Pi 改写，大意）：「下面的 skill 是针对特定任务的操作说明。任务和某个 skill 的描述匹配时，先用 read_file 读它的 SKILL.md 全文再按说明做。SKILL.md 里的相对路径按它所在目录解析；工具调用一律用绝对路径。skill 里的脚本用 run_shell 运行。」
   - 每个 skill：`<skill><name>…</name><description>…</description><location>…</location></skill>`，三个字段 XML 转义，外面包 `<available_skills>`。
   - `MAX_CATALOG_CHARS = 8000`。整段超出时按顺序放到放不下为止，最后一行写「另有 N 个 skill 因清单长度上限未列出」。
5. `install_builtin_skills(root: Path) -> None`：把包内 `src/palbot/builtin_skills/skill-creator/` 整个目录拷到 `root / "skill-creator"`，**仅当目标不存在**。目标已存在（不论内容是否被改过）都不碰。用 `importlib.resources` 找包内文件。拷贝失败只记日志、不阻止启动。

### B. 系统提示每轮带清单（`agent.py`）

1. `build_system_prompt` 增加参数 `skills_dir: Path | None = None`（`None` 表示 `default_skills_dir()`），在现有内容后面接 `format_skills_catalog(load_skills(skills_dir)[0])`。这里丢弃告警，不重复刷屏。
2. 调用点不变：`agent_loop` 每轮开头调用一次（`agent.py:316`），同一轮多次请求复用同一个 `instructions`（`:326`）。`prompt_cache_key`（`:331`）不动。skill 不变时系统提示逐字相同。

### C. 启动（`cli.py`、`tui.py`）和配置（`config.py`）

1. `config.py`：`_SETTING_TYPES`（`:16-20`）加 `("builtin_skills", bool)`；`Config`（`:35-45`）加 `builtin_skills: bool = True`。只从 `config.toml` 读，不加环境变量。`config.example.toml` 加一行注释示例。
2. 启动时在 `clean_tool_results` 旁边（`cli.py:73`、`tui.py:1389`）：`builtin_skills` 为真就 `install_builtin_skills(default_skills_dir())`；然后 `load_skills` 一次，有告警时 CLI 打印、TUI 显示成一条系统提示，并逐条写日志（`event(logger, "skills.invalid", ...)`，WARNING 级）。日志初始化在 `:74`/`:1390`，顺序要保证告警能写进日志。

### D. 沙箱（只读例外）

1. `tools.py` `safe_path` 第二层（`:200-203`）：`action == "read_file"` 且目标在 `default_skills_dir().resolve()` 之内时不拦截。写入和编辑不放开。第一层（模式与敏感文件判断）照常执行，`manual` 模式读仍需审批。
2. `sandbox.py` `generate_seatbelt_profile` 加参数 `skills_dir: Path | None`（默认 `home / "skills"`）：
   - 放进 `all_paths`（`:111`），让祖先目录可读元数据；
   - 在拒绝 `~/.palbot`（`:141`）之后、照 media 例外（`:142-144`）加：祖先 `file-read-metadata`、`(allow file-read* (subpath skills))`、`(deny file-write* (subpath skills))`；
   - 放进 `readonly_ancestors`（`:169`），防止删改上级目录绕过。
   - `wrap_seatbelt`（`:193`）透传；`tools.py` 调用处（`:509-512`）传 `default_skills_dir()`。
3. 注意：沙箱里 `HOME` 被设为工作区（`sandbox.py` `wrap_seatbelt` 返回的 `HOME={ws}`），`~` 不指向真家目录，所以清单必须给绝对路径（A.4 已要求）。

### E. 内置 `skill-creator`（`src/palbot/builtin_skills/skill-creator/SKILL.md`）

纯 Markdown，正文不超过 150 行，中文写。要求：

- frontmatter：`name: skill-creator`；`description` 写清做什么和何时用，触发语至少包含「新建 skill」「修改 skill」「把刚才这套流程存成 skill」以及英文 create / update a skill、save this as a skill。
- 正文覆盖：skill 放在 `~/.palbot/skills/<name>/SKILL.md`（写文件一律用绝对路径：skill 目录就是清单里 skill-creator 的 location 往上两级；不要用 `~` 或 `$HOME`，沙箱里它们指向工作区）；`name` 规则和目录同名；`description` 怎么写才容易被选中（做什么 + 什么时候用 + 触发词）；正文写步骤和完成判据；什么时候拆 `scripts/`（反复跑的固定代码）、`references/`（只在某些分支才需要的长资料）、`assets/`（模板、素材）；附带文件用相对 skill 根目录的路径、只引用一层深；`SKILL.md` 控制在 500 行内。
- 流程：先和用户确认 skill 名字和要沉淀的步骤，再用 write_file 写（写 `~/.palbot` 在 default 下会弹审批）；写完用 read_file 读回检查 frontmatter；告诉用户下一轮起生效。修改已有 skill 时先读全文再用 edit_file 改。
- 沙箱开着时写入会被拦截：直接告诉用户需要先 `/sandbox` 关闭沙箱再写，不要尝试绕过。

### 关键接口

```python
def default_skills_dir() -> Path: ...
def load_skills(root: Path) -> tuple[list[Skill], list[str]]: ...
def format_skills_catalog(skills: list[Skill], max_chars: int = MAX_CATALOG_CHARS) -> str: ...
def install_builtin_skills(root: Path) -> None: ...
def build_system_prompt(dotenv_data=None, skills_dir: Path | None = None) -> str: ...
```

## 要创建或修改的文件

- 创建：`src/palbot/skills.py`、`src/palbot/builtin_skills/skill-creator/SKILL.md`、`tests/test_skills.py`。
- 修改：`src/palbot/agent.py`（`build_system_prompt`）、`src/palbot/config.py`（`builtin_skills`）、`src/palbot/cli.py`、`src/palbot/tui.py`（启动安装与告警）、`src/palbot/tools.py`（`safe_path` 读例外、Seatbelt 调用传参）、`src/palbot/sandbox.py`（只读例外）、`pyproject.toml` 与 `uv.lock`（`uv add pyyaml`）、`config.example.toml`（一行注释）。
- 测试：`tests/test_skills.py`（新）、`tests/test_agent.py`、`tests/test_config.py`、`tests/test_tools.py`、`tests/test_sandbox.py`（必要时 `tests/test_sandbox_live.py`）。
- 文档：`README.md`（一小节：skill 放哪、怎么关内置）、`docs/guide/05-security-and-permissions.md`（一两句：沙箱下 skill 目录只读）、STATE.md。

## 验收标准

1. **扫描**：临时目录下放 3 个合规 skill（含一个多行 `description: >` 描述）、一个点开头目录、一个没有 `SKILL.md` 的目录，`load_skills` 恰好返回 3 个，按名字排序，`path` 是绝对路径，描述已压成一行。
2. **宽松校验**：名字含大写或下划线、名字与目录名不同、描述 1500 字符的 skill 都被加载并各有一条告警；缺 `description`、没有 frontmatter、YAML 写坏（如未加引号的 `description: a: b`）的 skill 被跳过，告警里有文件路径和原因；任一坏 skill 不影响其它 skill。
3. **符号链接与同名**：指向 `root` 之外的符号链接 skill 被跳过并告警；两个目录 `name` 相同时只保留按目录名排序在前的一个并告警。
4. **清单**：两个 skill 时输出含说明文字、`<available_skills>`、每个 skill 的 name/description/location，`<`、`&` 被转义；没有 skill 时返回空字符串；同样的输入调用两次结果逐字相同。
5. **上限**：50 个长描述 skill 时，清单总长不超过 8000 字符，末尾写明未列出的个数。
6. **系统提示**：空目录时 `build_system_prompt({})` 仍等于 `SYSTEM_PROMPT`（现有测试 `test_agent.py:65` 不改也通过）；有 skill 时含清单；用假客户端跑 `agent_loop` 两轮，skill 没变时两次请求的 `instructions` 完全相同；两轮之间新建一个 skill，第二轮的 `instructions` 含新 skill。
7. **内置安装**：空目录时 `install_builtin_skills` 拷出 `skill-creator/SKILL.md`，且能被 `load_skills` 无告警加载；目标里已有被改过的 `SKILL.md` 时再调用，内容不变；`builtin_skills = false` 时启动不安装；`config.toml` 里 `builtin_skills = "no"` 报类型错误。
8. **skill-creator 内容**：frontmatter 合规，`description` 含「新建 skill」「把刚才这套流程存成 skill」，正文不超过 150 行。`uv build` 出的 wheel 里包含该文件（手动验证一次，写进备注）。
9. **沙箱读例外**：`sandbox_terminal` 开启时，`read_file` 能读 `~/.palbot/skills/x/SKILL.md` 和 `x/references/a.md`；`write_file`/`edit_file` 写同一目录仍被拦截；读 `~/.palbot/main.jsonl` 仍被拦截。Seatbelt 规则文本里 skill 只读例外排在拒绝 `~/.palbot` 之后，且有 `deny file-write*`；本机实测（`test_sandbox_live.py` 或手动）沙箱内 `cat` skill 文件成功、`touch` 失败、`cat ~/.palbot/main.jsonl` 仍失败。
10. **启动告警**：有坏 skill 时 CLI 启动打印告警、TUI 显示一条系统提示，日志里有 `skills.invalid`；每轮请求不再重复写告警。
11. **端到端（手动，写进备注）**：真实模型下说「把查看 git 最近 5 次提交并总结的流程存成 skill，名字叫 git-recent」，PalBot 用 skill-creator 写出 `~/.palbot/skills/git-recent/SKILL.md`（default 下弹审批）；下一轮问「总结一下最近的提交」，日志或界面显示它先 `read_file` 读了该 `SKILL.md`。
12. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过，`git diff --check` 无问题。

## 不要做的事

- 不要新增专用 skill 工具；不要做 `/skill:名字` 等手动调用；不要支持 `disable-model-invocation`、`allowed-tools` 等扩展字段。
- 不要扫项目级目录、`~/.agents/skills` 或 `.claude/skills`；不要递归扫多层。
- 不要做安装器、市场、自动学习、产品说明书 skill、PDF/Office 等其它内置 skill；不要按二进制或平台过滤。
- 不要做文件监视、清单缓存或增量提醒消息；每轮直接扫。
- 不要因为是 skill 就自动批准脚本或 `manual` 模式下的读取；不要在沙箱下放开 skill 目录的写入。
- 不要覆盖已存在的 `~/.palbot/skills/skill-creator/`；不要做 manifest 或哈希比对。
- 不要做 YAML 容错重试；不要把 8000 字符做成配置项（命名常量）。
- 不要改 `~/.palbot/permissions/*.json`、`.env`、`assert/`；不要提交 `.palbot/` 输出；不要 push。

## 备注

- 决定 021 的「默认按多数做法」各点（每轮重扫、宽松校验、PyYAML、清单格式、8000 上限、一层扫描、沙箱只读）用户都可以改，审核时有异议先改决定再改本卡。
- 依赖：新增 PyYAML（`uv add pyyaml`）。`scripts/check_tasks.py` 故意不用 PyYAML（为了建环境前能跑），不要动它。
- 已知取舍：用户删掉 `skill-creator` 后下次启动会重新装，想彻底不要就设 `builtin_skills = false`；以后内置版本更新不会同步到已装的那份。
- 沙箱开着时 skill-creator 写不进 `~/.palbot/skills`，需要用户先关沙箱。若实测体验差，再单独讨论是否给 skill 目录开写入（需要审批）。
- 以后做上下文压缩时，要回头处理「已读 skill 正文不被压掉」。

### 实现与验收（2026-11-13）

- 实现：新增 `skills.py`、随包的 `builtin_skills/skill-creator/SKILL.md` 和 `tests/test_skills.py`。更新 `agent.py` 的每轮提示，`config.py`、`cli.py`、`tui.py` 的启动配置和告警，`tools.py`、`sandbox.py` 的技能目录只读规则。用 `uv add pyyaml` 更新 `pyproject.toml` 和 `uv.lock`，同步示例配置、README、权限指南和 STATE。回归覆盖补在 `test_config.py`、`test_tools.py`、`test_sandbox.py`、`test_sandbox_live.py`。
- 验收 1：临时根目录只扫描一层，恰好发现三个技能。顺序、绝对路径、折叠描述、隐藏目录和嵌套目录均有断言。
- 验收 2：不合规名称、名称不匹配和长描述照常加载并告警。缺描述、无前置元数据、非映射和错误 YAML 跳过，告警带路径及原因。
- 验收 3：测试目录链接和文件链接指向根外均跳过。重名按目录排序保留先到项。
- 验收 4：两个条目的名称、描述和路径正确转义，空清单省略，同样输入生成相同文字。
- 验收 5：50 个长描述的清单在 8000 字符内，结尾报告未列数量，启动记录预算告警。
- 验收 6：空目录保留原系统提示。假客户端覆盖同轮多次请求复用、跨轮无变化，以及新增技能在下一轮出现。已读取的正文只出现在工具结果中。
- 验收 7：内置安装无告警，已有内容保留。CLI 和 TUI 用 `builtin_skills = false` 启动不安装，配置测试覆盖字符串类型错误。
- 验收 8：校验中英文触发语及正文行数。用 `uv build` 输出到临时目录，检查 wheel 中含 `palbot/builtin_skills/skill-creator/SKILL.md`。
- 验收 9：文件工具可读技能和引用，写改被拦截，manual 仍询问。规则文本与 macOS 真 Seatbelt 测试验证技能可读、`touch` 和读会话文件失败。
- 验收 10：CLI 打印坏技能告警，TUI 汇总为一条提示，每个坏技能记录一条 `skills.invalid`，每轮生成系统提示不再记录。
- 验收 11：临时 HOME 和五次提交的临时 Git 仓库中，用真实模型通过 TUI 提交创建请求。首次创建成功，后续请求遇到上游超时。重试后观测到 `read_file → write_file → read_file`，default 写入弹一次审批，获准后生成 `git-recent/SKILL.md`。下一轮「总结一下最近的提交」先调用 `read_file` 读取该技能，再调用 `run_shell`。
- 验收 12：全量 pytest 451 项通过，Ruff、两种入口的 check_tasks 和 git diff --check 均通过。项目无 `review` 状态，按约定标为 `done`，待审查。
