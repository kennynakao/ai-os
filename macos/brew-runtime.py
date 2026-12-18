"""Make a relocatable local runtime from Homebrew's Python 3.14 framework."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def dependencies(binary):
    return [line.strip().split(" (compatibility")[0]
            for line in run("otool", "-L", binary).splitlines()[1:]]


def relocate(binary, lib):
    args = []
    deps = dependencies(binary)
    if binary.suffix == ".dylib":
        args.extend(["-id", "@loader_path/" + binary.name])
        deps = deps[1:]
    for old in deps:
        if old.startswith(("/usr/lib/", "/System/Library/")):
            continue
        name = Path(old).name
        dest = lib / ("libpython3.14.dylib" if name == "Python" else name)
        if not dest.exists():
            raise ValueError(f"Unexpected dependency: {old}")
        args.extend(["-change", old, "@loader_path/" + os.path.relpath(dest, binary.parent)])
    if args:
        binary.chmod(0o755)
        run("codesign", "--remove-signature", binary)
        run("install_name_tool", *args, binary)
        run("codesign", "--sign", "-", binary)
    run("codesign", "--verify", "--strict", binary)


def package(root):
    brew = Path(run("brew", "--prefix")) / "opt"
    framework = brew / "python@3.14/Frameworks/Python.framework/Versions/3.14"
    lib = root / "lib"
    python = root / "bin/python3"
    python.parent.mkdir()
    shutil.copy(framework / "Resources/Python.app/Contents/MacOS/Python", python)
    shutil.copytree(framework / "lib/python3.14", lib / "python3.14", copy_function=shutil.copy,
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc", "test",
                                                   "sitecustomize.py", "build-details.json", "config-3.14-darwin", "ensurepip", ".DS_Store"))
    shutil.copy(framework / "Python", lib / "libpython3.14.dylib")
    notices = root / "Licenses"
    notices.mkdir()
    for formula, names, license in [
        ("mpdecimal", ["libmpdec.4.dylib"], "COPYRIGHT.txt"),
        ("openssl@4", ["libcrypto.4.dylib", "libssl.4.dylib"], "LICENSE.txt"),
        ("sqlite", ["libsqlite3.dylib"], "README.txt"),
        ("xz", ["liblzma.5.dylib"], "COPYING.0BSD"),
        ("zstd", ["libzstd.1.dylib"], "LICENSE"),
    ]:
        for name in names:
            shutil.copy(brew / formula / "lib" / name, lib / name)
        shutil.copy(brew / formula / license, notices / (formula + ".txt"))
    for binary in [python, *lib.glob("*.dylib"), *lib.rglob("*.so")]:
        relocate(binary, lib)
    run(python, "-IB", "-c", """
import ctypes, sqlite3, ssl, zlib, lzma, decimal, multiprocessing, http.server, sys
from pathlib import Path
assert Path(sys.prefix).resolve() == Path(sys.executable).resolve().parents[1], sys.path
assert all(Path(sys.prefix) in Path(p).parents for p in sys.path), sys.path
""")


if __name__ == "__main__":
    dest = Path(sys.argv[1]).resolve()
    if dest.exists():
        sys.exit("Choose a new runtime directory.")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        runtime = Path(tmp) / "Runtime"
        runtime.mkdir()
        package(runtime)
        runtime.rename(dest)
