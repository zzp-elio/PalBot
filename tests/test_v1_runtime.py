import queue
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage
from PIL import Image

from palbot import runtime
from palbot.context.session import append_items, load_history
from palbot.core import agent
from palbot.memory.client import MemorySearchResult
from palbot.runtime import Runtime, TurnView
from palbot.tasks.task_messages import AgentInbox, record_job_result
from palbot.tasks.task_store import V1TaskStore
from tests.test_agent import FakeClient, completed_event, item_done_event
from tests.test_v1_inbox import message_state


@pytest.fixture
def inbox(tmp_path):
    store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    try:
        yield AgentInbox(store)
    finally:
        store.close()


def answer(text):
    return [
        item_done_event(ResponseOutputMessage(
            id="msg", type="message", role="assistant", status="completed",
            content=[{"type": "output_text", "text": text, "annotations": []}],
        )),
        completed_event(),
    ]


def tool_round(*call_ids, name="list_dir"):
    calls = [
        item_done_event(ResponseFunctionToolCall(
            id=f"fc_{call_id}", type="function_call", name=name,
            arguments="{}", call_id=call_id,
        ))
        for call_id in call_ids
    ]
    return [*calls, completed_event()]


@contextmanager
def running(inbox, path, client, view, **kwargs):
    secretary = Runtime(
        client, "fake", path, load_history(path, durable=True), agent_inbox=inbox, **kwargs,
    )
    secretary.start(view)
    try:
        yield secretary
    finally:
        secretary.close()
        assert secretary.task_handlers_stopped


def test_secretary_memory_projects_core_and_keeps_active_tool_history(inbox, tmp_path):
    call = ResponseFunctionToolCall(
        id="fc_memory", type="function_call", name="search_memory",
        arguments='{"query":"项目历史线索"}', call_id="memory",
    )
    client = FakeClient([
        [item_done_event(call), completed_event()], answer("首次答复"), answer("后续答复"),
    ])
    reads = []
    queries = []

    def core():
        reads.append(True)
        return '[{"label":"human","value":"稳定偏好"}]'

    def search(query):
        queries.append(query)
        return MemorySearchResult(({"memory_type": "semantic", "summary": "历史线索"},))

    replies = queue.Queue()
    view = TurnView(reply=replies.put)
    path = tmp_path / "memory.jsonl"
    with running(inbox, path, client, view, memory=SimpleNamespace(read_core=core, search=search)):
        assert not client.calls
        inbox.enqueue_user("synthetic-turn-1", "第一条消息")
        assert replies.get(timeout=3) == "首次答复"
        inbox.enqueue_user("synthetic-turn-2", "第二条消息")
        assert replies.get(timeout=3) == "后续答复"
    assert reads == [True]
    assert queries == ["项目历史线索"]
    assert all("search_memory" in {tool["name"] for tool in req["tools"]} for req in client.calls)
    assert all("稳定偏好" in req["input"][0]["content"] for req in client.calls)
    assert "稳定偏好" not in path.read_text()
    result = next(row for row in load_history(path, durable=True)
                  if row.get("type") == "function_call_output")
    assert result["call_id"] == "memory" and "历史线索" in result["output"]
    assert any(row.get("output") == result["output"] for row in client.calls[-1]["input"])


def worker_result(inbox, tmp_path):
    store = inbox.store
    task = store.delegate(
        operation_id="delegated", title="研究", description="范围", message="研究",
        agents_md="说明成果和依据", progress_md="已提供材料", task_md="产出研究结论",
    )
    run_id = task["run_id"]
    store.claim_next_run(generation="fixture", nonce="fake")
    store.mark_run_started(run_id, nonce="fake", pid=100)
    worker = AgentInbox(store, f"worker:{task['sub_id']}", run_id=run_id)
    [message] = worker.pending()
    worker.write_history(tmp_path / "worker.jsonl", message)
    worker.claim([message.message_id])
    [started] = inbox.pending()
    assert started.kind == "run_started" and started.run_id == run_id
    inbox.write_history(tmp_path / "start-notice.jsonl", started)
    inbox.claim([started.message_id])
    inbox.finish([started.message_id])
    assert store.begin_finishing(run_id, "Worker 的实际正文")
    return store.settle_run(run_id, "completed", stop_confirmed=True)


