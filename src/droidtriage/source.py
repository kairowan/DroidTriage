"""Read only local source files from the selected project, with explicit uncertainty."""

import os
import re
import subprocess
from pathlib import Path

from .logs import redact

FRAME = re.compile(r"^\s*at (?:[\w.]+/)?([\w.$]+)\.([^()]+)\(([^/\\:()]+\.(?:kt|java)):(\d+)\)")
PACKAGE = re.compile(r"^\s*package\s+([\w.]+)", re.MULTILINE)
SKIP = {"build", "out", "node_modules", "target", "vendor", "dist"}


class SourceMap:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Project must be a directory")
        self.index: dict[str, list[Path]] = {}

    def refresh(self) -> None:
        self.index.clear()
        for parent, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")]
            for name in files:
                if name.endswith((".kt", ".java")):
                    self.index.setdefault(name, []).append(Path(parent) / name)

    def _diff(self, path: Path) -> str | None:
        try:
            result = subprocess.run(
                [
                    "git",
                    "--literal-pathspecs",
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-color",
                    "HEAD",
                    "--",
                    str(path.relative_to(self.root)),
                ],
                cwd=self.root,
                check=False,
                capture_output=True,
                timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode:
            return None
        data = result.stdout.decode(errors="replace")
        return redact(data)[:4000] + ("\n… [truncated]" if len(data) > 4000 else "")

    def locate(self, trace: list[str], *, include_code: bool = False) -> list[dict]:
        # ponytail: Reindex on demand so edited source sets never reuse stale matches.
        self.refresh()
        result: list[dict] = []
        seen = set()
        included: set[tuple[str, str]] = set()
        # Innermost cause first, retaining frame order within each cause.
        groups: list[list[str]] = [[]]
        for line in trace:
            if line.strip().startswith("Caused by:"):
                groups.append([])
            groups[-1].append(line)
        for group in reversed(groups):
            for line in group:
                frame = FRAME.match(line)
                if not frame or frame[1].startswith(
                    ("android.", "androidx.", "java.", "kotlin.", "kotlinx.", "dalvik.")
                ):
                    continue
                owner, _, name, number = frame.groups()
                key = (owner, name, number)
                if key in seen or not number.isascii() or len(number) > 8:
                    continue
                seen.add(key)
                file_key = (owner.rpartition(".")[0], name)
                item = self._lookup(
                    owner,
                    name,
                    int(number),
                    include_code and file_key not in included and len(included) < 3,
                )
                if "snippet" in item:
                    included.add(file_key)
                result.append(item)
                if len(result) >= 16:
                    break
            if len(result) >= 16:
                break
        return result

    def _lookup(self, owner: str, name: str, number: int, include_code: bool) -> dict:
        candidates = []
        for path in sorted(self.index.get(name, [])):
            try:
                if (
                    path.is_symlink()
                    or not path.resolve().is_relative_to(self.root)
                    or not path.is_file()
                    or path.stat().st_size > 2_000_000
                ):
                    continue
                source = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            package = PACKAGE.search(source)
            if (package[1] if package else "") == owner.rpartition(".")[0]:
                candidates.append((path, source))
        item: dict = {"owner": owner, "file": name, "line": number, "status": "unmatched"}
        if len(candidates) > 1:
            item.update(
                status="ambiguous",
                candidates=[str(p.relative_to(self.root)) for p, _ in candidates][:20],
            )
        elif candidates:
            path, source = candidates[0]
            lines = source.splitlines()
            item["path"] = str(path.relative_to(self.root))
            if not 1 <= number <= len(lines):
                item["status"] = "line_out_of_range"
            else:
                item.update(status="matched", build_version_verified=False)
                if include_code:
                    item["snippet"] = "\n".join(
                        f"{'>' if n == number else ' '} {n:4} | {redact(lines[n - 1])[:240]}"
                        for n in range(max(1, number - 15), min(len(lines), number + 15) + 1)
                    )
                    item["diff"] = self._diff(path)
        return item
