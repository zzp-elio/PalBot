---
id: task-002
title: 最小 agent loop：CLI REPL + LLM 客户端接口 + 3 个简单工具
status: done
depends_on: [task-001]
created: 2026-11-04
---

开始前先读 AGENTS.md 和 STATE.md。

## 目标

实现 learn-claude-code s01–s02 水平的最小 agent loop：

```
用户在 CLI 输入一句话
  → 追加为 user 消息
  → 调 LLM（带工具列表）
  → 如果回复里有 tool_use：逐个执行工具 → 结果截断 → 作为 tool_result 追加 → 再调 LLM
  → 直到回复里没有 tool_use（或达到轮数上限）→ 打印最终文本
```

本卡只做"能对话、能调工具"的最简单版本。其他能力都要先调研（见 AGENTS.md 第 3 节），本卡不涉及。
LLM 客户端、工具注册表、单回合函数三者只通过下文的接口交互，依赖通过参数传入。

## 要创建或修改的文件

```
pyproject.toml                       # 加依赖：openai、python-dotenv
src/palbot/__main__.py               # main() 改为调用 cli.main()
src/palbot/config.py                 # Settings：从环境变量读配置
src/palbot/messages.py               # 消息与内容块的数据结构（与供应商无关）
src/palbot/llm/__init__.py           # 导出 LLMClient、LLMResponse
src/palbot/llm/base.py               # LLMClient 协议 + LLMResponse
src/palbot/llm/openai_client.py      # OpenAI 兼容实现（chat completions）
src/palbot/tools/__init__.py
src/palbot/tools/registry.py         # Tool、ToolRegistry
src/palbot/tools/builtin.py          # read_file、write_file、run_shell
src/palbot/tools/truncate.py         # 工具输出过长时简单截断
src/palbot/agent/__init__.py
src/palbot/agent/loop.py             # run_turn：单回合 agent loop
src/palbot/cli.py                    # REPL + 组装依赖
tests/fakes.py                       # FakeLLMClient
tests/test_config.py
tests/test_openai_convert.py
tests/test_registry.py
tests/test_builtin_tools.py
tests/test_truncate.py
tests/test_loop.py
tests/test_cli.py
```

添加依赖：

```bash
uv add openai python-dotenv
```

## 接口与数据结构

下面的签名**必须照抄**（可以加私有辅助函数，但不要改公开签名）。

### `messages.py`：与供应商无关的消息结构

内部消息结构**不跟任何 SDK 绑定**；转换成 OpenAI chat completions 格式只在 `llm/openai_client.py` 里做。

```python
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True)
class TextBlock:
    text: str

@dataclass(frozen=True)
class ReasoningBlock:
    text: str            # 模型的思考过程（部分模型会返回 reasoning_content；没有就不出现这个块）

@dataclass(frozen=True)
class ToolUseBlock:
    id: str              # LLM 给的调用 id，tool_result 要回填它
    name: str
    input: dict          # 已解析成字典的参数

@dataclass(frozen=True)
class ToolResultBlock:
    tool_use_id: str
    content: str         # 已经截断过的文本
    is_error: bool = False

Block = TextBlock | ReasoningBlock | ToolUseBlock | ToolResultBlock

@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    content: tuple[Block, ...]   # 用 tuple，保证不可变

def user_text(text: str) -> Message: ...            # 便捷构造：一条纯文本 user 消息
def text_of(message: Message) -> str: ...           # 拼接消息里所有 TextBlock 的文本（用 "\n" 连接），不含 ReasoningBlock
def tool_uses_of(message: Message) -> list[ToolUseBlock]: ...  # 取出所有 ToolUseBlock，保持顺序
```

### `llm/base.py`：LLM 客户端协议

```python
from dataclasses import dataclass
from typing import Protocol
from palbot.messages import Message

@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict    # JSON Schema，{"type": "object", "properties": {...}, "required": [...]}

@dataclass(frozen=True)
class LLMResponse:
    message: Message      # role 固定为 "assistant"
    stop_reason: str      # 供应商返回的结束原因原样透传，如 "stop" | "tool_calls" | "length"
    input_tokens: int = 0
    output_tokens: int = 0

class LLMClient(Protocol):
    def complete(
        self,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
    ) -> LLMResponse: ...
```

