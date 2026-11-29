"""流生命周期与边界场景全覆盖集成测试。

覆盖维度：
1. 思考中途打断（纯 R 打断，零残留）；
2. RMMM 多消息连续生成中途打断（前序 M 完整，当前 M 半截，R 丢弃）；
3. 流未收到 completed 异常截断（抛出 StreamIncompleteError 并正确闭合）；
4. 流中途遇到上游 APIError（抛出 APIError 并保存已有文字）；
5. 极端网络乱序到达（倒序 3, 1, 2, 0 到达，结算时保序 0, 1, 2, 3 交付）；
6. 换账号与自解释墓碑过滤（跳过旧 R，双剥离 ID，剔除本地键）；
7. 回合原子性时序检验（流中途 0 次落盘，completed 后一次性批量写入）。
"""

from types import SimpleNamespace
from typing import Any

import httpx2
import openai
import pytest
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseReasoningItem,
)

import palbot.core.agent as agent_module
from palbot.context.wire import build_input, make_stale_marker
from palbot.core.agent import StreamFailedError, StreamIncompleteError, agent_loop
from palbot.core.stream import TurnAssembler


class FakeStreamClient:
    """可配置的流式假客户端，用于模拟各种网络事件序列与异常。"""

    def __init__(self, turns: list[list[Any] | Exception]):
        self.turns = list(turns)
        self.calls: list[dict] = []
        self.responses = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.turns:
            raise RuntimeError("没有预设的回复流了")
        turn = self.turns.pop(0)
        if isinstance(turn, BaseException):
            raise turn

        def _gen():
            for ev in turn:
                if isinstance(ev, BaseException):
                    raise ev
                yield ev

        return _gen()


def delta_ev(delta: str, output_index: int = 1):
    return SimpleNamespace(
        type="response.output_text.delta", delta=delta, output_index=output_index
    )


def done_ev(item: Any, output_index: int = 0):
    return SimpleNamespace(
        type="response.output_item.done", item=item, output_index=output_index
    )


def completed_ev(cached: int = 0, input_tokens: int = 100):
    u = SimpleNamespace(
        input_tokens=input_tokens,
        input_tokens_details=SimpleNamespace(cached_tokens=cached),
    )
    return SimpleNamespace(type="response.completed", response=SimpleNamespace(usage=u))


# ==============================================================================
# 场景 1: 纯 R 思考中途打断（零残留）
# ==============================================================================
def test_case_pure_reasoning_interrupted_leaves_nothing(shell_jobs):
    reasoning = ResponseReasoningItem(
        id="rs_1",
        type="reasoning",
        summary=[{"type": "summary_text", "text": "思考中"}],
        encrypted_content="enc",
    )
    events = [
        done_ev(reasoning, output_index=0),
        KeyboardInterrupt(),  # 思考完刚要张嘴，用户就按了 Ctrl+C
    ]
    client = FakeStreamClient([events])
    history = [{"role": "user", "content": "你好"}]
    saved = []

    with pytest.raises(KeyboardInterrupt):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: None,
            lambda d: None,
            cache_key="k",
            drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    # 断言：R 彻底丢弃，没有产生任何未配对文本或乱码
    assert len(saved) == 0
    assert len(history) == 1
    assert history[0]["content"] == "你好"


