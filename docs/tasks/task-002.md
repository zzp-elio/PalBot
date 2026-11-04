---
id: task-002
title: 简化为最小 agent loop：4 个源文件 + 3 个小测试
status: done
depends_on: [task-001]
created: 2026-11-04
---

开始前先读 AGENTS.md 和 STATE.md。

## 背景

仓库里已经按旧版 task-002 实现了一套 agent loop。它太重了：4 种 Block 类型加转换层、冻结 dataclass、Protocol、依赖注入、防御性 getattr……现在功能只有"聊天 + 3 个工具"，用不上这些。

**原则：复杂度按需慢慢加。** 先用最直白的代码把 loop 跑通（参考 learn-claude-code 的 s01–s02）。以后某个模块真的需要抽象（换消息格式、加多种客户端等）时，再单独建卡、调研、在 `docs/decisions/` 里记录，然后再加。

## 目标

用 **4 个源文件**实现最小 agent loop：

- 消息一律用 OpenAI chat completions 格式的**普通 dict**，不自己定义消息类；
- 直接用 `openai.OpenAI` 客户端，不包接口层；
- 工具只有 `read_file`、`write_file`、`run_shell`。

## 不做（范围外）

- 不定义 Message/Block/LLMClient 之类的类、Protocol 或转换函数
- 不做流式输出、记忆、压缩、权限、多会话
- 不加 `openai`、`python-dotenv` 之外的运行时依赖
- 不写死任何 API 地址、模型名或 key（用户用的是第三方中转站）

## 第 1 步：删除旧实现

在仓库根目录执行（文件不存在就跳过）：

```bash
git rm -r --ignore-unmatch src/palbot/messages.py src/palbot/llm src/palbot/agent src/palbot/tools \
  tests/fakes.py tests/test_openai_convert.py tests/test_registry.py tests/test_builtin_tools.py \
  tests/test_truncate.py tests/test_loop.py tests/test_cli.py tests/test_config.py
```

注意：`src/palbot/agent/`（目录）和 `src/palbot/tools/`（目录）删掉后，下面会新建同名的**单文件** `agent.py`、`tools.py`。

删完后 `src/palbot/` 里应该只剩 `__init__.py`、`__main__.py`、`config.py`、`cli.py`（后两个下面会整体覆盖）。

## 第 2 步：依赖与配置

1. 确认依赖（已有就不用再加）：`uv add openai python-dotenv`
2. `pyproject.toml` 的 `[project.scripts]` 保持 `palbot = "palbot.__main__:main"`。
3. `.env.example` 保持 task-001 里的内容（`PALBOT_API_KEY`、`PALBOT_BASE_URL`、`PALBOT_MODEL` 三项）。`.env` 必须在 `.gitignore` 里。

## 第 3 步：写源文件（照抄即可，整个文件覆盖）

`src/palbot/__main__.py`：

```python
from palbot.cli import main

if __name__ == "__main__":
    main()
```

`src/palbot/config.py`：

```python
"""从环境变量读取模型配置。key、地址、模型名都不写死，换服务只改 .env。"""

import os
from dataclasses import dataclass

REQUIRED_VARS = ("PALBOT_API_KEY", "PALBOT_BASE_URL", "PALBOT_MODEL")


@dataclass
class Config:
    api_key: str
    base_url: str
    model: str


def load_config() -> Config:
    """读取 os.environ（.env 由 cli 先加载进来）；缺变量就直接退出并提示。"""
    missing = [name for name in REQUIRED_VARS if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"缺少环境变量：{', '.join(missing)}，请复制 .env.example 为 .env 并填写")
    return Config(
        api_key=os.environ["PALBOT_API_KEY"],
        base_url=os.environ["PALBOT_BASE_URL"],
        model=os.environ["PALBOT_MODEL"],
    )
```

`src/palbot/tools.py`：

