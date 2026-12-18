#!/bin/bash
# Standalone smoke test from the mounted disk image, outside the source checkout.
set -euo pipefail
cd "$(dirname "$0")/.."
image="$PWD/dist/AI-OS.dmg"
work=$(mktemp -d "${TMPDIR:-/tmp}/aios-install.XXXXXXXX")
mount="$work/image"
trap 'if mount | grep -Fq " on $mount ("; then hdiutil detach -quiet "$mount" || exit 1; fi; rm -rf "$work"' EXIT
hdiutil verify -quiet "$image"
mkdir "$mount"
hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$mount" "$image"
test "$(readlink "$mount/Applications")" = /Applications
app="$work/AI OS.app"
ditto --norsrc "$mount/AI OS.app" "$app"
hdiutil detach -quiet "$mount"
cd "$work"
codesign --verify --deep --strict "$app"
test -x "$app/Contents/Resources/Runtime/bin/python3"
export AIOS_MAC_DATA_ROOT="$work/test-profile" AIOS_AGENT_ROOT="$work/test-agent"
export AIOS_CLAUDE_CLI="$work/missing" AIOS_CODEX_CLI="$work/missing"
"$app/Contents/MacOS/AIOS" --test --check-ask --check-shortcut --check-media --check-monitor
if [[ "${1:-}" == --container ]]; then
    "$app/Contents/MacOS/AIOS" --test-container --check-monitor
fi
codesign --verify --deep --strict "$app"
