#!/bin/bash
# Build a private, relocatable ARM64 emulator from official Homebrew bottles.
# No Homebrew installation, sudo or changes outside this checkout.
set -eu
umask 077
cd "$(dirname "$0")/.."
exec python3 - <<'PY'
import concurrent.futures
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile

base = Path('.runtime/qemu').resolve()
cache = base / 'downloads'
program = base / 'bin/qemu-system-aarch64'
if platform.system() != 'Darwin' or platform.machine() != 'arm64':
    raise SystemExit('This setup helper targets Apple Silicon Macs.')
if int(platform.mac_ver()[0].split('.')[0]) < 26:
    raise SystemExit('These pinned bottles require macOS 26 or later.')
for tool in ('curl', 'otool', 'install_name_tool', 'codesign'):
    if not shutil.which(tool):
        raise SystemExit(f'Missing {tool}. Install Apple Command Line Tools first.')
# formulae.brew.sh/api/formula/*.json, bottle.stable.files.arm64_tahoe
# GHCR repository suffix, upstream version and SHA-256. The digest pins the build.
bottles = """
capstone 5.0.9 136ef83fb2c78de33a0500d8e9d3628eb1db37d4ef00496e8027e00a5918eb33
dtc 1.8.1 c85117d5237ea464866d8712ff9fc264a1701eca34d9d470d720a935c79f61ba
gettext 1.0 3af5392939e50a6ef73e42799fc3ead6ef72fe0040c0a45183d04a4008306d6a
glib 2.90.2 4ead3a7743d291c1ce010e9033b528c687b31035d6b737ec4df5ca2d20b63d0e
gmp 6.3.0 fa46330de5d003bd9294ae042c8f4ae0a51bcb8c57de2c94c073ff4a7ffa10c3
gnutls 3.8.14 5509d03e9fe545ff0848d3a5ee1c23a2e6ae077e6755cd0b04cca4b2d15b7872
jpeg-turbo 3.2.1 d11374b84a9782d88a6f33409c564e92e172a3fb8658eb09aa297063c8271e61
libidn2 2.3.8 f8f1b459f15a4ac11d2dce786a9140509782227b7d499cbdf3a1279dd325d90b
libpng 1.6.59 de1c24778cb63a442682c1e6a391560662046a68c2f0c207ecb4abbc81e98cff
libslirp 4.9.8 9e791fd4060dc2788a3da7f205d2b79fb10f9c5fa42b828345e77226e2d638e8
libssh 0.12.2 37a64163e5cc0960e54354c4159aa32d1f89cab7f2c338d5efe202ecbc1d41a2
libtasn1 4.21.0 ae01713eec0bd922b903ed2bf514dc085ec3108636c4ead84614b23a2c33f267
libunistring 1.5 b803434415743b204ffc6bc5415ebfceeaf3dbcb86c0c4ea8a6fc63d2a04f441
libusb 1.0.30 184daaa6108f0a56eb72c58cc4124dbbb0b54a655632dffdf8334569d71e2a34
lzo 2.10 9863be33af38858d028657bdfbceaff00465b23a9857ce6ed93e2ad24f6adbd8
ncurses 6.6 b43443ba3c3c8728e79413c7c3fed4a0eb293bd77c8492c1ec4c5d05233a97f1
nettle 4.0 ba11eb261bc502c28c9cd695f8354306d0a31cb1e55c3d3f1568e051293a0f10
openssl/4 4.1.1 6d57611572fb35a691f9ed59e1b1c40901e5db16b7db2d644b69803583444959
p11-kit 0.26.6 9ed312a272c9972e1122b0957e63e944d2875d38bec6c865cc9248114487d2cc
pcre2 10.49 475d36ffae1f472554eac1fd96ca3ead3840c3d8fd2d34b257d2d7c4c1e5a17f
pixman 0.46.4 2b011051909d7f9ad432a76d32c0490f796ad545f7acbd6445356024f0c712e5
qemu 11.1.4 f288c8a57e8e61489ac070239fa96c470c19c932c0f26c186bb9be6a29ec67ea
snappy 1.3.1 11f6a15644bc2dece119e6d0cf912e702ed5355ec706409a57bb8d482ff022b0
vde 2.3.3 7d38316ce1948eb727d590d88e81fb5c74f2ae4f0dcd9b7161266a4af1ff2e3b
zstd 1.6.0 406c93bb4ed7d09e857ba4d00e30fb72c2f6e7d610bd5e888a498b9269c957c4
""".strip()
# This pinned release stores qemu-img and qemu-system-aarch64 at the front
# of its tar stream. Check the exact compressed range before reading it.
# We boot a kernel directly, so other architectures and UEFI images are unused.
prefix_size = 9175040
prefix_sha = 'e70b71973145297f8696b821e4706c49ad8340b7ef57d7f25a755fb7ca6a45be'
keymap_sha = '52cf4c523e686078699ed58761c7e1443080305237a5f67a3716832570c5c8e5'
version = sha256((bottles + prefix_sha + keymap_sha).encode()).hexdigest()
marker = base / '.ready'
if marker.exists() and marker.read_text().strip() == version and program.is_file():
    subprocess.run([str(program), '--version'], check=True)
    raise SystemExit()
cache.mkdir(parents=True, exist_ok=True)


