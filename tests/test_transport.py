import json
import time
from threading import Event
from unittest.mock import Mock

import pytest

from droidtriage.adb import Device, DeviceError, devices
from droidtriage.audit import Display
from droidtriage.session import Session
from droidtriage.ui import UI, Screen

USB = "phone001 device usb:1-2 model:Same transport_id:1"
WIFI = "192.0.2.1:4545 device model:Same transport_id:2"
MDNS = "adb-example._adb-tls-connect._tcp device model:Same transport_id:3"
OTHER = "phone002 device usb:1-3 model:Same transport_id:4"
BOOT = "5f071f9a-0831-486d-b656-56bbee885000"
PKG = "sample.app"


class Bridge:
    def __init__(self):
        self.rows = [USB]
        self.identity = {n: ("phone001", BOOT) for n in ("1", "2", "3")}
        self.identity["4"] = ("phone002", BOOT[:-1] + "1")
        self.sent = []

    def __call__(self, command, *args, **kwargs):
        if args == ("devices", "-l"):
            return ("List of devices attached\n" + "\n".join(self.rows)).encode()
        assert args[0] == "-t"
        if args[2] == "shell" and args[3].startswith("getprop ro.serialno;"):
            hardware, boot = self.identity[args[1]]
            return f"{hardware}\n{hardware}\n{boot}\n".encode()
        self.sent.append(args)
        if args[-1].startswith("input "):
            raise DeviceError("connection closed after dispatch")
        return b"123 sample.app\n"


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    fake = Bridge()
    monkeypatch.setattr("droidtriage.adb.run", fake)
    return fake


def test_dual_connections_and_port_change(bridge):
    bridge.rows = [WIFI, USB, MDNS]
    assert devices() == [
        {
            "serial": "phone001",
            "state": "device",
            "model": "Same",
            "transport": "usb",
            "connections": "usb,wifi",
        }
    ]
    for selector in (None, "Same", "phone001", "192.0.2.1:4545"):
        device = Device.select(selector)
        assert device.transport == "usb"
    bridge.rows = [WIFI]
    assert device.log_args("-T", "1")[1:3] == ["-t", "2"]
    assert device.transport == "wifi"
    assert Device.select("phone001").serial == "192.0.2.1:4545"
    bridge.rows = [MDNS]
    assert device.command("install", "-r", "sample.apk")[1:3] == ["-t", "3"]
    bridge.rows = [MDNS, USB]
    assert device.command("exec-out", "screencap")[1:3] == ["-t", "1"]
    assert BOOT not in json.dumps(devices())


def test_another_phone_and_reused_address_are_never_selected(bridge):
    device = Device.select()
    bridge.rows = [OTHER, WIFI]
    with pytest.raises(DeviceError):
        Device.select("Same")
    assert device.command("shell", "ps")[2] == "2"
    bridge.identity["2"] = bridge.identity["4"]
    with pytest.raises(DeviceError, match="unavailable"):
        device.shell("input", "tap", "1", "2")
    bridge.rows = [OTHER, USB.replace(" device ", " unauthorized ")]
    with pytest.raises(DeviceError):
        device.command("install")
    assert not bridge.sent


def test_unknown_identity_does_not_merge_or_follow_another_endpoint(bridge):
    bridge.identity["1"] = bridge.identity["2"] = ("unknown", "")
    bridge.rows = [USB, WIFI]
    assert len(devices()) == 2
    with pytest.raises(DeviceError):
        Device.select()
    device = Device.select("phone001")
    bridge.rows = [WIFI]
    with pytest.raises(DeviceError, match="Unverified connection lost"):
        device.command("shell", "ps")


def test_input_error_not_replayed_and_old_snapshot_rejected(bridge, monkeypatch):
    device = Device.select()
    with pytest.raises(DeviceError, match="dispatch"):
        device.shell("input", "tap", "1", "2")
    assert len(bridge.sent) == 1
    view = UI(device, PKG)
    monkeypatch.setattr(view, "_read", lambda: Screen("Main", [], "digest", "id"))
    view.inspect()
    bridge.rows = [WIFI]
    device.command("shell", "ps")
    with pytest.raises(DeviceError, match="Connection changed"):
        view.act("id", "back")
    assert len(bridge.sent) == 1


def test_display_journal_survives_connection_change(bridge, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    saved = {"night": "yes", "font": "1.2", "size": "reset"}
    monkeypatch.setattr(Display, "read", lambda _: saved)
    restore = Mock()
    monkeypatch.setattr(Display, "set", restore)
    first = Display(Device.select())
    first.begin()
    bridge.rows = [WIFI]
    second = Display(Device.select())
    assert second.file == first.file
    second.restore()
    restore.assert_called_once_with("yes", "1.2", "reset")
    assert not first.file.exists()


def test_stream_migrates_and_replays_only_missing_rows(bridge, monkeypatch):
    session = Session(Device.select(), PKG)
    original_id = session.id
    started = []
    stamp = "01-02 03:04:05.123"
    row = f"{stamp} 123 123 I Test: before\n"

    class Logcat:
        def __init__(self, args, **kwargs):
            self.args = args
            self.stopped = Event()
            self.stdout = self.lines()
            self.number = len(started)
            started.append(self)

        def lines(self):
            yield row
            if self.number:
                yield f"{stamp} 123 123 I Test: during\n"
            self.stopped.wait(5)

        def poll(self):
            return 0 if self.stopped.is_set() else None

        def terminate(self):
            self.stopped.set()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.terminate()

    monkeypatch.setattr("droidtriage.session.subprocess.Popen", Logcat)
    wait = session._stop.wait
    monkeypatch.setattr(session._stop, "wait", lambda _: wait(0.03))

    def until(predicate):
        deadline = time.monotonic() + 3
        while not predicate():
            assert time.monotonic() < deadline
            time.sleep(0.01)

    try:
        session.start()
        until(lambda: len(session.detector.entries) == 1)
        bridge.rows = []
        started[0].terminate()
        until(lambda: session.status == "disconnected")
        bridge.rows = [WIFI]
        until(lambda: len(session.detector.entries) == 2)
        assert session.bundle()["transport"] == "wifi"
        bridge.rows = [WIFI, USB]
        until(lambda: len(started) == 3)
        assert [proc.args[2] for proc in started] == ["1", "2", "1"]
        assert started[1].args[-2] == stamp
        assert session.bundle()["transport"] == "usb"
        assert session.id == original_id
    finally:
        session.close()
    assert [(e.message, e.count) for e in session.detector.entries] == [
        ("before", 1),
        ("during", 1),
    ]
