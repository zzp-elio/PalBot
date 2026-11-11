# task-034 调研：macOS Seatbelt 规则与路径重叠

记录日期：2026-11-11。本文记录 [task-034](../tasks/task-034.md) 的审查、开源来源及仅使用临时假文件的本机实验；不把单台机器的结果推广为所有 macOS 版本的保证。技术决定以 `docs/decisions/` 为准。

## 审查发现

1. 任务目标有依据：改动前 `src/palbot/sandbox.py` 整块允许读取 `/Library` 和 `/private`，而工作区又被整体允许读写；原沙箱无法单靠内核规则拦住工作区内 `.env` 的所有访问方式。改动前代码可用 `git show 357bbba17c2ff9b16d316f374993923d47a491ed:src/palbot/sandbox.py` 核对。nanobot 的较窄系统目录和路径规则值得参考。
2. 卡片要求将 `HOME` 指向工作区，却同时要求 `echo x > ~/x` 失败；两者相矛盾。实测 `$HOME` 指向工作区时写入成功，测试外部写保护应使用工作区外的绝对路径。
3. 用户卡中的 `~/.palbot` 拒绝放在工作区允许之前。若 `.palbot` 位于工作区内部，后面的允许会重新打开会话目录；对自定义会话目录也有同样的重叠问题。
4. 卡片最后以全局 `allow file-read*` 开放 `.env.example`；这个例外会重开前面拒绝的其他目录中的同名文件。应限定例外，不改变原本的目录访问边界。
5. 在本机，沙箱内从被拒读的 `.env` 新建硬链接失败；但若沙箱启动前已有另一个名字指向同一文件，按名称匹配的拒绝无法阻止从那个现存名字读取。这是实测边界，不应将本卡称为不依赖文件名的绝对保证。
6. 卡片要求新增模块级可变设置，而 `AGENTS.md` 禁止新增这种状态；配置应沿现有调用链显式传递。任务卡还要求直接改写已采纳的决定 003；`docs/decisions/README.md` 要求用新的决定记录替代关系。
7. 用户已选择 task-033 的完整环境继承；即便内核挡住直接读 `.env`，命令仍能使用已经继承的变量。联网和部分进程间通信在本卡的拟定规则中保持允许，不能称作完全隔离。

用户澄清：默认会话仍放在 `~/.palbot/main.jsonl`，没有要求把它移到工作区。`PALBOT_SESSION_PATH` 是项目已有的可选自定义路径；若用户将会话目录设置成工作区本身或其祖先，保护整个会话目录会让工作区不可用。本次按不静默削弱保护的方式拒绝这种冲突配置并提示调整；自定义会话目录包含整个媒体库时也有同样冲突。默认位置和独立的会话目录继续受保护。

## 本机最小实验

环境：macOS 27.0.1、`/usr/bin/sandbox-exec`，2026-11-11；所有路径和内容都在 `tempfile.TemporaryDirectory()` 中新建，未读取用户会话或密钥，未连接网络。以任务卡的规则顺序构造代表性 Seatbelt profile，启动 `/bin/sh` 执行假文件操作；原始布尔输出：

```text
direct_env_blocked=True
new_hardlink_created=False
preexisting_hardlink_exposes_fake_env=True
workspace_allow_reopens_palbot_session=True
template_exception_opens_outside=True
home_inside_workspace_writable=True
```

另用隔离 profile 直接验证重叠顺序：后写的工作区 `allow` 重新打开其内的受保护子目录；后写的全局 `.env.example` `allow` 可重新打开前面拒绝的其他目录。然后尝试对 `.env.*` 的拒绝使用 `require-not` 排除 `.env.example`，不追加全局读取允许；模拟结果：

```text
compiled=True
secret_denied=True
example_readable=True
private_example_denied=True
```

示例过滤规则如下；该实验只验证这条过滤表达式和模拟路径，完整 PalBot 规则仍需实际集成测试：

```scheme
(deny file-read* file-write*
  (require-all
    (regex #"/[.]env[.][^/]+$")
    (require-not (regex #"/[.]env[.]example$"))))
```

随后在临时工作区中构造一个按目标调整过顺序的完整候选 profile：先开放工作区和明确配置的只读工具链，再拒绝工作区内部的假 `.palbot`，只重新开放其 media 目录，最后拒绝敏感文件；`.env.example` 从敏感读取拒绝中排除，不追加全局读取允许，写入仍拒绝。仅运行本机命令，结果：

```text
workspace_write=True
home_is_workspace=True
outside_write_denied=True
env_denied=True
symlink_env_denied=True
new_hardlink_denied=True
preexisting_hardlink_visible=True
template_readable=True
template_write_denied=True
outside_template_denied=True
palbot_session_denied=True
media_readable=True
media_write_denied=True
git_usable=True
uv_usable=True
python_usable=True
```

