#!/usr/bin/env python3
"""Optional live smoke test. Uses only the generated test card and a fixed prompt."""
import argparse
import base64
import json
import os
from pathlib import Path
import secrets
import struct
import sys
import tempfile
import time
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from system import cli_cloud
from system.engine import Engine


def card(colors):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    palette = {"red": b"\xf5\x08\x10", "blue": b"\x0d\x23\xec",
               "green": b"\x0b\xb8\x20", "yellow": b"\xff\xe5\x00"}
    line = b"\x00" + b"".join(palette[color] * 128 for color in colors)
    head = struct.pack(">IIBBBBB", 128 * len(colors), 160, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head)
            + chunk(b"IDAT", zlib.compress(line * 160)) + chunk(b"IEND", b""))


def run(provider):
    colors = ["red", "blue", "green", "yellow"]
    secrets.SystemRandom().shuffle(colors)
    encoded = base64.b64encode(card(colors)).decode("ascii")
    prompt = ("Name the four colors of the vertical stripes in the attached image, "
              "from left to right. Reply with four lowercase English color names "
              "separated by single spaces, without punctuation.")
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="aios-vision-") as tmp:
        os.environ.update(AIOS_KEY_DIR=tmp + "/keys", AIOS_AGENT_ROOT=tmp + "/files",
                          AIOS_HELPER_AUTO="0")
        engine = Engine(tmp + "/workspace")
        try:
            engine.change("settings", {"cloud": "ask"})
            ref = engine.change("submit", {"model": provider, "prompt": prompt, "image": encoded})
            preview = engine.change("review", {"id": ref["id"], "images": True})
            if (preview["message"] != prompt or preview["image"] != encoded
                    or preview["mime"] != "image/png" or preview["model"] != provider):
                raise RuntimeError("Preview mismatch. Declining.")
            engine.change("approve", {"id": ref["id"], "digest": preview["digest"]})
            while True:
                row, = engine.store.messages(ref["chat"])
                if row["status"] not in ("queued", "running", "approval"):
                    break
                if time.monotonic() - start > 205:
                    engine.change("stop", {"id": ref["id"]})
                    raise RuntimeError("Timed out waiting for the CLI.")
                time.sleep(.15)
            ok = row["status"] == "done" and row["answer"].strip().lower().rstrip(".") == " ".join(colors)
            print(json.dumps(dict(provider=provider, status=row["status"], matched=ok,
                                  seconds=round(time.monotonic() - start, 2))))
            if row["status"] != "done":
                print("Check your CLI installation, default model, account sign-in and service availability.")
            return ok
        finally:
            engine.workflows.close()
            engine.shutdown(5)
            engine.store.retire()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("provider", choices=list(cli_cloud.COMMANDS))
    parser.add_argument("--send-test-card", required=True, action="store_true",
                        help="Use the signed-in account for one synthetic vision request. Uses quota.")
    sys.exit(0 if run(parser.parse_args().provider) else 1)
