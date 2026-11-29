"""以假模型驱动真实 Worker 进程和秘书 Runtime。"""

import json
import os
import queue
import shlex
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from openai.types.responses import ResponseFunctionToolCall, ResponseReasoningItem

from palbot.context.session import load_history
from palbot.core.agent import run_tool
from palbot.logs import worker_log_path
from palbot.runtime import Runtime, TurnView
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.task_store import V1TaskStore
from palbot.tasks.worker_main import main
from palbot.tasks.worker_runtime import V1WorkerSupervisor, prune_worker_logs
from palbot.tooling import tools
from tests.test_runtime import reply, turn

_INITIAL_DOCS = {
    "AGENTS.md": "工作约定原文\r\n",
    "PROGRESS.md": "已知起点，无 Run 行\n",
    "docs/tasks/task-001.md": "原样保留的首轮要求\n",
}
_START_MESSAGE = "请读首卡并执行，再报告实际产物"


def wait_for(condition, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := condition():
            return value
        time.sleep(0.025)
    raise AssertionError("测试等待超时")


def call(name, **arguments):
    identity = uuid4().hex
    return ResponseFunctionToolCall(
        id=f"fc_{identity}", type="function_call", call_id=identity, name=name,
        arguments=json.dumps(arguments, ensure_ascii=False),
    )


def model_input_without_started(request):
    # 用于保持原场景的假用户对话；开工领取由独立的真实接线测试验证。
    inputs = request["input"]
    filtered = [item for item in inputs if not (
        isinstance(item.get("content"), str)
        and item["content"].startswith("<task-notification>\nrun_started |")
    )]
    if inputs and len(filtered) != len(inputs) and (
        not filtered or filtered[-1].get("role") == "assistant"
    ):
        return []
    return filtered


def public_reasoning_turn():
    deltas = ("private-delta-one", "private-delta-only", "private-delta-empty")
    for index, hidden in enumerate(deltas):
        yield SimpleNamespace(
            type="response.reasoning_text.delta", output_index=index, delta=hidden,
        )
    items = [
        ResponseReasoningItem(
            id="summary", type="reasoning", encrypted_content="fixture-opaque-cipher",
            summary=[{"type": "summary_text", "text": "公开摘要先核对资料 fake-local-test"}],
        ),
        ResponseReasoningItem(id="hidden-only", type="reasoning", summary=[]),
        ResponseReasoningItem(id="empty", type="reasoning",
                              summary=[{"type": "summary_text", "text": "  \n "}]),
        call("read_file", path="summary-fixture.txt"),
    ]
    yield from turn(*items)


class WorkerModel:
    def __init__(self, fixture: Path, run_id: str):
        self.fixture = fixture
        self.run_id = run_id
        self.responses = self
        self.round = 0

    def create(self, **request):
        content = json.dumps(request["input"], ensure_ascii=False)
        request_file = self.fixture / f"{self.run_id}.requests"
        with request_file.open("a") as stream:
            stream.write(content + "\n")
        self.round += 1
        assert "report_to_secretary" not in {tool["name"] for tool in request["tools"]}
        _, marker, details = request["instructions"].partition("\n\n本班运行信息\n")
        assert marker and "本班运行信息" not in content
        (self.fixture / f"{self.run_id}.instructions").write_text(details, encoding="utf-8")
        location = json.loads(details)
        assert location["run_id"] == self.run_id
        task_dir = Path(location["task_dir"])
        workspace = Path(location["workspace_path"])
        assert location["task_id"] == task_dir.name and location["sub_id"]
        assert location["agents_path"] == str(workspace / "AGENTS.md")
        data = json.loads((self.fixture / "scenario.json").read_text())
        mode = data["mode"]
        if mode == "subagent":
            if self.round == 1:
                assert "spawn_subagent" in {tool["name"] for tool in request["tools"]}
                return turn(call("spawn_subagent", instruction="只在短跑里核对"))
            if self.round == 2:
                assert "已开始" in request["input"][-1]["output"]
                (self.fixture / "worker-saw-receipt").touch()
                return turn(reply("先给出 Worker 正文"))
            assert self.round == 3
            notices = [row["content"] for row in request["input"] if isinstance(
                row.get("content"), str,
            ) and row["content"].startswith("<task-notification>\nsubagent_result")]
            assert len(notices) == 1 and notices[0].endswith("短跑最终复核\n</task-notification>")
            return turn(reply("Worker 已接手短跑结论"))
        if mode == "reasoning":
            if self.round == 1:
                assert "公开推理摘要，视作有界进度线索" not in request["instructions"]
                return public_reasoning_turn()
            if self.round == 2:
                return turn(reply("工人可见正文"), call("read_file", path="summary-fixture.txt"))
            (self.fixture / "reasoning.ready").touch()
            wait_for((self.fixture / "reasoning.release").exists, timeout=12)
            return turn(reply("已完成现场验证"))
        if mode == "web":
            if self.round == 1:
                assert {"web_search", "web_fetch"} <= {tool["name"] for tool in request["tools"]}
                return turn(
                    call("web_search", query="公开主题", max_results=2),
                    call("web_fetch", url="https://example.org/source"),
                    call("web_fetch", url="http://127.0.0.1/info"),
                    call("web_fetch", url="https://person:secret@example.org/source"),
                )
            assert "替身公开来源" in content and "替身网页正文" in content
            assert "不能读取本机或内网地址" in content and "不支持带有登录凭证" in content
            return turn(reply("已读取两项公开信息"))
        if mode == "supervisor_material":
            return self.material_work(request, task_dir, workspace)
        if mode in ("without_documents", "existing_workspace", "legacy_workspace"):
            return self.workspace_work(
                request, workspace, remove_documents=mode == "without_documents",
            )
        if mode == "write_after_stop":
            assert self.round == 1
            return turn(call("write_file", path="late.txt", content="不应写入"))
        if self.round == 1:
            if mode == "capacity":
                wait_for(lambda: (self.fixture / f"{self.run_id}.release").exists(), timeout=16)
            if mode == "empty":
                return turn(reply("工具前言"), call("read_file", path=str(task_dir / "AGENTS.md")))
            if mode == "prepared_shell":
                for name, text in _INITIAL_DOCS.items():
                    assert (task_dir / name).read_bytes() == text.encode()
                assert _START_MESSAGE in content
                assert _INITIAL_DOCS["docs/tasks/task-001.md"].strip() not in content
                assert "#### 例A" not in request["instructions"]
                return turn(call("read_file", path="AGENTS.md"))
            return self.plan(task_dir)
        if mode == "workflow":
            flag = shlex.quote(str(self.fixture / "release-first"))
            if "已确认范围" in content:
                if self.round == 2:
                    witness = shlex.quote(str(self.fixture / "successor-shell"))
                    return turn(call("run_shell", command=(
                        f"printf 'started' > {witness}; "
                        "while :; do sleep 0.05; done"
                    ), background=True))
                return turn(reply("等待停止"))
            if self.round == 2:
                artifact = shlex.quote(str(task_dir / "draft.txt"))
                return turn(call("run_shell", command=(
                    f"printf '初稿' > {artifact}; "
                    f"while [ ! -e {flag} ]; do sleep 0.05; done"
                ), background=True))
            if self.round == 3:
                return turn(reply("等待初稿完成"))
            assert "job_result" in content
            return turn(reply("初稿已保存，请确认调研范围。"))
        if mode == "empty":
            return turn()
        if mode == "waiting":
            if self.round == 2:
                flag = shlex.quote(str(self.fixture / "release-job"))
                return turn(call("run_shell", command=(
                    f"while [ ! -e {flag} ]; do sleep 0.05; done; printf '后台完成'"
                ), background=True))
            if self.round == 3:
                return turn(reply("等后台工作"))
            assert "job_result" in content and "后台完成" in content
            return turn(reply("已结合后台结果"))
        if mode in ("many", "many_stop") and self.round < 54:
            return turn(call("read_file", path=str(self.fixture / "common.txt")))
        if mode == "many_stop":
            (self.fixture / f"{self.run_id}.past-fifty").touch()
            wait_for(lambda: (self.fixture / f"{self.run_id}.release").exists(), timeout=15)
        if mode == "hold_final" and self.round == 2:
            (self.fixture / f"{self.run_id}.barrier").touch()
            wait_for(lambda: (self.fixture / f"{self.run_id}.release").exists())
        if mode in ("shell", "prepared_shell"):
            if self.round == 2:
                operations = [
                    call("read_file", path=str(self.fixture / "common.txt")),
                    call("read_file", path=str(self.fixture / "v1.sqlite")),
                    call("write_file", path=str(self.fixture / "forbidden"), content="越界"),
                    call("run_shell", command="pwd; printf '真实子进程输出'"),
                ]
                if mode == "prepared_shell":
                    operations.append(call(
                        "write_file", path="WORKER_RESULT.txt", content="已按首卡完成核对\n",
                    ))
                return turn(*operations)
            assert "真实子进程输出" in content and "普通仓外资料" in content
            assert "权限拒绝" in content
            if mode == "prepared_shell":
                assert any(item.get("output") == f"exit_code: 0\n{workspace}\n真实子进程输出"
                           for item in request["input"])
        text = "已看到中途追加" if "中途追加" in content else "Worker 自然结论"
        return turn(reply(text))

    def workspace_work(self, request, workspace, *, remove_documents):
        if self.round == 1:
            if remove_documents:
                assert "长期交代" in (workspace / "AGENTS.md").read_text()
                assert "尚未开工" in (workspace / "PROGRESS.md").read_text()
                assert (workspace / "docs/tasks/task-001.md").read_text() == "记录工作区与产物"
                (workspace / "PROGRESS.md").unlink()
                (workspace / "docs/tasks/task-001.md").unlink()
            return turn(
                call("write_file", path="relative.txt", content="相对路径输出"),
                call("read_file", path="relative.txt"),
                call("run_shell", command="pwd; printf shell-output > from-shell.txt"),
            )
        assert self.round == 2
        outputs = [item["output"] for item in request["input"]
                   if item.get("type") == "function_call_output"]
        assert len(outputs) == 3 and outputs[1] == "相对路径输出"
        assert outputs[2] == f"exit_code: 0\n{workspace}\n"
        return turn(reply("请秘书提供第二份材料。"))

    def material_work(self, request, task_dir, workspace):
        source = task_dir / "materials" / "reference.txt"
        assert workspace == task_dir
        if "后完成摘要" not in json.dumps(request["input"], ensure_ascii=False):
            if self.round == 1:
                return turn(call("write_file", path="draft.txt", content="第一班草稿"),
                            call("read_file", path=str(source)))
            assert self.round == 2 and "文件不存在" in request["input"][-1]["output"]
            return turn(reply("草稿已写，缺第二份材料。"))
        if self.round == 1:
            return turn(call("read_file", path=str(source)),
                        call("write_file", path="summary.txt", content="续班产物"),
                        call("run_shell", command="pwd; cat summary.txt"))
        assert self.round == 2
        outputs = [item["output"] for item in request["input"][-3:]]
        assert outputs[0] == "核实后的材料"
        assert f"已写入 {workspace / 'summary.txt'}" in outputs[1]
        assert outputs[2] == f"exit_code: 0\n{workspace}\n续班产物"
        return turn(reply("已使用补充材料，摘要可以核对。" + "补充细节" * 400))

    def plan(self, task_dir):
        return turn(
            call("write_file", path=str(task_dir / "docs/tasks/task-001.md"), content="# 计划\n"),
            call("write_file", path=str(task_dir / "PROGRESS.md"), content=(
                f"# 当前进度\n- 当前 Run: {self.run_id}\n"
                "- [工作卡](docs/tasks/task-001.md)\n"
            )),
        )


def fixture_entrypoint(fixture):
    fd, ctl, run, nonce = sys.argv[1:5]
    root = Path(fixture)
    mode = json.loads((root / "scenario.json").read_text())["mode"]
    if mode == "before_permit":
        (root / f"{run}.hello-wait").touch()
        wait_for(lambda: (root / f"{run}.allow-hello").exists(), timeout=7)
    if mode == "wrong_nonce":
        nonce = "wrong"
    if mode == "write_after_stop":
        resolve = tools._worker_path

        def wait_after_validation(path, action, worker):
            result = resolve(path, action, worker)
            (root / "before-write").touch()
            wait_for((root / "release-write").exists, timeout=8)
            return result

        tools._worker_path = wait_after_validation
    main(int(fd), int(ctl), run, nonce, client_factory=lambda: WorkerModel(Path(fixture), run))


@contextmanager
def runtime_for(folder, mode, client=None, *, history_root=None, search=None, fetch=None):
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "scenario.json").write_text(json.dumps({"mode": mode}))
    (folder / "common.txt").write_text("普通仓外资料")
    store = V1TaskStore(folder / "v1.sqlite", folder / "tasks")
    path = folder / "main.jsonl"
    history = load_history(path, durable=True)

    class ReplyModel:
        responses = None

        def __init__(self):
            self.responses = self

        def create(self, **request):
            inputs = model_input_without_started(request)
            if not inputs:
                return turn()
            return turn(reply("秘书已处理" if "run_result" in str(inputs[-1]) else "在线"))

    runtime = Runtime(
        client or ReplyModel(), "fake", path, history, agent_inbox=AgentInbox(store),
        search=search, fetch=fetch,
    )
    entrypoint = (
        "-c", "from tests.test_v1_worker import fixture_entrypoint; "
        f"fixture_entrypoint({str(folder)!r})",
    )
    tasks = runtime.connect_workers(
        api_key="fake-local-test", base_url="http://never-used.invalid",
        environment=os.environ, entrypoint=entrypoint,
        import_path=os.environ["PYTHONPATH"],
        history_root=history_root,
    )
    responses = queue.Queue()
    view = TurnView(reply=responses.put)
    try:
        runtime.start(view)
        yield store, tasks, runtime, responses, view
    finally:
        runtime.close()
        assert runtime.task_handlers_stopped
        store.close()


