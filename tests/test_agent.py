import json
import os
import shlex
import threading
import time
from array import array
from pathlib import Path
from types import SimpleNamespace

import httpx2
import openai
import pytest
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseReasoningItem,
)

import palbot.core.agent
from palbot.core.agent import StreamIncompleteError, agent_loop, build_input, run_tool
from palbot.core.turn_control import TurnControl, TurnInterrupted
from palbot.media import stt
from palbot.media.store import MediaStore
from palbot.memory.client import MemorySearchResult, MemoryServiceError
from palbot.tooling.sandbox import is_seatbelt_available


class FakeClient:
    """假的 OpenAI 客户端：按顺序返回流式事件或抛出异常，记录每次调用参数，不联网。"""

    def __init__(self, outputs: list[list | Exception] | None = None):
        self.outputs = list(outputs) if outputs is not None else []
        self.calls: list[dict] = []
        self.responses = self  # 让 client.responses.create(...) 调到下面的 create

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.outputs:
            raise RuntimeError("FakeClient 没有更多预设回复了")
        item = self.outputs.pop(0)
        if isinstance(item, BaseException):
            raise item

        def _gen():
            for ev in item:
                if isinstance(ev, BaseException):
                    raise ev
                yield ev

        return _gen()


def delta_event(delta: str):
    return SimpleNamespace(type="response.output_text.delta", delta=delta)


def item_done_event(item):
    return SimpleNamespace(type="response.output_item.done", item=item)


def completed_event(cached: int = 0, input_tokens: int = 100):
    u = SimpleNamespace(
        input_tokens=input_tokens,
        input_tokens_details=SimpleNamespace(cached_tokens=cached),
    )
    return SimpleNamespace(type="response.completed", response=SimpleNamespace(usage=u))


def test_memory_tool_returns_error_and_preserves_cancellation():
    call = SimpleNamespace(name="search_memory", arguments='{"query":"隔离样例"}', call_id="mem")

    def unavailable(query):
        raise MemoryServiceError("测试服务不可用")

    assert "未知工具" in run_tool(call, jobs=None)
    assert "测试服务不可用" in run_tool(
        call, jobs=None, memory=SimpleNamespace(search=unavailable),
    )
    control = TurnControl()

    def cancel(query):
        control.cancel()
        return MemorySearchResult(())

    with pytest.raises(TurnInterrupted):
        run_tool(call, control, jobs=None, memory=SimpleNamespace(search=cancel))


def test_agent_sends_cached_transcript_on_both_requests(tmp_path, monkeypatch, shell_jobs):
    media_dir = tmp_path / "media"
    monkeypatch.setattr("palbot.media.store.DEFAULT_MEDIA_DIR", media_dir)
    ref = MediaStore(media_dir).save_file(b"fake audio", filename="a.wav")
    history = [{"role": "user", "content": [{
        "type": "input_audio", "file_name": "a.wav", "media_id": ref["media_id"],
    }]}]
    monkeypatch.setattr(stt, "model_ready", lambda _: True)
    monkeypatch.setattr(stt, "_decode_audio", lambda _: array("f", [0.1]))
    segments = []

    def decode(stream):
        segments.append(stream.samples)
        stream.result = SimpleNamespace(text="读一下 STATE.md")

    def create_stream():
        stream = SimpleNamespace()
        stream.accept_waveform = lambda _, samples: setattr(stream, "samples", samples)
        return stream

    recognizer = SimpleNamespace(create_stream=create_stream, decode_stream=decode)
    monkeypatch.setattr(stt, "_make_recognizer", lambda *_: recognizer)
    transcriber = stt.Transcriber("local", (), 2, tmp_path / "models", media_dir / "transcripts")
    client = FakeClient(outputs=[[completed_event()], [completed_event()]])
    try:
        for _ in range(2):
            agent_loop(
                client, "fake-model", history, lambda *_: None, lambda *_: None, lambda *_: None,
                cache_key="test-key", drain_steer=lambda: [], jobs=shell_jobs,
                transcriber=transcriber,
            )
    finally:
        transcriber._executor.shutdown()

    assert len(client.calls) == 2
    assert len(segments) == 1
    for call in client.calls:
        request = json.dumps(call["input"], ensure_ascii=False)
        assert "input_audio" not in request
        assert "[语音转写 a.wav]：读一下 STATE.md" in request


def test_system_prompt_gives_a_stable_workspace_tmp_path(tmp_path, monkeypatch):
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", tmp_path)
    prompt = palbot.core.agent.build_system_prompt({})
    assert prompt.startswith(palbot.core.agent.SYSTEM_PROMPT)
    assert f"`{tmp_path.resolve() / '.palbot/tmp'}/`" in prompt
    assert "不要放 `/tmp`" in prompt
    assert prompt == palbot.core.agent.build_system_prompt({})
    skill = Path.home() / ".palbot" / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: demo\ndescription: 示例\n---\n")
    assert palbot.core.agent.build_system_prompt({}).startswith(prompt + "\n\n")
    assert palbot.core.agent.build_system_prompt({}).endswith("</available_skills>")


