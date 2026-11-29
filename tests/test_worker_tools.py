import json
from types import SimpleNamespace

from openai.types.responses import ResponseFunctionToolCall

from palbot.core.agent import agent_loop, run_tool
from palbot.tooling.tool_context import ToolContext
from palbot.tooling.tools import TOOLS, V1_TASK_TOOL_NAMES
from tests.test_runtime import reply, turn


def call(name, call_id="one", **params):
    return ResponseFunctionToolCall(
        type="function_call", call_id=call_id, name=name, arguments=json.dumps(params),
    )


def worker_for(tmp_path, **options):
    path = tmp_path / "tasks" / "task"
    path.mkdir(parents=True, exist_ok=True)
    return ToolContext("task", "sub", "run", path, **options)


def test_worker_model_tools_and_execution_use_same_role_boundary(tmp_path, shell_jobs):
    worker = worker_for(tmp_path)
    requests = []
    forbidden = [
        call("send_user_message", "send", text="禁止投递"),
        call("send_user_file", "file", path="report.txt"),
        call("delegate_task", "delegate", title="别人的事", goal="禁止派工"),
        call("get_task", "get", task_id="other"),
        call("update_task", "update", task_id="other", title="禁止改名"),
        call("report_to_secretary", "forged", kind="note", text="hi", task_id="other"),
        call("search_memory", "memory", query="隔离样例"),
    ]

    def create(**kwargs):
        requests.append(kwargs)
        names = {tool["name"] for tool in kwargs["tools"]}
        assert names == {"read_file", "write_file", "edit_file", "run_shell", "job_list",
                         "job_output", "job_kill", "web_search", "web_fetch", "spawn_subagent"}
        assert names.isdisjoint(V1_TASK_TOOL_NAMES)
        for name in ("web_search", "web_fetch"):
            worker_tool = next(tool for tool in kwargs["tools"] if tool["name"] == name)
            assert worker_tool is next(tool for tool in TOOLS if tool["name"] == name)
        assert "需要公开网页资料时可用 web_search 或 web_fetch" in kwargs["instructions"]
        if len(requests) == 1:
            return turn(*forbidden)
        results = [item for item in kwargs["input"] if item["type"] == "function_call_output"]
        assert [item["call_id"] for item in results] == [
            "send", "file", "delegate", "get", "update", "forged", "memory",
        ]
        assert all("权限拒绝" in item["output"] for item in results)
        return turn(reply("已记录"))

    result = agent_loop(
        SimpleNamespace(responses=SimpleNamespace(create=create)), "fake", [], lambda _: None,
        lambda *_: None, lambda _: None, jobs=shell_jobs, cache_key="worker",
        drain_steer=list, worker=worker,
    )
    assert result == "已记录"
    assert "未知工具" in run_tool(call("report_to_secretary"), jobs=shell_jobs)


def test_web_tools_respect_worker_policy_without_using_secretary_approval(
    tmp_path, shell_jobs, monkeypatch,
):
    from palbot.tooling import tools

    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    asked = []
    searched = []
    monkeypatch.setattr(
        tools, "_APPROVAL_HANDLER", lambda request: asked.append(request) or "reject",
    )

    def search(query, count):
        searched.append((query, count))
        return []

    worker = worker_for(tmp_path)
    assert worker.permission_mode == "turbo" and not worker.sandbox_terminal
    assert "未找到" in run_tool(call("web_search", query="公开资料"), worker=worker,
                                jobs=shell_jobs, search=search)
    assert searched == [("公开资料", tools.DEFAULT_SEARCH_RESULTS)] and not asked
    assert "权限拒绝" in run_tool(
        call("web_search", query="公开资料"), jobs=shell_jobs, search=search,
        worker=worker_for(tmp_path, permission_mode="manual"),
    )
    assert not asked
    assert "权限" in run_tool(call("web_search", query="公开资料"), jobs=shell_jobs, search=search)
    assert len(asked) == 1 and tools.get_permission_mode() == "default"
    assert searched == [("公开资料", tools.DEFAULT_SEARCH_RESULTS)]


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
    worker = worker_for(tmp_path, repo_path=repo,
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
    assert "只读" in invoke("write_file", path=str(skill), content="bad")
    assert "已写入" in invoke("write_file", path="result.txt", content="repo")
    own_note = worker.task_dir / "note.txt"
    assert "已写入" in invoke("write_file", path=str(own_note), content="note")
    assert "已修改" in invoke("edit_file", path=str(own_note), old_text="note", new_text="new")
    assert own_note.read_text() == "new" and (repo / "result.txt").read_text() == "repo"
    assert "权限拒绝" in invoke("write_file", path=".env", content="fake")
