"""DroidTriage CLI."""

import json
import signal
import sys
import time
from functools import wraps
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from .adb import Device, DeviceError, adb_command, devices, run, validate_package
from .audit import Display, audit
from .diagnostics import ble
from .diagnostics import perf as performance
from .integration import Client, configure, launch_config
from .replay import InputFormat, read_incidents
from .retrace import find_retrace
from .session import Session, save_json
from .ui import UI, annotate

app = typer.Typer(
    no_args_is_help=True,
    help="Android crash triage and guarded device workflows.",
    pretty_exceptions_enable=False,
)
console = Console(highlight=False, markup=False)


def package_argument(value: str) -> str:
    try:
        return validate_package(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


Package = Annotated[str, typer.Option("--package", "-p", callback=package_argument)]
Serial = Annotated[
    str | None,
    typer.Option("--serial", "-s", help="ADB serial or unique model; defaults to ANDROID_SERIAL."),
]
Project = Annotated[
    Path | None, typer.Option("--project", "--src", exists=True, file_okay=False, resolve_path=True)
]
MappingFile = Annotated[
    Path | None,
    typer.Option(
        "--mapping",
        exists=True,
        dir_okay=False,
        resolve_path=True,
        help="R8 mapping.txt for this build. Requires Android SDK retrace.",
    ),
]
Output = Annotated[Path, typer.Option("--output", "-o", file_okay=False)]
DEFAULT = Path(".droidtriage")


def command(fn):
    @wraps(fn)
    def guarded(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (DeviceError, ValueError, OSError) as exc:
            typer.echo(f"DroidTriage: {exc}", err=True)
            raise typer.Exit(1) from exc

    return app.command()(guarded)


def emit(data: object):
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


def show(data: dict):
    incident = data["incident"]
    if not incident:
        console.print("No matching incident.")
        return
    body = [f"{incident['time']}  {incident['process']}  PID {incident['pid'] or 'unknown'}"]
    info = data.get("retrace", {})
    if info:
        body.append(f"R8 · {info['status']}")
        if info.get("warning"):
            body.append(info["warning"])
    trace = info.get("trace", incident["trace"])
    body.extend(trace[:12])
    causes = info.get("causes", incident["causes"])
    if causes:
        body.append(f"\nCause · {causes[-1]}")
    for frame in data.get("frames", []):
        if frame["status"] == "matched":
            body.append(f"\n{frame['path']}:{frame['line']} · local build unverified")
            body.append(frame.get("snippet", ""))
            if frame.get("diff"):
                body.append(frame["diff"])
            break
    console.print(
        Panel(
            Text("\n".join(body)),
            title=f"{incident['kind'].upper()} · DroidTriage",
            border_style="red",
        )
    )


@app.callback(invoke_without_command=True)
def main(version: Annotated[bool, typer.Option("--version", is_eager=True)] = False):
    """Android crash triage and guarded device workflows."""
    if version:
        from importlib.metadata import version as package_version

        typer.echo(f"DroidTriage {package_version('droidtriage')}")
        raise typer.Exit()


@command
def doctor():
    """Check ADB availability, connected devices and authorization."""
    found = devices()
    emit(
        {
            "adb": run(adb_command(), "version").decode().splitlines()[0],
            "devices": found,
            "retrace_available": find_retrace() is not None,
            "hint": None
            if any(d["state"] == "device" for d in found)
            else "Connect a device, enable USB debugging and authorize this computer.",
        }
    )


@command
def replay(
    log: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    package: Package,
    project: Project = None,
    mapping: MappingFile = None,
    input_format: Annotated[InputFormat, typer.Option("--format")] = InputFormat.logcat,
    json_output: Annotated[bool, typer.Option("--json")] = False,
):
    """Analyze logcat, a Java stack or a saved incident bundle without a device."""
    session = Session(Device("offline"), package, project, include_code=True, mapping=mapping)
    items = [session.bundle(i) for i in read_incidents(log, input_format, session.detector)]
    if json_output:
        emit(items)
    elif items:
        for item in items:
            show(item)
    else:
        console.print("No matching incident.")


@command
def watch(
    package: Package,
    serial: Serial = None,
    project: Project = None,
    mapping: MappingFile = None,
    output: Annotated[Path | None, typer.Option("--output", "-o", file_okay=False)] = None,
    level: str = "V",
    tag: str = "",
    keyword: str = "",
    history: bool = False,
    once: bool = False,
):
    """Stream target logs. --once exits after one incident. -o saves JSON bundles."""
    s = Session(Device.select(serial), package, project, include_code=True, mapping=mapping)
    s.detector.recent(level=level)
    status = ""
    endpoint = s.device.serial
    console.print(f"Watching {package} on {endpoint}", style="bold cyan")
    try:
        s.start(history)
        while True:
            if endpoint != s.device.serial:
                endpoint = s.device.serial
                console.print(f"Connected via {s.device.transport}: {endpoint}", style="cyan")
            if status != s.status:
                status = s.status
                console.print(status, style="yellow")
            for e in s.drain():
                if e.matches(level, tag, keyword):
                    console.print(
                        e.display(), style={"W": "yellow", "F": "red", "E": "red"}.get(e.level)
                    )
            for incident in s.ready():
                data = s.bundle(incident)
                show(data)
                if output:
                    filename = f"{s.id}-{incident.time.replace(':', '-').replace(' ', '_')}-{incident.pid}.json"
                    save_json(output / filename, data)
                    typer.echo(str(output / filename))
                if once:
                    return
            time.sleep(0.12)
    except KeyboardInterrupt:
        return
    finally:
        s.close()


@command
def tui(
    package: Package,
    serial: Serial = None,
    project: Project = None,
    mapping: MappingFile = None,
    output: Output = DEFAULT,
    replay: Annotated[
        Path | None,
        typer.Option(
            "--replay", exists=True, dir_okay=False, help="Inspect a local file without ADB."
        ),
    ] = None,
    input_format: Annotated[InputFormat, typer.Option("--format")] = InputFormat.logcat,
    history: bool = False,
):
    """Browse live logs and incident details in an interactive terminal."""
    if replay and (serial or history):
        raise ValueError("--serial and --history are only for live sessions")
    if not replay and input_format != InputFormat.logcat:
        raise ValueError("--format requires --replay")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("The TUI needs an interactive terminal. Use watch or replay for pipes.")
    from .tui import Dashboard

    device = Device("offline") if replay else Device.select(serial)
    session = Session(device, package, project, include_code=True, mapping=mapping)
    try:
        if replay:
            session.status = "offline"
            incidents = read_incidents(replay, input_format, session.detector)
        else:
            session.start(history)
            incidents = []
        Dashboard(session, output, incidents).run()
    finally:
        session.close()


@command
def snapshot(
    package: Package,
    serial: Serial = None,
    project: Project = None,
    mapping: MappingFile = None,
    output: Output = DEFAULT,
    screenshot: bool = False,
):
    """Write a JSON incident, current UI and logs. Request a numbered PNG explicitly."""
    s = Session(Device.select(serial), package, project, include_code=True, mapping=mapping)
    s.load_recent()
    data = s.bundle()
    data["logs"] = s.detector.recent()
    dest = output / s.id
    dest.mkdir(mode=0o700, parents=True)
    try:
        screen = UI(s.device, package).inspect()
        data["current_screen"] = screen.public()
        if screenshot:
            (dest / "current.png").write_bytes(annotate(s.device.screenshot(package), screen))
    except DeviceError as exc:
        data["screen_warning"] = str(exc)
    save_json(dest / "bundle.json", data)
    typer.echo(str(dest / "bundle.json"))


@command
def perf(package: Package, serial: Serial = None):
    """Read target memory and rendering counters."""
    emit(performance(Device.select(serial), package))


@command
def ble_status(serial: Serial = None):
    """Read adapter state and GATT registration counts."""
    emit(ble(Device.select(serial)))


@command
def ui_audit(package: Package, serial: Serial = None, output: Output = DEFAULT):
    """Change display settings temporarily and save eight local screenshots and an HTML report."""
    previous = signal.getsignal(signal.SIGTERM)

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        typer.echo(str(audit(Device.select(serial), package, output)))
    finally:
        signal.signal(signal.SIGTERM, previous)


@command
def reset_env(serial: Serial = None):
    """Restore the selected device's journaled pre-audit settings."""
    display = Display(Device.select(serial))
    display.restore()
    emit(display.read())


@command
def init(
    path: Annotated[Path | None, typer.Argument(exists=True, file_okay=False)] = None,
    client: Annotated[Client, typer.Option(help="Target client.")] = Client.codex,
    package: Annotated[str | None, typer.Option("--package", "-p")] = None,
    test_device: Annotated[
        bool | None,
        typer.Option("--test-device/--read-only", help="Choose access without prompting."),
    ] = None,
    preview: Annotated[bool, typer.Option(help="Preview without writing.")] = False,
    macos: Annotated[bool, typer.Option(hidden=True)] = False,
):
    """Connect an Android project to Codex. Defaults to the current directory."""
    from .onboarding import initialize

    initialize(path, client, package, test_device, macos, preview)


@command
def setup(
    client: Client,
    package: Package,
    project: Annotated[
        Path, typer.Option("--project", exists=True, file_okay=False, resolve_path=True)
    ],
    serial: Serial = None,
    mapping: MappingFile = None,
    replay: Annotated[
        Path | None, typer.Option("--replay", exists=True, dir_okay=False, resolve_path=True)
    ] = None,
    input_format: Annotated[InputFormat, typer.Option("--format")] = InputFormat.logcat,
    include_code: bool = False,
    allow_ui: bool = False,
    allow_app: bool = False,
    allow_env: bool = False,
    allow_screenshots: bool = False,
    write: Annotated[
        bool,
        typer.Option("--write", help="Check the stdio handshake and merge project configuration."),
    ] = False,
):
    """Preview project MCP config for codex, claude, or both. Only --write changes files."""
    flags = [
        flag
        for flag, enabled in (
            ("--include-code", include_code),
            ("--allow-ui", allow_ui),
            ("--allow-app", allow_app),
            ("--allow-env", allow_env),
            ("--allow-screenshots", allow_screenshots),
        )
        if enabled
    ]
    config = launch_config(project, package, serial, replay, input_format, mapping, flags)
    typer.echo(configure(client, project, config, write))


@command
def mcp(
    package: Package,
    serial: Serial = None,
    project: Project = None,
    mapping: MappingFile = None,
    output: Output = DEFAULT,
    replay: Annotated[Path | None, typer.Option("--replay", exists=True, dir_okay=False)] = None,
    input_format: Annotated[InputFormat, typer.Option("--format")] = InputFormat.logcat,
    include_code: bool = False,
    allow_ui: bool = False,
    allow_app: bool = False,
    allow_env: bool = False,
    allow_screenshots: bool = False,
):
    """Serve MCP over stdio. Device mutations, images and source text are opt-in."""
    from .server import server

    server(
        package,
        serial,
        project,
        replay=replay,
        input_format=input_format,
        include_code=include_code,
        mapping=mapping,
        allow_ui=allow_ui,
        allow_app=allow_app,
        allow_env=allow_env,
        allow_screenshots=allow_screenshots,
        output=output,
    ).run()


@command
def workspace_mcp():
    """Serve the current client workspace without accepting arbitrary project paths."""
    from .onboarding import project_root
    from .server import server

    try:
        project = project_root(Path.cwd())
    except ValueError:
        project = None
    server(None, project=project, allow_app=True, allow_ui=True).run()


@command
def install_codex(
    auto_test: Annotated[
        bool, typer.Option(help="Register an optional Codex test workflow hook.")
    ] = False,
    remove: Annotated[bool, typer.Option(help="Unregister the generated global entry.")] = False,
    macos: Annotated[bool, typer.Option(hidden=True)] = False,
):
    """Register DroidTriage once in the user's Codex configuration."""
    _install_client(Client.codex, auto_test, remove, macos)


@command
def install_claude(
    auto_test: Annotated[
        bool, typer.Option(help="Enable a UserPromptSubmit test reminder.")
    ] = False,
    remove: Annotated[bool, typer.Option(help="Unregister this installation.")] = False,
    macos: Annotated[bool, typer.Option(hidden=True)] = False,
):
    """Register DroidTriage once in Claude Code's user scope."""
    _install_client(Client.claude, auto_test, remove, macos)


def _install_client(client: Client, auto_test: bool, remove: bool, macos: bool) -> None:
    from . import claude_install, codex_install
    from .onboarding import _dialog

    name = "Codex" if client == Client.codex else "Claude Code"
    install = codex_install.install if client == Client.codex else claude_install.install

    if macos:
        choice = _dialog(
            "return button returned of (display dialog (item 1 of argv) with title "
            '"DroidTriage · 全局接入" buttons {"取消", "按需测试", "开发后测试"} '
            'default button "按需测试" cancel button "取消")',
            f"接入 {name} 后，自动识别当前对话的 Android 工程。\n\n"
            "按需测试：在对话里提出测试要求。\n"
            f"开发后测试：通过 {name} 钩子提醒助手在功能改动后测试，请按客户端提示审核。\n\n"
            "测试时可安装 Debug APK、启动应用和操作界面。仅连接专用测试设备。"
            f"本次只修改用户级 {name} 配置。",
        )
        auto_test = choice == "开发后测试"
    result = install(auto_test, remove)
    typer.echo(result)
    if macos:
        _dialog('display dialog (item 1 of argv) with title "DroidTriage" buttons {"完成"}', result)
