import asyncio
import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from droidtriage.adb import Device
from droidtriage.cli import app
from droidtriage.logs import Incident
from droidtriage.replay import InputFormat, read_incidents
from droidtriage.retrace import find_retrace
from droidtriage.server import server
from droidtriage.session import Session

ROOT = Path(__file__).parent / "fixtures" / "r8"
STACK = ROOT / "obfuscated.txt"
MAPPING = ROOT / "mapping.txt"
PKG = "sample.store"


def run_replay(path=STACK, fmt="stack", mapping=MAPPING):
    args = ["replay", str(path), "-p", PKG, "--format", fmt, "--src", str(ROOT), "--json"]
    if mapping:
        args.extend(["--mapping", str(mapping)])
    return CliRunner().invoke(app, args)


def result_bundle(result):
    assert result.exit_code == 0, result.output
    (item,) = json.loads(result.stdout)
    return item


@pytest.mark.skipif(find_retrace() is None, reason="Android SDK Retrace not installed")
def test_real_r8_stack():
    data = result_bundle(run_replay())
    assert data["retrace"]["status"] == "restored"
    assert data["retrace"]["id_checked"]
    assert data["retrace"]["causes"][0].startswith("java.lang.NullPointerException")
    assert "at a.a.a(" in data["incident"]["trace"][1]
    assert "Cart.total(Cart.java:5)" in data["retrace"]["trace"][1]
    assert ">    5 |" in data["frames"][0]["snippet"]


def test_mismatch_does_not_run_sdk(tmp_path, monkeypatch):
    tool = Mock()
    monkeypatch.setattr("droidtriage.retrace.find_retrace", tool)
    wrong = tmp_path / "mapping.txt"
    wrong.write_text("# pg_map_id: incorrect\n")
    data = result_bundle(run_replay(mapping=wrong))
    assert data["retrace"]["status"] == "mismatch" and "frames" not in data
    assert "at a.a.a(" in data["incident"]["trace"][1]
    tool.assert_not_called()


def test_replay_bundle_rebuilds_derived_data(tmp_path, monkeypatch):
    previous = result_bundle(run_replay(mapping=None))
    monkeypatch.setattr("droidtriage.source.SourceMap._diff", lambda *_: None)
    previous["frames"] = [{"snippet": "UNTRUSTED"}]
    previous["retrace"] = {"trace": ["UNTRUSTED"]}
    saved = tmp_path / "bundle.json"
    saved.write_text(json.dumps(previous))
    monkeypatch.setattr("droidtriage.retrace.find_retrace", lambda: "retrace")
    sdk = Mock(
        return_value=subprocess.CompletedProcess(
            [], 0, "at sample.checkout.Cart.total(Cart.java:5)\n", ""
        )
    )
    monkeypatch.setattr("droidtriage.retrace.subprocess.run", sdk)
    data = result_bundle(run_replay(saved, "bundle"))
    assert "UNTRUSTED" not in json.dumps(data)
    assert data["frames"][0]["line"] == 5 and data["retrace"]["id_checked"]
    assert "r8-map-id-" in sdk.call_args.kwargs["input"]
    assert sdk.call_args.args[0][-1] == str(MAPPING.resolve())


@pytest.mark.parametrize(
    "bad",
    [
        {"package": "other.app"},
        {"incident": None},
        {"incident": {"process": PKG, "kind": "java", "time": "now", "trace": [5]}},
        {"incident": {"process": "other.app", "kind": "java", "time": "now", "trace": ["at x"]}},
        {"incident": {"process": PKG, "kind": "java", "time": "now", "trace": ["at x\nat y"]}},
    ],
)
def test_bundle_validation(tmp_path, bad):
    saved = tmp_path / "bundle.json"
    saved.write_text(json.dumps({"schema_version": 1, "package": PKG, **bad}))
    result = run_replay(saved, "bundle")
    assert result.exit_code == 1 and "DroidTriage:" in result.output


def test_stack_package_and_redaction(tmp_path):
    path = tmp_path / "stack.txt"
    path.write_text("Process: other.app, PID: 2\nat a.a.a(SourceFile:1)")
    assert run_replay(path, mapping=None).exit_code == 1
    path.write_text(
        "Process: sample.store:worker, PID: 3\njava.lang.Error: Bearer abcdef\nat a.a.a(SourceFile:1)"
    )
    item = result_bundle(run_replay(path, mapping=None))
    assert "abcdef" not in json.dumps(item) and item["incident"]["pid"] == 3
    assert "retrace" not in item