def test_shell_secret_is_hidden_before_history_and_next_request(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.setenv("PALBOT_DEMO_VALUE", "fake-token-123456")
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", tmp_path)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "turbo")
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", False)
    call = ResponseFunctionToolCall(
        type="function_call", call_id="call_secret", name="run_shell",
        arguments=json.dumps({"command": 'printf "%s" "$PALBOT_DEMO_VALUE"'}),
    )
    answer = ResponseOutputMessage(
        id="msg_secret", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": "完成", "annotations": []}],
    )
    client = FakeClient(outputs=[
        [item_done_event(call), completed_event()],
        [item_done_event(answer), completed_event()],
    ])
    history = [{"role": "user", "content": "检查配置"}]
    saved = []
    agent_loop(
        client, "fake-model", history, saved.append, lambda *_: None, lambda *_: None,
        cache_key="test-key", drain_steer=lambda: [],
        dotenv_data={"PALBOT_DEMO_VALUE": "fake-token-123456"},
        jobs=shell_jobs,
    )

    assert "PALBOT_DEMO_VALUE" in client.calls[0]["instructions"]
    assert "fake-token-123456" not in client.calls[0]["instructions"]
    result = next(item for item in saved if item.get("type") == "function_call_output")
    assert "[已隐藏:PALBOT_DEMO_VALUE]" in result["output"]
    assert "fake-token-123456" not in json.dumps(history, ensure_ascii=False)
    assert "fake-token-123456" not in json.dumps(client.calls[1]["input"], ensure_ascii=False)


def test_shell_exception_text_is_redacted(monkeypatch, shell_jobs):
    monkeypatch.setenv("PALBOT_DEMO_VALUE", "fake-token-123456")

    def fail(*args, **kwargs):
        raise OSError("failure with fake-token-123456")

    monkeypatch.setattr("palbot.tooling.tools.subprocess.Popen", fail)
    call = SimpleNamespace(name="run_shell", arguments='{"command":"echo hi"}')
    result = palbot.core.agent.run_tool(
        call, dotenv_data={"PALBOT_DEMO_VALUE": "fake-token-123456"}, jobs=shell_jobs,
    )
    assert "[已隐藏:PALBOT_DEMO_VALUE]" in result
    assert "fake-token-123456" not in result


@pytest.mark.skipif(not is_seatbelt_available(), reason="需要 macOS 的 sandbox-exec")
def test_agent_passes_sandbox_paths_and_actual_session_to_shell(tmp_path, monkeypatch, shell_jobs):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    readonly = tmp_path / "toolchain"
    readonly.mkdir()
    (readonly / "data.txt").write_text("FAKE_TOOL_DATA")
    session_dir = workspace / "private-session"
    session_dir.mkdir()
    session = session_dir / "main.jsonl"
    session.write_text("FAKE_SESSION_CONTENT")
    monkeypatch.setattr("palbot.tooling.tools._WORKSPACE", workspace)
    monkeypatch.setattr("palbot.tooling.tools._PERMISSION_MODE", "turbo")
    monkeypatch.setattr("palbot.tooling.tools._SANDBOX_TERMINAL", True)
    command = f"cat {shlex.quote(str(readonly / 'data.txt'))}; cat {shlex.quote(str(session))}"
    call = ResponseFunctionToolCall(
        type="function_call", call_id="sandbox-call", name="run_shell",
        arguments=json.dumps({"command": command}),
    )
    answer = ResponseOutputMessage(
        id="sandbox-msg", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": "完成", "annotations": []}],
    )
    client = FakeClient(outputs=[
        [item_done_event(call), completed_event()],
        [item_done_event(answer), completed_event()],
    ])
    saved = []
    agent_loop(
        client, "fake", [], saved.append, lambda *_: None, lambda *_: None,
        cache_key="k", drain_steer=lambda: [], sandbox_read_paths=(str(readonly),),
        session_path=session,
        jobs=shell_jobs,
    )
    result = next(item["output"] for item in saved if item.get("type") == "function_call_output")
    assert "FAKE_TOOL_DATA" in result
    assert "FAKE_SESSION_CONTENT" not in result
    assert "Operation not permitted" in result


def test_one_tool_round_then_text(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.chdir(tmp_path)
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="加密的推理"
    )
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="call_1",
        name="write_file",
        arguments='{"path": "a.txt", "content": "hi"}',
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "写好了", "annotations": []}],
    )
    round1_events = [
        item_done_event(reasoning),
        item_done_event(call),
        completed_event(),
    ]
    round2_events = [
        delta_event("写"),
        delta_event("好了"),
        item_done_event(answer),
        completed_event(),
    ]
    client = FakeClient(outputs=[round1_events, round2_events])
    history = [{"role": "user", "content": "写个文件"}]

    saved = []
    shown = []
    deltas = []
    reply = agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )

    assert reply == "写好了"
    assert shown == [("写好了", None)]
    assert "".join(deltas) == "写好了"
    assert (tmp_path / "a.txt").read_text() == "hi"
    kinds = [item.get("type", item.get("role")) for item in history]
    assert kinds == ["user", "reasoning", "function_call", "function_call_output", "message"]
    assert history[3]["call_id"] == "call_1"
    assert saved == history[1:]

    # 第二次请求的 input 里推理项没有 id，保留 summary 和 encrypted_content
    second_input = client.calls[1]["input"]
    reasoning_in_wire = [item for item in second_input if item.get("type") == "reasoning"]
    assert len(reasoning_in_wire) == 1
    assert "id" not in reasoning_in_wire[0]
    assert reasoning_in_wire[0]["summary"] == []
    assert reasoning_in_wire[0]["encrypted_content"] == "加密的推理"


def test_commentary_then_tool_then_final_answer(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.chdir(tmp_path)
    commentary = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        phase="commentary",
        content=[{"type": "output_text", "text": "我先写个文件", "annotations": []}],
    )
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="call_1",
        name="write_file",
        arguments='{"path": "b.txt", "content": "hello"}',
    )
    final_answer = ResponseOutputMessage(
        id="msg_2",
        type="message",
        role="assistant",
        status="completed",
        phase="final_answer",
        content=[{"type": "output_text", "text": "写好了", "annotations": []}],
    )
    round1_events = [
        delta_event("我先写个文件"),
        item_done_event(commentary),
        item_done_event(call),
        completed_event(),
    ]
    round2_events = [
        delta_event("写好了"),
        item_done_event(final_answer),
        completed_event(),
    ]
    client = FakeClient(outputs=[round1_events, round2_events])
    history = [{"role": "user", "content": "写个文件"}]

    saved = []
    shown = []
    deltas = []
    reply = agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )

    assert reply == "写好了"
    assert shown == [("我先写个文件", "commentary"), ("写好了", "final_answer")]
    assert (tmp_path / "b.txt").read_text() == "hello"
    messages = [item for item in history if item.get("type") == "message"]
    assert len(messages) == 2
    assert messages[0].get("phase") == "commentary"
    assert messages[1].get("phase") == "final_answer"


