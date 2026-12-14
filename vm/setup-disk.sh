#!/bin/sh
# Build the guest filesystem utility on macOS. This script never opens a disk.
set -eu
umask 077
cd "$(dirname "$0")/.."
runtime="$PWD/.runtime/alpine"
version=1.47.3
digest=857e6ef800feaa2bb4578fbc810214be5d3c88b072ea53c5384733a965737329
conf_digest=c998d64f9b58c2235186f8ee75ba602d1fdb2991d94695fd687ab0e8096b6727
url="https://mirrors.edge.kernel.org/pub/linux/kernel/people/tytso/e2fsprogs/v$version/e2fsprogs-$version.tar.xz"

if [ "$(uname -s)" != Darwin ]; then
    echo "On Linux, install e2fsprogs from the system package manager." >&2
    exit 1
fi
check_tool() {
    [ -x "$1/mke2fs" ] && [ -f "$1/mke2fs.conf" ] &&
        [ "$(shasum -a 256 "$1/mke2fs.conf" | cut -d' ' -f1)" = "$conf_digest" ] &&
        MKE2FS_CONFIG="$1/mke2fs.conf" "$1/mke2fs" -V 2>&1 | grep -Fq "mke2fs $version "
}
if check_tool "$runtime"; then
    echo "Local mke2fs $version is ready."
    exit 0
fi

mkdir -p "$runtime"
stage=$(mktemp -d "$runtime/.e2fs-build.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
trap 'exit 1' INT HUP TERM
echo "Building mke2fs $version for this Mac."
if [ -n "${AIOS_E2FSPROGS_ARCHIVE:-}" ]; then
    cp "$AIOS_E2FSPROGS_ARCHIVE" "$stage/source.tar.xz"
else
    curl -fsSL --proto '=https' --retry 3 --max-time 600 "$url" -o "$stage/source.tar.xz"
fi
(
    cd "$stage" &&
    printf '%s  source.tar.xz\n' "$digest" | shasum -a 256 -c - &&
    tar -xf source.tar.xz &&
    cd "e2fsprogs-$version" &&
    ./configure --disable-nls --disable-uuidd --disable-fsck --disable-e2initrd-helper \
        --without-crond-dir --without-systemd-unit-dir --disable-backtrace &&
    make -j4 libs &&
    make -j4 -C misc mke2fs
) >"$stage/build.log" 2>&1 || {
    tail -n 30 "$stage/build.log" >&2
    exit 1
}
output="$stage/e2fsprogs-$version/misc"
if ! check_tool "$output"; then
    echo "The tool or its configuration failed verification." >&2
    exit 1
fi
mv -f "$output/mke2fs.conf" "$runtime/mke2fs.conf"
mv -f "$output/mke2fs" "$runtime/mke2fs"
echo "Local mke2fs $version is ready."
