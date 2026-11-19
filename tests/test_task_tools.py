import json
import threading
from types import SimpleNamespace

from openai.types.responses import ResponseFunctionToolCall

from palbot import runtime as runtime_module
from palbot import tools
from palbot.agent import run_tool
from palbot.config import Config
from palbot.runtime import TurnView, open_runtime
from tests.test_runtime import reply, turn


def call(name, call_id, **arguments):
    return ResponseFunctionToolCall(
        type="function_call", call_id=call_id, name=name, arguments=json.dumps(arguments),
    )


def test_shared_runtime_registers_and_queries_through_fake_secretary(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    session = tmp_path / "test.jsonl"
    db_path = tmp_path / "ledger.sqlite"
    task_root = tmp_path / "tasks"
    config = Config("fake-key", "https://fake.invalid", "fake", workspace, session,
                    stt_provider="none")
    task_ids = []
    responses = []
    requests = []
    finished = threading.Event()
    failures = []

    def create(**request):
        requests.append(request)
        assert {"delegate_task", "list_tasks", "get_task"} <= {
            tool["name"] for tool in request["tools"]
        }
        assert "尚未开工" in request["instructions"]
        if len(requests) == 1:
            return turn(call("delegate_task", "one", title="长线调研", goal="比较两套方案"))
        if len(requests) == 2:
            receipt = json.loads(request["input"][-1]["output"])
            assert receipt["execution"] == "queued" and not receipt["scheduler_ready"]
            task_ids.append((receipt["task_id"], receipt["sub_id"], receipt["run_id"]))
            return turn(reply(receipt["message"]))
        if len(requests) == 3:
            return turn(call("list_tasks", "two", query="长线"))
        if len(requests) == 4:
            listing = json.loads(request["input"][-1]["output"])
            assert [row["task_id"] for row in listing["tasks"]] == [task_ids[0][0]]
            return turn(call("get_task", "three", task_id=task_ids[0][0]))
        assert len(requests) == 5
        detail = json.loads(request["input"][-1]["output"])
        assert (detail["task_id"], detail["sub_id"], detail["run_id"]) == task_ids[0]
        assert detail["execution"] == "queued" and detail["goal"] == "比较两套方案"
        return turn(reply("找到了长线调研，尚未开工。"))

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "load_config", lambda: config)
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_a, **_kw: None)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_kw: client)
    for name in ("_WORKSPACE", "_PERMISSION_MODE", "_SANDBOX_TERMINAL", "_APPROVAL_MEMORY"):
        monkeypatch.setattr(tools, name, getattr(tools, name))

    view = TurnView(reply=responses.append, notice=failures.append, finished=finished.set)
    with open_runtime("test", task_db_path=db_path, task_root=task_root) as backend:
        assert requests == []
        backend.start(view)
        backend.submit("记下长线调研", view)
        assert finished.wait(5)
    assert responses == ["已登记，本阶段尚未接通后台执行。"] and not failures
    assert session.exists() and db_path.exists()

    finished.clear()
    with open_runtime("test", task_db_path=db_path, task_root=task_root) as backend:
        assert len(requests) == 2
        backend.start(view)
        backend.submit("之前那项长线调研呢", view)
        assert finished.wait(5)
    assert responses[-1] == "找到了长线调研，尚未开工。" and not failures
    assert len(requests) == 5
    assert not task_root.exists()


def test_task_tools_require_injected_coordinator(shell_jobs):
    output = run_tool(
        call("delegate_task", "one", title="例子", goal="不能写账本"), jobs=shell_jobs,
    )
    assert "未知工具" in output


def test_tool_dedup_uses_trusted_session_and_call_id(tmp_path, shell_jobs):
    from contextlib import closing

    from palbot.task_store import TaskStore
    from palbot.tasks import TaskCoordinator

    with closing(TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")) as store:
        tasks = TaskCoordinator(store)
        session = tmp_path / "one.jsonl"
        tool = call("delegate_task", "same", title="一件事", goal="原要求")
        result = run_tool(tool, jobs=shell_jobs, tasks=tasks, session_path=session)
        assert run_tool(tool, jobs=shell_jobs, tasks=tasks, session_path=session) == result
        different = run_tool(tool, jobs=shell_jobs, tasks=tasks,
                             session_path=tmp_path / "two.jsonl")
        assert json.loads(different)["task_id"] != json.loads(result)["task_id"]

        spoofed = call("delegate_task", "spoof", title="试写", goal="试写", call_scope="other")
        actual = run_tool(spoofed, jobs=shell_jobs, tasks=tasks, session_path=session)
        assert "错误" in actual
        assert len(store.list_tasks("")["tasks"]) == 2
