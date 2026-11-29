import socket
import struct

import pytest

from palbot.tasks.worker_protocol import MAX_FRAME, receive


@pytest.mark.parametrize("frame", [
    struct.pack("!I", MAX_FRAME + 1), struct.pack("!I", 100) + b"{",
])
def test_invalid_protocol_frame(frame):
    left, right = socket.socketpair()
    with left, right:
        left.sendall(frame)
        left.shutdown(socket.SHUT_WR)
        with pytest.raises(ValueError):
            receive(right)
