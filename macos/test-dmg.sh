#!/bin/bash
# Exercise a Finder-style copy from a private read-only mount. --verify-only skips the UI.
set -euo pipefail
cd "$(dirname "$0")/.."
case "$#:${1:-}" in
    0:|1:--container|1:--verify-only) ;;
    *) echo "Usage: macos/test-dmg.sh [--verify-only | --container]" >&2; exit 2 ;;
esac
image="${AIOS_DIST_DIR:-dist}/AI-OS.dmg"
[[ -f "$image" && ! -L "$image" ]] || { echo "Missing disk image at $image. Build it first." >&2; exit 1; }
work=$(mktemp -d "${TMPDIR:-/tmp}/aios-install.XXXXXXXX")
work=$(cd "$work" && pwd -P)
mount="$work/image"
cleanup() {
    # A signal can interrupt attach after it mounted but before the command returned.
    # mount(8) may use /private/var even when TMPDIR starts with /var.
    if [[ -d "$mount" && $(stat -f %d "$mount") != "$(stat -f %d "$work")" ]]; then
        hdiutil detach -quiet "$mount" || { echo "Could not eject $mount. Retained $work." >&2; exit 1; }
    fi
    rm -rf "$work"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
hdiutil verify -quiet "$image"
mkdir "$mount"
hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$mount" "$image"
[[ -L "$mount/Applications" && $(readlink "$mount/Applications") = /Applications &&
   -d "$mount/AI OS.app" && ! -L "$mount/AI OS.app" ]] || {
    echo "The installer must contain AI OS.app and an Applications shortcut." >&2; exit 1;
}
app="$work/AI OS.app"
ditto --norsrc "$mount/AI OS.app" "$app"
hdiutil detach -quiet "$mount"
codesign --verify --deep --strict "$app"
res="$app/Contents/Resources"
plist="$app/Contents/Info.plist"
for key in CFBundleIdentifier CFBundleExecutable CFBundleVersion CFBundleShortVersionString CFBundleIconFile; do
    expected=$(plutil -extract "$key" raw macos/Info.plist)
    [[ $(plutil -extract "$key" raw "$plist") == "$expected" ]] || {
        echo "Unexpected $key. Rebuild the installer for this checkout." >&2; exit 1;
    }
done
[[ -s "$res/AIOS.icns" && -x "$res/Runtime/bin/python3" && -s "$res/OpenSSL-LICENSE.txt" ]] ||
    { echo "Installer lacks the bundled interpreter, icon or OpenSSL license." >&2; exit 1; }
lipo "$app/Contents/MacOS/AIOS" -verify_arch "$(uname -m)"
# This comparison runs entirely on the build host before any bundled code executes.
source macos/build.sh
workspace_assets verify "$res/AIOS"
minimum=$(deployment_target "$res")
[[ $(plutil -extract LSMinimumSystemVersion raw "$plist") == "$minimum" ]] ||
    { echo "Installed minimum macOS version differs from the bundled binaries." >&2; exit 1; }
version=$(plutil -extract CFBundleShortVersionString raw "$plist")
cd "$res/AIOS"
# Exercise the installed copy after ejecting. The current directory supplies only
# the bundled service, and no Python module should come from the build host.
export AIOS_LIBCRYPTO="$res/libcrypto.dylib"
"$res/Runtime/bin/python3" -B -E -s - "$version" <<'PY'
from pathlib import Path
import sys
from system import __version__, pqcrypto
if __version__ != sys.argv[1]:
    sys.exit('Bundled workspace version differs from Info.plist.')
runtime = Path(sys.executable).resolve().parents[1]
for directory in sys.path:
    if directory and runtime not in Path(directory).resolve().parents:
        sys.exit('The bundled Python runtime depends on external modules.')
print('Verified AI OS', __version__, 'with', pqcrypto.self_check())
PY
cd "$work"
if [[ "${1:-}" != --verify-only ]]; then
    export AIOS_MAC_DATA_ROOT="$work/test-profile" AIOS_AGENT_ROOT="$work/test-agent"
    export AIOS_CLAUDE_CLI="$work/missing" AIOS_CODEX_CLI="$work/missing"
    "$app/Contents/MacOS/AIOS" --test --check-ask --check-shortcut --check-media --check-monitor
    if [[ "${1:-}" == --container ]]; then
        "$app/Contents/MacOS/AIOS" --test-container --check-monitor
    fi
fi
codesign --verify --deep --strict "$app"