def read_file_call(round_number: int, path: Path) -> ResponseFunctionToolCall:
    return ResponseFunctionToolCall(
        type="function_call",
        call_id=f"call_{round_number}",
        name="read_file",
        arguments=json.dumps({"path": str(path)}),
    )


def test_agent_completes_after_56_tool_rounds(tmp_path, shell_jobs, caplog):
    path = tmp_path / "fixture.txt"
    path.write_text("工具读取成功")
    calls = [read_file_call(i, path) for i in range(1, 57)]
    answer = ResponseOutputMessage(
        id="msg_final",
        type="message",
        role="assistant",
        status="completed",
        phase="final_answer",
        content=[{"type": "output_text", "text": "读完了", "annotations": []}],
    )
    client = FakeClient(outputs=[
        *[[item_done_event(call), completed_event()] for call in calls],
        [item_done_event(answer), completed_event()],
    ])
    saved = []
    shown = []
    caplog.set_level("INFO", logger="palbot.core.agent")
    reply = agent_loop(
        client,
        "fake-model",
        [{"role": "user", "content": "逐次读取这个文件"}],
        saved.append,
        lambda t, p: shown.append((t, p)),
        lambda *_: None,
        cache_key="test-key",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )

    assert reply == "读完了"
    assert shown == [("读完了", "final_answer")]
    assert len(client.calls) == 57
    call_ids = [call.call_id for call in calls]
    assert [item["call_id"] for item in saved if item["type"] == "function_call"] == call_ids
    outputs = [item for item in saved if item["type"] == "function_call_output"]
    assert [item["call_id"] for item in outputs] == call_ids
    assert all("工具读取成功" in item["output"] for item in outputs)
    [turn_end] = [record.palbot_fields for record in caplog.records if record.msg == "turn.end"]
    assert (turn_end["outcome"], turn_end["rounds"]) == ("completed", 57)


def test_agent_cancels_after_51_tool_rounds(tmp_path, shell_jobs, caplog):
    path = tmp_path / "fixture.txt"
    path.write_text("工具读取成功")
    calls = [read_file_call(i, path) for i in range(1, 53)]
    client = FakeClient(outputs=[
        *[[item_done_event(call), completed_event()] for call in calls[:50]],
        [item_done_event(calls[50]), item_done_event(calls[51]), completed_event()],
        [completed_event()],
    ])
    control = TurnControl()
    user_item = {"role": "user", "content": "读取文件"}
    history = [user_item]
    saved = []
    started = []
    caplog.set_level("INFO", logger="palbot.core.agent")

    def save_and_cancel(item):
        saved.append(item)
        if item["type"] == "function_call_output" and item["call_id"] == "call_51":
            control.cancel()

    with pytest.raises(TurnInterrupted):
        agent_loop(
            client, "fake-model", history, save_and_cancel, lambda *_: None, lambda *_: None,
            cache_key="test-key", drain_steer=lambda: [], control=control, jobs=shell_jobs,
            on_tool_call=lambda name, _: started.append(name),
        )

    assert len(client.calls) == 51
    assert started == ["read_file"] * 51
    assert history == [user_item, *saved]
    call_ids = [call.call_id for call in calls]
    assert [item["call_id"] for item in saved if item["type"] == "function_call"] == call_ids
    outputs = [item for item in saved if item["type"] == "function_call_output"]
    assert [item["call_id"] for item in outputs] == call_ids
    assert all("工具读取成功" in item["output"] for item in outputs[:-1])
    assert outputs[-1]["output"] == "用户中断，该工具未执行"
    [turn_end] = [record.palbot_fields for record in caplog.records if record.msg == "turn.end"]
    assert (turn_end["outcome"], turn_end["rounds"]) == ("interrupted", 51)


def test_prompt_cache_key_passed_to_create(shell_jobs):
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "你好", "annotations": []}],
    )
    events = [item_done_event(answer), completed_event()]
    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "hi"}]
    saved = []
    shown = []
    deltas = []
    agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="palbot-abcdef123456",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )
    assert len(client.calls) == 1
    assert client.calls[0]["prompt_cache_key"] == "palbot-abcdef123456"
    assert client.calls[0]["store"] is False
    assert client.calls[0]["stream"] is True
    assert client.calls[0]["include"] == ["reasoning.encrypted_content"]
    assert client.calls[0]["reasoning"] == {"summary": "auto"}


def test_build_input_strips_local_keys_and_preserves_history():
    history = [
        {"role": "user", "content": "hi", "interrupted": True},
        {
            "id": "rs_1",
            "type": "reasoning",
            "summary": [{"type": "summary_text", "text": "think"}],
            "encrypted_content": "enc_123",
            "interrupted": False,
        },
        {
            "id": "msg_123",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "hello"}],
            "status": "completed",
        },
    ]
    history_copy = [dict(item) for item in history]
    wire = build_input(history)

    assert "interrupted" not in wire[0]
    assert wire[0]["content"] == "hi"
    assert "interrupted" not in wire[1]
    assert "id" not in wire[1]
    assert wire[1]["encrypted_content"] == "enc_123"
    # task-013: assistant message 的 id 同样剥离，规避官方网关配对校验
    assert "id" not in wire[2]
    assert wire[2]["role"] == "assistant"

    # 验证 history 本身未被修改
    assert history == history_copy
    assert history[0]["interrupted"] is True
    assert history[1]["id"] == "rs_1"
    assert history[2]["id"] == "msg_123"