# ==============================================================================
# 场景 2: RMMM 多消息模式，第 3 个 M 途中打断（M1/M2 完整，M3 半截，R 丢弃）
# ==============================================================================
def test_case_rmmm_third_message_interrupted(shell_jobs):
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="enc"
    )
    m1 = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        phase="commentary",
        content=[{"type": "output_text", "text": "步骤一完成", "annotations": []}],
    )
    m2 = ResponseOutputMessage(
        id="msg_2",
        type="message",
        role="assistant",
        status="completed",
        phase="commentary",
        content=[{"type": "output_text", "text": "步骤二完成", "annotations": []}],
    )

    events = [
        done_ev(reasoning, output_index=0),
        done_ev(m1, output_index=1),
        done_ev(m2, output_index=2),
        delta_ev("正在执行第", output_index=3),
        delta_ev("三步...", output_index=3),
        KeyboardInterrupt(),  # 在第三条消息吐字途中打断
    ]
    client = FakeStreamClient([events])
    history = [{"role": "user", "content": "多步骤执行"}]
    saved = []

    with pytest.raises(KeyboardInterrupt):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: None,
            lambda d: None,
            cache_key="k",
            drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    # 断言：R 丢弃；M1、M2 完整保留；M3 半截文字带 interrupted=True 保留
    assert not any(item.get("type") == "reasoning" for item in saved)
    assert len(saved) == 3
    assert saved[0]["content"][0]["text"] == "步骤一完成"
    assert saved[1]["content"][0]["text"] == "步骤二完成"
    assert saved[2]["content"] == "正在执行第三步..."
    assert saved[2]["interrupted"] is True


# ==============================================================================
# 场景 3: 流未收到 completed 异常截断（抛出 StreamIncompleteError 并正确闭合）
# ==============================================================================
def test_case_stream_cut_without_completed_raises_incomplete_error(shell_jobs):
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="enc"
    )
    events = [
        done_ev(reasoning, output_index=0),
        delta_ev("说到一半网络断了", output_index=1),
        # 没有任何 completed 或 done 事件，流直接终止 EOF
    ]
    client = FakeStreamClient([events])
    history = [{"role": "user", "content": "测试断流"}]
    saved = []

    with pytest.raises(StreamIncompleteError):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: None,
            lambda d: None,
            cache_key="k",
            drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    # 断言：丢弃 R，保留半截文字并标记 interrupted
    assert len(saved) == 1
    assert saved[0]["content"] == "说到一半网络断了"
    assert saved[0]["interrupted"] is True


# ==============================================================================
# 场景 4: 流中途上游抛出 APIError（捕获并保存已有文字）
# ==============================================================================
def test_case_api_error_during_stream_saves_partial_and_raises(shell_jobs):
    api_err = openai.APIError(
        "Service Unavailable",
        request=httpx2.Request("POST", "https://x"),
        body={"message": "503"},
    )
    events = [
        delta_ev("刚回答了这句", output_index=1),
        api_err,  # 服务端忽然 503 爆了
    ]
    client = FakeStreamClient([events])
    history = [{"role": "user", "content": "测试报错"}]
    saved = []

    with pytest.raises(openai.APIError):
        agent_loop(
            client,
            "fake-model",
            history,
            saved.append,
            lambda t, p: None,
            lambda d: None,
            cache_key="k",
            drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    assert len(saved) == 1
    assert saved[0]["content"] == "刚回答了这句"
    assert saved[0]["interrupted"] is True


# ==============================================================================
# 场景 5: 极端网络乱序到达（倒序 3, 1, 2, 0 到达，结算时保序 0, 1, 2, 3 交付）
# ==============================================================================
def test_case_out_of_order_parallel_tools_and_messages():
    reasoning = ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content="enc"
    )
    commentary = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        phase="commentary",
        content=[{"type": "output_text", "text": "我准备调两个工具", "annotations": []}],
    )
    tool1 = ResponseFunctionToolCall(
        type="function_call", call_id="c1", name="read_file", arguments='{"path": "a"}'
    )
    tool2 = ResponseFunctionToolCall(
        type="function_call", call_id="c2", name="read_file", arguments='{"path": "b"}'
    )

    # 模拟网络倒序混乱发包：3(Tool2), 1(Msg), 2(Tool1), 0(Reasoning)
    events = [
        done_ev(tool2, output_index=3),
        done_ev(commentary, output_index=1),
        done_ev(tool1, output_index=2),
        done_ev(reasoning, output_index=0),
        completed_ev(),
    ]

    assembler = TurnAssembler(on_delta=lambda d: None, on_text=lambda t, p: None)
    for ev in events:
        assembler.feed(ev)

    assert assembler.completed is True
    # 断言：最终交付严格按 0, 1, 2, 3 升序排列
    items = assembler.done_items
    assert len(items) == 4
    assert items[0]["type"] == "reasoning"
    assert items[1]["type"] == "message"
    assert items[2]["call_id"] == "c1"
    assert items[3]["call_id"] == "c2"

    # 工具调用列表也严格保序
    assert [c.call_id for c in assembler.calls] == ["c1", "c2"]


