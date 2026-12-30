import asyncio
import json
import tomllib

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from droidtriage import codex_install
from droidtriage.codex_hook import guidance
from droidtriage.onboarding import check_debug_apk
from droidtriage.server import server


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Android sample"
    root.mkdir()
    (root / "settings.gradle.kts").touch()
    (root / "build.gradle.kts").write_text('applicationId = "test.one"\napplicationId = "test.two"')
    return root


def invoke(mcp, name, **kwargs):
    content = asyncio.run(mcp.call_tool(name, kwargs))
    return json.loads(content[0].text)


def test_workspace_is_bound_to_one_discovered_target(project):
    mcp = server(None, project=project, allow_app=True, allow_ui=True)
    assert invoke(mcp, "project_status")["application_ids"] == ["test.one", "test.two"]
    with pytest.raises(ToolError, match="select_target"):
        invoke(mcp, "get_logcat")
    with pytest.raises(ToolError, match="Unknown application ID"):
        invoke(mcp, "select_target", application_id="other.app")
    invoke(mcp, "select_target", application_id="test.one")
    with pytest.raises(ToolError, match="already locked"):
        invoke(mcp, "select_target", application_id="test.two")
    with pytest.raises(ToolError, match="verified Debug APK"):
        invoke(mcp, "act_on_ui", action="back", snapshot_id="fake")
    with pytest.raises(ToolError, match="mutations disabled"):
        invoke(mcp, "manage_app_state", action="stop")
    with pytest.raises(ToolError, match="Debug APK"):
        invoke(mcp, "deploy_and_launch")
    assert invoke(server(None, project=project), "project_status")["selected"] is None
    assert [t.name for t in asyncio.run(server(None).list_tools())] == ["project_status"]


def test_debug_artifacts_refreshed_after_build_and_checked_before_adb(project):
    mcp = server(None, project=project, allow_app=True)
    assert not invoke(mcp, "project_status")["debug_apks"]
    out = project / "build/outputs/apk/store/debug"
    out.mkdir(parents=True)
    apk = out / "store-debug.apk"
    apk.touch()
    metadata = {
        "variantName": "storeDebug",
        "applicationId": "test.one.debug",
        "elements": [{"outputFile": apk.name}, {"outputFile": "../other.apk"}],
    }
    manifest = out / "output-metadata.json"
    manifest.write_text(json.dumps(metadata))
    status = invoke(mcp, "project_status")
    assert status["application_ids"] == ["test.one.debug"]
    assert status["debug_apks"] == [
        {
            "application_id": "test.one.debug",
            "variant": "storeDebug",
            "apk_path": apk.relative_to(project).as_posix(),
        }
    ]
    check_debug_apk(project, "test.one.debug", str(apk))
    invoke(mcp, "select_target", application_id="test.one.debug")
    outside = project.parent / "other.apk"
    outside.touch()
    with pytest.raises(ToolError, match="in the project"):
        invoke(mcp, "deploy_and_launch", apk_path=str(outside))
    for field, value in (("applicationId", "test.two"), ("variantName", "release")):
        manifest.write_text(json.dumps({**metadata, field: value}))
        with pytest.raises(ToolError, match="Expected a Debug APK"):
            invoke(mcp, "deploy_and_launch", apk_path=str(apk))


def test_hook_scope_and_privacy(project):
    event = {"hook_event_name": "UserPromptSubmit", "prompt": "private-data", "cwd": str(project)}
    assert "droidtriage" in guidance(event)
    assert "private-data" not in guidance(event)
    assert not guidance({**event, "permission_mode": "plan"})
    assert not guidance({**event, "cwd": str(project.parent)})
    assert not guidance({**event, "hook_event_name": "Stop"})


def test_global_install_toggle_and_remove(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    path = tmp_path / "config.toml"
    original = b'# My config\n[mcp_servers.other]\ncommand="other"\n'
    path.write_bytes(original)
    codex_install.install(False, False)
    doc = tomllib.loads(path.read_text(encoding="utf-8"))
    config = doc["mcp_servers"]["droidtriage"]
    assert "cwd" not in config and config["args"][-1] == "workspace-mcp"
    assert "hooks" not in doc
    codex_install.install(True, False)
    before = path.read_bytes()
    codex_install.install(True, False)
    assert path.read_bytes() == before
    doc = tomllib.loads(before.decode())
    assert len(doc["hooks"]["UserPromptSubmit"]) == 1
    codex_install.install(False, True)
    assert path.read_bytes() == original


def test_unmanaged_entries_are_preserved(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    path = tmp_path / "config.toml"
    original = b'[mcp_servers.droidtriage]\ncommand = "mine"\n'
    path.write_bytes(original)
    with pytest.raises(ValueError):
        codex_install.install(True, False)
    assert path.read_bytes() == original


def test_claude_install_has_user_scope_and_preserves_user_hooks(monkeypatch, tmp_path):
    from droidtriage import claude_install

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("shutil.which", lambda tool: tool if tool == "claude" else None)
    settings = tmp_path / "settings.json"
    other = {"hooks": [{"type": "command", "command": "existing"}]}
    original = {"theme": "dark", "hooks": {"UserPromptSubmit": [other]}}
    settings.write_text(json.dumps(original), encoding="utf-8")
    registry = tmp_path / ".claude.json"
    registry.write_text('{"mcpServers":{"other":{"command":"keep"}}}')
    calls = []

    async def verify(config, project):
        assert config["args"][-1] == "workspace-mcp" and "cwd" not in config
        return 1

    def run(args, **kwargs):
        assert args[:2] == ["claude", "mcp"]
        assert args[3:6] == ["--scope", "user", "droidtriage"]
        calls.append(args[2])
        data = json.loads(registry.read_text(encoding="utf-8"))
        if args[2] == "add-json":
            data["mcpServers"]["droidtriage"] = json.loads(args[6])
        else:
            del data["mcpServers"]["droidtriage"]
        registry.write_text(json.dumps(data), encoding="utf-8")

    monkeypatch.setattr(claude_install, "verify", verify)
    monkeypatch.setattr(claude_install.subprocess, "run", run)
    claude_install.install(False, False)
    claude_install.install(True, False)
    before = settings.read_bytes()
    claude_install.install(True, False)
    assert before == settings.read_bytes()
    assert len(json.loads(before)["hooks"]["UserPromptSubmit"]) == 2
    claude_install.install(False, False)
    assert json.loads(settings.read_bytes()) == original
    claude_install.install(False, True)
    assert calls == ["add-json", "remove"]
    assert json.loads(registry.read_bytes())["mcpServers"] == {"other": {"command": "keep"}}


@pytest.mark.parametrize("remove", [False, True])
def test_claude_custom_server_is_never_overwritten(monkeypatch, tmp_path, remove):
    from droidtriage import claude_install

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("shutil.which", lambda tool: tool)
    registry = tmp_path / ".claude.json"
    original = b'{"mcpServers":{"droidtriage":{"command":"mine"}}}'
    registry.write_bytes(original)
    with pytest.raises(ValueError, match="droidtriage"):
        claude_install.install(True, remove)
    assert registry.read_bytes() == original
    assert not (tmp_path / "settings.json").exists()
