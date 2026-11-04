---
id: task-001
title: 项目骨架：uv、src/palbot 包结构、pytest、.env.example
status: done
depends_on: []
created: 2026-11-04
---

开始前先读 AGENTS.md 和 STATE.md。

## 目标

建好一个能 `uv run pytest` 通过的空项目骨架。**本卡不写任何业务逻辑。**

## 要创建或修改的文件

```
pyproject.toml            # uv 生成后按下文修改
.python-version           # uv 生成，内容 3.11 或更高
.gitignore
.env.example
README.md                 # 3~5 行简介 + 常用命令
src/palbot/__init__.py
src/palbot/__main__.py
tests/__init__.py         # 空文件
tests/test_smoke.py
uv.lock                   # uv 自动生成，要提交
```

已存在、**不要改**的文件：`AGENTS.md`、`STATE.md`（只改本卡对应行的状态）、`docs/`、`scripts/`。

## 步骤

1. 在项目根目录执行（目录里已有 AGENTS.md 等文件，没关系）：
   ```bash
   uv init --package --name palbot --python 3.11 .
   ```
   - 如果项目里**已经有** `pyproject.toml`（之前 uv init 过），跳过这条命令，直接按第 3 步修改。
   - uv 生成的 `src/palbot/__init__.py` 里有一个打印 Hello 的 `main()` 示例，第 4 步会整体替换掉。
   - 如果生成了 `hello.py` / `main.py` 之类的示例文件，删掉。
   - 目录还不是 git 仓库时 uv 会顺便 `git init`，这是正常的。
2. 添加开发依赖：
   ```bash
   uv add --dev pytest ruff
   ```
3. 把 `pyproject.toml` 改成下面的样子（版本号以 uv 实际生成的为准，`[build-system]` 保留 uv 生成的内容）：
   ```toml
   [project]
   name = "palbot"
   version = "0.1.0"
   description = "本地单窗口 personal agent"
   readme = "README.md"
   requires-python = ">=3.11"
   dependencies = []

   [project.scripts]
   palbot = "palbot.__main__:main"

   [dependency-groups]
   dev = ["pytest>=8", "ruff>=0.6"]

   [tool.pytest.ini_options]
   testpaths = ["tests"]
   addopts = "-q"

   [tool.ruff]
   line-length = 100
   target-version = "py311"

   [tool.ruff.lint]
   select = ["E", "F", "I", "B", "UP"]
   ```
4. `src/palbot/__init__.py`：
   ```python
   """PalBot：本地单窗口 personal agent。"""

   __version__ = "0.1.0"
   ```
5. `src/palbot/__main__.py`：只有一个 `main() -> None`，打印 `PalBot 0.1.0（骨架，尚未实现对话）`，并带 `if __name__ == "__main__": main()`。版本号从 `palbot.__version__` 读取，不要写死两遍。
6. `.gitignore` 至少包含：
   ```
   .venv/
   __pycache__/
   *.pyc
   .pytest_cache/
   .ruff_cache/
   .env
   .palbot/          # 本地运行时数据（预留）
   dist/
   build/
   *.egg-info/
   ```
7. `.env.example`（只放占位符，**不放真实 key**）：
   ```
   # 复制为 .env 后填写；.env 不会被提交
   # 任何 OpenAI 兼容服务都可以（官方接口或第三方中转站），三项都必填
   PALBOT_API_KEY=sk-your-key-here
   PALBOT_BASE_URL=https://your-provider.example.com/v1
   PALBOT_MODEL=your-model-name
   ```
8. `tests/test_smoke.py`：
   - `test_version()`：`import palbot`，断言 `palbot.__version__ == "0.1.0"`；
   - `test_main_prints(capsys)`：调用 `palbot.__main__.main()`，断言输出里包含 `PalBot`。

## 验收标准

- [x] `uv sync` 成功，生成 `.venv/` 和 `uv.lock`
- [x] `uv run pytest` 显示 2 passed
- [x] `uv run palbot` 和 `uv run python -m palbot` 都打印 `PalBot 0.1.0（骨架，尚未实现对话）`
- [x] `uv run ruff check .` 无报错
- [x] `.env` 在 `.gitignore` 里；`git status` 里看不到 `.venv/`、`.env`
- [x] 仓库里没有 uv 生成的示例文件（hello.py 等）
- [x] `uv run python scripts/check_tasks.py` 通过

## 测试命令

```bash
uv sync
uv run pytest
uv run palbot
uv run python -m palbot
uv run ruff check .
uv run python scripts/check_tasks.py
```

## 不要做的事

- 不要用 pip / conda；不要全局安装任何东西
- 先不要添加 `openai` 等运行时依赖（task-002 再加）
- 不要创建 `src/palbot/` 下的其他子模块

## 备注

- 微调 `scripts/check_tasks.py` 第 170 行拆行，以满足 `ruff` 100 字符行长限制。