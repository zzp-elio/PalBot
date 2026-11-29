"""网络报文与协议适配层（Wire Protocol Adapter）。

负责本地会话数据与 OpenAI Responses API 传输报文之间的适配、清洗与多模态惰性注水。
纯函数设计，不改变传入的原始历史数据。
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from palbot.context.session import parse_recorded_at
from palbot.logs import event
from palbot.media.store import MediaStore

if TYPE_CHECKING:
    from palbot.media.stt import Transcriber

logger = logging.getLogger(__name__)

# 本地专有字段：仅用于本地会话记录和控制流，绝不发给上游 API。
# 例如 "interrupted" 记录该消息因用户按 Ctrl+C 或断流而被打断；
# 若发给 API，OpenAI 网关会报 400 Extra inputs are not permitted。
LOCAL_KEYS: tuple[str, ...] = (
    "interrupted", "input_source", "recorded_at", "message_id", "source_message_ids",
    "question_replies", "telegram_reply",
)


def format_recorded_time(value: object) -> str:
    """用时间戳自带的 UTC 偏移格式化记录时间，精确到分钟。"""
    timestamp = parse_recorded_at(value)
    if timestamp is None or timestamp.tzinfo is None:
        return ""
    offset = timestamp.strftime("%z")
    return f"[{timestamp.date().isoformat()} {timestamp:%H:%M} UTC{offset[:3]}:{offset[3:5]}]"


def make_stale_marker(reason: str = "invalid_encrypted_content") -> dict[str, str]:
    """生成一条自解释的推理失效墓碑标记（Tombstone）。"""
    return {
        "type": "reasoning_stale",
        "reason": reason,
    }


def _audio_text(
    block: dict[str, Any], store: MediaStore, transcriber: Transcriber | None,
) -> dict[str, str]:
    name = block.get("file_name") or "音频"
    media_id = block.get("media_id")
    path = None
    display_path = None
    reason = "provider_none"
    try:
        if block.get("file_path"):
            display_path = Path(block["file_path"]).expanduser().absolute()
        # 优先转写入库副本，避免原文件变化后以旧哈希保存新内容。
        if isinstance(media_id, str) and media_id:
            path = store.get_file(media_id)
        path = path or display_path
        if transcriber is not None:
            if path is not None:
                text, reason = transcriber.transcribe(
                    media_id if isinstance(media_id, str) else "", path,
                )
                if text is not None:
                    speech = text or "（未识别到语音）"
                    return {"type": "input_text", "text": f"[语音转写 {name}]：{speech}"}
            else:
                reason = "decode_failed"
    except Exception:
        reason = "error"
    event(logger, "stt.failed", level=logging.WARNING, reason=reason, media_id=media_id)
    location = display_path or path
    suffix = f"，文件在 {location.absolute()}" if location is not None else ""
    return {"type": "input_text", "text": f"[音频 {name} 未能自动转写{suffix}]"}


def _hydrate_content_blocks(
    blocks: list[dict[str, Any]], media_store: MediaStore,
    transcriber: Transcriber | None = None,
    *,
    user_message: bool = False,
) -> list[dict[str, Any]]:
    """对内容块列表进行惰性注水，将本地 media_id 展开为符合 OpenAI 规范的 Data URL。

    对于带有 envelope: True 的多模态块（Codex 规范），生成 XML 标签包络：
    <image name="[Image #1]" path="...">
    input_image
    </image>
    并遵从注意力末尾偏置：所有媒体包络置于最前，用户提问文本（input_text）置于最后。
    """
    has_envelope = user_message and any(
        isinstance(b, dict) and b.get("envelope")
        for b in blocks
    )

    if not has_envelope:
        # 工具结果原位替换。旧版用户附件没有包络，语音仍放在提问前。
        hydrated: list[dict[str, Any]] = []
        user_audio: list[dict[str, str]] = []
        for block in blocks:
            b_type = block.get("type")

            # 文本块
            if b_type in ("input_text", "text"):
                hydrated.append({
                    "type": "input_text",
                    "text": str(block.get("text", "")),
                })
                continue

            # 图片块
            if b_type in ("input_image", "image"):
                # 如果已经存在合规的完整 image_url，直接复用
                if block.get("image_url") and isinstance(block.get("image_url"), str):
                    hydrated.append({
                        "type": "input_image",
                        "image_url": block["image_url"],
                        "detail": block.get("detail", "auto"),
                    })
                    continue

                media_id = block.get("media_id")
                raw_data = None
                if media_id:
                    raw_data = media_store.read_bytes(media_id)
                elif block.get("file_path"):
                    p = Path(block["file_path"])
                    if p.is_file():
                        raw_data = p.read_bytes()

                if raw_data:
                    compressed_bytes, mime = media_store.compress_image_if_needed(raw_data)
                    b64_str = base64.b64encode(compressed_bytes).decode("utf-8")
                    hydrated.append({
                        "type": "input_image",
                        "image_url": f"data:{mime};base64,{b64_str}",
                        "detail": block.get("detail", "auto"),
                    })
                else:
                    # 优雅降级：文件丢失时不崩溃，替换为占位文本
                    name = block.get("file_name", "未知图片")
                    hydrated.append({
                        "type": "input_text",
                        "text": f"[图片缺失或无法读取: {name}]",
                    })
                continue

            if b_type in ("input_audio", "audio"):
                target = user_audio if user_message else hydrated
                target.append(_audio_text(block, media_store, transcriber))
                continue

            # 其他未识别块，安全透传
            hydrated.append(block)
        return user_audio + hydrated

    # 有 envelope: True 的 Codex 风格包络处理
    media_envelope_items: list[dict[str, Any]] = []
    text_items: list[dict[str, Any]] = []
    other_items: list[dict[str, Any]] = []

    for block in blocks:
        b_type = block.get("type")

        if b_type in ("input_text", "text"):
            text_val = str(block.get("text", "")).strip()
            if text_val:
                text_items.append({
                    "type": "input_text",
                    "text": text_val,
                })
            continue

        if b_type in ("input_image", "image"):
            label = block.get("label", "[Image #1]")
            path_str = block.get("file_path") or block.get("file_name", "")
            img_block = None

            if block.get("image_url") and isinstance(block.get("image_url"), str):
                img_block = {
                    "type": "input_image",
                    "image_url": block["image_url"],
                    "detail": block.get("detail", "auto"),
                }
            else:
                media_id = block.get("media_id")
                raw_data = None
                if media_id:
                    raw_data = media_store.read_bytes(media_id)
                elif block.get("file_path"):
                    p = Path(block["file_path"])
                    if p.is_file():
                        raw_data = p.read_bytes()

                if raw_data:
                    compressed_bytes, mime = media_store.compress_image_if_needed(raw_data)
                    b64_str = base64.b64encode(compressed_bytes).decode("utf-8")
                    img_block = {
                        "type": "input_image",
                        "image_url": f"data:{mime};base64,{b64_str}",
                        "detail": block.get("detail", "auto"),
                    }
                else:
                    name = block.get("file_name", "未知图片")
                    other_items.append({
                        "type": "input_text",
                        "text": f"[图片缺失或无法读取: {name}]",
                    })
                    continue

            # Codex 规范三段式包络
            media_envelope_items.append({
                "type": "input_text",
                "text": f'<image name="{label}" path="{path_str}">',
            })
            media_envelope_items.append(img_block)
            media_envelope_items.append({
                "type": "input_text",
                "text": "</image>",
            })
            continue

        if b_type in ("input_audio", "audio"):
            media_envelope_items.append(_audio_text(block, media_store, transcriber))
            continue

        other_items.append(block)

    # 严格遵从注意力末尾偏置：媒体包络在前，提问文字在最后
    return media_envelope_items + other_items + text_items


def to_wire(
    item: dict[str, Any], media_store: MediaStore | None = None,
    transcriber: Transcriber | None = None,
) -> dict[str, Any]:
    """将单条历史字典清洗并注水为合规的 API wire 字典。

    规则：
    1. 剔除 LOCAL_KEYS（如 interrupted）；
    2. 剥离 reasoning 的 id（store=False 下 id 毫无意义）；
    3. 剥离 assistant message 的 id（规避网关的父子配对校验）；
    4. 对用户消息中的多模态 content 做惰性注水（读取本地二进制并压缩转 Base64）；
    5. 将旧版的独立音频项还原成用户文字消息；
    6. 给用户消息的请求副本加记录时间前缀（后台通知除外）；
    7. 保留语义核心字段（role, content, status, phase, encrypted_content 等）。
    """
    store = media_store or MediaStore()
    out = {k: v for k, v in item.items() if k not in LOCAL_KEYS}

    if out.get("type") in ("reasoning", "message") or out.get("role") == "assistant":
        out.pop("id", None)

    content = out.get("content")
    if (
        item.get("interrupted")
        and out.get("role") == "assistant"
        and isinstance(content, list)
        and all(
            isinstance(part, dict) and part.get("type") in ("output_text", "refusal")
            for part in content
        )
        and any(part.get("type") == "refusal" for part in content)
    ):
        # 半截拒答只在本地保留类型；回传时作为普通助手文本，不伪造完成快照。
        content = "".join(
            part.get("refusal", "") if part["type"] == "refusal" else part.get("text", "")
            for part in content
        )
        out["content"] = content
    if out.get("type") in ("input_audio", "audio"):
        out = {"role": "user", "content": [_audio_text(out, store, transcriber)]}
    elif isinstance(content, list):
        out["content"] = _hydrate_content_blocks(
            content, store, transcriber, user_message=out.get("role") == "user",
        )

    if out.get("role") == "user" and (quote := item.get("telegram_reply")):
        context = f"[Telegram 引用 #{quote['message_id']}] {quote['text']}"
        if isinstance(out.get("content"), list):
            out["content"].append({"type": "input_text", "text": context})
        else:
            out["content"] = f"{context}\n{out['content']}"

    if out.get("role") == "user" and item.get("input_source") != "task_notification":
        prefix = format_recorded_time(item.get("recorded_at"))
        content = out.get("content")
        if prefix and isinstance(content, str) and not content.startswith(prefix):
            out["content"] = f"{prefix} {content}"
        elif prefix and isinstance(content, list):
            block = {"type": "input_text", "text": prefix}
            if not content or content[0] != block:
                content.insert(0, block)

    if out.get("type") == "function_call_output":
        output = out.get("output")
        if isinstance(output, list):
            out["output"] = _hydrate_content_blocks(output, store, transcriber)

    return out


def build_input(
    history: list[dict[str, Any]], media_store: MediaStore | None = None,
    transcriber: Transcriber | None = None,
) -> list[dict[str, Any]]:
    """将本地历史列表转换为发往 OpenAI Responses API 的 input 列表。

    处理逻辑：
    1. 扫描最后一个 reasoning_stale 墓碑的位置；
    2. 跳过所有 reasoning_stale 墓碑本身（墓碑只存本地，不发给 API）；
    3. 跳过最后一个墓碑之前产生的所有旧 reasoning（防止发送无效密文踩 400）；
    4. 其余项逐条调用 to_wire 清洗与注水后输出。
    """
    last_stale_idx = -1
    for idx, item in enumerate(history):
        if item.get("type") == "reasoning_stale":
            last_stale_idx = idx

    store = media_store or MediaStore()
    result: list[dict[str, Any]] = []
    for idx, item in enumerate(history):
        item_type = item.get("type")
        if item_type == "reasoning_stale":
            continue
        if item_type == "reasoning" and idx < last_stale_idx:
            continue

        result.append(to_wire(item, store, transcriber))
    return result
