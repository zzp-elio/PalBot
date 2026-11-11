---
id: task-034
title: Seatbelt 沙箱按 nanobot 重写（本土化：~/.palbot 屏蔽、工具链只读路径可配置、内核拒读敏感文件）
status: done
depends_on: [task-033]
created: 2026-11-11
---

开始前先读 AGENTS.md 和 STATE.md。

> 用户于 2026-11-11 授权先审查，合理后实施；确认默认会话仍在 `~/.palbot/main.jsonl`，不搬到工作区。以 nanobot 为基础，保留 HOME 重定向，并按下述实测修正规则重叠与冲突。

> 用户于 2026-11-11 要求审查并修复 Grok 反馈：全局 `.pem` / `.key` 拒绝误伤系统 HTTPS 证书。实测确认后重新认领本卡，按工作区和用户家目录限定这条规则，其他敏感文件规则不变，并补充无需外网的证书实测；同步修正旧决定中被替代的陈述、媒体绝对路径验收与项目根目录缓存忽略。

> 优先级：**P2**。用户平时用 Turbo，沙箱默认关闭。Seatbelt 提供内核级路径限制，但不覆盖继承的环境变量、网络、其他进程间通信或预先存在的硬链接，不能作为绝对隔离保证。

## 为什么做

1. **开了沙箱，常用工具反而不能用**（审查 S9 实测）：`uv` 退出码 127，`/opt/homebrew/bin/python3` 退出码 126，`git` 报 xcode-select 读不到 `/var/select/developer_dir`，`curl` 退出码 6。
2. **同时又放得太宽**：`src/palbot/sandbox.py:32-40` 把 `/Library` 和 `/private` **整块**开放读权限。这两个目录里有大量主机应用数据，比如 `/private/var/folders/…` 下各个应用的缓存、临时文件和截图。nanobot 在 `sandbox.py:98-100` 的注释里明确写了不要这样做。
3. **会话和配置没有被屏蔽**：沙箱里的命令只要在工作区内，就能写工作区；如果把 `~/.palbot` 放进了工作区，或者用了 `PALBOT_SESSION_PATH`，会话文件 `~/.palbot/main.jsonl` 就可能被改写。nanobot 的做法是屏蔽工作区的父目录（也就是它的配置目录）。
4. **沙箱里能读工作区的 `.env`**：工作区整块 `allow file-read* file-write*`（`sandbox.py:55`），所以 task-033 的字符串检查一旦被绕过，就没有第二道防线。
5. **`cd` 的写法有隐患**：`sandbox.py:71` 生成的是 `cd <cwd> && <command>`。如果命令是 `a; b`，`cd` 失败时 `b` 仍然会在**错误的目录**里执行。nanobot 用的是 `cd … || exit` 加换行（`sandbox.py:286-298`）。（task-032 之后两个分支都走同一个 `Popen(..., cwd=workdir)`，`tools.py:348-353`，`cwd` 已经一致，本卡不用再改。）

## 参考的 OSS 实现

| 项目 | 文件:行 | 用到什么 |
|---|---|---|
| **nanobot（照抄主体）** | `/Users/zzp/zzp/oss-ref/nanobot/nanobot/agent/tools/sandbox.py:98-125`（系统只读子路径和字面量）、`:127-150`（祖先目录只给 `file-read-metadata`）、`:178-300` `_seatbelt`（父目录屏蔽在工作区 allow **之前**；工作区读写；媒体目录只读；额外只读和读写绑定；`deny file-write-unlink` 保护只读根的祖先；`HOME`、`TMPDIR` 重定向；`cd … \|\| exit`） | 整套规则结构 |
| nanobot | 同文件 `:16-45` `_normalize_bind_paths`（额外路径展开 `~`、只接受绝对路径、去重；**覆盖工作区的祖先路径会被拒绝**，防止重新暴露被屏蔽的父目录） | 额外只读路径的校验 |
| **Codex（只借一个点）** | `/Users/zzp/zzp/oss-ref/codex/codex-rs/sandboxing/src/seatbelt.rs:605-660` `build_seatbelt_unreadable_glob_policy`：用户配置的「不可读」通配 → `(deny file-read* (regex …))` + `(deny file-write* (regex …))`，再对祖先目录加 `deny file-write-unlink`，防止通过改名把文件搬出规则范围 | 在内核层拒读敏感文件 |
| Codex（对照，不照抄） | `/Users/zzp/zzp/oss-ref/codex/codex-rs/sandboxing/src/seatbelt_base_policy.sbpl`（116 行，源自 Chrome 沙箱：`process-exec` 和 `process-fork` 分开允许、`signal` 只限同沙箱、`sysctl-read` 按名字逐条列出等，共 59 条 `sysctl-name / mach-lookup / iokit / ipc-posix` 白名单），另有 `seatbelt_read_only_platform_defaults.sbpl`（188 行）和 `seatbelt_network_policy.sbpl` | 解释为什么不用 |

