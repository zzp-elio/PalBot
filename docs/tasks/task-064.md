---
id: task-064
title: 用官方 tavily-python 接入基础 web_search 函数工具
status: done
depends_on: []
created: 2026-11-16
---

开始前先读 AGENTS.md 和 STATE.md。

本卡把 Tavily 基础搜索做成 PalBot 的普通函数工具 `web_search`：走现有 `function_call` / `function_call_output` 循环，不接入 OpenAI 托管 `web_search`，也不改流装配或中断结算。密钥只从环境变量 `TAVILY_API_KEY` 读取。

## 为什么做

模型需要查最新事实或给出可点来源时，不能依赖中转是否支持 Responses 托管搜索，也不应把搜索能力和模型供应商绑在一起。用户已准备 Tavily 密钥，希望先用官方 Python SDK 接入最小可用的基础搜索。若把供应商细节写进 `tools.py`，或把搜索挂到 TurnView 上，后续换服务或共享 TUI / Telegram 入口都会变复杂。

## 参考的 OSS 实现

本地只读仓库（不要修改、不要 clone）：

- OpenClaw `/Users/zzp/zzp/oss-ref/openclaw`（`f77032845236b5f6093c81b12be9bc4bbf69c3da`）：`docs/tools/web.md` 把 `web_search` 做成普通函数工具，可用 `TAVILY_API_KEY` 接 Tavily；未配置供应商时不假装能搜。本卡采纳“稳定工具名 + 外部注入实现”，不搬它的多供应商注册表，也不接入官方托管搜索。源码：<https://github.com/openclaw/openclaw/blob/f77032845236b5f6093c81b12be9bc4bbf69c3da/docs/tools/web.md>
- Hermes `/Users/zzp/zzp/oss-ref/hermes-agent`（`1fcc57e6d23052e46265efc30b57c7e9a971e08b`）：`tools/web_tools.py` 的 `web_search_tool(query, limit=5)` 对模型暴露统一参数，Tavily 只是后端之一。本卡第一版只接 Tavily，不引入 registry。源码：<https://github.com/NousResearch/hermes-agent/blob/1fcc57e6d23052e46265efc30b57c7e9a971e08b/tools/web_tools.py>

## 如何做（技术实现）

### A. 工具表面与执行路径

1. 工具名固定为 `web_search`，参数仅为必填 `query` 和可选 `max_results`。
2. 描述要求：需要最新事实或来源时再搜；回答引用可点击 URL；无关问题不滥搜；一次用户问题可能多次搜索且有真实费用。
3. 沿用 `TOOLS` / `TOOL_HANDLERS` / `run_tool` / `agent_loop`。搜索在 PalBot 本地执行后回传 `function_call_output`。
4. `tools.py` 只做参数校验、权限审批、取消检查、结果格式化；不出现 Tavily 分支、URL 或 SDK 类型。
5. 供应商实现放在独立模块，由外层把 `search(query, max_results)` 回调注入 `Runtime` → `agent_loop` → `run_tool`，不挂在 `TurnView` 上。TUI 与 Telegram 共用这一条路径，不为搜索增加入口状态。

### B. SDK、费用边界与无密钥行为

1. 使用官方 `tavily-python`（兼容 Python 3.11）。同步 `TavilyClient` 基于 `requests.Session`，`search()` 无默认自动重试； PalBot 也不再包一层重试。
2. 显式固定：`search_depth="basic"`、`auto_parameters=False`、`include_answer=False`、`include_raw_content=False`，并设置有界 `timeout`。客户端在运行时创建、结束时关闭，禁止无密钥的 keyless 模式。
3. 只把有限的 `title` / `url` / `content` 来源摘要交给模型，不使用也不回传 Tavily 生成的 answer；超长结果走现有 `deliver_tool_output`。
4. `max_results` 保守默认 5，允许 1–10 的严格整数（拒绝布尔和浮点）；`query` 去空白后非空，长度有上限。
5. `TAVILY_API_KEY` 只经现有 `.env` / 环境变量机制读取，不进 `config.toml`、系统提示正文、日志原文、历史或工具 schema。只改 `.env.example` 的空占位。
6. 无密钥时工具仍出现在 `TOOLS`（与 `send_user_file` 等可选能力一致），调用后返回清楚的中文未配置说明，不发起网络请求。

