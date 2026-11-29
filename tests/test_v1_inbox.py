import json

import pytest

from palbot.context.session import append_durable_item, append_items, load_history
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_store import TaskStoreError, V1TaskStore


@pytest.fixture
def inbox(tmp_path):
    store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    try:
        yield AgentInbox(store)
    finally:
        store.close()


def message_state(inbox, message_id):
    with inbox.store._database() as db:
        return dict(db.execute(
            "SELECT * FROM agent_messages WHERE message_id=?", (message_id,),
        ).fetchone())


def test_source_dedupe_and_history_confirm_are_independent(inbox, tmp_path):
    path = tmp_path / "main.jsonl"
    append_items(path, [{"role": "user", "content": "旧历史", "message_id": "1"}])
    before = path.read_bytes()
    mid = inbox.enqueue_user("tui:abc", "新输入")
    assert inbox.enqueue_user("tui:abc", "新输入") == mid
    with pytest.raises(TaskStoreError, match="不同参数"):
        inbox.enqueue_user("tui:abc", "参数冲突")
    [message] = inbox.pending()
    with pytest.raises(TaskStoreError, match="尚未交接"):
        inbox.claim([mid])
    # 模拟 JSONL fsync 已成功，SQL 确认尚未提交。
    history_item = message.history_item()
    append_durable_item(path, history_item)
    assert message_state(inbox, mid)["history_written_time_at"] is None
    assert inbox.write_history(path, message) == history_item
    state = message_state(inbox, mid)
    assert state["state"] == "pending"
    assert state["history_written_time_at"]
    assert len(path.read_bytes().splitlines()) == 2
    assert path.read_bytes().startswith(before)
    assert history_item["message_id"].startswith("inbox-v1:")
    inbox.claim([mid])
    assert message_state(inbox, mid)["state"] == "processing"
    inbox.finish([mid])
    assert message_state(inbox, mid)["state"] == "handled"
    assert inbox.pending() == []


def test_tail_repair_does_not_hide_complete_corruption(inbox, tmp_path):
    path = tmp_path / "main.jsonl"
    append_items(path, [{"role": "assistant", "content": "旧历史"}])
    before = path.read_bytes()
    with path.open("ab") as file:
        file.write(b'{"item":{"content":"\xe4\xbd')
    inbox.enqueue_user("tui:first", "输入")
    [message] = inbox.pending()
    inbox.write_history(path, message)
    assert path.read_bytes().startswith(before)
    assert len(load_history(path, durable=True)) == 2
    with path.open("ab") as file:
        file.write(b'{"type":"item","item":null}\n')
    corrupted = path.read_bytes()
    with pytest.raises(ValueError, match="完整行"):
        inbox.write_history(path, message)
    with pytest.raises(ValueError, match="完整行"):
        load_history(path, durable=True)
    assert corrupted == path.read_bytes()


def test_recovery_distinguishes_pending_processing_and_old_tool_history(inbox, tmp_path):
    path = tmp_path / "main.jsonl"
    append_items(path, [{"type": "function_call", "call_id": "old", "name": "old_tool",
                         "arguments": "{}"}])
    with path.open("ab") as file:
        file.write(b'{"type":"item","item":{"role":"user","content":"\xe4')
    mid = inbox.enqueue_user("tui:processing", "已认领")
    pending_id = inbox.enqueue_user("tui:pending", "尚未认领")
    history = load_history(path, durable=True)
    assert [item["type"] for item in history] == ["function_call", "function_call_output"]
    first, second = inbox.pending()
    for message in (first, second):
        inbox.write_history(path, message)
    inbox.claim([mid])
    assert inbox.recover_interrupted() == 1
    assert inbox.recover_interrupted() == 0
    assert [message.message_id for message in inbox.pending()] == [pending_id]
    assert message_state(inbox, mid)["state"] == "interrupted"
    assert len(path.read_bytes().splitlines()) == 4


def test_inbox_uses_database_content_and_checks_worker_binding(inbox, tmp_path):
    record = inbox.store.delegate(
        operation_id="a", title="标题", description="范围", message="原文",
        agents_md="保留消息原文", progress_md="待收指令", task_md="核对指令来源",
    )
    worker = AgentInbox(inbox.store, f"worker:{record['sub_id']}", run_id=record["run_id"])
    with pytest.raises(TaskStoreError, match="不能接收"):
        worker.pending()
    inbox.store.claim_next_run(generation="test", nonce="test")
    inbox.store.mark_run_started(record["run_id"], nonce="test", pid=100)
    forged = AgentInbox(inbox.store, "worker:other", run_id=record["run_id"])
    with pytest.raises(TaskStoreError, match="不能接收"):
        forged.pending()
    [msg] = worker.pending()
    msg.content["text"] = "修改后的内容"
    assert json.loads(message_state(inbox, msg.message_id)["content"]) == {"text": "原文"}
    item = worker.write_history(tmp_path / "worker.jsonl", msg)
    assert "原文" in item["content"]
    assert "修改后的内容" not in item["content"]