```python
"""工具：给模型看的 TOOLS 描述 + 真正执行的 TOOL_HANDLERS。

加一个新工具 = 写一个函数 + 在 TOOL_HANDLERS 和 TOOLS 里各加一项。
"""

import subprocess
from pathlib import Path

MAX_OUTPUT_CHARS = 10_000  # 工具输出太长会撑爆上下文，超过就截断
SHELL_TIMEOUT = 30  # 秒


def safe_path(path: str) -> Path:
    """把路径限制在当前工作目录内，防止模型读写项目外的文件。"""
    workdir = Path.cwd().resolve()
    full = (workdir / path).resolve()
    if not full.is_relative_to(workdir):
        raise ValueError(f"路径越界：{path}")
    return full


def truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[已截断，共 {len(text)} 字符]"


def read_file(path: str) -> str:
    return safe_path(path).read_text(encoding="utf-8")


def write_file(path: str, content: str) -> str:
    full = safe_path(path)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")
    return f"已写入 {path}（{len(content)} 字符）"


def run_shell(command: str) -> str:
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=Path.cwd(),
            capture_output=True,
            text=True,
            timeout=SHELL_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return f"命令超时（{SHELL_TIMEOUT} 秒）：{command}"
    return f"exit_code: {result.returncode}\n{result.stdout}{result.stderr}"


TOOL_HANDLERS = {
    "read_file": read_file,
    "write_file": write_file,
    "run_shell": run_shell,
}


def _tool(name: str, description: str, params: dict[str, str]) -> dict:
    """生成 OpenAI function 格式的工具描述（参数都是必填字符串）。"""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {k: {"type": "string", "description": v} for k, v in params.items()},
                "required": list(params),
            },
        },
    }


TOOLS = [
    _tool("read_file", "读取工作目录下的文本文件", {"path": "相对路径"}),
    _tool(
        "write_file",
        "写入（覆盖）工作目录下的文本文件",
        {"path": "相对路径", "content": "文件内容"},
    ),
    _tool("run_shell", "在工作目录执行 shell 命令，返回退出码和输出", {"command": "要执行的命令"}),
]
```

`src/palbot/agent.py`：

```python
"""最小 agent loop：调模型 → 有工具调用就执行 → 结果追加回去 → 再调模型，直到模型不再调工具。"""

import json

from palbot.tools import TOOL_HANDLERS, TOOLS, truncate

SYSTEM_PROMPT = "你是 PalBot，一个在本地运行的个人助手。回答简洁，必要时使用工具。"
MAX_ROUNDS = 20  # 防止模型无限调工具


def run_tool(tool_call) -> str:
    """执行一个工具调用；任何错误都变成文本交还给模型，让它自己调整。"""
    name = tool_call.function.name
    handler = TOOL_HANDLERS.get(name)
    if handler is None:
        return f"错误：未知工具 {name}"
    try:
        args = json.loads(tool_call.function.arguments or "{}")
        return truncate(handler(**args))
    except Exception as e:
        return f"错误：{type(e).__name__}: {e}"


def agent_loop(client, model: str, messages: list[dict]) -> str:
    """跑完一个回合，直接往 messages 里追加；返回模型最后的文字回复。"""
    for _ in range(MAX_ROUNDS):
        response = client.chat.completions.create(model=model, messages=messages, tools=TOOLS)
        message = response.choices[0].message

        # 原样存回 assistant 消息：包括 tool_calls，以及部分模型返回的 reasoning_content
        # （有的模型要求带工具时把 reasoning_content 回传）。exclude_none 去掉值为空的字段。
        messages.append(message.model_dump(exclude_none=True))

        if not message.tool_calls:
            return message.content or ""

        for tool_call in message.tool_calls:
            print(f"  [工具] {tool_call.function.name} {tool_call.function.arguments}")
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": run_tool(tool_call),
                }
            )

    return "（已达到工具调用轮数上限，本回合停止）"
```

关于 `agent.py` 的两点说明：

- `message.model_dump(exclude_none=True)` 会把 SDK 返回的 assistant 消息转成 dict，**保留** `tool_calls` 和 SDK 没定义的额外字段（如部分模型返回的 `reasoning_content`），下一轮原样发回去。不要改成手动挑字段。
- 工具出错不抛异常，而是把错误文本作为 tool 结果交给模型。

`src/palbot/cli.py`：

```python
"""命令行聊天窗口：读一行 → 跑一个回合 → 打印回复。"""

from dotenv import load_dotenv
from openai import OpenAI

from palbot.agent import SYSTEM_PROMPT, agent_loop
from palbot.config import load_config


def main() -> None:
    load_dotenv()  # 把 .env 里的变量读进环境变量
    config = load_config()
    client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    # 整个会话共用一个 messages 列表，所以模型记得之前聊过什么
    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    print("PalBot 已启动，输入 /exit 退出。")
    while True:
        try:
            query = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if query in ("/exit", "/quit"):
            break
        if not query:
            continue
        messages.append({"role": "user", "content": query})
        print(f"PalBot> {agent_loop(client, config.model, messages)}")
```

