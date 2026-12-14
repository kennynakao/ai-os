#!/bin/sh
# Use only the installed interpreter and the project's standard library test suite.
set -eu
cd "$(dirname "$0")"
python=python3
if [ -x .venv/bin/python ]; then python=.venv/bin/python; fi
"$python" -B -m unittest discover -s tests -q
"$python" -B vm/viewer.test.py
if [ -f PORTABLE.json ]; then
    .runtime/qemu/bin/qemu-img check -f qcow2 .runtime/alpine/workspace.qcow2
    "$python" -B vm/run.py --test --prepare
fi
printf 'AI OS checks complete.\n'
