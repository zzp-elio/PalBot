# 021 Skills 第一版：用户级目录、read_file 按需加载、只内置 skill-creator

- 状态：已采纳
- 日期：2026-11-13

## 背景

对应 AGENTS.md 第 2 节需求 7「可以加载和积累可复用的技能」和 STATE.md 路线图「调研并实现：Skills」。PalBot 现在没有任何 skill 机制：系统提示只有一句身份说明加可用环境变量名（`src/palbot/agent.py:27`、`:133-142`）。要做的是让模型知道有哪些 skill，需要时读全文和附带文件，并能把好用的流程攒成新的 skill。

## 调研了哪些项目

完整对照见 [skills-loading](../research/skills-loading.md)（加载机制）和 [skills-builtin](../research/skills-builtin.md)（各家内置哪些 skill），基于 `/Users/zzp/zzp/oss-ref/` 源码（codex `529d965`、pi `d57c2d2`、hermes-agent `1fcc57e6`、opencode `893e8dc`、letta-code `233c003`、nanobot `955b1ed`、openclaw `f77032845`）和 agentskills.io 规范。要点：

- **格式全行业统一**：agentskills.io 的 `SKILL.md` 规范。`<name>/SKILL.md` 必须有，`scripts/`、`references/`、`assets/` 可选；frontmatter 必填 `name`（1–64，`[a-z0-9-]`，不能首尾或连续连字符，应与目录同名）和 `description`（1–1024）。
- **加载方式统一（渐进式披露）**：只扫 frontmatter，把「名字 + 描述 + 路径」列进提示词；全文按需读；相对路径按 `SKILL.md` 所在目录解析；脚本照常走 Shell 审批。
- **怎么读全文**：Pi、nanobot、OpenClaw、Codex（本地 skill）用现有读文件工具；Claude Code、OpenCode、Letta、Hermes 另做专用工具。
- **扫描时机**：nanobot 每轮重建系统提示（`nanobot/agent/context.py:269-275`）；Pi 启动扫一次加 `/reload`；Hermes、Codex、OpenCode 冻结清单、变化用增量消息。
- **校验**：规范集成指南和 Pi（`packages/coding-agent/src/core/skills.ts:92-127,329-332`）宽松：名字不合规只告警，缺描述或 YAML 解析不了才跳过。
- **清单格式**：Pi（`skills.ts:358-388`）和 OpenClaw 用 `<available_skills>` XML，带绝对路径；Codex 有预算（窗口未知时 8000 字符），Pi、nanobot 没有。
- **内置 skill**：几乎每家都带一个「教模型写 skill」的 skill（Codex、nanobot、OpenClaw、Letta、Anthropic、Comma）。Codex 启动时写进 `$CODEX_HOME/skills/.system`，Hermes 首装拷进 `~/.hermes/skills` 并用 manifest 尊重用户修改和删除（`tools/skills_sync.py`）。内置开关：Codex `[skills.bundled] enabled`、nanobot `disabled_skills`、Claude Code `disableBundledSkills`。

## 选项

1. **读文件激活**：清单放系统提示，模型用现有 `read_file` 读 `SKILL.md` 和附带文件（Pi、nanobot、OpenClaw）。
2. **专用 skill 工具**：新增工具返回去掉 frontmatter 的正文和附带文件列表（Claude Code、OpenCode、Letta、Hermes）。好处是能做权限、压缩时识别；代价是多一个工具和一套输出格式。
3. 内置一批生活/办公 skill（Hermes、OpenClaw、Comma 的做法）。

## 决定

选 1，不做 3。具体：

