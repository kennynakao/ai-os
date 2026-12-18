#!/bin/bash
# Build all Dock and Finder sizes with the Mac SDK. Prefer a local full render.
set -euo pipefail
cd "$(dirname "$0")"
target=${1:?Provide an absolute path for AIOS.icns}
if [[ -f AIOS.icns ]]; then
    cp AIOS.icns "$target"
    exit 0
fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
dir="$tmp/AIOS.iconset"
mkdir "$dir"
for size in 16 32 128 256 512; do
    for scale in 1 2; do
        suffix=""
        if [[ $scale == 2 ]]; then suffix="@2x"; fi
        sips -Z "$((size * scale))" AIOS.png --out "$dir/icon_${size}x${size}${suffix}.png" >/dev/null
    done
done
iconutil -c icns "$dir" -o "$target"