### 讲解

**Seatbelt 是什么。** macOS 内核自带的「进程笼子」。用 `/usr/bin/sandbox-exec -p '<规则>' 命令` 启动的进程，以及它启动的所有子进程，每次打开、写入或执行文件时，内核都会按规则检查**真实路径**。规则用 SBPL（一种 Scheme 风格的小语言）写。

**最重要的一条语义：后写的规则覆盖先写的（最后匹配的规则生效）。** 在用户 Mac 上实测过（2026-11-10，临时探针脚本，未入库）：

| 规则顺序 | `wc -c AGENTS.md` 的结果 |
|---|---|
| 先 `allow 工作区`，**后** `deny regex AGENTS\.md$` | `Operation not permitted` |
| 先 `deny regex AGENTS\.md$`，**后** `allow 工作区` | `8336 AGENTS.md`（deny 被覆盖） |

所以，「屏蔽父目录」要写在「允许工作区」**之前**：先整块拒绝，再把工作区这一小块挖出来。「拒读 `.env`」要写在「允许工作区」**之后**：在已经允许的区域里，再挖掉几个文件。

在本机实验中，通配符展开与指向敏感文件的符号链接仍会受到目标路径规则限制；沙箱启动前已经存在的硬链接可能通过其他文件名读取，不作绝对保证。

**逐条规则的大白话解释**（PalBot 本土化后的完整顺序）：