def test_invalid_encrypted_content_retries_and_marks_stale(shell_jobs):
    err = openai.BadRequestError(
        "bad",
        response=httpx2.Response(400, request=httpx2.Request("POST", "https://x")),
        body={"code": "invalid_encrypted_content", "message": "bad"},
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "ok", "annotations": []}],
    )
    events = [item_done_event(answer), completed_event()]
    client = FakeClient(outputs=[err, events])
    history = [
        {"role": "user", "content": "hi"},
        {"id": "rs_1", "type": "reasoning", "summary": [], "encrypted_content": "old_enc"},
    ]
    saved = []
    shown = []
    deltas = []
    reply = agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )
    assert reply == "ok"
    assert len(client.calls) == 2
    stale_items = [s for s in saved if s.get("type") == "reasoning_stale"]
    assert len(stale_items) == 1
    assert stale_items[0]["reason"] == "invalid_encrypted_content"
    # 第二次的 input 里没有推理项，也没有标记项
    second_input = client.calls[1]["input"]
    types = [item.get("type", item.get("role")) for item in second_input]
    assert "reasoning" not in types
    assert "reasoning_stale" not in types
    assert types == ["user"]


def test_invalid_encrypted_content_twice_retries_only_once(shell_jobs):
    def bad_request():
        return openai.BadRequestError(
            "bad", response=httpx2.Response(400, request=httpx2.Request("POST", "https://x")),
            body={"code": "invalid_encrypted_content", "message": "bad"},
        )

    client = FakeClient(outputs=[bad_request(), bad_request()])
    history, saved = [], []
    with pytest.raises(openai.BadRequestError):
        agent_loop(
            client, "fake", history, saved.append, lambda text, phase: None,
            lambda delta: None, cache_key="k", drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    assert len(client.calls) == 2
    assert len(saved) == 1
    assert saved[0]["type"] == "reasoning_stale"
    assert history == saved


def test_new_reasoning_after_stale_marker_included_in_next_input(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.chdir(tmp_path)
    history = [
        {"role": "user", "content": "hi"},
        {"id": "rs_old", "type": "reasoning", "summary": [], "encrypted_content": "old_enc"},
        {"type": "reasoning_stale"},
    ]
    new_reasoning = ResponseReasoningItem(
        id="rs_new", type="reasoning", summary=[], encrypted_content="new_enc"
    )
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="call_1",
        name="write_file",
        arguments='{"path": "x.txt", "content": "1"}',
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "done", "annotations": []}],
    )
    round1_events = [
        item_done_event(new_reasoning),
        item_done_event(call),
        completed_event(),
    ]
    round2_events = [
        item_done_event(answer),
        completed_event(),
    ]
    client = FakeClient(outputs=[round1_events, round2_events])
    saved = []
    shown = []
    deltas = []
    reply = agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )
    assert reply == "done"
    second_input = client.calls[1]["input"]
    reasoning_items = [item for item in second_input if item.get("type") == "reasoning"]
    assert len(reasoning_items) == 1
    assert reasoning_items[0]["encrypted_content"] == "new_enc"
    assert "id" not in reasoning_items[0]
    assert not any(item.get("type") == "reasoning_stale" for item in second_input)


def test_other_bad_request_error_does_not_retry(shell_jobs):
    err = openai.BadRequestError(
        "invalid_model",
        response=httpx2.Response(400, request=httpx2.Request("POST", "https://x")),
        body={"code": "model_not_found", "message": "no such model"},
    )
    client = FakeClient(outputs=[err])
    history = [{"role": "user", "content": "hi"}]
    saved = []
    shown = []
    deltas = []
    with pytest.raises(openai.BadRequestError) as exc_info:
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: shown.append((t, p)),
            deltas.append,
            cache_key="test-key",
        drain_steer=lambda: [],
            jobs=shell_jobs,
        )
    assert exc_info.value.code == "model_not_found"
    assert len(client.calls) == 1
    assert len(saved) == 0


def test_reasoning_summary_printed_when_non_empty(capsys, shell_jobs):
    reasoning_with_summary = ResponseReasoningItem(
        id="rs_1",
        type="reasoning",
        summary=[{"type": "summary_text", "text": "正在分析问题..."}],
        encrypted_content="enc_1",
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "回答", "annotations": []}],
    )
    events = [
        item_done_event(reasoning_with_summary),
        item_done_event(answer),
        completed_event(),
    ]
    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "hi"}]
    saved = []
    shown = []
    deltas = []
    agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )
    out = capsys.readouterr().out
    assert "  [思考] 正在分析问题..." in out


def test_reasoning_summary_not_printed_when_empty(capsys, shell_jobs):
    reasoning_empty = ResponseReasoningItem(
        id="rs_1",
        type="reasoning",
        summary=[],
        encrypted_content="enc_1",
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "回答", "annotations": []}],
    )
    events = [
        item_done_event(reasoning_empty),
        item_done_event(answer),
        completed_event(),
    ]
    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "hi"}]
    saved = []
    shown = []
    deltas = []
    agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )
    out = capsys.readouterr().out
    assert "[思考]" not in out


