#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ "$(uname -s)" != "Darwin" ]; then
  printf 'Build the native launcher on macOS. The Python companion runs directly on other platforms.\n' >&2
  exit 1
fi
/usr/bin/osacompile -o 'AI OS.app' Launcher.applescript
# macOS can add Finder metadata that conflicts with the compiled app's signature.
if /usr/bin/xattr -p com.apple.FinderInfo 'AI OS.app' >/dev/null 2>&1; then
  /usr/bin/xattr -d com.apple.FinderInfo 'AI OS.app'
fi
/usr/bin/codesign --force --sign - "AI OS.app"
/usr/bin/codesign --verify --strict 'AI OS.app'
printf 'Launcher ready. Keep %s/AI OS.app in this folder.\n' "$PWD"
