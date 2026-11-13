# PalBot Skills 调研：开源 Agent 如何实现 Agent Skills（SKILL.md）

> 调研日期：2026-11-13（UTC+8）。只读调研，没有改动 PalBot 或参考仓库的任何文件。
> 参考仓库位于 `/Users/zzp/zzp/oss-ref/`，提交号：codex `529d965`、pi `d57c2d2`、hermes-agent `1fcc57e6`、opencode `893e8dc`、letta-code `233c003`、nanobot `955b1ed`、openclaw `f77032845`、deepseek-harness `fcc0ad4621`、OpenMausBot `7117517`。PalBot `48e7482`。
> 下文 `文件:行号` 都相对于各仓库根目录。

## 0. 先解释几个词

- **Skill（技能）**：一个文件夹，里面至少有一个 `SKILL.md`，也可以带脚本（`scripts/`）、参考资料（`references/`）、模板（`assets/`）。它本质上是「一份按需阅读的操作手册」，不是新工具，也不是新代码入口。
- **frontmatter（前置元数据）**：Markdown 文件开头被两行 `---` 包起来的一段 YAML，例如 `name: pdf-tools`、`description: ...`。程序只解析这一小段，就知道技能叫什么、什么时候用。
- **渐进式披露（progressive disclosure）**：分三层逐步把内容放进上下文。第 1 层：启动时只把每个技能的「名字 + 一句话描述（+ 路径）」放进提示词，每个约 50～100 token；第 2 层：模型判断用得上时，才读整份 `SKILL.md`；第 3 层：`SKILL.md` 里提到的其他文件，用到时再读。好处是装 50 个技能也只多花几千 token。
- **技能目录 / 目录清单（catalog）**：上面第 1 层那张「名字 + 描述」的列表。
- **激活（activation）**：把某个技能的全文放进对话。可以是模型主动（读文件或调专用工具），也可以是用户手动（`/技能名`、`$技能名`）。
- **提示词缓存（prompt caching）**：服务商对「和上次请求开头完全相同的那段」打折或加速。系统提示一变，缓存就失效。PalBot 已经固定了 `prompt_cache_key`（`src/palbot/agent.py:331`）。

## 1. 摘要（共同模式与主要差异）

1. **格式全行业统一**：都采用 agentskills.io 的 `SKILL.md` 规范：YAML frontmatter 里必填 `name`（≤64 字符，小写字母/数字/连字符）和 `description`（≤1024 字符），正文是 Markdown；技能目录可带 `scripts/`、`references/`、`assets/`。各家只是在 `metadata` 里或者额外字段上加私货。
2. **加载方式全行业统一**：启动时只扫描 frontmatter，把「名字 + 描述（+ SKILL.md 路径）」列进提示词；全文按需加载；技能里的相对路径按「SKILL.md 所在目录」解析。
3. **目录基本统一**：「用户级 + 项目级」两层，几乎都兼容跨产品约定的 `~/.agents/skills` 和 `<项目>/.agents/skills`，再加各自的私有目录（`~/.pi/agent/skills`、`~/.hermes/skills`、`.opencode/skills`、`.claude/skills` 等）。
4. **最大分歧一：怎么激活**。Pi、nanobot、OpenClaw、Codex（本地技能）让模型**直接用现有的读文件工具**读 `SKILL.md`；Claude Code、OpenCode、Letta Code、Hermes 提供**专用工具**（`Skill` / `skill` / `skill_view`），好处是能统一包装输出、做权限检查、在压缩时识别技能内容。
5. **最大分歧二：同名冲突谁赢**。多数（agentskills.io 指南、Hermes、OpenCode、Letta、OpenClaw）是项目级覆盖用户级；Claude Code 反过来（企业 > 个人 > 项目）；Codex 不合并、两个都列出。
6. **最大分歧三：会话中途技能变了怎么办（和缓存的关系）**。Pi、OpenClaw、Hermes 在会话开始时「冻结」清单，保证系统提示不变；Codex、OpenCode、Letta、Hermes 把变化做成一条**追加的增量提醒消息**，不改系统提示；Claude Code 监视文件、当场生效。
7. **安全**：项目级技能可能来自陌生仓库，Pi、Hermes 要求项目先被标记为「受信任」才加载；Hermes、OpenClaw 还会对技能做内容扫描。技能里的脚本一律走普通 Shell 审批，不会因为是技能就自动放行（Claude Code 的 `allowed-tools` 是例外，能给技能预授权工具）。
8. **复杂度差别很大**：最小可用实现是 nanobot（约 465 行 Python）和 Pi（`skills.ts` 505 行 TS）；Codex、Hermes、OpenClaw 动辄上万行（市场、插件、云端、缓存快照、扫描器）。

## 2. 对比表