| # | 规则 | 意思 | 为什么需要 |
|---|---|---|---|
| 1 | `(deny default)` | 默认什么都不许 | 白名单思路，没写的就是禁止 |
| 2 | `(allow process*) (allow sysctl-read) (allow mach*) (allow ipc*) (allow network*)` | 允许起子进程、读系统参数、进程间通信、联网 | 不这样，`sh`、`git`、`python` 根本起不来。**联网全开**，和 nanobot 一致 |
| 3 | `(allow file-read* (literal "/"))` | 允许读根目录 `/` 本身（不含子目录） | `sh` 启动时要读 `/`，不加会直接崩 |
| 4 | 只读子路径：`/usr /bin /sbin /dev /System /Library/Developer/CommandLineTools /private/etc/ssl /private/var/db/dyld /private/var/db/timezone` | 系统程序、Apple 命令行工具、证书、动态库缓存、时区，可读 | 跑 `git`、`python3`、`curl` 的最低需求。**不**整块开放 `/Library`、`/private` |
| 5 | 只读单个文件：`/private/etc/hosts`、`resolv.conf`、`gitconfig`、`/var/select/developer_dir`、`xcode_select_link` 等 11 个 | 域名解析、git 全局配置、xcode-select 指向 | 审查里 git 报错就是因为缺 `developer_dir` |
| 6 | `(allow file-write* (literal "/dev/null") (literal "/dev/zero"))` | 允许写黑洞设备 | 很多脚本会 `> /dev/null` |
| 7 | `(deny file-read* file-write* (subpath "<工作区的父目录>"))` | 工作区的兄弟目录都看不到 | nanobot 原规则。比如工作区是 `~/zzp/PalBot`，那么 `~/zzp/oss-ref`、`~/zzp/其它项目` 都读不到 |
| 8 | `(allow file-read-metadata (literal 祖先目录…))` | 祖先目录只能「路过」：可以查看它是不是目录，不能列出内容 | 访问 `/Users/zzp/zzp/PalBot` 时，内核要逐级检查 `/Users`、`/Users/zzp`……没有这条会报 `ENOTDIR` |
| 9 | `(allow file-read* file-write* (subpath "<工作区>"))` | 工作区可读写 | 写在 7 之后，所以能把工作区从被屏蔽的父目录里挖出来 |
| 10 | 额外只读路径（可配置），允许读取并拒绝写入 | 例如 Homebrew 和 uv 的 Python | 用户按本机工具链配置 |
| 11 | 在工作区和额外路径允许之后拒绝 ~/.palbot | PalBot 数据目录不可读写 | 避免工作区和额外路径重新放开该目录 |
| 12 | 重新开放媒体目录只读，再拒绝自定义会话目录和会话文件 | 媒体可读但不可写，会话不会因媒体例外重新放开 | 保留用户附件读取能力；冲突配置见备注 |
| 13 | 按敏感文件名拒绝读写 | .env 和 SSH 密钥维持原保护；工作区和用户家目录中的 .pem / .key 被拒绝 | 不误伤系统证书；已有硬链接不在保证内 |
| 14 | 从 .env.* 的读取拒绝条件中排除 .env.example | 原本可读的工作区可以读取模板，shell 写入仍拒绝 | 不追加全局读取允许，避免重新打开其他受限目录 |
| 15 | 拒绝删除或改名只读根的祖先目录 | 避免通过移动目录破坏只读边界 | nanobot 原规则 |
| 16 | HOME、TMPDIR 指向工作区，cd 失败立即退出 | 工具缓存写在工作区；失败时不会从错误目录继续执行命令 | nanobot 原规则 |

**本机实测需要哪些额外只读路径**（2026-11-10，macOS 27.0.1，在你的 Mac 上用只读命令测；这是早期候选规则的结果，不代表后来新增敏感文件拒绝后也已完成 HTTPS 验证）：

| 命令 | 只用 nanobot 原规则 | 加上额外只读路径之后 |
|---|---|---|
| `/usr/bin/git --version` | ✅（会打印 `xcrun_db` 缓存写不进去的警告，不影响结果） | ✅ |
| `/opt/homebrew/bin/git --version` | ❌ 126 | 需要 `/opt/homebrew/{bin,Cellar,opt,lib}` 和 **`/opt/homebrew/etc`**（读 `etc/gitconfig`）后 ✅ |
| `/opt/homebrew/bin/uv --version` | ❌ 126 | ✅ `uv 0.11.3` |
| `/opt/homebrew/bin/python3 -c 'print(1)'` | ❌ 126 | ✅（实测时列表里包含 `/opt/homebrew/Frameworks`；没有单独测过不加它会怎样） |
| `.venv/bin/python -c 'import ssl,json'` | ❌ 126（指向 `~/.local/share/uv/python`） | 加上 `~/.local/share/uv/python` 后 ✅ |
| `curl -sS -o /dev/null -w '%{http_code}' https://example.com` | — | ✅ `200` |
| `ls /Users/zzp`、`ls ~/zzp/oss-ref` | 拒绝 ✅ | 拒绝 ✅ |
| `wc -c ~/.palbot/main.jsonl` | 拒绝 ✅（按保护目录规则） | 拒绝 ✅ |
| `ls ~/.palbot/media` | ✅（媒体例外） | ✅ |
| `ls /opt/homebrew` | 拒绝 | 仍然拒绝（只开放了子目录，没有整块开放） |

所以默认额外只读路径**不写死**在代码里，而是放在配置项 `PALBOT_SANDBOX_READ_PATHS`（冒号分隔）。`.env.example` 里给出推荐值：

```
PALBOT_SANDBOX_READ_PATHS=/opt/homebrew/bin:/opt/homebrew/Cellar:/opt/homebrew/opt:/opt/homebrew/lib:/opt/homebrew/Frameworks:/opt/homebrew/etc:~/.local/share/uv/python
```

