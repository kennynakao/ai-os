# The local helper

The workspace includes the helper code. On a normal launch it checks for [Qwen3 0.6B](https://ollama.com/library/qwen3:0.6b) in the local Ollama library. If the model is missing, setup requests one download in the background. The model is about 523 MB. This can use a metered connection. No prompts, files, context notes or cloud API keys are needed for installation.

The terminal reports the download, verification or any action needed. Open the model library to see the model after the download finishes. The workspace can open while setup is still running. An installed local copy is reused. If you manually remove it, turn off automatic setup to keep it removed.

## Where the helper runs

- On a Mac with the Linux desktop, the Mac launcher manages the model. The guest uses its existing local relay. A disposable VM or a launch with `--no-host-model` skips this setup.
- In direct Mac or Linux chat, the workspace checks the service at `127.0.0.1:11434`. Keep the service bound to loopback.
- If the runtime is missing, see [local model setup](ollama.md). On Apple Silicon, `./scripts/local-ollama.sh setup` installs the pinned project runtime and waits for the same model. Use `./scripts/local-ollama.sh runtime` to install and start only the runtime.

## Network and storage controls

Run one of these commands from the checkout before starting a new session. Replace `./Start.command` with `./Desktop.command` for Linux on a Mac. The launcher reads the environment when it starts.

```sh
AIOS_HELPER_AUTO=0 ./Start.command
AIOS_METERED=1 ./Start.command
AIOS_OFFLINE=1 ./Start.command
```

The first setting skips automatic helper setup. The other two permit local model checks but defer this download. They also prevent the runtime installer from fetching a missing CLI archive. These flags control the helper, not all networking on the computer. They do not cancel downloads that are already running. On a system service, set the desired option in the service environment before startup.

Before requesting the model, setup checks for 1 GiB of free space. This is an estimate for an externally managed Ollama service. Set `OLLAMA_MODELS` for the launcher to match the external service if it uses a different volume. The service determines where the actual files go.

## Recovery and verification

If Ollama is still starting, setup checks again after 3, 12 and 15 seconds. After resolving a download or startup problem, open **Agent** and choose **Retry setup**. Use **Cancel setup** to stop a pending transfer. When Library and the helper share the same download, cancelling it stops the transfer for both. Restart the app to pick up changes to connection flags. On a machine with Ollama already running, `python3 -B -m system.helper_setup` retries immediately and waits for the result.

An existing cloud alias or incompatible model with the same name fails verification. The installer does not replace it. Inspect the library before making any changes. After installation, you can check the model using the [local chat test](ollama.md#quick-test). The small model can make mistakes. Review proposed actions before approving them.
