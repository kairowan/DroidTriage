"""Register Claude Code's user-scoped MCP via its CLI, preserving unrelated hooks."""

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from .integration import json_object, verify, workspace_config, write_config


def _settings_change(path: Path, enable: bool) -> tuple[bytes | None, str] | None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Expected a regular Claude Code settings.json")
    before = path.read_bytes() if path.exists() else None
    settings = json_object((before or b"").decode("utf-8"), path.name)
    if enable and settings.get("disableAllHooks"):
        raise ValueError("Claude Code 已禁用钩子，请选择按需测试。")
    hooks = settings.setdefault("hooks", {})
    if type(hooks) is not dict:
        raise ValueError("Invalid hooks in Claude Code settings")
    items = hooks.setdefault("UserPromptSubmit", [])
    if type(items) is not list:
        raise ValueError("Invalid UserPromptSubmit hooks in Claude Code settings")
    args = ["-I", "-m", "droidtriage.codex_hook"]
    # Native argv avoids quoting a Windows installation path through Bash or PowerShell.
    hook: dict = {"type": "command"}
    if os.name == "nt":
        hook.update(command=sys.executable, args=args)
    else:
        hook["command"] = shlex.join([sys.executable, *args])
    entry = {"hooks": [hook]}
    if enable == (entry in items):
        return None
    if enable:
        items.append(entry)
    else:
        items.remove(entry)
        if not items:
            del hooks["UserPromptSubmit"]
        if not hooks:
            del settings["hooks"]
    return before, json.dumps(settings, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def install(auto_test: bool, remove: bool) -> str:
    cli = shutil.which("claude")
    if not cli:
        raise ValueError("找不到 claude 命令。请安装 Claude Code CLI 并确认它在 PATH 中。")
    custom = os.environ.get("CLAUDE_CONFIG_DIR")
    home = Path(custom).expanduser() if custom else Path.home() / ".claude"
    if not home.is_absolute() or home.is_symlink():
        raise ValueError("Expected an absolute Claude Code settings directory")
    registry = (home if custom else Path.home()) / ".claude.json"
    if registry.is_symlink() or (registry.exists() and not registry.is_file()):
        raise ValueError("Expected a regular Claude Code registry")
    # Only the official CLI writes the registry, which also contains account settings.
    servers = (
        json_object(registry.read_text(encoding="utf-8"), registry.name).get("mcpServers", {})
        if registry.exists()
        else {}
    )
    if type(servers) is not dict:
        raise ValueError("Invalid Claude Code MCP registry")
    config = workspace_config()
    entry = {"type": "stdio", "env": {}, **config}
    present = "droidtriage" in servers
    if present and servers["droidtriage"] != entry:
        raise ValueError("Claude Code 中已有不同的 droidtriage 配置，已保留原配置。")
    settings = home / "settings.json"
    change = _settings_change(settings, auto_test and not remove)
    if not remove:
        asyncio.run(verify(config, Path.cwd()))
    if (remove and present) or (not remove and not present):
        args = ["remove"] if remove else ["add-json"]
        args.extend(["--scope", "user", "droidtriage"])
        if not remove:
            args.append(json.dumps(entry, ensure_ascii=False))
        try:
            subprocess.run([cli, "mcp", *args], check=True, capture_output=True, timeout=30)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError(
                "Claude Code 注册操作未完成，请运行 claude mcp get droidtriage 检查。"
            ) from exc
    if change:
        write_config(settings, *change)
    if remove:
        return "已停用此安装的 Claude Code 全局接入。"
    mode = "开发后测试" if auto_test else "按需测试"
    return (
        f"已接入 Claude Code · {mode}。请在 Android 工程中启动新会话，按提示批准服务。"
        "\n输入 /mcp 检查连接，或发送「用 DroidTriage 测试刚才的功能」。"
    )