def checksum(path):
    digest = sha256()
    with path.open('rb') as fp:
        for chunk in iter(lambda: fp.read(2**20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(row):
    repo, _, digest = row.split()
    name = repo.replace('/', '@')
    path = cache / (name + '.tgz')
    expected = prefix_sha if repo == 'qemu' else digest
    if path.is_file() and checksum(path) == expected:
        return path
    common = ['curl', '-qfsSL', '--proto', '=https', '--connect-timeout', '30',
              '--retry', '3', '--retry-delay', '2']
    # Public GHCR pull. No user account, personal token or Homebrew cache.
    info = subprocess.check_output(common + ['--max-time', '90',
        f'https://ghcr.io/token?service=ghcr.io&scope=repository:homebrew/core/{repo}:pull'])
    token = json.loads(info)['token']
    if not isinstance(token, str) or not token.isascii() or not token.isprintable():
        raise RuntimeError(f'Unexpected registry response for {name}')
    tmp = path.with_suffix('.part')
    print(f'Downloading {name} …', flush=True)
    transfer = (['--range', f'0-{prefix_size-1}', '--max-filesize', str(prefix_size)]
                if repo == 'qemu' else ['--continue-at', '-'])
    subprocess.run(common + transfer + ['--max-time', '1200', '--header', '@-',
                   '--output', str(tmp), f'https://ghcr.io/v2/homebrew/core/{repo}/blobs/sha256:{digest}'],
                   input=f'Authorization: Bearer {token}\n'.encode(), check=True)
    if checksum(tmp) != expected:
        tmp.unlink()
        raise RuntimeError(f'Failed SHA-256 verification for {name}')
    tmp.replace(path)
    return path


def extract(archive, dest):
    # Only copy regular files and local library aliases, never install package scripts.
    with tarfile.open(archive, 'r:gz') as tar:
        for member in tar:
            parts = Path(member.name).parts
            if len(parts) < 3 or '..' in parts or parts[0] != archive.stem:
                continue
            rel = Path(*parts[2:])
            if archive.stem == 'qemu':
                if str(rel) not in ('bin/qemu-system-aarch64', 'bin/qemu-img'):
                    continue
            elif len(rel.parts) != 2 or rel.parts[0] != 'lib' or rel.suffix != '.dylib':
                continue
            out = dest / rel
            if member.issym() and rel.parts[0] == 'lib':
                alias = Path(member.linkname)
                if len(alias.parts) == 1 and alias.suffix == '.dylib':
                    out.symlink_to(alias)
            elif member.isfile():
                out.parent.mkdir(exist_ok=True, parents=True)
                with tar.extractfile(member) as src, out.open('xb') as fp:
                    shutil.copyfileobj(src, fp)
                out.chmod(0o755)
                if archive.stem == 'qemu':
                    subprocess.run(['codesign', '--verify', '--strict', str(out)], check=True)
                    if out.name == 'qemu-system-aarch64':
                        break


def dependencies(binary):
    lines = subprocess.check_output(['otool', '-L', str(binary)], text=True).splitlines()
    for line in lines[1:]:
        ref = line.strip().split(' (compatibility version')[0]
        if not ref.startswith(('/usr/lib/', '/System/Library/')):
            yield ref


def relocate(dest):
    todo = list((dest / 'bin').iterdir())
    used = set()
    while todo:
        binary = todo.pop().resolve(strict=True)
        if binary in used:
            continue
        used.add(binary)
        cmd = ['install_name_tool']
        if binary.suffix == '.dylib':
            cmd += ['-id', '@rpath/' + binary.name]
        for ref in dependencies(binary):
            candidate = dest / 'lib' / Path(ref).name
            if not candidate.exists():
                raise RuntimeError(f'{binary.name} requires {ref}')
            target = candidate.resolve(strict=True)
            if target == binary:
                continue
            todo.append(target)
            cmd += ['-change', ref, '@loader_path/../lib/' + target.name]
        if len(cmd) > 1:
            subprocess.run(cmd + [str(binary)], check=True, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        # Relocation invalidates the bottle's old code signature.
        subprocess.run(['codesign', '--force', '--sign', '-', str(binary)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(['codesign', '--verify', '--strict', str(binary)], check=True)
    for item in (dest / 'lib').iterdir():
        if item not in used:
            item.unlink()


with concurrent.futures.ThreadPoolExecutor(5) as pool:
    packages = list(pool.map(fetch, sorted(bottles.splitlines(), key=lambda x: not x.startswith('qemu '))))
with tempfile.TemporaryDirectory(prefix='prepare-', dir=base) as tmp:
    stage = Path(tmp)
    for folder in ('lib', 'bin', 'share'):
        (stage / folder).mkdir()
    for package in packages:
        extract(package, stage)
    keymap = stage / 'share/qemu/keymaps/en-us'
    keymap.parent.mkdir(parents=True)
    subprocess.run(['curl', '-qfsSL', '--proto', '=https', '--retry', '3', '--max-time', '90',
                    'https://raw.githubusercontent.com/qemu/qemu/v11.1.4/pc-bios/keymaps/en-us',
                    '--output', str(keymap)], check=True)
    if checksum(keymap) != keymap_sha:
        raise SystemExit('Keymap SHA-256 check failed.')
    relocate(stage)
    executable = str(stage/'bin/qemu-system-aarch64')
    subprocess.run([executable, '--version'], check=True)
    if 'tcg' not in subprocess.check_output([executable, '-accel', 'help'], text=True):
        raise SystemExit('Missing the TCG execution engine.')
    for folder in ('lib', 'share', 'bin'):
        target = base / folder
        if target.exists():
            target.rename(stage / ('old-' + folder))
        (stage / folder).rename(target)
    marker.write_text(version + '\n')
for package in packages:
    package.unlink()
print(f'Ready: {program}')
PY