### C. 权限、取消与错误

1. 网络搜索会把 `query` 交给第三方。`default` 与 `manual` 都先走现有审批；`turbo` 放行。会话内可记住同一搜索词。不要绕过审批或取消。
2. 同步 SDK 调用不能立即取消：调用前后检查 `TurnControl`，依赖有界超时，不新建线程超时系统。
3. 超时、网络、API、429/额度、401/认证和未知失败返回清洗过的中文说明，不回传密钥、请求 URL 或第三方原始异常，也不编造搜索结果。出错时不换密钥、不改用其他服务。

## 要创建或修改的文件

- 创建：`src/palbot/tavily_search.py`、`tests/test_web_search.py`、`docs/research/tavily-web-search.md`、`docs/tasks/task-064.md`
- 修改：`src/palbot/tools.py`、`src/palbot/security.py`、`src/palbot/agent.py`、`src/palbot/runtime.py`、`.env.example`、`tests/test_config.py`、`pyproject.toml`、`uv.lock`、`STATE.md`

## 验收标准

1. `web_search` 出现在 `TOOLS`，参数仅为 `query` 和可选 `max_results`；schema 和系统提示不含密钥。
2. 发给 SDK 的请求固定为 basic 搜索，且 `auto_parameters=false`、`include_answer=false`、`include_raw_content=false`，`max_results` 为校验后的数量。
3. 返回给模型的结构只含来源 `title` / `url` / `content` 摘要，不含自拟答案。
4. 默认数量与 `query` / `max_results` 边界（空查询、超长、布尔、越界）有测试；非法参数不会发起搜索。
5. 无密钥或未注入回调时返回清楚的中文未配置说明，且不构造 keyless 客户端、不访问网络。
6. 超时、网络、401、429/额度、未知失败的对外文案为中文且不含密钥或第三方 URL；测试覆盖错误清洗。
7. `default` / `manual` 需要审批，取消会被尊重；`turbo` 可直接搜；已完成的搜索记录按普通工具结果落盘。
8. TUI 与 Telegram 共用 Runtime 注入的同一搜索回调，不在 TurnView 增加搜索状态。
9. 超长输出复用 `deliver_tool_output`。
10. 全部测试 mock，不发起真实 Tavily 请求。隔离 `HOME` 后 `uv run --frozen` 跑完整 pytest、ruff、`scripts/check_tasks.py`，且工作区除 `assert/` 外无额外意外改动。不提交、不 push。

## 不要做的事

- 不实现 extract / crawl / map / research 或 MCP。
- 不接入 OpenAI 托管 `web_search`，不改流装配或中断结算。
- 不引入多供应商工厂、新框架或把所有工具通道化。
- 不把密钥写入 `config.toml`，不读取或修改真实 `.env`，不整文件打印密钥。
- 不启用高级搜索、自动升级、`include_answer`、代理配置或抓取用户未要求的页面。
- 不触真实 bot 进程、会话或锁，不消耗真实搜索额度。
- 不自行 commit 或 push。

## 备注

官方同密钥还可用于 Extract / Crawl / Map / Research，计费和套餐权限不同；本卡只开通基础 Search。同步 `search` 与 Research 的异步任务不是同一模型。无密钥选择“工具可见、调用时清楚报未配置”，避免改 `agent_loop` 的工具列表逻辑。
2026-11-16：用户已确认真实 `web_search` 成功。这只覆盖基础搜索的真机成功路径；Telegram 入口、额度/网络/认证等异常路径并未全部实测。离线 mock、ruff 与任务卡检查此前已通过。未提交、未 push。
