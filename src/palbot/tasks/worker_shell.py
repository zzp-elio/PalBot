"""工作命令的进程组看守。许可前无命令，连接断开时回收本组。"""

import os
import select
import signal
import socket
import subprocess
import sys
import time

from palbot.tasks.worker_protocol import receive, send


def group_alive(group: int) -> bool:
    """只探测已登记的组。PID 被其他组占用时，停写证据不充分。"""
    try:
        if os.getpgid(group) != group:
            return True
    except ProcessLookupError:
        # 组长退出后，同组后代仍可能写入。
        pass
    except PermissionError:
        return True
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _has_other_members() -> bool:
    # 只检查自己的组。ps 单独成组，不把检查器自己算入结果。
    result = subprocess.run(
        ["/bin/ps", "-axo", "pid=,pgid=,stat="], capture_output=True, text=True,
        start_new_session=True, timeout=2, check=True,
    )
    return any(
        int(pid) != os.getpid() and int(group) == os.getpgrp() and not state.startswith("Z")
        for pid, group, state in (line.split() for line in result.stdout.splitlines())
    )


def _term(_signum: int, _frame: object) -> None:
    # 保持组长存活，直到本组已静止或由组长向自身组发送 KILL。
    pass


def _stop_group() -> None:
    os.killpg(os.getpgrp(), signal.SIGTERM)
    time.sleep(0.2)
    os.killpg(os.getpgrp(), signal.SIGKILL)


def main(fd: int, nonce: str | None = None) -> int:
    signal.signal(signal.SIGTERM, _term)
    with socket.socket(fileno=fd) as lease:
        try:
            if nonce is not None:
                send(lease, {"pid": os.getpid(), "nonce": nonce})
            config = receive(lease)
        except EOFError:
            return 1
        if select.select([lease], [], [], 0)[0]:
            return 1
        try:
            # 不传租约 FD，命令本身无法维持看守的连接。
            proc = subprocess.Popen(
                config["args"], shell=config["shell"], cwd=config["cwd"],
                stdin=subprocess.DEVNULL, close_fds=True, env=config.get("env"),
            )
            while True:
                if select.select([lease], [], [], 0.05)[0]:
                    _stop_group()
                if proc.poll() is not None and not _has_other_members():
                    return proc.returncode if proc.returncode >= 0 else 128 - proc.returncode
        except BaseException:
            _stop_group()
            raise


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else None))