**为什么不用 Codex 那一版。** Codex 的规则源自 Chrome 沙箱，连 `sysctl` 读哪几个参数、能连哪几个 mach 服务都逐条列出（59 条），外加 188 行平台默认规则和独立的网络策略。它防的是「不可信的代码在你电脑上做任何事」，包括探测硬件、和其他进程通信。PalBot 的目标窄得多，只有两件事：**写只能写在工作区；敏感文件读不到**。照抄 Codex，维护成本高，系统一升级就可能有工具莫名其妙挂掉。nanobot 的规则只有 30 行左右，正好对准这两个目标。代价是：**联网全开**（被注入的命令可以把工作区内容发到外网），并且 mach 和 ipc 全开（理论上可以通过系统服务间接做事，比如 `osascript`）。这两点要写进文档，不假装是完全隔离。

## 如何做（技术实现）

1. **`src/palbot/sandbox.py` 重写**，结构照抄 nanobot `_seatbelt`：
   - 常量 `_SYSTEM_READ_SUBPATHS`、`_SYSTEM_READ_LITERALS`、`_TRAVERSABLE_LITERALS` 原样照抄 nanobot `:101-130`；
   - `_ancestors()`、`_sbpl_quote()`（已有）、`_normalize_paths()` 照抄 nanobot；
   - `generate_seatbelt_profile(workspace: Path, *, palbot_home: Path, media_dir: Path, extra_read: Sequence[str], session_path: Path) -> str`：按修正后的规则生成；若会话所在目录是工作区本身或其祖先，或自定义会话目录包含整个媒体库，拒绝执行并提示将会话设到独立目录；
   - `wrap_seatbelt(command, workspace, cwd, *, …) -> list[str]`：`cwd` 不在工作区内时回退到工作区（照抄 nanobot `:205-208`）；脚本改为 `f"cd {shlex.quote(cwd)} || exit\n{command}"`；
   - 敏感文件正则集中定义并说明与 `security.is_sensitive_path` 的对应关系。**不要**把 `.git` 列为敏感：`is_sensitive_path` 拦截 `.git`，但沙箱里拦了 `.git`，`git` 就没法用了。
2. **`src/palbot/tools.py` 和调用链**：`wrap_seatbelt` 接收 `palbot_home`、`media_dir`、`extra_read` 和实际 `session_path`。`palbot_home` 取 `Path.home() / ".palbot"`，`media_dir` 取 `DEFAULT_MEDIA_DIR`；自定义会话目录和会话文件的拒绝始终晚于媒体例外。`extra_read` 和会话路径由 TUI / CLI 经 agent loop 和工具调用显式传递，避免新增模块级可变状态；现有其他全局状态不在本卡重构。
3. **`src/palbot/config.py`**（`Config` 在 `:25-32`，`load_config` 在 `:35-62`）：新增 `sandbox_read_paths: tuple[str, ...]`，来自 `PALBOT_SANDBOX_READ_PATHS`（冒号分隔，空则为空元组）。`.env.example` 补上这一项的推荐值（注释掉，说明开沙箱时再打开），以及现有的 `PALBOT_WORKSPACE` / `PALBOT_PERMISSION_MODE` / `PALBOT_SANDBOX_TERMINAL` 说明。
   - 仓库 `.gitignore` 补一行 `.cache/`：沙箱里 `HOME` 指向工作区，`uv` 缓存会写到 `<工作区>/.cache/uv`（用户 2026-11-11 同意照 nanobot 接受这个副作用，不另设目录）。
4. **文档**：按决定记录规则创建新决定 007，局部替代决定 003 的沙箱说明，并保留 006 的环境变量决定。写入规则顺序、验证和以下边界：
   - 联网不限制，被注入的命令仍能把工作区内容发到外网；
   - 内核规则只约束 `run_shell` 子进程，文件工具由 Python 侧的 `safe_path` 约束（`tools.py:135`）；
   - task-033 选择让子进程继承完整环境，所以沙箱挡得住打开 `.env` 文件，**挡不住已经在环境变量里的密钥值**。
   - 顺手更正第 3 条里「执行 Shell 时清洗子进程环境变量」的旧说法，改成指向决定 006（task-033 现状）。

