#!/bin/sh
# Open the same Linux guest in a native QEMU window on the Mac.
set -eu
cd "$(dirname "$0")"
exec ./Desktop.command --window "$@"