`ToolSpec` 放在 `llm/base.py`，因为它是"告诉 LLM 有哪些工具"的数据；`tools/` 依赖 `llm/base.py`，反过来不行。
`agent/loop.py` 判断要不要继续循环，只看消息里有没有 `ToolUseBlock`，不看 `stop_reason`。

### `llm/openai_client.py`：OpenAI 兼容实现（chat completions）

```python
class OpenAICompatClient:
    """通过 openai SDK 的 chat completions 接口调用任何 OpenAI 兼容服务（官方接口或中转站均可）。"""

    def __init__(self, sdk_client, model: str, max_tokens: int = 4096) -> None:
        # sdk_client：openai.OpenAI 实例；由外部创建后注入，测试时可换成假对象
        ...

    def complete(self, system, messages, tools) -> LLMResponse: ...

def to_api_messages(system: str, messages: list[Message]) -> list[dict]: ...  # 纯函数：内部结构 → chat 消息列表
def to_api_tools(tools: list[ToolSpec]) -> list[dict]: ...                    # 纯函数
def from_api_message(api_message) -> Message: ...                             # 纯函数：choices[0].message → 内部 Message
```

**`to_api_messages` 转换规则**（结果第一条永远是 system）：

1. 第一条：`{"role": "system", "content": system}`
2. `user` 消息里的 `TextBlock` → `{"role": "user", "content": 文本}`（多个 TextBlock 用 `"\n"` 拼成一条）
3. `user` 消息里的每个 `ToolResultBlock` → **单独一条**
   `{"role": "tool", "tool_call_id": tool_use_id, "content": content}`
   （`is_error=True` 时在 content 前加 `"[错误] "`，chat 格式没有 is_error 字段）
4. `assistant` 消息 → **一条**
   ```python
   {
       "role": "assistant",
       "content": 所有 TextBlock 拼接的文本，没有就为 None,
       "reasoning_content": ReasoningBlock 的文本,          # 只有存在 ReasoningBlock 时才加这个键
       "tool_calls": [                                       # 只有存在 ToolUseBlock 时才加这个键
           {"id": b.id, "type": "function",
            "function": {"name": b.name, "arguments": json.dumps(b.input, ensure_ascii=False)}},
           ...
       ],
   }
   ```

**`to_api_tools`**：每个 `ToolSpec` →
`{"type": "function", "function": {"name": ..., "description": ..., "parameters": input_schema}}`

**`from_api_message`**（读 SDK 返回对象的属性）：
- `getattr(m, "reasoning_content", None)` 非空 → `ReasoningBlock`（放最前面）
- `m.content` 非空 → `TextBlock`
- `m.tool_calls` 里每一项 → `ToolUseBlock(id=tc.id, name=tc.function.name, input=json.loads(tc.function.arguments or "{}"))`
  - `arguments` 不是合法 JSON 时：`input={"_raw_arguments": 原字符串}`，不要抛异常（工具执行时会因缺参数报错，错误会回给模型）
- 返回 `Message("assistant", 上面这些块)`

**`complete`**：
- 调用 `self._sdk.chat.completions.create(model=..., max_tokens=..., messages=to_api_messages(system, messages), tools=to_api_tools(tools))`；`tools` 为空列表时**不传** `tools` 参数
- `choice = response.choices[0]`；`message = from_api_message(choice.message)`；`stop_reason = choice.finish_reason or ""`
- token 数从 `response.usage.prompt_tokens` / `completion_tokens` 读取；`usage` 为 None 时记 0

创建真实 SDK 客户端只在 `cli.py` 里做：

```python
openai.OpenAI(api_key=settings.api_key, base_url=settings.base_url)
```

> 为什么要有 `ReasoningBlock`：部分模型（例如 DeepSeek 的思考模式）会在回复里返回 `reasoning_content`，并要求**请求带 tools 时把之前各轮的 `reasoning_content` 原样回传**（参考 https://api-docs.deepseek.com/guides/thinking_mode ）。这是可选的：模型不返回就没有这个块，转换时也不加 `reasoning_content` 键，对其他模型没有影响。

### `config.py`

```python
@dataclass(frozen=True)
class Settings:
    api_key: str                         # 必填，来自 PALBOT_API_KEY
    base_url: str                        # 必填，来自 PALBOT_BASE_URL（任何 OpenAI 兼容服务）
    model: str                           # 必填，来自 PALBOT_MODEL
    workdir: Path = Path(".")            # 工具可以访问的根目录
    shell_timeout_s: float = 30.0
    max_result_chars: int = 4000
    max_tool_rounds: int = 20

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings": ...
```