def test_stream_interrupt_ctrl_c_with_partial_text(shell_jobs):
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="enc"
    )
    events = [
        item_done_event(reasoning),
        delta_event("我正在"),
        delta_event("写代"),
        KeyboardInterrupt(),
    ]
    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "写代码"}]
    saved = []
    shown = []
    deltas = []
    with pytest.raises(KeyboardInterrupt):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: shown.append((t, p)),
            deltas.append,
            cache_key="test-key",
        drain_steer=lambda: [],
            jobs=shell_jobs,
        )
    assert "".join(deltas) == "我正在写代"
    # 断言落盘了一条带 interrupted: True 的 assistant 文字，没有任何推理和 function_call
    assert len(saved) == 1
    assert saved[0] == {
        "role": "assistant",
        "content": "我正在写代",
        "interrupted": True,
    }
    assert history[-1] == saved[0]
    assert not any(item.get("type") == "reasoning" for item in history)
    assert not any(item.get("type") == "function_call" for item in history)


def test_stream_interrupt_api_error_with_partial_text(shell_jobs):
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="enc"
    )
    api_err = openai.APIError(
        "network disconnected",
        request=httpx2.Request("POST", "https://x"),
        body=None,
    )
    events = [
        item_done_event(reasoning),
        delta_event("半截"),
        api_err,
    ]
    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "hi"}]
    saved = []
    shown = []
    deltas = []
    with pytest.raises(openai.APIError):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: shown.append((t, p)),
            deltas.append,
            cache_key="test-key",
        drain_steer=lambda: [],
            jobs=shell_jobs,
        )
    assert len(saved) == 1
    assert saved[0] == {
        "role": "assistant",
        "content": "半截",
        "interrupted": True,
    }
    assert not any(item.get("type") == "reasoning" for item in history)


def test_stream_incomplete_error_when_no_completed(shell_jobs):
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="call_1",
        name="write_file",
        arguments='{"path": "never.txt", "content": "never"}',
    )
    events = [
        delta_event("正在准备"),
        item_done_event(call),
        # 流结束了，没有 completed_event()
    ]
    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "写文件"}]
    saved = []
    shown = []
    deltas = []
    with pytest.raises(StreamIncompleteError):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: shown.append((t, p)),
            deltas.append,
            cache_key="test-key",
        drain_steer=lambda: [],
            jobs=shell_jobs,
        )
    # 半截文字落盘，function_call 丢掉，工具未执行
    assert len(saved) == 1
    assert saved[0]["content"] == "正在准备"
    assert saved[0]["interrupted"] is True
    assert not any(item.get("type") == "function_call" for item in history)


def test_commentary_saved_when_interrupted_before_call_completed(shell_jobs):
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="enc"
    )
    commentary = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        phase="commentary",
        content=[{"type": "output_text", "text": "我先查一下", "annotations": []}],
    )
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="call_1",
        name="write_file",
        arguments='{"path": "a.txt", "content": "hi"}',
    )
    events = [
        item_done_event(reasoning),
        delta_event("我先查一下"),
        item_done_event(commentary),
        item_done_event(call),
        KeyboardInterrupt(),
    ]
    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "查文件"}]
    saved = []
    shown = []
    deltas = []
    with pytest.raises(KeyboardInterrupt):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: shown.append((t, p)),
            deltas.append,
            cache_key="test-key",
        drain_steer=lambda: [],
            jobs=shell_jobs,
        )
        # task-013：中断时彻底丢弃未闭合的推理项，保留已完成的 message，未执行的 function_call 丢弃
        kinds = [item.get("type") for item in saved]
        assert kinds == ["message"]
        assert saved[0]["content"][0]["text"] == "我先查一下"
        assert not any(item.get("type") == "reasoning" for item in saved)
        assert not any(item.get("type") == "function_call" for item in saved)


def test_tool_execution_ctrl_c_interrupts_running_and_pending_calls(monkeypatch, shell_jobs):
    call_1 = ResponseFunctionToolCall(
        type="function_call", call_id="c1", name="tool_1", arguments="{}"
    )
    call_2 = ResponseFunctionToolCall(
        type="function_call", call_id="c2", name="tool_2", arguments="{}"
    )
    call_3 = ResponseFunctionToolCall(
        type="function_call", call_id="call_3", name="tool_3", arguments="{}"
    )
    events = [
        item_done_event(call_1),
        item_done_event(call_2),
        item_done_event(call_3),
        completed_event(),
    ]
    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "跑三个工具"}]

    def fake_run_tool(call, *_args, **_kwargs):
        if call.call_id == "c1":
            raise KeyboardInterrupt()
        return "ok"

    monkeypatch.setattr(palbot.core.agent, "run_tool", fake_run_tool)

    saved = []
    shown = []
    deltas = []
    with pytest.raises(KeyboardInterrupt):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: shown.append((t, p)),
            deltas.append,
            cache_key="test-key",
        drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    # 验证3个调用全部落盘（因为 completed 了），且随后有3个 function_call_output
    outputs = [item for item in saved if item.get("type") == "function_call_output"]
    assert len(outputs) == 3
    assert outputs[0]["call_id"] == "c1"
    assert "用户中断了工具执行，已运行" in outputs[0]["output"]
    assert outputs[1]["call_id"] == "c2"
    assert outputs[1]["output"] == "用户中断，该工具未执行"
    assert outputs[2]["call_id"] == "call_3"
    assert outputs[2]["output"] == "用户中断，该工具未执行"


def test_build_input_strips_interrupted_from_partial_text():
    history = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "我刚才说了一半", "interrupted": True},
    ]
    wire = build_input(history)
    assert len(wire) == 2
    assert "interrupted" not in wire[1]
    assert wire[1]["content"] == "我刚才说了一半"
    assert wire[1]["role"] == "assistant"


