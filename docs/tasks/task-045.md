---
id: task-045
title: 普通配置改由 ~/.palbot/config.toml 提供，.env 只放密钥和身份
status: done
depends_on: [task-044]
created: 2026-11-12
---

开始前先读 AGENTS.md 和 STATE.md。

> 来源：[task-042](task-042.md) 第 2 条。用户于 2026-11-12 拍板。
> 设计依据：[决定 016](../decisions/016-配置文件与密钥分离.md)。不要改决定正文。
> 本卡要解决的是「配置从哪来」，不是再给隐藏规则打补丁。

## 为什么做

现在密钥和普通设置都在 `.env` 里。日志和 Shell 输出会把 `.env` 里出现过的值全部藏掉，模型名这类普通配置也被藏，task-044 只好加 `_CONFIG_FIELDS` 例外名单。根因是混放。用户已决定：`.env` 只放不想让别人拿到的内容，普通设置放到 `~/.palbot/config.toml`。

## 参考的 OSS 实现

分法对齐 Hermes，格式对齐 Codex，都不做它们的额外复杂度：

- **Hermes（分法）**：`~/.hermes/config.yaml` 放设置，`~/.hermes/.env` 只放密钥。证据：`hermes_cli/config.py` 约 474–475 行（`.env` 路径注释为 for API keys）；`AGENTS.md` 约 42、98 行（`.env` is secrets only, behaviour goes in `config.yaml`）；中文文档 `website/i18n/zh-Hans/.../user-guide/configuration.md` 的「经验法则」。优先级是 CLI > yaml > 环境变量 > 默认值。PalBot 目前没有对应的 CLI 覆盖项，用「TOML 有则用 TOML，否则回退环境变量，再否则默认值」。
- **Codex（格式）**：`~/.codex/config.toml` 放模型等，密钥不进这个文件。样例 `codex/.github/codex/home/config.toml` 只有 `model = "..."`。加载器 `codex-rs/config/src/loader/README.md` 有系统/用户/项目/命令行多层合并，**本卡不抄**。
- **Pi**：`packages/coding-agent/docs/configuration.md` 将 `settings.json` 与 `auth.json` 分开；`docs/models.md` 说明密钥走 `/login` 或环境变量。
- **OpenCode**：`packages/core/src/config/discovery.ts` 约第 12 行，用户文件是 `opencode.json` / `opencode.jsonc`。JSON 不便写注释，不采用。
- **nanobot**：`~/.nanobot/config.json` 可以写 `apiKey` 或 `${ENV}`（`docs/providers.md`）。PalBot **不**把密钥放进 TOML。

Python 3.11+ 标准库有 `tomllib`（只读），不必加 PyYAML 或 pydantic。

## 如何做（技术实现）

1. **仓库增加** `config.example.toml`（可以放仓库根目录），带注释，示范下面这些键，**不要出现任何密钥**：

   ```toml
   model = "your-model-name"
   base_url = "https://your-provider.example.com/v1"
   # workspace = "~/zzp/PalBot"          # 默认：启动时的当前目录
   # permission_mode = "default"         # manual | default | turbo
   # sandbox_terminal = false
   # sandbox_read_paths = ["/opt/homebrew/bin"]
   # session_path = "~/.palbot/main.jsonl"
   # log_level = "INFO"
   ```

   用户文件固定为 `~/.palbot/config.toml`（随 `Path.home()`，测试里改 `HOME` 即可）。文件不存在不算错，全部走环境变量回退和默认值。**不要**在启动时自动创建或改写这个文件，也**不要**自动改用户的 `.env`。

