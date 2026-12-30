"""Run the Android SDK's Retrace locally, keeping the original evidence on failure."""

import os
import re
import shutil
import subprocess
from pathlib import Path

from .adb import adb_command
from .logs import causes, redact

MAP_ID = re.compile(r"^#\s*pg_map_id:\s*(\S+)", re.MULTILINE)
FRAME_ID = re.compile(r"^at\s+[^()]+\(r8-map-id-([\w.-]+)(?::\d+)?\)$")


def find_retrace() -> str | None:
    if tool := shutil.which("retrace"):
        return tool
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    adb = shutil.which(adb_command())
    if not sdk and not adb:
        return None
    root = Path(sdk) if sdk else Path(str(adb)).resolve().parent.parent
    filename = "retrace.bat" if os.name == "nt" else "retrace"
    candidates = (root / "cmdline-tools").glob(f"*/bin/{filename}")

    def version(path: Path) -> tuple[bool, tuple[int, ...]]:
        name = path.parent.parent.name
        return name == "latest", tuple(map(int, re.findall(r"\d+", name)))

    for candidate in sorted(candidates, key=version, reverse=True):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def retrace(trace: list[str], mapping: Path) -> dict:
    """Return stack metadata without exposing SDK stderr or mapping paths."""
    try:
        if not mapping.is_file():
            return {"status": "failed", "warning": "Expected a local mapping file."}
        with mapping.open("rb") as file:
            header = file.read(8192).decode(errors="replace")
    except OSError:
        return {"status": "failed", "warning": "Cannot read the mapping file."}
    if not header.strip():
        return {"status": "failed", "warning": "Empty mapping file."}
    map_id = MAP_ID.search(header)
    ids = {match[1] for line in trace if (match := FRAME_ID.match(line.strip()))}
    if map_id and ids and ids != {map_id[1]}:
        return {
            "status": "mismatch",
            "warning": "R8 map ID mismatch. Use the mapping from this build.",
        }

    tool = find_retrace()
    if not tool:
        return {
            "status": "failed",
            "warning": "Install Android SDK Command-line Tools or put retrace on PATH.",
        }
    try:
        result = subprocess.run(
            [tool, "--quiet", str(mapping.resolve())],
            input="\n".join(trace) + "\n",
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=20,
        )
    except subprocess.TimeoutExpired:
        return {"status": "failed", "warning": "Retrace timed out after 20s."}
    except OSError:
        return {"status": "failed", "warning": "Cannot start Retrace. Check the SDK and JDK."}
    if result.returncode or not result.stdout.strip():
        return {
            "status": "failed",
            "warning": "Retrace failed. Check the mapping file, SDK and JDK.",
        }
    lines = [redact(line.strip()[:4096]) for line in result.stdout.splitlines() if line.strip()]
    if len(lines) > 1024:
        return {"status": "failed", "warning": "Retrace output exceeded 1024 lines."}
    if lines == trace:
        return {
            "status": "unchanged",
            "warning": "Retrace did not change the stack. Check the build and mapping.",
        }
    info: dict = {
        "status": "restored",
        "id_checked": bool(ids and map_id),
        "trace": lines,
        "causes": causes(lines),
    }
    if any(line.startswith("<OR>") for line in lines):
        info.update(
            status="ambiguous",
            warning="Retrace returned alternatives. Automatic source lookup skipped.",
        )
    elif not info["id_checked"]:
        info["warning"] = "Mapping ID unavailable. Verify that the mapping matches this build."
    return info
