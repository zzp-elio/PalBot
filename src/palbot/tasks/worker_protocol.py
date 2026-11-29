"""单班私有通道的有界 JSON 帧。"""

import json
import socket
import struct
from typing import Any

VERSION = 1
MAX_FRAME = 1024 * 1024


def _read(sock: socket.socket, count: int) -> bytes:
    data = bytearray()
    while len(data) < count:
        block = sock.recv(count - len(data))
        if not block:
            if not data:
                raise EOFError
            raise ValueError("不完整的 Worker 帧")
        data.extend(block)
    return bytes(data)


def receive(sock: socket.socket) -> dict[str, Any]:
    size = struct.unpack("!I", _read(sock, 4))[0]
    if not 0 < size <= MAX_FRAME:
        raise ValueError("Worker 帧大小无效")
    try:
        data = json.loads(_read(sock, size))
    except EOFError as exc:
        raise ValueError("不完整的 Worker 帧") from exc
    if not isinstance(data, dict):
        raise ValueError("Worker 帧需要对象")
    return data


def send(sock: socket.socket, data: dict[str, Any]) -> None:
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    if not 0 < len(payload) <= MAX_FRAME:
        raise ValueError("Worker 帧超出上限")
    sock.sendall(struct.pack("!I", len(payload)) + payload)
