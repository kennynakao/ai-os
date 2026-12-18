"""Opt-in, bounded POSIX transport test. Run python3 -B tests/stress_cli_pipes.py.

Uses only isolated Python children. No installed CLI, account or model is used.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from system import cli_cloud


PAYLOAD = bytes(range(256)) * 8192
CHILD = """
import hashlib, sys, time
from pathlib import Path
mode = sys.argv[1]
if mode == 'duplex':
    # A writer that finishes stdin before draining both pipes deadlocks here.
    sys.stdout.buffer.write(b'x' * 1048576)
    sys.stdout.buffer.flush()
    sys.stderr.buffer.write(b'y' * 1048576)
    sys.stderr.buffer.flush()
    sys.stdout.buffer.write(hashlib.sha256(sys.stdin.buffer.read()).digest())
elif mode == 'overflow':
    # Neither pipe exceeds the cap individually.
    half = int(sys.argv[2]) // 2
    sys.stderr.buffer.write(b'y' * half)
    sys.stderr.buffer.flush()
    sys.stdout.buffer.write(b'x' * (half + 1))
elif mode == 'cancel':
    Path('ready').touch()
    time.sleep(12)
elif mode == 'short':
    sys.stdin.close()
"""


def trial(mode):
    cancel = threading.Event()
    with tempfile.TemporaryDirectory() as folder:
        def invoke():
            return cli_cloud._run([sys.executable, "-B", "-I", "-S", "-c", CHILD, mode,
                                   str(cli_cloud.MAX_OUTPUT)], folder, {}, cancel,
                                  data=PAYLOAD, timeout=8, status=True)

        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as runner:
            result = runner.submit(invoke)
            if mode == "cancel":
                while not (Path(folder) / "ready").exists():
                    if result.done() or time.monotonic() - start > 5:
                        cancel.set()
                        raise AssertionError("child failed to signal readiness")
                    time.sleep(.005)
                start = time.monotonic()
                cancel.set()
            try:
                received = result.result(timeout=10)
            except InterruptedError:
                if mode != "cancel":
                    raise
            except cli_cloud.CliError as error:
                expected = {"short": "full message", "overflow": "size limit"}
                if mode not in expected or expected[mode] not in str(error):
                    raise
            else:
                expected = (0, b"x" * 1048576 + hashlib.sha256(PAYLOAD).digest(), b"y" * 1048576)
                if mode != "duplex" or received != expected:
                    raise AssertionError("unexpected success or damaged data in " + mode)
        return (time.monotonic() - start) * 1000


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=8) as workers:
        for case in ("duplex", "short", "overflow", "cancel"):
            samples = sorted(workers.map(trial, [case] * 24))
            print(json.dumps(dict(mode=case, count=len(samples),
                                  p95_ms=round(samples[math.ceil(.95 * len(samples)) - 1], 2),
                                  max_ms=round(samples[-1], 2))))
