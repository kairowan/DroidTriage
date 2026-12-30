"""Device-bound USB and wireless adapter for Android SDK platform-tools."""

import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from threading import Lock


def adb_command() -> str:
    return os.environ.get("DROIDTRIAGE_ADB") or "adb"


class DeviceError(RuntimeError):
    pass


def validate_package(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)+", value, re.ASCII):
        raise ValueError("Expected an Android application ID such as com.example.app")
    return value


def run(*args: str, timeout: float = 12) -> bytes:
    try:
        result = subprocess.run(args, check=False, capture_output=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise DeviceError(f"Executable missing: {args[0]}. Check Android SDK and PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise DeviceError(f"{Path(args[0]).name} timed out after {timeout:g}s") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout).decode(errors="replace").strip()
        raise DeviceError(detail[:400] or f"Command failed ({result.returncode})")
    return result.stdout


@dataclass(frozen=True)
class _Transport:
    serial: str
    model: str
    state: str
    transport_id: str
    kind: str

    @property
    def selector(self) -> tuple[str, str]:
        # A transport ID pins the checked connection even if an IP:port is reused.
        return ("-t", self.transport_id) if self.transport_id else ("-s", self.serial)

    @cached_property
    def identity(self) -> tuple[str, str] | None:
        """Cached only for this discovery pass. Never expose device properties to MCP."""
        if self.state != "device":
            return None
        try:
            raw = (
                run(
                    adb_command(),
                    *self.selector,
                    "shell",
                    "getprop ro.serialno; getprop ro.boot.serialno; "
                    "cat /proc/sys/kernel/random/boot_id 2>/dev/null || true",
                    timeout=3,
                )
                .decode(errors="replace")
                .splitlines()
            )
        except DeviceError:
            return None
        serial = next(
            (
                s
                for s in raw[:2]
                if re.fullmatch(r"[A-Za-z0-9._-]{4,128}", s)
                and s.lower() not in {"unknown", "null", "none", "0123456789abcdef"}
                and s.strip("0")
            ),
            "",
        )
        boot = (
            raw[2]
            if len(raw) > 2 and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", raw[2])
            else ""
        )
        if not boot.strip("0-"):
            boot = ""
        return (serial, boot) if serial or boot else None


def _transports() -> list[_Transport]:
    found = []
    for line in run(adb_command(), "devices", "-l").decode(errors="replace").splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[0] in {"List", "*"}:
            continue
        serial, state = parts[:2]
        props = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        kind = "usb"
        if serial.startswith("emulator-"):
            kind = "emulator"
        elif "usb" not in props and (":" in serial or "_adb-tls-connect" in serial):
            kind = "wifi"
        found.append(
            _Transport(serial, props.get("model", ""), state, props.get("transport_id", ""), kind)
        )
    return sorted(found, key=lambda item: item.kind != "usb")


def _groups() -> list[list[_Transport]]:
    groups: dict[object, list[_Transport]] = {}
    for route in _transports():
        groups.setdefault(route.identity or route, []).append(route)
    return list(groups.values())


def devices() -> list[dict[str, str]]:
    result = []
    for group in _groups():
        preferred = group[0]
        result.append(
            {
                "serial": preferred.serial,
                "state": preferred.state,
                "model": preferred.model,
                "transport": preferred.kind,
                "connections": ",".join(dict.fromkeys(r.kind for r in group)),
            }
        )
    return result


class Device:
    def __init__(self, serial: str):
        self._route = _Transport(serial, "", "device", "", "fixed")
        self._identity: tuple[str, str] | None = None
        self._lock = Lock()

    @property
    def serial(self) -> str:
        return self._route.serial

    @property
    def transport(self) -> str:
        return self._route.kind

    @property
    def selector(self) -> tuple[str, str]:
        return self._route.selector

    @property
    def state_key(self) -> str:
        if self._identity:
            hardware, boot = self._identity
            return hardware or boot
        return self.serial

    @classmethod
    def select(cls, serial: str | None = None) -> "Device":
        selector = serial or os.getenv("ANDROID_SERIAL")
        online = [group for group in _groups() if group[0].state == "device"]
        if selector:
            online = [
                group
                for group in online
                if any(r.serial == selector for r in group)
                or (group[0].identity and group[0].identity[0] == selector)
            ] or [group for group in online if any(r.model == selector for r in group)]
        if len(online) != 1:
            raise DeviceError(
                "Need one authorized device. Run droidtriage doctor and specify --serial."
            )
        preferred = online[0][0]
        device = cls(preferred.serial)
        device._route = preferred
        device._identity = preferred.identity
        return device

    def command(self, *args: str) -> list[str]:
        # Resolve before dispatch. Never replay an input, APK install or other side effect.
        with self._lock:
            if self._route.kind != "fixed":
                routes = [r for r in _transports() if r.state == "device"]
                if self._identity is None:
                    if self._route not in routes:
                        raise DeviceError("Unverified connection lost. Select the device again.")
                else:
                    routes.sort(key=lambda r: (r.kind != "usb", r != self._route))
                    for candidate in routes:
                        if candidate.identity == self._identity:
                            self._route = candidate
                            break
                    else:
                        raise DeviceError(
                            "Original device unavailable. Waiting for verified USB or Wi-Fi."
                        )
            return [adb_command(), *self.selector, *args]

    def shell(self, *args: str, timeout: float = 12) -> str:
        return (
            run(*self.command("shell", shlex.join(args)), timeout=timeout)
            .decode(errors="replace")
            .strip()
        )

    def foreground(self, package: str) -> str:
        info = self.shell("dumpsys", "window")
        if info.count("mCurrentFocus=") != 1:
            raise DeviceError("Ambiguous window focus. Action blocked.")
        match = re.search(r"mCurrentFocus=Window\{[^\n}]*?\s([\w.]+)/([\w.$]+)\}", info)
        if not match or match[1] != package:
            raise DeviceError("Target window is not focused or focus is unknown. Action blocked.")
        return f"{match[1]}/{match[2]}"

    def screenshot(self, package: str) -> bytes:
        self.foreground(package)
        data = run(*self.command("exec-out", "screencap", "-p"))
        self.foreground(package)
        if not data.startswith(b"\x89PNG"):
            raise DeviceError("Could not capture screen")
        return data

    def processes(self, package: str) -> dict[int, str]:
        found = {}
        for line in self.shell("ps", "-A", "-o", "PID,NAME").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0].isdigit() and belongs(parts[1], package):
                found[int(parts[0])] = parts[1]
        return found

    def log_args(self, *tail: str) -> list[str]:
        return self.command(
            "logcat", "-b", "main", "-b", "system", "-b", "crash", "-v", "threadtime", *tail, "*:V"
        )


def belongs(process: str, package: str) -> bool:
    return process == package or process.startswith(package + ":")


def apk_identity(path: Path) -> str:
    aapt = shutil.which("aapt")
    if not aapt:
        adb = shutil.which(adb_command())
        sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
        root = Path(sdk) if sdk else Path(adb or ".").resolve().parent.parent
        tools = sorted((root / "build-tools").glob("*/aapt.exe" if os.name == "nt" else "*/aapt"))
        if not tools:
            raise DeviceError("Set ANDROID_HOME or add Android SDK build-tools/aapt to PATH")
        aapt = str(tools[-1])
    info = run(aapt, "dump", "badging", str(path), timeout=30).decode(errors="replace")
    match = re.search(r"^package: name='([^']+)'", info, re.MULTILINE)
    if not match:
        raise DeviceError("Unknown APK identity")
    return match[1]
