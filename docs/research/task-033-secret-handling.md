# task-033 调研：环境变量和工具输出中的密钥

初次记录：2026-11-10；2026-11-11 记录用户决定和实现验证。本文保留对旧版 [task-033](../tasks/task-033.md) 的审查与合成数据实验；最终决定见 [006](../decisions/006-shell环境与工具输出隐藏.md)。未读取或打印用户真实密钥。

## 这张卡想解决什么

PalBot 使用模型服务时需要自己的 API key；模型本身不会自动读到环境变量，但命令可读取自己继承的变量，并把值作为工具结果交回模型。2026-11-10 的旧实现用 `load_dotenv()` 将 `.env` 内容加入进程环境，再用 `sanitize_env()` 清理一部分并交给 shell。

例如 `.env` 中有包含密码的 `DATABASE_URL`，旧版过滤只检查固定名字和部分后缀，该 URL 会留在 shell 环境里。实施前的 Turbo 模式下一条打印该变量的命令，其输出会进入工具结果。**这不代表所有环境变量都会自动发送给模型。**

旧版任务卡希望默认不把 `.env` 名单和常见密钥名传给 shell，再按需放行。用户于 2026-11-11 改为选择保留 `load_dotenv()`、让命令继承环境、对工具输出中的已知值遮挡，不设长度门槛。它处理的是**降低意外暴露**，不是构建一个能阻止任意本地代码或网络发送的秘密保险箱。

## 2026-11-11 实施与 TUI 验证

当前未提交工作树中，`src/palbot/config.py` 的 `load_environment` 保留 `load_dotenv` 默认覆盖方式，另外读取同一个文件的原值作为遮挡元数据；`src/palbot/tools.py` 的 `run_shell` 将环境副本交给命令，`redact_shell_output` 在返回前替换 `.env` 原值、实际环境值及原来已识别的外部密钥值；空值不替换，短值也替换。`src/palbot/agent.py` 将可用的 `.env` 名字加入提示词，并在 shell 异常转文本时遮挡；`src/palbot/tui.py` 展示名字并显式传递元数据。以上范围不包含其他工具的结果，也不阻止命令访问文件或网络。

使用独立临时目录、假 `.env`、真实 TUI 伪终端和不联网的假模型，输入一条消息；假模型发起真正的 shell 工具调用，再收到处理后的工具结果并完成回复。未加载或打印用户真实密钥。结果：

```text
tui_variable_name_visible=True
conversation_and_hidden_result_recorded=True
fake_secret_absent_from_history=True
fake_secret_absent_from_screen_bytes=True
tui_exited_cleanly=True
completed_with_redacted_result=True
immediate_exit_with_terminal_draining=True
neutral_dotenv_name_visible=True
neutral_dotenv_value_masked_in_history=True
fake_value_absent_from_history=True
fake_value_absent_from_terminal_bytes=True
tui_exited_cleanly=True
```

最后一组改用名字不含 `KEY`、`TOKEN` 等特征词的假 `.env` 变量 `PALBOT_DEMO_VALUE`，确认遮挡确实来自 `.env` 元数据，而不只是旧的敏感名称规则。首次控制脚本在结果落盘后直接等待退出、没有继续读取伪终端输出，5 秒内未退出；之后等待界面完成并持续读取时正常退出。另一次在结果出现后立即发送退出并持续读取，也正常退出。没有单独定位首次等待超时的原因，不能仅凭该次现象认定是应用退出故障。自动测试另覆盖假值的使用、短值、重叠值、stdout/stderr、shell 异常、原值与外部覆盖值，以及模型输入和会话结果。

## 旧版任务卡审查（2026-11-10）

以下对卡片的行号、过滤与透传方案均指重写前的旧版，不代表现行任务或已实施行为。

