"""Parse threadtime logs without depending on the process surviving the crash."""

import re
from collections import deque
from dataclasses import asdict, dataclass, field

from .adb import belongs, validate_package

LEVELS = "VDIWEFA"
LINE = re.compile(
    r"^(\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\s+(\d+)\s+\d+\s+([VDIWEFA])\s+([^:]+):\s?(.*)$"
)
START = re.compile(r"\bStart proc (\d+):([^/\s]+)")
DEATH = re.compile(r"\bProcess (\S+) \(pid (\d+)\) has died")
PROCESS = re.compile(r"Process: ([\w.:]+), PID: (\d+)")
ANR = re.compile(r"ANR in ([\w.:]+)")
NATIVE = re.compile(r"pid: (\d+),.*>>>\s*([\w.:]+)\s*<<<")
SECRET = re.compile(
    r"(?i)\bBearer\s+[\w.+/=_~-]+|"
    r"""["']?\b(?:password|passwd|token|access_token|refresh_token|api[-_]?key|secret|authorization|cookie)\b["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\n,;]+)|"""
    r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)|"
    r"\b(?:10\.\d+|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b"
)


def redact(text: str) -> str:
    return SECRET.sub("[redacted]", re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text))


@dataclass
class Entry:
    time: str
    pid: int
    level: str
    tag: str
    message: str
    count: int = 1

    def matches(self, level: str, tag: str, keyword: str) -> bool:
        return (
            LEVELS.index(self.level) >= LEVELS.index(level)
            and (not tag or tag == self.tag)
            and keyword.casefold() in self.message.casefold()
        )

    def display(self) -> str:
        repeat = f" ×{self.count}" if self.count > 1 else ""
        return f"{self.time} {self.pid} {self.level}/{self.tag}: {self.message}{repeat}"


@dataclass
class Incident:
    kind: str
    time: str
    process: str
    pid: int | None
    context: list[str]
    trace: list[str] = field(default_factory=list)
    truncated: bool = False

    def export(self) -> dict:
        data = asdict(self)
        data["causes"] = causes(self.trace)
        return data


def causes(trace: list[str]) -> list[str]:
    result = []
    for raw in trace:
        line = re.sub(r'^Exception in thread "[^"]+"\s+', "", raw.strip())
        if line.startswith("Caused by: ") or re.match(r"^[\w.$]+(?:Exception|Error)(?::|$)", line):
            result.append(line.removeprefix("Caused by: "))
    return result


class Detector:
    def __init__(self, package: str, processes: dict[int, str] | None = None):
        self.package = validate_package(package)
        self.processes = dict(processes or {})
        self.entries: deque[Entry] = deque(maxlen=500)
        self.incidents: deque[Incident] = deque(maxlen=10)
        self._headers: dict[int, str] = {}
        self._blocks: dict[tuple[int, str], Incident] = {}

    def _incident(
        self, kind: str, entry: Entry, process: str, pid: int | None, trace: list[str]
    ) -> Incident:
        if len(self.incidents) == self.incidents.maxlen:
            self._blocks = {k: v for k, v in self._blocks.items() if v is not self.incidents[0]}
        incident = Incident(
            kind, entry.time, process, pid, [e.display() for e in list(self.entries)[-80:]], trace
        )
        self.incidents.append(incident)
        self._blocks[entry.pid, entry.tag] = incident
        return incident

    def _append(self, entry: Entry) -> None:
        if self.entries:
            last = self.entries[-1]
            if (last.pid, last.level, last.tag, last.message) == (
                entry.pid,
                entry.level,
                entry.tag,
                entry.message,
            ):
                last.count += 1
                return
        self.entries.append(entry)

    def feed(self, line: str) -> Entry | None:
        match = LINE.match(line.rstrip("\r\n"))
        if not match:
            return None
        stamp, raw_pid, level, tag, msg = match.groups()
        pid, tag = int(raw_pid), tag.strip()
        entry = Entry(stamp, pid, level, redact(tag[:100]), redact(msg[:4096]))
        key = (pid, tag)
        msg = entry.message.strip()
        block = self._blocks.get(key)
        related = False

        if tag == "ActivityManager":
            if start := START.search(msg):
                child = int(start[1])
                self._blocks.pop((child, "AndroidRuntime"), None)
                self._headers.pop(child, None)
                self.processes.pop(child, None)
                if belongs(start[2], self.package):
                    self.processes[child] = start[2]
                return None
            if death := DEATH.search(msg):
                child = int(death[2])
                self.processes.pop(child, None)
                self._headers.pop(child, None)
                self._blocks.pop((child, "AndroidRuntime"), None)
                return None
            if anr := ANR.match(msg):
                self._blocks.pop(key, None)
                if not belongs(anr[1], self.package):
                    return None
                self._incident("anr", entry, anr[1], None, [msg])
                related = True
            elif block and msg.startswith(("PID:", "Reason:", "ErrorId:", "Frozen:", "Parent:")):
                if msg.startswith("PID:") and msg[4:].strip().isdigit():
                    block.pid = int(msg[4:])
                self._extend(block, msg)
                related = True
            else:
                self._blocks.pop(key, None)
        elif tag == "AndroidRuntime" and level in "EF":
            if msg.startswith("FATAL EXCEPTION"):
                self._blocks.pop(key, None)
                if len(self._headers) >= 64:
                    self._headers.pop(next(iter(self._headers)))
                self._headers[pid] = msg
                return None
            if proc := PROCESS.match(msg):
                header = self._headers.pop(pid, None)
                self._blocks.pop(key, None)
                if not belongs(proc[1], self.package) or int(proc[2]) != pid:
                    self.processes.pop(pid, None)
                    return None
                self.processes[pid] = proc[1]
                if header:
                    self._incident("java", entry, proc[1], pid, [header, msg])
                related = True
            elif block:
                self._extend(block, msg)
                related = True
        elif tag == "DEBUG" and level in "FE":
            if msg.startswith("*** ***"):
                self._blocks.pop(key, None)
            elif native := NATIVE.search(msg):
                self._blocks.pop(key, None)
                if belongs(native[2], self.package):
                    self._incident("native", entry, native[2], int(native[1]), [msg])
                    related = True
            elif block and (
                msg.startswith(("signal ", "Abort message:", "backtrace:", "#", "Cause:"))
            ):
                self._extend(block, msg)
                related = True

        if related or pid in self.processes:
            self._append(entry)
            return entry
        return None

    @staticmethod
    def _extend(block: Incident, msg: str) -> None:
        if len(block.trace) < 256:
            block.trace.append(msg)
        else:
            block.truncated = True

    def recent(
        self, limit: int = 80, level: str = "V", tag: str = "", keyword: str = ""
    ) -> list[str]:
        if level not in list(LEVELS) or not 1 <= limit <= 500:
            raise ValueError("Expected level V/D/I/W/E/F/A and limit 1..500")
        return [e.display() for e in self.entries if e.matches(level, tag, keyword)][-limit:]
