"""A single reversible user-level Codex registration, without a fixed project or app."""

import asyncio
import json
import os
import shlex
import subprocess
import tomllib
from pathlib import Path

from .integration import Client, render, verify, workspace_config, write_config

_BEGIN = "# >>> DroidTriage workspace MCP >>>\n"
_END = "# <<< DroidTriage workspace MCP <<<\n"


def _section(config: dict, auto_test: bool) -> str:
    body = render(Client.codex, config)
    if auto_test:
        args = [config["command"], "-I", "-m", "droidtriage.codex_hook"]
        command = subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
        body += (
            "[[hooks.UserPromptSubmit]]\n"
            "[[hooks.UserPromptSubmit.hooks]]\n"
            'type = "command"\n'
            f"command = {json.dumps(command, ensure_ascii=False)}\n"
        )
    return _BEGIN + body + _END


def install(auto_test: bool, remove: bool) -> str:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    path = home / "config.toml"
    if (
        not home.is_absolute()
        or home.is_symlink()
        or path.is_symlink()
        or (path.exists() and not path.is_file())
    ):
        raise ValueError("Expected a regular Codex config in an absolute CODEX_HOME")
    before = path.read_bytes() if path.exists() else None
    original = (before or b"").decode("utf-8")
    config = workspace_config()
    document = tomllib.loads(original)
    base = original
    if _BEGIN in original or _END in original:
        if original.count(_BEGIN) != 1 or original.count(_END) != 1:
            raise ValueError("DroidTriage 配置标记有冲突，已保留原文件。")
        previous = document.get("mcp_servers", {}).get("droidtriage")
        if (
            not isinstance(previous, dict)
            or previous.get("args") != config["args"]
            or not isinstance(previous.get("command"), str)
        ):
            raise ValueError("DroidTriage 配置已手动修改，已保留原文件。")
        for mode in (False, True):
            block = _section(previous, mode)
            if block in original:
                base = original.replace(block, "", 1)
                break
        else:
            raise ValueError("DroidTriage 配置已手动修改，已保留原文件。")
    if remove:
        updated = base
        message = "已停用由此脚本安装的 DroidTriage 全局接入。"
    else:
        if "droidtriage" in tomllib.loads(base).get("mcp_servers", {}):
            raise ValueError("已有同名自定义 MCP 服务，未覆盖原配置。")
        if auto_test and document.get("features", {}).get("hooks") is False:
            raise ValueError("Codex 已禁用 hooks，请先在 Codex 中启用，或选择按需测试。")
        updated = (
            base + ("\n" if base and not base.endswith("\n") else "") + _section(config, auto_test)
        )
        message = "已接入 Codex 全局 MCP。打开 Android 工程并新建对话。"
        if auto_test:
            message += "\n请在 Codex CLI 的 /hooks 中审核并信任 DroidTriage 的 UserPromptSubmit 钩子，启用开发后测试。"
        else:
            message += "\n按需测试时发送「用 DroidTriage 在手机上测试刚才的功能」。"
    tomllib.loads(updated)
    if not remove:
        asyncio.run(verify(config, Path.cwd()))
    if original != updated:
        write_config(path, before, updated)
    return f"{message}\n{path}"