def delegate(tasks, folder, operation_id="delegate", repo_path=None):
    documents = dict(agents_md="长期交代：保留证据", progress_md="尚未开工",
                     task_md="记录工作区与产物") if repo_path is None else {}
    return tasks.delegate_task(
        operation_id, "长期交代", "开始任务", repo_path, operation_id=operation_id,
        workspace=folder, **documents,
    )


def run_status(store, run_id, status):
    run = store.get_run(run_id)
    return run if run["status"] == status else None


def test_running_wakes_secretary_and_enters_its_actual_request(tmp_path, monkeypatch):
    notices = []
    wakes = []
    original_wake = Runtime.wake_inbox

    def observe(runtime):
        for item in runtime.agent_inbox.pending():
            if item.kind == "run_started":
                status = runtime.agent_inbox.store.get_run(item.run_id)["status"]
                wakes.append((item.run_id, status))
        original_wake(runtime)

    monkeypatch.setattr(Runtime, "wake_inbox", observe)

    def create(**request):
        notices.extend(item["content"] for item in request["input"]
                       if isinstance(item.get("content"), str)
                       and item["content"].startswith("<task-notification>\nrun_started |"))
        return turn()

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    with runtime_for(tmp_path, "capacity", client) as (store, tasks, _runtime, _replies, _view):
        receipt = delegate(tasks, tmp_path)
        run_id = receipt["run_id"]
        try:
            wait_for(lambda: notices)
            assert (run_id, "running") in wakes
            assert receipt["task_id"] in notices[0] and run_id in notices[0]
            assert "状态 running" in notices[0] and "已开工" in notices[0]
        finally:
            (tmp_path / f"{run_id}.release").touch()
        assert wait_for(lambda: run_status(store, run_id, "completed"))


