import queue
import threading
import time
from types import SimpleNamespace

import pytest

from palbot import agent, memory
from palbot.compaction import projected_input
from palbot.memory import MemorySearchResult, MemoryServiceError, PassiveRecall
from palbot.runtime import Runtime, TurnView
from palbot.session import CompactionCheckpoint, SessionMetadata
from palbot.task_messages import AgentInbox, record_cron_due
from palbot.task_store import V1TaskStore
from palbot.tools import SEARCH_MEMORY_TOOL
from palbot.turn_control import TurnControl, TurnInterrupted
from tests.test_agent import FakeClient
from tests.test_v1_runtime import answer, job_result, running, tool_round


class Planner(FakeClient):
    def __init__(self, normal=()):
        super().__init__(list(normal))
        self.plans = []
        self.responses = self

    def with_options(self, **kwargs):
        assert kwargs["max_retries"] == 0
        return SimpleNamespace(responses=SimpleNamespace(create=self._plan))

    def _plan(self, **kwargs):
        self.plans.append(kwargs)
        number = len(self.plans)
        return SimpleNamespace(output=[
            SimpleNamespace(type="function_call", name="search_memory",
                            arguments=f'{{"query":"batch-{number}"}}'),
        ])


@pytest.fixture
def inbox(tmp_path):
    store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    try:
        yield AgentInbox(store)
    finally:
        store.close()


def search_result(query, **kwargs):
    return MemorySearchResult(({"memory_type": "semantic", "summary": f"retrieved {query}"},))


def test_passive_anchor_is_stable_across_tools_and_replaced_on_interjection(
    inbox, tmp_path, monkeypatch,
):
    memory_client = SimpleNamespace(search=search_result, read_core=lambda: "测试 Core")
    recall = PassiveRecall(memory_client)
    model = Planner([tool_round("one"), tool_round("two"), answer("完成本回合")])
    monkeypatch.setattr(agent, "run_tool", lambda *_args, **_kwargs: "普通工具输出")
    count = 0

    def tool_started(*args):
        nonlocal count
        count += 1
        if count == 2:
            inbox.enqueue_user("mid-turn", "真正的插话")

    path = tmp_path / "secretary.jsonl"
    reply = queue.Queue()
    view = TurnView(reply=reply.put, tool_call=tool_started)
    with running(inbox, path, model, view, memory=memory_client, passive_recall=recall):
        inbox.enqueue_user("first", "最初的问题")
        assert reply.get(timeout=4) == "完成本回合"

    assert len(model.plans) == 2 and len(model.calls) == 3
    for plan in model.plans:
        assert plan["tools"] == [SEARCH_MEMORY_TOOL]
        assert plan["tool_choice"] == {"type": "function", "name": "search_memory"}
        assert not plan["store"] and not plan["stream"]
    first, second, third = [req["input"] for req in model.calls]
    assert "测试 Core" in first[0]["content"]
    assert "最初的问题" in first[1]["content"]
    assert "retrieved batch-1" in first[2]["content"]
    assert first[:3] == second[:3]
    assert second[3]["call_id"] == second[4]["call_id"] == "one"
    assert third[-3]["call_id"] == "two" and third[-3]["type"] == "function_call_output"
    assert "真正的插话" in third[-2]["content"]
    assert "retrieved batch-2" in third[-1]["content"]
    assert "batch-1" not in str(third)
    assert "retrieved" not in path.read_text()
    assert "search_memory" not in path.read_text()


def test_passive_reclaim_uses_real_claim_even_when_no_raw_row_is_added(inbox, tmp_path):
    path = tmp_path / "secretary.jsonl"
    inbox.enqueue_user("pre-restart", "答复前已落盘的消息")
    [pending] = inbox.pending()
    inbox.write_history(path, pending)
    original_size = path.stat().st_size
    model = Planner([answer("重新开始")])
    fake = SimpleNamespace(read_core=lambda: "", search=search_result)
    reply = queue.Queue()
    with running(
        inbox, path, model, TurnView(reply=reply.put),
        memory=fake, passive_recall=PassiveRecall(fake),
    ):
        assert reply.get(timeout=3) == "重新开始"
    assert path.stat().st_size > original_size
    assert path.read_text().count("答复前已落盘的消息") == 1
    assert len(model.plans) == 1