| 项目 | 必填字段 / 校验 | 扫描目录（高→低优先级或说明） | 冲突规则 | 清单放在哪 | 激活方式 | 用户手动调用 | 中途变化 / 缓存 | 规模（约） |
|---|---|---|---|---|---|---|---|---|
| agentskills.io 规范 | name、description 必填；name 1–64、`[a-z0-9-]`、不能首尾/连续连字符、应与目录名一致；description 1–1024 | 规范不规定位置；集成指南建议项目级+用户级，各扫私有目录和 `.agents/skills` | 建议项目级覆盖用户级，冲突要告警 | 系统提示一节，或专用工具的描述里 | 读文件或专用工具都可 | 建议 `/name` 或 `$name` | 建议会话开始时扫描；压缩时保护技能内容 | — |
| Claude Code（官方文档） | 全部可选，`description` 推荐；描述+`when_to_use` 在清单中截断到 1536 字符 | 企业、`~/.claude/skills`、项目 `.claude/skills`（从 cwd 到仓库根），嵌套子目录按需加载 | 企业 > 个人 > 项目 | 清单常驻上下文 | 专用 `Skill` 工具 | `/name`，可传 `$ARGUMENTS` | 监视文件，当场生效；压缩后重新附上已调用技能（每个前 5000 token，总 25000） | 闭源 |
| Codex | name ≤64、description 非空（`skills/src/parser.rs:4,82-85`） | 项目 `.agents/skills`（cwd 到仓库根）、`~/.agents/skills`、`$CODEX_HOME/skills`（旧）、`/etc/codex/skills`、内置 | 不合并，两个都显示 | 一条 user 角色的「上下文片段」（`<skills_instructions>`），非系统提示 | 本地技能：用 shell/读文件；云端/执行器技能：`skills.read` 工具 | `$name`、`/skills` | 文件监视；变化以增量消息追加；压缩后重新列清单（`ext/skills/src/catalog_delta.rs:1-3`） | 1.6 万行（非测试） |
| Pi | 校验 name/description 但只告警，缺描述才不加载（`packages/coding-agent/src/core/skills.ts:92-127,329-332`） | 项目 `.pi/skills`、项目 `.agents/skills`（cwd 到 git 根）、`~/.pi/agent/skills`、`~/.agents/skills` | 先登记者赢，告警 | 系统提示 `<available_skills>` XML | 现有 `read` 工具 | `/skill:name 参数` | 启动时扫描，`/reload` 刷新 | 505 行 |
| Hermes | name ≤64、description ≤1024；额外字段 platforms、metadata.hermes.* 等 | 受信任项目的 `.hermes/skills`、`.agents/skills` > `~/.hermes/skills` > create_dir > external_dirs | 项目级赢（`agent/skill_utils.py:402-405`） | 系统提示 `## Skills` + 按分类的清单 | 专用 `skill_view(name[, path])`；还有 `skill_manage` 让模型改写技能 | `/技能名`、`/skill 名` | 系统提示冻结，变化放进下一条用户消息；下次压缩才更新系统提示 | 2 万行 |
| OpenCode | 全部可选，没有描述就不列出；不强制 64/1024 | `.claude/skills`、`.agents/skills`、`~/.config/opencode/skills`、项目 `.opencode/skills`、配置里的 `skills` 数组（低→高） | 后登记者赢（项目覆盖全局） | 每次请求生成的说明，变化以增量形式发 | 专用 `skill` 工具，带 allow/ask/deny 权限 | `@skill-id` | 文件监视 + 增量说明 | 约 960 行 |
| Letta Code | description 必填（可回退到正文首段） | 项目 `.agents/skills` > 代理专属 `~/.letta/agents/<id>/memory/skills` > `~/.letta/skills` > 内置 | 项目级赢（`src/agent/skills.ts:4-8`） | `<system-reminder>` 消息 | 专用 `Skill` 工具 | `/name` | 只发「新增/删除」的增量提醒 | 约 2300 行 |
| nanobot | 加载时不强校验；市场/创建流程才校验 64/1024（`nanobot/agent/skill_metadata.py:32-41`） | `<workspace>/skills` > 插件 > 内置 | 工作区赢 | 系统提示 `# Skills` 段（Markdown 列表） | 现有 `read_file` | `$name` 把全文注入本轮 | 每轮重建系统提示 | 465 行 |
| OpenClaw | name、description 必填；`metadata.openclaw` 门控 | `<workspace>/skills` > `<workspace>/.agents/skills` > `~/.agents/skills` > `~/.openclaw/skills` > … > 内置 > 额外目录 | 高优先级赢 | 系统提示 `<available_skills>` XML，有字符预算 | 读文件 | `$name`（每条最多 8 个）、`/name` | 会话开始时快照，之后按规则刷新 | 2.4 万行 |

另外两个：**deepseek-harness** 有 `packages/skill/skill-filesystem`（`src/index.ts` 1063 行），扫描 `.dsh/skills`、`.agents/skills`、`~/.dsh/skills`、`~/.agents/skills`（`src/index.ts:256-264`），本次没有深入。**OpenMausBot** 的 `src/` 里没有找到 `SKILL.md` 加载逻辑（只在界面文案/配置状态里出现 skill 字样），按「没有实现」处理。

