"""Discover Android app IDs locally without running the project's Gradle scripts."""

import json
import re
import subprocess
from pathlib import Path

import typer

from .adb import DeviceError, devices, validate_package
from .integration import Client, configure, launch_config
from .replay import InputFormat

_SETTINGS = ("settings.gradle.kts", "settings.gradle")
_BUILDS = ("build.gradle.kts", "build.gradle")
_SKIP = {"build", "buildSrc", "build-logic", "node_modules", "src", "gradle", "out"}
_TEST = ["--allow-ui", "--allow-app"]


def project_root(start: Path) -> Path:
    start = start.resolve()
    for root in (start, *start.parents):
        if any((root / name).is_file() for name in _SETTINGS):
            return root
        if (root / ".git").exists():
            break
    raise ValueError("请选择 Android 工程目录，里面应有 settings.gradle 或 settings.gradle.kts。")


def _debug_ids(module: Path, project: Path, builds: list[dict]) -> set[str]:
    ids = set()
    outputs = module / "build/outputs/apk"
    for path in outputs.glob("**/debug/output-metadata.json"):
        if path.resolve() != path or not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            variant, app_id = data.get("variantName"), data.get("applicationId")
            if (
                isinstance(variant, str)
                and (variant == "debug" or variant.endswith("Debug"))
                and isinstance(app_id, str)
                and "androidTest" not in path.relative_to(outputs).parts
            ):
                ids.add(validate_package(app_id))
                elements = data.get("elements")
                if not isinstance(elements, list):
                    continue
                for item in elements:
                    name = item.get("outputFile") if isinstance(item, dict) else None
                    if (
                        not isinstance(name, str)
                        or Path(name).name != name
                        or not name.endswith(".apk")
                    ):
                        continue
                    apk = path.parent / name
                    if apk.is_file() and not apk.is_symlink():
                        builds.append(
                            {
                                "application_id": app_id,
                                "variant": variant,
                                "apk_path": apk.relative_to(project).as_posix(),
                            }
                        )
        except (OSError, ValueError):
            continue
    return ids


def check_debug_apk(project: Path, package: str, apk: str) -> None:
    """Accept only an actual Debug output from a discovered module in this project."""
    path = (project / apk).resolve(strict=True)
    if not path.is_relative_to(project):
        raise ValueError("Expected an APK in the project")
    _, builds = discover_apps(project)
    if not any(
        build["application_id"] == package and project / build["apk_path"] == path
        for build in builds
    ):
        raise ValueError("Expected a Debug APK listed by project_status for this application")


def _literal_ids(script: Path) -> set[str]:
    # ponytail: Don't evaluate Gradle. Computed IDs and suffixes need a Debug build or manual ID.
    source = script.read_text(encoding="utf-8", errors="replace")
    source = re.sub(r"/\*.*?\*/|//[^\n]*", "", source, flags=re.DOTALL)
    if re.search(r"\bapplicationIdSuffix\b", source):
        return set()
    literals = re.findall(
        r"""(?m)^\s*applicationId\s*(?:=\s*|\(\s*|\s+)["']([\w.]+)["']\s*\)?\s*(?=[;}\n]|\Z)""",
        source,
    )
    ids = set()
    for value in literals:
        try:
            ids.add(validate_package(value))
        except ValueError:
            continue
    return ids


def application_ids(project: Path) -> list[str]:
    return discover_apps(project)[0]


def discover_apps(project: Path) -> tuple[list[str], list[dict]]:
    project = project.resolve()
    builds: list[dict] = []
    ids: set[str] = set()
    for directory, folders, files in project.walk():
        if directory != project and any(name in files for name in _SETTINGS):
            folders.clear()
            continue
        folders[:] = [d for d in folders if d not in _SKIP and not d.startswith(".")]
        for name in _BUILDS:
            script = directory / name
            if name in files and not script.is_symlink() and script.is_file():
                ids.update(_debug_ids(directory, project, builds) or _literal_ids(script))
                break
    return sorted(ids), sorted(builds, key=lambda build: build["apk_path"])