def test_steer_inserted_after_tool_outputs(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.chdir(tmp_path)
    call_1 = ResponseFunctionToolCall(
        type="function_call",
        call_id="c1",
        name="write_file",
        arguments='{"path": "a.txt", "content": "1"}',
    )
    call_2 = ResponseFunctionToolCall(
        type="function_call",
        call_id="c2",
        name="write_file",
        arguments='{"path": "b.txt", "content": "2"}',
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "搞定了", "annotations": []}],
    )
    round1_events = [
        item_done_event(call_1),
        item_done_event(call_2),
        completed_event(),
    ]
    round2_events = [
        item_done_event(answer),
        completed_event(),
    ]
    client = FakeClient(outputs=[round1_events, round2_events])
    history = [{"role": "user", "content": "写两个文件"}]

    steer_queue = [["顺便看看 b.txt"], []]

    def mock_drain_steer():
        return steer_queue.pop(0) if steer_queue else []

    saved = []
    shown = []
    deltas = []
    reply = agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=mock_drain_steer,
        jobs=shell_jobs,
    )

    assert reply == "搞定了"
    # 断言 history 顺序是:
    # user, function_call, function_call, function_call_output, function_call_output, user, message
    kinds = [item.get("type", item.get("role")) for item in history]
    assert kinds == [
        "user",
        "function_call",
        "function_call",
        "function_call_output",
        "function_call_output",
        "user",
        "message",
    ]
    assert history[5] == {"role": "user", "content": "顺便看看 b.txt"}
    assert {"role": "user", "content": "顺便看看 b.txt"} in saved
    # 第二次请求的 input 里有这条插话
    second_input = client.calls[1]["input"]
    assert any(
        item.get("role") == "user" and item.get("content") == "顺便看看 b.txt"
        for item in second_input
    )


