#!/bin/sh
# Reuse an installed disk and runtimes. The app code comes from this checkout.
set -eu
cd "$(dirname "$0")"
if [ -r .runtime/installed-guest ]; then
    IFS= read -r installed <.runtime/installed-guest
    if [ -n "$installed" ] && [ -f "$installed/.runtime/alpine/guest-ready" ]; then
        exec ./Desktop.command --installed "$installed" "$@"
    fi
fi
exec "./Open Existing VM.command" "$@"
