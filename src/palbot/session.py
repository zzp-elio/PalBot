"""会话历史持久化：追加写 JSONL、启动时加载并修复未配对工具调用。"""

import json
import logging
from datetime import datetime
from pathlib import Path

from palbot.logs import event

logger = logging.getLogger(__name__)


def repair_unpaired_calls(
    history: list[dict], output: str = "程序异常退出，工具结果缺失"
) -> list[dict]:
    """找出没有对应 output 的 function_call，生成中断 output 追加到 history 末尾并返回。"""
    output_call_ids = {
        item["call_id"]
        for item in history
        if item.get("type") == "function_call_output" and "call_id" in item
    }
    repaired: list[dict] = []
    for item in history:
        if item.get("type") == "function_call":
            call_id = item.get("call_id")
            if call_id and call_id not in output_call_ids:
                output_call_ids.add(call_id)
                new_item = {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": output,
                }
                repaired.append(new_item)
    history.extend(repaired)
    return repaired


def append_items(path: Path, items: list[dict]) -> None:
    """追加写入若干 history 项到 JSONL 文件，每项附带当前时间戳。"""
    if not items:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for item in items:
            entry = {
                "type": "item",
                "ts": datetime.now().astimezone().isoformat(),
                "item": item,
            }
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()


def load_history(path: Path) -> list[dict]:
    """从 JSONL 读取历史记录，跳过坏行与非 item 行，并修复未配对工具调用。"""
    if not path.exists():
        event(logger, "session.repair", repaired_count=0)
        return []
    history: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict) and entry.get("type") == "item" and "item" in entry:
            history.append(entry["item"])
    repaired = repair_unpaired_calls(history)
    if repaired:
        append_items(path, repaired)
    event(logger, "session.repair", repaired_count=len(repaired))
    return history
