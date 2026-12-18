"""Installer error paths. Only synthetic fixtures are mounted, never opened."""
from pathlib import Path
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin", "macOS disk image tools required")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory(prefix="AI OS test ")
        self.addCleanup(storage.cleanup)
        self.base = Path(storage.name)
        self.dist = self.base / "Output files"
        self.dist.mkdir()
        self.env = dict(os.environ, AIOS_DIST_DIR=str(self.dist), TMPDIR=str(self.base))
        self.mounts = self.base / "fixture"
        self.mounts.mkdir()
        self.image = self.dist / "AI-OS.dmg"

    def invoke(self, tool, *args):
        return subprocess.run(["bash", str(tool), *args], cwd=ROOT, env=self.env,
                              capture_output=True, text=True, timeout=45)

    def test_bad_options_and_absent_image_never_launch(self):
        for tool, option in [("macos/build.sh", "--app-only"), ("macos/test-dmg.sh", "--container")]:
            self.assertEqual(self.invoke(tool, option, "--unknown").returncode, 2)
        result = self.invoke("macos/test-dmg.sh", "--verify-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing disk image", result.stderr)
        self.assertEqual(list(self.base.glob("aios-install.*")), [])

    def test_stale_plist_aborts_before_touching_output(self):
        clone = self.base / "source"
        (clone / "macos").mkdir(parents=True)
        (clone / "system").mkdir()
        (clone / "system/__init__.py").write_text('__version__ = "4.5.6"\n')
        (clone / "macos/Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "1.0"}))
        script = clone / "macos/build.sh"
        shutil.copy(ROOT / "macos/build.sh", script)
        self.image.write_bytes(b"previous")
        result = self.invoke(script)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Version mismatch", result.stderr)
        self.assertEqual(self.image.read_bytes(), b"previous")

    def test_bad_applications_link_ejects_image_and_cleans_temp_files(self):
        (self.mounts / "AI OS.app").mkdir()
        (self.mounts / "Applications").symlink_to("/tmp")
        subprocess.run(["hdiutil", "create", "-quiet", "-format", "UDZO", "-fs", "HFS+",
                        "-volname", "AI OS Installer Fixture", "-srcfolder", str(self.mounts),
                        str(self.image)], check=True, timeout=30)
        result = self.invoke("macos/test-dmg.sh", "--verify-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Applications shortcut", result.stderr)
        self.assertEqual(list(self.base.glob("aios-install.*")), [])

    def helper(self, function, *args):
        return subprocess.run(["bash", "-eu", "-c", 'source macos/build.sh; "$@"',
                               "test", function, *map(str, args)], cwd=ROOT, env=self.env,
                              capture_output=True, text=True, timeout=30)

    def test_same_version_assets_must_match_exactly(self):
        result = self.helper("workspace_assets", "copy", self.mounts)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.helper("workspace_assets", "verify", self.mounts).returncode, 0)
        for name in ["web/app.js", "system/providers.py", "scripts/local-ollama.sh",
                     "macos/container/demo.py", "companion/aios.py"]:
            with self.subTest(name=name):
                path = self.mounts / name
                original = path.read_bytes()
                path.write_bytes(original + b"\nstale")
                result = self.helper("workspace_assets", "verify", self.mounts)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)
                path.write_bytes(original)
        path = self.mounts / "web/extra.js"
        path.write_text("unexpected")
        self.assertIn("extra.js", self.helper("workspace_assets", "verify", self.mounts).stderr)
        path.unlink()
        (self.mounts / "web/app.js").unlink()
        self.assertIn("Missing workspace file", self.helper("workspace_assets", "verify", self.mounts).stderr)

    def test_deployment_target_includes_python_and_extensions(self):
        tool = self.base / "otool"
        tool.write_text("""#!/bin/sh
case "$4" in
  */python3) echo 'cmd LC_VERSION_MIN_MACOSX cmdsize 16 version 15.9' ;;
  */module.so) echo 'cmd LC_BUILD_VERSION cmdsize 32 platform 1 minos 15.10.1' ;;
  */libcrypto.dylib) echo 'cmd LC_BUILD_VERSION cmdsize 32 platform 1 minos 14.0' ;;
  *) exit 1 ;;
esac
""")
        tool.chmod(0o700)
        self.env["PATH"] = str(self.base) + os.pathsep + os.environ["PATH"]
        for name in ("libcrypto.dylib", "Runtime/bin/python3", "Runtime/lib/module.so"):
            path = self.mounts / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(bytes.fromhex("cffaedfe"))
        result = self.helper("deployment_target", self.mounts)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "15.10.1")
        (self.mounts / "Runtime/lib/module.so").unlink()
        self.assertEqual(self.helper("deployment_target", self.mounts).stdout.strip(), "15.9")

    def test_build_command_opens_the_selected_output(self):
        tools = self.base / "macos"
        tools.mkdir()
        script = tools / "Build AI OS.command"
        shutil.copy(ROOT / "macos/Build AI OS.command", script)
        build = tools / "build.sh"
        build.write_text("#!/bin/sh\nexit 0\n")
        build.chmod(0o700)
        for formula in ("python@3.14", "openssl@3"):
            (self.base / "opt" / formula).mkdir(parents=True)
        # Substitute shell functions for every tool that interacts with the host.
        result = subprocess.run(["bash", "-c", '''
xcode-select() { return 0; }
brew() { echo "$PWD"; }
open() { printf '<%s>\\n' "$@"; }
source "$0"
''', str(script)], cwd=self.base, env=self.env, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], f"<{self.image}>")