def test_filtered_pending_is_only_a_compression_signal(inbox, tmp_path):
    path = tmp_path / "secretary.jsonl"
    local, telegram = TurnView(), TurnView()
    fake = SimpleNamespace(read_core=lambda: "", search=search_result)
    recall = PassiveRecall(fake)
    runtime = Runtime(
        Planner(), "fake", path, [], agent_inbox=inbox, memory=fake, passive_recall=recall,
    )
    runtime.register_view("telegram", telegram)
    try:
        inbox.enqueue_user("tg:synthetic-other-view", "另一个入口的来信")
        assert runtime._inject_v1(local)
        assert not recall.pending
        assert not path.exists()
        assert runtime._inject_v1(telegram)
        assert recall.pending and path.exists()
    finally:
        runtime.close()


def test_cron_and_job_digest_are_accepted_as_separate_batches(inbox, tmp_path):
    with inbox.store._write() as db:
        record_cron_due(db, "synthetic-cron", "2026-11-28T12:30:00+08:00", "隔离定时任务")
    model = Planner([answer("回顾定时"), answer("回顾后台")])
    fake = SimpleNamespace(read_core=lambda: "", search=search_result)
    reply = queue.Queue()
    with running(
        inbox, tmp_path / "secretary.jsonl", model, TurnView(reply=reply.put),
        memory=fake, passive_recall=PassiveRecall(fake),
    ) as runtime:
        assert reply.get(timeout=3) == "回顾定时"
        job_result(inbox, tmp_path, "synthetic-job")
        runtime.wake_inbox()
        assert reply.get(timeout=3) == "回顾后台"
    assert len(model.plans) == 2
    assert "隔离定时任务" in str(model.plans[0]["input"])
    assert "synthetic-job" not in str(model.plans[0]["input"])
    assert "synthetic-job" in str(model.plans[1]["input"])


def test_projection_drops_removed_anchor_and_filters_stale_globally():
    raw = [
        {"role": "user", "content": "压缩前"},
        {"type": "reasoning", "encrypted_content": "旧密文"},
        {"role": "user", "content": "新一批"},
        {"type": "reasoning_stale"},
    ]
    meta = SessionMetadata(boundaries={"old": 1}, checkpoint=CompactionCheckpoint("old", "摘要"))
    transient = {"role": "user", "content": "临时召回"}
    projected = projected_input(raw, meta, transient=(3, transient))
    assert projected == [
        {"role": "user", "content": "[历史摘要，仅供回顾]\n摘要"}, raw[2], transient,
    ]
    removed = projected_input(raw, meta, transient=(1, transient))
    assert transient not in removed and "旧密文" not in str(removed)


def prepare(recall, planner, control=None):
    return recall.prepare(planner, "fake", [], "测试提示", SEARCH_MEMORY_TOOL, "test", control)


def test_deadline_drops_late_result_and_next_batch_never_reuses_it(monkeypatch):
    monkeypatch.setattr(memory, "_PASSIVE_TIMEOUT_S", 0.07)
    entered, release = threading.Event(), threading.Event()

    def slow(query, **kwargs):
        entered.set()
        assert release.wait(2)
        return search_result(query)

    recall = PassiveRecall(SimpleNamespace(search=slow))
    planner = Planner()
    recall.accepted(1)
    started = time.monotonic()
    try:
        assert prepare(recall, planner) is None
        assert time.monotonic() - started < 0.7
        assert entered.is_set() and recall.projection() is None
        blocked = recall._thread
        recall.accepted(2)
        assert prepare(recall, planner) is None
        assert len(planner.plans) == 1
        release.set()
        blocked.join(timeout=1)
        assert recall.projection() is None
        recall.accepted(3)
        assert "retrieved batch-2" in prepare(recall, planner)["content"]
    finally:
        release.set()


def test_passive_failure_and_cancel_leave_no_memory_injected():
    planner = Planner()

    def broken(query, **kwargs):
        raise MemoryServiceError("合成失败")

    recall = PassiveRecall(SimpleNamespace(search=broken))
    recall.accepted(1)
    assert prepare(recall, planner) is None and recall.projection() is None

    control = TurnControl()

    def cancel(query, **kwargs):
        control.cancel()
        return search_result(query)

    recall = PassiveRecall(SimpleNamespace(search=cancel))
    recall.accepted(1)
    with pytest.raises(TurnInterrupted):
        prepare(recall, planner, control)
    assert recall.projection() is None