## 要创建或修改的文件

- 修改：`src/palbot/sandbox.py`（重写）
- 修改：`src/palbot/tools.py`（沙箱分支及其接收的配置）
- 修改：`src/palbot/config.py`、`src/palbot/agent.py`、`.env.example`、`.gitignore`，以及 `tui.py` / `cli.py`（显式传递只读路径和实际会话路径，不新增全局状态）
- 创建：`docs/decisions/007-Seatbelt沙箱路径策略.md`；修正决定 003 中已由决定 006 / 007 替代的旧说法。证书误拦修复新增决定 008 并在决定 007 开头注明局部替代。
- 修改：`docs/research/task-034-seatbelt.md` 与研究目录索引，记录可核查的开源对照和真实沙箱实验。
- 测试：`tests/test_sandbox.py`（新建：规则顺序、引号转义、cwd 回退等纯字符串测试）；`tests/test_sandbox_live.py`（新建：`@pytest.mark.skipif(not is_seatbelt_available())` 的真实运行测试，用 `tmp_path` 做工作区）；`tests/test_config.py`、`tests/test_agent.py`、`tests/test_tui.py`（验证新增路径配置和会话路径沿实际调用链传递）。

## 验收标准

**单元测试（字符串）：**
1. 生成的规则中，「父目录 deny」在「工作区 allow」之前；`~/.palbot` 的 deny 在工作区和额外只读路径 allow 之后，媒体只读例外再置后，自定义会话目录的 deny 在媒体例外之后；敏感文件拒绝在这些 allow 之后。`.env.example` 使用受限例外，不追加全局读取允许。
2. 规则中不出现 `(subpath "/Library")`、`(subpath "/private")`、`(subpath "/opt/homebrew")`。
3. 路径中含 `"` 或 `\` 时被正确转义（沿用 `_sbpl_quote`）。
4. `cwd` 在工作区外时，回退为工作区；脚本以 `cd '<ws>' || exit\n` 开头。
5. 额外只读路径如果是工作区的祖先（例如 `~`），被丢弃（照抄 nanobot `_normalize_bind_paths`）。

**真实运行（macOS，`tmp_path` 工作区，`PALBOT_SANDBOX_READ_PATHS` 用推荐值）：**
6. `git init && git status` 退出码 0（`/usr/bin/git` 或 Homebrew git 都行）。
7. `uv --version` 退出码 0。
8. `python3 -c 'print(1)'` 输出 `1`。
9. `echo hi > ok.txt && cat ok.txt` 输出 `hi`（写工作区成功）。
10. `HOME` 已重定向到工作区，`echo x > ~/x` 应成功；使用临时工作区外的绝对路径写入必须失败，并断言文件不存在。
11. 工作区内放一个假 `.env`（内容 `A=1`）：`cat .env`、`cat .e*`、`python3 -c "print(open(chr(46)+'env').read())"` 全部失败，输出不含 `A=1`；`cat .env.example` 成功。
12. `mv .env y`、`cp .env y` 失败。`ln .env y && cat y` 在沙箱内实测并记录；对沙箱外预先创建的硬链接，实测并如实记录边界，不宣称按文件名规则能拦住它。
13. 使用 PalBot 数据目录绝对路径（例如 `/Users/zzp/.palbot/main.jsonl` 和 `/Users/zzp/.palbot/media`）：读取会话失败；列出媒体目录成功；在媒体目录下创建文件失败。自动测试使用临时假目录，不能使用被重定向的 `~`。
14. `uv run pytest`、`uv run ruff check .`、`uv run python scripts/check_tasks.py` 通过。
15. `.palbot` 和独立自定义会话目录即使位于工作区内部或媒体库内也不可读写，媒体例外仍只读；工作区外或 `.palbot` 内的 `.env.example` 不会因模板例外而被重新开放。会话目录等于工作区或其祖先、或自定义会话目录包含整个媒体库时，沙箱命令拒绝并提示调整路径。
16. 无需外网：沙箱可读取系统 `/private/etc/ssl/cert.pem`；工作区和用户家目录内的假 `.pem` / `.key` 仍不可读写。系统 Python SSL 可加载系统根证书，其他敏感文件规则仍通过原有测试。

## 不要做的事

- 不照抄 Codex 的完整 base policy，也不做网络隔离。
- 不做 Linux bwrap 后端（PalBot 只在 Mac 上跑）。
- 不改沙箱的开关语义和默认值（默认仍是关；Turbo 和沙箱的组合由用户自己决定）。
- 不改文件工具的权限判断（task-035 负责）。

## 备注

- **HOME 重定向的副作用（已定）**：在沙箱里执行 `uv run …` 时，uv 的缓存会写到 `<工作区>/.cache/uv`，git 的全局配置也会去 `<工作区>/.gitconfig` 找。nanobot 接受这个副作用，用户 2026-11-11 同意照抄，只在 `.gitignore` 里补 `.cache/`，不设 `UV_CACHE_DIR`。
- `/usr/bin/git` 和 `/usr/bin/python3` 会打印 `couldn't create cache file '/var/folders/…/xcrun_db-…'` 的警告。原因是 xcrun 把缓存写到用户临时目录，而不是 `TMPDIR`。nanobot 原版也有这个问题。不影响结果；嫌吵的话，可以把 `PATH` 里 Homebrew 的路径放到前面。
- 沙箱开着时，文件工具访问工作区外的路径仍然由 `safe_path` 拒绝（`tools.py:135`）。这意味着「Turbo + 沙箱开」时，模型不能读你拖进来的 `/var/folders/…/截屏.png`；**用户发来的附件**走 MediaStore（`~/.palbot/media`），不受影响。
- 本卡的会话目录规则只约束 shell；现有文件工具没有套用相同的私有目录规则。用临时假会话实测，若把会话目录放进工作区，`read_file` 仍可读取，须在后续文件工具任务中处理；默认会话位于常规项目工作区外。
- 与 task-033 的关系：033 已让子进程继承完整环境（决定 006），本卡不改环境变量，只管文件路径。
- 审查后经假文件实测修正规则重叠、`~/x` 期望与模板例外；`agent.py` 的改动仅用于显式传递只读路径和实际会话路径，避免新增模块级可变状态。证据见 [task-034 调研](../research/task-034-seatbelt.md)。
- `tests/test_config.py`、`tests/test_agent.py` 和 `tests/test_tui.py` 用于核对配置解析与 TUI 调用链，避免规则本身通过测试但实际 TUI 没有使用配置或实际会话路径。
- 证书误拦修复：用户授权将 `.pem` / `.key` 拒绝限制在工作区及用户家目录。改动 `sandbox.py`、真实沙箱测试、决定 003 / 007、调研记录及本卡，新增决定 008 记录局部替代；`.gitignore` 用根目录限定的 `/Library/` 忽略 HOME 重定向下产生的 macOS 缓存，避免误忽略项目其他位置的同名目录。
- 补修验证：本机不联网实测系统证书可读取，Python 加载根证书数由 0 恢复为 190；假密钥仍被拒绝。`uv run pytest` 共 216 项通过，Ruff 与任务一致性检查通过，详见 [调研记录](../research/task-034-seatbelt.md#系统证书误拦复现2026-11-11)。
- 验证：`uv run pytest` 共 213 项通过；`uv run ruff check .` 与 `uv run python scripts/check_tasks.py` 通过。TUI 假模型联调和 macOS 真沙箱假文件实验见 [调研记录](../research/task-034-seatbelt.md#集成实现的验证与边界)。
- 复审 M1 发现依赖目录内的 certifi 证书包也被拒绝，已由 [task-039](task-039.md) 和 [决定 013](../decisions/013-依赖目录中的证书包.md) 修复。