1. **目标合理，现状问题可复现。** 下方只用假值验证了未被识别的 URL 会经过 Turbo shell 作为工具输出返回；`.env` 的直接文件工具读取和字面量 `cat .env` 在 default、Turbo 均被现有规则拒绝。
2. **透传的数据流没写完整。** 任务卡 `:63-73` 要 `.env` 不写入 `os.environ`，又规定 `build_shell_env(base, dotenv_keys, passthrough)` 先从 `values` 取要透传的值；但签名只有一组名字、没有单独的 `values`。例如 `FOO_URL` 只存在 `.env` 而 `base` 是 `os.environ` 时，无法从这三个输入取到它的值，也就无法满足 `:105-106`。可以考虑明确传递 `values`，或说明如何先合并进 `base` 及其优先级；卡片目前没有说明这些值怎样到达命令执行处，也不能依赖未说明的全局状态。
3. **配置优先级与现状不同。** 当前 `load_dotenv()` 默认 `override=False`，同名变量已在启动环境里时，启动环境优先；任务卡 `:64-65` 改为 `.env` 优先，可能意外切换模型地址、模型名或其他设置。合成实验也发现 `dotenv_values()` 对 `${变量}` 展开的优先级可能与原方式不同；只改最后的字典查找顺序不足以证明完全兼容。建议讨论时明确是否有意改变现有行为，并给重名和变量引用补验证。
4. **保护范围需要说准。** 卡规定的名称过滤和“.env 中出现的名字”只能发现一部分秘密：例如 `DATABASE_URL` 如果只由启动环境提供、未出现在 `.env`，且名字不包含 `KEY/SECRET/TOKEN/PASSWORD/CREDENTIAL`，按卡片规则仍会传给子进程。`KEYBOARD_LAYOUT` 一类名字则可能被 `*KEY*` 误过滤。已透传的值不到 8 字符时，卡片 `:77,127` 明确不遮蔽；按原值替换也不能防编码、写文件或主动发送。卡片 `:37,44` 的“密钥默认只留给自己”“值对模型不可见”不能作为普遍保证。
5. **沙箱保护是未来工作，不是当前事实。** 当前 [`sandbox.py`](../../src/palbot/sandbox.py) `:43-54` 允许读取工作区文件；本机测试即便开启现有 Seatbelt，shell 仍可通过非字面量文件名读取测试工作区中的假 `.env`。卡片将内核级拒读留给 task-034，但目前 `docs/tasks/` 尚无 task-034 卡。不要把将来计划说成已经生效，也不因此擅自扩展 task-033 的范围。
6. **“照抄 Hermes”的溯源不准确。** 下方证据表明 Hermes 的多 profile 隔离确实避免把不同 profile 的秘密都放进进程环境，但它的常规启动也会加载 `.env` 到 `os.environ`；此外它对自家模型供应商凭证的透传有额外限制。可以借鉴机制，不应说 task-033 所列四步就是 Hermes 原样实现。
7. **仓库约定需协调。** `AGENTS.md:43` 写“API key 只从环境变量读取”，而卡片提出从 `.env` 字典读取但不注入进程环境，应明确规则中的“环境变量”是否包含 `.env` 配置。卡片要求直接补写已采纳的 decision 003，而 `docs/decisions/README.md:6-10` 要求决定不改写、推翻时另立文件；讨论时也应解决记录方式。任务卡记载此前选择黑名单而非白名单；本次未核对当时讨论记录，不把这一取舍当作需要擅自推翻或已经重新确认的决定。

## 实施前的本机验证：仅使用合成数据

环境：实施前 PalBot 工作树，Python 3.11.16、python-dotenv 1.2.4，2026-11-10；临时目录和 `TASK033_*` 假变量，未使用模型或网络。下列原始输出中的 `current` 均指当时的旧实现：

```text
current filter: URL retained = True ; API key removed = True
current dotenv precedence: shell wins = True
card proposed precedence: dotenv would win = True
current Turbo shell result contains synthetic secret = True
default: direct .env read denied = True; cat .env denied = True
turbo: direct .env read denied = True; cat .env denied = True
simulation of card rule: externally-set DATABASE_URL still inherited = True
card rule skips redaction for synthetic 7-character value = True
existing load_dotenv expanded source = from_shell
card dotenv_values expanded source = from_file
macOS sandbox available = True
current sandbox can read synthetic workspace .env through shell = True
command completed successfully = True
```

