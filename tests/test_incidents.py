import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from droidtriage.adb import Device, validate_package
from droidtriage.cli import app
from droidtriage.logs import Detector, redact
from droidtriage.session import Session
from droidtriage.source import SourceMap

FIXTURES = Path(__file__).parent / "fixtures"
PKG = "sample.store.debug"


def line(pid, msg, tag="AndroidRuntime"):
    return f"01-02 03:04:05.123 {pid} {pid} E {tag}: {msg}"


def test_cli_offline():
    result = CliRunner().invoke(
        app,
        [
            "replay",
            str(FIXTURES / "crash.log"),
            "-p",
            PKG,
            "--project",
            str(FIXTURES / "demo"),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    (bundle,) = json.loads(result.stdout)
    assert bundle["incident"]["causes"] == [
        "java.lang.RuntimeException: Checkout failed",
        "java.lang.NullPointerException",
    ]
    assert "×2" in bundle["incident"]["context"][0]
    assert "unrelated" not in result.stdout and "13812345678" not in result.stdout
    (frame,) = bundle["frames"]
    assert frame["path"] == "Cart.kt" and ">    5 |" in frame["snippet"]


@pytest.mark.parametrize("value", ["foo", "a.b;id", "com.example/../x", "-p", ""])
def test_package_validation(value):
    with pytest.raises(ValueError):
        validate_package(value)


def test_restart_interleaved_and_bounded():
    s = Session(Device("mock"), PKG, FIXTURES)
    detector = s.detector
    for pid in range(1, 21):
        detector.feed(line(pid, "FATAL EXCEPTION: main"))
        detector.feed(line(800, "FATAL EXCEPTION: other"))
        detector.feed(line(800, f"Process: {PKG}x, PID: 800"))
        detector.feed(line(pid, f"Process: {PKG}:worker, PID: {pid}"))
        detector.feed(line(pid, "at sample.checkout.Cart$1.invokeSuspend(Cart.kt:5)"))
        detector.feed(line(401, f"Process {PKG}:worker (pid {pid}) has died", "ActivityManager"))
        assert detector.feed(line(pid, "foreign", "Other")) is None
        (current,) = s.ready()
        assert current.pid == pid and current.process.endswith(":worker")
        assert not s.ready()
    assert len(detector.incidents) == 10
    assert "snippet" not in s.bundle()["frames"][0]
    assert all("other" not in t for t in detector.recent())
    detector.feed(line(401, f"Start proc 100:{PKG}/u0a4", "ActivityManager"))
    for i in range(550):
        detector.feed(line(100, f"Log {i}", "Tag"))
    assert len(detector.entries) == 500
    assert len(detector.recent(tag="Tag", keyword="log 549")) == 1
    detector.feed(line(401, "Start proc 100:other.app/u0a4", "ActivityManager"))
    assert detector.feed(line(100, "foreign", "Tag")) is None


def test_anr_native_and_filter():
    d = Detector(PKG)
    for msg in [
        f"ANR in {PKG} (screen)",
        "PID: 111",
        "Reason: Timed out",
        "ANR in other.app",
        "PID: 222",
    ]:
        d.feed(line(500, msg, "ActivityManager"))
    for msg in [
        "*** *** ***",
        f"pid: 123, tid: 123, name: a  >>> {PKG} <<<",
        "signal 11 (SIGSEGV)",
        "#00 pc 123",
        "*** *** ***",
        "pid: 444, tid: 444 >>> other.app <<<",
        "signal 6",
    ]:
        d.feed(line(700, msg, "DEBUG"))
    anr, native = d.incidents
    assert anr.pid == 111 and anr.trace[-1] == "Reason: Timed out"
    assert native.pid == 123 and native.trace[-1] == "#00 pc 123"
    assert not d.recent(keyword="other.app")


@pytest.mark.parametrize(
    "secret", ["Bearer abc123.foo", '"token":"test"', "password=xyz", "10.11.12.13", "13812345678"]
)
def test_redact(secret):
    assert redact(secret) == "[redacted]"


def test_mapping_diff_and_ambiguity(tmp_path):
    src = tmp_path / "Cart.kt"
    src.write_text("package sample.checkout\nfun total() = 0")
    for args in (
        ["init", "-q"],
        ["add", "Cart.kt"],
        [
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.org",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "base",
        ],
    ):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    src.write_text("package sample.checkout\nfun total() = 1")
    mapper = SourceMap(tmp_path)
    trace = ["at sample.checkout.CartKt.total(Cart.kt:2)"]
    (frame,) = mapper.locate(trace, include_code=True)
    assert "+fun total() = 1" in frame["diff"]
    assert (
        mapper.locate(["at sample.checkout.CartKt.total(Cart.kt:4)"])[0]["status"]
        == "line_out_of_range"
    )
    assert mapper.locate(["at foreign.CartKt.total(Cart.kt:2)"])[0]["status"] == "unmatched"
    (tmp_path / "flavor").mkdir()
    (tmp_path / "flavor/Cart.kt").write_text(src.read_text())
    (ambiguous,) = mapper.locate(trace, include_code=True)
    assert ambiguous["status"] == "ambiguous" and "snippet" not in ambiguous
    assert mapper.locate(["at sample.checkout.CartKt.total(../Cart.kt:2)"]) == []
