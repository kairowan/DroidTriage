@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0.." || exit /b 1
set "PATH=%PATH%;%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Android\Sdk\platform-tools"
if defined ANDROID_HOME set "PATH=%PATH%;%ANDROID_HOME%\platform-tools"
if defined ANDROID_SDK_ROOT set "PATH=%PATH%;%ANDROID_SDK_ROOT%\platform-tools"
set "PYTHONUTF8=1"
set "mode="
echo DroidTriage - %~1
echo [1] Test on request
echo [2] Remind the assistant to test after Android changes
echo [Q] Cancel
echo Testing may install a Debug APK and interact with the selected device.
choice /C 12Q /N /M "Choose a mode: "
if errorlevel 255 goto failed
if errorlevel 3 goto cancelled
if not errorlevel 1 goto cancelled
if errorlevel 2 set "mode=--auto-test"
where uv.exe >nul 2>&1
if errorlevel 1 (
  echo Install uv first, then reopen this launcher:
  echo winget install --id astral-sh.uv -e
  goto failed
)
set "UV_PROJECT_ENVIRONMENT=%CD%\.venv"
uv.exe sync --locked --no-dev --inexact
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -I -X utf8 -m droidtriage %1 %mode%
if errorlevel 1 goto failed
echo Start a new chat in your Android project.
pause
:cancelled
popd
exit /b 0
:failed
echo Setup failed. See the message above.
pause
popd
exit /b 1
