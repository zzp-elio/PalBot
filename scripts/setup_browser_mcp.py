"""安装 task-146 锁定的微软 Playwright MCP，仅改动隔离包内官方 PR 的运行时行。"""

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from palbot.tooling.browser_mcp import (
    CORE_BUNDLE,
    CORE_VERSION,
    MCP_CLI,
    MCP_VERSION,
    ORIGINAL_CORE_SHA256,
    PATCH_REVISION,
    PATCHED_CORE_SHA256,
    BrowserInstallation,
    official_catalog,
    package_version,
)
from palbot.tooling.tool_context import worker_environment

# Apache-2.0，microsoft/playwright PR #44101。匹配发布包中的等价 JS。
_ATTACH = b'        await this._extension.send("chrome.debugger.attach", [{ tabId }, "1.3"]);\n'
_FOCUS = (
    b'        await this._extension.send("chrome.debugger.sendCommand", [{ tabId }, '
    b'"Emulation.setFocusEmulationEnabled", { enabled: true }]);\n'
)


def apply_upstream_patch(root: Path) -> None:
    if (
        package_version(root, "@playwright/mcp") != MCP_VERSION
        or package_version(root, "playwright") != CORE_VERSION
        or package_version(root, "playwright-core") != CORE_VERSION
    ):
        raise ValueError("发布包版本不匹配")
    bundle = root / CORE_BUNDLE
    original = bundle.read_bytes()
    if hashlib.sha256(original).hexdigest() != ORIGINAL_CORE_SHA256 or original.count(_ATTACH) != 1:
        raise ValueError("Playwright 原始发布包校验或补丁唯一匹配失败")
    patched = original.replace(_ATTACH, _ATTACH + _FOCUS)
    if hashlib.sha256(patched).hexdigest() != PATCHED_CORE_SHA256:
        raise ValueError("Playwright 补丁产物校验失败")
    bundle.write_bytes(patched)


async def catalog(root: Path, node: str) -> list[dict]:
    params = StdioServerParameters(
        command=node, args=[str(root / MCP_CLI), "--extension", "--no-webmcp"],
        cwd=root, env=worker_environment(os.environ),
    )
    async with stdio_client(params) as (rx, tx), ClientSession(
        rx, tx, read_timeout_seconds=15,
    ) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools
        official_catalog(tools)
        return [t.model_dump(by_alias=True, mode="json") for t in tools]


def install(destination: Path) -> None:
    destination = destination.expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        BrowserInstallation.load(destination)
        return
    node, npm = shutil.which("node"), shutil.which("npm")
    if node is None or npm is None:
        raise ValueError("安装 Playwright MCP 需要 Node.js 20 及以上和 npm")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".browser-mcp-", dir=destination.parent) as name:
        stage = Path(name)
        root = stage / "install"
        root.mkdir(mode=0o700)
        for filename in ("package.json", "package-lock.json"):
            shutil.copyfile(Path(__file__).with_name("browser_mcp") / filename, root / filename)
        subprocess.run(
            [npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund",
             "--cache", str(stage / "cache"), "--userconfig", os.devnull],
            cwd=root, env=worker_environment(os.environ), check=True,
        )
        apply_upstream_patch(root)
        (root / "palbot-install.json").write_text(
            json.dumps({"patch": PATCH_REVISION, "tools": asyncio.run(catalog(root, node))}),
            encoding="utf-8",
        )
        BrowserInstallation.load(root)
        root.rename(destination)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-dir", type=Path, default=Path.home() / ".palbot/browser-mcp")
    target = parser.parse_args().install_dir
    try:
        install(target)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"未启用浏览器 MCP。安装失败：{exc}") from None
    print(f"Playwright MCP {MCP_VERSION} 安装与校验成功（微软 PR #44101）")


if __name__ == "__main__":
    main()