上述 `git`、`uv`、`python3` 使用卡片推荐的 Homebrew 和 uv Python 只读路径；本机 `PATH` 上还存在 `~/.local/bin/uv`，但不因此断言其他 Mac 的工具安装位置相同。已存在硬链接可读的结论是一次针对假文件的验证，不应被表述成任何情况下都可利用或任何平台都相同。

## 集成实现的验证与边界

`tests/test_sandbox_live.py` 在本机实际调用 `sandbox-exec`，用临时假文件验证了工作区、`.env` 变体和符号链接、`.env.example`、会话目录、媒体、只读路径及其祖先、包含引号的路径和本地工具。Git 初始化、Python 导入、`uv --version` 以及 `uv run --offline --no-project` 通过；只读工具路径使用任务卡建议值，运行不依赖外网。另以保留本机 PATH 的临时沙箱执行 `uv --version`，退出码为 0；使用临时本地 HTTP 服务和 `curl` 验证网络未被规则阻止。

从 Textual TUI 的测试驱动中输入消息，以不联网的假模型发出三次真实 shell 工具调用，临时工作区和会话目录内只放假内容，结果如下；TUI 界面上同时出现三次调用和三次结果卡片：

```text
tui_completed=True
tool_call_and_result_cards_shown=True
readonly_toolchain_passed=True
workspace_write_passed=True
linked_secret_blocked=True
custom_session_blocked=True
fake_secret_absent_from_history=True
session_persisted=True
```

这验证了 TUI → agent → shell → Seatbelt 的调用链，而不是声称已测试真实供应商模型。另用假文件和 `read_file` 验证 `file_tool_reads_session_inside_workspace=True`：已有的 `safe_path`（`src/palbot/tools.py:104-139`）只在沙箱开时要求文件位于工作区内，`src/palbot/security.py:235-265` 未把 `.palbot` 或会话文件视为敏感路径。也就是说，如果会话目录被放进工作区，文件工具不会自动获得本卡的 shell 会话保护；默认会话位于常规项目工作区之外。

已运行 `uv run pytest`（213 项通过）、`uv run ruff check .` 和 `uv run python scripts/check_tasks.py`。沙箱默认关闭；开启时如本机 Seatbelt 不可用，当前实现沿用旧行为，回退为普通 shell，不能把开关状态等同于内核保护一定存在。

## Bash 启动时的 `/etc/profile` 提示（2026-11-11）

用户手动测试中，工作区读写成功、`/tmp` 写入被拒绝，同时前一个命令报告 `/etc/profile` 权限提示。截图没有显示第一个命令的完整内容，不能据此确定它的参数。

现有 `src/palbot/sandbox.py:11-31,119-130` 默认拒绝未列出的文件读取，系统文件允许列表没有 `/etc/profile`。在本机使用 `wrap_seatbelt` 和临时空工作区，分别执行 `/bin/bash -lc 'printf sandbox_probe'` 与 `/bin/bash -c 'printf sandbox_probe'`，未读取用户会话或密钥。原始结果：

```text
login_bash: exit_code=0, stdout='sandbox_probe', stderr='/bin/bash: /etc/profile: Operation not permitted'
normal_bash: exit_code=0, stdout='sandbox_probe', stderr=''
```

说明登录方式启动的 Bash 在当前规则下可能先提示无法读取系统启动配置，但仍可运行后续命令；普通方式在此实验中没有该提示。此实验不能证明所有需要登录环境的命令都不受影响，也不能单凭截图断言用户第一个命令确实用了 `-l`。

## 系统证书误拦复现（2026-11-11）

用户提供反馈指出全局后缀拒绝可能覆盖系统证书的允许。在修改前，用临时工作区和假 `x.pem`、任务卡推荐的只读路径、与真实环境无关的最小进程环境，分别执行 `cat /private/etc/ssl/cert.pem > /dev/null`、`cat x.pem > /dev/null`，以及 `python3 -c 'import ssl; print(len(ssl.create_default_context().get_ca_certs()))'`。系统证书只用于校验可读性，没有输出文件内容，也没有联网：

```text
system_bundle: exit_code=1, stderr='cat: /private/etc/ssl/cert.pem: Operation not permitted'
workspace_pem: exit_code=1, stderr='cat: x.pem: Operation not permitted'
python_default_roots: exit_code=0, stdout='0'
outside_sandbox_python_default_roots: exit_code=0, count='190'
```

