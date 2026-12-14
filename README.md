# AI OS

A local-first AI workspace for a laptop or a Raspberry Pi. This first build runs the same Python service and browser interface on both. The Pi image uses Raspberry Pi OS Lite 64-bit and starts the service on boot. The laptop version runs directly in a project virtual environment.

**[Download the preview](https://github.com/kennynakao/ai-os/releases/tag/v0.1.0)** · [Laptop companion](docs/companion.md) · [Flash a Pi](docs/raspberry-pi.md) · [Local models](docs/ollama.md)

## Run it on a Mac

Python 3.9+ is required. From the checkout, double-click **Start.command**. The first start creates the virtual environment. Keep the terminal open and visit [AI OS](http://127.0.0.1:8765/). Press Control+C in that terminal to stop the workspace.

For a fresh Apple Silicon checkout without a model server, install the project-local Ollama runtime and a small Qwen model once. The runtime, model weights and database stay out of Git.

```sh
./scripts/local-ollama.sh setup
./Start.command
```

For a menu that also opens the local environment or connects to a Pi, run `./companion/build-mac.sh` and open **AI OS.app** inside the companion folder. Double-click **Environment.command** to go directly to the project's activated shell. These files run locally. A downloaded build may require compiling the menu from source on your Mac.

On another laptop run `python3 companion/aios.py start`. You can use file search without a model. Install a local Ollama runtime to generate answers. The workspace and Ollama are separate processes.

## Try a task

1. Start a new chat. Choose **Auto** or an installed model. **Library** shows which models are installed or loaded. Download an additional model only if the host has space for it.
2. Attach a short text file. Ask a question. Switch to **File search** for a deterministic list of related passages with line numbers.
3. Choose **View activity** or open **Activity** with Command+J or Control+J inside the workspace. Inspect the router decision, file reads, model call, outcome and local save. You can stop pending work.
4. Open **Data map** and select the file to see its saved copy, preview and recorded access history. Follow a task back to the chat. Deleting the copy preserves previous answers and recorded metadata. Deleting a conversation removes its task records.
5. Switch streaming off in **Settings**. The next answer appears on completion. Job updates stay visible.

## Raspberry Pi 4 and 5

Use [the image and setup instructions](docs/raspberry-pi.md) to provision a headless board. The image does not contain a preset password, cloud API keys, personal data or model weights. File search runs immediately. Install Ollama separately on the Pi for generative local chat.

Once SSH is ready, use **companion/Connect.command**, or use these commands from the laptop in separate terminals. Replace the SSH destination with your own.

```sh
python3 companion/aios.py connect user@raspberrypi.local
python3 companion/aios.py shell --pi user@raspberrypi.local
```

The forwarded workspace opens on [port 8766](http://127.0.0.1:8766/). The Pi virtual environment is readable by the SSH user. The service owns its data separately. Models, files and chats stay with the host that ran the request.

## Routing and storage

| Component | Behavior in this preview |
| --- | --- |
| Local router | Auto prefers an already loaded Ollama model, then a small installed model. The local input budget is a character heuristic. A pinned model stays fixed. |
| Document workflow | Up to four UTF-8 text files, 250 KB each. For long local inputs, match passages by keyword overlap. Follow-ups can use recent chat turns. Attach the file again to reread it. |
| Cloud | Off by default. In **Ask before cloud**, Auto can suggest a configured provider if no local model is available or the input exceeds 8,000 characters. Every such call requires approval of the displayed user message. The cloud request has no previous messages. |
| Logs | The SQLite database stores prompts, answers, uploaded text, task metadata and events in the user's data directory. The overview shows the last 200 tasks. The event log records the app's actions, not every system process. |
| Recovery | A restart marks incomplete jobs interrupted. There is no automatic resubmission. Cancellation works between network reads. It cannot recall data already sent. |

Optional paid providers use **OPENAI_API_KEY** or **ANTHROPIC_API_KEY** in the service environment. Set **AIOS_OPENAI_MODEL** or **AIOS_ANTHROPIC_MODEL** to override the model. Restart the service after changes. Keep secrets out of the repository, terminal transcripts and screenshots. Subscription OAuth, automatic paid execution and third-party agent installers are future work.

Use this preview on a trusted single-user device. The service binds to loopback only. The UI checks the Host and Origin and uses a custom request header, but other local processes can still use the API. Use SSH for remote access. Never publish the port. Files and history are in a local SQLite database without application-level encryption. Local-only mode controls model requests. Choosing a download still contacts the model registry.

## Develop and verify

```sh
python3 -m unittest discover -s tests -v
node --check web/app.js
python3 companion/aios.py start --no-browser
```

The service uses Python's standard library. The UI uses local assets without a frontend build step. Tests use isolated databases and simulated providers, so they do not bill cloud accounts. The [Pi image builder](appliance/image.py) and optional [GitHub Actions template](docs/workflows/pi-image.yml) rebuild the appliance from the pinned upstream image.

The system is a developer preview. Verify on the target Pi before depending on the hardware path. The Mac setup uses a Python virtual environment for dependencies and does not emulate a Pi CPU or Linux kernel.
