"""Keep only known fields from vendor-dependent dumpsys text."""

import re
from pathlib import Path

from .adb import Device, DeviceError, apk_identity, run


def _number(pattern: str, source: str) -> int | None:
    match = re.search(pattern, source, re.MULTILINE)
    return int(match[1]) if match else None


def perf(device: Device, package: str) -> dict:
    mem = device.shell("dumpsys", "meminfo", package)
    gfx = device.shell("dumpsys", "gfxinfo", package)
    frames = _number(r"^Total frames rendered:\s*(\d+)", gfx)
    jank = _number(r"^Janky frames:\s*(\d+)", gfx)
    return {
        "total_pss_kb": _number(r"^\s*TOTAL(?: PSS:)?\s+(\d+)", mem),
        "frames": frames,
        "janky_frames": jank,
        "janky_percent": round(jank * 100 / frames, 2) if frames and jank is not None else None,
    }


def ble(device: Device) -> dict:
    data = device.shell("dumpsys", "bluetooth_manager")
    state = re.search(r"(?im)^\s*state:\s*(ON|OFF|TURNING_ON|TURNING_OFF)\b", data)
    return {
        "adapter": state[1].upper() if state else None,
        "gatt_entries": {
            k.lower(): _number(rf"(?i)^\s*GATT {k} Map\s+Entries:\s*(\d+)", data)
            for k in ["Scanner", "Client", "Server", "Handle"]
        },
    }


def app_state(
    device: Device, package: str, action: str = "status", permission: str | None = None
) -> dict:
    if action == "stop":
        device.shell("am", "force-stop", package)
    elif action in {"grant", "revoke"}:
        if not permission or not re.fullmatch(r"android\.permission\.[A-Z_0-9]+", permission):
            raise ValueError("Expected android.permission.NAME")
        device.shell("pm", action, package, permission)
    elif action != "status":
        raise ValueError("Unknown app operation")
    data = device.shell("dumpsys", "package", package)
    perms = dict(
        re.findall(
            r"^\s*(android\.permission\.[A-Z_0-9]+): granted=(true|false)", data, re.MULTILINE
        )
    )
    return {
        "processes": device.processes(package),
        "permissions": {k: v == "true" for k, v in perms.items()},
    }


def launch(device: Device, package: str, project: Path | None, apk: str | None = None) -> dict:
    if apk:
        if project is None:
            raise ValueError("APK install requires --project")
        path = (project / apk).resolve(strict=True)
        if (
            not path.is_relative_to(project.resolve())
            or path.suffix != ".apk"
            or not path.is_file()
        ):
            raise ValueError("Expected an APK in the project")
        if apk_identity(path) != package:
            raise ValueError("APK application ID differs from locked target")
        output = run(*device.command("install", "-r", str(path)), timeout=120)
        if b"Success" not in output:
            raise DeviceError("APK installation did not succeed")
    info = device.shell(
        "cmd",
        "package",
        "resolve-activity",
        "--brief",
        "-a",
        "android.intent.action.MAIN",
        "-c",
        "android.intent.category.LAUNCHER",
        package,
    )
    component = info.splitlines()[-1] if info else ""
    if not re.fullmatch(re.escape(package) + r"/[\w.$]+", component):
        raise DeviceError("No target launcher activity")
    report = device.shell("am", "start", "-W", "-S", "-n", component, timeout=35)
    if "Status: ok" not in report or not re.search(
        rf"^Activity: {re.escape(package)}/", report, re.MULTILINE
    ):
        raise DeviceError("Launch failed")
    return {
        "component": component,
        "installed": bool(apk),
        "launch_ms": _number(r"TotalTime: (\d+)", report),
    }
