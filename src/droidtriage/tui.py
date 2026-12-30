"""Read-only Android dashboard for live sessions and saved incidents."""

import asyncio
from copy import copy
from pathlib import Path
from typing import ClassVar
from uuid import uuid4

from rich.cells import cell_len
from rich.segment import Segment
from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.geometry import Size
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Input, OptionList, Static, Tab, Tabs

from .logs import LEVELS, Entry, Incident, causes
from .session import Session, save_json

MUTED = "#90a4bd"
MINT = "#50e3bf"
AMBER = "#ffc377"
RED = "#ff858b"
BLUE = "#8dc7ff"
COLORS = {"V": MUTED, "D": BLUE, "I": MINT, "W": AMBER, "E": RED, "F": RED, "A": RED}
LEVEL_NAMES = ("All", "Debug+", "Info+", "Warn+", "Error+", "Fatal+", "Assert")


class LogView(ScrollView, can_focus=True):
    """Render the visible rows only, including when a filter changes on every keystroke."""

    def __init__(self) -> None:
        super().__init__(id="logs")
        self.rows: list[Entry] = []
        self.empty_message = ""

    def replace_rows(self, rows: list[Entry]) -> None:
        self.rows = rows
        width = max((cell_len(e.display().expandtabs(4)) for e in rows), default=0)
        self.virtual_size = Size(width, len(rows))
        self.refresh()
        self.scroll_end(animate=False, x_axis=False)

    def render_line(self, y: int) -> Strip:
        x, top = self.scroll_offset
        if not self.rows and y == 1:
            return Strip([Segment(self.empty_message, self.rich_style)]).crop_extend(
                0, self.size.width, self.rich_style
            )
        if y + top >= len(self.rows):
            return Strip.blank(self.size.width, self.rich_style)
        entry = self.rows[y + top]
        row = Text(entry.time[-12:] + " ", style=MUTED)
        row.append(f" {entry.level} ", style=f"bold #0e1724 on {COLORS[entry.level]}")
        row.append(f" {entry.tag} ", style=BLUE)
        row.append(entry.message.strip().expandtabs(4), style="#e1e9f3")
        if entry.count > 1:
            row.append(f" ×{entry.count}", style=AMBER)
        row.append(f"  · {entry.pid}", style=MUTED)
        return Strip(list(row.render(self.app.console))).crop_extend(
            x, x + self.size.width, self.rich_style
        )


def summary(item: Incident) -> str:
    chain = causes(item.trace)
    if chain:
        return chain[-1]
    return next(
        (line for line in item.trace if line.startswith(("Reason:", "signal "))), item.process
    )


def details(bundle: dict, page: str) -> Text:
    incident = bundle["incident"]
    info = bundle.get("retrace", {})
    trace = info.get("trace", incident["trace"])
    out = Text()
    if page == "context":
        out.append("\n".join(incident["context"]) or "No pre-incident logs captured.")
        return out
    if info:
        out.append(
            f"R8 · {info['status']}  ", style=MINT if info["status"] == "restored" else AMBER
        )
        out.append(info.get("warning", "") + "\n", style=AMBER)
    if page == "trace":
        if incident["truncated"]:
            out.append("Stack truncated\n", style=AMBER)
        for line in trace:
            out.append(line + "\n", style=RED if line.startswith("Caused by:") else "")
        if "trace" in info:
            out.append("\nORIGINAL STACK\n", style=MUTED)
            out.append("\n".join(incident["trace"]))
        return out
    frames = bundle.get("frames", [])
    matches = [frame for frame in frames if frame["status"] == "matched"]
    if not matches:
        if "frames" not in bundle and not info:
            out.append("Open with --src to locate local code.", style=MUTED)
        elif not frames:
            out.append(
                "No source location available. Open Trace for the recorded stack.", style=MUTED
            )
        for frame in frames:
            out.append(f"{frame['file']}:{frame['line']} · {frame['status']}\n", style=AMBER)
            for candidate in frame.get("candidates", []):
                out.append(f"  {candidate}\n")
        return out
    if page == "diff":
        for frame in matches:
            if not frame.get("diff"):
                continue
            for line in frame["diff"].splitlines():
                color = MINT if line.startswith("+") else RED if line.startswith("-") else MUTED
                out.append(line + "\n", style=color)
        if not any(frame.get("diff") for frame in matches):
            out.append("No Git diff available for the mapped excerpts.", style=MUTED)
        return out
    for frame in matches:
        out.append(f"{frame['path']}:{frame['line']}", style="bold " + MINT)
        if "snippet" in frame:
            out.append("  · local build unverified", style=MUTED)
        out.append("\n")
        for line in frame.get("snippet", "").splitlines():
            out.append(line + "\n", style="bold #ffe8ab on #483725" if line.startswith(">") else "")
        out.append("\n")
    return out


