"""Exercise helper orchestration without launching a VM, model server, or installer."""
from contextlib import ExitStack, redirect_stdout
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from companion import aios
from system import helper_setup
if os.name == "posix":
    with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "vm")] + sys.path):
        import run


class BootTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.out = stack.enter_context(redirect_stdout(io.StringIO()))
        stack.enter_context(patch.dict(os.environ, {}, clear=True))
        stack.enter_context(patch.object(aios, "ROOT", self.root))
        stack.enter_context(patch.object(aios.sys, "platform", "darwin"))
        self.arch = stack.enter_context(patch.object(aios.platform, "machine", return_value="arm64"))
        self.bin = stack.enter_context(patch.object(aios.os, "access", return_value=False))
        self.probe = stack.enter_context(patch.object(aios.socket, "create_connection",
                                                       side_effect=ConnectionRefusedError()))
        self.volume = stack.enter_context(patch.object(aios.shutil, "disk_usage",
                                                        return_value=SimpleNamespace(free=3 << 30)))
        self.shell = stack.enter_context(patch.object(subprocess, "run"))
        self.install = stack.enter_context(patch.object(subprocess, "Popen"))
        self.child = self.install.return_value.__enter__.return_value
        self.child.wait.return_value = 0

    def test_fresh_install_uses_our_script_then_starts_workspace(self):
        with patch.object(aios, "health", return_value=False), patch.object(aios, "require_free"), \
                patch.object(aios, "environment", return_value="venv-python"), \
                patch.object(aios, "supervise", return_value=0) as supervise:
            self.assertEqual(aios.start(8765, False), 0)
        self.probe.assert_called_once_with(("127.0.0.1", 11434), timeout=0.6)
        self.install.assert_called_once_with([str(self.root / "scripts/local-ollama.sh"), "runtime"],
                                             cwd=self.root, start_new_session=True)
        self.assertIn("523 MB", self.out.getvalue())
        self.assertEqual(supervise.call_args.args[0][:5], ["venv-python", "-E", "-B", "-m", "system"])
        self.shell.assert_not_called()

    def test_runtime_install_never_targets_selected_vm(self):
        previous = self.root / "existing"
        aios.prepare_runtime(previous)
        self.install.assert_not_called()
        self.shell.assert_not_called()
        self.bin.return_value = True
        with patch.dict(os.environ, AIOS_OFFLINE="1"):
            aios.prepare_runtime(previous)
        self.shell.assert_called_once_with([str(previous / "scripts/local-ollama.sh"), "start"],
                                           cwd=previous, timeout=45, check=True)
        self.install.assert_not_called()

    def test_skip_runtime_download_for_flags_other_cpu_or_an_existing_listener(self):
        for key, value in [("AIOS_HELPER_AUTO", "0"), ("AIOS_OFFLINE", "1"), ("AIOS_METERED", "1")]:
            with patch.dict(os.environ, {key: value}):
                aios.prepare_runtime(self.root)
        self.arch.return_value = "x86_64"
        aios.prepare_runtime(self.root)
        self.arch.return_value = "arm64"
        with patch.object(aios.sys, "platform", "linux"):
            aios.prepare_runtime(self.root)
        self.probe.assert_not_called()
        self.probe.side_effect = None
        aios.prepare_runtime(self.root)
        self.probe.assert_called_once()
        self.install.assert_not_called()
        self.shell.assert_not_called()

    def test_small_drive_or_failed_installer_still_allows_start(self):
        self.volume.return_value.free = 1 << 30
        aios.prepare_runtime(self.root)
        self.install.assert_not_called()
        self.volume.return_value.free = 3 << 30
        self.child.wait.return_value = 1
        aios.prepare_runtime(self.root)
        self.assertIn("Continuing with AI OS", self.out.getvalue())

    @unittest.skipUnless(os.name == "posix", "Mac process group")
    def test_install_timeout_stops_only_installer_process_group(self):
        self.child.wait.side_effect = subprocess.TimeoutExpired("runtime", 55)
        self.child.poll.return_value = None
        self.child.pid = 44
        with patch.object(os, "killpg") as kill:
            aios.prepare_runtime(self.root)
        kill.assert_called_once_with(44, signal.SIGKILL)
        self.assertIn("Continuing with AI OS", self.out.getvalue())

    @unittest.skipUnless(os.name == "posix", "Mac VM")
    def test_disposable_vm_and_no_host_model_skip_all_model_work(self):
        with patch.object(aios, "prepare_runtime") as runtime, \
                patch.object(helper_setup, "start") as bootstrap:
            for test, blocked in [(True, False), (False, True), (True, True)]:
                with run.host_helper(SimpleNamespace(test=test, no_host_model=blocked), self.root):
                    pass
        runtime.assert_not_called()
        bootstrap.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "Mac VM")
    def test_vm_runtime_before_pull_and_close_on_failure(self):
        args = SimpleNamespace(test=False, no_host_model=False)
        previous = self.root / "external"
        log = []
        helper = MagicMock()
        helper.close.side_effect = lambda: log.append("closed")

        def start(path):
            self.assertEqual(path, previous)
            log.append("pull")
            return helper

        with patch.object(aios, "prepare_runtime", side_effect=lambda path: log.append(path)), \
                patch.object(helper_setup, "start", side_effect=start):
            with self.assertRaisesRegex(RuntimeError, "vm failure"):
                with run.host_helper(args, previous):
                    log.append("vm")
                    raise RuntimeError("vm failure")
        self.assertEqual(log, [previous, "pull", "vm", "closed"])
