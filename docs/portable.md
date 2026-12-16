# AI OS on a portable drive

The prepared drive contains an installed Linux disk, QEMU, two local models, the Python workspace and its tests. Keep the AI OS folder together. It targets the Apple silicon Mac used to prepare it. The copied Python environment uses the Mac’s Homebrew Python 3.14 framework.

| Double-click | Use |
| --- | --- |
| **Start.command** | Run AI chat in a Chrome app window on the Mac. This starts a Python server and the local model service without starting Linux. |
| **Window.command** | Open the full Linux desktop in a Mac window. Changes persist. |
| **Desktop.command** | Open the same Linux desktop in the browser at [localhost](http://127.0.0.1:8790/). |
| **Test Desktop.command** | Try Linux changes in a disposable session. Local model relay is off. Save any results you need outside the guest before closing. |
| **Run Tests.command** | Check the source, viewer and portable disk with the VM stopped. |
| **Environment.command** | Open an activated Python shell in the project directory. |

Stop a running guest with Control+C in its launcher and wait for Linux to finish. Shut down the Python workspace and the project’s Ollama service before ejecting. Run `./scripts/local-ollama.sh stop` in the project to stop the service started from this folder. Eject the drive using Finder. Pulling it out during a write can damage the virtual disk and database. The portable disk contains private user data. Keep it private and backed up.

The installed disk is `.runtime/alpine/workspace.qcow2`. It expands with use up to the virtual disk capacity. The launcher refuses a missing or ambiguous portable disk. The Apple Virtualization experiment expects a raw disk, so use the QEMU launchers for portable installations. Test mode reads the external base and writes to a temporary overlay on the Mac. This leaves the installed guest unchanged. The short-lived control pipes also live on the Mac because exFAT cannot store them. The model service keeps its local identity on the Mac.

## Moving an encrypted workspace

Version 0.9 requires the [matching workspace key](vault.md). Direct Mac chat stores the private key on the Mac by default. Back it up privately before changing computers. In Linux, the database and the key live in different folders inside the same guest disk. Encrypt the drive too.

## Test new code against an installed portable disk

From an updated Mac checkout with its own installed QEMU, boot assets and browser viewer, point the test launcher at the portable AI OS folder. Choose a trusted disk with its desktop stopped. Keep the drive connected until shutdown.

```sh
./Test\ Desktop.command --test-drive "/Volumes/My Drive/AI OS" --lean
```

The launcher takes the portable installation lock and reads its disk and optional Chrome image. It uses the current checkout’s desktop overlay, web app, backend and boot tools. Guest writes go to a temporary overlay on the Mac. Test mode disables the host model relay. Stop with Control+C to discard guest changes. This command leaves the installed portable build untouched.

## Google Chrome on Linux

The prepared SSD includes Google Chrome for ARM64 on a separate read-only disk. Launch it from the second dock icon or the Applications menu. Chromium remains available and continues to host AI OS Chat. Google's [Linux requirements](https://support.google.com/chrome/answer/95346) list Debian and Ubuntu among the supported distributions. This Alpine preview supplies private Debian libraries to the Chrome process. It keeps the sandbox enabled.

An ordinary source checkout excludes the browser disk, model weights, and user files. To build the Chrome disk on an installed Mac VM, stop Linux, then run `python3 -B vm/chrome.py`. This downloads Google and Debian packages and checks them against the pinned digests. Chrome cannot update its own read-only disk. Update the pins against signed Google and Debian indexes before rebuilding for a new release. If a package has been retired, the build fails rather than accepting an unverified replacement. Without the Chrome disk the guest still offers Chromium.
