#!/bin/sh
# 仅测试夹具。保留临时目录供审查收据与进程见证。
set -eu

source_dir=$(CDPATH='' cd "$(dirname "$0")/.." && pwd -P)
uv_bin=$(command -v uv)
[ -x "$source_dir/.venv/bin/python" ] || {
    printf '%s\n' '需要仓库已有的 .venv，本脚本不会安装依赖。' >&2
    exit 1
}
run_dir=$(mktemp -d "${TMPDIR:-/tmp}/palbot-workflow.XXXXXXXX")
run_dir=$(CDPATH='' cd "$run_dir" && pwd -P)
checkout="$run_dir/source"
mkdir -p "$checkout/docs/tasks" "$run_dir/home" "$run_dir/tmp" "$run_dir/guard"
cp -R "$source_dir/src" "$source_dir/tests" "$source_dir/scripts" "$checkout/"
cp "$source_dir/pyproject.toml" "$source_dir/uv.lock" "$source_dir/README.md" \
    "$source_dir/.env.example" "$source_dir/config.example.toml" "$checkout/"
cp "$source_dir"/docs/tasks/task-*.md "$checkout/docs/tasks/"
cp "$source_dir/STATE.md" "$checkout/"
mkdir -p "$checkout/docs/deployment"
cp "$source_dir/docs/deployment/org.palbot.telegram.plist.example" "$checkout/docs/deployment/"
printf '%s\n' "$source_dir" "${HOME:-}" > "$run_dir/guard/paths"
cat > "$run_dir/guard/sitecustomize.py" <<'PY'
import os
import sys
from pathlib import Path

guard_dir = Path(__file__).resolve().parent
checkout, home = (guard_dir / "paths").read_text().splitlines()
checkout = Path(checkout)
private_home = Path(home) / ".palbot"
venv = checkout / ".venv"
test_root = guard_dir.parent

def original_source(path):
    return path.is_relative_to(checkout) and not path.is_relative_to(venv)

def guard(event, args):
    if event == "subprocess.Popen" and isinstance(args[3], dict):
        # Worker 使用最小环境，须显式保留夹具的审计入口。
        paths = args[3].get("PYTHONPATH", "").split(os.pathsep)
        args[3]["PYTHONPATH"] = os.pathsep.join(
            [str(guard_dir), *(p for p in paths if p and p != str(guard_dir))]
        )
    if event in {"socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"}:
        if args[0].family in (2, 10, 30):
            raise RuntimeError("offline test IP networking blocked")
    if event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex",
                 "socket.gethostbyaddr", "socket.getnameinfo"}:
        raise RuntimeError("offline test DNS blocked")
    if event in {"open", "os.listdir", "os.scandir"} and isinstance(args[0], (str, bytes)):
        path = Path(os.fsdecode(args[0])).resolve()
        if original_source(path) or path.is_relative_to(private_home):
            raise RuntimeError("access to original checkout or real private data blocked")
        if path.name == ".env" and not path.is_relative_to(test_root):
            raise RuntimeError("access to non-test dotenv blocked")

sys.path[:] = [path for path in sys.path if not original_source(Path(path).resolve())]
sys.addaudithook(guard)

# 只登记进程身份，保留核对残留的证据。
import subprocess
original_popen = subprocess.Popen.__init__

def witnessed_popen(self, *args, **kwargs):
    original_popen(self, *args, **kwargs)
    group = self.pid if kwargs.get("start_new_session") else 0
    row = f"{self.pid} {group} {os.getpid()}\n".encode()
    fd = os.open(guard_dir / "pids", os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    try:
        os.write(fd, row)
    finally:
        os.close(fd)

subprocess.Popen.__init__ = witnessed_popen
PY

printf '隔离夹具和 PID 见证目录 %s\n' "$run_dir"
cd "$checkout"
if [ "$#" -eq 0 ]; then
    set -- tests/test_v1_workflow.py
fi
exec env -i PATH="$(dirname "$uv_bin"):/usr/bin:/bin" HOME="$run_dir/home" \
    TMPDIR="$run_dir/tmp" PYTHONPATH="$run_dir/guard:$checkout/src" \
    UV_PROJECT_ENVIRONMENT="$source_dir/.venv" "$uv_bin" \
    run --no-sync --offline --no-env-file pytest -o addopts= -q --tb=short \
    --basetemp="$run_dir/pytest" "$@"
