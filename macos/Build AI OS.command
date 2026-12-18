#!/bin/bash
# A local rebuild for Macs without a Developer ID distribution.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! xcode-select -p >/dev/null 2>&1; then
    echo "Install the Apple command line tools with xcode-select --install. Then open this file again."
    exit 1
fi
if ! command -v brew >/dev/null || ! test -d "$(brew --prefix)/opt/python@3.14" || ! test -d "$(brew --prefix)/opt/openssl@3"; then
    printf '%s\n' "Install Homebrew, then run the following command and reopen this file." "brew install python@3.14 openssl@3"
    exit 1
fi
echo "Building AI OS for this Mac. This can take a few minutes."
./macos/build.sh
open "${AIOS_DIST_DIR:-dist}/AI-OS.dmg"
