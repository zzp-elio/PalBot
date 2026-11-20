"""历史 reader 保留原字节，报告损坏及写到一半的记录。"""

import fcntl
import hashlib
import json
import os

import pytest

from palbot import session
from palbot.config import load_history_path


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def forbid(*_args, **_kwargs):
    raise AssertionError("只读历史不得运行这条路径")


def test_reader_preserves_legacy_envelope_duplicate_and_unpaired_call(tmp_path, monkeypatch):
    path = tmp_path / "history.jsonl"
    raw = {
        "type": "item", "ts": "2026-11-20T03:41:32+00:00",
        "item": {"role": "user", "content": "旧会话 [字面]", "message_id": "same"},
    }
    legacy = {"type": "function_call", "name": "run_shell", "call_id": "awaiting-output"}
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False)
                              for row in (raw, raw, legacy)) + "\n")
    before = fingerprint(path)
    entries = set(tmp_path.iterdir())
    for writer in ("append_items", "append_durable_item", "repair_unpaired_calls",
                   "sync_directory", "load_history"):
        monkeypatch.setattr(session, writer, forbid)
    snapshot = session.read_history_readonly(path)
    assert snapshot.items == (
        {**raw["item"], "recorded_at": raw["ts"]}, {**raw["item"], "recorded_at": raw["ts"]},
        legacy,
    )
    assert snapshot.bad_lines == 0 and not snapshot.partial_tail and snapshot.error is None
    assert fingerprint(path) == before
    assert set(tmp_path.iterdir()) == entries


def test_reader_can_refresh_while_writer_holds_lock_and_splits_utf8(tmp_path):
    path = tmp_path / "history.jsonl"
    path.write_bytes(b'{"role":"user","content":"first"}\n')
    next_line = '{"role":"assistant","content":"中文完成"}\n'.encode()
    split = next_line.index("中".encode()) + 1
    with path.open("ab", buffering=0) as writer:
        fcntl.flock(writer, fcntl.LOCK_EX)
        writer.write(next_line[:split])
        before = fingerprint(path)
        first = session.read_history_readonly(path)
        assert first.partial_tail and not first.bad_lines
        assert [item["content"] for item in first.items] == ["first"]
        assert fingerprint(path) == before

        writer.write(next_line[split:])
        before = fingerprint(path)
        second = session.read_history_readonly(path)
        assert not second.partial_tail and not second.bad_lines
        assert [item["content"] for item in second.items] == ["first", "中文完成"]
        assert fingerprint(path) == before


def test_reader_skips_corrupt_complete_records_without_repair(tmp_path):
    path = tmp_path / "mixed.jsonl"
    path.write_bytes(b'{"role":"user","content":"a"}\n\n'
                     b'bad json\n{"type":"item","item":[]}\n\xff\n'
                     b'{"role":"user","input_source":"task_notification","content":[]}\n'
                     b'{"role":"assistant","content":"b"}\n'
                     b'{"role":"assistant","content":"waiting newline"}')
    before = fingerprint(path)
    snapshot = session.read_history_readonly(path)
    assert snapshot.bad_lines == 4 and snapshot.partial_tail
    assert [item["content"] for item in snapshot.items] == ["a", "b"]
    assert fingerprint(path) == before


def test_reader_distinguishes_missing_unreadable_and_nonregular(tmp_path, monkeypatch):
    missing = tmp_path / "not-created" / "main.jsonl"
    snapshot = session.read_history_readonly(missing)
    assert snapshot.missing and not snapshot.error and not missing.parent.exists()

    fifo = tmp_path / "never-attach"
    os.mkfifo(fifo)
    assert "普通 JSONL 文件" in session.read_history_readonly(fifo).error
    path = tmp_path / "denied.jsonl"
    old_open = os.open

    def denied(fd_path, *args, **kwargs):
        if fd_path == path:
            raise PermissionError(13, "fixture permission denied")
        return old_open(fd_path, *args, **kwargs)

    monkeypatch.setattr(session.os, "open", denied)
    snapshot = session.read_history_readonly(path)
    assert "fixture permission denied" in snapshot.error and not snapshot.missing


def test_history_path_ignores_environment_and_uses_current_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PALBOT_SESSION_PATH", str(tmp_path / "other.jsonl"))
    base = tmp_path / ".palbot"
    assert load_history_path() == base / "main.jsonl"
    assert not base.exists()
    base.mkdir()
    config = base / "config.toml"
    config.write_text('session_path = "~/actual.jsonl"\nmodel = "fixture-unused"\n')
    before = fingerprint(config)
    assert load_history_path() == tmp_path / "actual.jsonl"
    assert fingerprint(config) == before


@pytest.mark.parametrize("setting", ['session_path = ""', "session_path = 13", "session_path = ["])
def test_invalid_viewer_path_config_reports_error(tmp_path, monkeypatch, setting):
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".palbot" / "config.toml"
    config.parent.mkdir()
    config.write_text(setting)
    before = fingerprint(config)
    with pytest.raises(SystemExit, match=r"config\.toml"):
        load_history_path()
    assert fingerprint(config) == before
