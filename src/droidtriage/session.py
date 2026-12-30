"""Device-bound log session shared by the CLI and MCP."""

import json
import subprocess
import time
import uuid
from collections import Counter, deque
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Lock, Thread

from .adb import Device, DeviceError, run
from .logs import LINE, Detector, Entry, Incident
from .retrace import retrace
from .source import SourceMap


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("x", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


class Session:
    def __init__(
        self,
        device: Device,
        package: str,
        project: Path | None = None,
        include_code: bool = False,
        *,
        mapping: Path | None = None,
    ):
        self.device = device
        self.package = package
        self.detector = Detector(package)
        self.source = SourceMap(project) if project else None
        self.include_code = include_code
        self.mapping = mapping
        self.id = uuid.uuid4().hex
        self.actions: deque[dict] = deque(maxlen=30)
        self.lock = Lock()
        self._stop = Event()
        self._proc: subprocess.Popen | None = None
        self._stream_selector: tuple[str, str] | None = None
        self._worker: Thread | None = None
        self._tracker: Thread | None = None
        self._pending: deque[Entry] = deque(maxlen=500)
        self.status = "idle"
        self.last_change = 0.0
        self._delivered: deque[tuple] = deque(maxlen=20)

    def record(self, action: str) -> None:
        self.actions.append({"time": datetime.now(UTC).isoformat(), "action": action})

    def load_recent(self) -> None:
        self.detector = Detector(self.package)
        data = run(*self.device.log_args("-t", "5000"), timeout=20)
        for line in data.decode(errors="replace").splitlines():
            entry = self.detector.feed(line)
            if entry:
                self._pending.append(entry)
        self.status = "snapshot"

    def start(self, history: bool = False) -> None:
        if self._worker:
            return
        if history:
            self.load_recent()
        self.detector.processes = self.device.processes(self.package)
        self._stop.clear()
        self._worker = Thread(target=self._stream, daemon=True)
        self._worker.start()
        self._tracker = Thread(target=self._refresh_processes, daemon=True)
        self._tracker.start()

    def _refresh_processes(self) -> None:
        # Refresh PIDs and move a still-running logcat when USB becomes available.
        while not self._stop.wait(3):
            if self.status != "streaming":
                continue
            with self.lock:
                previous = self.detector.processes.copy()
                proc = self._proc
            try:
                active = self.device.processes(self.package)
            except DeviceError:
                active = None
            with self.lock:
                if proc is None or proc is not self._proc:
                    continue
                if active is not None and previous == self.detector.processes:
                    self.detector.processes = active
                if (
                    active is None or self._stream_selector != self.device.selector
                ) and proc.poll() is None:
                    self.status = "disconnected"
                    proc.terminate()

    def close(self) -> None:
        self._stop.set()
        with self.lock:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()
        if self._worker:
            self._worker.join(timeout=15)
            self._worker = None
        if self._tracker:
            self._tracker.join(timeout=15)
            self._tracker = None

    def _stream(self) -> None:
        # -T is inclusive. Deduplicate only the already delivered rows of the last
        # millisecond, keeping counts because identical lines can be legitimate.
        cursor = "1"
        boundary: Counter[int] = Counter()
        while not self._stop.is_set():
            try:
                args = self.device.log_args("-T", cursor)
                replay = boundary.copy()
                with self.lock:
                    if self._stop.is_set():
                        break
                    self._proc = subprocess.Popen(
                        args,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        errors="replace",
                    )
                    self._stream_selector = args[1], args[2]
                    self.status = "streaming"
                with self._proc as proc:
                    assert proc.stdout
                    for line in proc.stdout:
                        if match := LINE.match(line):
                            if match[1] != cursor:
                                cursor = match[1]
                                boundary.clear()
                                replay.clear()
                            key = hash(line)
                            if replay[key]:
                                replay[key] -= 1
                                continue
                            boundary[key] += 1
                        with self.lock:
                            previous = (
                                self.detector.incidents[-1] if self.detector.incidents else None
                            )
                            before = len(previous.trace) if previous else 0
                            entry = self.detector.feed(line)
                            if entry:
                                self._pending.append(entry)
                            if self.detector.incidents:
                                latest = self.detector.incidents[-1]
                                if previous is not latest or len(latest.trace) != before:
                                    self.last_change = time.monotonic()
            except (OSError, DeviceError):
                pass
            if self._stop.is_set():
                break
            self.status = "disconnected"
            while not self._stop.wait(1):
                try:
                    processes = self.device.processes(self.package)
                    with self.lock:
                        self.detector.processes = processes
                    break
                except DeviceError:
                    continue

    def drain(self) -> list[Entry]:
        with self.lock:
            entries = list(self._pending)
            self._pending.clear()
            return entries

    def ready(self) -> list[Incident]:
        with self.lock:
            if time.monotonic() - self.last_change < 0.5:
                return []
            items = []
            for incident in self.detector.incidents:
                key = (incident.kind, incident.pid, incident.time, incident.process)
                if key not in self._delivered:
                    items.append(deepcopy(incident))
                    self._delivered.append(key)
            return items

    def bundle(self, incident: Incident | None = None, *, index: int | None = None) -> dict:
        with self.lock:
            count = len(self.detector.incidents)
            if incident is None:
                offset = index if index is not None else 0
                if not 0 <= offset < max(1, count):
                    raise ValueError(f"No such incident. Available count: {count}")
                if count:
                    incident = deepcopy(self.detector.incidents[-1 - offset])
            logs = self.detector.recent()
        result: dict = {
            "schema_version": 1,
            "session_id": self.id,
            "device": self.device.serial,
            "transport": self.device.transport,
            "package": self.package,
            "status": self.status,
            "actions": list(self.actions),
            "incident": None,
        }
        if index is not None:
            result["incident_count"] = count
        if incident:
            result["incident"] = incident.export()
            trace = incident.trace
            if self.mapping and incident.kind == "java":
                info = retrace(trace, self.mapping)
                result["retrace"] = info
                if info["status"] in {"ambiguous", "mismatch"}:
                    return result
                trace = info.get("trace", trace)
            if self.source:
                result["frames"] = self.source.locate(trace, include_code=self.include_code)
        else:
            result["logs"] = logs
        return result
