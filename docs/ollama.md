# Local model runtime

The AI OS server and Ollama are separate processes. Run both on the machine that will perform inference. The laptop companion can open a Pi workspace over SSH without exposing Ollama to the network.

## Apple Silicon

From the repository root, run this once if there is no installed Ollama service.

```sh
./scripts/local-ollama.sh setup
```

The helper installs the [Ollama 0.40.22 command line release](https://github.com/ollama/ollama/releases/tag/v0.40.22) inside this checkout and downloads [Qwen3 0.6B](https://ollama.com/library/qwen3:0.6b) from the Ollama registry. The model alone is about 523 MB. Keep at least 1 GiB available after installing the runtime. See [automatic setup and offline options](helper-setup.md). The helper verifies the CLI archive against its pinned release SHA-256 and checks its Mac code signature before installation. It requires no administrator privileges.

The helper uses the loopback address `127.0.0.1:11434`, disables Ollama cloud models with `OLLAMA_NO_CLOUD=1` and defaults to 4,096 tokens of context. Downloads still contact the model registry. The project keeps its model weights, generated Ollama identity and logs in the ignored `.runtime/` directory. Keep that directory private.

The laptop companion starts the project runtime when installed. You can also control it from Terminal.

```sh
./scripts/local-ollama.sh start
./scripts/local-ollama.sh status
./scripts/local-ollama.sh stop
```

The launcher selects CPU inference if the bundled device probe reports no usable GPU memory. Set `AIOS_CPU_ONLY=1` before startup to force this mode.

Use `./scripts/local-ollama.sh serve` to run in the foreground and stop it with Control+C. The background helper checks process identity before sending a stop signal. The workspace and the background model server have separate lifetimes. Inspect `.runtime/ollama.log` if startup fails.

If another Ollama installation already occupies the port, use its own settings and model library. Starting the project helper cannot change that other process's privacy settings. Check [Ollama's local-only settings](https://docs.ollama.com/faq) before using it with private files.

## Raspberry Pi or another Linux ARM64 host

Use the [official Linux ARM64 installation instructions](https://docs.ollama.com/linux) on the Pi. The Mac binary cannot run there. If the installation created an Ollama systemd service, use `sudo systemctl edit ollama` to set the following environment values for that service.

```ini
[Service]
Environment="OLLAMA_HOST=127.0.0.1:11434"
Environment="OLLAMA_NO_CLOUD=1"
Environment="OLLAMA_CONTEXT_LENGTH=4096"
```

```sh
sudo systemctl daemon-reload
sudo systemctl restart ollama
ollama pull qwen3:0.6b
```

## Quick test

On the machine running inference, send a short request with no private input.

```sh
curl --noproxy '*' -fsS http://127.0.0.1:11434/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen3:0.6b","messages":[{"role":"user","content":"What is the capital of Japan?"}],"stream":false,"think":false}'
```

The JSON response should include `message.content`. The starter model is small and can make mistakes, especially with complex instructions or longer documents. Keep important work under review.