- 必填：`PALBOT_API_KEY`、`PALBOT_BASE_URL`、`PALBOT_MODEL`（没有默认值，代码里**不写死**任何 key、地址或模型名）。
- 可选：`PALBOT_WORKDIR`，缺省为 `Path(".")`；其余字段用上面的默认值。
- 值为空字符串也算缺失。缺失时**一次列出所有缺的变量名**（按 API_KEY、BASE_URL、MODEL 的顺序），抛
  `ConfigError("缺少环境变量：PALBOT_BASE_URL, PALBOT_MODEL，请复制 .env.example 为 .env 并填写")`。
  `ConfigError` 定义在本文件，继承 `Exception`。
- `from_env` 只读传入的 `env`，**不要**在里面直接读 `os.environ`，也不要在里面调 `load_dotenv`（那是 `cli.py` 的事），这样测试可以传字典。

### `tools/registry.py`

```python
ToolHandler = Callable[[dict], str]   # 输入 LLM 给的参数字典，返回文本结果；出错就抛异常

@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    handler: ToolHandler

class ToolRegistry:
    def __init__(self, tools: Iterable[Tool] = ()) -> None: ...
    def register(self, tool: Tool) -> None: ...       # 重名抛 ValueError
    def specs(self) -> list[ToolSpec]: ...            # 按注册顺序
    def execute(self, call: ToolUseBlock) -> tuple[str, bool]: ...
        # 返回 (原始输出文本, 是否出错)
        # 未知工具 → ("未知工具：xxx", True)
        # handler 抛异常 → (f"{异常类型名}: {异常信息}", True)
        # 注意：这里不截断，截断在 agent loop 里做
```

### `tools/builtin.py`

```python
def make_read_file(workdir: Path) -> Tool: ...
def make_write_file(workdir: Path) -> Tool: ...
def make_run_shell(workdir: Path, timeout_s: float) -> Tool: ...
def default_tools(workdir: Path, timeout_s: float) -> list[Tool]: ...   # 返回上面三个
def resolve_in_workdir(workdir: Path, path: str) -> Path: ...
    # 把相对路径解析到 workdir 下；解析后（resolve()）不在 workdir 内就抛 PermissionError("路径越界：...")
```

| 工具 | input_schema 参数 | 行为 |
|---|---|---|
| `read_file` | `path: string`（必填） | 读 UTF-8 文本并返回；文件不存在 → 抛 `FileNotFoundError` |
| `write_file` | `path: string`、`content: string`（都必填） | 自动创建父目录，覆盖写入，返回 `已写入 {path}（{n} 字符）` |
| `run_shell` | `command: string`（必填） | `subprocess.run(command, shell=True, cwd=workdir, capture_output=True, text=True, timeout=timeout_s)`；返回 `exit_code: {code}\n--- stdout ---\n{stdout}\n--- stderr ---\n{stderr}`；超时返回 `命令超时（{timeout_s} 秒）：{command}`（不抛异常） |

每个工具的 `description` 用一句中文写清楚用途。

### `tools/truncate.py`：简单截断

```python
def truncate_output(text: str, max_chars: int) -> str: ...
```

- `len(text) <= max_chars`：原样返回。
- 超长：返回 `前 max_chars//2 个字符` + `\n\n[已截断：共 {len(text)} 字符，省略中间部分]\n\n` + `后 max_chars//4 个字符`。
- 纯函数，不写文件。

### `agent/loop.py`：单回合 agent loop

```python
@dataclass(frozen=True)
class LoopConfig:
    system: str
    max_tool_rounds: int = 20
    max_result_chars: int = 4000

@dataclass(frozen=True)
class TurnResult:
    messages: list[Message]     # 本回合结束后的完整消息列表（新列表，不修改传入的列表）
    final_text: str             # 最后一条 assistant 消息的文本
    tool_rounds: int            # 本回合执行了几轮工具
    stop: Literal["end", "max_rounds"]

def run_turn(
    llm: LLMClient,
    registry: ToolRegistry,
    config: LoopConfig,
    history: list[Message],
    user_input: str,
) -> TurnResult: ...
```

流程（无状态：所有输入通过参数传入，结果通过返回值传出）：

