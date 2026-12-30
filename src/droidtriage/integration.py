"""Stdio setup for Codex and Claude Code."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import tomllib
from enum import StrEnum
from pathlib import Path

from .adb import adb_command
from .replay import InputFormat


class Client(StrEnum):
    codex = "codex"
    claude = "claude"
    both = "both"


def workspace_config() -> dict:
    config: dict = {"command": sys.executable, "args": ["-I", "-m", "droidtriage", "workspace-mcp"]}
    if adb := shutil.which(adb_command()):
        config["env"] = {"DROIDTRIAGE_ADB": str(Path(adb).absolute())}
    return config


def launch_config(
    project: Path,
    package: str,
    serial: str | None,
    replay: Path | None,
    input_format: InputFormat,
    mapping: Path | None,
    flags: list[str],
) -> dict:
    # Use this installation even if the desktop client has a different PATH and cwd.
    args = ["-I", "-m", "droidtriage", "mcp", "--package", package, "--project", str(project)]
    env = {}
    if replay:
        if serial or any(flag.startswith("--allow-") for flag in flags):
            raise ValueError("Offline MCP cannot enable device access or select a serial")
        args.extend(["--replay", str(replay), "--format", input_format.value])
    else:
        if input_format != InputFormat.logcat:
            raise ValueError("--format requires --replay")
        if serial:
            args.append(f"--serial={serial}")
        if adb := shutil.which(adb_command()):
            env["DROIDTRIAGE_ADB"] = str(Path(adb).absolute())
        if "--allow-env" in flags:
            args.extend(["--output", str(project / ".droidtriage")])
    if mapping:
        args.extend(["--mapping", str(mapping)])
    args.extend(flags)
    config: dict = {"command": sys.executable, "args": args}
    if env:
        config["env"] = env
    return config


def json_object(text: str, name: str) -> dict:
    def unique(pairs: list[tuple]) -> dict:
        if len(dict(pairs)) != len(pairs):
            raise ValueError(f"Duplicate JSON keys in {name}")
        return dict(pairs)

    document = json.loads(text, object_pairs_hook=unique) if text.strip() else {}
    if type(document) is not dict:
        raise ValueError(f"Expected a JSON object in {name}")
    return document


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def render(
    client: Client, config: dict, existing: str = "", *, previous: dict | None = None
) -> str:
    if client == Client.codex:
        section = "[mcp_servers.droidtriage]\n"
        section += f"command = {_encode(config['command'])}\nargs = {_encode(config['args'])}\n"
        if "env" in config:
            section += "[mcp_servers.droidtriage.env]\n"
            section += "".join(f"{k} = {_encode(v)}\n" for k, v in config["env"].items())
        servers = tomllib.loads(existing).get("mcp_servers", {})
        result = existing + ("\n" if existing else "") + section
    else:
        document = json_object(existing, ".mcp.json")
        servers = document.setdefault("mcpServers", {})
        config = {"type": "stdio", **config}
    if type(servers) is not dict:
        raise ValueError(f"Invalid MCP configuration for {client.value}")
    if "droidtriage" in servers:
        if servers["droidtriage"] == config:
            return existing
        # Only init may switch its own access presets. Preserve unrelated settings and comments.
        if previous is not None:
            if client == Client.claude and servers["droidtriage"] == {"type": "stdio", **previous}:
                servers["droidtriage"] = config
                return _encode(document) + "\n"
            if client == Client.codex and servers["droidtriage"] == previous:
                old = render(client, previous)
                if existing.count(old) == 1:
                    changed = existing.replace(old, section)
                    servers["droidtriage"] = config
                    if tomllib.loads(changed)["mcp_servers"] == servers:
                        return changed
        raise ValueError(
            f"Conflicting droidtriage entry for {client.value}. Review the preview before editing."
        )
    if client == Client.codex:
        tomllib.loads(result)
        return result
    servers["droidtriage"] = config
    return _encode(document) + "\n"


async def verify(config: dict, project: Path) -> int:
    """Verify the new entry alone. Never run existing servers from the target project."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    try:
        async with asyncio.timeout(30):
            async with (
                stdio_client(StdioServerParameters(**config, cwd=project)) as (
                    reader,
                    writer,
                ),
                ClientSession(reader, writer) as session,
            ):
                await session.initialize()
                tools = (await session.list_tools()).tools
                expected = (
                    "project_status" if "workspace-mcp" in config["args"] else "get_incident_bundle"
                )
                if not any(t.name == expected for t in tools):
                    raise ValueError("Missing diagnostic tool")
                return len(tools)
    except (ExceptionGroup, TimeoutError) as exc:
        raise ValueError(
            "MCP startup check failed. Check the installation and replay input."
        ) from exc


def configure(
    client: Client, project: Path, config: dict, write: bool, *, previous: dict | None = None
) -> str:
    paths = {Client.codex: project / ".codex" / "config.toml", Client.claude: project / ".mcp.json"}
    targets = list(paths) if client == Client.both else [client]
    if not write:
        previews = [render(target, config) for target in targets]
        return (
            previews[0]
            if len(targets) == 1
            else "\n".join(
                f"--- {paths[target]} ---\n{preview}"
                for target, preview in zip(targets, previews, strict=True)
            )
        )
    if (
        project.resolve() == Path.home().resolve()
        or (project / ".codex").resolve()
        == Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
    ):
        raise ValueError("Select a project directory, not your home directory.")
    pending = []
    for target in targets:
        path = paths[target]
        if path.is_symlink() or path.parent.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"Expected a regular project config file: {path}")
        before = path.read_bytes() if path.exists() else None
        existing = (before or b"").decode("utf-8")
        updated = render(target, config, existing, previous=previous)
        if updated != existing:
            pending.append((path, before, updated))
    count = asyncio.run(verify(config, project))
    for path, before, updated in pending:
        write_config(path, before, updated)
    return f"Verified {count} MCP tools. Updated {len(pending)} files.\n" + "\n".join(
        str(paths[t]) for t in targets
    )


def write_config(path: Path, before: bytes | None, updated: str) -> None:
    """Replace an unchanged regular config atomically, without following a symlink."""
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"Expected a regular config file: {path}")
    path.parent.mkdir(exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        try:
            temp.write(updated.encode("utf-8"))
            temp.close()
            if before is None:
                os.link(name, path)
            else:
                if path.is_symlink() or path.read_bytes() != before:
                    raise ValueError(f"Configuration changed during setup: {path}")
                name.replace(path)
        finally:
            name.unlink(missing_ok=True)
