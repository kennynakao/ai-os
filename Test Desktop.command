#!/bin/sh
# Boot the installed disk with disposable changes and without the Mac model relay.
set -eu
cd "$(dirname "$0")"
exec python3 -B -u vm/run.py --test "$@"
