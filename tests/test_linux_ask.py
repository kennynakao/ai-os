"""Exercise the Linux handoff without touching the session or clipboard."""

import ctypes
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from appliance import image
from tests.test_vm import read_overlay
from vm import kernel


ASK = runpy.run_path(str(image.ROOT / "desktop/overlay/usr/local/bin/aios-ask"))["ask"]
OPEN = "/usr/local/bin/aios-open"
KEY = "fd90" * 8
URL = "http://127.0.0.1:8765/#handoff/" + KEY


class LinuxAskTests(unittest.TestCase):
    def test_primary_selection_is_requested_once_and_kept_off_argv(self):
        handoff = Mock(return_value=URL)
        text = "First line\n東京"
        memory = ctypes.create_string_buffer(text.encode())
        with patch("ctypes.CDLL") as library, patch("os.execl") as launch:
            gtk = library.return_value
            gtk.gtk_clipboard_get.return_value = 3
            gtk.gtk_clipboard_wait_for_text.return_value = ctypes.addressof(memory)
            ASK(["--selection"], handoff)
            gtk.gtk_clipboard_get.assert_called_once()
            self.assertEqual(gtk.gtk_clipboard_get.call_args.args[0].value, 1)
            gtk.gtk_clipboard_wait_for_text.assert_called_once()
            gtk.g_free.assert_called_once()
            handoff.assert_called_once_with(text=text)
            launch.assert_called_once_with(OPEN, OPEN, "handoff", KEY)

    def test_empty_selection_does_not_fall_back_to_clipboard(self):
        handoff = Mock()
        with patch("ctypes.CDLL") as library, patch("os.execl") as launch:
            gtk = library.return_value
            gtk.gtk_clipboard_get.return_value = 3
            gtk.gtk_clipboard_wait_for_text.return_value = None
            with self.assertRaisesRegex(ValueError, "Highlight"):
                ASK(["--selection"], handoff)
            gtk.gtk_clipboard_get.assert_called_once()
            handoff.assert_not_called()
            launch.assert_not_called()

    def test_file_launch_never_touches_selection_or_runs_a_shell(self):
        handoff = Mock(return_value=URL)
        paths = ["/tmp/friend's file.md", "/tmp/$(x) %F.txt"]
        with patch("ctypes.CDLL") as library, patch("os.execl") as launch:
            for args in ([], ["--files"], ["--files"] + paths * 3, ["--selection", "ignored"]):
                with self.assertRaises(ValueError):
                    ASK(args, handoff)
            ASK(["--files", *paths], handoff)
            library.assert_not_called()
            handoff.assert_called_once_with(paths=paths)
            launch.assert_called_once_with(OPEN, OPEN, "handoff", KEY)

    def test_vm_and_pi_stage_the_same_handoff_and_search_assets(self):
        with TemporaryDirectory() as tmp:
            pi = Path(tmp) / "pi"
            image.stage(pi)
            boot = Path(tmp) / "boot"
            boot.mkdir()
            (boot / "initramfs-virt").touch()
            with patch.object(kernel, "BOOT", boot):
                kernel.build(False)
            guest = read_overlay((boot / "ai-initramfs").read_bytes())
            for path in (
                "usr/local/bin/aios-ask", "usr/share/ai-os/ask.py",
                "opt/ai-os/web/actions.js", "opt/ai-os/web/actions.css",
                "opt/ai-os/system/handoff.py", "opt/ai-os/system/search.py",
            ):
                with self.subTest(path=path):
                    mode, content = guest["aios/" + path]
                    self.assertTrue(content)
                    self.assertEqual((pi / path).read_bytes(), content)
                    if path.endswith("aios-ask"):
                        self.assertEqual(mode, 0o100755)
                        self.assertEqual((pi / path).stat().st_mode & 0o777, 0o755)
            self.assertIn(b".aios-launchers-v2", guest["aios/usr/local/sbin/ai-boot"][1])