## 3. 官方标准（必读的三处）

- **规范**：https://agentskills.io/specification
  - 目录：`skill-name/SKILL.md` 必须有；`scripts/`、`references/`、`assets/` 可选。
  - 字段：`name`（必填，1–64，小写字母/数字/连字符，不能首尾连字符，不能 `--`，**必须与父目录同名**）、`description`（必填，1–1024，写清做什么和何时用）、`license`、`compatibility`（≤500）、`metadata`（字符串到字符串的映射）、`allowed-tools`（实验性，空格分隔的预授权工具）。
  - 建议 `SKILL.md` 少于 500 行、正文少于 5000 token；文件引用用相对技能根目录的路径，只引用一层深。
- **集成指南**：https://agentskills.io/integrate-skills
  - 扫描：项目级 + 用户级，各扫「自家目录」和 `.agents/skills`；跳过 `.git`、`node_modules`；建议限深 4–6 层、最多 2000 个目录。
  - 冲突：「项目级覆盖用户级」是通行约定；同一层先到先得或后到先得都行，但要一致并告警。
  - 信任：项目级技能可能来自陌生仓库，建议只在用户信任该项目后加载。
  - 宽松校验：名字不合规只告警照样加载；缺描述或 YAML 完全解析不了才跳过；冒号未加引号的 YAML 可以尝试修复后重试。
  - 清单格式：XML/JSON/列表都行，示例是 `<available_skills><skill><name/><description/><location/></skill></available_skills>`；没有技能时整段省略。
  - 激活：读文件激活最简单；专用工具的好处是能去掉 frontmatter、用 `<skill_content>` 包装、列出附带文件、做权限、方便压缩时识别。
  - 权限：如果读文件要审批，建议把技能目录加白，否则每读一个附带文件都弹窗。
  - 压缩：技能内容要保护，不要被压缩掉；同一技能重复激活要去重。
- **Anthropic 工程博客**：https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills — 说明了三层渐进式披露、启动时把 name/description 预加载进系统提示、Claude 用 Bash 读 `SKILL.md`；安全上建议只装可信来源的技能并先审计。
- **Claude Code 文档**：https://code.claude.com/docs/en/skills
- **Codex 文档**：https://developers.openai.com/codex/skills

## 4. 各项目细节

### 4.1 Claude Code（只有官方文档，闭源）

来源：https://code.claude.com/docs/en/skills
1. **格式**：所有字段可选，`description` 推荐；没写就用正文第一行。扩展字段很多：`when_to_use`、`argument-hint`、`arguments`、`disable-model-invocation`（模型不能自动用，清单里也不出现）、`user-invocable: false`（只给模型用，用户 `/` 菜单里看不到）、`allowed-tools`、`model`、`effort`、`context: fork`（在子 agent 里跑）、`paths`（只在处理匹配文件时激活）等。清单里每个技能的描述最多 1536 字符。
2. **发现**：企业目录、`~/.claude/skills/<名>/SKILL.md`、项目 `.claude/skills/`（从启动目录一路往上到仓库根）；子目录里的 `.claude/skills` 在模型第一次读写那里的文件时才加载。支持符号链接，多个位置指向同一目标只加载一次。同名：企业 > 个人 > 项目；嵌套目录同名两个都保留。
3. **给模型看**：描述常驻上下文；专用 `Skill` 工具加载全文；`${CLAUDE_SKILL_DIR}` 变量指向技能目录。支持 `` !`命令` `` 「动态注入」：渲染技能时先执行命令，把输出拼进正文。
4. **用户调用**：消息开头 `/名字 参数`，参数用 `$ARGUMENTS`、`$0`/`$1` 替换；`skillOverrides` 设置可以把某技能设为 on / name-only / user-invocable-only / off。
5. **安全**：`allowed-tools` 只在调用该技能的这一轮里免审批，下一条消息就失效；文档明确说**工作区信任不限制这个字段**，所以仓库里的技能要先审查。可以用权限规则 `Skill(name)` 允许或拒绝。
6. **缓存/压缩**：技能全文进入对话后一直保留，不会每轮重读；同样内容重复调用只加一句「已加载」。自动压缩后会重新附上最近调用过的技能（每个保留前 5000 token，合计 25000 token）。技能目录有文件监视，改了当场生效。
7. **规模**：闭源，无法统计。

### 4.2 Codex（`codex-rs/skills` + `codex-rs/ext/skills`）

