"""The panel gets aggregate measurements only, after a USB greeting."""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import select
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from companion import panel


def sample(**changes):
    snapshot = {
        "state": "idle",
        "model": None,
        "total": {"runs": 2, "prompt": 90, "tokens": 120},
        "hardware": {"thermal": "nominal", "temp_c": 56.2, "source": "PRIVATE"},
        "recent": [
            dict(model="qwen3:30b", tokens=95, prompt=63, tps=27.75, answer="PRIVATE"),
            dict(model="PRIVATE", tokens=25),
        ],
        "prompt": "PRIVATE",
        "id": "PRIVATE",
    }
    snapshot.update(changes)
    return snapshot


class PanelTest(unittest.TestCase):
    def test_allowlist_and_last_completed(self):
        frame = panel.packet(sample())
        self.assertEqual(frame, dict(state="idle", model="qwen3:30b", tps=27.8, prompt=63,
                                     tokens=95, total=120, temp=56.2, thermal="nominal", elapsed=None))
        self.assertNotIn("PRIVATE", json.dumps(frame))
        idle = panel.packet(sample(recent=[]))
        self.assertIsNone(idle["model"])
        self.assertIsNone(idle["tokens"])

    def test_active_hides_previous_counts_and_speed(self):
        for state in ("running", "stopping"):
            frame = panel.packet(sample(state=state, model="test/mix:latest", elapsed_s=1.95))
            self.assertEqual(frame["model"], "test/mix:latest")
            self.assertIsNotNone(frame["elapsed"])
            for k in ("prompt", "tokens", "tps"):
                self.assertIsNone(frame[k])

    def test_malformed_counts_and_model_do_not_reach_panel(self):
        frame = panel.packet(sample(
            recent=[dict(model="\nPRIVATE", prompt="PRIVATE", tokens=-10, tps=float("inf"))],
            hardware=dict(temp_c=float("nan"), thermal="PRIVATE"), total=dict(tokens=True),
        ))
        self.assertTrue(all(v is None for k, v in frame.items() if k != "state"))
        with self.assertRaises(ValueError):
            panel.packet(sample(state="PRIVATE"))
        with self.assertRaises(ValueError):
            panel.packet(sample(recent=["PRIVATE"]))

    def test_preview_loopback_only_and_no_redirects(self):
        output = StringIO()
        with patch.object(panel.http.client, "HTTPConnection") as http, redirect_stdout(output):
            conn = http.return_value
            reply = conn.getresponse.return_value
            reply.status = 200
            reply.read.return_value = json.dumps(sample()).encode()
            self.assertEqual(panel.main(["--preview", "--once", "--port", "8766"]), 0)
            http.assert_called_once_with("127.0.0.1", 8766, timeout=2)
            conn.request.assert_called_once_with(
                "GET", "/api/monitor", headers={"X-AIOS": "workspace"}
            )
            conn.close.assert_called_once()
            reply.status = 302
            self.assertEqual(panel.main(["--preview", "--once"]), 1)
            reply.read.assert_called_once()
            reply.status = 200
            reply.read.return_value = b" " * panel.MAX_RESPONSE + b"{}"
            self.assertEqual(panel.main(["--preview", "--once"]), 1)
        frames = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(frames, [panel.packet(sample()), panel.OFFLINE, panel.OFFLINE])

    def test_lost_workspace_recovers_without_exposing_exception(self):
        data = panel.packet(sample())
        with patch.object(panel, "read_monitor", side_effect=[
            OSError("private detail"), TimeoutError(), data, KeyboardInterrupt()
        ]), patch.object(panel.time, "sleep"), patch.object(panel, "write_status") as send:
            self.assertEqual(panel.main(["--preview"]), 0)
        self.assertEqual([c.args[1] for c in send.call_args_list], [panel.OFFLINE, data])

    def test_reject_paths_before_opening(self):
        with patch.object(os, "open") as opened:
            for path in ("/dev/null", "/dev/tty", "/dev/ttyS1", "/tmp/test", "/dev/ttyACM1/../null"):
                with self.assertRaises(ValueError):
                    panel._usb_path(path)
            opened.assert_not_called()

    def test_no_writes_without_greeting(self):
        with patch.object(panel.select, "select", return_value=([], [], [])), patch.object(
            panel.os, "write"
        ) as write:
            with self.assertRaises(TimeoutError):
                panel._handshake(0)
            write.assert_not_called()

    @unittest.skipUnless(sys.platform in ("darwin", "linux"), "USB serial requires POSIX")
    def test_serial_greeting_and_real_tty_output(self):
        import pty
        import termios

        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        old = termios.tcgetattr(slave)
        greet = panel._handshake

        def ready(fd):
            os.write(master, b"ignored\nAIOS-PANEL-1\n")
            greet(fd, timeout=0.5)
        with patch.object(panel, "_usb_path", return_value=os.ttyname(slave)), patch.object(
            panel, "_handshake", ready
        ), patch.object(panel, "read_monitor", return_value=panel.packet(sample())):
            self.assertEqual(panel.main(["--serial", "fake", "--once"]), 0)
        restored = termios.tcgetattr(slave)
        # macOS marks queued input for reprocessing when canonical mode is restored.
        if sys.platform == "darwin":
            restored[3] &= ~termios.PENDIN
            old[3] &= ~termios.PENDIN
        self.assertEqual(restored, old)
        self.assertTrue(select.select([master], [], [], 0.5)[0])
        self.assertEqual(json.loads(os.read(master, 512)), panel.packet(sample()))

    def test_firmware_fragments_and_timeout(self):
        """Run the actual device parser against fragmented USB and display doubles."""
        path = Path(panel.__file__).parent / "panel" / "code.py"
        rows = []
        outputs = []
        records = []
        clock = [1.0]
        hello = []

        class Port:
            connected = True
            pending = b"x" * 500 + b"\n{}\n"

            @property
            def in_waiting(self):
                return min(9, len(self.pending))

            def read(self, n):
                buf, self.pending = self.pending[:n], self.pending[n:]
                return buf

            def write(self, data):
                hello.append(data)
                return len(data)

        def label(*args, **kwargs):
            item = SimpleNamespace(**kwargs)
            rows.append(item)
            return item

        port = Port()
        for s in (sample(state="running", model="test:1b", elapsed_s=4.7), sample()):
            records.append((json.dumps(panel.packet(s)) + "\n").encode())

        def step(_):
            if port.pending:
                return
            outputs.append([row.text for row in rows])
            if records:
                port.pending = records.pop(0)
            elif len(outputs) == 3:
                clock[0] += 7
            else:
                raise StopIteration

        with patch.dict(sys.modules, {
            "board": SimpleNamespace(DISPLAY=SimpleNamespace()),
            "displayio": SimpleNamespace(Group=list),
            "terminalio": SimpleNamespace(FONT=None),
            "usb_cdc": SimpleNamespace(data=port),
            "adafruit_display_text": SimpleNamespace(label=SimpleNamespace(Label=label)),
        }), patch.object(panel.time, "sleep", step), patch.object(
            panel.time, "monotonic", lambda: clock[0]
        ), self.assertRaises(StopIteration):
            runpy.run_path(str(path))
        self.assertIn(panel.HELLO + b"\n", hello)
        self.assertEqual(outputs[0][1], "INVALID STATUS RECORD")
        self.assertEqual(outputs[1][1:3], ["GENERATING", "4.7 s"])
        self.assertEqual(outputs[2], ["qwen3:30b", "IDLE  /  LAST COMPLETION", "27.8 tok/s",
                                      "In 63   Out 95", "All out 120 CPU 56 C"])
        self.assertEqual(outputs[3][1], "WAITING FOR BRIDGE")


if __name__ == "__main__":
    unittest.main()