前三组中，前两个过滤判断直接调用实施前 `src/palbot/tools.py:265-276` 的 `sanitize_env`；Turbo 例子用 `run_tool` 调用 `run_shell` 输出一个临时设置的假 URL，其结果当时确实包含假值。工具输出追加到 history、后续模型请求由 history 组装；实验本身未发送请求。后两个“card rule”是**对旧任务卡文字的独立模拟**。dotenv 的重名和 `${...}` 实验均使用临时文件和新的 `TASK033_*` 名字。沙箱实验只读临时文件，使用 Turbo、当时的 `sandbox-exec` 和拼接的文件名；结果不能推广为所有配置或系统相同。

可复现旧过滤器和旧任务卡过滤规则的独立最小例子（当前代码已移除 `sanitize_env`）：

```python
def prior_sanitize(env):
    named = {"PALBOT_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
             "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN"}
    endings = ("_API_KEY", "_SECRET", "_TOKEN", "_PASSWORD")
    return {k: v for k, v in env.items() if k not in named and not k.upper().endswith(endings)}

sample = {"DATABASE_URL": "synthetic", "EXAMPLE_API_KEY": "synthetic"}
assert "DATABASE_URL" in prior_sanitize(sample)
assert "EXAMPLE_API_KEY" not in prior_sanitize(sample)

# 这是任务卡所写的规则模拟，不是项目中已实现的代码。
dotenv_keys = {"PALBOT_API_KEY"}
patterns = ("KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL")
filtered = {
    key: value for key, value in sample.items()
    if key not in dotenv_keys and not any(p in key.upper() for p in patterns)
}
assert "DATABASE_URL" in filtered
```

### 补充验证：命令可以使用单独的环境

本机用合成变量 `PALBOT_SYNTHETIC_033_EXAMPLE=fake-value` 验证 Python 创建子进程时的行为：不指定 `env` 时，`sh` 能拿到父进程的假值；复制父进程环境、删掉这个名字并作为 `subprocess.run(..., env=child_env)` 传入后，同样的 `sh` 从环境里查到空值，而父进程里的假值仍然存在。验证未使用模型或网络。

```text
parent_has_fake_value=True
default_child_inherits_fake_value=True
explicit_filtered_child_value_is_empty=True
parent_still_has_fake_value=True
```

这说明可以保留父进程里的值、单独过滤交给子进程的环境，不代表子进程不能从文件等其他途径获取秘密。实施前的 PalBot 采用单独过滤环境的机制，旧过滤规则没有覆盖 `DATABASE_URL` 一类名字；2026-11-11 用户选择不再过滤命令环境。

PalBot 并非只有 `run_shell` 会启动外部程序：`src/palbot/media.py:103-121,134-162` 在媒体转换时也可能调用 `sips`、`afconvert` 或 `ffmpeg`，这些调用未显式提供 `env`，因此默认继承当前进程环境。这些是固定的转换工具，不能据此断言它们泄露密钥或等同于模型任意执行 shell；但它们说明不向 `os.environ` 注入 `.env` 与只筛选 `run_shell` 的继承范围不同。启动前就由用户设置到系统环境的变量，仍可能被默认继承。

### 补充验证：不注入进程环境也能创建模型客户端

本机使用 python-dotenv 1.2.4 与 OpenAI Python SDK 3.45.0：用 `dotenv_values(stream=StringIO(...))` 从内存中的假配置读取假 key，再显式调用 `OpenAI(api_key=假 key, base_url="https://example.invalid/v1")`；只构造并关闭客户端，没有发出网络请求。检查显示客户端收到了假 key，假配置项也没有被写入 `os.environ`：

```text
client_received_fake_key=True
key_not_added_to_process_environment=True
```

这只验证读取和构造机制，不意味着直接删除现有 `load_dotenv()` 就能启动：目前 `src/palbot/config.py:20-24,40-44` 从 `os.environ` 读取必需项，`src/palbot/tui.py:1288-1300` 先加载 `.env` 再建客户端，还另有入口配置读取。替换时必须同步处理现有配置读取和优先级，并讨论与 `AGENTS.md` 环境变量约定的关系。

### 补充验证：只隐藏输出不能代替环境过滤

2026-11-11，仅用合成值和临时目录做小实验，没有访问网络或用户真实密钥。给一个模拟子进程一个假 token，让它打印完整值、再打印前四个字符，并把完整值写进临时文件；父进程模拟对输出中的完整值做精确替换。结果：

