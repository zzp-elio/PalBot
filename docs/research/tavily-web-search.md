# Tavily 官方 SDK 与功能边界（2026-11-16）

供 [task-064](../tasks/task-064.md) 使用。只根据当时打开的官方文档和 SDK 源码整理；未做真实付费调用。同一 API Key 是 Tavily 的通用鉴权方式，但不保证每个订阅都能使用全部产品。

## 产品能力

| 能力 | 官方存在 | Python SDK（tavily-python 0.8.5） | 计费（官方积分文档） | 同步差异 |
| --- | --- | --- | --- | --- |
| Search | 是，[Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search)、[SDK `search`](https://docs.tavily.com/sdk/python/reference) | `TavilyClient.search()` | basic 1 积分/次；advanced 2 积分/次。[积分说明](https://docs.tavily.com/documentation/api-credits) | 单次 HTTP 请求/响应 |
| Extract | 是，SDK `extract` | `TavilyClient.extract()` | basic：每 5 个成功 URL 1 积分；advanced：每 5 个成功 URL 2 积分 | 单次请求/响应 |
| Crawl | 是，SDK `crawl` | `TavilyClient.crawl()` | Map 费用 + Extract 费用 | 单次请求，耗时更长（默认超时可达 150 秒） |
| Map | 是，SDK `map` | `TavilyClient.map()` | 每 10 个成功页面 1 积分；带 `instructions` 时每 10 页 2 积分 | 单次请求/响应 |
| Research | 是，[Create Research Task](https://docs.tavily.com/documentation/api-reference/endpoint/research) | `TavilyClient.research()` / `get_research()` | 动态计费：mini 4–110 积分，pro 15–250 积分 | 先排队（`201` + `request_id`）再查询，或 `stream=true` 推送；不是普通同步搜索 |

来源还包括：[Python 快速开始](https://docs.tavily.com/sdk/python/quick-start)（明确支持 Search / Extract / Crawl / Map，并写 SDK 覆盖 REST 能力）、[产品总览](https://docs.tavily.com/documentation/about)。

## 积分重置与免费档

- Researcher 免费档：每月 1,000 积分，无需信用卡。[定价页](https://www.tavily.com/pricing)、[积分说明](https://docs.tavily.com/documentation/api-credits)、[帮助中心：Billing](https://help.tavily.com/articles/8298987937-billing-credits-usage-limits)。
- 未开通按量付费时，用尽即停止，不会自动扣款。帮助中心同上。
- 月度积分在每月 1 日重置，与账单日无关。[定价页 FAQ](https://www.tavily.com/pricing)、[帮助中心：Credits Reset](https://help.tavily.com/articles/6846808029-understanding-api-credits-reset)、[FAQ](https://docs.tavily.com/faq/faq)。

## SDK 技术事实（0.8.5）

- PyPI / `setup.py`：`python_requires='>=3.8'`，依赖 `requests`、`tiktoken>=0.5.1`、`httpx`。同步客户端用 `requests.Session`；`search()` 对 `session.post(..., timeout=...)` 只调用一次，源码中无自动重试循环。
- `search` 默认 `timeout=60`，并限制最大 120 秒。`auto_parameters` 若为真，可能把 `search_depth` 升为 advanced（2 积分）；要控费必须显式 `search_depth="basic"` 且 `auto_parameters=False`。[SDK 参考](https://docs.tavily.com/sdk/python/reference)。
- `include_answer`、`include_raw_content` 默认 false。`max_results` 官方范围 0–20，文档默认 10。
- 不传 `api_key` 且无外部 session 时会进入 keyless 模式（仅有限的公开 Search/Extract）。PalBot 不得使用该模式。
- 客户端提供 `close()` / 上下文管理器，适合运行时创建、退出时关闭。
- 主要异常：`TimeoutError`、`InvalidAPIKeyError`（401）、`UsageLimitExceededError`（429）、`ForbiddenError`（403/432/433）、`BadRequestError`（400）。`requests` 超时与连接错误需单独映射。

源码：<https://github.com/tavily-ai/tavily-python/blob/master/tavily/tavily.py>（与 0.8.5 的 `setup.py` 版本号一致，阅读日为 2026-11-16）。

## PalBot 接入取舍

- 第一版只封装基础 `web_search`。Extract / Crawl / Map / Research 即使 SDK 已支持，也不在本卡实现。
- 无密钥：工具保持可见，调用时返回中文未配置说明（对齐 `send_user_file` 等可选能力），不构造 keyless 客户端。

## Extract 接入核对（2026-11-16，task-065）

对照已安装的 `tavily-python==0.8.5` 与官方文档，供 `web_fetch` 使用：

- [SDK `extract`](https://docs.tavily.com/sdk/python/reference)：`urls` 可为单个字符串或最多 20 个 URL 的列表；`extract_depth` 默认 `"basic"`；`format` 默认 `"markdown"`，官方说明 `"text"` 可能增加延迟；`include_images` 默认 false；`query` / `chunks_per_source` 用于按意图重排，本卡不启用。
- 超时：文档写明取值 1.0–60.0 秒；未指定时 basic 为 10 秒、advanced 为 30 秒。安装包中 `TavilyClient.extract` / `_extract` 的 Python 默认参数却是 `timeout=30`，并同时作为 `requests` HTTP 超时和请求体字段。PalBot 显式传入 30 秒以匹配该 SDK 默认值，不把它宣传成整次回合的硬上限。
- 计费：[积分说明](https://docs.tavily.com/documentation/api-credits) — basic 提取每 5 次成功计 1 积分，advanced 每 5 次成功计 2 积分；失败不计费。
- 成功项在 `results[].raw_content`；失败项在 `failed_results[]`（含 `url` 和 `error`）。空正文或只有失败项不得当作成功。