## 第 4 步：测试（3 个文件，全部离线）

`tests/test_smoke.py` 只保留 `test_version()`，**删掉 `test_main_prints`**（`main()` 现在会进入 REPL 等待输入，不能再直接调用）。

`tests/test_tools.py`：

```python
import pytest

from palbot.tools import read_file, run_shell, safe_path, truncate, write_file


def test_write_then_read(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_file("sub/hello.txt", "hi")
    assert read_file("sub/hello.txt") == "hi"


def test_path_escape_rejected(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError):
        safe_path("../outside.txt")


def test_run_shell_and_truncate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert "hi" in run_shell("echo hi")
    assert "已截断" in truncate("x" * 50, limit=10)
```

`tests/test_agent.py`：

```python
from types import SimpleNamespace

from openai.types.chat import ChatCompletionMessage

from palbot.agent import agent_loop


class FakeClient:
    """假的 OpenAI 客户端：按顺序返回预设的 assistant 消息，不联网。"""

    def __init__(self, replies: list[dict]):
        self.replies = [ChatCompletionMessage.model_validate(r) for r in replies]
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=self.replies.pop(0))])


def test_one_tool_round_then_text(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = FakeClient(
        [
            {
                "role": "assistant",
                "content": None,
                "reasoning_content": "先写文件",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "write_file",
                            "arguments": '{"path": "a.txt", "content": "hi"}',
                        },
                    }
                ],
            },
            {"role": "assistant", "content": "写好了"},
        ]
    )
    messages = [{"role": "user", "content": "写个文件"}]

    reply = agent_loop(client, "fake-model", messages)

    assert reply == "写好了"
    assert (tmp_path / "a.txt").read_text() == "hi"
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "assistant"]
    assert messages[1]["reasoning_content"] == "先写文件"  # 思考内容被保留，下一轮会回传
    assert messages[2]["tool_call_id"] == "call_1"
```

`tests/test_config.py`：

```python
import pytest

from palbot.config import load_config


def test_missing_vars(monkeypatch):
    monkeypatch.setenv("PALBOT_API_KEY", "sk-test")
    monkeypatch.delenv("PALBOT_BASE_URL", raising=False)
    monkeypatch.delenv("PALBOT_MODEL", raising=False)
    with pytest.raises(SystemExit, match="PALBOT_BASE_URL, PALBOT_MODEL"):
        load_config()
```

## 第 5 步：自测

```bash
uv sync
uv run pytest            # 应该显示 6 passed（5 个新测试 + test_version）
uv run ruff check .      # All checks passed!
uv run ruff format .     # 格式化一下
grep -rn "http" src/     # 应该没有结果（地址只来自 .env）
```

手动试跑（需要真实 key）：`cp .env.example .env`，填上三项后执行 `uv run palbot`，然后：

1. 输入"你好"，应该得到文字回复；
2. 输入"在当前目录创建 hello.txt，内容是 hi，然后读出来给我看"，应该看到 `[工具] write_file …`、`[工具] read_file …` 两行，最后回复里有 hi；
3. 输入 `/exit` 退出。

没有 key 时，直接运行 `uv run palbot` 应该打印"缺少环境变量：…"并退出，而不是报一大段 traceback。

## 验收标准

- [ ] `src/palbot/` 下只有 `__init__.py`、`__main__.py`、`config.py`、`tools.py`、`agent.py`、`cli.py` 6 个文件，没有子目录
- [ ] `tests/` 下只有 `test_smoke.py`、`test_tools.py`、`test_agent.py`、`test_config.py`，没有 `fakes.py`
- [ ] `uv run pytest` 全部通过，`uv run ruff check .` 无报错
- [ ] `grep -rn "http" src/` 没有结果
- [ ] 手动试跑的 3 步都符合预期（没有 key 可跳过，在汇报里说明）
- [ ] 把本卡 `status` 改为 `done`，同步 STATE.md，运行 `python3 scripts/check_tasks.py` 通过

> 后续变更：2026-11-04 改用 Responses API，见 [001](../decisions/001-使用OpenAI-Responses-API.md)。本卡中的 Chat Completions 代码示例已过时，以 src/ 为准。
