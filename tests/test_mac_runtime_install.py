"""Exercise the actual runtime installer with a tiny local tarball and offline curl double."""
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("bash") and shutil.which("shasum"), "requires bash and shasum")
class RuntimeInstallTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.base = Path(storage.name)
        self.runtime = self.base / "Local Models"
        self.runtime.mkdir(mode=0o700)
        self.tools = self.base / "tools"
        self.tools.mkdir()
        self.script = self.base / "source/scripts/local-ollama.sh"
        self.script.parent.mkdir(parents=True)
        self.package = self.base / "fixture.tgz"
        with tarfile.open(self.package, "w:gz") as bundle:
            payload = b"#!/bin/sh\nexit 1\n"
            entry = tarfile.TarInfo("ollama")
            entry.size, entry.mode = len(payload), 0o700
            bundle.addfile(entry, io.BytesIO(payload))
        script = (ROOT / "scripts/local-ollama.sh").read_text()
        version = re.search(r'^version="(.+?)"', script, re.M)[1]
        self.archive = self.runtime / f"ollama-{version}.tgz"
        checksum = hashlib.sha256(self.package.read_bytes()).hexdigest()
        self.script.write_text(re.sub(r'^sha="[0-9a-f]{64}"', f'sha="{checksum}"', script, flags=re.M))
        self.env = {"PATH": str(self.tools) + os.pathsep + os.defpath, "HOME": str(self.base),
                    "AIOS_OLLAMA_RUNTIME": str(self.runtime), "QA": str(self.base)}
        self.tool("uname", "echo Darwin arm64")
        self.tool("codesign", 'exit "${FAIL_SIGN:-0}"')
        self.tool("curl", r"""
resume=no
while [ "$#" -gt 0 ]; do
    case "$1" in
        --continue-at|-C) resume=yes; shift ;;
        -o|--output) out="$2"; shift ;;
    esac
    shift
done
echo "$resume" >> "$QA/requests"
case "${CASE:-}" in
    range) if [ "$resume" = yes ]; then exit 33; fi ;;
    stale) if [ "$resume" = yes ]; then printf '416'; exit 22; fi ;;
    interrupt) printf 'partial' > "$out"; exit 18 ;;
    broken) printf 'corrupt' > "$out"; exit 0 ;;
    pause)
        trap 'sleep 0.25; touch "$QA/finished"; exit 143' TERM
        touch "$QA/started"
        while :; do sleep 0.05; done ;;
esac
cp "$QA/fixture.tgz" "$out"
""")

    def tool(self, name, code):
        path = self.tools / name
        path.write_text("#!/bin/sh\nset -eu\n" + code + "\n")
        path.chmod(0o700)

    def install(self, command="install", **options):
        return subprocess.run(["bash", str(self.script), command], env={**self.env, **options},
                              text=True, capture_output=True, timeout=8)

    def test_unsupported_resume_falls_back_once(self):
        self.archive.write_bytes(b"partial")
        result = self.install(CASE="range")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / "requests").read_text().splitlines(), ["yes", "no"])
        self.assertTrue((self.runtime / "ollama/ollama").is_file())

    def test_http_416_recovers_stale_partial(self):
        self.archive.write_bytes(b"stale")
        result = self.install(CASE="stale")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / "requests").read_text().splitlines(), ["yes", "no"])

    def test_interrupted_download_can_resume(self):
        self.assertNotEqual(self.install(CASE="interrupt").returncode, 0)
        self.assertEqual(self.archive.read_bytes(), b"partial")
        self.assertNotEqual(self.install(AIOS_METERED="1").returncode, 0)
        self.assertEqual(len((self.base / "requests").read_text().splitlines()), 1)
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual((self.base / "requests").read_text().splitlines()[-1], "yes")

    def test_checksum_failure_never_installs_or_retains_bad_data(self):
        self.assertNotEqual(self.install(CASE="broken").returncode, 0)
        self.assertFalse(self.archive.exists())
        self.assertFalse((self.runtime / "ollama").exists())

    def test_failed_signature_cleans_only_own_staging_and_reuses_verified_archive(self):
        other = self.runtime / "unpack.another"
        other.mkdir()
        self.assertNotEqual(self.install(FAIL_SIGN="1").returncode, 0)
        self.assertEqual(list(self.runtime.glob("unpack.*")), [other])
        self.assertFalse((self.runtime / "ollama").exists())
        self.assertEqual(self.install(AIOS_OFFLINE="1").returncode, 0)
        self.assertEqual(len((self.base / "requests").read_text().splitlines()), 1)

    def test_pause_waits_until_downloader_releases_archive(self):
        proc = subprocess.Popen(["bash", str(self.script), "install"], env={**self.env, "CASE": "pause"},
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline and not (self.base / "started").exists():
                time.sleep(.025)
            self.assertTrue((self.base / "started").exists())
            proc.terminate()
            self.assertEqual(proc.wait(timeout=5), 130)
            self.assertTrue((self.base / "finished").exists(), "Retry could race the old downloader")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            if not (self.base / "finished").exists():
                time.sleep(.4)

    def test_invalid_runtime_never_executes_or_requests_a_download(self):
        parent = self.runtime / "ollama"
        binary = parent / "ollama"
        outside = self.base / "other"
        outside.mkdir()
        external = outside / "ollama"
        external.write_text('#!/bin/sh\ntouch "$QA/unexpected-run"\n')
        external.chmod(0o700)
        for case in ("directory", "file-parent", "linked-parent", "linked-binary", "broken-link", "nonexec"):
            with self.subTest(case=case):
                if case == "linked-parent":
                    parent.symlink_to(outside)
                elif case == "file-parent":
                    parent.write_bytes(b"keep")
                else:
                    parent.mkdir()
                    if case == "directory":
                        binary.mkdir()
                    elif case == "nonexec":
                        binary.write_bytes(b"keep")
                    else:
                        binary.symlink_to(external if case == "linked-binary" else self.base / "missing")
                try:
                    for command in ("install", "serve", "start"):
                        result = self.install(command)
                        self.assertEqual(result.returncode, 27, (case, command, result.stderr))
                    self.assertFalse((self.base / "requests").exists())
                    self.assertFalse((self.base / "unexpected-run").exists())
                finally:
                    if parent.is_symlink() or parent.is_file():
                        parent.unlink()
                    else:
                        shutil.rmtree(parent)

    def test_hardlinked_resume_does_not_modify_another_file(self):
        other = self.base / "keep.txt"
        other.write_bytes(b"keep")
        os.link(other, self.archive)
        result = self.install()
        self.assertEqual(result.returncode, 21, result.stderr)
        self.assertEqual(other.read_bytes(), b"keep")
        self.assertTrue(self.archive.samefile(other))
        self.assertFalse((self.base / "requests").exists())

    def test_rejects_archive_symlink_before_downloading(self):
        other = self.base / "keep.txt"
        other.write_bytes(b"keep")
        self.archive.symlink_to(other)
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual(other.read_bytes(), b"keep")
        self.assertFalse((self.base / "requests").exists())


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "requires macOS and Swift")
class NativeLifecycleTests(unittest.TestCase):
    def run_probe(self, *files):
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / "lifecycle"
            subprocess.run(["swiftc", *files, "-o", str(executable)], cwd=ROOT, check=True, timeout=120)
            isolated = {"HOME": tmp, "CFFIXED_USER_HOME": tmp, "TMPDIR": tmp + os.sep, "PATH": os.defpath}
            subprocess.run([str(executable)], env=isolated, cwd=tmp, check=True, timeout=20)

    def test_native_pause_and_shutdown(self):
        self.run_probe("macos/ModelSetup.swift", "macos/Service.swift", "tests/mac_setup_lifecycle.swift")

    def test_draft_recovery_is_in_memory_only(self):
        self.run_probe("macos/DraftRecovery.swift", "tests/mac_draft_recovery.swift")