1. `messages = [*history, user_text(user_input)]`
2. 循环：
   1. `resp = llm.complete(config.system, messages, registry.specs())`，把 `resp.message` 追加到 `messages`
   2. `calls = tool_uses_of(resp.message)`；为空 → 返回 `stop="end"`
   3. 若已执行轮数 == `max_tool_rounds` → 返回 `stop="max_rounds"`，`final_text` 为 `"（已达到工具调用轮数上限，本回合停止）"`
   4. 逐个执行：`raw, is_error = registry.execute(call)`，`content = truncate_output(raw, config.max_result_chars)`
   5. 把本轮**所有**结果放进**一条** user 消息：`Message("user", tuple(ToolResultBlock(...) for ...))` 追加，轮数 +1，回到 2.1

注意：`max_rounds` 返回时，最后一条消息是带 tool_use 的 assistant 消息、没有对应 tool_result。下一回合再发给 API 会报错，所以返回前要补一条 user 消息，为每个 tool_use 填一个 `ToolResultBlock(content="（未执行：已达到轮数上限）", is_error=True)`。

`run_turn` 里**不打印、不读输入、不读环境变量**。

### `cli.py`

```python
SYSTEM_PROMPT = "你是 PalBot，一个在本地运行的个人助手。回答简洁，必要时使用工具。"

def repl(
    turn: Callable[[list[Message], str], TurnResult],
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> list[Message]: ...
    # 循环：input_fn("你> ") 读一行
    #   空行 → 跳过；"/exit" 或 "/quit" → 结束；EOFError / KeyboardInterrupt → 结束
    #   否则 result = turn(history, line)；history = result.messages；print_fn(f"PalBot> {result.final_text}")
    # 返回最终 history（方便测试）

def build_turn(settings: Settings, llm: LLMClient) -> Callable[[list[Message], str], TurnResult]: ...
    # 组装 ToolRegistry(default_tools(...)) 和 LoopConfig，返回闭包：
    # lambda history, text: run_turn(llm, registry, config, history, text)

def main() -> None: ...
    # load_dotenv() → Settings.from_env(os.environ) → 创建 openai.OpenAI → OpenAICompatClient
    # → build_turn → repl
    # ConfigError 时打印错误信息并 sys.exit(1)，不要打印堆栈
```

`__main__.py` 的 `main()` 改为调用 `palbot.cli.main()`。

## 测试（全部不联网）

`tests/fakes.py`：

```python
class FakeLLMClient:
    """按顺序返回预设回复的假 LLM，并记录每次调用的参数。"""
    def __init__(self, responses: list[LLMResponse]) -> None: ...
    calls: list[tuple[str, list[Message], list[ToolSpec]]]   # 每次 complete 的 (system, messages 副本, tools)
    def complete(self, system, messages, tools) -> LLMResponse: ...   # 预设用完时抛 AssertionError

def text_reply(text: str) -> LLMResponse: ...                         # 便捷构造：纯文本，stop_reason="stop"
def tool_reply(*calls: tuple[str, str, dict]) -> LLMResponse: ...     # (id, name, input)，stop_reason="tool_calls"
```

必须覆盖的测试用例：

