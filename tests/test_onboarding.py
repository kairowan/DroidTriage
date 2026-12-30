import json
import subprocess
import tomllib

import pytest
import typer
from typer.testing import CliRunner

from droidtriage import onboarding
from droidtriage.cli import app


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "测试 project"
    root.mkdir()
    (root / "settings.gradle.kts").touch()
    module = root / "app"
    module.mkdir()
    (module / "build.gradle.kts").write_text(
        '// applicationId = "ignored.comment"\napplicationId = "sample.store"\n'
    )
    monkeypatch.setattr(onboarding, "devices", list)
    return root


def test_init_uses_debug_outputs_excludes_tests_and_nested_builds(project):
    for flavor, app_id in (
        ("store", "sample.store.debug"),
        ("pro", "sample.store.debug"),
        ("androidTest", "sample.store.test"),
    ):
        output = project / "app/build/outputs/apk" / flavor / "debug"
        output.mkdir(parents=True)
        (output / "output-metadata.json").write_text(
            json.dumps({"applicationId": app_id, "variantName": flavor + "Debug"})
        )
    nested = project / "example"
    nested.mkdir()
    (nested / "settings.gradle").touch()
    (nested / "build.gradle").write_text("applicationId 'ignored.example'")
    assert onboarding.application_ids(project) == ["sample.store.debug"]
    preview = CliRunner().invoke(app, ["init", str(project / "app"), "--preview"])
    assert preview.exit_code == 0, preview.output
    assert "sample.store.debug" in preview.output and "--allow-app" not in preview.output
    assert not (project / ".codex").exists()


def test_init_asks_about_multiple_ids_and_denies_invalid_selection(project):
    other = project / "other"
    other.mkdir()
    (other / "build.gradle").write_text("applicationId 'sample.other'\n")
    args = ["init", str(project), "--preview"]
    result = CliRunner().invoke(app, args, input="1\n")
    assert result.exit_code == 0 and '"sample.other"' in result.output
    result = CliRunner().invoke(app, args, input="0\n")
    assert result.exit_code != 0
    assert not (project / ".codex").exists()


def test_suffix_never_falls_back_to_base_id(project):
    (project / "app/build.gradle.kts").write_text(
        'applicationId = "sample.store"\ndebug { applicationIdSuffix = ".debug" }'
    )
    assert onboarding.application_ids(project) == []
    result = CliRunner().invoke(
        app, ["init", str(project), "--preview"], input="sample.store.debug\n"
    )
    assert result.exit_code == 0 and '"sample.store.debug"' in result.output


def test_mac_wizard_and_mode_change_preserve_other_configuration(project, monkeypatch, capfd):
    path = project / ".codex/config.toml"
    path.parent.mkdir()
    other = "# user's settings\n[mcp_servers.other]\ncommand = 'other'\n"
    path.write_text(other)
    dialogs = iter([str(project), "真机测试", "完成"])
    monkeypatch.setattr(onboarding, "_dialog", lambda *args: next(dialogs))
    onboarding.initialize(None, onboarding.Client.codex, None, None, True, False)
    assert "Verified 10 MCP tools" in capfd.readouterr().out
    text = path.read_text(encoding="utf-8")
    args = tomllib.loads(text)["mcp_servers"]["droidtriage"]["args"]
    assert "--allow-app" in args and "--allow-ui" in args
    assert "--allow-screenshots" not in args and "--include-code" not in args
    assert not (project / ".mcp.json").exists()

    monkeypatch.chdir(project / "app")
    result = CliRunner().invoke(app, ["init"], input="\n")
    assert result.exit_code == 0, result.output
    assert "Verified 8 MCP tools" in result.output
    text = path.read_text(encoding="utf-8")
    assert text.startswith(other) and "--allow-" not in text
    custom = text + "\n[other]\nkey = 1\n"
    custom = custom.replace('"sample.store"', '"sample.different"')
    path.write_text(custom, encoding="utf-8")
    result = CliRunner().invoke(app, ["init", "--test-device"])
    assert result.exit_code != 0 and "Conflicting" in result.output
    assert path.read_text(encoding="utf-8") == custom


def test_mac_cancel_is_a_noop(project, monkeypatch):
    def cancel(*args, **kwargs):
        return subprocess.CompletedProcess([], 1, "", "User canceled. (-128)")

    monkeypatch.setattr(subprocess, "run", cancel)
    with pytest.raises(typer.Exit) as exit_info:
        onboarding.initialize(project, onboarding.Client.codex, None, None, True, False)
    assert exit_info.value.exit_code == 0
    assert not (project / ".codex").exists()
