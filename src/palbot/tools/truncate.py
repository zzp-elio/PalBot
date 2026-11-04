def truncate_output(text: str, max_chars: int) -> str:
    """工具输出过长时进行截断。"""
    if len(text) <= max_chars:
        return text

    head_len = max_chars // 2
    tail_len = max_chars // 4
    head = text[:head_len]
    tail = text[-tail_len:] if tail_len > 0 else ""

    return f"{head}\n\n[已截断：共 {len(text)} 字符，省略中间部分]\n\n{tail}"
