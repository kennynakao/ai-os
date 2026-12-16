#!/bin/sh
# Use this build against an existing AI OS installation, keeping its Linux disk.
set -eu
cd "$(dirname "$0")"
folder=$(osascript <<'APPLE'
try
    set folderPath to choose folder with prompt "Choose your existing, trusted AI OS folder containing Desktop.command. This will start its installed Linux disk with the updated desktop."
    return POSIX path of folderPath
on error number -128
    return ""
end try
APPLE
)
[ -n "$folder" ] || exit 0
exec ./Desktop.command --installed "$folder" "$@"