2. **改 `config.py` 的读取器**（用户不改这个文件来做配置）：

   - `load_environment()` 仍只负责加载 `.env` 到 `os.environ`，并返回原值供脱敏。`.env` 继续按现在的规则加载，不改决定 033 的进程环境行为。
   - `load_config()` 读 `~/.palbot/config.toml`（标准库 `tomllib`），再与环境变量和默认值合成现有的 `Config` 对象。
   - **优先级**：某个键在 TOML 里出现了，就用 TOML 的值；没出现，再看对应环境变量（`PALBOT_MODEL`、`PALBOT_BASE_URL`、`PALBOT_WORKSPACE`、`PALBOT_PERMISSION_MODE`、`PALBOT_SANDBOX_TERMINAL`、`PALBOT_SANDBOX_READ_PATHS`、`PALBOT_SESSION_PATH`、`PALBOT_LOG_LEVEL`）；都没有则用现在的默认值（工作区 = 当前目录，模式 = `default`，沙箱关，会话 `~/.palbot/main.jsonl`，日志 `INFO`）。这样现有只写了 `.env` 的用户和现有测试都不必立刻搬家。
   - **密钥只从环境变量读**：`api_key` 仍然只来自 `PALBOT_API_KEY`。TOML 里如果出现 `api_key`、`PALBOT_API_KEY` 或同类密钥字段，报错退出，提示密钥应写在 `.env`。
   - **必填**：`api_key` 必在环境变量里；`model` 和 `base_url` 在 TOML 和环境变量里至少一处有。缺了就 `SystemExit`，提示同时检查 `config.toml` 和 `.env.example` / `config.example.toml`。
   - **类型**：TOML 里 `sandbox_terminal` 必须是布尔（`true`/`false`，不是字符串 `"true"`），`sandbox_read_paths` 必须是字符串数组，`log_level`、`permission_mode`、`model`、`base_url` 是字符串。类型不对、TOML 语法错误、`permission_mode` 不是 `manual|default|turbo`、`log_level` 不是合法级别名，都直接报错退出，并写明文件路径和问题。环境变量回退路径保持现在的行为（非法模式当作 `default`，沙箱字符串按 `1/true/yes/on` 解析，路径列表按 `os.pathsep` 分割），以免只靠环境变量的旧测试突然失败。
   - 不认识的 TOML 键：报错退出并指出键名（手改拼写应被发现），不要静默忽略。
   - 把 `session_path` 和 `log_level` 收进 `Config`。`cli.py`、`tui.py` 里读 `PALBOT_SESSION_PATH` 的地方改为用 `config.session_path`。`tools.py` 里若还有直接读该环境变量的地方（约 430 行），改为与 `Config` 同一套结果，不要留下只认环境变量、不认 TOML 的缺口；具体是传入已加载的配置还是抽一个小函数，选改动最小的。
   - `tui.main()` / `cli.main()` 调用顺序：`load_environment()` → `load_config()` → `setup_logging(...)`（级别用 `config.log_level`，脱敏数据仍用 `.env` 原值）。

3. **`.env.example`**：只保留密钥和身份相关项（至少 `PALBOT_API_KEY`；若要示范 `TELEGRAM_BOT_TOKEN`、`OWNER_ID` 可以加注释说明这是敏感信息、不要进 TOML）。模型、地址、工作区、模式、沙箱、会话路径、日志级别改为指向 `config.example.toml`。注释写清楚：旧的 `PALBOT_*` 设置环境变量仍然可作为回退，但新配置应写在 `~/.palbot/config.toml`。

4. **去掉日志例外名单**：删除 `logs.py` 的 `_CONFIG_FIELDS`。脱敏仍然是「`.env` 里出现过的值全部隐藏」，再加上现有的 `sk-` 和 `Bearer` 规则。`setup_logging` 的级别改为由 `load_config()` 的结果传入，不再自己只读 `PALBOT_LOG_LEVEL`（环境变量回退已经在 `load_config` 里做完）。模型、模式、工作区、会话路径作为诊断字段时，写出 `Config` 里的值即可；它们不再来自 `.env` 后，不会被误藏。若用户还没搬家、这些值仍在 `.env` 里，被隐藏是预期行为，不必再保留例外。

5. **文档**：guide/05 里「在 `.env` 中设置 `PALBOT_LOG_LEVEL`」改为 `config.toml` 的 `log_level`（可注明环境变量仍能回退）。README 或配置说明若只提 `.env`，补上 `config.toml`。`docs/testing.md` 如有测试数变化则更新。在决定 015 开头加一行「日志级别来源已被 016（局部）取代」，**不要改 015 正文**。

6. **测试**（扩 `tests/test_config.py`，并按需改 `tests/test_logs.py`）：用临时 `HOME`，不要碰用户真的 `~/.palbot/config.toml`。覆盖下面验收里的各条。现有只靠环境变量、没有 TOML 文件的测试必须继续通过。

## 要创建或修改的文件

- 新建：`config.example.toml`、`docs/decisions/016-配置文件与密钥分离.md`（若仓库里还没有；已有则不要改正文）、本卡已存在则只改代码与测试。
- 修改：`src/palbot/config.py`、`cli.py`、`tui.py`、`logs.py`，以及 `tools.py` 中读会话路径的那一处（若需要）。
- 修改：`.env.example`、`tests/test_config.py`、`tests/test_logs.py`（若级别来源或 `_CONFIG_FIELDS` 影响现有断言）、`docs/guide/05-security-and-permissions.md`，必要时 README、`docs/testing.md`、决定 015 的开头一行、STATE（本卡完成后的状态）。

## 验收标准