1. **格式**：`skills/src/parser.rs:6-14` 只读 `name`、`description`、`metadata.short-description`；`name` 缺省用目录名，≤64 字符（`:4,82`）；`description` 为空就报错（`:83-85`），本文件里没有校验 1024 上限（清单渲染时把描述截到 1024，`ext/skills/src/render.rs:27`）。多行值会被压成一行（`:94-96`）。对 `description: Build for AWS: ECS` 这种不合法 YAML 会自动加引号修复后重试（`:50-62,98-181`）。额外的 `agents/openai.yaml` 放界面信息、`policy.allow_implicit_invocation`（false 时模型不会自动用，`skills/src/metadata.rs:55`）和依赖的 MCP 工具（`:79-96`）。
2. **发现**：`ext/skills/src/host_roots.rs:127-190` 按配置层生成根目录：用户层是 `$CODEX_HOME/skills`（注释写明已废弃，保留兼容，`:151-157`）、`~/.agents/skills`（`:159-165`）、系统缓存（内置技能，`:167-171`）；系统层 `/etc/codex/skills`（`:173-178`）；项目层是项目 `.codex/skills`；另外 `repo_agents_skill_roots` 扫描「仓库根到 cwd 之间每一层」的 `.agents/skills`（`:192-285`）。符号链接：用户/仓库/管理员目录跟随，内置目录不跟随（`ext/skills/src/loader/host.rs:161-163`）。官方文档说同名「不合并，两个都可能出现在选择器里」。
3. **给模型看**：清单不是放在系统提示，而是作为一条带 `<skills_instructions>` 标签的上下文片段（`ext/skills/src/fragments.rs`，`catalog_delta.rs:14-15`）。文字见 `ext/skills/src/catalog_prompt.rs:3-40`，核心几句：「技能是存放在 `SKILL.md` 里的本地说明……用户点名（`$SkillName` 或直接写名字）或任务明显匹配描述时，本轮必须使用；不要跨轮沿用」「读 `SKILL.md` 要读完；相对路径先按 `SKILL.md` 所在目录解析」「有 `scripts/` 就优先运行或修改脚本，不要重打大段代码」「只打开 `SKILL.md` 直接链接的文件，避免层层追引用」。**预算**：默认占上下文窗口的 2%，窗口未知时 8000 字符，可配置但最多 10000 token（`render.rs:23-26,169-195`）；超预算先缩短描述，再去掉描述，再省略部分技能并告警（`:30-31,146-154`）。本地技能用普通 shell/读文件读取；执行器/云端技能才用专门的 `skills.read`/`skills.list` 工具（`catalog_prompt.rs:6-11`，`ext/skills/src/tools/mod.rs:57`）。
4. **用户调用**：`$名字` 提及（`skills/src/mentions.rs`）、`/skills` 菜单；`~/.codex/config.toml` 里 `[[skills.config]] path=... enabled=false` 关闭，`[skills.bundled] enabled=false` 关掉内置技能（`config/src/skills_config.rs:21-28,79-112`）。
5. **安全**：技能脚本照常走 Codex 的沙箱和审批。`.agents/skills` 的扫描代码里没看到单独的信任门槛（本次未完全确认）。
6. **缓存/压缩**：有文件监视（官方文档「Codex detects skill changes automatically」）；中途变化不重写整张清单，而是追加「新增或更新的技能」「某些技能已不可用」的增量消息（`catalog_delta.rs:31-37`）；压缩后重新开一张完整清单和预算（`catalog_delta.rs:1-3`）。
7. **规模**：`skills` + `ext/skills` 非测试代码约 1.6 万行 Rust（含云端、插件、执行器、实验功能）；核心解析只有 `parser.rs` 225 行。

### 4.3 Pi（`packages/coding-agent`）

1. **格式**：`src/core/skills.ts:67-72` 读 `name`、`description`、`disable-model-invocation`。按规范校验名字（≤64、`[a-z0-9-]`、不能首尾/连续连字符，`:92-112`）和描述（非空、≤1024，`:117-127`），但**只告警**，唯有描述缺失才不加载（`:329-332`）。名字缺省用父目录名（`:319-321`）；不检查名字和目录是否一致（`docs/skills.md`）。
2. **发现**：目录里有 `SKILL.md` 就当作一个技能、不再往下找；否则根目录下的 `.md` 也算，子目录递归找 `SKILL.md`（`:160-275`）；跳过点开头的目录和 `node_modules`，遵守 `.gitignore/.ignore/.fdignore`（`:16,47-65`）；符号链接会跟随，坏链接跳过（`:235-247`）。默认目录由 `src/core/package-manager.ts:2655-2768` 登记：项目 `.pi/skills`（仅项目受信任时）、项目 `.agents/skills`（从 cwd 一路到 git 根，仅受信任时，`:505-520,2666-2669`）、`~/.pi/agent/skills`、`~/.agents/skills`。冲突：先登记者赢，并记一条 collision 诊断；同一文件经符号链接重复出现则静默去重（`skills.ts:426-455`）。
3. **给模型看**：系统提示的 `<skills>` 段，内容（`skills.ts:358-388`）：「The following skills provide specialized instructions for specific tasks. Use the read tool to load a skill's file when the task matches its description. Resolve relative paths against the skill's directory (parent of SKILL.md). Use absolute paths in tool calls.」后面是 `<available_skills><skill><name/><description/><location/></skill>…`，字段做 XML 转义。**没有预算上限**。没有 read 工具时改成「用 bash 读」（`system-prompt.ts:173-180`）。激活就是用现有 `read` 工具读文件。
4. **用户调用**：`/skill:名字 参数`，宿主读文件、去掉 frontmatter，包成 `<skill name=".." location="..">References are relative to <目录>.\n\n正文</skill>`，参数接在后面（`src/core/agent-session.ts:2258-2282`）。`disable-model-invocation: true` 的技能不进清单，只能手动调用。设置 `enableSkillCommands` 控制是否出现在命令补全里。
5. **安全**：项目级技能受「项目信任」开关控制（`package-manager.ts:2666-2703`；`docs/security.md:41-51`）；文档提醒项目技能可能让模型运行脚本或改文件。Pi 本身没有内置沙箱，脚本走普通 bash 工具。
6. **缓存/压缩**：启动时扫描一次，编辑后要 `/reload`（`docs/skills.md`），所以会话中系统提示不会悄悄变化。压缩没有对技能做特殊处理（`src/core/compaction/` 里没有 skill 相关代码）。
7. **规模**：`skills.ts` 505 行，加上系统提示和斜杠命令几十行。**这是最接近「教科书最小实现」的一个。**