def test_real_worker_web_tools_reuse_runtime_network_doubles(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    calls = []
    approvals = []

    def search(query, count):
        calls.append(("search", query, count))
        return [{"title": "替身公开来源", "url": "https://example.org/source", "content": "摘要"}]

    def fetch(url):
        calls.append(("fetch", url))
        return {"url": url, "content": "替身网页正文"}

    with runtime_for(tmp_path, "web", search=search, fetch=fetch) as (
        store, tasks, _runtime, replies, _view,
    ):
        monkeypatch.setattr(
            tools, "_APPROVAL_HANDLER", lambda req: approvals.append(req) or "reject",
        )
        receipt = delegate(tasks, tmp_path)
        result = wait_for(lambda: run_status(store, receipt["run_id"], "completed"))
        assert result["final_response"] == "已读取两项公开信息"
        assert replies.get(timeout=8) == "秘书已处理"
        assert calls == [("search", "公开主题", 2), ("fetch", "https://example.org/source")]
        assert approvals == [] and tools.get_permission_mode() == "default"


def test_public_reasoning_reaches_get_task_without_hidden_deltas_or_ciphertext(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    marker = tmp_path / "reasoning.release"
    with runtime_for(tmp_path, "reasoning") as (store, tasks, _runtime, _replies, _view):
        # 在 Worker 开始前准备可预测的长工具结果与合成凭证。
        (tmp_path / "summary-fixture.txt").write_text("工具结果 fake-local-test\n" + "长" * 400)
        receipt = tasks.delegate_task(
            "公开摘要", "核对现场", "按材料开始", str(tmp_path), workspace=tmp_path,
            operation_id="reasoning",
        )
        try:
            wait_for((tmp_path / "reasoning.ready").exists)
            detail = json.loads(run_tool(call(
                "get_task", task_id=receipt["task_id"], include_recent=True,
            ), jobs=None, tasks=tasks))
            scene = detail["live_progress"]
            assert detail["active_run"]["run_id"] == receipt["run_id"]
            assert scene["rounds"] == 3
            entries = scene["recent_exchange"]
            summaries = [entry for entry in entries if entry["source"] == "reasoning_summary"]
            assert len(summaries) == 1
            assert summaries[0]["round"] == 1 and "公开摘要先核对资料" in summaries[0]["text"]
            for source, fragment in (
                ("instruction", "按材料开始"), ("assistant", "工人可见正文"),
                ("tool_start", "read_file"), ("tool_result", "工具结果"),
            ):
                assert any(row["source"] == source and fragment in row["text"] for row in entries)
            tool_results = [row["text"] for row in entries if row["source"] == "tool_result"]
            assert all(len(text.encode()) <= 512 and text.endswith("…") for text in tool_results)
            live = json.dumps(scene, ensure_ascii=False)
            for marker_text in ("fake-local-test", "fixture-opaque-cipher", "private-delta-"):
                assert marker_text not in live
            assert len(json.dumps(entries, ensure_ascii=False).encode()) <= 4096

            path = Path(detail["history_path"])
            before = path.read_bytes()
            assert b"fixture-opaque-cipher" in before
            public = run_tool(call("read_file", path=str(path)), jobs=None, tasks=tasks)
            assert "工具结果" in public and "工人可见正文" in public
            assert "公开摘要先核对资料" not in public
            assert "fixture-opaque-cipher" not in public and "private-delta-" not in public
            assert path.read_bytes() == before
        finally:
            marker.touch()
        assert wait_for(lambda: run_status(store, receipt["run_id"], "completed"))


def test_real_worker_and_shared_shell_return_to_secretary(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    calls = []

    class Secretary:
        def __init__(self):
            self.responses = self
            self.receipt = None

        def create(self, **request):
            calls.append(request)
            inputs = model_input_without_started(request)
            if not inputs:
                return turn()
            last = inputs[-1]
            if self.receipt is None and last.get("type") != "function_call_output":
                return turn(call(
                    "delegate_task", title="跟进", description="长期范围",
                    message=_START_MESSAGE, repo_path="  \t",
                    agents_md=_INITIAL_DOCS["AGENTS.md"], progress_md=_INITIAL_DOCS["PROGRESS.md"],
                    task_md=_INITIAL_DOCS["docs/tasks/task-001.md"],
                ))
            if self.receipt is None:
                self.receipt = json.loads(last["output"])
                return turn(reply("已登记"))
            if "run_result" in str(last):
                task = self.receipt
                assert task["task_id"] in str(last) and "Worker 自然结论" in str(last)
                if task["run_id"] in str(last):
                    artifact = Path(task["workspace_path"]) / "WORKER_RESULT.txt"
                    return turn(call("read_file", path=str(artifact)))
            if last.get("type") == "function_call_output":
                assert last["output"] == "已按首卡完成核对\n"
                return turn(reply("秘书已处理"))
            return turn(reply("已登记"))

    secretary = Secretary()
    with runtime_for(tmp_path, "prepared_shell", secretary) as (
        store, tasks, runtime, replies, view,
    ):
        runtime.submit("请派工", view)
        assert replies.get(timeout=12) == "已登记"
        [task] = tasks.list_tasks()["tasks"]
        run_id = task["latest_run"]["run_id"]
        result = wait_for(lambda: run_status(store, run_id, "completed"))
        assert result["final_response"] == "Worker 自然结论"
        assert replies.get(timeout=12) == "秘书已处理"
        assert not (tmp_path / "forbidden").exists()
        session = tmp_path / "workers" / f"{task['sub_id']}.jsonl"
        assert session.is_file()
        assert {tool["name"] for tool in calls[0]["tools"]} >= {
            "delegate_task", "send_worker_message", "list_tasks", "get_task", "stop_task_run",
        }
        assert "control_task" not in {tool["name"] for tool in calls[0]["tools"]}
        receipt = secretary.receipt
        assert receipt["status"] in {"queued", "starting", "running", "finishing", "completed"}
        assert receipt["workspace_path"] == receipt["task_dir"]
        assert Path(receipt["task_dir"]) == tmp_path / "tasks" / task["task_id"]
        for field, name in (("agents_path", "AGENTS.md"), ("progress_path", "PROGRESS.md"),
                            ("first_task_path", "docs/tasks/task-001.md")):
            assert Path(receipt["initial_documents"][field]).read_bytes() == (
                _INITIAL_DOCS[name].encode()
            )
        assert (Path(receipt["workspace_path"]) / "WORKER_RESULT.txt").read_bytes() == (
            "已按首卡完成核对\n".encode()
        )
        successor = tasks.send_worker_message(task["task_id"], "继续", operation_id="continue")
        assert successor["sub_id"] == task["sub_id"] and successor["run_id"] != run_id
        assert tasks.send_worker_message(
            task["task_id"], "继续", operation_id="continue",
        )["run_id"] == successor["run_id"]
        wait_for(lambda: run_status(store, successor["run_id"], "completed"))
        assert len(list((tmp_path / "workers").glob("*.jsonl"))) == 1


def test_secretary_checks_and_repairs_original_task_with_real_worker(tmp_path, monkeypatch):
    root = Path.home() / ".palbot"
    history_root = tmp_path / "worker-sessions"
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    approvals = []
    monkeypatch.setattr(tools, "_APPROVAL_HANDLER", lambda req: approvals.append(req) or "reject")

    class Secretary:
        def __init__(self):
            self.responses = self
            self.step = 0

        def create(self, **request):
            inputs = model_input_without_started(request)
            if not inputs:
                return turn()
            self.step += 1
            last = inputs[-1]
            if self.step == 1:
                return turn(call("delegate_task", title="核对材料", description="整理两份材料",
                                 message="先做草稿", agents_md="缺材料就向秘书求助",
                                 progress_md="第二份材料待补", task_md="按两份材料整理摘要"))
            if self.step == 2:
                self.first = json.loads(last["output"])
                assert self.first["status"] in {"queued", "starting", "running"}
                return turn(reply("已受理"))
            if self.step == 3:
                assert "run_result" in str(last) and "缺第二份材料" in str(last)
                return turn(call("get_task", task_id=self.first["task_id"]))
            if self.step == 4:
                task = json.loads(last["output"])
                self.task_dir = Path(task["task_dir"])
                assert task["workspace_path"] == self.first["workspace_path"]
                assert task["history_available"]
                self.history_path = task["history_path"]
                self.material = self.task_dir / "materials" / "reference.txt"
                return turn(call("read_file", path=self.history_path),
                            call("read_file", path=str(self.task_dir / "draft.txt")))
            if self.step == 5:
                evidence = inputs[-2]["output"]
                assert "公开会话尾段" in evidence and "草稿已写，缺第二份材料" in evidence
                assert "工具调用" in evidence and "工具结果" in evidence
                assert last["output"] == "第一班草稿"
                return turn(call("write_file", path=str(self.material), content="待核实的材料"))
            if self.step == 6:
                assert "已写入" in last["output"]
                return turn(call(
                    "edit_file", path=str(self.material), old_text="待核实", new_text="核实后",
                ))
            if self.step == 7:
                assert "已修改" in last["output"]
                return turn(call("run_shell", command=f"cat {shlex.quote(str(self.material))}"))
            if self.step == 8:
                assert last["output"] == "exit_code: 0\n核实后的材料"
                return turn(call("send_worker_message", task_id=self.first["task_id"],
                                 message=f"读 {self.material} 后完成摘要。"))
            if self.step == 9:
                self.next = json.loads(next(
                    item["output"] for item in reversed(inputs)
                    if item.get("type") == "function_call_output"
                ))
                assert self.next["status"] in {"queued", "starting", "running"}
                for field in ("task_id", "sub_id", "task_dir", "workspace_path"):
                    assert self.next[field] == self.first[field]
                return turn(reply("已补材料并受理续做"))
            if self.step == 10:
                assert "run_result" in str(last) and "已使用补充材料" in str(last)
                return turn(call("read_file", path=self.history_path),
                            call("read_file", path=str(self.task_dir / "summary.txt")))
            assert self.step == 11 and last["output"] == "续班产物"
            evidence = inputs[-2]["output"]
            assert "草稿已写，缺第二份材料" in evidence and "已使用补充材料" in evidence
            return turn(reply("已核对摘要"))

    secretary = Secretary()
    with runtime_for(root, "supervisor_material", secretary, history_root=history_root) as (
        store, tasks, runtime, replies, view,
    ):
        runtime.submit("整理材料，缺资料就补上并继续", view)
        assert [replies.get(timeout=12) for _ in range(3)] == [
            "已受理", "已补材料并受理续做", "已核对摘要",
        ]
        first_run, next_run = secretary.first["run_id"], secretary.next["run_id"]
        assert first_run != next_run
        assert [store.get_run(run)["status"] for run in (first_run, next_run)] == [
            "completed", "completed",
        ]
        [history] = history_root.glob("*.jsonl")
        assert history.stem == secretary.first["sub_id"]
        assert secretary.history_path == str(history)
        detail = tasks.get_task(secretary.first["task_id"])
        final = detail["last_finished_run"]
        assert final["final_response_truncated"] and final["history_path"] == detail["history_path"]
        assert len(final["final_response"].encode()) <= 4096
        assert detail["live_progress"] is None
        recorded = history.read_text()
        assert "草稿已写，缺第二份材料" in recorded and "已使用补充材料" in recorded
        assert "先做草稿" in recorded and "后完成摘要" in recorded
        for run in (first_run, next_run):
            instructions = json.loads((root / f"{run}.instructions").read_text())
            assert instructions["run_id"] == run
            assert run not in (root / f"{run}.requests").read_text()
        assert (secretary.task_dir / "draft.txt").read_text() == "第一班草稿"
        assert (secretary.task_dir / "summary.txt").read_text() == "续班产物"
        assert not approvals


def test_before_and_after_final_boundary_use_actual_worker(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    real_reap = V1WorkerSupervisor._reap_worker
    root = Path.home() / ".palbot"
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    monkeypatch.setattr(tools, "_APPROVAL_HANDLER", lambda _: "reject")

    def blocked_reap(process):
        entered.set()
        assert release.wait(12)
        real_reap(process)

    monkeypatch.setattr(V1WorkerSupervisor, "_reap_worker", staticmethod(blocked_reap))
    with runtime_for(root, "hold_final") as (store, tasks, runtime, replies, view):
        first = delegate(tasks, tmp_path)
        run_id = first["run_id"]
        try:
            wait_for(lambda: (root / f"{run_id}.barrier").exists())
            runtime.submit("后台运行时可聊天", view)
            assert replies.get(timeout=8) == "在线"
            note = Path(first["task_dir"]) / "supplement.txt"
            written = run_tool(
                call("write_file", path=str(note), content="独立补充材料"),
                jobs=runtime.jobs, tasks=tasks,
            )
            assert "已写入" in written and note.read_text() == "独立补充材料"
            early = tasks.send_worker_message(
                first["task_id"], f"中途追加 {note}", operation_id="a",
            )
            assert early["run_id"] == run_id
            (root / f"{run_id}.release").touch()
            assert entered.wait(12)
            assert store.get_run(run_id)["final_response"] == "已看到中途追加"
            late = tasks.send_worker_message(first["task_id"], "收尾后追加", operation_id="b")
            assert late["run_id"] != run_id and store.get_run(late["run_id"])["status"] == "queued"
            (root / f"{late['run_id']}.release").touch()
        finally:
            release.set()
        wait_for(lambda: run_status(store, run_id, "completed"))
        wait_for(lambda: run_status(store, late["run_id"], "completed"))


@pytest.mark.parametrize("cancel_queued", [True, False])
def test_stop_current_run_respects_original_successor_scope(tmp_path, monkeypatch, cancel_queued):
    entered, release = threading.Event(), threading.Event()
    real_reap = V1WorkerSupervisor._reap_worker

    def blocked_reap(process):
        entered.set()
        assert release.wait(12)
        real_reap(process)

    monkeypatch.setattr(V1WorkerSupervisor, "_reap_worker", staticmethod(blocked_reap))
    with runtime_for(tmp_path, "capacity") as (store, tasks, _runtime, _replies, _view):
        first = delegate(tasks, tmp_path)
        run_id = first["run_id"]
        try:
            wait_for(lambda: run_status(store, run_id, "running"))
            (tmp_path / f"{run_id}.release").touch()
            assert entered.wait(12)
            queued = tasks.send_worker_message(first["task_id"], "已排定", operation_id="queued")
            stopped = tasks.stop_task_run(first["task_id"], cancel_queued=cancel_queued)
            assert stopped["run_id"] == run_id and stopped["status"] == "stopping"
            assert stopped["cancelled_run_ids"] == ([queued["run_id"]] if cancel_queued else [])
            successor = tasks.send_worker_message(first["task_id"], "后到", operation_id="new")
            assert (successor["run_id"] != queued["run_id"]) == cancel_queued
        finally:
            release.set()
        wait_for(lambda: run_status(store, run_id, "stopped"))
        wait_for(lambda: run_status(store, successor["run_id"], "running"))
        tasks.stop_task_run(first["task_id"], target=stopped["target"])
        assert store.get_run(successor["run_id"])["status"] == "running"
        (tmp_path / f"{successor['run_id']}.release").touch()
        wait_for(lambda: run_status(store, successor["run_id"], "completed"))


def test_five_seats_preserve_repo_exclusion_and_skip_blocked_queue(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    with runtime_for(tmp_path, "capacity") as (store, tasks, runtime, replies, view):
        first = delegate(tasks, tmp_path, "one", str(repo))
        blocked = delegate(tasks, tmp_path, "blocked", str(repo))
        others = [delegate(tasks, tmp_path, str(index)) for index in range(5)]
        held = [first, *others[:4]]
        try:
            wait_for(lambda: all(run_status(store, item["run_id"], "running") for item in held))
            paths = [worker_log_path(item["run_id"]) for item in held]
            wait_for(lambda: all(path.exists() and "event=turn.start" in path.read_text()
                                 for path in paths))
            for path, receipt in zip(paths, held, strict=True):
                contents = path.read_text()
                assert f"run_id={receipt['run_id']}" in contents and "role=worker" in contents
                assert all(other.stem not in contents for other in paths if other != path)
            assert len(store.active_worker_ids()) == 5
            assert tasks.get_task(blocked["task_id"])["queued_run"]["queue_reason"] == (
                "repository_busy"
            )
            assert tasks.get_task(others[-1]["task_id"])["queued_run"]["queue_reason"] == "capacity"
            runtime.submit("五席忙时聊天", view)
            assert replies.get(timeout=8) == "在线"
        finally:
            for item in [first, blocked, *others]:
                (tmp_path / f"{item['run_id']}.release").touch()
        for item in [first, blocked, *others]:
            wait_for(lambda run_id=item["run_id"]: run_status(store, run_id, "completed"))


def test_prune_worker_logs_only_removes_confirmed_old_groups():
    old, current, unknown = (worker_log_path(ch * 32) for ch in "abc")
    old.parent.mkdir(parents=True)
    for path in (old, old.with_suffix(".log.1"), current, unknown):
        path.write_text("fixture")
    calls = []

    def retired(keep):
        calls.append(keep)
        return {old.stem}

    prune_worker_logs(SimpleNamespace(old_confirmed_run_ids=retired))
    assert calls == [30]
    assert not old.exists() and not old.with_suffix(".log.1").exists()
    assert current.is_file() and unknown.is_file()


@pytest.mark.parametrize("mode", ["empty", "many"])
def test_empty_final_and_no_round_budget(tmp_path, mode):
    with runtime_for(tmp_path, mode) as (store, tasks, _runtime, _replies, _view):
        receipt = delegate(tasks, tmp_path)
        run_id = receipt["run_id"]
        run = wait_for(lambda: run_status(store, run_id, "completed"), timeout=25)
        if mode == "empty":
            assert run["final_response"] == ""
        else:
            assert len((tmp_path / f"{run_id}.requests").read_text().splitlines()) == 54


@pytest.mark.parametrize("scenario", ["managed_missing", "existing_empty", "existing_custom"])
def test_work_in_real_workspace_without_document_gate(tmp_path, scenario):
    external = None
    originals = {}
    if scenario.startswith("existing"):
        external = tmp_path / "已有 非Git 项目"
        external.mkdir()
        if scenario == "existing_custom":
            originals = {
                "AGENTS.md": b"user rules", "PROGRESS.md": b"user format", "source.txt": b"source",
            }
            for name, text in originals.items():
                (external / name).write_bytes(text)

    mode = "existing_workspace" if external else "without_documents"
    with runtime_for(tmp_path, mode) as (store, tasks, _runtime, replies, _view):
        if external is None:
            receipt = delegate(tasks, tmp_path)
        else:
            receipt = tasks.delegate_task(
                "delegate", "长期交代", "开始任务", str(external),
                operation_id="delegate", workspace=tmp_path,
            )
        task_dir = Path(receipt["task_dir"])
        workspace = Path(receipt["workspace_path"])
        run_id = receipt["run_id"]
        assert workspace == (external or task_dir)
        run = wait_for(lambda: run_status(store, run_id, "completed"))
        assert run["final_response"] == "请秘书提供第二份材料。"
        assert replies.get(timeout=8) == "秘书已处理"
        assert (workspace / "relative.txt").read_text() == "相对路径输出"
        assert (workspace / "from-shell.txt").read_text() == "shell-output"
        assert len((tmp_path / f"{run_id}.requests").read_text().splitlines()) == 2
        detail = tasks.get_task(receipt["task_id"])
        assert detail["initial_documents"] == receipt["initial_documents"]
        if external:
            assert detail["initial_documents"] == {}
        else:
            assert detail["initial_documents"]["first_task_path"] == (
                str(task_dir / "docs/tasks/task-001.md")
            )
        progress = detail["progress_document"]
        assert progress["path"] == str(task_dir / "PROGRESS.md") and progress["error"]
        assert not (task_dir / "PROGRESS.md").exists()
        assert not (task_dir / "docs/tasks/task-001.md").exists()
        assert not (workspace / "result.md").exists()
        if external:
            assert set(item.name for item in external.iterdir()) == {
                *originals, "relative.txt", "from-shell.txt",
            }
            assert all((external / name).read_bytes() == text for name, text in originals.items())
            assert not (task_dir / "relative.txt").exists()
            assert not (task_dir / "AGENTS.md").exists()


def test_after_stop_file_write_permit_checks_ledger_before_disconnect(tmp_path):
    with runtime_for(tmp_path, "write_after_stop") as (store, tasks, _runtime, _replies, _view):
        receipt = delegate(tasks, tmp_path)
        run_id = receipt["run_id"]
        try:
            wait_for((tmp_path / "before-write").exists)
            # 故意只登记停止意图，模拟提交与发送停止信号之间的间隙。
            assert store.request_stop(receipt["task_id"])["status"] == "stopping"
        finally:
            (tmp_path / "release-write").touch()
        wait_for(lambda: run_status(store, run_id, "stopped"))
        assert not (Path(receipt["workspace_path"]) / "late.txt").exists()


def test_missing_assigned_workspace_reports_failure_without_recreating_it(tmp_path):
    workspace = tmp_path / "removed"
    workspace.mkdir()
    store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    try:
        queued = store.delegate(
            operation_id="existing", title="环境测试", description="现有工作区",
            message="开工", repo_path=workspace,
        )
    finally:
        store.close()
    workspace.rmdir()
    with runtime_for(tmp_path, "shell") as (store, tasks, _runtime, replies, _view):
        run_id = queued["run_id"]
        run = wait_for(lambda: run_status(store, run_id, "failed"))
        assert "工作目录不可用" in run["error_summary"] and run["worker_stop_confirmed"]
        assert replies.get(timeout=8) == "秘书已处理"
        assert not workspace.exists() and not (tmp_path / f"{run_id}.requests").exists()
        assert tasks.get_task(queued["task_id"])["workspace_path"] == str(workspace)


def test_restart_runs_legacy_null_workspace_without_reinitializing_documents(tmp_path):
    store = V1TaskStore(tmp_path / "v1.sqlite", tmp_path / "tasks")
    try:
        queued = store.delegate(
            operation_id="legacy", title="旧环境", description="范围", message="继续任务",
            agents_md="尊重原有文件", progress_md="待恢复", task_md="沿用原工作区",
        )
        folder = Path(queued["task_dir"])
        (folder / "AGENTS.md").write_text("已有规则")
        (folder / "PROGRESS.md").unlink()
        (folder / "docs/tasks/task-001.md").unlink()
        with store._write() as db:
            db.execute("UPDATE tasks SET repo_path=NULL,repo_key=NULL WHERE task_id=?",
                       (queued["task_id"],))
            db.execute(
                "UPDATE agent_messages SET source_meta=? WHERE message_id=?",
                ('{"operation":"delegate","requested_repo_path":null}', queued["message_id"]),
            )
    finally:
        store.close()

    with runtime_for(tmp_path, "legacy_workspace") as (store, tasks, _runtime, replies, _view):
        assert wait_for(lambda: run_status(store, queued["run_id"], "completed"))
        assert replies.get(timeout=8) == "秘书已处理"
        detail = tasks.get_task(queued["task_id"])
        assert detail["repo_path"] is None and detail["workspace_path"] == str(folder)
        assert (folder / "AGENTS.md").read_text() == "已有规则"
        assert not (folder / "PROGRESS.md").exists()
        assert not (folder / "docs/tasks/task-001.md").exists()
        assert (folder / "relative.txt").read_text() == "相对路径输出"


def test_restart_accepts_same_queued_id_and_preserves_unknown_group(tmp_path):
    root = tmp_path.resolve()
    store = V1TaskStore(root / "v1.sqlite", root / "tasks")
    with subprocess.Popen(["/bin/sleep", "15"], start_new_session=False) as unrelated:
        try:
            interrupted = store.delegate(
                operation_id="started", title="旧班", description="范围", message="旧指令",
                agents_md="保留启动边界", progress_md="旧班等待执行", task_md="执行旧任务",
            )
            store.claim_next_run(generation="old", nonce="fixture-unknown")
            assert store.mark_run_started(
                interrupted["run_id"], nonce="fixture-unknown", pid=unrelated.pid,
            )
            blocked = store.send_worker_message(
                interrupted["task_id"], "后继", operation_id="blocked",
            )
            # 未知占用的后继要在关闸后才合法进入 queued。
            assert blocked["run_id"] == interrupted["run_id"]
            store.note_unconfirmed(interrupted["run_id"], "测试身份未知")
            successor = store.send_worker_message(interrupted["task_id"], "排队", operation_id="q")
            independent = store.delegate(
                operation_id="new", title="独立任务", description="范围", message="执行",
                agents_md="与旧任务独立", progress_md="新班等待执行", task_md="执行新任务",
            )
            store.close()
            with runtime_for(root, "capacity") as (store, tasks, _runtime, _replies, _view):
                old_run = interrupted["run_id"]
                wait_for(lambda: run_status(store, independent["run_id"], "running"))
                assert store.get_run(old_run)["status"] == "unconfirmed"
                assert store.get_run(successor["run_id"])["status"] == "queued"
                assert tasks.stop_task_run(interrupted["task_id"], False)["status"] == "unconfirmed"
                assert unrelated.poll() is None
                assert not (root / f"{old_run}.requests").exists()
                (root / f"{independent['run_id']}.release").touch()
                wait_for(lambda: run_status(store, independent["run_id"], "completed"))
        finally:
            unrelated.terminate()
            unrelated.wait(timeout=3)


def test_stop_before_hello_never_releases_model_permission(tmp_path):
    with runtime_for(tmp_path, "before_permit") as (store, tasks, _runtime, _replies, _view):
        receipt = delegate(tasks, tmp_path)
        run_id = receipt["run_id"]
        try:
            wait_for(lambda: (tmp_path / f"{run_id}.hello-wait").exists())
            wait_for(lambda: store.get_run(run_id)["worker_pid"])
            assert store.get_run(run_id)["status"] == "starting"
            assert tasks.stop_task_run(receipt["task_id"])["status"] == "stopping"
        finally:
            (tmp_path / f"{run_id}.allow-hello").touch()
        wait_for(lambda: run_status(store, run_id, "stopped"))
        assert not (tmp_path / f"{run_id}.requests").exists()


def test_wrong_nonce_never_gets_execution_permit(tmp_path):
    with runtime_for(tmp_path, "wrong_nonce") as (store, tasks, _runtime, _replies, _view):
        run_id = delegate(tasks, tmp_path)["run_id"]
        run = wait_for(lambda: run_status(store, run_id, "failed"))
        assert "Worker 身份确认失败" in run["error_summary"]
        assert run["worker_stop_confirmed"] and not (tmp_path / f"{run_id}.requests").exists()


def crash_fixture(root):
    folder = Path(root)
    with runtime_for(folder, "waiting") as (store, tasks, _runtime, _replies, _view):
        task = delegate(tasks, folder)
        run_id = task["run_id"]

        def job_row():
            with store._database() as db:
                return db.execute(
                    "SELECT * FROM shell_jobs WHERE run_id=? AND background=1", (run_id,),
                ).fetchone()

        job = wait_for(job_row)
        run = store.get_run(run_id)
        ready = folder / "crash-ready.json"
        pending = ready.with_suffix(".tmp")
        pending.write_text(json.dumps({
            "run_id": run_id, "worker_pid": run["worker_pid"], "job_pgid": job["pgid"],
        }))
        pending.replace(ready)
        time.sleep(20)


def test_backend_crash_closes_leases_and_never_restarts_old_run(tmp_path):
    from palbot.tasks.worker_shell import group_alive

    with subprocess.Popen(
        [sys.executable, "-c", (
            "from tests.test_v1_worker import crash_fixture; "
            f"crash_fixture({str(tmp_path)!r})"
        )],
        start_new_session=True, env=os.environ.copy(),
    ) as child:
        try:
            witness = tmp_path / "crash-ready.json"
            wait_for(lambda: witness.is_file() or child.poll() is not None)
            proof = json.loads(witness.read_text())
            run_id = proof["run_id"]
            requests = tmp_path / f"{run_id}.requests"
            assert group_alive(proof["worker_pid"]) and group_alive(proof["job_pgid"])
            child.kill()
            child.wait(timeout=5)
            wait_for(lambda: not group_alive(proof["job_pgid"]))
            wait_for(lambda: not group_alive(proof["worker_pid"]))
            before = requests.read_bytes()
            with runtime_for(tmp_path, "capacity") as (store, _tasks, _runtime, _replies, _view):
                wait_for(lambda: run_status(store, run_id, "failed"))
                assert requests.read_bytes() == before
                with store._database() as db:
                    assert db.execute(
                        "SELECT status FROM shell_jobs WHERE run_id=?", (run_id,),
                    ).fetchone()[0] == "failed"
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)


def test_can_stop_after_more_than_fifty_model_rounds(tmp_path):
    with runtime_for(tmp_path, "many_stop") as (store, tasks, _runtime, _replies, _view):
        receipt = delegate(tasks, tmp_path)
        run_id = receipt["run_id"]
        wait_for(lambda: (tmp_path / f"{run_id}.past-fifty").exists(), timeout=25)
        assert store.get_run(run_id)["status"] == "running"
        assert tasks.stop_task_run(receipt["task_id"])["status"] == "stopping"
        run = wait_for(lambda: run_status(store, run_id, "stopped"))
        assert run["final_response"] is None