# ==============================================================================
# 场景 6: 换账号与自解释墓碑过滤（跳过旧 R，双剥离 ID，剔除本地键）
# ==============================================================================
def test_case_wire_id_stripping_and_stale_marker_tombstone():
    history = [
        {"role": "user", "content": "旧提问"},
        {"id": "rs_old", "type": "reasoning", "encrypted_content": "old_enc"},
        {"role": "assistant", "content": "旧回答", "interrupted": True},
        make_stale_marker(reason="invalid_encrypted_content"),  # 自解释墓碑
        {"role": "user", "content": "新提问"},
        {"id": "rs_new", "type": "reasoning", "encrypted_content": "new_enc"},
        {
            "id": "msg_new",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "新回答"}],
            "status": "completed",
        },
    ]

    wire = build_input(history)

    # 1. 墓碑本身不出现在 wire 里
    assert not any(item.get("type") == "reasoning_stale" for item in wire)

    # 2. 墓碑前的旧推理被过滤掉，新推理被保留
    reasonings = [item for item in wire if item.get("type") == "reasoning"]
    assert len(reasonings) == 1
    assert reasonings[0]["encrypted_content"] == "new_enc"
    assert "id" not in reasonings[0]  # 推理 ID 剥离

    # 3. 助手消息的 ID 剥离，interrupted 本地键被剔除
    messages = [item for item in wire if item.get("role") == "assistant"]
    assert len(messages) == 2
    assert "interrupted" not in messages[0]
    assert "id" not in messages[1]


# ==============================================================================
# 场景 7: 回合原子性时序检验（流中途 0 次落盘，completed 后一次性批量写入）
# ==============================================================================
def test_case_turn_atomicity_commit_timing(shell_jobs):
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

    saved_calls = []

    def mock_on_item(item):
        saved_calls.append(item)

    class AtomicTrackingStream:
        def __init__(self, ev_list):
            self.ev_list = ev_list

        def __iter__(self):
            for ev in self.ev_list:
                # 严格断言：在 completed 事件之前，on_item 一次都不能被调用！
                if getattr(ev, "type", None) != "response.completed":
                    assert len(saved_calls) == 0, f"在收到 completed 前提前落盘了: {ev}"
                yield ev

    events = [
        done_ev(reasoning, output_index=0),
        delta_ev("你", output_index=1),
        delta_ev("好", output_index=1),
        done_ev(msg, output_index=1),
        completed_ev(),
    ]

    class AtomicClient:
        def __init__(self):
            self.responses = self

        def create(self, **kwargs):
            return AtomicTrackingStream(events)

    history = [{"role": "user", "content": "hi"}]
    agent_loop(
        AtomicClient(),
        "fake-model",
        history,
        mock_on_item,
        lambda t, p: None,
        lambda d: None,
        cache_key="k",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )

    # 最终收到 completed 后，原子写入全部 2 项
    assert len(saved_calls) == 2
    assert saved_calls[0]["type"] == "reasoning"
    assert saved_calls[1]["type"] == "message"


