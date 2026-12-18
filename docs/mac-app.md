# AI OS for macOS

## Install

The disk image is for Apple silicon with macOS 26 or later. It contains the workspace, its Python interpreter, encryption library, fonts and local web assets. The app uses an AppKit window and WebKit. No terminal, Docker daemon or Linux virtual machine is needed to open it.

1. [Download this branch](https://github.com/kennynakao/ai-os/archive/refs/heads/feature/macos-app.zip), unzip it and follow [Build from source](#build-from-source) to make a local disk image. If you already have the disk image, skip to step 2.
2. Open the image, drag **AI OS** into **Applications**, eject the disk and open the app. Keep an older companion launcher in its own folder if you have one.
3. Grant Documents access if you want Agent files there. The first launch may take a minute. Import a text file and try **File search** immediately. For local generation, start Ollama and install a model. The native app leaves large model downloads to you.

This preview has an ad-hoc signature. It lacks a Developer ID signature and Apple notarization. macOS can block a downloaded copy. Use the local build below in that case.

## Try the example

Open Docker Desktop once to finish its setup. Then choose **File → Open Example Container** (⌘2). The first build needs network access to pull a pinned Python base image. The example opens in a second window.

- Press **⌘K**, search for **Aster**, then open **Welcome to AI OS.md**. The note contains a Friday milestone. You can try **File search** without downloading any weights.
- Return to the personal workspace with **⌘1**. Drag up to four UTF-8 text files onto the app icon or press **⌘O** for a preview. Each file can be up to 250,000 bytes. **File → Ask AI OS About Copied Text** reads up to 6,000 characters on demand. These actions open the personal workspace for review. You decide what to import and send.
- Quitting the app leaves the example running. Choose **File → Stop Example Container** or run `./macos/container/launch.sh stop` to stop it and keep its data. Reopen it with ⌘2. A rebuild can change the loopback port.

The example uses the local Docker daemon, a non-root user, a read-only application filesystem and a port published on 127.0.0.1. The project is `ai-os-mac-example`. It uses separate Docker volumes for workspace data, keys and working files. It does not mount home directories, host CLI accounts or the Docker socket. Keep the Docker network private. A process on the host or a container on that bridge can reach the service. For optional local models it uses `host.docker.internal:11434` when reachable. Avoid exposing Ollama on a public network.

## What runs where

The Mac window shares chat, model selection, context, search, file imports and exports, activity, workflows, local Agent tools, and Monitor with the web workspace. The Mac service runs as your local account. Use trusted CLI installations. Browser Agent actions need Chrome or Chromium on that host. Linux desktop operations need the [Xfce guest](desktop.md). The Docker example is a workspace service and does not include a graphical desktop, Chrome or preconfigured provider accounts. Host hardware sensors and available tools vary by environment.

[CLI image review and account checks](../README.md#cloud-chat-without-api-keys) are available in the Mac window. The app checks for a signed Claude Desktop CLI if no explicit Claude override is set. If a provider refuses its default model, update its CLI or set the corresponding model override before launch. A rate limit requires waiting for the account to reset. No API retry occurs.

## Data and recovery

This is a separate profile. Quit before making backups. Preserve both `~/Library/Application Support/AI OS/data` and the matching `keys` folder under the same parent. **File → Show Mac Agent Folder in Finder** opens the plaintext working files under `~/Documents/AI OS Agent` or the fallback `~/AI OS Agent`. Choose a private, non-synced location via `AIOS_AGENT_ROOT` if your Documents folder syncs. Back up those files separately. The [vault guide](vault.md) describes recovery limits.

Closing a window keeps its session until you quit. Save drafts before quitting, stopping a service or retrying a failed connection. To uninstall, quit and remove the app bundle. Your profile and Docker volumes remain. Avoid deleting either key store until you have verified a backup.

## Build from source

For the tested Apple silicon build, install Apple's command line tools and Homebrew, then run `brew install python@3.14 openssl@3`. This branch's runtime packager expects the Homebrew Python 3.14 framework and its specific library dependencies. An unexpected library makes the build stop. Open **macos/Build AI OS.command** or run these commands from the repository root.

```sh
./macos/build.sh
./macos/test-dmg.sh
open dist/AI-OS.dmg
```

The build uses the included compact artwork and macOS icon tools. For a full-resolution 1024-pixel render, run `python3 macos/art/render.py` first in a development environment with NumPy and Pillow.

The build stages a clean standard library, copies its licenses and dependencies, rewrites local library references, checks encryption support and verifies the signature. It produces `dist/AI-OS.dmg` and `dist/AI-OS.zip`. The smoke test mounts the disk, copies it to a temporary directory and checks a separate workspace, selection review and Monitor. Pass `--container` to also start the persistent example. For development you can point `AIOS_PYTHON_RUNTIME` at a clean relocatable runtime or choose `AIOS_EXTERNAL_PYTHON=1` for a smaller build requiring Python on the destination.

## Verification and follow-ups

Run `./"Run Tests.command"` for offline regression tests. The [stress report](stress-macos.md) distinguishes simultaneous local requests, mock CLI processes and workflow outputs. An optional live check sends a synthetic four-stripe image through the reviewed engine with the selected signed-in CLI. It consumes account quota. Only use it when you intend to send that test card.

```sh
python3 -B scripts/check_cli_vision.py codex-cli --send-test-card
python3 -B scripts/check_cli_vision.py claude-cli --send-test-card
```

Good next improvements are encrypted recovery of unsent text drafts, a visible image metadata removal option before review, and a single guided setup screen for missing local models and CLI sign-in. Pending image drafts should remain ephemeral by default.
