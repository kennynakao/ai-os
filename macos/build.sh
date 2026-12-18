#!/bin/bash
# Build a locally signed native app. Run on the target architecture.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(uname -s) == Darwin ]] || { echo "Build on macOS with Xcode command line tools." >&2; exit 1; }
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
case "${1:-}" in
    ""|--app-only) ;;
    *) echo "Usage: macos/build.sh [--app-only]" >&2; exit 2 ;;
esac
export COPYFILE_DISABLE=1
arch=$(uname -m)
ssl=${AIOS_OPENSSL_PREFIX:-$(HOMEBREW_NO_AUTO_UPDATE=1 brew --prefix openssl@3)}
stage=$(mktemp -d "${TMPDIR:-/tmp}/aios-build.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
app="$stage/image/AI OS.app"
res="$app/Contents/Resources"
code="$res/AIOS"
plist="$app/Contents/Info.plist"
mkdir -p "$app/Contents/MacOS" "$code"/{system,web,scripts,companion/panel,macos/container}
cp macos/Info.plist "$plist"
macos/art/build-icon.sh "$res/AIOS.icns"
cp "$ssl/LICENSE.txt" "$res/OpenSSL-LICENSE.txt"
cp "$ssl/lib/libcrypto.3.dylib" "$res/libcrypto.dylib"
chmod u+w "$res/libcrypto.dylib"
lipo "$res/libcrypto.dylib" -verify_arch "$arch"
install_name_tool -id '@loader_path/libcrypto.dylib' "$res/libcrypto.dylib"
codesign --force --sign - "$res/libcrypto.dylib"
# Homebrew bottles can have a newer deployment target than AppKit requires.
minimum=$(otool -arch "$arch" -l "$res/libcrypto.dylib" | awk '$1=="minos" && $2+0>=13 {print $2}')
minimum=${minimum:-13.0}
plutil -replace LSMinimumSystemVersion -string "$minimum" "$plist"
version=$(python3 -B -E -s -c 'from system import __version__; print(__version__)')
plutil -replace CFBundleShortVersionString -string "$version" "$plist"
plutil -lint "$plist"

# Copy source and static assets only. Never package a checkout or workspace.
cp system/*.py "$code/system/"
cp web/*.{css,html,js,svg,ttf,webp} web/Manrope-OFL.txt "$code/web/"
# The signed helper runs only with an explicit, external storage directory.
bash -n scripts/local-ollama.sh
cp scripts/agent-mcp scripts/local-ollama.sh "$code/scripts/"
test -s "$code/web/setup.js"
cp companion/*.py "$code/companion/"
cp companion/panel/*.py "$code/companion/panel/"
cp macos/container/{Dockerfile,Dockerfile.dockerignore,*.sh,demo.py,compose.yaml} "$code/macos/container/"

python=$(command -v python3)
if [[ "${AIOS_EXTERNAL_PYTHON:-0}" != 1 ]]; then
    if [[ -z "${AIOS_PYTHON_RUNTIME:-}" ]]; then
        AIOS_PYTHON_RUNTIME="$stage/portable"
        python3 -B -E -s macos/brew-runtime.py "$AIOS_PYTHON_RUNTIME"
    fi
    # Only accept a clean, relocatable CPython distribution with its licenses.
    python3 -B -E -s - "$AIOS_PYTHON_RUNTIME" "$res/Runtime" <<'PY'
from pathlib import Path
import shutil, sys
src = Path(sys.argv[1]).resolve(strict=True)
if not (src / 'bin/python3').is_file() or not (src / 'lib').is_dir():
    sys.exit('AIOS_PYTHON_RUNTIME must contain bin/python3 and lib/')
for path in src.rglob('*'):
    if path.is_symlink() and (path.readlink().is_absolute() or src not in path.resolve(strict=True).parents):
        sys.exit(f'Non-relocatable runtime link: {path.name}')
    if path.name in {'.git', '.venv', 'pyvenv.cfg', '.runtime', '.ssh'} or path.name.startswith('.env') or path.suffix in {'.key', '.db', '.sqlite', '.sqlite3', '.tokens'}:
        sys.exit(f'Unexpected runtime file: {path.name}')
shutil.copytree(src, sys.argv[2], symlinks=True, copy_function=shutil.copy,
                ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store', '._*'))
PY
    python="$res/Runtime/bin/python3"
    lipo "$python" -verify_arch "$arch"
else
    echo "External Python build. Target Mac must supply python3."
fi
(cd "$code" && AIOS_LIBCRYPTO="$res/libcrypto.dylib" "$python" -B -E -s -m system.pqcrypto)
swiftc -O -target "$arch-apple-macosx$minimum" macos/*.swift -o "$app/Contents/MacOS/AIOS"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"

mkdir -p dist
# File Provider folders can add FinderInfo to unpacked .apps and break signing.
# Create the disk image and ZIP directly from the verified private staging area.
if [[ ${1:-} == --app-only ]]; then
    target="${AIOS_APP_DIR:-dist}/AI OS.app"
    mkdir -p "$(dirname "$target")"
    if [[ -e "$target" || -L "$target" ]]; then
        if [[ -L "$target" || $(plutil -extract CFBundleIdentifier raw "$target/Contents/Info.plist") != local.ai-os.desktop ]]; then
            echo "Refusing to overwrite unrelated $target" >&2
            exit 1
        fi
        rm -rf "$target"
    fi
    ditto --norsrc "$app" "$target"
    codesign --verify --deep --strict "$target"
    echo "$target ($arch, macOS $minimum or later)"
    exit 0
fi
echo "AI OS ($arch, macOS $minimum or later)"
ditto -c -k --norsrc --keepParent "$app" "$stage/AI-OS.zip"
mv "$stage/AI-OS.zip" dist/
ln -s /Applications "$stage/image/Applications"
hdiutil create -quiet -format UDZO -fs HFS+ -volname "AI OS" -srcfolder "$stage/image" "$stage/AI-OS.dmg"
hdiutil verify -quiet "$stage/AI-OS.dmg"
mv "$stage/AI-OS.dmg" dist/
shasum -a 256 dist/AI-OS.{dmg,zip}
