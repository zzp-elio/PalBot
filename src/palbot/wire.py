"""网络报文与协议适配层（Wire Protocol Adapter）。

负责本地会话数据（Session History）与 OpenAI Responses API 传输报文（Wire Input）之间的适配与清洗。
纯函数设计，不依赖外部 I/O，不改变传入的原始数据结构。
"""

from typing import Any

# 本地专有字段：仅用于本地会话记录和控制流，绝不发给上游 API。
# 例如 "interrupted" 记录该消息因用户按 Ctrl+C 或断流而被打断；
# 若发给 API，OpenAI 网关会报 400 Extra inputs are not permitted。
LOCAL_KEYS: tuple[str, ...] = ("interrupted",)


def make_stale_marker(reason: str = "invalid_encrypted_content") -> dict[str, str]:
    """生成一条自解释的推理失效墓碑标记（Tombstone）。

    为什么需要墓碑标记：
    1. 会话文件是只追加（Append-only）日志，严禁直接去文件前面 seek 修改或删除旧行，避免文件损坏；
    2. 中转站多账号轮询或重启时，旧账号签发的密文（encrypted_content）当前账号解不开；
    3. 在会话末尾追加此墓碑，跨重启也能记住"旧推理密文已失效"，避免每次启动都踩 400。
    """
    return {
        "type": "reasoning_stale",
        "reason": reason,
    }


def to_wire(item: dict[str, Any]) -> dict[str, Any]:
    """将单条历史字典清洗为合规的 API wire 字典。

    规则：
    1. 剔除 LOCAL_KEYS（如 interrupted）；
    2. 剥离 reasoning 的 id：在 store=False 下 id 毫无意义；
    3. 剥离 assistant message 的 id：规避官方网关的父子配对校验（Pairing Validation）
       与中转代理的连接作用域校验（401/400 connection-scoped error）；
    4. 保留语义核心字段（role, content, status, phase, encrypted_content 等）。
    """
    out = {k: v for k, v in item.items() if k not in LOCAL_KEYS}
    if out.get("type") in ("reasoning", "message") or out.get("role") == "assistant":
        out.pop("id", None)
    return out


def build_input(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """将本地历史列表转换为发往 OpenAI Responses API 的 input 列表。

    处理逻辑：
    1. 扫描最后一个 reasoning_stale 墓碑的位置；
    2. 跳过所有 reasoning_stale 墓碑本身（墓碑只存本地，不发给 API）；
    3. 跳过最后一个墓碑之前产生的所有旧 reasoning（防止发送无效密文踩 400）；
    4. 其余项逐条调用 to_wire 清洗后输出。
    """
    last_stale_idx = -1
    for idx, item in enumerate(history):
        if item.get("type") == "reasoning_stale":
            last_stale_idx = idx

    result: list[dict[str, Any]] = []
    for idx, item in enumerate(history):
        item_type = item.get("type")
        if item_type == "reasoning_stale":
            continue
        if item_type == "reasoning" and idx < last_stale_idx:
            continue
        result.append(to_wire(item))
    return result
