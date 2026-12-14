#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
printf '\n  AI OS   /   Raspberry Pi\n\n'
printf '  SSH destination (user@hostname)  '
IFS= read -r host
printf '\n  1   Open workspace\n  2   Open virtual environment\n\n'
printf '  Choose [1]  '
IFS= read -r mode
case "$mode" in
    1|'') exec python3 companion/aios.py connect "$host" ;;
    2) exec python3 companion/aios.py shell --pi "$host" ;;
    *) echo 'Choose 1 or 2.' >&2; exit 1 ;;
esac
