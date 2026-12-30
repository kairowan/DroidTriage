"""Offline inputs. Rebuild all derived fields from the recorded stack, never trust saved paths."""

import json
import re
from enum import StrEnum
from pathlib import Path

from .adb import belongs
from .logs import PROCESS, Detector, Incident, redact


class InputFormat(StrEnum):
    logcat = "logcat"
    stack = "stack"
    bundle = "bundle"


def _lines(value: object, limit: int) -> list[str]:
    if (
        not isinstance(value, list)
        or len(value) > limit
        or not all(
            isinstance(line, str) and "\n" not in line and "\r" not in line for line in value
        )
    ):
        raise ValueError("Invalid or oversized incident lines")
    return [redact(line[:4300]) for line in value]


def _bundles(path: Path, package: str) -> list[Incident]:
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Bundle exceeds 16 MiB")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except RecursionError as exc:
        raise ValueError("Invalid bundle nesting") from exc
    records = data if isinstance(data, list) else [data]
    if len(records) > 10:
        raise ValueError("Expected at most ten incidents per replay")
    return [_incident(item, package) for item in records]


def _incident(data: object, package: str) -> Incident:
    if (
        not isinstance(data, dict)
        or data.get("schema_version") != 1
        or data.get("package") != package
    ):
        raise ValueError("Expected a DroidTriage v1 bundle for the requested package")
    item = data.get("incident")
    if not isinstance(item, dict) or not item.get("trace"):
        raise ValueError("Bundle has no incident")
    process, kind, pid, stamp = (item.get(k) for k in ("process", "kind", "pid", "time"))
    if (
        not isinstance(process, str)
        or not belongs(process, package)
        or not re.fullmatch(r"[\w.]+(?::[\w.]+)?", process)
        or kind not in ("java", "native", "anr")
        or not isinstance(stamp, str)
        or (pid is not None and (type(pid) is not int or pid < 1))
    ):
        raise ValueError("Invalid incident metadata or target process")
    trace = _lines(item.get("trace"), 256)
    if kind == "java":
        for line in trace:
            match = PROCESS.fullmatch(line.strip())
            if match and (match[1] != process or int(match[2]) != pid):
                raise ValueError("Process in trace differs from bundle metadata")
    return Incident(
        kind,
        redact(stamp[:64]),
        process,
        pid,
        _lines(item.get("context", []), 80),
        trace,
        truncated=bool(item.get("truncated")),
    )


def _stack(path: Path, package: str) -> Incident:
    incident = Incident("java", "offline", package, None, [])
    with path.open(encoding="utf-8-sig", errors="replace") as lines:
        for raw in lines:
            line = raw.strip()
            if not line:
                continue
            if len(incident.trace) >= 256:
                incident.truncated = True
                break
            if match := PROCESS.fullmatch(line):
                if not belongs(match[1], package) or incident.pid is not None:
                    raise ValueError("Expected one stack for the requested package")
                incident.process, incident.pid = match[1], int(match[2])
            incident.trace.append(redact(line[:4096]))
    if not any(line.startswith("at ") for line in incident.trace):
        raise ValueError("Expected a Java or Kotlin stack containing 'at' frames")
    return incident


def read_incidents(path: Path, fmt: InputFormat, detector: Detector) -> list[Incident]:
    if fmt == InputFormat.stack:
        return [_stack(path, detector.package)]
    if fmt == InputFormat.bundle:
        return _bundles(path, detector.package)
    with path.open(encoding="utf-8-sig", errors="replace") as lines:
        for line in lines:
            detector.feed(line)
    return list(detector.incidents)
