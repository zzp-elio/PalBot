"""共用 Shell 管理器的实际进程、输出归属和终结事件。"""

import os
import shlex
import time
from pathlib import Path

from palbot.tasks.jobs import JobUnavailable, SharedShellJobs
from palbot.tasks.task_messages import AgentInbox
from palbot.tasks.worker_shell import group_alive
from palbot.tooling import tools
from palbot.tooling.tool_context import JobOwner
from tests.test_v1_worker import delegate, run_status, runtime_for, wait_for


def wait_command(flag: Path, output: str) -> str:
    path = shlex.quote(str(flag))
    return f"while [ ! -e {path} ]; do sleep 0.05; done; printf {shlex.quote(output)}"


def job_rows(store):
    with store._database() as db:
        return [dict(row) for row in db.execute("SELECT * FROM shell_jobs ORDER BY rowid")]


def test_shared_backend_events_return_to_original_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    with runtime_for(tmp_path, "waiting") as (store, tasks, runtime, _replies, _view):
        assert isinstance(runtime.jobs, SharedShellJobs)
        task = delegate(tasks, tmp_path)
        run_id = task["run_id"]
        worker = wait_for(lambda: next(
            (job for job in job_rows(store) if job["run_id"] == run_id and job["background"]),
            None,
        ))
        secretary = tools.run_shell(
            wait_command(tmp_path / "release-secretary", "秘书后台结束"),
            jobs=runtime.jobs, background=True,
        )
        assert secretary.outcome == "background"
        secretary_row = next(job for job in job_rows(store) if job["run_id"] is None)
        assert secretary_row["job_id"] != worker["job_id"]
        assert job_rows(store)[0]["owner_agent_id"] == f"worker:{task['sub_id']}"
        assert "未找到" in runtime.jobs.output(worker["job_id"])
        owner = JobOwner(task["task_id"], task["sub_id"], run_id)
        try:
            runtime.jobs.stop(secretary_row["job_id"], owner=owner)
        except JobUnavailable:
            pass
        else:
            raise AssertionError("Worker Shell 停止跨越了属主")
        requests = tmp_path / f"{run_id}.requests"
        wait_for(lambda: len(requests.read_text().splitlines()) >= 3)
        time.sleep(0.32)
        assert len(requests.read_text().splitlines()) == 3
        (tmp_path / "release-job").touch()
        (tmp_path / "release-secretary").touch()
        run = wait_for(lambda: run_status(store, run_id, "completed"))
        assert run["final_response"] == "已结合后台结果"
        wait_for(lambda: all(job["status"] == "completed" for job in job_rows(store)))
        with store._database() as db:
            rows = [dict(row) for row in db.execute(
                "SELECT * FROM agent_messages WHERE kind='job_result' ORDER BY message_id",
            )]
        assert len(rows) == 2
        assert {row["recipient_id"] for row in rows} == {"secretary", worker["owner_agent_id"]}
        assert {row["run_id"] for row in rows} == {None, run_id}
        assert not any(group_alive(job["pgid"]) for job in job_rows(store))