```text
full_value_redacted_from_tool_output=True
partial_value_still_visible=True
file_still_contains_fake_value=True
masking_value_1_hides_normal_output=True
```

最后一项用变量值 `1` 和普通文本“任务 1 已完成，共 1 个文件”模拟全部环境值都脱敏，说明短而常见的值会误伤无关输出。此实验模拟的是输出替换，不是宣称 PalBot 已实现脱敏；文件写入例子说明返回给模型前遮住输出，无法撤销命令已完成的文件操作。也不能由此声称环境过滤能阻止命令通过其他途径读取 `.env`。可复现的最小代码：

```python
import subprocess
import sys
import tempfile
from pathlib import Path

name = "PALBOT_SYNTHETIC_033_TOKEN"
fake = "fake-token-987654321"
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory) / "demo.txt"
    script = (
        'import os, pathlib, sys; '
        's = os.environ["PALBOT_SYNTHETIC_033_TOKEN"]; '
        'pathlib.Path(sys.argv[1]).write_text(s); print(s); print(s[:4])'
    )
    result = subprocess.run([sys.executable, "-c", script, str(path)],
                            env={name: fake}, text=True, capture_output=True, check=True)
    masked = result.stdout.replace(fake, "[已隐藏:PALBOT_SYNTHETIC_033_TOKEN]")
    assert fake not in masked and fake[:4] in masked
    assert path.read_text() == fake
assert "1" not in "任务 1 已完成".replace("1", "[已隐藏:EXAMPLE_FLAG]")
```

用户后续澄清：其意图是将 `.env` 的值视作敏感，而不是把任意系统环境变量的值都作为秘密。上面的 `EXAMPLE_FLAG=1` 只能说明无差别替换系统环境值的行为，不能据此断言用户会把普通开关放入 `.env`。即使只处理敏感值，短密码也有可能恰好与普通输出相同；如果用户接受偶发误遮，是否设置长度门槛是取舍，不是必须如此的安全保证。项目 `.env.example:3-5` 同时列出了 `PALBOT_API_KEY`、`PALBOT_BASE_URL`、`PALBOT_MODEL`；用户若选择对 `.env` 值一律隐藏，模型名等配置的值也在隐藏范围内。未读取用户真实 `.env`。

### 补充验证：直接终端与 PalBot 工具的环境不同

2026-11-11，以假 `GITHUB_TOKEN` 在独立 Python 测试进程中运行 `sh -c 'printf "%s" "$GITHUB_TOKEN"'`，然后在 Turbo、沙箱关闭的本机测试配置下调用现有 `run_shell('echo "$GITHUB_TOKEN"')`，只打印布尔判断，没有使用用户密钥或网络：

```text
direct_shell_with_fake_variable_sees_value=True
current_run_shell_filters_github_token=True
future_output_mask_would_only_change_returned_text=True
```

第一项只验证带假变量的直接 shell，不能推断用户当前打开的终端具有该变量；第二项对应当时的环境过滤；第三项只是对捕获的假输出做字符串替换的模拟。后续已实现的 shell 工具返回文本遮挡，不会修改外部终端的 `echo` 命令或其他进程的环境变量。

### 补充：输出遮挡放在哪一层

2026-11-11 对照 PalBot 工作树：`src/palbot/agent.py:51-70` 的 `run_tool` 负责按名字调用工具、截断字符串结果并把异常转换成文本；`:245-259` 将该结果加入历史并通过回调处理。`src/palbot/tools.py:308-348` 的 `run_shell` 构建子进程环境，收集标准输出和错误输出后返回字符串。`read_file` 等其他工具还可能返回非字符串的多模态结果（`tools.py:170-205`）。

本卡在 `run_shell` 组合结果后、返回给 `run_tool` 前处理，并由 `run_tool` 遮挡 shell 异常文本；这早于工具结果截断。shell 层遮挡不能自动覆盖其他工具、文件写入或网络发送。上游 Hermes 在 `tools/terminal_tool_result.py:227-243` 的命令结果层做脱敏；见下方来源与版本。

## 开源实现与证据