这证明本机默认 Python 信任库在沙箱内没有加载到根证书，足以导致依赖该信任库的 HTTPS 校验失败；不同工具及其证书配置可能不同，不能据此断言所有 HTTPS 实现都失败。原因是 `sandbox.py` 同时允许系统证书目录，又在更后面用全局 `[.](pem|key)$` 拒绝，后者覆盖前者。

源码对照：Nanobot commit `955b1edd9938fea1480e331178bbdce7301b75e2` 的 `nanobot/agent/tools/sandbox.py:98-110` 明确将 `/private/etc/ssl` 列为命令行工具所需的系统证书目录；Codex commit `529d965d80a36f7b5d9d9ab218d88daf41106748` 的 `codex-rs/sandboxing/src/seatbelt.rs:605-650` 根据不可读路径模式生成限制。两者的代码支持收窄路径范围的方向，不说明它们默认采用 PalBot 的全部规则。用户已指定工作区和用户家目录范围，决定记录见 [008](../decisions/008-系统证书与敏感路径.md)。

修复后重新运行同样的本地验证（读取系统证书时改为 `head -c 1 ... > /dev/null`，避免输出内容），结果：

```text
system_bundle: exit_code=0
workspace_pem: exit_code=1, stderr='cat: x.pem: Operation not permitted'
python_default_roots: exit_code=0, stdout='190'
```

新增真实沙箱测试还验证了工作区中假 `.pem` / `.key` 均不可读写，以及明确开放为只读的假用户家目录中这两类文件仍不可读取；原有 `.env`、SSH 文件和目录规则继续通过测试。上述结果不依赖外网，未对真实网站或所有第三方证书配置作保证。

## 开源来源与适用范围