@pytest.mark.parametrize("scenario", ["missing", "error", "timeout", "ambiguous", "unchanged"])
def test_retrace_fallback(scenario, monkeypatch):
    def invoke(args, **kwargs):
        if scenario == "timeout":
            raise subprocess.TimeoutExpired(args, 20)
        if scenario == "ambiguous":
            return subprocess.CompletedProcess(
                args,
                0,
                "at sample.checkout.Cart.total(Cart.java:5)\n<OR> at sample.checkout.Cart.other(Cart.java:4)\n",
            )
        return subprocess.CompletedProcess(
            args, int(scenario == "error"), kwargs["input"], "private SDK path"
        )

    monkeypatch.setattr(
        "droidtriage.retrace.find_retrace", lambda: None if scenario == "missing" else "retrace"
    )
    monkeypatch.setattr("droidtriage.retrace.subprocess.run", invoke)
    data = result_bundle(run_replay())
    assert data["retrace"]["status"] == (
        scenario if scenario in {"ambiguous", "unchanged"} else "failed"
    )
    assert not data.get("frames")
    assert "private SDK path" not in json.dumps(data)
    assert "r8-map-id-" in data["incident"]["trace"][1]


def test_mcp_retrace_respects_code_gate(monkeypatch):
    def load(session):
        session.detector.incidents.extend(
            read_incidents(STACK, InputFormat.stack, session.detector)
        )

    monkeypatch.setattr(Device, "select", lambda _: Device("mock"))
    monkeypatch.setattr(Session, "load_recent", load)
    monkeypatch.setattr(Session, "start", lambda _: None)
    sdk = Mock(
        return_value={"status": "restored", "trace": ["at sample.checkout.Cart.total(Cart.java:5)"]}
    )
    monkeypatch.setattr("droidtriage.session.retrace", sdk)
    mcp = server(PKG, project=ROOT, mapping=MAPPING)
    content = asyncio.run(mcp.call_tool("get_incident_bundle", {}))
    data = json.loads(content[0].text)
    assert data["frames"][0]["line"] == 5 and "snippet" not in data["frames"][0]
    assert sdk.call_args.args[1] == MAPPING


def test_native_does_not_invoke_retrace(monkeypatch):
    sdk = Mock()
    monkeypatch.setattr("droidtriage.session.retrace", sdk)
    data = Session(Device("offline"), PKG, mapping=MAPPING).bundle(
        Incident("native", "now", PKG, 5, [])
    )
    assert "retrace" not in data
    sdk.assert_not_called()


def test_json_round_trip_and_process_mismatch(tmp_path):
    raw = run_replay(mapping=None)
    saved = tmp_path / "results.json"
    saved.write_text(raw.stdout)
    original = result_bundle(raw)["incident"]
    assert result_bundle(run_replay(saved, "bundle", None))["incident"] == original
    data = json.loads(raw.stdout)
    data[0]["incident"]["trace"].insert(0, "Process: other.app, PID: 7")
    saved.write_text(json.dumps(data))
    assert run_replay(saved, "bundle", None).exit_code == 1


def test_logcat_mapping_without_embedded_id(tmp_path, monkeypatch):
    sample = tmp_path / "release.log"
    sample.write_text(
        "\n".join(
            "12-10 12:00:01.123 100 100 E AndroidRuntime: " + msg
            for msg in [
                "FATAL EXCEPTION: main",
                "Process: sample.store, PID: 100",
                "java.lang.RuntimeException: Checkout failed",
                "at a.a.a(SourceFile:1)",
            ]
        )
    )
    sdk = Mock(
        return_value=subprocess.CompletedProcess(
            [],
            0,
            "java.lang.RuntimeException: Checkout failed\nat sample.checkout.Cart.total(Cart.java:5)\n",
            "",
        )
    )
    monkeypatch.setattr("droidtriage.retrace.find_retrace", lambda: "retrace")
    monkeypatch.setattr("droidtriage.retrace.subprocess.run", sdk)
    monkeypatch.setattr("droidtriage.source.SourceMap._diff", lambda *_: None)
    data = result_bundle(run_replay(sample, "logcat"))
    assert data["retrace"]["id_checked"] is False and data["retrace"]["warning"]
    assert data["frames"][0]["line"] == 5
    assert data["incident"]["trace"][-1] == "at a.a.a(SourceFile:1)"
