"""检查真实请求装配中的工具契约和秘书指引。"""

import json
import posixpath
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from httpx2 import Request, Response
from openai import BadRequestError

from palbot.context.session import append_items, load_history
from palbot.core.agent import agent_loop, run_tool
from palbot.tasks.coordinator import V1TaskCoordinator
from palbot.tasks.task_store import V1TaskStore
from palbot.tooling.tool_context import ToolContext
from palbot.tooling.tools import TOOLS, V1_TASK_TOOL_NAMES, V1_WORKER_TOOLS
from tests.test_agent import FakeClient
from tests.test_runtime import turn
from tests.test_v1_runtime import answer
from tests.test_worker_tools import call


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
    schemas = {tool["name"]: tool for tool in request["tools"]
               if tool["name"] in V1_TASK_TOOL_NAMES}
    expected = {
        "delegate_task": (
            {"title": "短名称", "description": "长期目标", "message": "首班"},
            {
                "repo_path": ("string", "省略时分配新目录"),
                "agents_md": ("string", "原样写入 AGENTS.md"),
                "progress_md": ("string", "原样写入 PROGRESS.md"),
                "task_md": ("string", "原样写入 docs/tasks/task-001.md"),
            },
        ),
        "update_task": ({"task_id": "长期任务"}, {
            "title": ("string", "省略时保留原值"),
            "description": ("string", "省略时保留原值"),
        }),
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
    assert sum(len(tool["parameters"]["properties"]) for tool in schemas.values()) == 19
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
    assert "近期后台任务：" not in workflow
    assert "先用 send_user_message 具体说明已收到和下一步" in workflow
    delivery = next(tool for tool in request["tools"] if tool["name"] == "send_user_message")
    assert delivery["parameters"]["required"] == ["text"]
    for wording in ("下一步查什么", "空泛", "未送达", "历史只保留工具调用和结果"):
        assert wording in delivery["description"]
    assert "用 update_task 修改已有任务的标题或说明" in workflow
    assert "列表和查询立即可见" in schemas["update_task"]["description"]
    assert "新独立目标用 delegate_task" in workflow and "缺少 ID 才用 list_tasks" in workflow
    assert "用 send_worker_message 授权续做" in workflow
    assert "Worker 在原工作目录继续" in workflow
    assert "「先记下，别动」只留在会话" in workflow
    assert "queued 表示已受理排队，running 才表示已开工" in workflow
    assert "stopping 是已请求停止" in workflow and "等确认停写才说停完" in workflow
    assert "completed 的正文也可能在求助" in workflow and "结合正文和证据" in workflow
    assert "ID 从实际工具结果取得" in workflow and "用户授权以真实用户输入为准" in workflow
    assert "初始进度 progress_md 和完整首卡 task_md" in workflow
    assert "明确使用已有目录时传 repo_path" in workflow
    assert "必须省略三个初始化字段，空串也不能传" in workflow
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
    assert "source=reasoning_summary" in schemas["get_task"]["description"]
    assert "不含隐藏推理和加密内容" in schemas["get_task"]["description"]
    assert "公开推理摘要，视作有界进度线索" in workflow
    for name in ("read_file", "write_file", "edit_file", "run_shell"):
        fields = schema_by_name[name]["parameters"]["properties"]
        field = fields["command" if name == "run_shell" else "path"]["description"]
        assert "工作区" in field
    for name in ("delegate_task", "send_worker_message", "get_task"):
        assert "workspace_path 是实际工作目录" in schemas[name]["description"]
    assert "只用作启动 prompt 和首条指令" in (
        schemas["delegate_task"]["parameters"]["properties"]["message"]["description"]
    )
    for field in ("agents_md", "progress_md", "task_md"):
        description = schemas["delegate_task"]["parameters"]["properties"][field]["description"]
        assert "新环境必填非空白" in description and "已有目录必须省略" in description
    for name in ("delegate_task", "get_task"):
        assert "initial_documents" in schemas[name]["description"]
    assert "next_offset 为 null" in schemas["list_tasks"]["description"]
    assert "只有排队班时，两种取值都取消该班" in (
        schemas["stop_task_run"]["parameters"]["properties"]["cancel_queued"]["description"]
    )


def test_official_delegate_examples_match_the_model_instructions(
    task_coordinator, shell_jobs, tmp_path,
):
    request = request_from(FakeClient([answer("收到")]), shell_jobs, tasks=task_coordinator)
    parts = re.split(r"^#### (?:例[ABC]|反例D)：", request["instructions"], flags=re.M)
    _, new, existing, correction, forbidden = parts
    [new_args], [existing_args], [incomplete_args, corrected_args], [forbidden_args] = [
        [json.loads(block) for block in re.findall(r"```json\n(.*?)```", part, flags=re.S)]
        for part in (new, existing, correction, forbidden)
    ]
    assert new_args == corrected_args
    files = {
        "AGENTS.md": "agents_md", "PROGRESS.md": "progress_md", "docs/tasks/task-001.md": "task_md",
    }
    documents = dict(zip(files, re.findall(r"```markdown\n(.*?)```", new, flags=re.S), strict=True))
    required = {"title", "description", "message"}
    assert new_args.keys() == required | set(files.values())
    assert existing_args.keys() == required | {"repo_path"}
    assert incomplete_args["repo_path"] == incomplete_args["agents_md"] == (
        incomplete_args["progress_md"]
    ) == ""
    assert "task_md" not in incomplete_args
    assert forbidden_args == (existing_args | {"task_md": ""})
    assert "省略 task_md" in forbidden
    expected_links = {
        "AGENTS.md": {"PROGRESS.md", "docs/tasks/task-001.md"},
        "PROGRESS.md": {"docs/tasks/task-001.md"},
        "docs/tasks/task-001.md": {"AGENTS.md", "PROGRESS.md"},
    }
    for filename, field in files.items():
        document = documents[filename]
        assert new_args[field] == document
        links = re.findall(r"\[[^\]]+\]\(([^)]+)\)", document)
        assert links
        linked_files = {posixpath.normpath(posixpath.join(posixpath.dirname(filename), link))
                        for link in links}
        assert linked_files == expected_links[filename]

    agents, progress, card = documents.values()
    _, metadata, card_body = card.split("---\n", 2)
    frontmatter = yaml.safe_load(metadata)
    assert frontmatter.keys() == {"id", "title", "status", "depends_on", "created"}
    assert frontmatter["id"] == "task-001" and isinstance(frontmatter["title"], str)
    assert frontmatter["title"].strip() and frontmatter["depends_on"] == []
    assert type(frontmatter["created"]) is date and frontmatter["status"] == "todo"
    card_link = f"[{frontmatter['id']}](docs/tasks/{frontmatter['id']}.md)"
    assert f"当前卡为 {card_link}，状态{frontmatter['status']}" in progress
    assert f"| {card_link} | {frontmatter['status']} |" in progress
    assert "尚未开始执行" in progress and "尚未生成" in progress
    assert "计划产出" in progress and "ARCHIVE_PLAN.md" in progress
    assert set(re.findall(r"^## (.+)", progress, flags=re.M)) == {
        "当前焦点", "任务索引", "已知情况与下一步", "阻碍与待确认", "产物与验收记录",
    }
    assert "静态工作约定" in agents and "当前进度只记在" in agents
    assert "每次接手先读本文件，再读PROGRESS.md中的当前任务卡" in agents
    assert "从todo改为doing" in agents
    assert (
        "开始前先读 [AGENTS.md](../../AGENTS.md) 和 [PROGRESS.md](../../PROGRESS.md)" in card_body
    )
    assert set(re.findall(r"^## (.+)", card_body, flags=re.M)) == {
        "为什么做", "参考资料与依据", "如何做", "要创建或修改的文件",
        "验收标准", "不要做的事", "备注",
    }
    checks = re.findall(r"^- \[([ xX])\] .+", card_body, flags=re.M)
    assert checks and set(checks) == {" "}
    message = new_args["message"]
    assert all(path in message for path in files) and message != card

    def dispatch(call_id, args):
        item = SimpleNamespace(
            name="delegate_task", call_id=call_id, arguments=json.dumps(args, ensure_ascii=False),
        )
        return run_tool(item, jobs=None, tasks=task_coordinator, operation_id=call_id)

    assert "新环境启动材料不完整" in dispatch("new", incomplete_args)
    receipt = json.loads(dispatch("new", corrected_args))
    assert receipt["status"] == "queued"
    for name, text in documents.items():
        assert (Path(receipt["workspace_path"]) / name).read_bytes() == text.encode()
    external = str(tmp_path / "chosen")
    Path(external).mkdir()
    assert "请省略 task_md" in dispatch("existing", forbidden_args | {"repo_path": external})
    accepted = json.loads(dispatch("existing", existing_args | {"repo_path": external}))
    assert accepted["workspace_path"] == external and accepted["initial_documents"] == {}
    assert not list(Path(external).iterdir())
    with task_coordinator.store._database() as db:
        row = db.execute(
            "SELECT content FROM agent_messages WHERE message_id=?", (receipt["message_id"],),
        ).fetchone()
    assert json.loads(row["content"]) == {"text": message}


def recent_rows(request):
    marker = "近期后台任务："
    if marker not in request["instructions"]:
        return []
    lines = request["instructions"].split(marker, 1)[1].splitlines()[1:]
    return [json.loads(line) for line in lines]


def test_secretary_requests_show_five_tasks_by_activity_with_actual_run_states(
    task_coordinator, shell_jobs, tmp_path,
):
    store = task_coordinator.store
    long = "  查阅\n 两份\t材料 " + "甲" * 100 + "尾端标记"
    receipts = [store.delegate(
        operation_id=f"t{i}", title=f"任务{i}", description=long if i == 0 else "对照说明",
        message="开工", repo_path=tmp_path,
    ) for i in range(5)]
    task_ids = [receipt["task_id"] for receipt in receipts]
    run_ids = [receipt["run_id"] for receipt in receipts]
    store.update_task(task_ids[0], operation_id="rename", title="新标题")
    with store._write() as db:
        db.execute("UPDATE agent_messages SET created_at='2000-01-01'")
        db.execute("UPDATE task_runs SET created_at='2000-01-01'")
        dates = [(f"2000-01-0{i + 1}", task_id) for i, task_id in enumerate(task_ids)]
        db.executemany("UPDATE tasks SET created_at=? WHERE task_id=?", dates)
        db.execute("UPDATE agent_messages SET created_at='2000-01-12' WHERE task_id=?",
                   (task_ids[0],))
        db.execute(
            "UPDATE task_runs SET status='starting',worker_stop_confirmed=0,created_at='2000-01-10'"
            " WHERE run_id=?", (run_ids[0],),
        )
        db.execute(
            "INSERT INTO task_runs(run_id,task_id,status,created_at)"
            " VALUES('successor',?,'queued','2000-01-11')", (task_ids[0],),
        )
        db.execute(
            "UPDATE task_runs SET status='failed',started_at='2000-01-03',finished_at='2000-01-10'"
            " WHERE run_id=?", (run_ids[1],),
        )
        db.execute("UPDATE task_runs SET created_at='2000-01-09' WHERE run_id=?", (run_ids[2],))
        db.execute(
            "UPDATE task_runs SET status='running',started_at='2000-01-08',worker_stop_confirmed=0"
            " WHERE run_id=?", (run_ids[3],),
        )
        db.execute(
            "INSERT INTO tasks(task_id,sub_id,title,description,task_dir,created_at)"
            " VALUES('no-run','sub-6','无班任务','对照说明',?,'2000-01-07')",
            (str(tmp_path / "t6"),),
        )
    request = request_from(FakeClient([answer("收到")]), shell_jobs, tasks=task_coordinator)
    rows = recent_rows(request)
    assert [row["task_id"] for row in rows] == task_ids[:4] + ["no-run"]
    assert [row["status"] for row in rows] == [
        "starting", "failed", "queued", "running", "尚无班次",
    ]
    assert set(rows[0]) == {"task_id", "title", "status", "description"}
    assert rows[0]["title"] == "新标题"
    normalized = " ".join(long.split())
    assert rows[0]["description"] == normalized[:80] + "…"
    assert "尾端标记" not in request["instructions"]
    worker = ToolContext("task", "sub", "run", tmp_path)
    worker_request = request_from(
        FakeClient([answer("结束")]), shell_jobs, tasks=task_coordinator, worker=worker,
    )
    assert not recent_rows(worker_request)
    assert "send_user_message" not in worker_request["instructions"]


def test_recent_tasks_refresh_for_tool_loop_and_retry_without_history_item(
    task_coordinator, shell_jobs, tmp_path,
):
    store = task_coordinator.store
    receipt = store.delegate(operation_id="initial", title="夹具任务", description="后续要查",
                             message="开工", repo_path=tmp_path)
    task_id, run_id = receipt["task_id"], receipt["run_id"]
    requests = []

    def create(**request):
        requests.append(request)
        if len(requests) == 1:
            store.claim_next_run(generation="fixture", nonce="refresh")
            assert store.mark_run_started(run_id, nonce="refresh", pid=100)
            return turn(call("get_task", task_id=task_id))
        if len(requests) == 2:
            assert store.request_stop(task_id)["status"] == "stopping"
            raise BadRequestError(
                "fixture",
                response=Response(400, request=Request("POST", "https://example.invalid")),
                body={"code": "invalid_encrypted_content"},
            )
        return turn()

    path = tmp_path / "secretary.jsonl"
    history = [{"role": "user", "content": "汇总进展"}]
    append_items(path, history)
    agent_loop(
        SimpleNamespace(responses=SimpleNamespace(create=create)), "fake", history,
        lambda item: append_items(path, [item]), lambda *_: None, lambda _: None,
        cache_key="fixture", jobs=shell_jobs, drain_steer=list, tasks=task_coordinator,
    )
    assert [recent_rows(request)[0]["status"] for request in requests] == [
        "queued", "running", "stopping",
    ]
    assert json.loads(requests[1]["input"][-1]["output"])["active_run"]["status"] == "running"
    assert "近期后台任务：" not in path.read_text()
    saved = load_history(path, durable=True)
    assert [item["content"] for item in saved if item.get("role") == "user"] == ["汇总进展"]
    assert not any(item.get("role") == "assistant" for item in saved)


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
    assert "update_task" not in {tool["name"] for tool in request["tools"]}
    assert "新独立目标用 delegate_task" not in request["instructions"]
    assert "#### 例A" not in request["instructions"]
    assert "补不冲突的材料" not in request["instructions"]
    assert "history_path" not in request["instructions"]
    assert all("history_path" not in tool["description"] for tool in request["tools"])
    if is_worker:
        assert "你是长期 Worker" in request["instructions"]
        assert "缺少文档时按本轮要求工作" in request["instructions"]
        assert "用户授权以真实用户输入为准" not in request["instructions"]