def test_steer_preserves_prompt_cache_prefix_and_key(tmp_path, monkeypatch, capsys, shell_jobs):
    """功能测试：验证中途插话时 prompt_cache_key 不变、前缀单调递增保留，且正常统计命中。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_text("file content")
    reasoning = ResponseReasoningItem(
        id="rs_1",
        type="reasoning",
        summary=[{"type": "summary_text", "text": "思考中"}],
        encrypted_content="enc_blob_123",
    )
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="c1",
        name="read_file",
        arguments='{"path": "a.txt"}',
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "查好了", "annotations": []}],
    )
    # 第一轮：首个请求建立缓存（cached=0, input=1200）
    round1 = [
        item_done_event(reasoning),
        item_done_event(call),
        completed_event(cached=0, input_tokens=1200),
    ]
    # 第二轮：插话后继续请求，命中前序缓存（cached=1200, input=1500）
    round2 = [
        item_done_event(answer),
        completed_event(cached=1200, input_tokens=1500),
    ]
    client = FakeClient(outputs=[round1, round2])
    history = [{"role": "user", "content": "帮我看看 a.txt"}]

    steer_queue = [["插话：跳过前两行"], []]
    saved = []
    shown = []
    deltas = []
    reply = agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="palbot-fixed-cache-key",
        drain_steer=lambda: steer_queue.pop(0) if steer_queue else [],
        jobs=shell_jobs,
    )

    assert reply == "查好了"
    # 验证两次请求 prompt_cache_key 绝对一致
    assert len(client.calls) == 2
    assert client.calls[0]["prompt_cache_key"] == "palbot-fixed-cache-key"
    assert client.calls[1]["prompt_cache_key"] == "palbot-fixed-cache-key"

    # 验证第二轮请求的输入前缀严格包含第一轮的所有数据，前缀单调递增
    round1_input = client.calls[0]["input"]
    round2_input = client.calls[1]["input"]
    assert round1_input == [{"role": "user", "content": "帮我看看 a.txt"}]
    # round2 的前缀严格保留了 user、reasoning(带密文)、function_call 及 output
    assert round2_input[0] == {"role": "user", "content": "帮我看看 a.txt"}
    assert round2_input[1]["type"] == "reasoning"
    assert round2_input[1]["encrypted_content"] == "enc_blob_123"
    assert round2_input[2]["type"] == "function_call"
    assert round2_input[3]["type"] == "function_call_output"
    assert round2_input[4] == {"role": "user", "content": "插话：跳过前两行"}

    # 验证终端正确打印了缓存命中
    out = capsys.readouterr().out
    assert "命中 0/1200 tokens" in out
    assert "命中 1200/1500 tokens" in out


def test_steer_multiple_messages_merged_into_single_user_turn(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.chdir(tmp_path)
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="c1",
        name="write_file",
        arguments='{"path": "a.txt", "content": "1"}',
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "ok", "annotations": []}],
    )
    round1 = [item_done_event(call), completed_event()]
    round2 = [item_done_event(answer), completed_event()]
    client = FakeClient(outputs=[round1, round2])
    history = [{"role": "user", "content": "开始"}]

    steer_queue = [["第一句插话", "第二句插话"], []]
    saved = []
    shown = []
    deltas = []
    agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=lambda: steer_queue.pop(0) if steer_queue else [],
        jobs=shell_jobs,
    )

    user_msgs = [item for item in history if item.get("role") == "user"]
    assert len(user_msgs) == 2
    assert user_msgs[1]["content"] == "第一句插话\n第二句插话"
    assert saved[-2]["content"] == "第一句插话\n第二句插话"


def test_drain_steer_not_called_when_final_answer(shell_jobs):
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "直接回答", "annotations": []}],
    )
    client = FakeClient(outputs=[[item_done_event(answer), completed_event()]])
    history = [{"role": "user", "content": "hi"}]

    called = []
    saved = []
    shown = []
    deltas = []
    agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=lambda: (called.append(1), [])[1],
        jobs=shell_jobs,
    )
    assert len(called) == 0


def test_agent_loop_calls_on_usage_when_provided(shell_jobs):
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "直接回答", "annotations": []}],
    )
    client = FakeClient(outputs=[[item_done_event(answer), completed_event()]])
    history = [{"role": "user", "content": "hi"}]
    usages = []

    agent_loop(
        client,
        "fake-model",
        history,
        lambda item: None,
        lambda t, p: None,
        lambda delta: None,
        cache_key="test-key",
        drain_steer=lambda: [],
        on_usage=lambda cached, total: usages.append((cached, total)),
        jobs=shell_jobs,
    )
    assert len(usages) == 1
    assert usages[0] == (0, 100)


def test_drain_steer_empty_string_ignored(tmp_path, monkeypatch, shell_jobs):
    monkeypatch.chdir(tmp_path)
    call = ResponseFunctionToolCall(
        type="function_call",
        call_id="c1",
        name="write_file",
        arguments='{"path": "a.txt", "content": "1"}',
    )
    answer = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "ok", "annotations": []}],
    )
    round1 = [item_done_event(call), completed_event()]
    round2 = [item_done_event(answer), completed_event()]
    client = FakeClient(outputs=[round1, round2])
    history = [{"role": "user", "content": "开始"}]

    steer_queue = [["", "真实插话"], []]
    saved = []
    shown = []
    deltas = []
    agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="test-key",
        drain_steer=lambda: steer_queue.pop(0) if steer_queue else [],
        jobs=shell_jobs,
    )

    user_msgs = [item for item in history if item.get("role") == "user"]
    assert len(user_msgs) == 2
    assert user_msgs[1]["content"] == "真实插话"


def test_turn_atomicity_saved_only_after_completed(shell_jobs):
    """task-013: 验证流式传输期间绝不调用 on_item 落盘，必须等到 completed 之后才批量写入。"""
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="enc"
    )
    msg = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "你好", "annotations": []}],
    )

    saved_timeline = []

    def tracking_on_item(item):
        saved_timeline.append(dict(item))

    class TrackingStream:
        def __init__(self, events):
            self.events = list(events)

        def __iter__(self):
            for ev in self.events:
                # 检查在收到 completed 之前，on_item 是否被提前调用
                if getattr(ev, "type", None) != "response.completed":
                    assert len(saved_timeline) == 0, "流未完成前不应提前落盘！"
                yield ev

    events = [
        item_done_event(reasoning),
        delta_event("你"),
        delta_event("好"),
        item_done_event(msg),
        completed_event(),
    ]

    class SingleClient:
        def __init__(self):
            self.responses = self
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            return TrackingStream(events)

    history = [{"role": "user", "content": "hello"}]
    agent_loop(
        SingleClient(),
        "fake-model",
        history,
        tracking_on_item,
        lambda t, p: None,
        lambda d: None,
        cache_key="key",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )

    # completed 后，原子写入全部完成的 items
    assert len(saved_timeline) == 2
    assert saved_timeline[0]["type"] == "reasoning"
    assert saved_timeline[1]["type"] == "message"


def test_multi_message_interrupted_keeps_completed_messages_and_drops_reasoning(shell_jobs):
    """task-013: 模拟 RMMM 中途打断（前 2 个 M 完成，第 3 个 M 打字时打断），丢弃 R，保留全部 M。"""
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="enc_blob"
    )
    m1 = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        phase="commentary",
        content=[{"type": "output_text", "text": "第一条消息", "annotations": []}],
    )
    m2 = ResponseOutputMessage(
        id="msg_2",
        type="message",
        role="assistant",
        status="completed",
        phase="commentary",
        content=[{"type": "output_text", "text": "第二条消息", "annotations": []}],
    )

    events = [
        item_done_event(reasoning),
        item_done_event(m1),
        item_done_event(m2),
        delta_event("第三条"),
        delta_event("半截文字"),
        KeyboardInterrupt(),
    ]
    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "多段生成"}]
    saved = []
    with pytest.raises(KeyboardInterrupt):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: None,
            lambda d: None,
            cache_key="key",
            drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    # 验证：彻底丢弃 reasoning
    assert not any(item.get("type") == "reasoning" for item in saved)

    # 验证：前两条 message 保留，第三条作为带 interrupted 标记的 message 保留
    assert len(saved) == 3
    assert saved[0]["content"][0]["text"] == "第一条消息"
    assert saved[1]["content"][0]["text"] == "第二条消息"
    assert saved[2]["content"] == "第三条半截文字"
    assert saved[2]["interrupted"] is True


def test_agent_loop_streams_reasoning_delta(shell_jobs):
    """task-016: 验证 agent_loop 透传并触发 on_reasoning_delta 与 on_reasoning_done。"""
    reasoning_deltas = []
    reasoning_done_called = False

    def mark_done():
        nonlocal reasoning_done_called
        reasoning_done_called = True

    reasoning = ResponseReasoningItem(
        id="rs_1",
        type="reasoning",
        summary=[{"type": "summary_text", "text": "思考全貌"}],
        encrypted_content="enc_blob",
    )
    msg = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[{"type": "output_text", "text": "最终答复", "annotations": []}],
    )

    events = [
        SimpleNamespace(
            type="response.reasoning_summary_text.delta",
            output_index=0,
            delta="开始思考...",
        ),
        item_done_event(reasoning),
        delta_event("最终答复"),
        item_done_event(msg),
        completed_event(),
    ]

    client = FakeClient(outputs=[events])
    history = [{"role": "user", "content": "问题"}]
    saved = []

    reply = agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: None,
        lambda d: None,
        cache_key="key",
        drain_steer=lambda: [],
        on_reasoning_delta=reasoning_deltas.append,
        on_reasoning_done=mark_done,
        jobs=shell_jobs,
    )

    assert reply == "最终答复"
    assert reasoning_deltas == ["开始思考..."]
    assert reasoning_done_called is True
    # 验证正常落盘
    assert len(saved) == 2
    assert saved[0]["type"] == "reasoning"
    assert saved[1]["type"] == "message"


def test_cancel_blocked_stream_preserves_partial_text(shell_jobs):
    ready = threading.Event()
    released = threading.Event()
    result = []

    class BlockingStream:
        def __iter__(self):
            yield delta_event("第一段")
            yield delta_event("第二段")
            ready.set()
            released.wait(3)

        def close(self):
            released.set()

    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: BlockingStream()))
    control = TurnControl()
    history = [{"role": "user", "content": "问题"}]
    saved = []

    def run():
        try:
            agent_loop(
                client, "fake", history, saved.append, lambda *_: None, lambda *_: None,
                cache_key="key", drain_steer=lambda: [], control=control,
                jobs=shell_jobs,
            )
        except BaseException as exc:
            result.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert ready.wait(2)
        control.cancel()
        thread.join(1)
        assert not thread.is_alive()
        assert len(result) == 1 and isinstance(result[0], TurnInterrupted)
        assert saved == [{"role": "assistant", "content": "第一段第二段", "interrupted": True}]
        assert history == [{"role": "user", "content": "问题"}, *saved]
    finally:
        released.set()
        thread.join(2)


def test_cancel_before_request_does_not_call_model(shell_jobs):
    client = FakeClient(outputs=[])
    control = TurnControl()
    control.cancel()
    with pytest.raises(TurnInterrupted):
        agent_loop(
            client, "fake", [], lambda _: None, lambda *_: None, lambda *_: None,
            cache_key="key", drain_steer=lambda: [], control=control,
            jobs=shell_jobs,
        )
    assert client.calls == []


def test_cancel_during_request_creation_stops_when_stream_arrives(shell_jobs):
    creating = threading.Event()
    release = threading.Event()
    closed = threading.Event()
    control = TurnControl()
    result = []

    def create(**kwargs):
        creating.set()
        release.wait(3)
        return SimpleNamespace(close=closed.set)

    client = SimpleNamespace(responses=SimpleNamespace(create=create))

    def run():
        try:
            agent_loop(
                client, "fake", [], lambda _: None, lambda *_: None, lambda *_: None,
                cache_key="key", drain_steer=lambda: [], control=control,
                jobs=shell_jobs,
            )
        except BaseException as exc:
            result.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert creating.wait(1)
        control.cancel()
        assert thread.is_alive()  # 请求尚无流句柄时，不能假装它已退出。
        release.set()
        thread.join(1)
        assert not thread.is_alive()
        assert closed.is_set()
        assert len(result) == 1 and isinstance(result[0], TurnInterrupted)
    finally:
        release.set()
        thread.join(2)


def test_cancel_after_completed_tool_keeps_result_and_skips_next_request(monkeypatch, shell_jobs):
    call = ResponseFunctionToolCall(
        type="function_call", call_id="c1", name="fake_tool", arguments="{}"
    )
    client = FakeClient(outputs=[[item_done_event(call), completed_event()]])
    control = TurnControl()
    saved = []

    def finish_then_cancel(call, turn_control, **_kwargs):
        turn_control.cancel()
        return "已完成"

    monkeypatch.setattr(palbot.core.agent, "run_tool", finish_then_cancel)
    with pytest.raises(TurnInterrupted):
        agent_loop(
            client, "fake", [], saved.append, lambda *_: None, lambda *_: None,
            cache_key="key", drain_steer=lambda: [], control=control,
            jobs=shell_jobs,
        )
    outputs = [item for item in saved if item.get("type") == "function_call_output"]
    assert outputs == [{"type": "function_call_output", "call_id": "c1", "output": "已完成"}]
    assert len(client.calls) == 1


def test_cancel_running_shell_and_pair_all_tool_results(tmp_path, shell_jobs):
    from palbot.tooling.tools import (
        get_permission_mode,
        get_workspace,
        is_sandbox_terminal_enabled,
        set_permission_mode,
        set_sandbox_terminal,
        set_workspace,
    )

    old_mode, old_workspace = get_permission_mode(), get_workspace()
    old_sandbox = is_sandbox_terminal_enabled()
    set_permission_mode("turbo")
    set_sandbox_terminal(False)
    set_workspace(tmp_path)
    calls = [
        ResponseFunctionToolCall(
            type="function_call",
            call_id=f"c{i}",
            name="run_shell",
            arguments=json.dumps({"command": "echo $$ > pid.txt; exec sleep 5"}),
        )
        for i in range(3)
    ]
    client = FakeClient(outputs=[[*(item_done_event(call) for call in calls), completed_event()]])
    control = TurnControl()
    saved = []
    result = []

    def run():
        try:
            agent_loop(
                client, "fake", [], saved.append, lambda *_: None, lambda *_: None,
                cache_key="key", drain_steer=lambda: [], control=control,
                jobs=shell_jobs,
            )
        except BaseException as exc:
            result.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        pid_file = tmp_path / "pid.txt"
        deadline = time.monotonic() + 3
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert pid_file.exists()
        pid = int(pid_file.read_text().strip())
        time.sleep(1.05)
        control.cancel()
        thread.join(2)
        assert not thread.is_alive()
        assert len(result) == 1 and isinstance(result[0], TurnInterrupted)
        outputs = [item for item in saved if item.get("type") == "function_call_output"]
        assert [item["call_id"] for item in outputs] == ["c0", "c1", "c2"]
        assert outputs[0]["output"].startswith("用户中断了工具执行，已运行 1.")
        assert [item["output"] for item in outputs[1:]] == ["用户中断，该工具未执行"] * 2
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    finally:
        control.cancel()
        thread.join(6)
        set_workspace(old_workspace)
        set_permission_mode(old_mode)
        set_sandbox_terminal(old_sandbox)