def job_result(inbox, tmp_path, job_id):
    with inbox.store._write() as db:
        db.execute(
            "INSERT INTO shell_jobs (job_id,owner_agent_id,command,cwd,status,background,"
            " output_path,finished_at) VALUES (?,'secretary','printf fixture',?,"
            " 'completed',1,?,CURRENT_TIMESTAMP)",
            (job_id, str(tmp_path), str(tmp_path / job_id)),
        )
        return record_job_result(db, job_id, f"后台作业 {job_id} 已完成")


def test_user_and_worker_result_use_real_runtime_loop(inbox, tmp_path):
    client = FakeClient([answer("用户回复"), answer("秘书整理结果"), answer("秘书整理作业")])
    path = tmp_path / "main.jsonl"
    replies = queue.Queue()

    def reply(text):
        # 回执已经 handled 时，答复原文也必须从新文件句柄可见。
        assert load_history(path, durable=True)[-1]["role"] == "assistant"
        replies.put(text)

    view = TurnView(reply=reply)
    with running(inbox, path, client, view) as secretary:
        assert not secretary.submit("用户输入", view)
        assert replies.get(timeout=3) == "用户回复"
        result_id = worker_result(inbox, tmp_path)
        secretary.wake_inbox()
        assert replies.get(timeout=3) == "秘书整理结果"
        assert message_state(inbox, result_id)["state"] == "handled"
        # 故意不唤醒。周期扫描必须发现已提交的内部新输入。
        job_id = job_result(inbox, tmp_path, "job-one")
        assert replies.get(timeout=3) == "秘书整理作业"
        assert message_state(inbox, job_id)["state"] == "handled"
    assert len(client.calls) == 3
    worker_items = [item for item in client.calls[1]["input"]
                    if "Worker 的实际正文" in str(item.get("content"))]
    assert len(worker_items) == 1
    assert worker_items[0]["role"] == "user"
    assert "run_result | 来源 worker:" in worker_items[0]["content"]
    assert "用户授权以真实用户输入为准" in client.calls[1]["instructions"]
    assert "message_id" not in worker_items[0]
    assert "job_result | 来源 system:shell" in client.calls[2]["input"][-1]["content"]


def test_busy_injection_follows_all_tool_results(inbox, tmp_path, monkeypatch):
    tool_entered, release_tool = threading.Event(), threading.Event()

    def blocked_tool():
        tool_entered.set()
        assert release_tool.wait(timeout=3)
        return "工具结果"

    monkeypatch.setitem(agent.TOOL_HANDLERS, "list_dir", blocked_tool)
    client = FakeClient([tool_round("first", "second"), answer("结合输入")])
    replies = queue.Queue()
    view = TurnView(reply=replies.put)
    with running(inbox, tmp_path / "main.jsonl", client, view) as secretary:
        try:
            assert not secretary.submit("第一条要求", view)
            assert tool_entered.wait(timeout=3)
            assert secretary.submit("中途纠正", view)
            result_id = job_result(inbox, tmp_path, "busy-job")
            assert message_state(inbox, result_id)["state"] == "pending"
        finally:
            release_tool.set()
        assert replies.get(timeout=3) == "结合输入"
        assert message_state(inbox, result_id)["state"] == "handled"
    assert len(client.calls) == 2
    next_request = client.calls[1]["input"]
    assert [item.get("type") for item in next_request] == [
        None, "function_call", "function_call", "function_call_output", "function_call_output",
        None, None,
    ]
    assert [item["call_id"] for item in next_request[1:5]] == ["first", "second", "first", "second"]
    assert "中途纠正" in next_request[-2]["content"]
    assert "busy-job" in next_request[-1]["content"]


@pytest.mark.parametrize("failure_type", ["message", "function_call_output"])
def test_output_save_failure_interrupts_claimed_input(inbox, tmp_path, monkeypatch, failure_type):
    real_append = runtime.append_items

    def failing_append(path, items, *, durable=False):
        assert durable
        if items[0].get("type") == failure_type or (
            failure_type == "message" and items[0].get("role") == "assistant"
        ):
            raise OSError("测试写盘故障")
        real_append(path, items, durable=durable)

    monkeypatch.setattr(runtime, "append_items", failing_append)
    monkeypatch.setitem(agent.TOOL_HANDLERS, "list_dir", lambda: "无副作用")
    notices = queue.Queue()
    mid = inbox.enqueue_user("tui:save-failure", "当前输入")
    output = answer("未能保存") if failure_type == "message" else tool_round("a")
    client = FakeClient([output])
    path = tmp_path / "main.jsonl"
    with running(inbox, path, client, TurnView(notice=notices.put)) as secretary:
        assert "测试写盘故障" in notices.get(timeout=3)
        assert message_state(inbox, mid)["state"] == "interrupted"
        assert not any(item.get("role") == "assistant" for item in secretary.snapshot())
    assert len(client.calls) == 1
    assert inbox.pending() == []
    if failure_type == "function_call_output":
        history = load_history(path, durable=True)
        assert history[-1]["type"] == "function_call_output"
        assert "结果缺失" in history[-1]["output"]