来源为 `/Users/zzp/zzp/oss-ref/` 的本地检出，日期为 2026-11-10；以下各仓库的已跟踪文件检查时无本地改动。行号属于所列 commit。源码和仓库测试是静态检查；未运行各项目的完整测试，也不把某个执行路径推广为整个产品的所有配置。

### Hermes

commit `1fcc57e6d23052e46265efc30b57c7e9a971e08b`。

- `agent/secret_scope.py:1-10`：多 profile gateway 的不同 profile 凭证使用上下文 scope，避免把这些 profile 的 key 全部并到同一个 `os.environ`。这是特定场景，不代表整个产品永不加载 `.env` 到进程环境。
- `hermes_cli/main.py:701-709` 调 `load_hermes_dotenv`；`hermes_cli/env_loader.py:420-445,652-659,716-728` 明确加载部分 `.env` 到 `os.environ`，并按层级处理覆盖。任务卡 `:26,61` 的“始终不并入”过度概括。
- `tools/environments/local.py:264-295,333-337` 过滤部分内部和 provider 秘密；`tools/env_passthrough.py:46-78,95-119` 支持配置或 skill 注册的变量，同时拒绝透传 Hermes 管理的 provider 凭证。不同子进程路径的规则不同。
- `tools/terminal_tool_result.py:227-243` 才是一般命令结果经过 `redact_terminal_output` 的证据；任务卡引用的 `tools/terminal_tool.py:35-39` 只证明**错误文本**脱敏。`agent/redact.py:977-984,1268-1282` 展示命令上下文相关的模式脱敏；`:47-82` 对注册的 vault 秘密还有按值替换。不能据此断言所有透传变量都自动按值隐藏。
- **补充：模型不看密码的浏览器填充。** 这与 task-033 的 shell 环境隔离是不同功能。`agent/vault_store.py:1-17,168-174` 记录本地加密凭证库和可见的账号元数据；`tools/browser_vault_tool.py:238-259,465-512` 在取出密码前检查当前网址是否与凭证绑定的网址一致；`:556-582,610-615` 由浏览器填充路径读取并填入密码，向工具结果返回填充结果等信息，且在填充前注册秘密值供浏览器结果脱敏。这里是代码机制，不代表它能对任意攻击或其他工具路径提供绝对保密保证。
- 仓库测试 `tests/tools/test_browser_vault.py:280-298,397-430` 检查错误网址被拒绝、正常填充时假密码进入填充表达式但不进入工具结果；`tests/tools/test_browser_vault_plugin_isolation.py:338-356` 检查一组插件测试中的结果、日志及注册值脱敏。上述测试仅阅读，未在本次运行；也不能据此断言 PalBot 已有密码库或浏览器登录功能。

### DeepSeek Harness

commit `fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159`。

- `packages/subprocess/subprocess/src/index.ts:40-69` 使用 `/KEY|PASSWORD|SECRET|TOKEN/i` 从继承的环境中筛掉凭证形状的名字，同时保留 `PATH` 等；`packages/subprocess/subprocess-local/src/spawn.ts:35-46` 再合并显式环境。
- `packages/subprocess/subprocess/tests/service.spec.ts:81-94` 验证了假 token、password 被去掉且 `PATH` 保留。本次仅阅读测试，未运行其测试。该机制与任务卡黑名单加明确提供的方向相似，但名字不含这些词的秘密仍不能由此规则识别。

### dsh-superagent 原型

commit `8c32a9dc5d72c033816c6a8110b37f40cf94fba4`。

- `docs/003-execution.md:63-65` 写明提供给执行器的注册执行变量不含凭证；`src/infra/environment.ts:1-3,42-55` 说明其工作环境与 DSH 的名称过滤、Git 凭证配置的关系。这里只核对这些执行变量，不能推论全部秘密使用和输出都隔离。
- 该仓库是研究原型，`README.md:1-5` 明确不是 DeepSeek 官方产品。

### Nanobot

commit `955b1edd9938fea1480e331178bbdce7301b75e2`。

- `nanobot/agent/tools/shell.py:780-824`：Unix 基础环境加上 `allowed_env_keys` 指定项；其注释说明 login shell 还可能从用户 profile 加载环境。`nanobot/agent/tools/shell.py:432-442` 对路径另作处理；`nanobot/agent/tools/shell_config.py:24` 为允许名列表。
- 这与 PalBot 用户选择的环境继承取舍不同，不应因为它更严格就假定必须更换 PalBot 方案。`nanobot/config/schema.py:518-529` 包含 dotenv 设置来源；仅凭这里不能证明所有运行场景都不读取 `.env`。