### 4.4 Hermes（`hermes-agent`）

1. **格式**：`name`、`description`（≤64 / ≤1024，`tools/skill_manager_tool.py:108-109`），还有 `version`、`platforms`（只在 macOS/Linux 等平台显示）、`metadata.hermes.tags/requires_toolsets/fallback_for_toolsets/requires_tools`、`required_environment_variables` 等（`website/docs/user-guide/features/skills.md:198-210,242-306`）。
2. **发现**：主目录 `~/.hermes/skills`（首次安装把内置技能复制进去）；`skills.external_dirs` 额外目录；项目级 `<项目根>/.hermes/skills` 和 `<项目根>/.agents/skills`，**只有项目根在 `skills.trusted_project_dirs` 里才加载**（`agent/skill_utils.py:511-600`）。优先级：项目 > 本地 > create_dir > external_dirs（`agent/skill_utils.py:402-405`），被遮住的副本记日志。
3. **给模型看**：系统提示 `## Skills` 段（`agent/prompt_builder.py:1339-1359`），措辞很强势：「回复前先扫一遍下面的技能，只要匹配甚至部分相关，**必须**用 `skill_view(name)` 加载并遵循……宁可多加载」「技能有问题就用 `skill_manage(action='patch')` 修」「做完困难任务后主动提议保存成技能」。清单按分类分组，项目技能标 `[project]`（`:1284-1292`）；「编码姿态」下某些分类只列名字不列描述（`:1303-1310`）。激活用专用工具 `skill_view(name)`，读附带文件用 `skill_view(name, path)`（文档 `:172-179`）。
4. **用户调用**：`/技能名` 或 `/skill 名`（`agent/skill_commands.py:1,517-629`），名字被内置命令占用时提示改用 `/skill 名`（`:476`）；`skills.disabled`、`skills.platform_disabled` 关闭（`agent/skill_utils.py:281-292`）。
5. **安全**：Hub 安装和项目技能都过 `tools/skills_guard.py` 扫描器，按来源分 builtin / trusted / community 不同处理（`:4,33-34,746-762`）；判定为危险的项目技能会被隔离，不进清单也不能加载（文档 `:513`）。模型可以用 `skill_manage` 改写技能，可配置写入审批。
6. **缓存/压缩**：这是最在意缓存的一家。清单有两级缓存（进程内 LRU + 磁盘快照 `~/.hermes/.skills_prompt_snapshot.json`，`prompt_builder.py:1072-1127`）；会话中技能增删时**系统提示保持不变**，只在下一条用户消息里附一句变化说明，系统提示要到下次压缩才更新（文档 `:183-189`）。压缩时技能正文会被裁成标记，然后提醒模型「先重新加载被裁掉的技能」（`agent/conversation_compression.py:2289-2299`）。
7. **规模**：技能相关 Python 约 2 万行（含市场、同步、扫描器、自我改写），核心的 `tools/skills_tool.py` 786 行、`prompt_builder` 中技能部分约 300 行。

### 4.5 OpenCode（`packages/core`）

