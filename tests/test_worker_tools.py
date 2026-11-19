import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from openai.types.responses import ResponseFunctionToolCall

from palbot.agent import agent_loop, run_tool
from palbot.tool_context import ToolContext, WorkerApprovalPending, WorkerToolHooks
from tests.test_runtime import reply, turn


def call(name, call_id="one", **params):
    return ResponseFunctionToolCall(
        type="function_call", call_id=call_id, name=name, arguments=json.dumps(params),
    )


def worker_for(tmp_path, **options):
    path = tmp_path / "tasks" / "task"
    path.mkdir(parents=True, exist_ok=True)
    return ToolContext("task", "sub", "run", path, "policy-1", **options)


def test_worker_model_tools_and_execution_use_same_role_boundary(tmp_path, shell_jobs):
    worker = worker_for(tmp_path)
    requests = []
    reports = []
    forbidden = [
        call("send_user_message", "send", text="禁止投递"),
        call("send_user_file", "file", path="report.txt"),
        call("delegate_task", "delegate", title="别人的事", goal="禁止派工"),
        call("get_task", "get", task_id="other"),
        call("report_to_secretary", "forged", kind="note", text="hi", task_id="other"),
    ]

    def create(**kwargs):
        requests.append(kwargs)
        names = {tool["name"] for tool in kwargs["tools"]}
        assert names == {"read_file", "write_file", "edit_file", "run_shell", "job_list",
                         "job_output", "job_kill", "report_to_secretary"}
        if len(requests) == 1:
            return turn(*forbidden, call("report_to_secretary", "own", kind="note", text="hi"))
        results = [item for item in kwargs["input"] if item["type"] == "function_call_output"]
        assert [item["call_id"] for item in results] == [
            "send", "file", "delegate", "get", "forged", "own",
        ]
        assert all("权限拒绝" in item["output"] for item in results[:4])
        assert "artifact_refs" in results[4]["output"]
        return turn(reply("已记录"))

    def report(context, call_id, data):
        reports.append((context.owner, call_id, data))
        return {"reported": True}

    result = agent_loop(
        SimpleNamespace(responses=SimpleNamespace(create=create)), "fake", [], lambda _: None,
        lambda *_: None, lambda _: None, jobs=shell_jobs, cache_key="worker",
        drain_steer=list, worker=worker, worker_hooks=WorkerToolHooks(report=report),
    )
    assert result == "已记录"
    assert reports == [(worker.owner, "own", {"kind": "note", "text": "hi"})]
    assert "未知工具" in run_tool(call("report_to_secretary"), jobs=shell_jobs)


def test_worker_file_tools_reject_paths_outside_task_and_readonly_sources(tmp_path, shell_jobs):
    repo = tmp_path / "repo"
    repo.mkdir()
    control = repo / "main.jsonl"
    control.write_text("hidden")
    db = repo / "tasks.sqlite"
    db.write_text("hidden")
    attachment = repo / "photo.txt"
    attachment.write_text("attachment")
    skills = tmp_path / "skills"
    skills.mkdir()
    skill = skills / "SKILL.md"
    skill.write_text("skill")
    worker = worker_for(tmp_path, repo_path=repo, attachment_paths=(attachment,),
                        protected_paths=(control, db), skills_dir=skills)
    sibling = worker.task_dir.parent / "other"
    sibling.mkdir()
    outside = sibling / "report.txt"
    outside.write_text("outside")
    (repo / "shortcut").symlink_to(outside)

    def invoke(name, **params):
        return run_tool(call(name, **params), worker=worker, jobs=shell_jobs)

    for path in (control, db, outside, repo / "shortcut"):
        assert "权限拒绝" in invoke("read_file", path=str(path))
        assert "权限拒绝" in invoke("write_file", path=str(path), content="bad")
    assert invoke("read_file", path=str(attachment)) == "attachment"
    assert invoke("read_file", path=str(skill)) == "skill"
    for path in (attachment, skill):
        assert "只读" in invoke("write_file", path=str(path), content="bad")
    assert "已写入" in invoke("write_file", path="result.txt", content="repo")
    own_note = worker.task_dir / "note.txt"
    assert "已写入" in invoke("write_file", path=str(own_note), content="note")
    assert "已修改" in invoke("edit_file", path=str(own_note), old_text="note", new_text="new")
    assert own_note.read_text() == "new" and (repo / "result.txt").read_text() == "repo"
    assert "权限拒绝" in invoke("write_file", path=".env", content="fake")


def test_current_policy_can_tighten_and_pending_approval_ends_tool_batch(tmp_path, shell_jobs):
    worker = worker_for(tmp_path)
    saved = []
    observed = []
    requests = []

    def authorize(context, call_id, operation, needs_approval):
        observed.append((context, call_id, operation, needs_approval))
        return "approval-1"

    def create(**kwargs):
        requests.append(kwargs)
        return turn(
            call("write_file", "first", path="one.txt", content="one"),
            call("write_file", "second", path="two.txt", content="two"),
        )

    hooks = WorkerToolHooks(
        authorize=authorize,
        current_context=lambda original: replace(
            original, permission_mode="manual", policy_revision="policy-2",
        ),
    )
    with pytest.raises(WorkerApprovalPending, match="approval-1"):
        agent_loop(
            SimpleNamespace(responses=SimpleNamespace(create=create)), "fake", [], saved.append,
            lambda *_: None, lambda _: None, jobs=shell_jobs, cache_key="worker",
            drain_steer=list, worker=worker, worker_hooks=hooks,
        )
    assert len(requests) == 1 and len(observed) == 1
    context, call_id, operation, needs_approval = observed[0]
    assert context.policy_revision == "policy-2" and needs_approval and call_id == "first"
    assert operation.arguments == {"path": str(worker.task_dir / "one.txt"), "content": "one"}
    assert not (worker.task_dir / "one.txt").exists()
    assert not (worker.task_dir / "two.txt").exists()
    outputs = [item for item in saved if item["type"] == "function_call_output"]
    assert [item["call_id"] for item in outputs] == ["first", "second"]
    assert "approval-1" in outputs[0]["output"] and "未执行" in outputs[1]["output"]


def test_report_effect_hook_defers_unstarted_delivery_and_review(tmp_path, shell_jobs):
    worker = worker_for(tmp_path)
    observed = []
    hooks = WorkerToolHooks(
        report=lambda *_: pytest.fail("过期要求不得发出交付"),
        before_effect=lambda context, operation: observed.append((context, operation)) or False,
    )
    result = run_tool(call("report_to_secretary", kind="delivery", text="旧要求的结果"),
                      jobs=shell_jobs, worker=worker, worker_hooks=hooks)
    assert "待重判" in result and observed[0][0] == worker
