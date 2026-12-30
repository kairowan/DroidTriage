<div align="center">

# DroidTriage

**Source-aware Android crash triage & guarded device testing — for both AI Agents (MCP) and your terminal.**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![MCP Stdio](https://img.shields.io/badge/MCP-Stdio%20Server-10B981?style=flat-square)](https://modelcontextprotocol.io/)
[![CLI & TUI](https://img.shields.io/badge/Interface-CLI%20%26%20TUI-6366F1?style=flat-square)](#use-as-a-standalone-cli)
[![Version 1.0.0](https://img.shields.io/badge/Version-1.0.0-0EA5E9?style=flat-square)](pyproject.toml)

[简体中文](README_CN.md) · [Quick Install](#installation) · [Use with AI Agents (MCP)](#use-with-ai-agents-mcp) · [Standalone CLI & TUI](#use-as-a-standalone-cli) · [R8 Retrace](#restore-r8-obfuscated-stacks) · [Agent Skill](skills/droidtriage/SKILL.md)

</div>

---

DroidTriage maps Android crashes and ANRs directly to the exact Kotlin/Java lines and Git diffs in your working tree — with live USB/Wi-Fi log tracking, offline R8 deobfuscation, an interactive TUI, and a local stdio **MCP server** so coding agents can reproduce bugs and verify fixes safely on a test device.

```text
╭───────────────────────────── JAVA · DroidTriage ─────────────────────────────╮
│ 03-10 10:12:03.029  sample.store.debug  PID 1730                             │
│ FATAL EXCEPTION: main                                                        │
│ java.lang.RuntimeException: Checkout failed                                  │
│ Caused by: java.lang.NullPointerException                                    │
│   at sample.checkout.Cart.total(Cart.kt:5)                                   │
│                                                                              │
│ Cause · java.lang.NullPointerException                                       │
│                                                                              │
│ Cart.kt:5 · local build unverified                                           │
│      3 | class Cart {                                                        │
│      4 |     fun total(items: List<Int>?): Int {                             │
│ >    5 |         return items!!.sum()                                        │
│      6 |     }                                                               │
╰──────────────────────────────────────────────────────────────────────────────╯
```

---

## Pick Your Workflow at a Glance

| How do you want to use DroidTriage? | Start here |
| :--- | :--- |
| ⚡ **Try it in 10 seconds** (no Android phone or SDK required) | [Try Without a Device](#try-it-in-10-seconds-no-device-needed) |
| 🤖 **Connect to an AI Agent** (Codex, Claude Code, Cursor, or any MCP client) | [Use with AI Agents (MCP)](#use-with-ai-agents-mcp) |
| 💻 **Use directly in your terminal** (live logs, interactive TUI, R8, snapshots) | [Use as a Standalone CLI](#use-as-a-standalone-cli) |

---

## Installation

**Requirements:** Python `3.12+` and [`uv`](https://docs.astral.sh/uv/). For live device features, also install Android SDK Platform Tools (`adb` on `PATH`).

### Windows and macOS launchers

Download the launcher ZIP from [GitHub Releases](https://github.com/kairowan/DroidTriage/releases/latest) and extract the entire folder to a permanent location. On Windows, install uv with `winget install --id astral-sh.uv -e` if needed. Claude Code requires the `claude` CLI.

| Client | Windows 10 / 11 | macOS |
| --- | --- | --- |
| Codex | `Connect Codex.cmd` | `接入 Codex.command` |
| Claude Code | `Connect Claude Code.cmd` | `接入 Claude Code.command` |

Double-click a launcher and choose **1** for on-demand testing or **2** for a post-change test reminder. The installer prepares a local Python environment and verifies MCP before registering the server for your user. Keep the extracted folder in place. In a new Android project chat, ask DroidTriage to check the workspace and connected devices without deploying. Use a dedicated device because testing can install Debug APKs and operate the UI. Check the results yourself as workflow reminders do not guarantee execution.

### CLI installation

<table>
<tr>
<th>Option A · Global CLI (Recommended)</th>
<th>Option B · Run from Repo</th>
</tr>
<tr>
<td>

Install once so `droidtriage` works from **any** Android project:

```sh
uv tool install .
droidtriage --version
```

</td>
<td>

Run inside this checkout without global installation:

```sh
uv sync --locked
uv run droidtriage --version
```

</td>
</tr>
</table>

> [!TIP]
> All commands below use `droidtriage ...` (Option A). If you use Option B, prefix commands with `uv run ` (or invoke from anywhere via `uvx --from /abs/path/to/DroidTriage droidtriage ...`). Keep this checkout/environment in place when registered with an MCP client.

---

## Try It in 10 Seconds (No Device Needed)

Run the bundled crash sample right from this repository:

```sh
# 1. Print a source-matched crash report (append --json for structured output)
droidtriage replay tests/fixtures/crash.log -p sample.store.debug --src tests/fixtures/demo

# 2. Or explore it in the interactive split-pane TUI
droidtriage tui -p sample.store.debug --replay tests/fixtures/crash.log --src tests/fixtures/demo
```

It pinpoints the deepest `NullPointerException` straight to `Cart.kt:5`.

---

## Use with AI Agents (MCP)

DroidTriage exposes local **stdio MCP** tools. Your coding agent handles the reasoning — **no extra API key or external model service is needed**.

### Choose an Integration Mode

| Mode | Best For | Config Scope | What the Agent Can Do |
| :--- | :--- | :--- | :--- |
| **Global Workspace** (`install-codex` / `install-claude`) | Using across **multiple Android repos** with zero per-repo setup | User-level | Auto-detects the current Gradle project & Debug APKs, deploys verified Debug APKs, inspects/acts on UI, reads logs & incidents |
| **Project-Pinned** (`init` / `setup` / `mcp`) | **Fixed app/device**, **read-only** diagnosis, **R8 mapping**, **screenshots**, **UI audit**, or **offline replay** | Per Android project | Fine-grained opt-in capabilities (`--include-code`, `--allow-ui`, `--allow-app`, `--allow-screenshots`, `--allow-env`) |

---

### 1. Codex — One-Time Global Setup (Recommended)

Register once from the DroidTriage directory. Android repositories stay completely untouched:

```sh
droidtriage install-codex                # On-demand testing (default)
droidtriage install-codex --auto-test    # Add optional UserPromptSubmit test reminder hook
droidtriage install-codex --remove       # Unregister global config cleanly
```

> [!NOTE]
> - **On-demand:** Open any Android project in a new Codex session and prompt:
>   > *"Use DroidTriage to check `project_status` and `list_devices`, build the Debug variant, deploy it to my connected test phone, verify the change, and check logs and incidents."*
> - **Auto-test (`--auto-test`):** Review and trust the generated `UserPromptSubmit` hook via `/hooks` in Codex CLI ([Codex hooks docs](https://learn.chatgpt.com/docs/hooks)). It adds workflow guidance in Gradle chats (never runs device actions itself or watches external IDE edits). Always inspect the reported device evidence.
> - **Guardrails in Global Mode:** Requires one authorized test phone, locks to one discovered `applicationId` per chat via `select_target`, only deploys Debug APKs listed by `project_status`, requires successful deployment before UI actions, and disables screenshots, display changes, source excerpts, and permission edits.

---

### 2. Claude Code & Per-Project Setup (Codex / Claude / Both)

Run `droidtriage install-claude` for user-level setup. Add `--auto-test` to enable reminders or `--remove` to unregister. Check `/mcp` in a new session. The commands below configure a single project.

#### Quick Interactive Wizard (`init`)

Run inside your Android project root — DroidTriage auto-detects `settings.gradle(.kts)` and candidate `applicationId`s, verifies the MCP handshake, and writes `.codex/config.toml` and/or `.mcp.json`:

```sh
cd /path/to/your-android-project

droidtriage init                     # Codex (.codex/config.toml)
droidtriage init --client claude     # Claude Code (.mcp.json)
droidtriage init --client both       # Both Codex and Claude Code
```

Useful non-interactive flags: `--read-only`, `--test-device`, `-p com.example.app.debug`, `--preview`.

#### Full Control (`setup`)

Preview first, then append `--write` to verify the stdio handshake and merge into project config without touching unrelated servers:

```sh
# Preview generated config
droidtriage setup both -p com.example.app.debug --project /path/to/android-project

# Verify MCP handshake and write config (add capability flags as needed)
droidtriage setup both -p com.example.app.debug --project /path/to/android-project \
  --include-code --allow-ui --allow-app --write
```

- **Codex:** Writes `.codex/config.toml`. Trust the project, start a new chat, and verify with `codex mcp get droidtriage`. ([Docs](https://developers.openai.com/codex/mcp))
- **Claude Code:** Writes `.mcp.json`. Approve the server when prompted and verify with `claude mcp get droidtriage`. ([Docs](https://code.claude.com/docs/en/mcp))
- **Multiple devices:** Pass `-s SERIAL` during `setup`.
- **Offline MCP demo (no phone needed):**
  ```sh
  droidtriage setup both -p sample.store.debug --project tests/fixtures/demo \
    --replay tests/fixtures/crash.log --write
  ```
  Then open `tests/fixtures/demo` in your agent and ask it to call `get_incident_bundle` (expects `Cart.kt:5`).

---

### 3. Any Other MCP Client (Cursor, Windsurf, Cline, etc.)

Point any stdio-compatible MCP client directly at `droidtriage` (use the absolute path from `which droidtriage` if your desktop client does not inherit your shell `PATH`):

<table>
<tr>
<th>Auto-Workspace Mode</th>
<th>Project-Pinned Mode</th>
</tr>
<tr>
<td>

```json
{
  "mcpServers": {
    "droidtriage": {
      "command": "droidtriage",
      "args": ["workspace-mcp"]
    }
  }
}
```

</td>
<td>

```json
{
  "mcpServers": {
    "droidtriage": {
      "command": "droidtriage",
      "args": [
        "mcp",
        "-p", "com.example.app.debug",
        "--project", "/abs/path/to/android-project",
        "--include-code",
        "--allow-ui",
        "--allow-app"
      ]
    }
  }
}
```

</td>
</tr>
</table>

For best agent reliability, include [skills/droidtriage/SKILL.md](skills/droidtriage/SKILL.md) as an agent skill/instruction.

---

### MCP Capabilities & Tool Reference

By default, project-pinned MCP exposes **8 read-only tools**. Add only the opt-in flags your workflow needs:

| Opt-In Flag | What It Unlocks |
| :--- | :--- |
| *(default)* | Read-only: `list_devices`, `get_logcat`, `get_incident_bundle`, `inspect_screen`, `wait_for_ui`, `inspect_perf`, `inspect_ble_gatt`, `manage_app_state(status)` |
| `--include-code` | Include local source snippets and Git diffs in `get_incident_bundle` |
| `--allow-ui` | `act_on_ui` — tap, short ASCII input, swipe up/down, or back (requires a fresh single-use `snapshot_id`) |
| `--allow-app` | `deploy_and_launch` (APK verified via SDK `aapt`) + `manage_app_state` (`stop`, `grant`, `revoke`) |
| `--allow-screenshots` | `annotated=true` numbered PNG screenshots in `inspect_screen` |
| `--allow-env` | `set_device_env` (dark mode, large font, small screen, restore); combined with `--allow-screenshots`, unlocks `run_ui_audit` |

<details>
<summary><strong>View full MCP tool list (14 tools across modes)</strong></summary>

| Tool | Mode / Requirement | Description |
| :--- | :--- | :--- |
| `project_status` | Workspace mode | Discover Gradle project root, candidate `application_ids`, and built `debug_apks` |
| `select_target` | Workspace mode | Lock the session to one discovered `application_id` |
| `list_devices` | Live | List ADB devices with preferred transport (`usb` / `wifi`), alternates, and auth state |
| `get_logcat` | Live & Logcat replay | Fetch recent 1–500 target logs filtered by `level`, `tag`, and `keyword` |
| `get_incident_bundle` | All modes | Inspect crash/ANR evidence (`index=0` newest up to `9`); code/diff requires `--include-code` |
| `inspect_screen` | Live | Return numbered UI elements and single-use `snapshot_id`; `annotated=true` needs `--allow-screenshots` |
| `wait_for_ui` | Live | Wait for text or resource ID to appear or disappear and return a fresh snapshot |
| `inspect_perf` | Live | Read target PSS memory and graphics frame counters (`null` when unavailable) |
| `inspect_ble_gatt` | Live | Read Bluetooth adapter state and system-visible GATT registration counts |
| `manage_app_state` | Live | Inspect process/permissions (`status`); `stop` / `grant` / `revoke` require `--allow-app` (pinned mode) |
| `deploy_and_launch` | `--allow-app` / Workspace | Cold-launch or install a verified APK under the project and start a fresh log session |
| `act_on_ui` | `--allow-ui` / Workspace | Execute one guarded UI action using a fresh `snapshot_id` |
| `set_device_env` | `--allow-env` | Toggle dark theme, font scale, or display size; call `restore=true` when done |
| `run_ui_audit` | `--allow-env --allow-screenshots` | Capture 8 display variants, restore settings, and generate a local HTML report |

</details>

---

## Use as a Standalone CLI

### Command Cheat Sheet

| Command | Purpose | Quick Example |
| :--- | :--- | :--- |
| `doctor` | Verify `adb`, devices, transports & `retrace` | `droidtriage doctor` |
| `tui` | Interactive split-pane log & crash explorer | `droidtriage tui -p com.example.app.debug --src . --history` |
| `watch` | Stream live logs in terminal / pipes & catch crashes | `droidtriage watch -p com.example.app.debug --src . --once -o .droidtriage` |
| `replay` | Analyze saved Logcat, stack trace, or JSON bundle | `droidtriage replay crash.log -p com.example.app.debug --src . --json` |
| `snapshot` | Dump incident bundle + UI tree (+ optional PNG) | `droidtriage snapshot -p com.example.app.debug --src . --screenshot` |
| `perf` | Inspect target memory (PSS) and frame stats | `droidtriage perf -p com.example.app.debug` |
| `ble-status` | Inspect Bluetooth state & GATT registrations | `droidtriage ble-status` |
| `ui-audit` | Capture 8 display-config screenshots + HTML report | `droidtriage ui-audit -p com.example.app.debug -s SERIAL` |
| `reset-env` | Restore journaled display settings after interruption | `droidtriage reset-env -s SERIAL` |

> [!TIP]
> - Always use the **installed** `applicationId` (including any `.debug` suffix).
> - With multiple connected devices, pass `-s SERIAL` or set `ANDROID_SERIAL`.
> - `--src` and `--project` are interchangeable; pass your multi-module Android root.

---

### Interactive Terminal (`tui`)

```sh
# Offline file (no ADB required)
droidtriage tui -p sample.store.debug --replay tests/fixtures/crash.log --src tests/fixtures/demo

# Live device with recent log history
droidtriage tui -p com.example.app.debug --src /path/to/android-project --history
```

Terminals `>= 104` columns wide render logs and incident details side by side (press `i` to toggle on narrower screens). Offline mode supports `--format logcat|stack|bundle` and `--mapping`.

| Key | Action |
| :--- | :--- |
| `/` | Live search (case-insensitive). Supports exact tag syntax like `tag:Cart empty`. `Enter` keeps filter; `Esc` clears while editing. |
| `l` / `p` | Cycle minimum log priority / pause or resume display (capture continues in background buffer). |
| `i` / `Tab` | Switch between logs and incident panes / cycle keyboard focus. |
| `[` / `]` | Browse the 10 most recent incidents (pinned selection won't jump on new events). |
| `1` `2` `3` `4` | Switch detail tabs: **Source**, **Stack**, **Preceding Logs**, **Git Diff**. Scroll with arrow/page keys. |
| `s` | Export the selected incident bundle to `.droidtriage/` (or `-o DIR`). |
| `q` | Quit (outside the search box). |

---

### Live Device Debugging & USB ↔ Wi-Fi Continuity

```sh
droidtriage doctor
droidtriage watch -p com.example.app.debug --src /path/to/android-project --level W
droidtriage snapshot -p com.example.app.debug --src /path/to/android-project --screenshot
droidtriage perf -p com.example.app.debug
droidtriage ble-status
```

- **Seamless USB ↔ Wi-Fi failover:** Authorize the same phone over both USB and wireless ADB (`doctor` / `list_devices` shows `connections: usb,wifi`). USB is preferred when plugged in; unplugging switches to Wi-Fi, and replugging switches back.
- **Strict device identity:** Verified via hardware serial and boot ID. DroidTriage never scans your LAN or guesses among similar phones. Start a new session after a reboot.
- **Safe reconnection:** Live log streaming waits for the same device and resumes from the last timestamp when possible. Interrupted installs or UI actions are **never** auto-replayed.

---

### Restore R8 Obfuscated Stacks

Pass `--mapping /path/to/mapping.txt` to `replay`, `tui`, `watch`, `snapshot`, or `mcp` (uses local Android SDK `retrace`, which requires Java; detected via `PATH`, `ANDROID_HOME`, or SDK next to `adb`).

```sh
# Built-in R8 example (restores a.a.a -> Cart.java:5)
droidtriage replay tests/fixtures/r8/obfuscated.txt \
  --format stack -p sample.store \
  --mapping tests/fixtures/r8/mapping.txt \
  --src tests/fixtures/r8
```

| `--format` | Input Type |
| :--- | :--- |
| `logcat` *(default)* | `threadtime` Logcat logs |
| `stack` | Plain Java/Kotlin stack trace |
| `bundle` | Saved `watch` / `snapshot` JSON bundle or `replay --json` array (up to 10 incidents, max 16 MiB) — recomputes Retrace & source matches against current code |

- JSON output keeps the original redacted trace in `incident.trace` and the restored trace in `retrace.trace`.
- Automatic source attribution pauses safely on a mapping ID `mismatch` or `ambiguous` candidates; if Retrace fails, the original stack remains intact.

---

### 8-Variant UI Display Audit & Recovery

Run only on a dedicated test device with your target screen in the foreground:

```sh
droidtriage ui-audit -p com.example.app.debug -s emulator-5554
```

Temporarily cycles **Light/Dark × 1.0×/1.3× Font × Original/Small Screen**, saves 8 PNGs + a static HTML report under `.droidtriage/`, and restores original display settings automatically.

If the device disconnects mid-audit, reconnect the same device and recover from the journal (`$XDG_STATE_HOME/droidtriage`, default `~/.local/state/droidtriage`):

```sh
droidtriage reset-env -s emulator-5554
```

---

## Privacy, Safety & Limits

> [!WARNING]
> **Use dedicated test devices and test accounts.** Window/foreground checks reduce accidental cross-app actions, but cannot eliminate UI races or identify destructive buttons inside your own app.

- **Sensitive data:** Logs, UI text, serials, source snippets, diffs, and screenshots (especially raw `ui-audit` images) may contain private data. Pattern redaction is best-effort. Review reports before sharing, and note that MCP clients may send tool outputs to their model provider.
- **Buffers & attribution:** In-memory buffers retain the last 500 collapsed log entries, 10 incidents, 80 preceding logs, and 256 stack lines per incident. Source attribution uses package, filename, and line number — always verify your local tree matches the installed build.
- **Scope:** DroidTriage intentionally does **not** include built-in cloud LLM calls, arbitrary shell execution, app-data clearing, or automatic execution of untrusted project Gradle scripts.

---

## Development

```sh
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv build
```
