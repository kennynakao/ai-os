# AI OS for Mac

<img src="macos/art/AIOS.png" width="112" alt="A luminous blue folded ring" align="right">

**[Download AI OS for Mac 0.9.7](https://github.com/kennynakao/ai-os/releases/download/v0.9.7/AI-OS-Mac-0.9.7-arm64.dmg)** · [Release notes and checksum](https://github.com/kennynakao/ai-os/releases/tag/v0.9.7) · [Setup and troubleshooting](docs/mac-app.md)

For Apple silicon with macOS 26 or later. Open the DMG, drag **AI OS** to **Applications**, eject the disk and open AI OS. If you're upgrading, [back up your workspace and matching key](docs/vault.md#before-upgrading) first.

This preview bundles Python and OpenSSL. It is locally signed and has no Apple notarization. If macOS blocks the download, [build from source](docs/mac-app.md#build-from-source).

Try **File → Open Example Container** (⌘2) with Docker Desktop, then press **⌘K** and search for **Aster**. Return to your own workspace with **⌘1**. Docker is optional for the main app.

## New in 0.9.7

- Press **⌘K**, type a model name like **Codex CLI**, then press Return. The draft stays editable. If you attached an image, only compatible models appear.
- **Jump to latest** gets you back to the newest reply in a long chat. **Finishing** means the app is checking a CLI reply before saving it.
- Auto shows the proposed cloud provider as your draft crosses the local input limit. Cloud requests still require your approval.
- File selections and Quick actions stay with the chat you opened them from. A removed skill stays marked until you choose a replacement.
- Setup preserves a custom model name while downloads run. The Mac app also handles reopening during shutdown.

## New in 0.9.6

- The sidebar shows labels in wide windows. Collapse it to keep more room for chat. **Skills** is beside the model picker.
- **Try another model** restores a failed question as a draft. Review it before sending. Switching never uses a second account automatically.
- Paste or drop a screenshot into chat, then pick a compatible model. An image goes to the model only when you send the message and approve any cloud request.
- CLI errors appear sooner. Chat keeps the final answer separate from progress messages.
- Interrupted Ollama downloads can recover from a rejected resume. Search finds relevant passages in long documents even with a writing skill selected.

## New in 0.9.5

Short, text-only Direct questions to the default **Codex CLI** offer **Quick reply** in the approval window. Leave it on for compact chat instructions and low reasoning effort. Turn it off for the usual coding instructions and reasoning settings. The account and model stay the same. This option does not request a priority billing tier.

The chat shows time since approval and the current stage. With streaming enabled, Claude Code can return text in pieces. Codex CLI sends complete messages. The app displays available text while the CLI finishes, and only saves a reply after a successful exit and valid terminal event. Connection and model delays still affect response time.

## New in 0.9.4

- **Install a skill** on the home screen accepts a public GitHub repository, folder, or `SKILL.md` link. Choose a skill, review the text, then click **Install skill**. You can also paste instructions offline. **Use in chat** selects the skill. Choose **Direct** to stop using it.
- **Set up a model** opens guided Ollama setup. You can pause the engine download, review the model size, and return to your draft.
- Press **Control–Option–A** to ask about a selection. Use the paperclip to extract text from PDFs and images on your Mac, or choose an installed **Vision** model for image questions.
- **File actions** opens five editable examples. Copies and moves show the verified byte count and SHA-256 digest after the files match.
- Search now finds partial words, Japanese substrings and numbers inside units. Weaker matches are labelled **Partial match**.

See the [Mac guide](docs/mac-app.md#install-a-skill) for permissions, limits and privacy.

## Other editions

AI OS is a Linux desktop preview with local AI chat, an installed-model picker, five built-in harnesses and activity history. The Mac virtual machine runs Alpine Linux with Xfce. The flashable Raspberry Pi build uses Raspberry Pi OS Desktop. Both include Chromium and the same Python workspace.

**[Older Mac VM preview](https://github.com/kennynakao/ai-os/releases/tag/v0.5.1)** · [Pi image 0.2](https://github.com/kennynakao/ai-os/releases/tag/v0.2.0) · [Small devices and benchmarks](docs/efficiency.md) · [Virtual desktop](docs/desktop.md) · [Laptop companion](docs/companion.md) · [Flash a Pi](docs/raspberry-pi.md) · [Local models](docs/ollama.md)

## Upgrading to 0.9.7

Quit AI OS and [back up your workspace and matching key](docs/vault.md#before-upgrading) before replacing the app. Workspaces from 0.9.3 through 0.9.6 open in 0.9.7. The first saved skill adds an encrypted table that 0.9.3 cannot read. For a rollback, use your separate backup or remove all skills in the new version before switching back. Your chats survive skill removal.

### Previous releases

Version 0.9.3 keeps the 0.9.2 workspace format and adds [cloud chat through signed-in CLIs](#cloud-chat-without-api-keys). Stop the old app and [back up the workspace and matching key](docs/vault.md#before-upgrading) before starting it. Refresh any open clients after upgrading. After the first upload using this client, 0.9.1 cannot open the updated workspace.

- **Chat** keeps drafts separate across conversations. If a send loses its connection, check its status before retrying. A stopped reply stays visible with its status.
- **File imports** can recover from a lost reply. Retry the same selection in the same tab. The client remembers the last 16 unconfirmed imports in memory. If the server has no receipt, check Data map before starting a new copy. After a reload or an edited selection, check there first.
- **Cloud review** shows the proposed message before you approve it. Changing the request invalidates that approval.
- **Agent** shows file changes before applying them. Choose **File actions only** to work with local files while the model downloads. For a partial read, use a targeted replacement. [Undo and Trash](docs/agent.md) can recover earlier contents.
- **Workflows** flags edits from another device. Reload the saved version or save your draft as a disabled copy. [Send file to Inbox](docs/workflows.md#send-file-to-inbox) can trigger saved rules from a browser.

## Local agent and MCP

The current source build adds **Agent** in the workspace. Ask an installed local model to propose a file edit, control a separate browser or interact with the Linux guest desktop. Review the exact action before it runs. Try “Create a file called hello.txt containing exactly Hello there”.

The [Agent guide](docs/agent.md) covers setup, permissions and all 25 tools. External MCP clients can launch `scripts/agent-mcp` in the project virtual environment. They start with read-only file tools and manage their own approvals. The older preview downloads above predate these changes.

## Local helper on first launch

The native app and its Docker example skip automatic model downloads. The original launchers check for Qwen3 0.6B in local Ollama and fetch it once if missing (about 523 MB). The Mac hosts the model when running the desktop VM. A fresh Apple silicon checkout can also install the pinned Ollama runtime with 2 GiB free. Setup continues to the workspace if the runtime takes over 55 seconds. For a manual retry use `./scripts/local-ollama.sh setup`. Other hosts need a local Ollama service. Set `AIOS_HELPER_AUTO=0` before launch to skip unattended installation. See [helper setup](docs/helper-setup.md) and [platform support](docs/platforms.md).

## Saved context

The 0.9 preview encrypts the saved workspace, including notes, conversations, imported text, events and workflow history. It requires OpenSSL 3.5 or newer with ML-KEM support. The Linux desktop includes it. Direct Mac chat looks for Homebrew OpenSSL 3 or 4. The first start with this version migrates the selected workspace. Stop older sessions and keep a protected backup before upgrading. Read the [key and recovery guide](docs/vault.md). Older versions cannot open a migrated database.

The vault uses OpenSSL ML-KEM-768 for key establishment and AES-256-GCM for saved data. The [research and verification notes](docs/crypto-evidence.md) cover the NIST test samples and security limits. Working files outside the database remain plaintext. Protect the disk and back up the matching keys.

## Context and workflows

Use **Launch-Workspace.command** to run this checkout with a configured Mac VM. Close any other session using its disk first. The launcher opens a folder chooser if the configured VM is missing. This preview adds the following controls to Chat.

- **Context** lets you save, pause or erase a short note for local models. Devices that connect to the same workspace share the note. A separate installation has its own data. See [what each model receives](docs/context.md).
- **Workflows** lets you connect a trigger to a sequence of steps. Choose **Describe a workflow** or start with a template. Use **Code** to edit its JSON. To try the local helper, ask “When I import a Markdown file, summarize it and save the result as summary.md.” Check the draft, enable **Run automatically**, then save. Import a new Markdown file and look under **Data map** for the summary. See [workflows](docs/workflows.md).
- To test without a model, choose **Open browser and editor**, save it, then choose **Run**. Review each action in **Runs**. [Desktop controls](docs/desktop-actions-runtime.md) operate within the guest.

## Mac files in Linux

Use **Open Existing VM.command** for an installed AI OS disk or **Desktop.command** for a fresh one. Drop files from Finder onto the browser desktop. Find copies under **Downloads → From Mac**. For filename search inside the VM, choose **File transfer → Share a folder** and open **Mac Files** in Linux. See the [transfer guide](docs/mac-files.md).

## Ask AI OS from the desktop

On the [Linux Xfce desktop](docs/desktop-actions.md), highlight a paragraph and press **Ctrl+Alt+A**. In Files, right-click one to four text documents and choose **Ask AI OS**. In the [native Mac app](macos/SHORTCUT.md), select text and press **Control–Option–A**. The [older Mac companion](docs/mac-actions.md) accepts files dropped onto its icon and copied text from its menu. The Mac and Linux workspaces are independent. These features are in the 0.7 source build.

The review window suggests actions based on the file types and selection. Try **Next steps** on meeting notes, **Compare** on two drafts or **Debug** on a log. Review the instructions and create a draft. **Import & draft** saves file copies together in Data map. Normal model routing starts when you press **Send**. Nothing runs in the background to collect selections. Unopened selections expire after two minutes.

The same **Quick actions** are available from Chat, workspace search and saved file details. The **Brief** harness samples long documents across their full length. Check **View activity** for included and omitted character counts. **Check sources** puts an answer beside its saved files. Switch sources and search for a phrase or type a line number such as **L12**. Small models can add unsupported details or cite incorrect lines.

Choose **Save as file** below an answer to edit a copy. Download it as Markdown or plain text, or save it in Data map to use in another chat. Copies in Data map remain after the original chat is deleted.

## Device Monitor

Open **Monitor.command** on the Mac or **Applications → System → AI OS Device Monitor** on Linux. Inside chat, use the gauge in the sidebar or search for Device Monitor. The [monitor](http://127.0.0.1:8765/monitor) shows elapsed time during local generation, then measured speed, token counts and load time. Use **Compact** to keep it beside a conversation. [Connect the optional USB screen](docs/panel.md) or preview its data in a terminal.

The model library groups suggested downloads by estimated RAM use on the inference host. Compare the small models with the Qwen3 4B, 30B and Qwen3-Next 80B options. Estimates count all model weights. Downloading a large model does not guarantee it can run.

## Choose a launcher

**Start.command** opens the AI workspace directly on macOS through its Python virtual environment. It uses a Chrome app window if available and falls back to the system browser. **Window.command** opens the full Linux desktop. **Test Desktop.command** boots an installed guest with disposable changes. **Run Tests.command** runs the regression suite. See [portable storage and Chrome](docs/portable.md) for the SSD build and browser installation.

## Run it on a Mac

For the Linux desktop, double-click **Desktop.command** on an Apple silicon Mac with macOS 26, Python 3.9+ and the Apple command line tools. Allow time to download the runtime and install packages on first use. Open [the Linux display](http://127.0.0.1:8790/) to use desktop apps. The VM keeps its own files and chats across reboots.

For a direct Mac window, double-click **Window.command**. It starts the same Linux disk using a 1.5 GiB guest profile after installation. The standard launcher uses 2 GiB and opens the browser viewer. Both try hardware acceleration before starting Linux. Close with Control+C in the launcher terminal before switching modes. [Display and memory options](docs/desktop.md#performance-and-display)

For just the Mac chat, double-click **Start.command**. The first start creates the virtual environment. Keep the terminal open and visit [AI OS](http://127.0.0.1:8765/). Press Control+C in that terminal to stop the workspace.

For a fresh Apple Silicon checkout without a model server, install the project-local Ollama runtime and a small Qwen model once. The runtime, model weights and database stay out of Git.

```sh
./scripts/local-ollama.sh setup
./Start.command
```

For a menu that also opens the local environment or connects to a Pi, run `./companion/build-mac.sh` and open **AI OS.app** inside the companion folder. Double-click **Environment.command** to go directly to the project's activated shell. These files run locally. A downloaded build may require compiling the menu from source on your Mac.

On another laptop run `python3 companion/aios.py start`. You can use file search without a model. Install a local Ollama runtime to generate answers. The workspace and Ollama are separate processes.

## Find things quickly

Press **Command+K** on macOS or **Control+K** on Linux to search pages, chats, files, installed models and harness skills. Type at least two characters to search inside saved questions, replies and imported text. Results include the matched passage and open at the relevant turn or file line. This local search checks literal words without a model. It creates no persistent index and can take longer with large archives. The history drawer groups chats by date. Use the three dots beside a title to rename, pin or delete it. Drafts stay in memory while you move between chats in one tab. Reloading or closing the tab clears them.

Open **Settings → Local performance** to see the inference host's available memory estimate, thermal pressure and next local request limits. Choose **Economy** to reduce work or **Prefer experts** to prioritize an installed native mixture-of-experts model when using Auto. The 834 MB Granite 3.1 MoE Q4_K_M is in the library. Each device downloads models separately unless it uses the Mac relay. The [efficiency guide](docs/efficiency.md) covers model sizing, heat management and a reproducible benchmark.

## Try a task

1. Start a new chat. Choose **Auto** or an installed model. **Library** shows which models are installed or loaded. Download an additional model only if the host has space for it.
2. Click **Direct** beside the model picker. See the ordered skills and required inputs for each harness. Choose **Editor** to revise a draft in the composer, **Research** to find and label excerpts from a file, or **Compare** to balance evidence across two to four files. **Direct** handles open-ended questions.
3. Attach a short text file. Ask a question. Switch to **File search** for a deterministic list of related passages with line numbers.
4. Choose **View activity** or open **Activity** with Command+J or Control+J inside the workspace. Inspect the router decision, file reads, model call, outcome and local save. You can stop pending work.
5. Open **Data map** and select the file to see its saved copy, preview and recorded access history. Follow a task back to the chat. Deleting the copy preserves previous answers and recorded metadata. Deleting a conversation removes its task records.
6. Switch streaming off in **Settings**. The next answer appears on completion. Job updates stay visible.

## Raspberry Pi 4 and 5

The prebuilt Pi image is still version 0.2. The source tree has the new workspace and thermal controls. Use [the image and setup instructions](docs/raspberry-pi.md) to set up a board with a monitor, keyboard and mouse. Open AI OS Chat from the application menu. The image does not contain a preset password, cloud API keys, personal data or model weights. File search runs immediately. Install Ollama separately on the Pi for generative local chat.

Once SSH is ready, use **companion/Connect.command**, or use these commands from the laptop in separate terminals. Replace the SSH destination with your own.

```sh
python3 companion/aios.py connect user@raspberrypi.local
python3 companion/aios.py shell --pi user@raspberrypi.local
```

The forwarded workspace opens on [port 8766](http://127.0.0.1:8766/). The Pi virtual environment is readable by the SSH user. The service owns its data separately. Models, files and chats stay with the host that ran the request.

## Routing and storage

| Component | Behavior in this preview |
| --- | --- |
| Local router | Auto checks model size, RAM headroom and pressure. On compact devices it favors smaller models or a loaded compact MoE. Manual selection stays fixed and can be blocked by the same limits. |
| Document workflow | Up to four UTF-8 text files, 250 KB each. For long local inputs, match passages by keyword overlap. Follow-ups can use recent chat turns. Attach the file again to reread it. |
| Cloud | Off by default. In **Ask before cloud**, Auto can suggest a configured provider if no local model is available or the input exceeds 8,000 characters. Every such call requires approval of the displayed user message. The cloud request has no previous messages. |
| Logs | The SQLite database stores prompts, answers, uploaded text, task metadata and events in the user's data directory. The overview shows the last 200 tasks. The event log records the app's actions, not every system process. |
| Recovery | A restart marks incomplete jobs interrupted. There is no automatic resubmission. Cancellation works between network reads. It cannot recall data already sent. |

### Cloud chat without API keys

1. Sign in to a recent Claude Code or Codex CLI as the user who runs AI OS. Use `claude auth login` with Claude or `codex login` with ChatGPT. For a Mac sign-in, use **AI OS.app** or run **Start.command** directly on the Mac. A Linux VM or Pi needs its own install and sign-in. A connected phone uses the workspace host's account.
2. Open **Settings → Cloud access → Ask before cloud** and save. **Detected** means the command is installed. Use **Check sign-in** for an account check without submitting a prompt. Approval triggers a fresh account check. A signed-in account can still have a usage limit or lack access to the selected model.
3. Choose **Claude Code CLI** or **Codex CLI** in the chat model picker. Use **Attach → Attach image** for one still PNG or JPEG up to 4 MiB and 4096 × 4096 pixels. Press **Send**, review the message and attachments, then choose **Send once** or **Decline**. Each new request needs its own approval.

The original image can include metadata such as GPS coordinates. Strip sensitive metadata before attaching it. AI OS checks the image structure and dimensions, then displays the decoded preview before enabling approval. The message goes through standard input. Claude receives image bytes in a structured message. Codex reads a private temporary file removed when the request finishes. AI OS saves the prompt, answer and an attachment event in history. The image itself stays out of chat history. Images require an explicitly selected CLI. Text imports, local agents, workflows, automatic routing and API chat retain their existing behavior.

AI OS launches the CLI from a fresh temporary directory. It excludes previous turns and saved Context. The CLI can add its own system instructions and account information. Usage is subject to your account's terms and limits. The Stream responses setting controls whether text can appear before the CLI exits. A failed CLI request does not retry through an API. Local Agent and workflow model calls stay local.

AI OS looks for `claude` and `codex` on the service's PATH and in common local install directories. Set **AIOS_CLAUDE_CLI** or **AIOS_CODEX_CLI** to an absolute executable path if needed. By default the CLI chooses its model. To pin a model, set **AIOS_CLAUDE_CLI_MODEL** or **AIOS_CODEX_CLI_MODEL** in the service environment. Restart AI OS after changes.

The separate **OpenAI API** and **Claude API** options use **OPENAI_API_KEY** and **ANTHROPIC_API_KEY** respectively, with separate billing. Their model overrides are **AIOS_OPENAI_MODEL** and **AIOS_ANTHROPIC_MODEL**. Keep secrets out of the repository, terminal transcripts and screenshots.

### Workspace access

Use this preview on a trusted single-user device. The service binds to loopback only. The UI checks the Host and Origin and uses a custom request header, but other local processes can still use the API. Use SSH for remote access. Never publish the port. The workspace runs SQLite in memory and encrypts saved data. Other programs under the same account can access the key. Use disk encryption too. Local-only mode controls model requests. Choosing a download still contacts the model registry.

## Develop and verify

```sh
python3 -m unittest discover -s tests -v
for script in web/*.js; do node --check "$script"; done
python3 vm/viewer.test.py
python3 -B scripts/stress_workspace.py --seed 154 --clients 8 --rounds 5
python3 companion/aios.py start --no-browser
```

The service uses Python's standard library. The UI uses local assets without a frontend build step. Tests use isolated databases and simulated providers, so they do not bill cloud accounts. The [Pi image builder](appliance/image.py) and optional [GitHub Actions template](docs/workflows/pi-image.yml) rebuild the appliance from the pinned upstream image.

The system is a developer preview. Verify on the target Pi before depending on the hardware path. The Mac virtual machine uses a generic ARM64 board. Its boot test does not verify Pi firmware, graphics or hardware.
