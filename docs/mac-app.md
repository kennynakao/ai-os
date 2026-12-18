# AI OS for macOS

## Install

The disk image is for Apple silicon with macOS 26 or later. It contains the workspace, its Python interpreter, encryption library, fonts and local web assets. The app uses an AppKit window and WebKit. No terminal, Docker daemon or Linux virtual machine is needed to open it.

1. [Download the Mac installer](https://github.com/kennynakao/ai-os/releases/download/v0.9.7/AI-OS-Mac-0.9.7-arm64.dmg). The [release page](https://github.com/kennynakao/ai-os/releases/tag/v0.9.7) includes a SHA-256 checksum.
2. Open the image, drag **AI OS** into **Applications**, eject the disk and open the app. Keep an older companion launcher in its own folder if you have one.
3. Grant Documents access if you want Agent files there. The first launch may take a minute. Import a text file and try **File search** immediately. For local chat, choose **Set up a model** and follow the two steps below.

This preview has an ad-hoc signature. It lacks a Developer ID signature and Apple notarization. macOS can block a downloaded copy. Use the local build below in that case.

Before replacing an older copy, quit it and back up both the **data** and **keys** folders listed below. After you install a skill, 0.9.3 cannot read the workspace until you remove all skills using 0.9.4 or later.

## Find your way around

Use the sidebar button in a wide window to switch between labels and icons. Press **⌘K** to find a chat, file, action or model. Try typing **Codex CLI** or **Claude Code CLI** and pressing Return. Your draft stays in place. A provider appears here when the app detects its CLI and **Ask before cloud** is enabled. To check your account, go to **Settings** and select **Check sign-in**.

If you scroll up while the model writes, select **Jump to latest** to return to the newest message. Click **Skills** beside the model name to switch between regular chat, built-in modes and installed skills.

If a request fails, **Try another model** appears when another chat model is available. Choose one to prepare an editable draft. Missing files stay marked until you remove them. Reattach any image. Nothing goes to another provider unless you send and approve a new request.

If the personal workspace service stops unexpectedly, check **File → Review Recovered Drafts** for any text recovered from the window. Copy it before quitting. Recovery stays in memory and does not include attachments or images.

## Install a skill

Select **Install a skill** on the home screen or in **Skills** beside the model picker. Paste a public GitHub repository, skill folder, a file link ending in `SKILL.md`, or a raw GitHub link. Press **Preview**. For a collection, filter the list and choose an entry. Review the complete instructions and source, then select **Install skill**. No Git or GitHub login is required. Use **Paste text instead** for private instructions. Start with a heading such as `# Plain English` to give them a name.

Installing saves the reviewed copy to the encrypted workspace. **Use in chat** activates it for that draft. Check the name in the composer before sending. Choose **Direct** to stop using it, or **Manage skills → Details → Remove** to delete it. An updated upstream file requires a fresh preview. Identical contents share a single entry.

Each skill is text only. The installer reads up to 64 KiB, with room for 64 installed skills. It skips scripts, companion files and tool permissions. Some skills require those extras and will be incomplete here. A repository lookup lists up to 200 matches. If a collection is too large, rate-limited or on a branch whose name includes a slash, try a direct file link or paste the text. Importing contacts GitHub only when you preview a link.

The instructions travel with your question to the selected chat model. They count toward the local input budget of 3,000 or 8,000 characters. Paste a shorter version if needed. File search and Agent actions work independently of skills. Auto can suggest a cloud provider if you enabled **Ask before cloud**. Review the full outgoing message before approving. Names and source links appear in the library, so avoid sensitive headings or filenames.

## Set up a local model

1. In your personal Mac window, open the model library and choose **Set up Ollama**. If Ollama is already running, skip this step. Confirm opening an existing Ollama app or downloading the private engine (about 194 MB). The private install checks the pinned archive and signature. **Pause** retains a partial download for a retry.
2. Check the suggested model size and select **Download model**. You can also choose another model in the library. Follow the progress in Activity, then choose **Return to chat**. If stopped, retry from the library.

The private engine stores its models under `~/Library/Application Support/AI OS/Local Models` and stops when you quit. Use **Set up Ollama** to restart it. A separate Ollama app keeps its own model storage and lifecycle.

## Ask about text, PDFs and images

- Highlight text in another app and press **Control–Option–A** with AI OS running. The [shortcut guide](../macos/SHORTCUT.md) explains Accessibility permission, alternative keys, the Services menu and how to turn it off. AI OS opens a review without sending anything.
- If you're already editing something, choose **Review selection** in Chat when you're ready. Up to four selections can wait in memory, including ones still loading. Review them before you reload the window or quit. Quick actions asks before replacing a saved skill in your draft.
- Select the paperclip and **Read PDF or image text**. PDFKit reads selectable text. Vision runs on pages without selectable text and on PNG, JPEG and HEIC images. Check the preview before **Save & attach text**. Import workflows may run. Only extracted text goes into the workspace. Use a single file up to 50 MiB, 100 PDF pages and 250,000 UTF-8 bytes of extracted text. This feature is available in the personal Mac window.
- For visual questions, paste or drop a PNG or JPEG in the chat box, or use **Attach image**. Choose an installed model labelled **Vision** to keep it local. One still PNG or JPEG up to 4 MiB and 4096 × 4096 pixels goes to local Ollama for this turn. The original image is omitted from chat history. Auto and File search do not accept image input. The separate CLI options require cloud approval.
- Press **⌘K** for workspace search. For selected documents, use **File search**. A result marked **Partial match** may contain the terms on different lines. For example, `24 Wh` and `32 GB` do not establish a match for `24 GB`.

## Try verified file actions

Open **File actions** on the home screen. **New folder** works in an empty Agent folder. To test copying, place a disposable `notes.txt` in the folder shown, click **Copy**, and review the draft. Propose the step, check both paths, then choose **Allow copy**. A completed verification shows the byte count and SHA-256 digest. If the destination exists, the copy stops. Changes to an existing source after a prior read can also block an edit. Canceling a later step keeps earlier approved work.

## CLI reply speed

Choose **Codex CLI** and send a short Direct question. Review the prompt. **Quick reply** is checked for up to 512 characters of plain text when using the default CLI model. It uses a compact chat guide, skips project context, and asks for low reasoning effort. Uncheck it for standard reasoning, especially for complex questions. Files, images, skills and pinned models keep normal settings. Both modes require **Send once** and carry the same account limits.

Progress starts when you approve. The status shows sign-in, connection and response time. AI OS checks for installed CLIs independently of Ollama when you select a CLI directly. With **Settings → Stream responses** on, Claude Code can show text as it arrives. Codex CLI reports whole messages. When **Finishing** appears, the text is still provisional. AI OS saves a completed reply after checking the final message and the process exit. If you use Auto and a draft exceeds the local limit of 8,000 characters, the model picker shows the proposed cloud destination when one is available. A quota error still requires waiting for the provider to reset the account limit or choosing a different model and approving a new request.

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

[Download the 0.9.7 source ZIP](https://github.com/kennynakao/ai-os/archive/refs/tags/v0.9.7.zip) and extract it, or check out the `v0.9.7` tag.

For the tested Apple silicon build, install Apple's command line tools and Homebrew, then run `brew install python@3.14 openssl@3`. This branch's runtime packager expects the Homebrew Python 3.14 framework and its specific library dependencies. An unexpected library makes the build stop. Open **macos/Build AI OS.command** or run these commands from the repository root.

```sh
./macos/build.sh
./macos/test-dmg.sh
open dist/AI-OS.dmg
```

The build uses the included 1024-pixel artwork and macOS icon tools. To regenerate the artwork, run `python3 macos/art/render.py` first in a development environment with NumPy and Pillow.

The build stages a clean standard library, copies its licenses and dependencies, rewrites local library references, checks encryption support and verifies the signature. It produces `dist/AI-OS.dmg` and `dist/AI-OS.zip`. The smoke test mounts the disk, copies it to a temporary directory and checks a separate workspace, selection review and Monitor. Pass `--container` to also start the persistent example. For development you can point `AIOS_PYTHON_RUNTIME` at a clean relocatable runtime or choose `AIOS_EXTERNAL_PYTHON=1` for a smaller build requiring Python on the destination. The DMG verification script expects the full bundled runtime.

## Verification and follow-ups

Run `./"Run Tests.command"` for offline regression tests. The [stress report](stress-macos.md) distinguishes simultaneous local requests, mock CLI processes and workflow outputs. An optional live check sends a synthetic four-stripe image through the reviewed engine with the selected signed-in CLI. It consumes account quota. Only use it when you intend to send that test card.

```sh
python3 -B scripts/check_cli_vision.py codex-cli --send-test-card
python3 -B scripts/check_cli_vision.py claude-cli --send-test-card
```

Good next improvements are encrypted recovery of unsent text drafts, a visible image metadata removal option before review, and a simpler sign-in check for CLI accounts. Pending image drafts should remain ephemeral by default.
