#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ "$(uname -s)" != "Darwin" ]; then
  printf 'Build the native launcher on macOS. The Python companion runs directly on other platforms.\n' >&2
  exit 1
fi

# File Provider volumes may restore FinderInfo on .app directories immediately
# after it is removed. Sign and strictly verify the generated app off-volume.
stage="$(mktemp -d "${TMPDIR:-/tmp}/aios-app.XXXXXXXX")"
trap 'rm -rf "$stage"' EXIT
bundle="$stage/AI OS.app"
/usr/bin/osacompile -o "$bundle" Launcher.applescript
if /usr/bin/xattr -p com.apple.FinderInfo "$bundle" >/dev/null 2>&1; then
  /usr/bin/xattr -d com.apple.FinderInfo "$bundle"
fi
/usr/bin/codesign --force --sign - "$bundle"
/usr/bin/codesign --verify --strict "$bundle"
# Preserve the signed files without importing any staging metadata. Check the
# installed signature and compare every file with the strictly verified source.
# Adding a file-open handler changes osacompile's output from applet to droplet.
# ditto merges directories, so discard just the three superseded build files.
if [ -f "$bundle/Contents/MacOS/droplet" ] && [ -f 'AI OS.app/Contents/MacOS/applet' ]; then
  rm -f 'AI OS.app/Contents/MacOS/applet' 'AI OS.app/Contents/Resources/applet.rsrc' \
    'AI OS.app/Contents/Resources/applet.icns'
fi
/usr/bin/ditto --norsrc "$bundle" 'AI OS.app'
/usr/bin/codesign --verify 'AI OS.app'
/usr/bin/diff -qr "$bundle" 'AI OS.app'
printf 'Launcher ready. Keep %s/AI OS.app in this folder.\n' "$PWD"
