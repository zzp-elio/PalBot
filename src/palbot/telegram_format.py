"""把可放进单条 Telegram 消息的 Markdown 转成正文和实体。"""

from telegram import MessageEntity
from telegramify_markdown import convert
from telegramify_markdown.config import RenderConfig
from telegramify_markdown.entity import utf16_len

MESSAGE_LIMIT = 4096
_LINK_PREFIXES = ("http://", "https://", "mailto:", "tg:")
_TEXT_ENTITIES = frozenset(("bold", "italic", "underline", "code", "pre", "text_link"))


def format_short_message(markdown: str) -> tuple[str, list[MessageEntity]] | None:
    """转换失败或超长时返回 None，由调用方发送原文。"""
    # 原文也必须能单条重发，实体失败时才无需换成多段发送流程。
    if len(markdown) > MESSAGE_LIMIT:
        return None
    try:
        config = RenderConfig.isolated()
        symbols = config.markdown_symbol
        for level in range(1, 7):
            setattr(symbols, f"heading_level_{level}", "")
        symbols.link = symbols.image = ""
        symbols.unordered_list_item = "-"
        text, entities = convert(markdown, latex_escape=False, config=config)
        if not text.strip() or max(len(text), utf16_len(text)) > MESSAGE_LIMIT:
            return None
        return text, [
            MessageEntity(
                entity.type, entity.offset, entity.length,
                url=entity.url, language=entity.language,
            )
            for entity in entities
            if entity.type in _TEXT_ENTITIES
            and (
                entity.type != "text_link" or (entity.url or "").lower().startswith(_LINK_PREFIXES)
            )
        ]
    except Exception:
        # 排版失败时保留原文，正文与解析错误都无需写入日志。
        return None
