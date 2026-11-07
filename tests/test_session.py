from palbot.session import append_items, load_history


def test_load_history_nonexistent(tmp_path):
    path = tmp_path / "main.jsonl"
    assert load_history(path) == []


def test_append_then_load(tmp_path):
    path = tmp_path / "main.jsonl"
    items = [
        {"role": "user", "content": "你好，我叫大炮"},
        {"role": "assistant", "content": "你好大炮，很高兴认识你！"},
    ]
    append_items(path, items)
    assert load_history(path) == items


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
    assert first_load[-1] == {
        "type": "function_call_output",
        "call_id": "call_123",
        "output": "程序异常退出，工具结果缺失",
    }

    # 再次读取：补出的 output 已经持久化在文件里，不会重复补
    second_load = load_history(path)
    assert second_load == first_load
