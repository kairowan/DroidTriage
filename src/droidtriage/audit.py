"""Reversible display checks. Persist original settings before touching the device."""

import hashlib
import itertools
import json
import os
import re
import time
from pathlib import Path
from uuid import uuid4

from .adb import Device, DeviceError
from .session import save_json
from .ui import UI


class Display:
    def __init__(self, device: Device):
        self.device = device
        base = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state")))
        self.key = hashlib.sha256(device.state_key.encode()).hexdigest()
        self.file = base / "droidtriage" / (self.key + ".json")
        # Support journals written by a previous version on this same endpoint.
        legacy = self.file.with_name(hashlib.sha256(device.serial.encode()).hexdigest() + ".json")
        if not self.file.exists() and legacy.exists():
            self.file = legacy

    def read(self) -> dict:
        night = self.device.shell("cmd", "uimode", "night").split()[-1:]
        size = self.device.shell("wm", "size")
        font = self.device.shell("settings", "get", "system", "font_scale")
        original = re.search(r"Physical size: (\d+x\d+)", size)
        override = re.search(r"Override size: (\d+x\d+)", size)
        if (
            not original
            or not night
            or night[0] not in {"yes", "no", "auto"}
            or (font != "null" and not re.fullmatch(r"\d+(?:\.\d+)?", font))
        ):
            raise DeviceError("Unsupported device settings. Cannot safely restore.")
        return {
            "night": night[0],
            "font": font,
            "size": override[1] if override else "reset",
            "physical": original[1],
        }

    def begin(self) -> None:
        if self.file.exists():
            raise DeviceError("Pending display changes. Run reset-env for this device first.")
        save_json(self.file, {"device_key": self.key, "before": self.read()})

    def set(self, night: str, font: str, size: str) -> None:
        self.device.shell("cmd", "uimode", "night", night)
        self.device.shell("wm", "size", size)
        if font == "null":
            time.sleep(0.35)
            self.device.shell("settings", "delete", "system", "font_scale")
        else:
            self.device.shell("settings", "put", "system", "font_scale", font)
        time.sleep(0.2)
        current = self.read()
        if font == "null" and current["font"] == "1.0":
            self.device.shell("settings", "delete", "system", "font_scale")
            current = self.read()
        if (current["night"], current["font"], current["size"]) != (night, font, size):
            raise DeviceError(
                "Display settings did not apply. Check device permissions and reset-env."
            )

    def apply(self, dark: bool, large: bool, small: bool) -> None:
        state = self._saved()
        size = state["size"]
        if small:
            w, h = map(int, (state["physical"] if size == "reset" else size).split("x"))
            size = f"{max(200, w * 4 // 5)}x{max(200, h * 4 // 5)}"
        self.set("yes" if dark else "no", "1.3" if large else "1.0", size)

    def _saved(self) -> dict:
        if not self.file.exists():
            raise DeviceError("No saved display settings for this device.")
        data = json.loads(self.file.read_text())
        if "device_key" in data:
            if data["device_key"] != self.key:
                raise DeviceError("Device mismatch")
        elif data["serial"] != self.device.serial:
            raise DeviceError("Device mismatch")
        return data["before"]

    def restore(self) -> None:
        previous = self._saved()
        self.set(previous["night"], previous["font"], previous["size"])
        self.file.unlink()


def audit(device: Device, package: str, directory: Path) -> Path:
    display = Display(device)
    ui = UI(device, package)
    device.foreground(package)
    dest = directory / ("audit-" + uuid4().hex[:10])
    dest.mkdir(mode=0o700, parents=True)
    cards = []
    display.begin()
    try:
        for dark, large, small in itertools.product((False, True), repeat=3):
            display.apply(dark, large, small)
            time.sleep(0.5)
            screen = ui.inspect()
            if not screen.nodes:
                raise DeviceError("No stable target UI. Audit stopped.")
            name = f"{'dark' if dark else 'light'}-{'large' if large else 'normal'}-{'small' if small else 'original'}"
            (dest / f"{name}.png").write_bytes(device.screenshot(package))
            cards.append(
                f'<figure><img src="{name}.png" alt="{name}"><figcaption>{name}</figcaption></figure>'
            )
    finally:
        display.restore()
    html = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>DroidTriage · UI audit</title><style>body{background:#101720;color:white;font:16px system-ui;margin:4%}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:20px}
figure{margin:0}img{width:100%}figcaption{padding:10px 0}</style><h1>Display audit</h1><main>"""
    report = dest / "index.html"
    report.write_text(html + "".join(cards) + "</main></html>", encoding="utf-8")
    return report
