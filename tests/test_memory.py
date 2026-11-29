import json
import logging
from dataclasses import replace
from types import SimpleNamespace

import httpx
import psycopg
import pytest

import palbot.memory.client as memory_module
from palbot.config import MemoryConfig
from palbot.core.agent import run_tool
from palbot.logs import turn_context
from palbot.memory.client import MemoryClient, MemorySearchResult, MemoryServiceError, PassiveRecall


@pytest.fixture
def settings():
    return MemoryConfig(
        base_url="http://127.0.0.1:8531", user_id="audit-owner", organization_id="audit-org",
        read_scopes=("audit-scope",), namespace="audit-db", meta_agent_id="audit-meta",
        api_key="synthetic-memory-token",
        core_pg_dsn="postgresql://reader:synthetic-password@127.0.0.1/audit",
    )


@pytest.fixture
def mock_http(monkeypatch):
    original = httpx.Client

    def mock(handler):
        def client(**kwargs):
            assert kwargs["trust_env"] is False
            return original(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(memory_module.httpx, "Client", client)

    return mock


def test_search_merges_paths_and_preserves_citations(settings, mock_http):
    methods = []
    fact = {"memory_type": "graph_fact", "id": "a", "citation_memory_ids": ["real-source"]}

    def handle(request):
        assert request.headers["X-API-Key"] == settings.api_key
        assert request.url.path == "/memory/search"
        params = request.url.params
        assert params["user_id"] == "audit-owner"
        assert params["query"] == "trail pass"
        assert params["memory_type"] == "all"
        methods.append(params["search_method"])
        results = [
            {"memory_type": "semantic", "id": "a", "summary": "first", "details": ""},
            fact, {"memory_type": "core", "id": "c"}, {"memory_type": "procedural", "id": "s"},
        ] if methods[-1] == "embedding" else [
            {"memory_type": "semantic", "id": "a", "summary": "second", "details": "retained"},
            {**fact, "citation_memory_ids": ["other-source"]},
            {"memory_type": "knowledge_vault", "id": "v", "secret_value": "permitted reference"},
        ]
        return httpx.Response(200, json={"success": True, "results": results})

    mock_http(handle)
    result = MemoryClient(settings).search("trail pass")
    assert methods == ["embedding", "bm25"]
    assert not result.partial
    assert [row["memory_type"] for row in result.records] == [
        "semantic", "graph_fact", "knowledge_vault",
    ]
    assert result.records[0]["summary"] == "first"
    assert result.records[0]["details"] == "retained"
    assert result.records[1]["citation_memory_ids"] == ["real-source", "other-source"]


def test_search_distinguishes_failed_routes_from_empty(settings, mock_http):
    def handle(request):
        if request.url.params["search_method"] == "embedding":
            return httpx.Response(503)
        return httpx.Response(200, json={"success": True, "results": []})

    mock_http(handle)
    client = MemoryClient(settings)
    assert client.search("synthetic") == MemorySearchResult((), partial=True)
    with pytest.raises(MemoryServiceError, match="503"):
        MemoryClient(replace(settings, bm25_enabled=False)).search("synthetic")
    mock_http(lambda request: httpx.Response(200, json={"success": True, "results": []}))
    assert client.search("synthetic") == MemorySearchResult(())


@pytest.mark.parametrize("level", [logging.INFO, logging.DEBUG])
def test_active_and_passive_query_privacy_and_correlation(settings, mock_http, caplog, level):
    caplog.set_level(level)
    records = [{"memory_type": "graph_fact", "id": f"fact-{i}", "details": "私有结果正文"}
               for i in range(25)]
    mock_http(lambda request: httpx.Response(200, json={"success": True, "results": records}))
    query = (f"query-fixture {settings.api_key} https://unit.invalid/?sig=prv-url-value "
             + "长" * 501 + "截断后的内容")
    arguments = json.dumps({"query": query})
    client = MemoryClient(settings)
    tool_call = SimpleNamespace(name="search_memory", arguments=arguments, call_id="active-1")
    output = [SimpleNamespace(
        type="function_call", name="plan_memory_recall",
        arguments=json.dumps({"action": "search", "query": query}),
    )]
    planner = SimpleNamespace(with_options=lambda **_: SimpleNamespace(
        responses=SimpleNamespace(create=lambda **_: SimpleNamespace(output=output)),
    ))
    with turn_context("test-turn"):
        assert run_tool(tool_call, jobs=None, memory=client)
        recall = PassiveRecall(client)
        recall.accepted(1)
        item = recall.prepare(planner, "fake", [], "", "fake", None)
        recall.submitted([item])

    events = [(record.msg, record.palbot_fields) for record in caplog.records
              if hasattr(record, "palbot_fields")]
    queries = [fields for name, fields in events if name == "memory.search_query"]
    ids = [fields for name, fields in events if name == "memory.search_ids"]
    consumed = [fields for name, fields in events if name == "memory.recall_consumed"]
    assert {fields["recall_mode"] for fields in consumed} == {"active", "passive"}
    if level == logging.INFO:
        assert not queries and not ids
    else:
        assert {fields["recall_mode"] for fields in queries} == {"active", "passive"}
        assert {fields["recall_id"] for fields in queries} == {
            fields["recall_id"] for fields in consumed
        }
        assert all("query-fixture" in fields["query"] and "已截断" in fields["query"]
                   for fields in queries)
        assert len(ids) == 2 and all(len(fields["ids"]) == 20 for fields in ids)
    assert not any(text in str(events) for text in (
        settings.api_key, "prv-url-value", "私有结果正文", "截断后的内容",
    ))


@pytest.mark.parametrize("failure", [None, "stored", "timeout"])
def test_add_sends_one_request_without_batch_timestamp(settings, mock_http, failure):
    calls = []

    def handle(request):
        calls.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("synthetic", request=request)
        return httpx.Response(200, json={"success": True, "status": failure or "processed"})

    mock_http(handle)
    client = MemoryClient(settings)
    messages = [{"role": "user", "content": f"message with {settings.api_key}"}]
    if failure:
        with pytest.raises(MemoryServiceError):
            client.add(messages)
    else:
        client.add(messages)
    assert len(calls) == 1
    assert calls[0].method == "POST" and calls[0].url.path == "/memory/add_sync"
    assert json.loads(calls[0].content) == {
        "user_id": "audit-owner", "meta_agent_id": "audit-meta",
        "messages": [{"role": "user", "content": "message with [已隐藏:凭证]"}],
        "session_tag": "conversation",
    }


def test_read_core_queries_all_and_only_permitted_rows(settings, monkeypatch):
    def row(i):
        return {
            "id": str(i), "label": f"block-{i:03d}", "value": f"Value {i}", "scope": "audit-scope",
            "user_id": "audit-owner", "organization_id": "audit-org", "is_deleted": False,
        }

    rows = [row(i) for i in range(57)] + [
        {**row(60), "user_id": "different"}, {**row(61), "organization_id": "different"},
        {**row(62), "scope": "different"}, {**row(63), "is_deleted": True},
    ]

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, sql, params):
            assert "LIMIT" not in sql.upper()
            assert "user_id = %s AND organization_id = %s" in sql
            assert "is_deleted = false" in sql
            assert "filter_tags->>'scope' = ANY(%s)" in sql
            assert "ORDER BY scope, label, id" in sql
            user, org, scopes = params
            found = [
                {key: row[key] for key in ("scope", "label", "id", "value")}
                for row in rows
                if row["user_id"] == user and row["organization_id"] == org
                and row["scope"] in scopes and not row["is_deleted"]
            ]
            return SimpleNamespace(fetchall=lambda: found)

    def connect(dsn, **kwargs):
        assert dsn == settings.core_pg_dsn
        assert kwargs["connect_timeout"] == 3
        assert "default_transaction_read_only=on" in kwargs["options"]
        return Connection()

    monkeypatch.setattr(memory_module.psycopg, "connect", connect)
    result = json.loads(MemoryClient(settings).read_core())
    assert [row["id"] for row in result] == [str(i) for i in range(57)]
    rows.clear()
    assert MemoryClient(settings).read_core() == ""

    def unavailable(*args, **kwargs):
        raise psycopg.OperationalError(settings.core_pg_dsn)

    monkeypatch.setattr(memory_module.psycopg, "connect", unavailable)
    with pytest.raises(MemoryServiceError, match="OperationalError") as exc:
        MemoryClient(settings).read_core()
    assert settings.core_pg_dsn not in str(exc.value)


def test_render_obeys_byte_budget_and_keeps_citations():
    huge = {
        "memory_type": "graph_fact", "id": "id", "details": "中" * 9000,
        "citation_memory_ids": ["source"], "timestamp": "2026-11-28",
    }
    text = MemorySearchResult((huge,)).render()
    assert len(text.encode()) <= 16 * 1024
    assert json.loads(text)[0]["citation_memory_ids"] == ["source"]
    assert json.loads(text)[0]["details"].endswith("…")
