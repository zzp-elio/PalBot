"""MIRIX 固定版本的 REST 与 PostgreSQL Core 读取合同。"""

import json
import logging
import queue
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from palbot.config import MemoryConfig
from palbot.core.turn_control import TurnControl, TurnInterrupted
from palbot.logs import (
    actor_context,
    current_turn,
    diagnostic_preview,
    event,
    model_request,
    turn_context,
)

logger = logging.getLogger(__name__)

_CORE_SQL = """
SELECT id, label, value, filter_tags->>'scope' AS scope
FROM public.block
WHERE user_id = %s AND organization_id = %s
  AND is_deleted = false
  AND filter_tags->>'scope' = ANY(%s)
ORDER BY scope, label, id
"""
_SEARCH_TYPES = frozenset(("episodic", "semantic", "resource", "knowledge_vault", "graph_fact"))
_SEARCH_TEXT_FIELDS = ("details", "content", "summary", "secret_value", "caption")
_SEARCH_TEXT_BYTES = 16 * 1024
_QUERY_CHARS = 2000
_PASSIVE_TIMEOUT_S = 30.0
_PLAN_TIMEOUT_S = 20.0
_RECALL_TIMEOUT_S = 10.0
RECALL_PLAN_TOOL = {
    "type": "function",
    "name": "plan_memory_recall",
    "description": "判断当前新输入是否需要从长期记忆召回资料。",
    "strict": True,
    "parameters": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "action": {"type": "string", "enum": ["search", "skip"]},
            "query": {"type": "string", "description": "search 时提供具体检索描述。skip 时留空。"},
        },
        "required": ["action", "query"],
    },
}
_QUERY_INSTRUCTION = (
    "本阶段只决定当前新输入是否需要历史记忆。结合完整有效上下文、Core 和任务状态，"
    "调用一次 plan_memory_recall。只有明确不需要任何历史或个性化时才选 skip，"
    "例如普通问候，或只依赖当前给定材料的任务。选 skip 时 query 必须是空字符串。"
    "涉及历史指代、用户偏好、任务续办或个性化时选 search。不确定时也选 search，"
    "补全要找的实体、关系或时间，并保留用户原意。只返回检索决策。"
)


