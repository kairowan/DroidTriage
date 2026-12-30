import asyncio
from unittest.mock import Mock

import pytest

from droidtriage.adb import Device, DeviceError
from droidtriage.audit import Display, audit
from droidtriage.diagnostics import ble, launch, perf
from droidtriage.server import server
from droidtriage.ui import UI, Screen, compress

PKG = "sample.app"
XML = b"""<hierarchy>
<node class="Layout" package="sample.app" bounds="[0,0][800,800]">
<node class="Button" clickable="true" package="sample.app" bounds="[10,20][110,60]">
<node class="TextView" text="OK" package="sample.app" bounds="[20,30][40,50]"/></node>
<node class="EditText" text="secret" password="true" package="sample.app" bounds="[0,70][110,100]"/>
<node text="not visible" package="sample.app" visible-to-user="false" bounds="[10,20][110,60]"/>
<node text="outside" package="other.app" bounds="[10,20][110,60]"/>
</node></hierarchy>"""


def test_device_selection(monkeypatch):
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)

    def adb(*args, **kwargs):
        if args[1] == "devices":
            return b"one device model:model\ntwo device model:model\n"
        return b""

    monkeypatch.setattr("droidtriage.adb.run", adb)
    for selector in (None, "model", "missing"):
        with pytest.raises(DeviceError):
            Device.select(selector)
    monkeypatch.setenv("ANDROID_SERIAL", "one")
    assert Device.select().serial == "one" and Device.select("two").serial == "two"


def test_foreground(monkeypatch):
    d = Device("one")
    for focus in (
        "null",
        "Window{123 u0 sample.app.other/.Main}",
        "Window{1 u0 Permission dialog}",
    ):
        monkeypatch.setattr(d, "shell", Mock(return_value=f"mCurrentFocus={focus}"))
        with pytest.raises(DeviceError):
            d.foreground(PKG)


def test_snapshot_single_use_and_revalidation(monkeypatch):
    device = Mock()
    device.foreground.return_value = "Main"
    view = UI(device, PKG)
    current = Screen("Main", compress(XML, PKG), "abc", "id")
    assert len(current.nodes) == 2 and current.nodes[0].label == "OK"
    assert "secret" not in str(current.public())
    monkeypatch.setattr(view, "_read", lambda: current)
    view.inspect()
    view.act("id", "tap", 1)
    device.shell.assert_called_once_with("input", "tap", "60", "40")
    with pytest.raises(DeviceError):
        view.act("id", "tap", 1)
    view.inspect()
    with pytest.raises(DeviceError):
        view.act("id", "input", 2, "abc")
    view.inspect()
    current = Screen("Main", [], "changed", "new")
    with pytest.raises(DeviceError, match="Stale"):
        view.act("id", "tap", 1)
    device.shell.assert_called_once()


def test_target_apk_checks(tmp_path, monkeypatch):
    device = Mock()
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "test.apk").touch()
    with pytest.raises(ValueError):
        launch(device, PKG, project, "../test.apk")
    (project / "test.apk").touch()
    monkeypatch.setattr("droidtriage.diagnostics.apk_identity", lambda _: "wrong.package")
    with pytest.raises(ValueError):
        launch(device, PKG, project, "test.apk")
    device.command.assert_not_called()


def test_display_journal_and_interrupt(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    device = Mock(serial="one", state_key="one")
    before = {"size": "800x1200", "physical": "1000x1500", "font": "1.2", "night": "auto"}
    monkeypatch.setattr(Display, "read", lambda _: before)
    restore = Mock()
    monkeypatch.setattr(Display, "set", restore)
    monkeypatch.setattr(Display, "apply", Mock(side_effect=KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        audit(device, PKG, tmp_path)
    restore.assert_called_once_with("auto", "1.2", "800x1200")
    display = Display(device)
    assert not display.file.exists()
    display.begin()
    with pytest.raises(DeviceError):
        display.begin()
    restore.side_effect = DeviceError("disconnect")
    with pytest.raises(DeviceError):
        display.restore()
    assert display.file.exists()
    assert not Display(Mock(serial="two", state_key="two")).file.exists()


def test_diagnostics():
    d = Mock()
    d.shell.side_effect = [
        "TOTAL PSS: 1234",
        "Total frames rendered: 50\nJanky frames: 1 (2%)",
        "state: ON\nGATT Client Map\n  Entries: 4",
        "restricted",
        "restricted",
    ]
    assert perf(d, PKG) == {
        "total_pss_kb": 1234,
        "frames": 50,
        "janky_frames": 1,
        "janky_percent": 2,
    }
    assert ble(d)["gatt_entries"]["client"] == 4
    assert perf(d, PKG)["total_pss_kb"] is None


def test_mcp_capability_gates():
    default = server(PKG)
    full = server(PKG, allow_app=True, allow_ui=True, allow_screenshots=True, allow_env=True)
    names = {t.name for t in asyncio.run(default.list_tools())}
    tools = {t.name for t in asyncio.run(full.list_tools())}
    assert tools - names == {"deploy_and_launch", "set_device_env", "run_ui_audit", "act_on_ui"}
    assert len(tools) == 12
    for name, args in [
        ("manage_app_state", {"action": "stop"}),
        ("inspect_screen", {"annotated": True}),
    ]:
        with pytest.raises(Exception, match="disabled"):
            asyncio.run(default.call_tool(name, args))
