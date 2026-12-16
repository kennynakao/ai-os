#!/bin/sh
# Use disposable keys for the isolated workspaces in the test suite.
set -eu
cd "$(dirname "$0")"
AIOS_KEY_DIR=$(mktemp -d "${TMPDIR:-/tmp}/aios-test-keys.XXXXXXXX")
export AIOS_KEY_DIR
trap 'rm -rf -- "$AIOS_KEY_DIR"' EXIT
python=python3
if [ -x .venv/bin/python ]; then python=.venv/bin/python; fi
"$python" -B -m unittest discover -s tests -q
"$python" -B vm/viewer.test.py
if [ -f PORTABLE.json ]; then
    .runtime/qemu/bin/qemu-img check -f qcow2 .runtime/alpine/workspace.qcow2
    "$python" -B vm/run.py --test --prepare
fi
printf 'AI OS checks complete.\n'