1. **格式**：frontmatter 只认 `name`、`description`、`metadata`、`disable-model-invocation`，全部可选（`src/config/plugin/skill-file.ts:10-15`）。**技能 ID 由路径决定**（目录名或根目录 `.md` 文件名，`:44-47`），`name` 只是显示名。没有描述就不会列给模型。文档明确说目前不强制 64/1024 和目录名一致。
2. **发现**：`~/.config/opencode/skills`；兼容 `~/.claude/skills`、`~/.agents/skills`；项目 `.opencode/skills`、`.claude/skills`、`.agents/skills`（从 cwd 到项目根每一层）；配置里的 `skills` 数组（本地路径或 HTTP 目录）。扫描最多 6 层，跳过隐藏目录和 `node_modules`，跟随符号链接（`src/config/plugin/skill-scan.ts:7-46`）。按「低→高」顺序登记，**后登记者覆盖**（文档 Precedence 节），即项目覆盖全局。有文件监视（`config/plugin/skill.ts:37-75`）。
3. **给模型看**：`src/skill/instructions.ts:25-33`：「Skills provide specialized instructions and workflows for specific tasks. Use the skill tool to load a skill when a task matches its description. ……」+ `<available_skills><skill><id/><name/><description/></skill>`（不含路径）。**每一步请求都重新计算**，变化时只发增量文字：「新增了这些技能……」「这些技能已变化……」「这些 ID 已不可用，不得使用」（`:35-46`）。激活用专用 `skill` 工具（`src/tool/plugin/skill.ts:10-71`），返回 `<skill_content name="..">` 包装的正文、「Base directory for this skill: …；相对路径相对于这个目录」，以及最多 10 个附带文件路径的抽样（`src/skill.ts:40-94`）。
4. **用户调用**：在提示里写 `@skill-id`；TUI 有技能选择对话框（`packages/tui/src/component/dialog-skill.tsx`）。`metadata.opencode/autoinvoke: false` 或 `disable-model-invocation: true` 只是不列给模型，仍可显式加载。
5. **安全**：`skill` 工具在加载前调用 `permission.assert`（`src/tool/plugin/skill.ts:51-56`）；权限规则 `{action:"skill", resource:"internal-*", effect:"deny"|"ask"|"allow"}`，`deny` 的技能连清单都不出现（`src/skill.ts:33-34`）。没有看到「项目信任」门槛。
6. **缓存/压缩**：清单以增量方式追加，避免整段重写。压缩部分本次未深入（`session/compaction.ts:1117` 只看到清理 `skills` 字段）。
7. **规模**：核心约 960 行 TS（不含 TUI 和 HTTP 目录下载）。

### 4.6 Letta Code（`letta-code`）

1. **格式**：读 `name`、`description`（缺失时回退到正文第一段，`src/agent/skills.ts:456`）、`disable-model-invocation`、`user-invocable`、`category`、`tags`（`:480-486`）。
2. **发现**：优先级（`src/agent/skills.ts:4-8`）：项目 `.agents/skills`（旧的 `.skills` 作回退）> 代理专属 `~/.letta/agents/<id>/memory/skills`（和 Letta 的记忆系统绑定，代理可以自己积累技能）> `~/.letta/skills` > 内置。后加载的覆盖先加载的（`:257-295`）。
3. **给模型看**：用 `<system-reminder>` 消息：「The following skills are available for use with the Skill tool: - id (来源): 描述」（`src/agent/skills.ts:495-509`）。专用 `Skill` 工具（`src/tools/descriptions/Skill.md`），说明里要求「匹配时**必须先**调用 Skill 工具再回答」「看到 `<command-name>` 标签说明已经加载，别重复调用」。工具结果包成 `<skill_content name="..">`，附「Skill directory: …；相对路径相对于技能目录」和 `<skill_resources>` 文件列表（`src/tools/impl/skill.ts:273-305,337-338`）。
4. **用户调用**：`/名字`（工具说明里写明「用户说 /commit 就是指技能」）。
5. **安全**：本次未看到对项目技能的信任门槛。
6. **缓存/压缩**：首个请求带完整清单，之后只发「新增/删除」的增量 `<system-reminder>`（`src/agent/client-skills.ts:235-287`）。
7. **规模**：核心约 2300 行 TS（含客户端同步），CLI 子命令另有 1243 行。

### 4.7 nanobot（Python，最接近 PalBot 的技术栈）

1. **格式**：`nanobot/agent/skill_metadata.py:10-29` 用正则取 frontmatter，再 `yaml.safe_load`；严格校验函数 `valid_skill_metadata` 检查 name 与目录同名、≤64、正则 `^(?!.*--)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$`、描述 1–1024（`:16,32-41`），但普通加载路径不调用它，只是没有描述时回退成技能名（`skills.py:341-347`）。私有字段放在 `metadata.nanobot`（兼容 `metadata.openclaw`）：`requires.bins`/`requires.env` 缺了就不列出（`skills.py:307-323,357-377`），`always: true` 的技能全文直接放进系统提示（`:392`，`context.py:116-121`）。
2. **发现**：`<workspace>/skills/<名>/SKILL.md` > 插件技能 > 内置 `nanobot/skills/`，只扫一层，同名先到先得（`skills.py:79-154`）；`disabled_skills` 配置关闭。
3. **给模型看**：系统提示里 `# Skills` 段，模板 `agent/skills_section.md`：「下面的技能扩展你的能力。每组列出一个根目录和相对的 SKILL.md 路径，用 `read_file` 时拼起来。」每行形如 `- **名字** — 描述 \`名字/SKILL.md\``，按「工作区 / 插件 / 内置」分组（`skills.py:267-304`）。**没有预算**。激活就是现有 `read_file`。
4. **用户调用**：消息里写 `$技能名`，宿主把全文去掉 frontmatter 后作为本轮的「[Active Skills — instructions for this user turn]」上下文块注入（`skills.py:26,201-243`）。
5. **安全**：没有专门处理；脚本走 nanobot 普通 shell 规则。
6. **缓存/压缩**：每轮都重新调用 `build_system_prompt`（`context.py:269-275`），所以技能目录一改，下一轮系统提示就变（会打断缓存）。
7. **规模**：`skills.py` 424 行 + `skill_metadata.py` 41 行。

