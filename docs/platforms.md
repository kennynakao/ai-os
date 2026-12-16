# Running the encrypted workspace

The Python service and the complete Linux desktop have different requirements. Start with the service if you only need local chat, context, files or workflows. The desktop launcher also needs a supported graphical VM and the matching guest image.

| Environment | How to start | Coverage |
| --- | --- | --- |
| Apple silicon Mac | Start.command for the service or Launch-Workspace.command for the Linux desktop | macOS service and the Alpine guest were tested. |
| Intel Mac | Use the service commands below with an Intel OpenSSL build. | The ARM64 desktop launcher targets Apple silicon. Intel Mac service testing is pending. |
| Linux | Use the service commands below. | The ARM64 Alpine guest was tested. Other distributions and architectures need local checks. |
| Windows | Run the service inside a WSL2 Linux distribution using its Linux home directory. | WSL2 testing is pending. Native Windows startup stops because private key permissions, locking and safe directory access rely on POSIX APIs. |

The model can operate the desktop only inside the designated Linux guest. A Python virtual environment isolates packages. It provides no operating system boundary for untrusted code. See [desktop actions](desktop-actions-runtime.md).

## Check a local installation

Use a supported release of Python 3 with the standard library modules ctypes, sqlite3 and venv. The code targets Python 3.9 or newer. Use a maintained Python release for deployment. Install a compatible build of OpenSSL 3.5 or later, major version 3 or 4, with ML-KEM-768, private seed support and AES-256-GCM enabled. An OpenSSL command on PATH alone does not verify the shared library loaded by Python.

Run these commands from the repository root. The first two create an isolated environment without downloading any packages.

~~~sh
python3 -m venv --without-pip .venv
. .venv/bin/activate
python -B -m system.pqcrypto
python -B -m system --port 8765
~~~

The check prints the selected library version after verifying key generation, seed import, encapsulation, decapsulation, encryption, successful decryption and rejection of a modified tag. It uses disposable values and never opens your workspace. If it fails, fix the library or platform before starting the service. The service keeps its encrypted format even if no working provider is installed.

Open [the local workspace](http://127.0.0.1:8765/). Local inference needs a running, reachable Ollama service and a compatible model. Keep the service on loopback. Before opening an existing installation, follow [the migration and key recovery instructions](vault.md). Use a filesystem that supports advisory locks, durable atomic replacement, file ownership, private modes and hard links. On Windows, keep the application data and keys in the Linux filesystem under your home folder. Avoid shared Windows drive mounts for the vault.

### Selecting OpenSSL

On macOS the service checks Homebrew locations under /opt/homebrew and /usr/local, then MacPorts under /opt/local. On Linux it tries libcrypto.so.3 and libcrypto.so.4 using the system loader. To use a custom build, set AIOS_LIBCRYPTO to the absolute filename of its trusted shared library. This path loads native process code. Use an administrator-managed location outside directories writable by the model. An explicit path that fails to load stops the check.

~~~sh
export AIOS_LIBCRYPTO=/opt/openssl/lib/libcrypto.so.3
python3 -B -m system.pqcrypto
~~~

## Reproduce the provider checks

The regular offline tests include an ML-KEM-768 key generation check against NIST ACVP case 26 and an AES-256-GCM known-answer test. The optional batch compares all 25 ML-KEM-768 key generation cases and all 10 decapsulation cases from the pinned NIST sample files. The latter supply expanded keys, so a test adapter loads those keys directly into OpenSSL while retaining the same decapsulation call. Neither the application nor its tests fetch these files automatically.

~~~sh
export AIOS_ACVP_DIR="$(mktemp -d)"
base=https://raw.githubusercontent.com/usnistgov/ACVP-Server/c719d09ba78c58c8a2083f0967c23fafb2e088bc/gen-val/json-files
for mode in keyGen encapDecap; do
    name="ML-KEM-$mode-FIPS203"
    curl -fsSL "$base/$name/internalProjection.json" -o "$AIOS_ACVP_DIR/$name.json" || exit 1
done
python3 -B -m unittest discover -s tests -p 'test_portability.py' -v
~~~

The test checks the SHA-256 digest of each file before using it. These samples check interoperability with the published test values. The application has no FIPS certificate or independent security audit.

For background, see [OpenSSL ML-KEM support](https://docs.openssl.org/3.5/man7/EVP_PKEY-ML-KEM/), [NIST ACVP sample files](https://github.com/usnistgov/ACVP-Server/tree/c719d09ba78c58c8a2083f0967c23fafb2e088bc/gen-val/json-files) and [Microsoft's WSL filesystem guidance](https://learn.microsoft.com/en-us/windows/wsl/filesystems).