def test_restart_consumes_only_pending_and_preserves_stable_history(inbox, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "INBOX_POLL_INTERVAL", 0.02)
    path = tmp_path / "main.jsonl"
    append_items(path, [{"role": "user", "content": "旧历史尾部", "message_id": "1"}])
    prefix = path.read_bytes()
    old = inbox.enqueue_user("tui:old-processing", "中断输入")
    waiting = inbox.enqueue_user("tui:still-pending", "待办输入")
    for message in inbox.pending():
        inbox.write_history(path, message)
    inbox.claim([old])
    db_path, task_root = inbox.store.db_path, inbox.store.task_root
    inbox.store.close()

    reopened = V1TaskStore(db_path, task_root)
    try:
        recovered = AgentInbox(reopened)
        replies = queue.Queue()
        client = FakeClient([answer("处理待办")])
        with running(recovered, path, client, TurnView(reply=replies.put)):
            assert replies.get(timeout=3) == "处理待办"
            assert message_state(recovered, old)["state"] == "interrupted"
            assert message_state(recovered, waiting)["state"] == "handled"
        assert len(client.calls) == 1
        old_item, interrupted, pending = client.calls[0]["input"]
        assert "旧历史尾部" in old_item["content"]
        assert "秘书回合已中断" in interrupted["content"] and "中断输入" in interrupted["content"]
        assert "待办输入" in pending["content"] and "中断输入" not in pending["content"]
        history = load_history(path, durable=True)
        assert len(history) == 4
        assert path.read_bytes().startswith(prefix)
        # 旧历史尾部或已结算输入都不能让再次启动产生新请求。
        idle_model = FakeClient()
        with running(recovered, path, idle_model, TurnView()):
            time.sleep(0.09)
        assert idle_model.calls == []
    finally:
        reopened.close()


def test_cooldown_keeps_pending_until_next_automatic_turn(inbox, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "INBOX_POLL_INTERVAL", 0.02)
    monkeypatch.setattr(runtime, "INBOX_COOLDOWN", 0.25)
    monkeypatch.setattr(runtime, "MAX_NOTIFICATION_WAKES", 1)
    client = FakeClient([answer("第一组"), answer("下一组")])
    replies = queue.Queue()
    with running(inbox, tmp_path / "main.jsonl", client, TurnView(reply=replies.put)) as secretary:
        job_result(inbox, tmp_path, "cooldown-one")
        secretary.wake_inbox()
        assert replies.get(timeout=3) == "第一组"
        pending = job_result(inbox, tmp_path, "cooldown-two")
        assert message_state(inbox, pending)["state"] == "pending"
        assert replies.get(timeout=3) == "下一组"
        assert message_state(inbox, pending)["state"] == "handled"
    assert len(client.calls) == 2


def test_media_request_merges_blocks_without_merging_persisted_inputs(inbox, tmp_path):
    client = FakeClient([answer("看图")])
    replies = queue.Queue()
    view = TurnView(reply=replies.put)
    path = tmp_path / "main.jsonl"
    picture = tmp_path / "picture.png"
    Image.new("RGB", (12, 12), "red").save(picture)
    secretary = Runtime(client, "fake", path, [], agent_inbox=inbox)
    try:
        assert not secretary.submit("先提交的正文", view)
        assert secretary.submit("图片附文", view, [picture])
        secretary.start(view)
        assert replies.get(timeout=3) == "看图"
    finally:
        secretary.close()
        assert secretary.task_handlers_stopped
    inputs = client.calls[0]["input"]
    assert len(inputs) == 1
    content = inputs[0]["content"]
    assert content[2]["type"] == "input_image"
    assert content[-1]["text"] == "先提交的正文\n图片附文"
    history = load_history(path, durable=True)
    assert len(history) == 3
    assert history[0]["message_id"] != history[1]["message_id"]
    assert history[0]["content"] == "先提交的正文"
    assert history[1]["content"][0]["type"] == "input_image"
