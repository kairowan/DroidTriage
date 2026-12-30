"""Target-only, snapshot-bound UI inspection and interaction."""

import hashlib
import io
import re
import time
import uuid
from dataclasses import dataclass
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from PIL import Image, ImageDraw, ImageFont

from .adb import Device, DeviceError, run
from .logs import redact


@dataclass
class Node:
    role: str
    label: str
    resource: str
    bounds: tuple[int, int, int, int]
    enabled: bool
    clickable: bool
    scrollable: bool
    password: bool
    checked: bool | None
    focused: bool = False

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.bounds
        return ((l + r) // 2, (t + b) // 2)

    def summary(self, n: int) -> str:
        flags = []
        if self.resource:
            flags.append(f"id={self.resource}")
        if self.label:
            flags.append(repr(self.label))
        if not self.enabled:
            flags.append("disabled")
        elif self.clickable:
            flags.append("tap")
        if self.scrollable:
            flags.append("scroll")
        if self.checked is not None:
            flags.append(f"checked={self.checked}")
        return f"[{n}] {self.role} " + " ".join(flags)


@dataclass
class Screen:
    activity: str
    nodes: list[Node]
    digest: str
    snapshot_id: str
    warning: str | None = None

    def public(self) -> dict:
        return {
            "snapshot_id": self.snapshot_id,
            "activity": self.activity,
            "elements": [node.summary(i) for i, node in enumerate(self.nodes, 1)],
            "warning": self.warning,
        }


def compress(xml: bytes, package: str) -> list[Node]:
    root = ElementTree.fromstring(xml)
    nodes: list[Node] = []
    for element in root.iter("node"):
        a = element.attrib
        if a.get("package") != package or a.get("visible-to-user") == "false":
            continue
        bounds = re.fullmatch(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", a.get("bounds", ""))
        if not bounds:
            continue
        l, t, r, b = [max(0, int(x)) for x in bounds.groups()]
        if l >= r or t >= b:
            continue
        role = a.get("class", "View").split(".")[-1]
        resource = a.get("resource-id", "").split("/")[-1]
        if resource in {"statusBarBackground", "navigationBarBackground"}:
            continue
        password = a.get("password") == "true"
        clickable = a.get("clickable") == "true"
        scrollable = a.get("scrollable") == "true"
        label = "[password]" if password else a.get("text") or a.get("content-desc", "")
        if not (
            label or clickable or scrollable or role == "EditText" or a.get("checkable") == "true"
        ):
            continue
        if not label and clickable:
            labels = [
                child.get("text", "")
                for child in element
                if child.get("text")
                and child.get("package") == package
                and child.get("visible-to-user") != "false"
                and child.get("password") != "true"
                and child.get("clickable") != "true"
            ]
            label = " ".join(labels)[:160]
        # Skip plain labels already carried by their tappable parent.
        if (
            nodes
            and nodes[-1].clickable
            and not (resource or clickable or scrollable or password)
            and role == "TextView"
        ):
            x, y, u, v = nodes[-1].bounds
            if x <= l and y <= t and u >= r and v >= b and label in nodes[-1].label:
                continue
        nodes.append(
            Node(
                role,
                redact(label)[:160],
                redact(resource)[:120],
                (l, t, r, b),
                a.get("enabled") != "false",
                clickable,
                scrollable,
                password,
                a.get("checked") == "true" if a.get("checkable") == "true" else None,
                a.get("focused") == "true",
            )
        )
    return nodes


def annotate(png: bytes, screen: Screen) -> bytes:
    with Image.open(io.BytesIO(png)) as img:
        image = img.convert("RGB")
    for node in screen.nodes:
        if node.password:
            ImageDraw.Draw(image).rectangle(node.bounds, fill="black")
    ratio = min(1, 1024 / max(image.size))
    image.thumbnail((1024, 1024))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=14)
    for index, node in enumerate(screen.nodes, 1):
        x, y, u, v = [round(i * ratio) for i in node.bounds]
        draw.rectangle((x, y, u, v), outline="#ff453a", width=2)
        draw.rectangle((x, y, x + 10 * len(str(index)) + 5, y + 18), fill="#a80810")
        draw.text((x + 2, y), str(index), font=font, fill="white")
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


class UI:
    def __init__(self, device: Device, package: str):
        self.device = device
        self.package = package
        self.last: Screen | None = None
        self._selector = device.selector

    def _read(self) -> Screen:
        activity = self.device.foreground(self.package)
        for mode in ([], ["--compressed"]):
            try:
                data = run(
                    *self.device.command("exec-out", "uiautomator", "dump", *mode, "/dev/tty"),
                    timeout=7,
                )
                start = data.find(b"<hierarchy")
                end = data.find(b"</hierarchy>")
                if start < 0 or end < 0 or end > 8_000_000:
                    continue
                xml = data[start : end + len(b"</hierarchy>")]
                nodes = compress(xml, self.package)
                if self.device.foreground(self.package) != activity:
                    raise DeviceError("Activity changed during inspection")
                if nodes:
                    return Screen(
                        activity, nodes, hashlib.sha256(xml).hexdigest(), uuid.uuid4().hex
                    )
            except (DeviceError, ParseError, DefusedXmlException):
                continue
        return Screen(
            self.device.foreground(self.package),
            [],
            "",
            "",
            "No usable target UI tree. Actions disabled.",
        )

    def inspect(self) -> Screen:
        self.last = None
        self.last = self._read()
        self._selector = self.device.selector
        return self.last

    def wait(self, query: str, timeout: float = 10, absent: bool = False) -> Screen:
        if not query.strip() or not 0 < timeout <= 60:
            raise ValueError("Provide a query and a timeout in (0,60]")
        deadline = time.monotonic() + timeout
        while True:
            screen = self.inspect()
            if (
                screen.nodes
                and any(
                    query.casefold() in (n.label + " " + n.resource).casefold()
                    for n in screen.nodes
                )
                != absent
            ):
                return screen
            if time.monotonic() >= deadline:
                raise DeviceError("UI condition timed out")
            time.sleep(0.25)

    def act(self, snapshot_id: str, action: str, index: int | None = None, text: str = "") -> None:
        expected = self.last
        self.last = None
        if not snapshot_id or not expected or expected.snapshot_id != snapshot_id:
            raise DeviceError("Unknown or consumed snapshot. Inspect again.")
        current = self._read()
        if self._selector != self.device.selector:
            raise DeviceError("Connection changed. Inspect again.")
        if (current.activity, current.digest) != (expected.activity, expected.digest):
            raise DeviceError("Stale UI. Inspect again.")
        if self.device.foreground(self.package) != current.activity:
            raise DeviceError("Activity changed before input")
        if action == "back":
            self.device.shell("input", "keyevent", "KEYCODE_BACK")
            return
        if not index or not 1 <= index <= len(current.nodes):
            raise ValueError("Invalid element number")
        node = current.nodes[index - 1]
        if not node.enabled or node.password:
            raise DeviceError("Disabled or password field")
        x, y = node.center
        if action in ("swipe_up", "swipe_down") and node.scrollable:
            delta = (node.bounds[3] - node.bounds[1]) // 4 * (1 if action == "swipe_up" else -1)
            self.device.shell(
                "input", "swipe", str(x), str(y + delta), str(x), str(y - delta), "350"
            )
        elif action == "tap" and node.clickable:
            self.device.shell("input", "tap", str(x), str(y))
        elif action == "input" and node.role == "EditText":
            if not re.fullmatch(r"[a-zA-Z0-9 ._@+-]{1,120}", text):
                raise ValueError("Only short plain ASCII input is supported")
            self.device.shell("input", "tap", str(x), str(y))
            focused = self._read()
            if focused.activity != current.activity or not any(
                n.role == node.role
                and n.focused
                and not n.password
                and n.resource == node.resource
                and n.bounds == node.bounds
                for n in focused.nodes
            ):
                raise DeviceError("Input target changed or lost focus")
            if self.device.foreground(self.package) != current.activity:
                raise DeviceError("Activity changed before input")
            self.device.shell("input", "text", text.replace(" ", "%s"))
        else:
            raise DeviceError("Element does not support this action")
