from palbot.tools.truncate import truncate_output


def test_truncate_not_exceeding() -> None:
    text = "短文本无需截断"
    assert truncate_output(text, max_chars=50) == text


def test_truncate_exceeding() -> None:
    text = "A" * 100 + "MIDDLE" + "Z" * 100
    res = truncate_output(text, max_chars=40)

    assert "[已截断：共 206 字符，省略中间部分]" in res
    assert res.startswith("A" * 20)
    assert res.endswith("Z" * 10)
    assert len(res) < len(text)