def test_guard_keeps_slot_after_command_leader_exits_and_stop_reaps(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    flag = tmp_path / "started"
    with runtime_for(tmp_path, "shell") as (store, _tasks, runtime, _replies, _view):
        command = (
            f"( printf 'running' > {shlex.quote(str(flag))}; "
            f"{wait_command(tmp_path / 'release', 'later')} ) & exit 0"
        )
        result = tools.run_shell(command, jobs=runtime.jobs, background=True)
        assert result.outcome == "background"
        wait_for(flag.exists)
        [job] = job_rows(store)
        assert job["status"] == "running" and group_alive(job["pgid"])
        assert "完成" not in runtime.jobs.list_jobs()
        runtime.jobs.stop(job["job_id"])
        wait_for(lambda: not group_alive(job["pgid"]))
        assert job_rows(store)[0]["status"] == "stopped"
        assert len([m for m in AgentInbox(store).pending() if m.kind == "job_result"]) <= 1


def test_output_tail_is_bounded_redacted_and_checks_replacement(tmp_path):
    with runtime_for(tmp_path, "waiting") as (store, tasks, _runtime, _replies, _view):
        task = delegate(tasks, tmp_path)
        run_id = task["run_id"]
        job = wait_for(lambda: next(
            (row for row in job_rows(store) if row["run_id"] == run_id and row["background"]),
            None,
        ))
        path = Path(job["output_path"])
        try:
            # 测试进度尾读，不依赖真实密钥。
            with path.open("a") as f:
                f.write(("中文 " * 1000 + "\n") * 20 + "token=fake-tail-known\n最后一行\n")
            started = time.monotonic()
            live = tasks.get_task(task["task_id"], include_recent=True, include_output=True)
            assert time.monotonic() - started < 1
            text = live["live_progress"]["output"]["tail"]
            assert "最后一行" in text and "fake-tail-known" not in text
            assert len(text.encode()) <= 4096
            previous = path.with_suffix(".displaced")
            path.rename(previous)
            other = tmp_path / "other-output"
            other.write_text("另一个所有者的内容")
            path.symlink_to(other)
            live = tasks.get_task(task["task_id"], include_output=True)
            assert live["live_progress"]["output"]["tail"] is None
        finally:
            (tmp_path / "release-job").touch()
        wait_for(lambda: run_status(store, run_id, "completed"))
        past = tasks.get_task(task["task_id"], include_output=True)
        assert past["live_progress"] is None
        assert "当前 Run" in past["progress_document"]["content"]


def test_stop_worker_cleans_real_owned_group_before_releasing_run(tmp_path):
    with runtime_for(tmp_path, "waiting") as (store, tasks, _runtime, _replies, _view):
        task = delegate(tasks, tmp_path)
        run_id = task["run_id"]
        job = wait_for(lambda: next(
            (row for row in job_rows(store) if row["run_id"] == run_id and row["background"]),
            None,
        ))
        result = tasks.stop_task_run(task["task_id"])
        assert result["status"] == "stopping"
        stopped = wait_for(lambda: run_status(store, run_id, "stopped"))
        assert stopped["worker_stop_confirmed"] == 1
        assert not group_alive(job["pgid"])
        assert job_rows(store)[0]["status"] == "stopped"
        with store._database() as db:
            assert db.execute(
                "SELECT count(*) FROM agent_messages WHERE run_id=? AND kind='run_result'",
                (run_id,),
            ).fetchone()[0] == 1
        try:
            os.kill(job["pid"], 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError("作业看守尚未退出")


def test_foreground_result_and_immediate_background_event_are_exclusive(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    with runtime_for(tmp_path, "shell") as (store, _tasks, runtime, _replies, _view):
        front = tools.run_shell("printf '前台'", jobs=runtime.jobs)
        assert front.outcome == "ok" and "前台" in front.text
        assert job_rows(store) == []
        back = tools.run_shell("printf '立即结束'", jobs=runtime.jobs, background=True)
        assert back.outcome == "background"
        wait_for(lambda: any(row["status"] == "completed" for row in job_rows(store)))
        with store._database() as db:
            messages = db.execute(
                "SELECT content FROM agent_messages WHERE kind='job_result'",
            ).fetchall()
        assert len(messages) == 1 and "立即结束" in messages[0]["content"]


def test_late_job_exit_can_settle_unconfirmed_run_without_reopening_inbox(tmp_path):
    from palbot.tasks.task_store import V1TaskStore

    folder = tmp_path.resolve()
    store = V1TaskStore(folder / "v1.sqlite", folder / "tasks")
    receipt = store.delegate(
        operation_id="unconfirmed", title="调研", description="工作范围", message="开始",
        agents_md="保留作业归属", progress_md="等待执行", task_md="调研并说明作业结果",
    )
    run_id = receipt["run_id"]
    jobs = SharedShellJobs(store, lambda: None)
    try:
        store.claim_next_run(generation="prior-test", nonce="prior-test")
        store.note_unconfirmed(run_id, "模拟前次执行待核实")
        with store._write() as db:
            db.execute(
                "INSERT INTO shell_jobs (job_id,owner_agent_id,run_id,command,cwd,status,"
                " background,output_path) VALUES ('fixture',?,?,?,?, 'running',1,?)",
                (f"worker:{receipt['sub_id']}", run_id, "printf fixture", str(folder),
                 str(jobs.root / "fixture.log")),
            )
        assert jobs._settle_guard("fixture", 0)
        assert job_rows(store)[0]["status"] == "completed"
        store.settle_run(run_id, "failed", stop_confirmed=True, error_summary="确认旧班停写")
        with store._database() as db:
            assert [row[0] for row in db.execute(
                "SELECT kind FROM agent_messages WHERE run_id=? ORDER BY message_id", (run_id,),
            )] == ["instruction", "run_result"]
    finally:
        jobs.close()
        store.close()


def test_secretary_tools_dispatch_to_shared_background_manager(tmp_path, monkeypatch):
    import re

    from tests.test_runtime import reply, turn
    from tests.test_v1_worker import call

    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "turbo")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)

    class Secretary:
        def __init__(self):
            self.responses = self
            self.calls = 0

        def create(self, **request):
            self.calls += 1
            if self.calls == 1:
                return turn(call(
                    "run_shell", command=wait_command(tmp_path / "flag", "运行"), background=True,
                ))
            output = " ".join(str(item["output"]) for item in request["input"]
                              if item.get("type") == "function_call_output")
            if self.calls == 2:
                job = re.search(r"任务 #([0-9a-f]{32}) 已转后台", output)
                assert job
                return turn(call("job_kill", job_id=job[1]))
            assert "已停止任务" in output
            return turn(reply("秘书已停下作业"))

    with runtime_for(tmp_path, "shell", Secretary()) as (store, _tasks, runtime, replies, view):
        runtime.submit("启动并停止本地作业", view)
        assert replies.get(timeout=12) == "秘书已停下作业"
        [job] = job_rows(store)
        assert job["status"] == "stopped" and not group_alive(job["pgid"])
