import asyncio
import json
import tomllib
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from typer.testing import CliRunner

from droidtriage.cli import app
from droidtriage.integration import Client, configure, launch_config, render
from droidtriage.replay import InputFormat
from droidtriage.server import server

FIXTURES = Path(__file__).parent / "fixtures"
PKG = "sample.store.debug"


def test_project_setup_and_stdio(tmp_path):
    project = tmp_path / "测试 project"
    project.mkdir()
    (project / "Cart.kt").write_bytes((FIXTURES / "demo/Cart.kt").read_bytes())
    codex = project / ".codex/config.toml"
    codex.parent.mkdir()
    original = "# Keep this comment\n[mcp_servers.other]\ncommand = 'other'\n"
    codex.write_text(original, encoding="utf-8")
    claude = project / ".mcp.json"
    claude.write_text('{"mcpServers":{"other":{"command":"other"}}}', encoding="utf-8")
    args = [
        "setup",
        "both",
        "-p",
        PKG,
        "--project",
        str(project),
        "--replay",
        str(FIXTURES / "crash.log"),
    ]
    cli = CliRunner()
    before = codex.read_bytes(), claude.read_bytes()
    preview = cli.invoke(app, args)
    assert preview.exit_code == 0, preview.output
    assert "mcp_servers.droidtriage" in preview.output and "mcpServers" in preview.output
    assert before == (codex.read_bytes(), claude.read_bytes())
    result = cli.invoke(app, [*args, "--write"])
    assert result.exit_code == 0, result.output
    assert codex.read_bytes().startswith(before[0])
    launch = tomllib.loads(codex.read_text(encoding="utf-8"))["mcp_servers"]["droidtriage"]
    clients = json.loads(claude.read_text(encoding="utf-8"))["mcpServers"]
    assert clients["other"] == {"command": "other"}
    assert clients["droidtriage"] == {"type": "stdio", **launch}
    assert render(Client.codex, launch, codex.read_text(encoding="utf-8")) == codex.read_text(
        encoding="utf-8"
    )
    assert render(Client.claude, launch, claude.read_text(encoding="utf-8")) == claude.read_text(
        encoding="utf-8"
    )

    async def exercise():
        params = StdioServerParameters(**launch, cwd=project)
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert {t.name for t in tools} == {"get_incident_bundle", "get_logcat"}
            assert all(t.annotations.readOnlyHint for t in tools)
            response = await session.call_tool("get_incident_bundle", {})
            assert not response.isError
            bundle = json.loads(response.content[0].text)
            assert bundle["status"] == "offline" and bundle["incident_count"] == 1
            assert bundle["frames"][0]["line"] == 5 and "snippet" not in bundle["frames"][0]
            assert "13812345678" not in response.content[0].text
            assert (await session.call_tool("get_incident_bundle", {"index": 1})).isError
            assert (await session.call_tool("act_on_ui", {})).isError

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "existing",
    [
        '{"mcpServers":{"droidtriage":{"command":"keep"}}}',
        '{"mcpServers":42}',
        '{"mcpServers":{}, "mcpServers":{}}',
        "{",
    ],
)
def test_no_partial_writes_on_invalid_or_conflicting_config(tmp_path, existing):
    path = tmp_path / ".mcp.json"
    path.write_text(existing)
    config = launch_config(tmp_path, PKG, None, None, InputFormat.logcat, None, [])
    with pytest.raises(ValueError):
        configure(Client.both, tmp_path, config, True)
    assert path.read_text() == existing
    assert not (tmp_path / ".codex/config.toml").exists()


def test_live_config_and_annotations(tmp_path):
    config = launch_config(
        tmp_path, PKG, "emulator-5554", None, InputFormat.logcat, None, ["--allow-ui"]
    )
    assert "--serial=emulator-5554" in config["args"]
    assert "--allow-ui" in config["args"] and "--include-code" not in config["args"]
    assert tomllib.loads(render(Client.codex, config))["mcp_servers"]["droidtriage"] == config
    tools = {t.name: t for t in asyncio.run(server(PKG, allow_ui=True).list_tools())}
    assert tools["get_logcat"].annotations.readOnlyHint
    assert tools["act_on_ui"].annotations is None


def test_replay_is_device_free_and_indexes_newest_first(tmp_path):
    path = tmp_path / "two.json"
    path.write_text(
        json.dumps(
            [
                {
                    "package": PKG,
                    "schema_version": 1,
                    "incident": {
                        "process": PKG,
                        "kind": "java",
                        "time": "offline",
                        "pid": pid,
                        "trace": ["at sample.checkout.Cart.total(Cart.kt:5)"],
                    },
                }
                for pid in (11, 22)
            ]
        )
    )
    mcp = server(
        PKG,
        project=FIXTURES / "demo",
        replay=path,
        input_format=InputFormat.bundle,
        include_code=True,
    )
    assert [t.name for t in asyncio.run(mcp.list_tools())] == ["get_incident_bundle"]
    for index, pid in enumerate((22, 11)):
        content = asyncio.run(mcp.call_tool("get_incident_bundle", {"index": index}))
        data = json.loads(content[0].text)
        assert data["incident"]["pid"] == pid and data["incident_count"] == 2
        assert "snippet" in data["frames"][0]
    with pytest.raises(ValueError):
        server(PKG, replay=path, allow_ui=True)
    with pytest.raises(ValueError):
        server(PKG, input_format=InputFormat.stack)


def test_failed_mcp_handshake_leaves_project_untouched(tmp_path, monkeypatch):
    async def fail_check(config, project):
        raise ValueError("MCP startup check failed")

    monkeypatch.setattr("droidtriage.integration.verify", fail_check)
    config = launch_config(tmp_path, PKG, None, None, InputFormat.logcat, None, [])
    with pytest.raises(ValueError, match="MCP startup check failed"):
        configure(Client.both, tmp_path, config, True)
    assert not list(tmp_path.iterdir())
