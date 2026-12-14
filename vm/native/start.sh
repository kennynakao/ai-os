#!/bin/sh
# Build locally using the macOS SDK. No package downloads or global changes.
set -eu
cd "$(dirname "$0")"
if [ "$(uname -sm)" != 'Darwin arm64' ]; then
    echo 'AI OS native mode requires Apple silicon macOS. Use the QEMU launcher instead.' >&2
    exit 1
fi
case "${1:-}" in
    ''|--check|--build|--validate) ;;
    *) echo 'Usage: ./vm/native/start.sh [--build|--check|--validate]' >&2; exit 2 ;;
esac
umask 077
mkdir -p build
exe="$PWD/build/AI-OS"
if [ ! -x "$exe" ] || [ main.swift -nt "$exe" ] || [ virtualization.entitlements -nt "$exe" ]; then
    /usr/bin/xcrun swiftc -target arm64-apple-macos13.0 -module-cache-path "$PWD/build/cache" \
        main.swift -o "$exe.new"
    /usr/bin/codesign --force --sign - --entitlements virtualization.entitlements "$exe.new"
    /usr/bin/codesign --verify --strict "$exe.new"
    mv "$exe.new" "$exe"
fi
if [ "${1:-}" = --build ]; then exit 0; fi
exec "$exe" "$PWD/../../.runtime/alpine" "${1:-run}"