### OpenClaw

commit `f77032845236b5f6093c81b12be9bc4bbf69c3da`。

- `src/infra/host-env-security-policy.json:251-268,272-306` 列出包括 `DATABASE_URL` 的受限制名和部分允许继承的例外；`src/infra/host-env-security-policy.js:12-32` 从这两份列表派生继承规则；`src/infra/host-env-security.ts:277-301` 过滤环境并处理单独的 overrides。
- 名单要结合派生逻辑理解；不能只看 JSON 将所有名字描述成完全相同的阻断策略，也不能由该入口断言所有执行渠道都一样。

### Codex

commit `529d965d80a36f7b5d9d9ab218d88daf41106748`。

- `codex-rs/config/src/shell_environment_policy.rs:133-136` 默认继承全部，且 `ignore_default_excludes=true`；`codex-rs/protocol/src/shell_environment.rs:113-145` 的通用 `*KEY*/*SECRET*/*TOKEN*` 清理只有在该值为 false 时执行。
- 同文件 `:14-27,170-172` 仍始终移除列出的内部敏感变量。因此“默认没有通用密钥名过滤”比任务卡的“默认不清洗”准确；这不表示该项目没有其他权限和沙箱机制。

### Pi

commit `d57c2d21916eaad1158031526ac6ec860eae5f14`。

- `packages/coding-agent/src/utils/shell.ts:171-182` 的 `getShellEnv` 在该路径复制 `process.env` 并调整 PATH。此证据仅覆盖该 shell 环境构造，不单凭它推断所有工具和日志路径有无脱敏。

### OpenCode

commit `893e8dc43f05e872d4cac603486ce8a7181170fa`。

- `packages/core/src/shell.ts:264-284` 选择 workspace/session 环境或回退到 `process.env`，再加终端配置并触发 hook；不是所有情况下都无条件使用同一份父环境。该处本身未证明输出脱敏或其他路径的行为。

### Letta Code

commit `233c0034492b9782c9bec01002226b891e514745`。

- `src/tools/impl/bash.ts:350-370,466-476` 为部分 shell 输出捕获秘密值并使用分片脱敏器；`src/tools/secret-substitution.ts:385-421` 用保留片尾的方式应对秘密跨输出分片。当前 PalBot 的 shell 先 `communicate()` 收完整输出，再返回；本卡不需要为未来流式输出提前引入同样机制。
- 同一 `src/tools/impl/bash.ts:468-470` 的前台实时 `onOutput` 接收原始片段，不能仅凭上述片段声称所有展示通道都已脱敏。

### OpenMausBot

commit `7117517bcfb6e4e688ba6bb02db8fda68e6fe828`。

- `server/bot-box/env.ts:1-3,24-53` 对**箱内进程**使用允许名单，并有永不透传和单次明确允许的规则；`server/bot-box/box.ts:100` 调用它。这个证据只覆盖 boxed 路径，不表示所有部署均如此。
- `server/redact.ts:1-16` 有日志字段/文本脱敏入口，不能单凭它说明全部模型工具输出都脱敏。

### Comma

commit `66ab3dc92475005aea9afd123df36a28e4ef86ab`。

- `systems/station/src/agents/runtime.ts:91-93` 的 `cleanEnv` 按给定名字删除继承项，`systems/station/src/agents/codex.ts:178` 在 agent runtime 构造时使用；`systems/station/src/jobs/jobs.ts:299-310` 的独立 job 路径则从 `process.env` 构造环境。不同进程用途的规则不可合并成一条结论。

### Open Duet

commit `601282f77d9d6566929d62572400daf88e0c230c`。

- `backend/app/services/agent_memory.py:55-78,95-100` 对记忆文本中部分凭证形状做正则脱敏；`backend/app/services/openai_chat_adapter.py:73-75,420-429` 在 API 错误文本中替换指定 secret。二者只能说明对应输出路径存在脱敏，不证明其 shell 子进程使用了相同策略。