### 4.8 OpenClaw（`openclaw`）

1. **格式**：name、description 必填；`user-invocable`、`disable-model-invocation`、`command-dispatch: tool`（斜杠命令直接分派到某工具）；`metadata.openclaw.requires.{bins,anyBins,env,config}` 做门控（`docs/tools/skills.md:447-568`）。
2. **发现**：优先级（`docs/tools/skills.md:32-48`）：`<workspace>/skills` > `<workspace>/.agents/skills` > `~/.agents/skills` > `~/.openclaw/skills` > Workshop 技能 > 内置 > 额外目录和插件。符号链接默认必须解析在根目录之内，除非 `skills.load.allowSymlinkTargets` 显式信任（`:417-427`）。
3. **给模型看**：系统提示 `<available_skills>`，文字和 Pi 几乎一样（`src/skills/loading/skill-contract.ts:97-127`）；有 `skills.limits.maxSkillsPromptChars` 字符预算，超出时先保留名字和路径，再用剩余预算放缩短的描述（`docs/tools/skills.md:972-999`）。每个技能约 97 字符固定开销。激活靠读文件。
4. **用户调用**：`$名字`（每条消息最多 8 个，大写的 `$HOME`、`$PATH` 不算）；渠道里 `/名字`（`docs/tools/skills.md:285-322`）。
5. **安全**：文档要求把第三方技能当「不可信代码」；有安装策略钩子、内容扫描器（`src/skills/security/scanner.ts`）。
6. **缓存/压缩**：**会话开始时快照**合格的技能，之后复用，直到满足刷新条件；后台进程监视文件，每 30 分钟兜底重扫（`docs/tools/skills.md:767-800`）。
7. **规模**：`src/skills` 约 2.4 万行（含 ClawHub 市场、多用户网关）。

## 5. PalBot 现状与可复用点

基于 PalBot `48e7482`，只读查看。

**现在的系统提示**
- `src/palbot/agent.py:27`：`SYSTEM_PROMPT = "你是 PalBot，一个在本地运行的个人秘书。回答简洁，必要时使用工具。"`
- `src/palbot/agent.py:133-142` 的 `build_system_prompt(dotenv_data)` 只在后面拼上「可用于 shell 的环境变量名」。
- 每次用户发消息，`run_turn` 都会调用一次 `build_system_prompt`（`agent.py:316`），作为 Responses API 的 `instructions` 发出（`:326`），并固定了 `prompt_cache_key`（`:331`）。同一轮内多次请求复用同一个 `instructions`。
- 含义：如果在这里拼技能清单，就是「每轮重建」（和 nanobot 一样）。只要技能文件没变，文字就不变，缓存不受影响；技能一改，下一轮系统提示就变，缓存前缀会失效一次。

**现有的读文件能力**
- `read_file`（`src/palbot/tools.py:238-300`）支持工作区相对路径和绝对路径，按行分页（默认 2000 行，`tools.py:37`），超长行截断并给出 Shell 退路（task-051）。所以「模型用 read_file 读 `SKILL.md`」这条路现在就能走通。
- 权限：`safe_path`（`tools.py:180-205`）先过 `ToolPolicyEvaluator`。`default` 模式下读文件不需要审批，敏感文件（`.env`、`.git`、`.ssh`、私钥等）一律拒绝（`security.py:305-330,430-436,465-470`）；`manual` 模式下每次读都要审批。
- **一个要注意的限制**：开启 `sandbox_terminal` 后，`read_file` 只能读工作区内的路径（`tools.py:200-203`）。所以用户级技能如果放在工作区之外（比如 `~/.palbot/skills` 或 `~/.agents/skills`），开沙箱时 `read_file` 读不到。

**Shell 沙箱的读路径**
- Seatbelt 规则（`src/palbot/sandbox.py:91-150`）：工作区可读写；`sandbox_read_paths` 里的路径只读（`:136-138`）；**之后**整个 `~/.palbot` 禁止读写（`:141`），只把 `~/.palbot/media` 作为只读例外放回来（`:142-144`）。Seatbelt 是「后写的规则优先」，所以把 `~/.palbot/skills` 写进 `sandbox_read_paths` 也会被 `:141` 盖掉；要让技能脚本在沙箱里读到 `~/.palbot/skills`，需要像 media 一样在 `:141` 之后加例外。放在 `~/.agents/skills` 这类 `~/.palbot` 之外的目录，则可以直接用现有 `sandbox_read_paths` 配置（`config.py:44,82-87,129-145`）。

