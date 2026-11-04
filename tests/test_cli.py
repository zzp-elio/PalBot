from palbot.agent.loop import TurnResult
from palbot.cli import repl
from palbot.messages import Message, TextBlock, user_text


def test_repl_two_turns_then_exit() -> None:
    inputs = ["你好", "介绍一下你自己", "/exit"]
    printed: list[str] = []

    def mock_input(prompt: str) -> str:
        assert prompt == "你> "
        return inputs.pop(0)

    def mock_print(text: str) -> None:
        printed.append(text)

    def mock_turn(history: list[Message], text: str) -> TurnResult:
        assistant_msg = Message(
            role="assistant",
            content=(TextBlock(text=f"echo {text}"),),
        )
        new_history = [*history, user_text(text), assistant_msg]
        return TurnResult(
            messages=new_history,
            final_text=f"echo {text}",
            tool_rounds=0,
            stop="end",
        )

    history = repl(turn=mock_turn, input_fn=mock_input, print_fn=mock_print)

    assert len(printed) == 2
    assert printed[0] == "PalBot> echo 你好"
    assert printed[1] == "PalBot> echo 介绍一下你自己"
    assert len(history) == 4


def test_repl_eof_error() -> None:
    def mock_input(prompt: str) -> str:
        raise EOFError()

    history = repl(turn=lambda h, t: None, input_fn=mock_input)  # type: ignore
    assert history == []
