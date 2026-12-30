<div align="center">

# DroidTriage

**源码级 Android 崩溃诊断与受控真机测试工具 —— 轻松接入 AI Agent（MCP），也可独立命令行开箱即用。**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![MCP Stdio](https://img.shields.io/badge/MCP-Stdio%20Server-10B981?style=flat-square)](https://modelcontextprotocol.io/)
[![CLI & TUI](https://img.shields.io/badge/Interface-CLI%20%26%20TUI-6366F1?style=flat-square)](#作为独立命令行使用)
[![Version 1.0.0](https://img.shields.io/badge/Version-1.0.0-0EA5E9?style=flat-square)](pyproject.toml)

[English](README.md) · [快速安装](#安装) · [接入 AI Agent（MCP）](#接入-ai-agentmcp) · [独立命令行 & TUI](#作为独立命令行使用) · [还原 R8 混淆](#还原-r8-混淆堆栈) · [Agent 工作流](skills/droidtriage/SKILL.md)

</div>

---

DroidTriage 将 Android 真机或模拟器的崩溃、ANR 堆栈直接关联到本地 Kotlin / Java 源码与 Git 改动；既可以在终端里通过交互式 TUI / 命令行实时排查问题、离线还原 R8 混淆，也可以作为本地 **stdio MCP 服务**，让编程助手在专用测试机上安全复现 Bug 并验证修复。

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

## 一目了然：选择你的使用方式

| 你想怎么用 DroidTriage？ | 直接跳转 |
| :--- | :--- |
| ⚡ **10 秒离线体验**（无需连接手机或安装 Android SDK） | [10 秒体验（无需真机）](#10-秒体验无需真机) |
| 🤖 **接入 AI Agent**（Codex、Claude Code、Cursor 等任意 MCP 客户端） | [接入 AI Agent（MCP）](#接入-ai-agentmcp) |
| 💻 **独立命令行 / TUI**（真机日志监控、交互式排查、R8 还原、快照与巡检） | [作为独立命令行使用](#作为独立命令行使用) |

---

## 安装

**前置环境：** Python `3.12+` 与 [`uv`](https://docs.astral.sh/uv/)。仅在连接真机/模拟器时需要 Android SDK Platform Tools（`adb` 在 `PATH` 中）。

### Windows 和 macOS 双击接入

从 [GitHub Releases](https://github.com/kairowan/DroidTriage/releases/latest) 下载启动包 ZIP，完整解压到长期保留的目录。在 Windows 上如还没有 uv，可先在终端执行 `winget install --id astral-sh.uv -e`，安装后重新打开终端。Claude Code 需要可用的 `claude` 命令。

| 客户端 | Windows 10 / 11 | macOS |
| --- | --- | --- |
| Codex | `Connect Codex.cmd` | `接入 Codex.command` |
| Claude Code | `Connect Claude Code.cmd` | `接入 Claude Code.command` |

双击对应文件，选择 **1 按需测试** 或 **2 开发后测试提醒**。首次运行会在解压目录准备 Python 环境，验证 MCP 后注册到当前用户。保留该目录，避免移动或删除。打开 Android 工程并新建对话，发送“请用 DroidTriage 检查当前工程和已连接的手机，先不要安装 APK”。全局模式可安装 Debug APK 和操作应用，请使用测试设备。钩子只在对话中提醒助手，是否执行请核对实际测试结果。

### 命令行安装

<table>
<tr>
<th>方式一 · 全局安装（推荐）</th>
<th>方式二 · 在仓库内直接运行</th>
</tr>
<tr>
<td>

安装一次即可在**任意 Android 工程**直接运行 `droidtriage`：

```sh
uv tool install .
droidtriage --version
```

</td>
<td>

不全局安装，直接在当前仓库目录下运行：

```sh
uv sync --locked
uv run droidtriage --version
```

</td>
</tr>
</table>

> [!TIP]
> 下文示例默认使用 `droidtriage ...`（方式一）。若采用方式二，在命令前加上 `uv run ` 即可（也可在任意目录用 `uvx --from /绝对路径/DroidTriage droidtriage ...` 临时运行）。接入 MCP 后请保留当前安装目录与 Python 环境。

---

## 10 秒体验（无需真机）

在仓库根目录直接运行内置崩溃示例：

```sh
# 1. 输出源码级崩溃诊断报告（追加 --json 查看结构化结果）
droidtriage replay tests/fixtures/crash.log -p sample.store.debug --src tests/fixtures/demo

# 2. 或在双栏交互式终端（TUI）中浏览
droidtriage tui -p sample.store.debug --replay tests/fixtures/crash.log --src tests/fixtures/demo
```

命令会自动穿透外层异常，直接定位到最内层 `NullPointerException` 对应的 `Cart.kt:5`。

---

## 接入 AI Agent（MCP）

DroidTriage 通过本地 **stdio MCP** 向编程助手提供调试证据与受控操作，分析由你的 Agent 完成，**无需额外配置模型或 API Key**。

### 两种接入模式对比

| 模式 | 适用场景 | 配置范围 | 能力与边界 |
| :--- | :--- | :--- | :--- |
| **全局工作区模式** (`install-codex` / `install-claude`) | **多个 Android 工程共用**，零项目入侵 | 用户级（一次配置） | 自动识别当前 Gradle 工程和 Debug APK；支持安装验证过的 Debug 包、操作界面、读取日志与故障 |
| **工程固定模式** (`init` / `setup` / `mcp`) | **按工程固定包名/设备**、**只读诊断**、**R8 映射**、**截图/巡检**或**离线回放** | 单个 Android 工程 | 按需开启精细权限（`--include-code` / `--allow-ui` / `--allow-app` / `--allow-screenshots` / `--allow-env`） |

---

### 1. Codex —— 一次全局接入，多工程共用（推荐）

在 DroidTriage 目录执行一条命令，即可写入用户级 `~/.codex/config.toml`（不改动任何 Android 仓库）：

```sh
droidtriage install-codex                # 按需测试（默认推荐）
droidtriage install-codex --auto-test    # 开发后测试（附加 UserPromptSubmit 钩子提醒）
droidtriage install-codex --remove       # 仅移除由本工具写入的全局配置
```

> [!NOTE]
> - **按需测试：** 用 Codex 打开任意 Android 工程根目录，在新对话中直接说：
>   > *“用 DroidTriage 调用 `project_status` 和 `list_devices` 确认工程和设备，再编译 Debug 包、安装到测试机验证刚开发的功能，并检查日志和异常。”*
> - **开发后测试（`--auto-test`）：** 需在 Codex CLI 的 `/hooks` 中审核并信任 `droidtriage.codex_hook`（参见 [Codex Hooks](https://learn.chatgpt.com/docs/hooks)）。钩子仅在 Gradle 工程对话提交时附加测试要求，本身不操作设备，也不监听 IDE 保存；问答/计划/文档改动会跳过，也可随时说明“这次不要上机”。
> - **全局模式安全护栏：** 仅连接一台已授权测试机；单次会话通过 `select_target` 锁定一个已识别包名；仅允许部署 `project_status` 列出的当前工程 Debug APK；部署成功后才允许操作 UI；默认关闭截图、环境修改、应用权限变更与源码片段返回。

---

### 2. Claude Code 或按工程接入（Codex / Claude / 双端）

用户级接入可运行 `droidtriage install-claude`。用 `--auto-test` 启用开发后测试提醒，用 `--remove` 注销。新建会话后输入 `/mcp` 检查状态。以下命令用于按工程配置。

#### 交互式向导（`init`，最省心）

在目标 Android 工程根目录运行，自动识别 `settings.gradle(.kts)` 与候选 `applicationId`，验证 MCP 握手后写入 `.codex/config.toml` 或 `.mcp.json`：

```sh
cd /绝对路径/你的Android工程

droidtriage init                     # 接入 Codex（.codex/config.toml）
droidtriage init --client claude     # 接入 Claude Code（.mcp.json）
droidtriage init --client both       # 同时接入 Codex 与 Claude Code
```

支持非交互参数：`--read-only`（只读诊断）、`--test-device`（真机测试）、`-p com.example.app.debug`、`--preview`（仅预览）。

#### 精细自定义权限（`setup`）

先预览配置，再加 `--write` 验证 stdio 握手并安全合并（不会影响已有其他 MCP 服务）：

```sh
# 1. 仅预览生成的配置
droidtriage setup both -p com.example.app.debug --project /绝对路径/Android工程

# 2. 验证握手并写入配置（按需叠加权限开关）
droidtriage setup both -p com.example.app.debug --project /绝对路径/Android工程 \
  --include-code --allow-ui --allow-app --write
```

- **Codex：** 写入工程内 `.codex/config.toml`。信任工程后新开会话，用 `codex mcp get droidtriage` 检查状态。（[文档](https://developers.openai.com/codex/mcp)）
- **Claude Code：** 写入工程内 `.mcp.json`。首次打开工程按提示批准服务器，用 `claude mcp get droidtriage` 检查状态。（[文档](https://code.claude.com/docs/en/mcp)）
- **多台设备：** 在 `setup` 时加 `-s 序列号` 锁定目标设备。
- **没接手机也能试 MCP（离线回放模式）：**
  ```sh
  droidtriage setup both -p sample.store.debug --project tests/fixtures/demo \
    --replay tests/fixtures/crash.log --write
  ```
  在客户端打开 `tests/fixtures/demo`，让助手调用 `get_incident_bundle`，预期直接定位到 `Cart.kt:5`。

---

### 3. 接入其他任意 MCP 客户端（Cursor、Windsurf、Cline 等）

任何支持标准 stdio MCP 的客户端都可以直接配置（若桌面端未继承终端 `PATH`，将 `droidtriage` 替换为 `which droidtriage` 输出的绝对路径）：

<table>
<tr>
<th>自动工作区模式</th>
<th>工程固定模式</th>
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
        "--project", "/绝对路径/Android工程",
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

建议同时将 [skills/droidtriage/SKILL.md](skills/droidtriage/SKILL.md) 提供给编程助手作为操作规范。

---

### MCP 权限开关与工具清单

工程固定模式默认仅开放 **8 个只读工具**，按需添加开关解锁更多能力：

| 权限开关 | 解锁的能力 |
| :--- | :--- |
| *(默认)* | 只读：`list_devices`、`get_logcat`、`get_incident_bundle`、`inspect_screen`、`wait_for_ui`、`inspect_perf`、`inspect_ble_gatt`、`manage_app_state(status)` |
| `--include-code` | 在 `get_incident_bundle` 中向客户端返回源码上下文和 Git diff |
| `--allow-ui` | `act_on_ui` —— 点击、短 ASCII 输入、上下滑动、返回（每次必须使用最新一次性 `snapshot_id`） |
| `--allow-app` | `deploy_and_launch`（经 SDK `aapt` 校验包名）及 `manage_app_state`（`stop` / `grant` / `revoke`） |
| `--allow-screenshots` | 允许 `inspect_screen(annotated=true)` 返回带编号标注的界面截图 |
| `--allow-env` | `set_device_env`（深色/大字/小屏切换与恢复）；配合 `--allow-screenshots` 解锁 `run_ui_audit` |

<details>
<summary><strong>展开查看全部 MCP 工具说明（共 14 个工具）</strong></summary>

| 工具 | 适用模式 / 所需权限 | 说明 |
| :--- | :--- | :--- |
| `project_status` | 工作区模式 | 识别当前 Gradle 工程、候选 `application_ids` 及已构建的 `debug_apks` |
| `select_target` | 工作区模式 | 锁定本会话唯一的目标 `application_id` |
| `list_devices` | 真机 | 查看 ADB 设备型号、首选通道（`usb` / `wifi`）、备用连接与授权状态 |
| `get_logcat` | 真机 & Logcat 离线 | 按 `level`、`tag`、`keyword` 查询最近 1～500 条目标进程日志 |
| `get_incident_bundle` | 全部模式 | 获取崩溃/ANR 证据（`index=0` 为最新，最多 `9`）；源码与 diff 需 `--include-code` |
| `inspect_screen` | 真机 | 返回带编号控件树和一次性 `snapshot_id`；`annotated=true` 需 `--allow-screenshots` |
| `wait_for_ui` | 真机 | 按文本或资源 ID 等待出现或消失，并返回最新界面快照 |
| `inspect_perf` | 真机 | 读取目标进程 PSS 内存与渲染帧统计（系统未提供字段返回 `null`） |
| `inspect_ble_gatt` | 真机 | 读取蓝牙适配器状态及系统可见的 GATT 注册数量 |
| `manage_app_state` | 真机 | 查看进程与权限（`status`）；`stop` / `grant` / `revoke` 需固定模式 + `--allow-app` |
| `deploy_and_launch` | `--allow-app` / 工作区 | 冷启动或安装工程内经校验的 APK，并开启新日志会话 |
| `act_on_ui` | `--allow-ui` / 工作区 | 基于最新 `snapshot_id` 执行单次受控 UI 操作 |
| `set_device_env` | `--allow-env` | 临时切换深色模式、大字号或小屏；完成后调用 `restore=true` 恢复 |
| `run_ui_audit` | `--allow-env --allow-screenshots` | 采集 8 种显示组合截图、自动恢复原设置并生成本地 HTML 报告 |

</details>

---

## 作为独立命令行使用

### 常用命令速查表

| 命令 | 用途 | 常用示例 |
| :--- | :--- | :--- |
| `doctor` | 检查 `adb`、已连接设备、USB/Wi-Fi 通道与 `retrace` | `droidtriage doctor` |
| `tui` | 双栏交互式终端（实时日志 + 异常源码面板） | `droidtriage tui -p com.example.app.debug --src . --history` |
| `watch` | 持续监控目标进程日志（适合管道/自动捕获崩溃） | `droidtriage watch -p com.example.app.debug --src . --once -o .droidtriage` |
| `replay` | 离线分析 Logcat、纯堆栈或已保存的 JSON 诊断包 | `droidtriage replay crash.log -p com.example.app.debug --src . --json` |
| `snapshot` | 一键导出故障包 + 当前控件树（可选带编号截图） | `droidtriage snapshot -p com.example.app.debug --src . --screenshot` |
| `perf` | 读取目标应用内存（PSS）与图形帧率统计 | `droidtriage perf -p com.example.app.debug` |
| `ble-status` | 读取蓝牙开关与系统 GATT 注册计数 | `droidtriage ble-status` |
| `ui-audit` | 自动采集 8 种显示配置截图并生成 HTML 报告 | `droidtriage ui-audit -p com.example.app.debug -s 序列号` |
| `reset-env` | 巡检中断后按恢复日志还原设备显示设置 | `droidtriage reset-env -s 序列号` |

> [!TIP]
> - `-p` 需填写手机上实际安装的 `applicationId`（保留 `.debug` 等后缀）。
> - 连接多台设备时请指定 `-s 序列号` 或设置环境变量 `ANDROID_SERIAL`。
> - `--src` 与 `--project` 等价，建议传入多模块 Android 工程根目录。

---

### 交互式终端（`tui`）

```sh
# 离线查看本地崩溃日志（无需 ADB）
droidtriage tui -p sample.store.debug --replay tests/fixtures/crash.log --src tests/fixtures/demo

# 实时跟踪已授权真机，并先加载近期历史日志
droidtriage tui -p com.example.app.debug --src /绝对路径/Android工程 --history
```

终端宽度 `>= 104` 列时并排显示日志与异常详情，窄终端按 `i` 切换。离线模式同样支持 `--format logcat|stack|bundle` 与 `--mapping`。

| 按键 | 操作说明 |
| :--- | :--- |
| `/` | 实时搜索（忽略大小写），支持 `tag:Cart empty` 组合筛选；`Enter` 保留筛选，`Esc` 清空并退出编辑 |
| `l` / `p` | 循环切换最低日志级别 / 暂停或恢复界面滚动（后台缓冲区继续采集） |
| `i` / `Tab` | 切换日志与异常面板 / 顺序移动键盘焦点 |
| `[` / `]` | 在最近 10 个事件间切换（选中历史事件时不会被新事件抢走焦点） |
| `1` `2` `3` `4` | 切换详情标签：**源码**、**堆栈**、**前置日志**、**Git Diff**；方向键或翻页键滚动 |
| `s` | 将当前选中的诊断结果导出为 JSON 文件，默认保存到 `.droidtriage/`（可用 `-o 目录` 指定） |
| `q` | 退出终端界面（非搜索输入状态下） |

---

### 真机调试与 USB / Wi-Fi 自动无缝切换

```sh
droidtriage doctor
droidtriage watch -p com.example.app.debug --src /绝对路径/Android工程 --level W
droidtriage snapshot -p com.example.app.debug --src /绝对路径/Android工程 --screenshot
droidtriage perf -p com.example.app.debug
droidtriage ble-status
```

- **拔线不断流：** 让同一部手机同时获得 USB 与无线 ADB 授权（`doctor` 或 `list_devices` 显示 `connections: usb,wifi`）。默认优先走 USB，拔线自动切 Wi-Fi，插回自动切回 USB。
- **严格身份校验：** 通过可读硬件序列号与开机标识确认设备，不扫描局域网、不猜测同型号设备；手机重启后开机标识变化，请开启新会话。
- **安全续读：** 断连后自动等待原设备上线并尝试按最后时间戳续读日志；但**绝不会**自动重发中断的安装、点击或输入操作。

---

### 还原 R8 混淆堆栈

在 `replay`、`tui`、`watch`、`snapshot` 或 `mcp` 后附加 `--mapping /路径/mapping.txt`（需本机 Java 与 Android SDK Command-line Tools 的 `retrace`，会自动从 `PATH`、`ANDROID_HOME` 或 `adb` 同级 SDK 查找，可用 `droidtriage doctor` 查看 `retrace_available`）：

```sh
# 仓库内置真实 R8 示例（将混淆方法 a.a.a 还原为 Cart.java:5）
droidtriage replay tests/fixtures/r8/obfuscated.txt \
  --format stack -p sample.store \
  --mapping tests/fixtures/r8/mapping.txt \
  --src tests/fixtures/r8
```

| `--format` | 适用输入 |
| :--- | :--- |
| `logcat` *(默认)* | `threadtime` 格式的 Logcat 日志 |
| `stack` | 单份纯 Java/Kotlin 堆栈 |
| `bundle` | `watch` / `snapshot` 导出的诊断包或 `replay --json` 数组（最多 10 个事件，上限 16 MiB），基于当前源码与新 mapping 重新分析 |

- JSON 输出同时保留原始脱敏堆栈（`incident.trace`）与还原堆栈（`retrace.trace`）。
- 若检测到 R8 map ID 冲突（`mismatch`）或存在多个候选（`ambiguous`），将安全停止自动源码归因；若工具失败，仍保留原始堆栈继续排查。

---

### 8 组合显示巡检与异常恢复

仅在专用测试设备上使用，运行前保持目标页面处于前台：

```sh
droidtriage ui-audit -p com.example.app.debug -s emulator-5554
```

自动遍历 **浅色/深色 × 1.0/1.3 倍字号 × 原始/小屏分辨率**，在 `.droidtriage/` 生成 8 张原图与本地 HTML 对照报告，结束后自动恢复原显示设置。

若中途断连或异常退出，重新连接同一设备执行恢复（恢复日志位于 `$XDG_STATE_HOME/droidtriage`，默认 `~/.local/state/droidtriage`）：

```sh
droidtriage reset-env -s emulator-5554
```

---

## 隐私、安全与适用范围

> [!WARNING]
> **仅在专用测试设备与测试账号上使用。** 前台窗口校验可降低误触其他应用的风险，但无法消除所有 UI 竞态，也无法识别目标应用内部的危险操作。

- **敏感信息：** 日志、控件文本、序列号、源码片段、Git diff 与截图（尤其是 `ui-audit` 原图）可能包含隐私信息；内置正则脱敏为尽力而为，分享前请人工复核，且 MCP 客户端可能将工具输出发送给外部模型服务。
- **缓存与归因边界：** 内存中保留最近 500 条折叠日志、10 个事件，每个事件最多 80 条前置日志与 256 行堆栈。源码定位基于包名、文件名和行号，请人工核对本地工作区代码与真机安装版本是否一致。
- **刻意不提供的能力：** 本工具不包含云端模型调用、任意 Shell 执行、清空应用数据或自动执行工程 Gradle 脚本的接口。

---

## 本地开发与验证

```sh
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv build
```
