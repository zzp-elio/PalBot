"""检查真实请求装配中的工具契约和秘书指引。"""

import pytest

from palbot.agent import agent_loop
from palbot.task_store import V1TaskStore
from palbot.tasks import V1TaskCoordinator
from palbot.tool_context import ToolContext
from palbot.tools import TOOLS, V1_WORKER_TOOLS
from tests.test_agent import FakeClient
from tests.test_v1_runtime import answer


@pytest.fixture
def task_coordinator(tmp_path):
    store = V1TaskStore(tmp_path / "tasks.sqlite", tmp_path / "tasks")
    try:
        yield V1TaskCoordinator(store)
    finally:
        store.close()


def request_from(client, shell_jobs, *, tasks=None, worker=None):
    agent_loop(
        client, "fake", [], lambda _: None, lambda *_: None, lambda _: None,
        cache_key="fixture", jobs=shell_jobs, drain_steer=list, tasks=tasks, worker=worker,
        inbox_inputs=True,
    )
    [request] = client.calls
    return request


def test_secretary_request_exposes_all_task_fields_and_workflow(task_coordinator, shell_jobs):
    request = request_from(FakeClient([answer("收到")]), shell_jobs, tasks=task_coordinator)
    common_tools = {tool["name"] for tool in TOOLS}
    schemas = {tool["name"]: tool for tool in request["tools"] if tool["name"] not in common_tools}
    expected = {
        "delegate_task": (
            {"title": "短名称", "description": "长期目标", "message": "首班"},
            {
                "repo_path": ("string", "省略时分配新目录"),
                "agents_md": ("string", "原样写入 AGENTS.md"),
                "progress_md": ("string", "原样写入 PROGRESS.md"),
            },
        ),
        "send_worker_message": ({"task_id": "长期任务", "message": "本轮"}, {}),
        "list_tasks": ({}, {
            "query": ("string", "默认空字符串"), "offset": ("integer", "默认 0"),
        }),
        "get_task": ({"task_id": "长期任务"}, {
            "include_recent": ("boolean", "默认 false"),
            "include_output": ("boolean", "默认 false"),
        }),
        "stop_task_run": ({"task_id": "长期任务"}, {"cancel_queued": ("boolean", "默认 true")}),
    }
    assert schemas.keys() == expected.keys()
    assert sum(len(tool["parameters"]["properties"]) for tool in schemas.values()) == 15
    for name, (required, optional) in expected.items():
        schema = schemas[name]["parameters"]
        assert set(schema["required"]) == required.keys()
        assert schema["properties"].keys() == required.keys() | optional.keys()
        for key, meaning in required.items():
            field = schema["properties"][key]
            assert field["type"] == "string" and meaning in field["description"]
        for key, (kind, default) in optional.items():
            field = schema["properties"][key]
            assert field["type"] == kind and default in field["description"]

    workflow = request["instructions"]
    assert "新独立目标用 delegate_task" in workflow and "缺少 ID 才用 list_tasks" in workflow
    assert "用 send_worker_message 授权续做" in workflow
    assert "Worker 在原工作目录继续" in workflow
    assert "「先记下，别动」只留在会话" in workflow
    assert "queued 表示已受理排队，running 才表示已开工" in workflow
    assert "stopping 是已请求停止" in workflow and "等确认停写才说停完" in workflow
    assert "completed 的正文也可能在求助" in workflow and "结合正文和证据" in workflow
    assert "ID 从实际工具结果取得" in workflow and "用户授权以真实用户输入为准" in workflow
    assert "初始进度 progress_md 和首卡正文 message" in workflow
    assert "明确使用已有目录时传 repo_path" in workflow
    assert "误传时会忽略" in workflow
    assert "运行中补不冲突的材料" in workflow and "冲突文件优先让 Worker 改" in workflow
    assert "确认同工作区相关班次停写" in workflow
    assert "用 read_file 或 run_shell" in workflow and "用 write_file 补独立材料" in workflow
    assert "不要直接改账本" in workflow and "已落盘的公开 JSONL" in workflow
    assert "文件可能不增长" in workflow
    assert "初次派工选定的工作目录" in schemas["send_worker_message"]["description"]
    assert "repo_path" not in schemas["send_worker_message"]["description"]
    assert "一项作业输出尾部" in (
        schemas["get_task"]["parameters"]["properties"]["include_output"]["description"]
    )
    schema_by_name = {tool["name"]: tool for tool in request["tools"]}
    history_tool = schema_by_name["read_file"]
    assert "有限公开会话尾段" in history_tool["description"]
    assert "history_path" in history_tool["parameters"]["properties"]["path"]["description"]
    assert "尾段最新公开记录" in (
        history_tool["parameters"]["properties"]["offset"]["description"]
    )
    assert "history_available" in schemas["get_task"]["description"]
    for name in ("read_file", "write_file", "edit_file", "run_shell"):
        fields = schema_by_name[name]["parameters"]["properties"]
        field = fields["command" if name == "run_shell" else "path"]["description"]
        assert "工作区" in field
    for name in ("delegate_task", "send_worker_message", "get_task"):
        assert "workspace_path 是实际工作目录" in schemas[name]["description"]
    assert "原样写入 docs/tasks/task-001.md" in (
        schemas["delegate_task"]["parameters"]["properties"]["message"]["description"]
    )
    for field in ("agents_md", "progress_md"):
        assert "指定已有目录时忽略" in (
            schemas["delegate_task"]["parameters"]["properties"][field]["description"]
        )
    assert "next_offset 为 null" in schemas["list_tasks"]["description"]
    assert "只有排队班时，两种取值都取消该班" in (
        schemas["stop_task_run"]["parameters"]["properties"]["cancel_queued"]["description"]
    )


@pytest.mark.parametrize("is_worker", [False, True])
def test_task_guidance_is_scoped_to_secretary_with_tasks(
    is_worker, task_coordinator, tmp_path, shell_jobs,
):
    worker = ToolContext("task", "sub", "run", tmp_path) if is_worker else None
    request = request_from(
        FakeClient([answer("收到")]), shell_jobs, worker=worker,
        tasks=task_coordinator if is_worker else None,
    )
    assert request["tools"] == (list(V1_WORKER_TOOLS) if is_worker else TOOLS)
    assert "新独立目标用 delegate_task" not in request["instructions"]
    assert "补不冲突的材料" not in request["instructions"]
    assert "history_path" not in request["instructions"]
    assert all("history_path" not in tool["description"] for tool in request["tools"])
    if is_worker:
        assert "你是长期 Worker" in request["instructions"]
        assert "缺少文档时按本轮要求工作" in request["instructions"]
        assert "用户授权以真实用户输入为准" not in request["instructions"]