class Dashboard(App[None]):
    TITLE = "DroidTriage"
    CSS_PATH = "dashboard.tcss"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar[list[BindingType]] = [
        ("q", "quit", "Quit"),
        ("slash", "search", "Filter"),
        ("escape", "leave_search", "Back"),
        ("l", "level", "Level"),
        ("i", "switch", "Switch pane"),
        ("p", "pause_view", "Pause"),
        ("s", "save", "Export JSON"),
        ("left_square_bracket", "move(-1)", "Previous"),
        ("right_square_bracket", "move(1)", "Next"),
        *[
            Binding(str(i), f"page('{name}')", name)
            for i, name in enumerate(("source", "trace", "context", "diff"), 1)
        ],
    ]

    def __init__(self, session: Session, output: Path, incidents: list[Incident]):
        super().__init__()
        self.session = session
        self.output = output
        self.incidents = list(reversed(incidents))
        self.offline = session.status == "offline"
        self.paused = False
        self.inspector = bool(incidents)
        self.entries: list[Entry] = []
        self.level = 0
        self.selected: Incident | None = None
        self.bundle: dict | None = None
        self._loading = False
        self._status = ""

    def compose(self) -> ComposeResult:
        with Horizontal(id="header"):
            yield Static(" ◆ DroidTriage ", id="brand")
            yield Static(self.session.package, markup=False, id="package")
            yield Static(self.session.device.serial, markup=False, id="serial")
            yield Static(id="state")
        with Horizontal(id="panes"):
            with Vertical(id="stream"):
                with Horizontal(id="filters"):
                    yield Static(" All ", id="level")
                    yield Input(placeholder="Filter messages · tag:Name", id="search", compact=True)
                    yield Static(id="count")
                yield LogView()
            with Vertical(id="inspector"):
                yield Static(" INCIDENTS", id="heading")
                yield OptionList(id="incidents", markup=False, compact=True)
                yield Static(id="cause", markup=False)
                yield Tabs(
                    Tab("1 Source", id="source"),
                    Tab("2 Trace", id="trace"),
                    Tab("3 Context", id="context"),
                    Tab("4 Diff", id="diff"),
                    id="tabs",
                    active="source" if self.session.source else "trace",
                )
                with VerticalScroll(id="detail-scroll"):
                    yield Static("Waiting for an incident…", id="detail", markup=False)
        yield Static(id="keys")

    def on_mount(self) -> None:
        self._layout_panes()
        self._refresh_entries()
        self._list_incidents()
        self._poll()
        self._focus_pane()
        if not self.offline:
            self.set_interval(0.25, self._poll)

    def on_resize(self, event: events.Resize) -> None:
        self._layout_panes(event.size.width)

    def _layout_panes(self, width: int | None = None) -> None:
        width = width or self.size.width
        small = width < 104 or (self.offline and not self.entries)
        self.query_one("#stream").display = not small or not self.inspector
        self.query_one("#inspector").display = not small or self.inspector
        self.query_one("#serial").display = width >= 90 and not self.offline
        keys = Text()
        shortcuts = [("i", "Panes"), ("/", "Filter"), ("l", "Level")]
        if not self.offline:
            shortcuts.append(("p", "Resume" if self.paused else "Pause"))
        if width >= 74:
            shortcuts.append(("[ ]", "Select"))
        shortcuts.extend([("s", "Save"), ("q", "Quit")])
        for key, label in shortcuts:
            keys.append(key, style="bold " + MINT)
            keys.append(f" {label}  ")
        self.query_one("#keys", Static).update(keys)

    def _focus_pane(self) -> None:
        self._layout_panes()
        self.query_one("#incidents" if self.inspector else "#logs").focus()

    def _poll(self) -> None:
        if not self.paused and not self.offline:
            if self.session.drain():
                self._refresh_entries()
            if incoming := self.session.ready():
                if self.incidents and self.selected is self.incidents[0]:
                    self.selected = None
                self.incidents = (list(reversed(incoming)) + self.incidents)[:10]
                self._list_incidents()
        endpoint = self.query_one("#serial", Static)
        if endpoint.content != self.session.device.serial:
            endpoint.update(self.session.device.serial)
        state = self.session.status.upper()
        if self.paused:
            state = "PAUSED · " + state
        if self.incidents:
            state += f"  · {len(self.incidents)} incident" + (
                "s" if len(self.incidents) != 1 else ""
            )
        if state != self._status:
            self._status = state
            color = (
                AMBER
                if self.paused or self.session.status == "disconnected"
                else BLUE
                if self.offline
                else MINT
            )
            self.query_one("#state", Static).update(Text(f" ● {state} ", style="bold " + color))

    def _refresh_entries(self) -> None:
        with self.session.lock:
            self.entries = list(self.session.detector.entries)
            # Only the most recent row may still accumulate duplicate messages.
            if self.entries:
                self.entries[-1] = copy(self.entries[-1])
        self._filter()

    def _filter(self) -> None:
        query = self.query_one(Input).value.strip()
        tag = ""
        if query.startswith("tag:"):
            token, _, query = query.partition(" ")
            tag = token[4:]
        rows = [e for e in self.entries if e.matches(LEVELS[self.level], tag, query.strip())]
        view = self.query_one(LogView)
        view.empty_message = (
            "No matching logs"
            if self.entries
            else "No log stream in this recording"
            if self.offline
            else "Waiting for target logs…"
        )
        view.replace_rows(rows)
        self.query_one("#count", Static).update(f" {len(rows)}/{len(self.entries)} ")
        self.query_one("#level", Static).update(f" {LEVEL_NAMES[self.level]} ")

    def on_input_changed(self) -> None:
        self._filter()

    def on_input_submitted(self) -> None:
        self._focus_pane()

    def _list_incidents(self) -> None:
        widget = self.query_one(OptionList)
        self.query_one("#heading", Static).update(f" INCIDENTS  {len(self.incidents)}")
        if not self.incidents:
            self.query_one("#cause", Static).update("No incident recorded")
            return
        prompts = []
        for item in self.incidents:
            row = Text(item.time[-12:] + "  ", style=MUTED)
            row.append(f"{item.kind.upper()}  ", style=RED if item.kind != "anr" else AMBER)
            if item.pid:
                row.append(f"PID {item.pid}  ", style=BLUE)
            row.append(item.process, style="#e1e9f3")
            row.no_wrap = True
            row.overflow = "ellipsis"
            prompts.append(row)
        index = next((i for i, item in enumerate(self.incidents) if item is self.selected), 0)
        with widget.prevent(OptionList.OptionHighlighted):
            widget.clear_options().add_options(prompts)
            widget.highlighted = index
        self._select(index)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_index == event.option_list.highlighted:
            self._select(event.option_index)

    def _select(self, index: int) -> None:
        item = self.incidents[index]
        if self.selected is item:
            return
        self.selected = item
        self.bundle = None
        self.query_one("#cause", Static).update(Text(summary(item), style="bold " + RED))
        self.query_one("#detail", Static).update("Resolving stack…")
        if not self._loading:
            self._loading = True
            self._resolve()

    @work
    async def _resolve(self) -> None:
        # One lookup at a time: SourceMap builds a mutable index. Skip obsolete selections.
        try:
            while self.selected:
                item = self.selected
                try:
                    bundle = await asyncio.to_thread(self.session.bundle, item)
                except OSError as exc:
                    if self.selected is not item:
                        continue
                    self.query_one("#detail", Static).update(Text(f"Lookup failed · {exc}"))
                    return
                if self.selected is item:
                    self.bundle = bundle
                    chain = bundle.get("retrace", {}).get("causes")
                    if chain:
                        self.query_one("#cause", Static).update(
                            Text(chain[-1], style="bold " + RED)
                        )
                    self._show_details()
                    return
        finally:
            self._loading = False

    def _show_details(self) -> None:
        if self.bundle:
            page = self.query_one(Tabs).active or "source"
            content = details(self.bundle, page)
            self.query_one("#detail", Static).update(content)
            scroll = self.query_one("#detail-scroll", VerticalScroll)
            scroll.scroll_home(animate=False)
            if page == "source":
                before, marker, _ = content.plain.partition("\n>")
                if marker and scroll.size.height:
                    rows = len(Text(before).wrap(self.console, max(1, scroll.size.width - 1)))
                    if rows >= scroll.size.height - 1:
                        scroll.scroll_to(y=max(0, rows - scroll.size.height // 2), animate=False)

    def on_tabs_tab_activated(self) -> None:
        self._show_details()

    def action_switch(self) -> None:
        self.inspector = not self.inspector
        self._focus_pane()

    def action_search(self) -> None:
        self.inspector = False
        self._layout_panes()
        self.query_one(Input).focus()

    def action_leave_search(self) -> None:
        if isinstance(self.focused, Input):
            self.query_one(Input).value = ""
        self._focus_pane()

    def action_level(self) -> None:
        self.inspector = False
        self._focus_pane()
        self.level = (self.level + 1) % len(LEVELS)
        self._filter()

    def action_pause_view(self) -> None:
        if self.offline:
            return
        self.paused = not self.paused
        self._layout_panes()
        self._poll()

    def action_move(self, delta: int) -> None:
        if self.incidents:
            self.inspector = True
            self._focus_pane()
            widget = self.query_one(OptionList)
            widget.highlighted = ((widget.highlighted or 0) + delta) % len(self.incidents)

    def action_page(self, name: str) -> None:
        self.inspector = True
        self._layout_panes()
        self.query_one(Tabs).active = name
        self.query_one("#detail-scroll").focus()

    def action_save(self) -> None:
        if not self.bundle:
            self.notify("Select a resolved incident first.", severity="warning")
            return
        path = self.output / f"incident-{uuid4().hex[:12]}.json"
        try:
            save_json(path, self.bundle)
        except OSError as exc:
            self.notify(str(exc), title="Export failed", severity="error")
        else:
            self.notify(str(path), title="Incident saved")
