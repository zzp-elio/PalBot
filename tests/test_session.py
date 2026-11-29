import json

import pytest

from palbot.context.session import append_items, load_history
from palbot.context.wire import build_input


def test_load_history_nonexistent(tmp_path):
    path = tmp_path / "main.jsonl"
    assert load_history(path) == []


def test_append_then_load(tmp_path):
    path = tmp_path / "main.jsonl"
    items = [
        {"role": "user", "content": "你好，我叫大炮", "input_source": "test"},
        {"role": "assistant", "content": "你好大炮，很高兴认识你！"},
    ]
    originals = [dict(item) for item in items]
    items[0]["recorded_at"] = "2026-11-14T00:00:00+00:00"
    append_items(path, items)
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    assert [entry["item"] for entry in entries] == originals
    assert [entry["ts"] for entry in entries] == [item["recorded_at"] for item in items]
    assert items[0]["recorded_at"] != "2026-11-14T00:00:00+00:00"
    assert load_history(path) == items


@pytest.mark.parametrize("ts", [None, "", "无效时间", 123])
def test_old_history_without_usable_timestamp_keeps_original_text(tmp_path, ts):
    path = tmp_path / "main.jsonl"
    direct = {"role": "user", "content": "直接保存的消息"}
    wrapped = {"role": "user", "content": "信封中的消息"}
    entry = {"type": "item", "item": wrapped}
    if ts is not None:
        entry["ts"] = ts
    path.write_text(f"{json.dumps(direct)}\n{json.dumps(entry)}\n", encoding="utf-8")

    history = load_history(path)
    assert build_input(history) == history == [direct, wrapped]


def test_restores_recorded_time_from_envelope(tmp_path):
    path = tmp_path / "main.jsonl"
    ts = "2026-11-15T10:31:59.123456+08:00"
    item = {"role": "user", "content": "重启前的原文"}
    path.write_text(json.dumps({"type": "item", "ts": ts, "item": item}) + "\n", encoding="utf-8")

    history = load_history(path)
    assert history == [dict(item, recorded_at=ts)]
    assert build_input(history) == [
        {"role": "user", "content": "[2026-11-15 10:31 UTC+08:00] 重启前的原文"},
    ]


def test_bad_json_line_skipped(tmp_path):
    path = tmp_path / "main.jsonl"
    items = [{"role": "user", "content": "第一条消息"}]
    append_items(path, items)
    with path.open("a", encoding="utf-8") as f:
        f.write('{"type": "item", "ts": "2026-11-05T00:00:00", "ite\n')
    assert load_history(path) == items


def test_unpaired_function_call_repaired(tmp_path):
    path = tmp_path / "main.jsonl"
    items = [
        {"role": "user", "content": "写个文件"},
        {
            "type": "function_call",
            "call_id": "call_123",
            "name": "write_file",
            "arguments": '{"path": "a.txt", "content": "hi"}',
        },
    ]
    append_items(path, items)

    # 首次读取：返回末尾有补出的 output
    first_load = load_history(path)
    assert len(first_load) == 3
    stored_output = json.loads(path.read_text().splitlines()[-1])
    assert stored_output["item"] == {
        "type": "function_call_output",
        "call_id": "call_123",
        "output": "程序异常退出，工具结果缺失",
    }
    assert first_load[-1] == dict(stored_output["item"], recorded_at=stored_output["ts"])

    # 再次读取：补出的 output 已经持久化在文件里，不会重复补
    second_load = load_history(path)
    assert second_load == first_load


def test_append_then_load_multimodal(tmp_path):
    path = tmp_path / "main.jsonl"
    multimodal_item = {
        "type": "message",
        "role": "user",
        "content": [
            {"type": "input_text", "text": "分析这张图"},
            {
                "type": "input_image",
                "media_id": "sha256:abcd1234efgh5678",
                "file_name": "photo.png",
                "mime_type": "image/png",
                "size_bytes": 1048576,
                "width": 1920,
                "height": 1080,
                "detail": "auto",
            },
        ],
    }
    append_items(path, [multimodal_item])
    loaded = load_history(path)
    assert len(loaded) == 1
    assert loaded[0] == multimodal_item
    # 确认文件大小极其轻量（不到 1KB）
    assert path.stat().st_size < 1024