| 文件 | 用例 |
|---|---|
| `test_config.py` | 三个必填变量都给时正确读取；分别缺 `PALBOT_API_KEY` / `PALBOT_BASE_URL` / `PALBOT_MODEL` 时抛 `ConfigError` 且错误信息里有缺的那个变量名（可用 `pytest.mark.parametrize`）；同时缺两个时错误信息里两个都有；值为空字符串视为缺失；不给 `PALBOT_WORKDIR` 时 `workdir == Path(".")` |
| `test_openai_convert.py` | `to_api_messages`：第一条是 system；纯文本 user；assistant 带 tool_calls 时 `arguments` 是 JSON 字符串、无文本时 `content` 为 None；有 ReasoningBlock 时带 `reasoning_content`、没有时不带这个键；一条 user 消息里两个 ToolResultBlock 变成两条 `role=tool` 消息且 `tool_call_id` 对得上；is_error 加 `[错误] ` 前缀。`to_api_tools` 的格式。`from_api_message` 用 `types.SimpleNamespace` 模拟 SDK 对象：纯文本、带 reasoning_content、带两个 tool_calls、`arguments` 非法 JSON 不抛异常。`OpenAICompatClient.complete` 用假 `sdk_client`（`SimpleNamespace(chat=SimpleNamespace(completions=假对象))`）验证传参（tools 为空时不传 `tools`）、`finish_reason` 和 token 数 |
| `test_registry.py` | 注册与 `specs()` 顺序；重名抛 `ValueError`；未知工具返回错误；handler 抛异常被转成 `(…, True)` |
| `test_builtin_tools.py`（用 `tmp_path`） | 写后读；write_file 自动建父目录；`../x` 越界被拒（`registry.execute` 返回 is_error=True）；`run_shell("echo hi")` 含 `exit_code: 0` 和 `hi`；`run_shell` 超时（`timeout_s=0.5`，命令 `sleep 2`）返回超时提示 |
| `test_truncate.py` | 不超长原样返回；超长时返回含 `[已截断`、开头和结尾的内容都保留、返回长度明显小于原文 |
| `test_loop.py` | ① 无工具：一次调用直接返回 `stop="end"`、`tool_rounds=0`；② 一轮工具：LLM 先要 `write_file` 再回文本，文件真的被写入、消息顺序为 user → assistant(tool_use) → user(tool_result) → assistant(text)、tool_result 的 `tool_use_id` 对得上；③ 一条回复里两个 tool_use，结果合并在**同一条** user 消息里；④ 超长工具输出被截断后才进入消息列表（`max_result_chars` 设小一点）（检查第二次 `complete` 收到的消息）；⑤ 达到 `max_tool_rounds=2` 时 `stop="max_rounds"` 且末尾补了未执行的 tool_result；⑥ 传入的 `history` 列表没有被修改；⑦ LLM 回复里带 ReasoningBlock 时，它原样保留在消息列表里（第二次 `complete` 收到的 assistant 消息里还有它），但 `final_text` 不包含思考内容 |
| `test_cli.py` | 用假 `turn` 和脚本化 `input_fn`：两轮对话后 `/exit` 结束，`print_fn` 收到两次 `PalBot> …`，history 正确传递；`EOFError` 正常结束 |

## 验收标准

- [x] 上表所有测试用例存在且通过；`uv run pytest` 全绿，**断网也能通过**
- [x] `uv run ruff check .` 无报错
- [x] `run_turn`、`ToolRegistry`、`truncate_output`、`Settings.from_env` 都不读 `os.environ`、不 `print`、不用模块级可变全局变量
- [x] `openai` 只在 `llm/openai_client.py` 和 `cli.py`（创建 SDK 客户端）里被 import；`grep -rn "import openai\|from openai" src/` 只出现这两个文件
- [x] 手动验证（需要真实 key，可选）：`cp .env.example .env` 填 key 后 `uv run palbot`，输入"在当前目录创建 hello.txt，内容是 hi，然后读出来给我"，能看到文件被创建、回复里有 hi
- [x] 任何地方都没有提交真实 API key；`src/` 里没有写死任何 base_url 或模型名（`grep -rn "http" src/` 应该没有结果）
- [x] `uv run python scripts/check_tasks.py` 通过

## 测试命令

```bash
uv sync
uv run pytest
uv run ruff check .
uv run python scripts/check_tasks.py
# 可选，需要 .env 里的真实 key：
uv run palbot
```

## 不要做的事

- 不要做本卡没列出的功能（流式输出、异步、历史持久化、权限确认等都不做）；本卡只做 workdir 路径限制
- 不要在测试里调用真实 API
- 不要把 `openai` 的类型或 chat 消息字典泄漏到 `messages.py` / `agent/loop.py` / `tools/`

## 备注

- 服务地址、key、模型名全部来自 `.env`，换服务（官方接口或中转站）只改 `.env`，不改代码。
- `reasoning_content` 回传规则参考：https://api-docs.deepseek.com/guides/thinking_mode 。
- 参考：learn-claude-code s01（agent loop）、s02（工具）；OpenAI chat completions 的 tools / tool_calls 格式。
- 兼容支持从环境变量读取 `PALBOT_MODEL` 或 `PALBOT_MODEL_NAME`。
- 在 `OpenAICompatClient` 中支持对返回 `reasoning_effort to 'none'` 的模型/网关自动重试。
- 已用配置的真实模型进行端到端手工测试验证：创建 hello.txt 并读回，2 轮工具调用顺利完成。