# ==============================================================================
# 场景 8: 跨槽交错推送增量（task-017: 终端按块原子打印，绝无字符交织）
# ==============================================================================
def test_case_interleaved_deltas_render_sequentially(shell_jobs):
    msg1 = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        phase="commentary",
        content=[{"type": "output_text", "text": "第一段完整", "annotations": []}],
    )
    msg2 = ResponseOutputMessage(
        id="msg_2",
        type="message",
        role="assistant",
        status="completed",
        phase="final_answer",
        content=[{"type": "output_text", "text": "第二段完整", "annotations": []}],
    )

    events = [
        delta_ev("第一段", output_index=1),
        delta_ev("第二段", output_index=2),  # 异槽交错提前到达
        delta_ev("完整", output_index=1),
        delta_ev("完整", output_index=2),  # 异槽交错
        done_ev(msg1, output_index=1),
        done_ev(msg2, output_index=2),
        completed_ev(),
    ]

    client = FakeStreamClient([events])
    history = [{"role": "user", "content": "测试交错"}]
    saved = []
    deltas = []
    shown = []

    reply = agent_loop(
        client,
        "fake-model",
        history,
        saved.append,
        lambda t, p: shown.append((t, p)),
        deltas.append,
        cache_key="k",
        drain_steer=lambda: [],
        jobs=shell_jobs,
    )

    assert reply == "第二段完整"
    # 断言终端输出：第一段完整吐完后，第二段的积攒缓冲一次性顺次排空
    assert deltas == ["第一段", "完整", "第二段完整"]
    assert shown == [("第一段完整", "commentary"), ("第二段完整", "final_answer")]
    # 历史落盘保序
    assert len(saved) == 2
    assert saved[0]["id"] == "msg_1"
    assert saved[1]["id"] == "msg_2"


