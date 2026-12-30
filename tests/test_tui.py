import asyncio
import json
from pathlib import Path
from threading import Event

from textual.widgets import Input, Static, Tabs
from typer.testing import CliRunner

from droidtriage.adb import Device
from droidtriage.cli import app
from droidtriage.logs import Incident
from droidtriage.replay import InputFormat, read_incidents
from droidtriage.session import Session
from droidtriage.tui import Dashboard, LogView, details

FIXTURES = Path(__file__).parent / "fixtures"
PKG = "sample.store.debug"


def recording(tmp_path):
    session = Session(Device("offline"), PKG, FIXTURES / "demo", True)
    session.status = "offline"
    items = read_incidents(FIXTURES / "crash.log", InputFormat.logcat, session.detector)
    return Dashboard(session, tmp_path, items)


def test_offline_keyboard_navigation_and_export(tmp_path):
    async def run():
        dashboard = recording(tmp_path)
        async with dashboard.run_test(size=(126, 30)) as pilot:
            await dashboard.workers.wait_for_complete()
            logs = dashboard.query_one(LogView)
            detail = dashboard.query_one("#detail", Static)
            assert "Cart.kt:5" in str(detail.content)
            assert "items!!.sum()" in str(detail.content)
            assert len(logs.rows) == 6 and logs.rows[0].count == 2
            assert "13812345678" not in logs.render_line(0).text
            await pilot.press("slash", "q", "s", "i", "p", "l", "1")
            assert dashboard.query_one(Input).value == "qsipl1"
            assert not logs.rows and not list(tmp_path.iterdir())
            await pilot.press("escape", "slash")
            dashboard.query_one(Input).value = "tag:Cart EMPTY"
            await pilot.press("enter")
            assert len(logs.rows) == 1 and logs.rows[0].tag == "Cart"
            await pilot.press("l", "l", "l", "l")
            assert not logs.rows
            await pilot.press("2")
            assert dashboard.query_one(Tabs).active == "trace"
            assert "Caused by:" in str(detail.content)
            await pilot.press("3")
            assert "[redacted]" in str(detail.content)
            await pilot.press("4")
            assert "Git diff" in str(detail.content)
            await pilot.press("s", "s")
            exports = list(tmp_path.glob("incident-*.json"))
            assert len(exports) == 2
            (saved,) = read_incidents(exports[0], InputFormat.bundle, dashboard.session.detector)
            assert saved.pid == 1730
            assert "13812345678" not in json.dumps(saved.export())
            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            assert not dashboard.query_one("#stream").display
            await pilot.press("i")
            assert dashboard.query_one("#stream").display
            assert not dashboard.query_one("#inspector").display
            await pilot.resize_terminal(124, 30)
            await pilot.pause()
            assert dashboard.query_one("#inspector").display
            await pilot.press("q")

    asyncio.run(run())


def test_pause_keeps_collecting_and_selection_survives_new_incidents(tmp_path):
    async def run():
        session = Session(Device("mock"), PKG)
        session.status = "streaming"
        dashboard = Dashboard(session, tmp_path, [])

        def feed(pid):
            with session.lock:
                for message in (
                    "FATAL EXCEPTION: main",
                    f"Process: {PKG}, PID: {pid}",
                    "java.lang.Error: example",
                ):
                    entry = session.detector.feed(
                        f"01-01 01:01:01.000 {pid} {pid} E AndroidRuntime: {message}"
                    )
                    if entry:
                        session._pending.append(entry)

        async with dashboard.run_test(size=(80, 24)) as pilot:
            assert not dashboard.entries
            await pilot.press("p")
            feed(11)
            dashboard._poll()
            assert not dashboard.entries and not dashboard.incidents
            await pilot.press("p")
            await dashboard.workers.wait_for_complete()
            assert len(dashboard.entries) == 2 and dashboard.selected.pid == 11
            feed(22)
            dashboard._poll()
            await pilot.pause()
            assert dashboard.selected.pid == 22
            await pilot.press("right_square_bracket")
            assert dashboard.selected.pid == 11
            feed(33)
            dashboard._poll()
            await pilot.pause()
            assert dashboard.selected.pid == 11
            await pilot.press("left_square_bracket")
            assert dashboard.selected.pid == 22
            session.status = "disconnected"
            dashboard._poll()
            assert "DISCONNECTED" in str(dashboard.query_one("#state", Static).content)

    asyncio.run(run())


def test_slow_lookup_never_replaces_a_new_selection(tmp_path, monkeypatch):
    async def run():
        dashboard = recording(tmp_path)
        dashboard.incidents.append(Incident("anr", "offline", PKG, 123, [], ["Reason: blocked"]))
        release = Event()
        resolve = dashboard.session.bundle

        def slow(item):
            if item.pid == 1730:
                release.wait(timeout=4)
            return resolve(item)

        monkeypatch.setattr(dashboard.session, "bundle", slow)
        async with dashboard.run_test() as pilot:
            try:
                await pilot.press("right_square_bracket")
                assert dashboard.selected.pid == 123
                assert dashboard.bundle is None
            finally:
                release.set()
            await dashboard.workers.wait_for_complete()
            assert dashboard.bundle["incident"]["pid"] == 123

    asyncio.run(run())


def test_retraced_details_and_git_diff():
    bundle = {
        "incident": {"trace": ["at a.a.a(SourceFile:3)"], "truncated": False},
        "retrace": {"status": "restored", "trace": ["at sample.Cart.total(Cart.kt:5)"]},
        "frames": [{"status": "matched", "diff": "-old\n+new"}],
    }
    trace = details(bundle, "trace").plain
    assert "Cart.kt:5" in trace and "SourceFile:3" in trace
    assert "-old\n+new" in details(bundle, "diff").plain


def test_cli_rejects_pipes_and_conflicting_inputs():
    runner = CliRunner()
    result = runner.invoke(app, ["tui", "-p", PKG])
    assert result.exit_code == 1 and "interactive terminal" in result.output
    result = runner.invoke(
        app, ["tui", "-p", PKG, "--replay", str(FIXTURES / "crash.log"), "--history"]
    )
    assert result.exit_code == 1 and "live sessions" in result.output