1. 临时 `HOME` 下写一份 `config.toml`（含 `model`、`base_url`、`log_level = "DEBUG"`、`sandbox_terminal = true`、`sandbox_read_paths` 数组、`permission_mode`、`workspace`、`session_path`），`.env` 里只有假的 `PALBOT_API_KEY`：`load_config()` 得到的值与 TOML 一致，类型正确（沙箱是布尔，路径是元组）。
2. 没有 `config.toml`、只设环境变量时，行为与改前一致（必填、默认工作区、自定义工作区、冒号分隔的沙箱路径）。现有这类测试继续通过。
3. TOML 和环境变量同时设置同一项（例如模型名不同）时，用 TOML 的值。
4. 缺 `PALBOT_API_KEY` 时退出并提示；`model` / `base_url` 在 TOML 和环境变量里都没有时也退出并提示。只缺其中一个的另一项有值时，不因该项报错。
5. TOML 语法错误、布尔写成字符串、不认识的键、非法 `permission_mode` 或 `log_level`，均退出并在消息里包含文件路径和原因。TOML 里出现 `api_key` 或 `PALBOT_API_KEY` 时退出，提示放到 `.env`。
6. `cli` / `tui` / `tools` 使用的会话路径来自 `Config`：只在 TOML 里写 `session_path`、环境变量不设时，实际用的是 TOML 的路径。
7. 日志级别：只在 TOML 写 `log_level = "DEBUG"` 时，落盘有 DEBUG 行；`setup_logging` 不再绕过 `Config` 自己读环境变量。去掉 `_CONFIG_FIELDS` 后，模型名只在 TOML、不在 `.env` 时，日志里的 `model=` 能显示真实模型名；假 API 密钥仍被隐藏。
8. `.env.example` 不再把模型、地址、模式等当作要填的配置项；`config.example.toml` 无密钥、可被 `tomllib` 解析（注释掉的行不影响）。
9. pytest、ruff、`check_tasks`、`git diff --check` 全部通过。不要提交。

## 不要做的事

- 不要做 Codex 那种系统/用户/项目/命令行多层合并，不要做项目级第二份 `palbot.toml`。
- 不要做 `palbot config set`、启动向导、自动把 `.env` 里的旧项搬进 TOML、自动创建 `~/.palbot/config.toml`。
- 不要引入 pydantic、PyYAML、`tomli-w` 或其他新依赖。
- 不要把密钥写进 TOML 或 example，不要在 TOML 里做 `${VAR}` 插值。
- 不要改审批、沙箱策略、决定 033 的进程环境继承，不要做 Telegram 渠道。
- 不要改决定 016 的正文；015 只许在开头加一行局部取代说明。
- 不要提交，不要 push。

## 备注

- `TELEGRAM_BOT_TOKEN`、`OWNER_ID` 目前源码未使用，但用户的 `.env` 里有，视为敏感信息，规则与密钥相同：只放 `.env`，禁止写进 TOML。
- `PALBOT_BASE_URL` 已拍板放进 TOML（服务地址，不是口令）。私有中转若不想出现在 TOML 里，仍可通过环境变量回退提供（TOML 不写该项即可）。
- 本卡完成后，task-042 第 2 条原来的「隐藏长度下限」不再单独做。
- 复核依据：Hermes `1fcc57e6` 的 `AGENTS.md:42,98` 和 `hermes_cli/config.py:474` 明确分开设置与密钥。Codex `529d965d` 的 `codex-rs/config/src/loader/README.md` 将用户 TOML 列为一层，PalBot 只取单文件设计。
- 会话路径回退复用同一解析器，直接调用 Shell 时无需模型或密钥配置。TOML 的只读目录只接受字面路径与 `~`，因为已有 Seatbelt 路径处理会展开环境变量引用。旧环境变量路径仍按既有规则处理。

2026-11-12 逐条自测：

1. 临时 HOME 的 TOML 提供全部八项普通设置，`.env` 只提供假密钥。类型和路径展开正确，两个文件内容保持原样。
2. 无 TOML 时，环境变量仍可启动。默认工作区、自定义工作区、冒号分隔的只读目录及其余默认值通过测试。
3. TOML 按键覆盖旧值。显式 `false` 和空数组也覆盖环境变量，未填写的键回退。
4. 分别缺少密钥、模型、服务地址时，只报告缺失项，并指向两个模板。
5. 坏语法、类型错误、未知键、非法模式和日志级别、敏感键都报告文件路径与原因。密钥和身份键提示放到 `.env`。
6. TUI 和 CLI 用假模型跑完整回合，历史写入 TOML 指定的路径。macOS 真 Seatbelt 下，直接调用 Shell 时也保护了工作区内由 TOML 指定的会话目录。
7. 仅在 TOML 设置 DEBUG 能落盘，TOML 模型名可见，假 API 密钥与旧 `.env` 中的模型名仍会隐藏。
8. `tomllib` 可解析设置模板，`.env.example` 只含 API 密钥占位符。
9. `uv run pytest` 367 项通过，`uv run ruff check .`、`uv run python scripts/check_tasks.py`、`git diff --check` 均通过。待审查。

- 审查 M1：新增 `tests/conftest.py`，为每个测试提供临时 HOME 并清除继承的 `PALBOT_SESSION_PATH`，避免直接调用 Shell 的测试读到用户的配置或会话路径。
- M1 复测：用含非法 TOML 的临时 HOME 和指向 `/main.jsonl` 的外部环境变量启动 pytest，真 Seatbelt 用例仍通过。全量 pytest 367 项通过，Ruff 和任务一致性检查通过。