@pytest.mark.parametrize("include_added", [True, False])
def test_reasoning_interrupted_before_done_is_not_saved(include_added, shell_jobs):
    events = []
    if include_added:
        events.append(SimpleNamespace(
            type="response.output_item.added",
            item=SimpleNamespace(type="reasoning"),
            output_index=0,
        ))
    events.extend([
        SimpleNamespace(type="response.reasoning_summary_text.delta", delta="思考中"),
        SimpleNamespace(type="response.reasoning_summary_text.delta", delta="的内容"),
        KeyboardInterrupt(),
    ])
    saved = []
    history = [{"role": "user", "content": "你好"}]

    with pytest.raises(KeyboardInterrupt):
        agent_loop(
            FakeStreamClient([events]), "fake", history, saved.append,
            lambda text, phase: None, lambda delta: None,
            cache_key="k", drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    assert saved == []
    assert len(history) == 1


def test_interrupt_sorts_completed_and_partial_messages_by_output_index():
    assembler = TurnAssembler(on_delta=lambda delta: None, on_text=lambda text, phase: None)
    message = ResponseOutputMessage(
        id="msg_done", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": "后面的完整消息", "annotations": []}],
    )
    assembler.feed(delta_ev("前面的半截", output_index=1))
    assembler.feed(done_ev(message, output_index=2))

    settled = assembler.settle_interrupt()

    assert settled[0] == {
        "role": "assistant", "content": "前面的半截", "interrupted": True,
    }
    assert settled[1] == message.model_dump(exclude_none=True)


@pytest.mark.parametrize(
    ("event", "kind", "code", "message"),
    [
        (SimpleNamespace(type="error", code="rate_limit_exceeded", message="请求过快"),
         "error", "rate_limit_exceeded", "请求过快"),
        (SimpleNamespace(
            type="response.failed",
            response=SimpleNamespace(
                error=SimpleNamespace(code="server_error", message="上游故障")
            ),
        ), "failed", "server_error", "上游故障"),
        (SimpleNamespace(
            type="response.failed",
            response=SimpleNamespace(
                error=SimpleNamespace(code="server_error", message="上游故障"),
                incomplete_details=SimpleNamespace(reason="max_output_tokens"),
            ),
        ), "failed", "server_error", "上游故障"),
        (SimpleNamespace(
            type="response.incomplete",
            response=SimpleNamespace(incomplete_details=SimpleNamespace(reason="max_output_tokens")),
        ), "incomplete", "max_output_tokens", ""),
    ],
)
def test_terminal_failure_preserves_details_and_never_runs_tools(
    monkeypatch, event, kind, code, message
, shell_jobs):
    executed = []
    monkeypatch.setattr(agent_module, "run_tool", lambda call, *_a, **_kw: executed.append(call))
    call = ResponseFunctionToolCall(
        type="function_call", call_id="c1", name="read_file", arguments="{}",
    )
    events = [done_ev(call, output_index=0), delta_ev("已经收到", output_index=1), event]
    history = []
    saved = []

    with pytest.raises(StreamFailedError) as exc_info:
        agent_loop(
            FakeStreamClient([events]), "fake", history, saved.append,
            lambda text, phase: None, lambda delta: None,
            cache_key="k", drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    error = exc_info.value
    assert isinstance(error, StreamIncompleteError)
    assert (error.kind, error.code, error.message) == (kind, code, message)
    assert code in str(error)
    if kind == "incomplete":
        assert "回复被截断（达到最大输出长度）" in str(error)
    assert executed == []
    assert saved == [{"role": "assistant", "content": "已经收到", "interrupted": True}]
    assert history == saved


def test_stream_invalid_encrypted_content_does_not_retry_or_mark_stale(shell_jobs):
    client = FakeStreamClient([[
        SimpleNamespace(type="error", code="invalid_encrypted_content", message="无效密文"),
    ]])
    history = []
    saved = []
    with pytest.raises(StreamFailedError) as exc_info:
        agent_loop(
            client, "fake", history, saved.append, lambda text, phase: None,
            lambda delta: None, cache_key="k", drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    assert exc_info.value.code == "invalid_encrypted_content"
    assert len(client.calls) == 1
    assert history == []
    assert saved == []


def test_completed_breaks_before_later_api_error_and_executes_tools(monkeypatch, shell_jobs):
    call = ResponseFunctionToolCall(
        type="function_call", call_id="c1", name="read_file", arguments="{}",
    )
    answer = ResponseOutputMessage(
        id="m1", type="message", role="assistant", status="completed",
        content=[{"type": "output_text", "text": "完成", "annotations": []}],
    )
    api_error = openai.APIError(
        "完成后的连接错误", request=httpx2.Request("POST", "https://example.test"), body=None,
    )
    client = FakeStreamClient([
        [done_ev(call, 0), completed_ev(), api_error],
        [done_ev(answer, 0), completed_ev()],
    ])
    executed = []
    monkeypatch.setattr(
        agent_module, "run_tool", lambda item, *_a, **_kw: executed.append(item) or "ok",
    )
    monkeypatch.setattr(
        TurnAssembler, "settle_interrupt", lambda self: pytest.fail("成功后不能按中断结算")
    )
    saved = []

    reply = agent_loop(
        client, "fake", [], saved.append, lambda text, phase: None, lambda delta: None,
        cache_key="k", drain_steer=lambda: [],
        jobs=shell_jobs,
    )

    assert reply == "完成"
    assert executed == [call]
    assert [item.get("type") for item in saved] == [
        "function_call", "function_call_output", "message",
    ]


def test_refusal_is_streamed_and_saved_in_original_format(shell_jobs):
    message = ResponseOutputMessage(
        id="m1", type="message", role="assistant", status="completed",
        content=[{"type": "refusal", "refusal": "抱歉"}],
    )
    events = [
        SimpleNamespace(type="response.refusal.delta", output_index=0, delta="抱歉"),
        done_ev(message, 0), completed_ev(),
    ]
    deltas, shown, saved = [], [], []
    agent_loop(
        FakeStreamClient([events]), "fake", [], saved.append,
        lambda text, phase: shown.append(text), deltas.append,
        cache_key="k", drain_steer=lambda: [],
        jobs=shell_jobs,
    )

    assert deltas == ["抱歉"]
    assert shown == ["（模型拒绝回答）抱歉"]
    assert saved[0]["content"] == [{"type": "refusal", "refusal": "抱歉"}]


@pytest.mark.parametrize("failed", [False, True])
def test_terminal_event_closes_stream(failed, shell_jobs):
    class TrackedStream:
        def __init__(self):
            self.closed = False

        def __iter__(self):
            if failed:
                yield SimpleNamespace(type="error", code="test", message="失败")
            else:
                yield completed_ev()

        def close(self):
            self.closed = True

    stream = TrackedStream()
    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: stream))
    if failed:
        with pytest.raises(StreamFailedError):
            agent_loop(
                client, "fake", [], lambda item: None, lambda text, phase: None,
                lambda delta: None, cache_key="k", drain_steer=lambda: [],
                jobs=shell_jobs,
            )
    else:
        agent_loop(
            client, "fake", [], lambda item: None, lambda text, phase: None,
            lambda delta: None, cache_key="k", drain_steer=lambda: [],
            jobs=shell_jobs,
        )
    assert stream.closed


@pytest.mark.parametrize("outcome", ["interrupt", "api_error", "failed", "completed"])
def test_close_failure_does_not_replace_stream_outcome(outcome, shell_jobs):
    api_error = openai.APIError(
        "原始网络错误", request=httpx2.Request("POST", "https://example.test"), body=None,
    )

    class BrokenCloseStream:
        def __iter__(self):
            if outcome == "interrupt":
                raise KeyboardInterrupt("原始中断")
            if outcome == "api_error":
                raise api_error
            if outcome == "failed":
                yield SimpleNamespace(type="error", code="upstream_error", message="上游故障")
            else:
                yield completed_ev()

        def close(self):
            raise OSError("关闭连接失败")

    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: BrokenCloseStream()))
    args = (client, "fake", [], lambda item: None, lambda text, phase: None, lambda delta: None)
    kwargs = {
        "cache_key": "k", "drain_steer": lambda: [], "on_usage": lambda a, b: None,
        "jobs": shell_jobs,
    }
    if outcome == "completed":
        assert agent_loop(*args, **kwargs) == ""
    elif outcome == "interrupt":
        with pytest.raises(KeyboardInterrupt, match="原始中断"):
            agent_loop(*args, **kwargs)
    elif outcome == "api_error":
        with pytest.raises(openai.APIError, match="原始网络错误") as exc_info:
            agent_loop(*args, **kwargs)
        assert exc_info.value is api_error
    else:
        with pytest.raises(StreamFailedError) as exc_info:
            agent_loop(*args, **kwargs)
        assert exc_info.value.code == "upstream_error"