1. **格式**：遵循 agentskills.io 规范（见上）。其它字段（`license`、`metadata` 等）读到也不报错，第一版不使用。
2. **加载**：系统提示里放清单（名字、描述、`SKILL.md` 绝对路径）；模型用现有 `read_file` 读全文；附带文件按 `SKILL.md` 所在目录解析，读用 `read_file`，脚本用 `run_shell` 走正常审批，不因为是 skill 就放行。
3. **目录**：只有一个用户级目录 `~/.palbot/skills/<name>/SKILL.md`。第一版不扫项目级目录，也不兼容 `~/.agents/skills`、`.claude/skills`。
4. **内置**：只内置 `skill-creator`。它的文件随包发布，启动时**仅当** `~/.palbot/skills/skill-creator/` 不存在时拷进去；存在就不碰，所以用户改过的内容不会被覆盖。配置 `builtin_skills = false` 后启动不再安装；已装的那份就是普通用户 skill，不想要就删掉目录。
5. **以下小点按多数做法默认，用户可改：**
   - **每轮重扫**：在 `build_system_prompt` 里每轮扫描（nanobot 做法；PalBot 本来就每轮调用一次，`agent.py:316`）。skill 没变时系统提示逐字相同，`prompt_cache_key`（`agent.py:331`）下的缓存不受影响；变了下一轮就生效，只失效一次缓存，免得用户新建 skill 后还要重启。
   - **宽松校验**：名字不合规、和目录名不一致、描述超过 1024 只告警，照样加载；缺 `description`、没有 frontmatter 或 YAML 解析失败才跳过。告警在启动时显示一次并写日志，每轮扫描不重复刷屏（规范集成指南、Pi）。
   - **YAML 解析**：新增依赖 PyYAML，用 `yaml.safe_load`（nanobot、Pi、Codex、Hermes 都用真正的 YAML 解析器）。现在 `pyproject.toml` 没有 YAML 库；自己写解析器处理不了多行描述和引号，不划算。不做 Codex 那种「值里带冒号自动加引号重试」，解析失败就跳过并告警。
   - **清单格式**：Pi 风格的中文说明 + `<available_skills>` XML（含 name、description、location），字段做 XML 转义；没有 skill 时整段省略。按名字排序，保证同一组 skill 生成的文字完全一样。
   - **清单上限**：8000 字符（Codex 窗口未知时的默认值）。超出时按名字顺序列到放不下为止，末尾注明还有几个没列出，并告警。
   - **扫描范围**：只扫一层（nanobot）；跳过点开头的目录；skill 目录或 `SKILL.md` 是符号链接且解析后跑出 `~/.palbot/skills` 的，跳过并告警（OpenClaw 默认做法）。
   - **沙箱**：开启 `sandbox_terminal` 时，`read_file` 允许读 `~/.palbot/skills` 内的文件（现在只允许工作区，`tools.py:200-203`）；Seatbelt 在拒绝整个 `~/.palbot` 之后（`sandbox.py:141`）给 skill 目录加只读例外，写法与 media 例外一致（`:142-144`）。写入不放开：`default` 下写 `~/.palbot` 本来就要审批（决定 017，`security.py:298-302`）；沙箱开启时写 skill 目录仍被拦截。
6. **第一版不做**：产品说明书 skill（palbot-guide）、安装器 / 市场、自动学习、项目级 skill、PDF / Office 等通用 skill、专用 skill 工具、手动调用（`/skill:名字`）、`disable-model-invocation` 等扩展字段、按二进制过滤、压缩时保护 skill 内容（还没有压缩）、文件监视。

## 理由

- 读文件激活是最小实现（Pi `skills.ts` 505 行、nanobot 约 465 行），现有 `read_file` 已支持绝对路径和分段读（task-051），不用新工具。专用工具的好处（权限、压缩识别）要等有压缩时才用得上。
- 只做用户级目录是用户拍板；项目级要解决信任和 `.palbot/` 被 gitignore 的问题，第一版不值得。
- skill 的价值来自用户自己的习惯，通用能力模型本来就会或卡在环境上，所以只内置 skill-creator，让 skill 能被攒起来。
- 「不存在才拷」是不覆盖用户修改的最简单规则。代价：用户删掉后下次启动会重新装（想彻底不要就关开关）；以后内置版本更新不会自动同步到已装的那份。出现这个需求时再参考 Hermes 的 manifest。
- **以后要重新考虑的情况**：做上下文压缩时（要保护已读的 skill 正文，可能改用专用工具）；skill 多到清单经常超上限时；要支持项目级 skill 或安装器时；沙箱下需要模型直接写 skill 时。
