"""Worker 正式报告前的新要求门禁及同一批工具的结果配对。"""

import base64
import os
import sys
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from PIL import Image

from palbot.session import load_history
from tests.test_runtime import turn
from tests.test_task_tools import call
from tests.test_worker_e2e import components

__all__ = ["components"]


def fake_effect_worker():
    from palbot.worker_main import main

    root = Path(sys.argv[1])
    rounds = 0

    def create(**request):
        nonlocal rounds
        rounds += 1
        if rounds == 1:
            return turn(
                call("read_file", "read", path="seed.txt"),
                call("write_file", "prepare", path="prepared.txt", content="准备完成"),
                call("report_to_secretary", "stale", kind="delivery", text="旧要求的交付"),
                call("write_file", "skip", path="should-not-exist", content="旧动作"),
            )
        assert rounds == 2
        data = request["input"]
        images = [part["image_url"] for item in data if isinstance(item.get("content"), list)
                  for part in item["content"] if part.get("type") == "input_image"]
        assert images == [
            "data:image/png;base64," + base64.b64encode((root / name).read_bytes()).decode()
            for name in ("one.png", "two.png")
        ]
        assert "配图用第二张" in str(data) and "分开保存正文" in str(data)
        assert "有新要求待重判" in str(data)
        return turn(call("report_to_secretary", "fresh", kind="delivery", text="新要求的交付"))

    main(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5],
         lambda: SimpleNamespace(responses=SimpleNamespace(create=create)))


@pytest.mark.parametrize("edge", ["before_read", "before_commit", "continue_before_commit"])
def test_new_material_before_outward_work_pauses_batch(components, tmp_path, monkeypatch, edge):
    tasks, supervisor, dispatch = components
    dispatch.entrypoint = (
        "-c", "from tests.test_worker_effect_boundary import fake_effect_worker; "
        "fake_effect_worker()",
        str(tmp_path),
    )
    dispatch.import_path = os.pathsep.join((os.getcwd(), os.environ["PYTHONPATH"]))
    task = tasks.delegate_task(
        session_path=tmp_path / "main.jsonl", call_id="draft", workspace=tmp_path,
        title="稿件", goal="写一份稿件",
    )
    tid = task["task_id"]
    work = Path(tasks.get_task(tid)["task_dir"])
    work.mkdir(parents=True)
    (work / "seed.txt").write_text("可完成的读取")
    pictures = (tmp_path / "one.png", tmp_path / "two.png")
    for path, color in zip(pictures, ("green", "blue"), strict=True):
        Image.new("RGB", (8, 8), color).save(path)
    entered, release = Event(), Event()
    original_progress = supervisor._progress
    original_commit = tasks.artifacts.commit_run_report

    def at_read(stage, label=None, **extra):
        if edge == "before_read" and label == "read_file":
            entered.set()
            assert release.wait(5)
        return original_progress(stage, label, **extra)

    def at_commit(*args, **kwargs):
        if edge != "before_read" and kwargs["text"] == "旧要求的交付":
            entered.set()
            assert release.wait(5)
        return original_commit(*args, **kwargs)

    monkeypatch.setattr(supervisor, "_progress", at_read)
    monkeypatch.setattr(tasks.artifacts, "commit_run_report", at_commit)
    try:
        dispatch.schedule_one()
        assert entered.wait(5), supervisor.snapshot()
        action = "continue" if edge == "continue_before_commit" else "message"
        tasks.control_task(tid, action, intent_id="one", message="配图用第二张",
                           attachments=tuple(map(str, pictures)))
        tasks.control_task(tid, "message", intent_id="two", message="分开保存正文")
        assert tasks.get_task(tid)["deliveries"] == []
    finally:
        release.set()
    assert supervisor.finished.wait(8), supervisor.snapshot()
    result = tasks.get_task(tid)
    (delivery,) = result["deliveries"]
    assert delivery["text"] == "新要求的交付" and delivery["requirement_revision"] == 3
    assert (work / "prepared.txt").read_text() == "准备完成"
    assert not (work / "should-not-exist").exists()
    history = load_history(supervisor.root / f"{task['sub_id']}.jsonl")
    assert [item["call_id"] for item in history if item.get("type") == "function_call"] == [
        item["call_id"] for item in history if item.get("type") == "function_call_output"
    ]
    outputs = {item["call_id"]: item["output"] for item in history
               if item.get("type") == "function_call_output"}
    assert "可完成的读取" in outputs["read"]
    assert "有新要求待重判" in outputs["stale"] and "尚未执行" in outputs["skip"]
    first, second = (tasks.messages.receipt(f"task-control:{n}") for n in ("one", "two"))
    assert first["sequence"] < second["sequence"]
    assert first["handled"] and second["handled"]
    assert result["run_id"] == task["run_id"] and result["execution"] == "ended"
    assert first["attempts"][0]["source_message_ids"][-2:] == [
        "task-control:one", "task-control:two",
    ]
