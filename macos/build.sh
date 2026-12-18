#!/bin/bash
# Build a locally signed native app. Run on the target architecture.
# Shared with test-dmg.sh. Use the same explicit asset selection for copying
# and for byte-for-byte comparisons against the checkout, even within one version.
workspace_assets() {
    python3 -IB - "$1" "$2" system/*.py web/*.{css,html,js,svg,ttf,webp} web/Manrope-OFL.txt \
        scripts/agent-mcp scripts/local-ollama.sh companion/*.py companion/panel/*.py \
        macos/container/{Dockerfile,Dockerfile.dockerignore,*.sh,demo.py,compose.yaml} <<'PY'
from pathlib import Path
import shutil, sys
mode, root = sys.argv[1], Path(sys.argv[2])
assets = set(map(Path, sys.argv[3:]))
if mode not in ('copy', 'verify') or root.is_symlink() or not root.is_dir():
    sys.exit('Invalid workspace asset directory or operation.')
for source in sorted(assets):
    if source.is_symlink() or not source.is_file():
        sys.exit(f'Expected a regular asset at {source}.')
    if mode == 'copy':
        (root / source).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source, root / source)
found = set()
for path in root.rglob('*'):
    name = path.relative_to(root)
    if path.is_symlink() or not (path.is_file() or path.is_dir()):
        sys.exit(f'Unexpected workspace link or special file: {name}')
    if path.is_file():
        found.add(name)
        if name not in assets or path.read_bytes() != name.read_bytes():
            sys.exit(f'Unexpected or stale workspace file: {name}. Rebuild the installer.')
if assets - found:
    sys.exit(f'Missing workspace file: {min(assets - found)}. Rebuild the installer.')
PY
}

# Inspect every Mach-O in Resources, including extension modules, executables
# without suffixes and universal binaries. Compare numeric version components.
deployment_target() {
    python3 -IB - "$1" "$(uname -m)" "$(plutil -extract LSMinimumSystemVersion raw macos/Info.plist)" <<'PY'
from pathlib import Path
import re, subprocess, sys
root, arch, floor = sys.argv[1:]
def version(text):
    parts = tuple(map(int, text.split('.')))
    return parts + (0,) * (3 - len(parts))

minimum = version(floor)
magic = {bytes.fromhex(n) for n in ('feedface','feedfacf','cafebabe','cafebabf')}
magic |= {n[::-1] for n in magic}
for path in Path(root).rglob('*'):
    if path.is_symlink() or not path.is_file():
        continue
    with path.open('rb') as stream:
        if stream.read(4) not in magic:
            continue
    listing = subprocess.check_output(['otool', '-arch', arch, '-l', str(path)], text=True)
    match = re.search(r'cmd LC_BUILD_VERSION\s+cmdsize \d+\s+platform (?:1|macos)\s+minos ([0-9.]+)', listing, re.I)
    if not match:
        match = re.search(r'cmd LC_VERSION_MIN_MACOSX\s+cmdsize \d+\s+version ([0-9.]+)', listing)
    if not match:
        sys.exit(f'Cannot determine macOS deployment target for {path.name} ({arch}).')
    minimum = max(minimum, version(match[1]))
print('.'.join(map(str, minimum if minimum[2] else minimum[:2])))
PY
}

if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return; fi
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(uname -s) == Darwin ]] || { echo "Build on macOS with Xcode command line tools." >&2; exit 1; }
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
case "$#:${1:-}" in
    0:|1:--app-only) ;;
    *) echo "Usage: macos/build.sh [--app-only]" >&2; exit 2 ;;
esac
dist="${AIOS_DIST_DIR:-dist}"
version=$(python3 -B -E -s -c 'from system import __version__; print(__version__)')
[[ $(plutil -extract CFBundleShortVersionString raw macos/Info.plist) == "$version" ]] ||
    { echo "Version mismatch between system and macos/Info.plist." >&2; exit 1; }
export COPYFILE_DISABLE=1
arch=$(uname -m)
ssl=${AIOS_OPENSSL_PREFIX:-$(HOMEBREW_NO_AUTO_UPDATE=1 brew --prefix openssl@3)}
stage=$(mktemp -d "${TMPDIR:-/tmp}/aios-build.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
app="$stage/image/AI OS.app"
res="$app/Contents/Resources"
code="$res/AIOS"
plist="$app/Contents/Info.plist"
mkdir -p "$app/Contents/MacOS" "$code"
cp macos/Info.plist "$plist"
macos/art/build-icon.sh "$res/AIOS.icns"
cp "$ssl/LICENSE.txt" "$res/OpenSSL-LICENSE.txt"
cp "$ssl/lib/libcrypto.3.dylib" "$res/libcrypto.dylib"
chmod u+w "$res/libcrypto.dylib"
lipo "$res/libcrypto.dylib" -verify_arch "$arch"
install_name_tool -id '@loader_path/libcrypto.dylib' "$res/libcrypto.dylib"
codesign --force --sign - "$res/libcrypto.dylib"
bash -n scripts/local-ollama.sh
workspace_assets copy "$code"
test -s "$code/web/setup.js"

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
    if not (path.is_file() or path.is_dir()):
        sys.exit(f'Unexpected special file: {path.name}')
    if path.name in {'.git', '.venv', 'pyvenv.cfg', '.runtime', '.ssh', '.aws', '.netrc'} or path.name.startswith('.env') or path.suffix in {'.key', '.db', '.sqlite', '.sqlite3', '.tokens'}:
        sys.exit(f'Unexpected runtime file: {path.name}')
shutil.copytree(src, sys.argv[2], symlinks=True, copy_function=shutil.copy,
                ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store', '._*'))
PY
    python="$res/Runtime/bin/python3"
    lipo "$python" -verify_arch "$arch"
else
    echo "External Python build. Target Mac must supply python3."
fi
minimum=$(deployment_target "$res")
plutil -replace LSMinimumSystemVersion -string "$minimum" "$plist"
plutil -lint "$plist"
(cd "$code" && AIOS_LIBCRYPTO="$res/libcrypto.dylib" "$python" -B -E -s -m system.pqcrypto)
swiftc -O -target "$arch-apple-macosx$minimum" macos/*.swift -o "$app/Contents/MacOS/AIOS"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
# Reject local build paths in source, metadata and compiled payloads alike.
python3 -B -I - "$app" <<'PY'
import sys
from pathlib import Path
app = Path(sys.argv[1])
prefixes = [str(root).encode() + b'/' for root in (Path.home(), Path.cwd()) if root != Path('/')]
for path in app.rglob('*'):
    if path.is_file():
        data = path.read_bytes()
        if any(prefix in data for prefix in prefixes):
            sys.exit(f'Local build path in {path.relative_to(app)}')
PY

# File Provider folders can add FinderInfo to unpacked .apps and break signing.
# Create the disk image and ZIP directly from the verified private staging area.
if [[ ${1:-} == --app-only ]]; then
    target="${AIOS_APP_DIR:-$dist}/AI OS.app"
    mkdir -p "$(dirname "$target")"
    if [[ -e "$target" || -L "$target" ]]; then
        if [[ -L "$target" || $(plutil -extract CFBundleIdentifier raw "$target/Contents/Info.plist") != local.ai-os.desktop ]]; then
            echo "Refusing to overwrite unrelated $target" >&2
            exit 1
        fi
    fi
    incoming=$(mktemp -d "$(dirname "$target")/.aios-copy.XXXXXXXX")
    cleanup_copy() {
        rm -rf "$stage"
        if [[ -d "$incoming/previous" && ! -e "$target" ]]; then
            mv "$incoming/previous" "$target"
        fi
        if [[ ! -e "$incoming/previous" ]]; then rm -rf "$incoming"; fi
    }
    trap cleanup_copy EXIT
    ditto --norsrc "$app" "$incoming/AI OS.app"
    codesign --verify --deep --strict "$incoming/AI OS.app"
    if [[ -d "$target" ]]; then mv "$target" "$incoming/previous"; fi
    mv "$incoming/AI OS.app" "$target"
    if ! codesign --verify --deep --strict "$target"; then
        mv "$target" "$incoming/AI OS.app"
        exit 1
    fi
    if [[ -d "$incoming/previous" ]]; then rm -rf "$incoming/previous"; fi
    echo "$target ($arch, macOS $minimum or later)"
    exit 0
fi
echo "AI OS $version ($arch, macOS $minimum or later)"
ditto -c -k --norsrc --keepParent "$app" "$stage/AI-OS.zip"
ln -s /Applications "$stage/image/Applications"
hdiutil create -quiet -format UDZO -fs HFS+ -volname "AI OS — Drag to Applications" -srcfolder "$stage/image" "$stage/AI-OS.dmg"
hdiutil verify -quiet "$stage/AI-OS.dmg"
# Finish both archives before publishing. Copy to sibling temporaries first
# so an out-of-space error leaves previous downloads intact.
mkdir -p "$dist"
python3 -B -I - "$stage" "$dist" <<'PY'
import os, shutil, sys, tempfile
from pathlib import Path
stage, output = map(Path, sys.argv[1:])
names = ['AI-OS.dmg', 'AI-OS.zip']
with tempfile.TemporaryDirectory(dir=output, prefix='.aios-publish-') as tmp:
    folder = Path(tmp)
    for name in names:
        target = output / name
        if target.is_symlink() or (target.exists() and not target.is_file()):
            sys.exit(f'Refusing to replace {target}.')
        shutil.copyfile(stage / name, folder / name)
    for name in names:
        os.replace(folder / name, output / name)
PY
shasum -a 256 "$dist"/AI-OS.{dmg,zip}
echo "Open $dist/AI-OS.dmg and drag AI OS into Applications."
