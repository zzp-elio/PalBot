"""Tavily 搜索与网页提取的供应商实现；供 Runtime 注入，不出现在工具 schema 里。"""

from __future__ import annotations

import os
from typing import Any

import requests
from tavily import TavilyClient
from tavily.errors import (
    BadRequestError,
    ForbiddenError,
    InvalidAPIKeyError,
    MissingAPIKeyError,
    UsageLimitExceededError,
)
from tavily.errors import TimeoutError as TavilyTimeoutError

SEARCH_TIMEOUT_SECONDS = 30.0
# 已安装 tavily-python 0.8.5 的 extract() 默认 timeout=30，并同时用于 HTTP 超时。
# 官方文档另写：未指定时 basic 为 10 秒、允许 1–60 秒。这里显式传入 SDK 默认值。
EXTRACT_TIMEOUT_SECONDS = 30.0


class TavilyError(Exception):
    """已经清洗过、可以直接返回给模型的 Tavily 调用失败说明。"""

    def __init__(self, message: str, error_code: str = "unknown") -> None:
        super().__init__(message)
        self.error_code = error_code


SearchError = TavilyError


def tavily_api_key(source: dict[str, str] | None = None) -> str:
    """读取环境中的 Tavily 密钥；缺省或空白视为未配置。"""
    env = os.environ if source is None else source
    return (env.get("TAVILY_API_KEY") or "").strip()


def make_tavily_search(api_key: str | None = None) -> TavilySearch | None:
    """有非空密钥时才构造客户端，避免 SDK 的无密钥 keyless 模式。"""
    key = tavily_api_key() if api_key is None else api_key.strip()
    if not key:
        return None
    return TavilySearch(TavilyClient(api_key=key))


class TavilySearch:
    """对同步 TavilyClient 的窄封装，提供基础搜索和单页提取。"""

    def __init__(self, client: TavilyClient) -> None:
        self._client = client

    def close(self) -> None:
        close = getattr(self._client, "close", None)
        if callable(close):
            close()

    def __call__(self, query: str, max_results: int) -> list[dict[str, str]]:
        return self.search(query, max_results)

    def search(self, query: str, max_results: int) -> list[dict[str, str]]:
        try:
            response = self._client.search(
                query=query,
                search_depth="basic",
                auto_parameters=False,
                include_answer=False,
                include_raw_content=False,
                max_results=max_results,
                timeout=SEARCH_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            raise _map_tavily_error(exc, action="搜索") from None
        return _source_snippets(response)

    def fetch(self, url: str) -> dict[str, str]:
        try:
            response = self._client.extract(
                urls=url,
                extract_depth="basic",
                format="markdown",
                include_images=False,
                include_favicon=False,
                include_usage=False,
                timeout=EXTRACT_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            raise _map_tavily_error(exc, action="读取") from None
        return _extracted_page(response)


def _map_tavily_error(exc: BaseException, *, action: str) -> TavilyError:
    if isinstance(exc, TavilyError):
        return exc
    prefix = "读取失败" if action == "读取" else "搜索失败"
    if isinstance(exc, InvalidAPIKeyError):
        return TavilyError(f"{prefix}：搜索服务认证无效，请检查 TAVILY_API_KEY。", "auth")
    if isinstance(exc, UsageLimitExceededError):
        return TavilyError(f"{prefix}：搜索额度或速率已用尽，请稍后再试。", "quota")
    if isinstance(exc, ForbiddenError):
        target = "这次读取" if action == "读取" else "这次搜索"
        return TavilyError(f"{prefix}：当前密钥或套餐无权完成{target}。", "forbidden")
    if isinstance(exc, (TavilyTimeoutError, requests.exceptions.Timeout)):
        return TavilyError(f"{prefix}：搜索服务超时，请稍后重试。", "timeout")
    if isinstance(exc, BadRequestError):
        kind = "读取请求" if action == "读取" else "搜索请求"
        return TavilyError(f"{prefix}：{kind}不被服务接受。", "bad_request")
    if isinstance(exc, MissingAPIKeyError):
        if action == "读取":
            return TavilyError(
                "未配置：尚未设置 TAVILY_API_KEY，无法读取网页正文。", "unconfigured",
            )
        return TavilyError("未配置：尚未设置 TAVILY_API_KEY，无法使用网络搜索。", "unconfigured")
    if isinstance(exc, requests.exceptions.RequestException):
        return TavilyError(f"{prefix}：无法连接搜索服务。", "unreachable")
    return TavilyError(f"{prefix}：第三方搜索服务出现未知错误。", "unknown")


def _source_snippets(response: Any) -> list[dict[str, str]]:
    if not isinstance(response, dict):
        return []
    results = response.get("results")
    if not isinstance(results, list):
        return []
    snippets: list[dict[str, str]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not url.strip():
            continue
        title = item.get("title")
        content = item.get("content")
        snippets.append({
            "title": title.strip() if isinstance(title, str) else "",
            "url": url.strip(),
            "content": content.strip() if isinstance(content, str) else "",
        })
    return snippets


def _extracted_page(response: Any) -> dict[str, str]:
    if not isinstance(response, dict):
        raise TavilyError("读取失败：提取结果格式无效。", "invalid_result")
    results = response.get("results")
    if isinstance(results, list):
        for item in results:
            if not isinstance(item, dict):
                continue
            content = item.get("raw_content")
            if isinstance(content, str) and content.strip():
                url = item.get("url")
                return {
                    "url": url.strip() if isinstance(url, str) and url.strip() else "",
                    "content": content.strip(),
                }
            if isinstance(content, str):
                raise TavilyError("读取失败：网页没有返回可用正文。", "empty")
    failed = response.get("failed_results")
    if isinstance(failed, list) and failed:
        raise TavilyError("读取失败：未能提取该网页正文。", "extract_failed")
    raise TavilyError("读取失败：网页没有返回可用正文。", "empty")
