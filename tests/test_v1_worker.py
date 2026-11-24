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
from uuid import uuid4

import pytest
from openai.types.responses import ResponseFunctionToolCall

from palbot import tools
from palbot.runtime import Runtime, TurnView
from palbot.session import load_history
from palbot.task_messages import AgentInbox
from palbot.task_store import V1TaskStore
from palbot.worker_main import main
from palbot.worker_runtime import V1WorkerSupervisor
from tests.test_runtime import reply, turn

_INITIAL_DOCS = {
    "AGENTS.md": "工作约定原文\r\n",
    "PROGRESS.md": "已知起点，无 Run 行\n",
    "docs/tasks/task-001.md": "原样保留的首轮要求\n",
}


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
        location = next(
            item["content"].removeprefix("本班运行信息\n") for item in request["input"]
            if isinstance(item.get("content"), str) and item["content"].startswith("本班运行信息\n")
        )
        location = json.loads(location)
        assert location["run_id"] == self.run_id
        task_dir = Path(location["task_dir"])
        workspace = Path(location["workspace_path"])
        assert location["task_id"] == task_dir.name and location["sub_id"]
        assert location["agents_path"] == str(workspace / "AGENTS.md")
        data = json.loads((self.fixture / "scenario.json").read_text())
        mode = data["mode"]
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
                return turn(
                    call("read_file", path=str(self.fixture / "common.txt")),
                    call("read_file", path=str(self.fixture / "v1.sqlite")),
                    call("write_file", path=str(self.fixture / "forbidden"), content="越界"),
                    call("run_shell", command="printf '真实子进程输出'"),
                )
            assert "真实子进程输出" in content and "普通仓外资料" in content
            assert "权限拒绝" in content
        text = "已看到中途追加" if "中途追加" in content else "Worker 自然结论"
        return turn(reply(text))

    def workspace_work(self, request, workspace, *, remove_documents):
        if self.round == 1:
            if remove_documents:
                assert "长期交代" in (workspace / "AGENTS.md").read_text()
                assert "开始任务" in (workspace / "PROGRESS.md").read_text()
                assert (workspace / "docs/tasks/task-001.md").read_text() == "开始任务"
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
def runtime_for(folder, mode, client=None):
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
            return turn(reply("秘书已处理" if "run_result" in str(request["input"]) else "在线"))

    runtime = Runtime(client or ReplyModel(), "fake", path, history, agent_inbox=AgentInbox(store))
    entrypoint = (
        "-c", "from tests.test_v1_worker import fixture_entrypoint; "
        f"fixture_entrypoint({str(folder)!r})",
    )
    tasks = runtime.connect_workers(
        api_key="fake-local-test", base_url="http://never-used.invalid",
        environment=os.environ, entrypoint=entrypoint,
        import_path=os.environ["PYTHONPATH"],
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
    return tasks.delegate_task(
        operation_id, "长期交代", "开始任务", repo_path, operation_id=operation_id,
        workspace=folder,
    )


def run_status(store, run_id, status):
    run = store.get_run(run_id)
    return run if run["status"] == status else None


def test_real_worker_and_shared_shell_return_to_secretary(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    calls = []

    class Secretary:
        def __init__(self):
            self.responses = self

        def create(self, **request):
            calls.append(request)
            if len(calls) == 1:
                return turn(call(
                    "delegate_task", title="跟进", description="长期范围",
                    message=_INITIAL_DOCS["docs/tasks/task-001.md"],
                    agents_md=_INITIAL_DOCS["AGENTS.md"], progress_md=_INITIAL_DOCS["PROGRESS.md"],
                ))
            text = "秘书已处理" if "run_result" in str(request["input"]) else "已登记"
            return turn(reply(text))

    with runtime_for(tmp_path, "prepared_shell", Secretary()) as (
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
        receipt = json.loads(calls[1]["input"][-1]["output"])
        assert receipt["status"] == "queued"
        assert receipt["workspace_path"] == receipt["task_dir"]
        assert Path(receipt["task_dir"]) == tmp_path / "tasks" / task["task_id"]
        successor = tasks.send_worker_message(task["task_id"], "继续", operation_id="continue")
        assert successor["sub_id"] == task["sub_id"] and successor["run_id"] != run_id
        assert tasks.send_worker_message(
            task["task_id"], "继续", operation_id="continue",
        )["run_id"] == successor["run_id"]
        wait_for(lambda: run_status(store, successor["run_id"], "completed"))
        assert len(list((tmp_path / "workers").glob("*.jsonl"))) == 1


def test_before_and_after_final_boundary_use_actual_worker(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    real_reap = V1WorkerSupervisor._reap_worker

    def blocked_reap(process):
        entered.set()
        assert release.wait(12)
        real_reap(process)

    monkeypatch.setattr(V1WorkerSupervisor, "_reap_worker", staticmethod(blocked_reap))
    with runtime_for(tmp_path, "hold_final") as (store, tasks, runtime, replies, view):
        first = delegate(tasks, tmp_path)
        run_id = first["run_id"]
        try:
            wait_for(lambda: (tmp_path / f"{run_id}.barrier").exists())
            runtime.submit("后台运行时可聊天", view)
            assert replies.get(timeout=8) == "在线"
            early = tasks.send_worker_message(first["task_id"], "中途追加", operation_id="a")
            assert early["run_id"] == run_id
            (tmp_path / f"{run_id}.release").touch()
            assert entered.wait(12)
            assert store.get_run(run_id)["final_response"] == "已看到中途追加"
            late = tasks.send_worker_message(first["task_id"], "收尾后追加", operation_id="b")
            assert late["run_id"] != run_id and store.get_run(late["run_id"])["status"] == "queued"
            (tmp_path / f"{late['run_id']}.release").touch()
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
        receipt = delegate(tasks, tmp_path, repo_path=str(external) if external else None)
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
        progress = tasks.get_task(receipt["task_id"])["progress_document"]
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
        )
        folder = Path(queued["task_dir"])
        (folder / "AGENTS.md").write_text("已有规则")
        (folder / "PROGRESS.md").unlink()
        (folder / "docs/tasks/task-001.md").unlink()
        with store._write() as db:
            db.execute("UPDATE tasks SET repo_path=NULL,repo_key=NULL WHERE task_id=?",
                       (queued["task_id"],))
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
    from palbot.worker_shell import group_alive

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
