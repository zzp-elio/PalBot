"""Telegram Markdown 转换只产生可安全发送的单条正文和实体。"""

import pytest

from palbot.channels import telegram_format
from palbot.channels.telegram_format import format_short_message


def test_formatting_and_utf16_offsets():
    text, entities = format_short_message(
        "😊 👨‍👩‍👧‍👦 **粗体** 和 *斜体*、`<>&`\n\n"
        "```py\na < b\n```\n\n[链接](https://example.com/path)",
    )
    encoded = text.encode("utf-16-le")
    parts = {
        entity.type: encoded[2 * entity.offset:2 * (entity.offset + entity.length)].decode(
            "utf-16-le",
        )
        for entity in entities
    }
    assert parts == {
        "bold": "粗体", "italic": "斜体", "code": "<>&", "pre": "a < b", "text_link": "链接",
    }
    assert entities[-2].language == "py"
    assert entities[-1].url == "https://example.com/path"


@pytest.mark.parametrize("source", ["**未闭合", "`未闭合", "snake_case"])
def test_incomplete_markers_remain_literal(source):
    assert format_short_message(source) == (source, [])


def test_paragraphs_lists_and_headings_without_decorations():
    text, _ = format_short_message("# 标题\n\n正文\n\n- 一\n- 二\n\n1. three\n2. four")
    assert text.rstrip() == "标题\n\n正文\n\n- 一\n- 二\n\n1. three\n2. four"


def test_unsafe_links_leave_visible_text():
    text, entities = format_short_message(
        "[JS](javascript:alert(1)) [data](data:text/plain,hello) "
        "[网页](http://example.com) [邮箱](mailto:hi@example.com) [频道](tg://resolve?domain=bot)",
    )
    assert text == "JS data 网页 邮箱 频道"
    assert [entity.url for entity in entities] == [
        "http://example.com", "mailto:hi@example.com", "tg://resolve?domain=bot",
    ]


@pytest.mark.parametrize("source", ["<img src='example'>", "中" * 4097, "😊" * 2049])
def test_empty_or_oversized_conversion_falls_back(source):
    assert format_short_message(source) is None


def test_conversion_exception_falls_back(monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("fixture parse failure")

    monkeypatch.setattr(telegram_format, "convert", fail)
    assert format_short_message("**原文**") is None


def test_long_source_stays_plain_even_if_markup_would_make_it_shorter():
    assert format_short_message("**" + "中" * 4096 + "**") is None
