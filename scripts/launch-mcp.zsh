#!/bin/zsh
set -eu
cd -- "${0:A:h:h}"
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:${ANDROID_HOME:-$HOME/Library/Android/sdk}/platform-tools"
if [[ ! -x .venv/bin/python3 ]]; then
  uv sync --locked --no-dev
fi
if ! output=$(.venv/bin/python3 -I -m droidtriage "$1" --macos 2>&1); then
  print -r -- "$output" >&2
  /usr/bin/osascript - "$output" <<'APPLESCRIPT'
on run argv
  display alert "接入未完成" message (item 1 of argv)
end run
APPLESCRIPT
  exit 1
fi
print -r -- "$output"