def test_interrupted_refusal_preserves_types_and_replays_plain_text(shell_jobs):
    events = [
        delta_ev("前文。", output_index=0),
        SimpleNamespace(type="response.refusal.delta", output_index=0, delta="抱歉，"),
        SimpleNamespace(type="response.refusal.delta", output_index=0, delta="我不能继续"),
        SimpleNamespace(type="error", code="test_error", message="断流"),
    ]
    saved = []
    with pytest.raises(StreamFailedError):
        agent_loop(
            FakeStreamClient([events]), "fake", [], saved.append,
            lambda text, phase: None, lambda delta: None,
            cache_key="k", drain_steer=lambda: [],
            jobs=shell_jobs,
        )

    assert saved == [{
        "role": "assistant",
        "content": [
            {"type": "output_text", "text": "前文。"},
            {"type": "refusal", "refusal": "抱歉，我不能继续"},
        ],
        "interrupted": True,
    }]
    assert build_input(saved) == [{"role": "assistant", "content": "前文。抱歉，我不能继续"}]


@pytest.mark.parametrize("reason", ["max_output_tokens", None])
def test_failed_event_preserves_incomplete_reason_when_error_missing(reason, shell_jobs):
    failure = SimpleNamespace(
        type="response.failed",
        response=SimpleNamespace(error=None, incomplete_details=SimpleNamespace(reason=reason)),
    )
    with pytest.raises(StreamFailedError) as exc_info:
        agent_loop(
            FakeStreamClient([[failure]]), "fake", [], lambda item: None,
            lambda text, phase: None, lambda delta: None,
            cache_key="k", drain_steer=lambda: [],
            jobs=shell_jobs,
        )
    assert exc_info.value.kind == "failed"
    assert exc_info.value.code == reason
    if reason is not None:
        assert reason in str(exc_info.value)