- **Nanobot**，commit `955b1edd9938fea1480e331178bbdce7301b75e2`：`nanobot/agent/tools/sandbox.py:16-45,98-150,178-298` 列出系统只读路径、祖先元数据、工作区和媒体的允许顺序、额外只读路径、`HOME`/`TMPDIR` 与 `cd`。其 `tests/tools/test_sandbox.py:278-310,330-387,389-404` 验证规则顺序和路径；它把自身配置目录放在工作区父目录，不能直接推断 PalBot 的独立 `~/.palbot` 一定被保护。
- **Codex**，commit `529d965d80a36f7b5d9d9ab218d88daf41106748`：`codex-rs/sandboxing/src/seatbelt.rs:605-657` 将不可读通配转换为读写拒绝，并对适用的祖先路径增加改名保护；不能据此断言它会自动识别所有已有硬链接。
- **Letta Code**，commit `233c0034492b9782c9bec01002226b891e514745`：`src/sandbox/seatbelt.ts:32-80` 与 `src/sandbox/policy.ts:100-135` 根据路径重叠顺序生成规则；`src/sandbox/seatbelt.test.ts:64-75,130-167` 检查后续允许与更窄的拒绝关系。
- **DeepSeek Harness**，commit `fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159`：`packages/sandbox/sandbox-local/src/profiles.ts:53-59` 使用默认允许、限制写路径的另一种策略；`src/index.ts:79-91,543-545` 实际探测 Seatbelt 能否执行，`tests/seatbelt.e2e.ts:62-85` 在可用时运行真实内核测试。其策略不等于本卡默认拒绝策略。
- **Anthropic sandbox-runtime**，commit `f7a0f19fd3b4437bcf808f9c18c1f73e9f1a9889`，本次按项目约定浅克隆至 `/Users/zzp/zzp/oss-ref/sandbox-runtime/`：`src/sandbox/macos-sandbox-utils.ts:861-882,900-910` 明确说明后续允许会覆盖先前拒绝，并重新发出需要保留的拒绝；`:808-831` 限制路径移动与创建。`README.md:1173` 对 macOS 既有硬链接写入不作保证。参见 [固定版本源码](https://github.com/anthropics/sandbox-runtime/blob/f7a0f19fd3b4437bcf808f9c18c1f73e9f1a9889/src/sandbox/macos-sandbox-utils.ts#L861-L882)。

另在本地 Hermes、OpenClaw、Open Duet、OpenMausBot、Comma、OpenCode、Pi 的相关源码中检索 `sandbox-exec` / `seatbelt`；不能由局部检索无匹配推断它们完全没有沙箱或没有其他隔离方式。本次未运行上述上游项目的完整测试。

## M1：依赖目录证书包被误挡（2026-11-11）

在 macOS 27.0.1 上通过 `wrap_seatbelt` 直接运行 `/usr/bin/sandbox-exec`。两次均使用空的临时工作区、`.env.example` 推荐的 `PALBOT_SANDBOX_READ_PATHS` 和 `PALBOT_SANDBOX_TERMINAL=true`。子进程使用 Homebrew uv 0.11.3，无用户项目配置，缓存落在临时工作区下。实验结束后删除临时工作区。

固定版本复核：Nanobot `955b1ed` 的 `nanobot/agent/tools/sandbox.py:108` 将 `/private/etc/ssl` 放入系统只读路径；Codex `529d965` 的 `codex-rs/sandboxing/src/seatbelt.rs:605-614` 从传入的不可读 glob 生成规则，空列表不生成规则；sandbox-runtime `f7a0f19` 的 `src/sandbox/sandbox-utils.ts:21-37` 列出限制写入的配置文件和目录。以上位置没有 PalBot 的默认 PEM 后缀拦截。PalBot 的目录例外来自 [决定 013](../decisions/013-依赖目录中的证书包.md)。

修改前（PalBot `b967e0d`）：

```text
$ uv init proj && cd proj && uv add requests
Initialized project `proj` at `/private/var/folders/6c/p2f4zfhd5j7623ts8sskzvl80000gn/T/palbot-task039-before-yy2zyozr/proj`
Using CPython 3.14.6 interpreter at: /opt/homebrew/opt/python@3.14/bin/python3.14
Creating virtual environment at: .venv
Resolved 6 packages in 2.10s
  × Failed to download `certifi==2026.10.23`
  ├─▶ Failed to extract archive: certifi-2026.10.23-py3-none-any.whl
  ├─▶ I/O operation failed during extraction
  ╰─▶ failed to create file
      `/private/var/folders/6c/p2f4zfhd5j7623ts8sskzvl80000gn/T/palbot-task039-before-yy2zyozr/.cache/uv/.tmpJTLWf0/certifi/cacert.pem`:
      Operation not permitted (os error 1)
  help: If you want to add the package regardless of the failed resolution,
        provide the `--frozen` flag to skip locking and syncing.
exit_code=1
```

修改后（task-039 工作区）：

```text
$ uv --version
uv 0.11.3 (Homebrew 2026-04-01 aarch64-apple-darwin)
exit_code=0
$ uv init proj && cd proj && uv add requests
Initialized project `proj` at `/private/var/folders/6c/p2f4zfhd5j7623ts8sskzvl80000gn/T/palbot-task039-after-ye4vfes6/proj`
Using CPython 3.14.6 interpreter at: /opt/homebrew/opt/python@3.14/bin/python3.14
Creating virtual environment at: .venv
Resolved 6 packages in 2.29s
Prepared 5 packages in 924ms
Installed 5 packages in 8ms
 + certifi==2026.10.23
 + charset-normalizer==3.5.2
 + idna==3.20
 + requests==2.34.2
 + urllib3==2.8.0
exit_code=0
$ uv run python -c "import requests; print(requests.get('https://pypi.org').status_code)"
200
exit_code=0
$ cat x.pem
cat: x.pem: Operation not permitted
exit_code=1
$ head -c 1 /private/etc/ssl/cert.pem > /dev/null
exit_code=0
$ python3 -c 'import ssl; print(len(ssl.create_default_context().get_ca_certs()))'
190
exit_code=0
临时工作区已清理
```

HTTPS 命令在临时项目 `proj` 下执行，其余验收命令在临时工作区根目录执行。离线的 `uv run pytest tests/test_sandbox_live.py -ra` 通过 29 项，分别验证三个目录段、普通 PEM 仍被拒、其他敏感文件仍被拒，以及显式设为只读的模拟家目录中缓存证书可读而不可写。

### 复审后仅豁免 cacert.pem

上方保留首次实现的实测。复审后用同一推荐配置和新的空临时工作区重跑。离线真沙箱通过 33 项，覆盖移动到缓存目录的假 PEM、自建虚拟环境目录里的假 PEM 和其他文件名的证书。目录移动由测试布置，读取由 Seatbelt 执行，两次均返回 `Operation not permitted`，无文件输出。系统证书读取与 Python 离线加载根证书测试也通过。

```text
$ uv init proj && cd proj && uv add requests
Initialized project `proj` at `/private/var/folders/6c/p2f4zfhd5j7623ts8sskzvl80000gn/T/palbot-task039-review-s5u1ieaw/proj`
Using CPython 3.14.6 interpreter at: /opt/homebrew/opt/python@3.14/bin/python3.14
Creating virtual environment at: .venv
Resolved 6 packages in 1.77s
Prepared 5 packages in 821ms
Installed 5 packages in 8ms
 + certifi==2026.10.23
 + charset-normalizer==3.5.2
 + idna==3.20
 + requests==2.34.2
 + urllib3==2.8.0
exit_code=0
$ uv run python -c "import requests; print(requests.get('https://pypi.org').status_code)"
200
exit_code=0
$ cat x.pem
cat: x.pem: Operation not permitted
exit_code=1
临时工作区已清理
```