def _dialog(body: str, *values: str) -> str:
    # Only fixed AppleScript goes into the program. Paths and IDs are data, never code.
    result = subprocess.run(
        ["/usr/bin/osascript", "-", *values],
        input=f"on run argv\n{body}\nend run",
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        if "(-128)" in result.stderr:
            raise typer.Exit(0)
        raise ValueError(result.stderr.strip())
    return result.stdout.removesuffix("\n")


def _package(ids: list[str], macos: bool) -> str:
    if len(ids) == 1:
        return ids[0]
    if not ids:
        hint = "没有识别到包名。可先在 Android Studio 构建 Debug 版再重试，或输入实际 applicationId"
        return validate_package(
            _dialog(
                'return text returned of (display dialog (item 1 of argv) default answer "")', hint
            )
            if macos
            else typer.prompt(hint)
        )
    if macos:
        chosen = _dialog(
            'set picked to choose from list argv with prompt "请选择要测试的应用包名"\n'
            "if picked is false then error number -128\nreturn item 1 of picked",
            *ids,
        )
        if chosen not in ids:
            raise ValueError("无效的包名选择")
        return chosen
    for i, app_id in enumerate(ids, 1):
        typer.echo(f"{i}. {app_id}")
    index = typer.prompt("请选择要测试的应用编号", type=int)
    if not 1 <= index <= len(ids):
        raise ValueError("应用编号不在列表中")
    return ids[index - 1]


def initialize(
    start: Path | None,
    client: Client,
    package: str | None,
    test_device: bool | None,
    macos: bool,
    preview: bool,
) -> None:
    if start is None and macos:
        start = Path(
            _dialog('return POSIX path of (choose folder with prompt "选择 Android 工程目录")')
        )
    project = project_root(start or Path.cwd())
    package = validate_package(package) if package else _package(application_ids(project), macos)
    try:
        online = [d for d in devices() if d["state"] == "device"]
        if len(online) == 1:
            device = "已连接 " + (online[0]["model"] or "Android 设备")
        elif online:
            device = "检测到多台设备。使用前请只保留一台已授权的测试设备。"
        else:
            device = "暂未连接已授权的手机，可以先配置，稍后再连接。"
    except DeviceError:
        device = "无法运行 ADB，请检查 Android SDK 的 platform-tools 和 PATH。"
    summary = f"工程  {project}\n应用  {package}\n{device}"
    if test_device is None and not preview:
        question = (
            f"{summary}\n\n只读诊断可查看日志、异常和界面。\n"
            "真机测试还允许安装应用、强停、调整应用权限和操作界面。\n"
            "仅写入工程配置，本次不会操作手机。"
        )
        if macos:
            test_device = (
                _dialog(
                    "return button returned of (display dialog (item 1 of argv) with title "
                    '"DroidTriage" buttons {"取消", "只读诊断", "真机测试"} '
                    'default button "只读诊断" cancel button "取消")',
                    question,
                )
                == "真机测试"
            )
        else:
            typer.echo(question)
            test_device = typer.confirm("启用真机测试？选择否将接入只读诊断", default=False)
    else:
        typer.echo(summary)
    config = launch_config(
        project, package, None, None, InputFormat.logcat, None, _TEST if test_device else []
    )
    previous = launch_config(
        project, package, None, None, InputFormat.logcat, None, [] if test_device else _TEST
    )
    result = configure(client, project, config, write=not preview, previous=previous)
    typer.echo(result)
    if preview:
        return
    name = {
        Client.codex: "Codex",
        Client.claude: "Claude Code",
        Client.both: "Codex 和 Claude Code",
    }
    mode = "真机测试" if test_device else "只读诊断"
    message = (
        f"{name[client]} 工程配置已验证并保存 · {mode}\n{project}\n{package}\n\n"
        "打开并信任此工程，按提示批准服务。新建对话后发送：\n"
        "请用 DroidTriage 的 list_devices 检查手机连接。"
    )
    if macos:
        _dialog(
            'set answer to display dialog (item 1 of argv) with title "DroidTriage" '
            'buttons {"完成", "复制验证指令"} default button "完成"\n'
            'if button returned of answer is "复制验证指令" then set the clipboard to item 2 of argv',
            message,
            message.splitlines()[-1],
        )
    else:
        typer.echo(message)