class MemoryServiceError(RuntimeError):
    """可降级的 MIRIX 协议、连接及配置错误。"""

    def __init__(
        self, message: str, *, response_known: bool = False, http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.response_known = response_known
        self.http_status = http_status


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class MemorySearchResult:
    records: tuple[dict[str, Any], ...]
    partial: bool = False

    def render(self, max_bytes: int = _SEARCH_TEXT_BYTES) -> str:
        """优先保留完整记录，小预算下省略内容而保留合法 JSON。"""
        prefix = "部分召回未完成。\n" if self.partial else ""
        if not self.records:
            event(logger, "memory.render", rows=0, rendered=0, omitted=0)
            return prefix + "本次检索未返回记忆。"
        # 预留 JSON 边界、分隔符和截断提示，输出保持为完整记录。
        limit = max_bytes - len((prefix + "\n[部分条目省略]").encode()) - 2
        rows = []
        truncated = 0
        ids: list[dict[str, str]] = []
        for record in self.records:
            line = _json_text(record)
            shortened = False
            if len(line.encode()) + 1 > limit:
                compact = {
                    key: value[:500] + "…"
                    if key in _SEARCH_TEXT_FIELDS and isinstance(value, str) and len(value) > 500
                    else value
                    for key, value in record.items()
                }
                line = _json_text(compact)
                shortened = compact != record
            size = len(line.encode()) + 1
            if size > limit:
                continue
            truncated += int(shortened)
            rows.append(line)
            limit -= size
            if (logger.isEnabledFor(logging.DEBUG) and len(ids) < 20
                    and (ident := _result_id(record))):
                ids.append(ident)
        omitted = len(self.records) - len(rows)
        detail = "\n[部分条目省略]" if omitted else ""
        result = prefix + "[" + ",".join(rows) + "]" + detail
        event(logger, "memory.render", rows=len(self.records), rendered=len(rows),
              truncated=truncated, omitted=omitted, output_bytes=len(result.encode()))
        event(logger, "memory.render_ids", level=logging.DEBUG, ids=ids)
        return result


def _result_id(record: dict[str, Any]) -> dict[str, str] | None:
    ident, kind = record.get("id"), record.get("memory_type")
    if isinstance(ident, str) and isinstance(kind, str) and kind in _SEARCH_TYPES:
        return {"type": kind, "id": diagnostic_preview(ident, limit=96)}
    return None


class MemoryClient:
    def __init__(
        self, settings: MemoryConfig, *, redact: Callable[[str], str] = str,
    ) -> None:
        self.settings = settings
        self._redact_text = redact
        try:
            password = conninfo_to_dict(settings.core_pg_dsn).get("password")
        except psycopg.Error:
            raise MemoryServiceError("MIRIX Core DSN 无效") from None
        self._secrets = tuple(sorted(
            {value for value in (settings.api_key, settings.core_pg_dsn, password) if value},
            key=len, reverse=True,
        ))

    def _redact(self, value: Any) -> Any:
        if isinstance(value, str):
            for secret in self._secrets:
                value = value.replace(secret, "[已隐藏:凭证]")
            return self._redact_text(value)
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        if isinstance(value, dict):
            return {key: self._redact(item) for key, item in value.items()}
        return value

    def _http(self) -> httpx.Client:
        # HTTPX 默认无隐式重试，不从环境继承代理，也不跟随重定向。
        return httpx.Client(
            base_url=self.settings.base_url, headers={"X-API-Key": self.settings.api_key},
            trust_env=False, follow_redirects=False,
        )

    @staticmethod
    def _request(
        http: httpx.Client, method: str, path: str, timeout_s: float, **kwargs: Any,
    ) -> dict[str, Any]:
        try:
            response = http.request(method, path, timeout=timeout_s, **kwargs)
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            raise MemoryServiceError(
                f"MIRIX HTTP {exc.response.status_code}", response_known=True,
                http_status=exc.response.status_code,
            ) from None
        except httpx.HTTPError as exc:
            raise MemoryServiceError(f"MIRIX 请求失败（{type(exc).__name__}）") from None
        except ValueError:
            raise MemoryServiceError("MIRIX 响应无法解析", response_known=True) from None
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise MemoryServiceError("MIRIX 返回失败", response_known=True)
        return payload

    def read_core(self) -> str:
        """只读获取指定用户及 scope 的完整快照，空字符串表示正常空库。"""
        started = time.monotonic()
        settings = self.settings
        try:
            with psycopg.connect(
                settings.core_pg_dsn, row_factory=dict_row, connect_timeout=3,
                options="-c statement_timeout=3000 -c default_transaction_read_only=on",
            ) as conn:
                rows = conn.execute(_CORE_SQL, (
                    settings.user_id, settings.organization_id, list(settings.read_scopes),
                )).fetchall()
        except psycopg.Error as exc:
            raise MemoryServiceError(f"MIRIX Core 读取失败（{type(exc).__name__}）") from None
        event(logger, "memory.core_read", rows=len(rows),
              elapsed_ms=round((time.monotonic() - started) * 1000))
        return _json_text(self._redact(rows)) if rows else ""

    def add(self, messages: Sequence[dict[str, Any]], *, timeout_s: float = 300.0) -> None:
        """单次提交普通会话，有 processed 回执才正常返回。"""
        started = time.monotonic()
        with self._http() as http:
            payload = self._request(http, "POST", "/memory/add_sync", timeout_s, json={
                "user_id": self.settings.user_id,
                "meta_agent_id": self.settings.meta_agent_id,
                "messages": self._redact(list(messages)),
                "session_tag": "conversation",
            })
        if payload.get("status") != "processed":
            raise MemoryServiceError("MIRIX 未确认同步提交", response_known=True)
        warnings = payload.get("warnings")
        event(logger, "memory.add_acknowledged", messages=len(messages), status="processed",
              warning_count=len(warnings) if isinstance(warnings, list) else None,
              elapsed_ms=round((time.monotonic() - started) * 1000))

    def search(self, query: str, *, timeout_s: float = 10.0) -> MemorySearchResult:
        """合并可用的召回路径。全部失败时由调用者降级。"""
        if not isinstance(query, str) or not query.strip() or len(query) > _QUERY_CHARS:
            raise MemoryServiceError("检索描述应为 1 到 2000 字的非空字符串")
        started = time.monotonic()
        outgoing_query = self._redact(query.strip())
        event(logger, "memory.search_start", query_chars=len(query),
              budget_ms=round(timeout_s * 1000))
        if logger.isEnabledFor(logging.DEBUG):
            event(logger, "memory.search_query", level=logging.DEBUG,
                  query=diagnostic_preview(outgoing_query))
        methods = ("embedding", "bm25") if self.settings.bm25_enabled else ("embedding",)
        records: list[dict[str, Any]] = []
        identifiers: dict[tuple[str, str], dict[str, Any]] = {}
        failures: list[str] = []
        partial = False
        with self._http() as http:
            for method in methods:
                remaining = timeout_s - (time.monotonic() - started)
                if remaining <= 0:
                    failures.append("MIRIX 检索超时")
                    event(logger, "memory.search_route", method=method, outcome="budget_skipped")
                    continue
                route_start = time.monotonic()
                try:
                    payload = self._request(
                        http, "GET", "/memory/search", remaining, params={
                            "user_id": self.settings.user_id,
                            "query": outgoing_query,
                            "memory_type": "all",
                            "search_method": method,
                            "limit": self.settings.search_limit,
                        },
                    )
                    rows = payload.get("results")
                    if not isinstance(rows, list):
                        raise MemoryServiceError("MIRIX 检索响应缺少结果数组")
                except MemoryServiceError as exc:
                    failures.append(str(exc))
                    event(logger, "memory.search_route_failed", level=logging.WARNING,
                          method=method, reason=str(exc),
                          elapsed_ms=round((time.monotonic() - route_start) * 1000))
                    continue
                event(logger, "memory.search_route", method=method,
                      outcome="partial" if payload.get("warnings") else "ok", rows=len(rows),
                      elapsed_ms=round((time.monotonic() - route_start) * 1000))
                partial |= bool(payload.get("warnings"))
                for row in rows:
                    if isinstance(row, dict) and isinstance(row.get("memory_type"), str):
                        _merge_record(records, identifiers, row)
        if len(failures) == len(methods):
            event(logger, "memory.search", outcome="failed", level=logging.WARNING,
                  elapsed_ms=round((time.monotonic() - started) * 1000))
            raise MemoryServiceError(failures[0])
        safe_records = tuple(self._redact(records))
        event(logger, "memory.search", rows=len(records), partial=partial or bool(failures),
              outcome="partial" if partial or failures else ("ok" if records else "empty"),
              by_type=dict(Counter(row["memory_type"] for row in records)),
              elapsed_ms=round((time.monotonic() - started) * 1000))
        if logger.isEnabledFor(logging.DEBUG):
            event(logger, "memory.search_ids", level=logging.DEBUG,
                  ids=[ident for row in safe_records[:20] if (ident := _result_id(row))])
        return MemorySearchResult(safe_records, partial or bool(failures))


def _merge_record(
    records: list[dict[str, Any]], identifiers: dict[tuple[str, str], dict[str, Any]],
    row: dict[str, Any],
) -> None:
    kind, identity = row["memory_type"], row.get("id")
    if kind not in _SEARCH_TYPES:
        return
    if not isinstance(identity, str) or not identity:
        records.append(row)
        return
    key = (kind, identity)
    if key not in identifiers:
        identifiers[key] = dict(row)
        records.append(identifiers[key])
        return
    current = identifiers[key]
    for field, value in row.items():
        if not current.get(field):
            current[field] = value
        elif field == "citation_memory_ids" and isinstance(value, list):
            refs = current[field]
            if isinstance(refs, list):
                current[field] = refs + [ref for ref in value if ref not in refs]


class PassiveRecall:
    """一批 Inbox 消息的请求内召回。结果由秘书线程安装。"""

    def __init__(self, memory: MemoryClient) -> None:
        self.memory = memory
        self.pending = False
        self._anchor = 0
        self._item: dict[str, str] | None = None
        self._thread: threading.Thread | None = None
        self._recall_id: str | None = None
        self._injection_logged = False

    def accepted(self, anchor: int) -> None:
        """实际认领成功才清除旧召回，连续认领固定在最后一个批末。"""
        self.pending = True
        self._anchor = anchor
        self._item = None
        self._recall_id = None
        self._injection_logged = False

    def projection(self) -> tuple[int, dict[str, str]] | None:
        return (self._anchor, self._item) if self._item is not None else None

    def submitted(self, inputs: list[dict]) -> None:
        """只在已发起的普通请求确实带上这次投影时报告。"""
        if self._item is not None and not self._injection_logged and self._item in inputs:
            self._injection_logged = True
            event(logger, "memory.recall_consumed",
                  recall_id=self._recall_id, recall_mode="passive")

    def prepare(
        self, client: Any, model: str, inputs: list[dict], instructions: str,
        cache_key: str, control: TurnControl | None,
    ) -> dict[str, str] | None:
        recall_id = uuid4().hex[:12]
        self._recall_id = recall_id
        with actor_context(recall_id=recall_id, recall_mode="passive"):
            return self._prepare(client, model, inputs, instructions, cache_key, control,
                                 recall_id)

    def _prepare(
        self, client: Any, model: str, inputs: list[dict], instructions: str,
        cache_key: str, control: TurnControl | None, recall_id: str,
    ) -> dict[str, str] | None:
        self.pending = False
        if control is not None:
            control.raise_if_cancelled()
        if self._thread is not None and self._thread.is_alive():
            event(logger, "memory.passive_unavailable", reason="previous_request_inflight")
            return None

        started = time.monotonic()
        event(logger, "memory.passive_start")
        result: queue.Queue[MemorySearchResult | str | None] = queue.Queue(maxsize=1)
        consumer_done = threading.Event()
        turn_id = current_turn()

        def retrieve() -> None:
            with turn_context(turn_id), actor_context(recall_id=recall_id, recall_mode="passive"):
                self._retrieve(client, model, inputs, instructions, cache_key, started,
                               result, control)
                if consumer_done.is_set():
                    event(logger, "memory.passive_late", outcome="discarded")

        self._thread = threading.Thread(
            target=retrieve,
            name="palbot-memory-recall", daemon=True,
        )
        self._thread.start()
        outcome = "deadline"
        try:
            while (remaining := _PASSIVE_TIMEOUT_S - (time.monotonic() - started)) > 0:
                if control is not None:
                    control.raise_if_cancelled()
                try:
                    answer = result.get(timeout=min(remaining, 0.05))
                except queue.Empty:
                    continue
                self._thread = None
                if control is not None:
                    control.raise_if_cancelled()
                if time.monotonic() - started >= _PASSIVE_TIMEOUT_S:
                    break
                if answer is None:
                    outcome = "skipped"
                elif isinstance(answer, str):
                    outcome = answer
                else:
                    outcome = "ready" if answer.records else "empty"
                    if answer.partial:
                        outcome = "partial"
                    if answer.records:
                        # 临时提示只进入模型请求。
                        self._item = {
                            "role": "user",
                            "content": "[本批自动召回的长期记忆，仅供历史参考]\n" + answer.render(),
                        }
                return self._item
            if control is not None:
                control.raise_if_cancelled()
            return None
        except TurnInterrupted:
            outcome = "cancelled"
            raise
        finally:
            if outcome in ("cancelled", "deadline"):
                consumer_done.set()
            event(logger, "memory.passive_wait", outcome=outcome,
                  elapsed_ms=round((time.monotonic() - started) * 1000))

    def _retrieve(
        self, client: Any, model: str, inputs: list[dict], instructions: str,
        cache_key: str, started: float, result: queue.Queue[MemorySearchResult | str | None],
        control: TurnControl | None,
    ) -> None:
        try:
            planner = client.with_options(timeout=_PLAN_TIMEOUT_S, max_retries=0)
            with model_request(logger, "recall_plan", model, len(inputs)) as measurement:
                response = planner.responses.create(
                    model=model, instructions=instructions + "\n\n" + _QUERY_INSTRUCTION,
                    input=inputs, tools=[RECALL_PLAN_TOOL],
                    tool_choice={"type": "function", "name": RECALL_PLAN_TOOL["name"]},
                    store=False, stream=False, max_output_tokens=1024, prompt_cache_key=cache_key,
                )
                measurement.terminal_response(response)
            elapsed = time.monotonic() - started
            remaining = min(_RECALL_TIMEOUT_S, _PASSIVE_TIMEOUT_S - elapsed)
            if remaining <= 0 or elapsed > _PLAN_TIMEOUT_S:
                result.put("planner_deadline")
                return
            if control is not None and control.cancelled:
                result.put("cancelled")
                return
            if getattr(response, "status", None) not in (None, "completed"):
                result.put("planner_incomplete")
                return
            calls = [item for item in response.output if item.type == "function_call"]
            if len(calls) != 1 or calls[0].name != RECALL_PLAN_TOOL["name"]:
                result.put("invalid_tool_call")
                return
            try:
                params = json.loads(calls[0].arguments)
            except (TypeError, ValueError):
                result.put("invalid_tool_arguments")
                return
            if not isinstance(params, dict) or params.keys() != {"action", "query"}:
                result.put("invalid_tool_arguments")
                return
            action, query = params["action"], params["query"]
            if action == "skip" and query == "":
                result.put(None)
            elif (action == "search" and isinstance(query, str)
                  and 0 < len(query) <= _QUERY_CHARS and query.strip()):
                result.put(self.memory.search(query, timeout_s=remaining))
            else:
                result.put("invalid_tool_arguments")
        except Exception as exc:
            # 后台迟到时也不改请求状态。错误只记类型，避免记录模型材料。
            result.put(f"recall_error:{type(exc).__name__}")
