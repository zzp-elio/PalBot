"""网络报文与协议适配层（Wire Protocol Adapter）。

负责本地会话数据与 OpenAI Responses API 传输报文之间的适配、清洗与多模态惰性注水。
纯函数设计，不改变传入的原始历史数据。
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from palbot.media import MediaStore

# 本地专有字段：仅用于本地会话记录和控制流，绝不发给上游 API。
# 例如 "interrupted" 记录该消息因用户按 Ctrl+C 或断流而被打断；
# 若发给 API，OpenAI 网关会报 400 Extra inputs are not permitted。
LOCAL_KEYS: tuple[str, ...] = ("interrupted", "input_source")


def make_stale_marker(reason: str = "invalid_encrypted_content") -> dict[str, str]:
    """生成一条自解释的推理失效墓碑标记（Tombstone）。"""
    return {
        "type": "reasoning_stale",
        "reason": reason,
    }


def _hydrate_content_blocks(
    blocks: list[dict[str, Any]], media_store: MediaStore
) -> list[dict[str, Any]]:
    """对内容块列表进行惰性注水，将本地 media_id 展开为符合 OpenAI 规范的 Data URL。

    对于带有 envelope: True 的多模态块（Codex 规范），生成 XML 标签包络：
    <image name="[Image #1]" path="...">
    input_image
    </image>
    并遵从注意力末尾偏置：所有媒体包络置于最前，用户提问文本（input_text）置于最后。
    """
    has_envelope = any(
        isinstance(b, dict) and b.get("envelope")
        for b in blocks
    )

    if not has_envelope:
        # 兼容传统无包络的内容块（如工具输出回传等），保持原始顺序与格式
        hydrated: list[dict[str, Any]] = []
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

            # 其他未识别块，安全透传
            hydrated.append(block)
        return hydrated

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
            label = block.get("label", "[Audio #1]")
            path_str = block.get("file_path") or block.get("file_name", "")
            media_id = block.get("media_id")
            raw_data = None
            if media_id:
                raw_data = media_store.read_bytes(media_id)
            elif block.get("file_path"):
                p = Path(block["file_path"])
                if p.is_file():
                    raw_data = p.read_bytes()

            if raw_data:
                b64_str = base64.b64encode(raw_data).decode("utf-8")
                mime = block.get("mime_type", "audio/wav")
                fmt = "wav" if mime.endswith("wav") else "mp3"
                aud_block = {
                    "type": "input_audio",
                    "data": b64_str,
                    "format": fmt,
                    "input_audio": {
                        "data": b64_str,
                        "format": fmt,
                    },
                }
                media_envelope_items.append({
                    "type": "input_text",
                    "text": f'<audio name="{label}" path="{path_str}">',
                })
                media_envelope_items.append(aud_block)
                media_envelope_items.append({
                    "type": "input_text",
                    "text": "</audio>",
                })
            else:
                name = block.get("file_name", "未知音频")
                other_items.append({
                    "type": "input_text",
                    "text": f"[音频缺失或无法读取: {name}]",
                })
            continue

        other_items.append(block)

    # 严格遵从注意力末尾偏置：媒体包络在前，提问文字在最后
    return media_envelope_items + other_items + text_items


def to_wire(item: dict[str, Any], media_store: MediaStore | None = None) -> dict[str, Any]:
    """将单条历史字典清洗并注水为合规的 API wire 字典。

    规则：
    1. 剔除 LOCAL_KEYS（如 interrupted）；
    2. 剥离 reasoning 的 id（store=False 下 id 毫无意义）；
    3. 剥离 assistant message 的 id（规避网关的父子配对校验）；
    4. 对用户消息中的多模态 content 做惰性注水（读取本地二进制并压缩转 Base64）；
    5. 对独立的 input_audio 项做音频注水；
    6. 保留语义核心字段（role, content, status, phase, encrypted_content 等）。
    """
    store = media_store or MediaStore()
    out = {k: v for k, v in item.items() if k not in LOCAL_KEYS}

    if out.get("type") in ("reasoning", "message") or out.get("role") == "assistant":
        out.pop("id", None)

    # 1. 独立音频项：type == "input_audio"
    if out.get("type") == "input_audio":
        media_id = out.get("media_id")
        raw_data = None
        if media_id:
            raw_data = store.read_bytes(media_id)
        elif out.get("file_path"):
            p = Path(out["file_path"])
            if p.is_file():
                raw_data = p.read_bytes()

        if raw_data:
            b64_str = base64.b64encode(raw_data).decode("utf-8")
            mime = out.get("mime_type", "")
            fmt = "wav" if mime.endswith("wav") else "mp3"
            return {
                "type": "input_audio",
                "input_audio": {
                    "data": b64_str,
                    "format": fmt,
                },
            }

    # 2. 消息项：type == "message" 或带有 role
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
    if isinstance(content, list):
        out["content"] = _hydrate_content_blocks(content, store)

    # 3. 工具结果项：type == "function_call_output"
    if out.get("type") == "function_call_output":
        output = out.get("output")
        if isinstance(output, list):
            out["output"] = _hydrate_content_blocks(output, store)

    return out


def build_input(
    history: list[dict[str, Any]], media_store: MediaStore | None = None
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

        # 若 message 混入了 input_audio 块，因 Responses API 规范中 input_audio 为顶级 Item，
        # 此处自动平滑拆解为规范的 message 项与顶级 input_audio 项。
        content = item.get("content")
        if isinstance(content, list) and any(
            isinstance(b, dict) and b.get("type") == "input_audio" and not b.get("envelope")
            for b in content
        ):
            non_audio_blocks = [
                b for b in content if isinstance(b, dict) and b.get("type") != "input_audio"
            ]
            audio_blocks = [
                b for b in content if isinstance(b, dict) and b.get("type") == "input_audio"
            ]

            if non_audio_blocks:
                msg_copy = {k: v for k, v in item.items() if k != "content"}
                msg_copy["content"] = non_audio_blocks
                result.append(to_wire(msg_copy, store))

            for ab in audio_blocks:
                audio_item = {
                    "type": "input_audio",
                    "media_id": ab.get("media_id"),
                    "file_path": ab.get("file_path"),
                    "mime_type": ab.get("mime_type", "audio/wav"),
                }
                result.append(to_wire(audio_item, store))
            continue

        # 若 function_call_output 混入了 input_audio 块，同理平滑拆解为
        # 规范的 function_call_output（保留说明文本与图片）和顶级 input_audio 项。
        output = item.get("output")
        if item_type == "function_call_output" and isinstance(output, list) and any(
            isinstance(b, dict) and b.get("type") == "input_audio" for b in output
        ):
            non_audio_blocks = [
                b for b in output if isinstance(b, dict) and b.get("type") != "input_audio"
            ]
            audio_blocks = [
                b for b in output if isinstance(b, dict) and b.get("type") == "input_audio"
            ]

            fc_copy = {k: v for k, v in item.items() if k != "output"}
            fc_copy["output"] = non_audio_blocks if non_audio_blocks else "已读取音频文件"
            result.append(to_wire(fc_copy, store))

            for ab in audio_blocks:
                audio_item = {
                    "type": "input_audio",
                    "media_id": ab.get("media_id"),
                    "file_path": ab.get("file_path"),
                    "mime_type": ab.get("mime_type", "audio/wav"),
                }
                result.append(to_wire(audio_item, store))
            continue

        result.append(to_wire(item, store))
    return result