**配置目录**
- 用户级：`~/.palbot/`（`config.toml` 在 `config.py:49`，会话 `~/.palbot/main.jsonl` 在 `config.py:92`，媒体在 `~/.palbot/media`）。
- 项目级：工作区下的 `.palbot/`，已用于 `tool-results/`，并自动写 `.gitignore`（`src/palbot/output.py:15,37-45`）。注意这个 `.gitignore` 现在会忽略整个 `.palbot/`，如果项目技能放 `.palbot/skills`，就不会被提交到仓库（是否需要提交是个待定问题）。

**斜杠命令**
- TUI 已有 `/exit`、`/quit`、`/mode`、`/turbo`、`/default`、`/manual`、`/sandbox`（`src/palbot/tui.py:917-1019`），CLI 也有对应处理（`cli.py:212-233`）。加 `/技能名` 或 `/skill 名` 可以复用这套分支。

**还没有的**
- 没有 frontmatter/YAML 解析（`pyproject.toml` 是否有 PyYAML 需确认；nanobot 用的是 `yaml.safe_load`）。
- 没有上下文压缩，所以「压缩时保护技能内容」暂时不用考虑，但等做压缩时要回头处理。
- 文档里关于 skills 的旧记录只有：`AGENTS.md:21`（目标第 7 条「可以加载和积累可复用的技能」）、`STATE.md:76`（路线图「调研并实现：Skills」）、`docs/research/single-window-persistence.md:106,378`（当时声明本阶段不做 skills）。没有任何已定的技术决定。

**可直接复用的部分**：`read_file`（激活）、`build_system_prompt`（放清单）、`safe_path` 的权限和敏感路径拦截、`run_shell` 的审批和 Seatbelt（技能脚本照常审批）、`sandbox_read_paths` 配置、TUI/CLI 的斜杠命令分支、`~/.palbot` 和工作区 `.palbot` 两个现成目录。

## 6. 需要你拍板的问题（只列选项，不替你做决定）

1. 激活方式：模型直接用 `read_file` 读 `SKILL.md`，还是新增一个专用 `skill` 工具？（Pi、nanobot、OpenClaw 用读文件；Claude Code、OpenCode、Letta、Hermes 用专用工具。）
2. 用户级技能目录放哪：`~/.palbot/skills`、`~/.agents/skills`，还是两个都扫？（多数项目两个都扫。）
3. 项目级技能目录放哪：工作区 `.palbot/skills`、`.agents/skills`，还是都扫？要不要从 cwd 往上找到 git 根？
4. 第一版要不要兼容 `.claude/skills`？（OpenCode 兼容，其他多数不兼容。）
5. 同名冲突谁赢：项目覆盖用户（多数做法），还是用户覆盖项目（Claude Code），还是都列出（Codex）？
6. 项目级技能是否需要「先信任这个项目」才加载？（Pi、Hermes 需要；其他多数不需要。）
7. 校验多严格：名字不合规只告警照样加载（规范集成指南、Pi），还是直接拒绝？
8. 要不要支持规范之外的字段（如 `disable-model-invocation`、`user-invocable`）？第一版至少支持哪些？
9. 清单格式：XML `<available_skills>`（Pi、OpenClaw、规范示例）还是 Markdown 列表（nanobot、Hermes）？清单里写不写 `SKILL.md` 的绝对路径？
10. 清单要不要设长度上限、超了怎么办？（Codex、OpenClaw 有预算；Pi、nanobot 没有。）
11. 扫描时机：每轮重建（nanobot，PalBot 现在的系统提示也是每轮重建）、启动时一次加 `/reload`（Pi），还是会话开始时快照、变化用增量消息通知（Hermes、Codex、OpenCode）？
12. 用户手动调用的语法：`/技能名`、`/skill 名`，还是 `$技能名`？手动调用时是宿主直接把全文注入，还是只提示模型去读？
13. 开沙箱时，`read_file` 和 Seatbelt 是否要对技能目录开只读例外？（规范集成指南建议给技能目录加白，免得每次都弹审批。）
14. 技能里的脚本是否完全走现有 Shell 审批，还是要支持类似 Claude Code `allowed-tools` 的预授权？
15. 第一版要不要让模型自己创建 / 修改技能（Hermes 的 `skill_manage`、Letta 的记忆技能），对应 AGENTS.md 里的「积累」？还是先只做「加载」？
16. 要不要内置几个技能（如 skill-creator），还是第一版只扫用户目录？
17. frontmatter 解析：引入 PyYAML 之类的依赖，还是自己写一个只认 `key: value` 的简单解析？要不要像 Codex 一样修复「值里带冒号」的不规范 YAML？
18. 项目级 `.palbot/` 现在整个被 `.gitignore` 忽略，如果项目技能放在 `.palbot/skills`，是否需要让它能被提交？
