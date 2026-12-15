# Running models on small devices

Start with **Auto** and a compact quantized chat model. Use **Settings → Local performance** to see the actual inference host, memory estimate, thermal pressure, model choice and the next request's limits. Search works entirely on files and needs no model. **View activity** records the requested budget and, when available, the measured generation speed, prompt size, load time and expert configuration. A token is part of a word or symbol. The speed metric excludes loading and reading the prompt.

## Before a download

**Models & harnesses** separates models that likely fit from those needing a memory check. The listed sizes are approximate registry snapshots. RAM planning adds 12.5% plus 192 MiB to the file size and reserves separate OS headroom. Checks are repeated using actual installed sizes at request time. A loaded model can change free RAM. The workspace disk reading may differ from the model storage disk, especially on a relay.

| Optional download | Listed file size | Estimated RAM before OS reserve |
| --- | --- | --- |
| [Qwen3 4B](https://ollama.com/library/qwen3:4b) | 2.5 GB | 2.8 GiB |
| [Qwen3 30B](https://ollama.com/library/qwen3:30b) | 19 GB | 20.1 GiB |
| [Qwen3-Next 80B Instruct Q4](https://ollama.com/library/qwen3-next:80b-a3b-instruct-q4_K_M) | 50 GB | 52.6 GiB |

[Device Monitor](panel.md) shows up to 20 recent local replies. Its history starts with new generations after installation. Deleting a conversation removes its measurements and updates the aggregate. Runs with missing counters contribute only their reported counts. The first-text timer records the first visible model fragment received by the service, including preparation time, when streaming is on.

## Which model belongs on a small device?

| Model | Published download | Why consider it |
| --- | --- | --- |
| [Qwen2.5 0.5B Q4_K_M](https://ollama.com/library/qwen2.5:0.5b) | 398 MB | Small dense baseline. Try this first when RAM is scarce. |
| [Granite 3.1 1B MoE Q4_K_M](https://ollama.com/library/granite3.1-moe:1b-instruct-q4_K_M) | 834 MB | Starts with more weights but routes each token through 8 of 32 experts per sparse layer. Test this against the dense baseline. |
| [Qwen4 35B A3B Q4_K_M](https://ollama.com/library/qwen4:35b-a3b-q4_K_M) | 37 GB | Useful architecture reference. Its package alone is larger than typical Pi memory. |

A mixture of experts (MoE) has a learned router in each sparse layer. It scores experts for a token and combines the chosen experts' outputs. [Qwen4's model card](https://huggingface.co/Qwen/Qwen4-35B-A3B) describes eight selected from 256 plus a shared expert and separate n-gram and prediction components. [IBM's configuration](https://huggingface.co/ibm-granite/granite-3.1-1b-a400m-instruct/blob/main/config.json) describes eight of 32. The ratio counts routed experts. Attention, embeddings and other shared operations cost additional work. Eight of 32 experts therefore does not imply a fourfold speedup.

Dense checkpoints lack those trained routing weights. A system switch cannot retrofit them. [Sparse execution](https://huggingface.co/blog/moe) lowers arithmetic relative to activating all weights, while the full quantized weights still compete for memory. Memory mapping can reduce immediate residency. Constantly faulting different expert weights from an SD card can erase the benefit. The admission rule budgets for the complete package. Auto checks installed models and their headroom. **Prefer experts** gives fitting MoE families priority and falls back to a fitting local model. An explicit model remains fixed. No model downloads happen as a result of low RAM or heat.

## Reducing RAM use

- Reserve capacity for the desktop and cache. The estimate uses the packaged bytes plus one eighth and 192 MiB of workspace, with another 192–512 MiB reserved for the OS. For a loaded model we discount Ollama's reported loaded size but retain at least 96 MiB of incremental headroom. These are starting estimates and can differ from peak usage. GPU memory, temporary buffers and allocators can cause different results.
- One local generation runs at a time per service. The project-managed Ollama launch also limits resident models and parallel requests to one. [Ollama explains why parallelism multiplies context memory](https://docs.ollama.com/faq). External Ollama instances retain their own settings.
- Use a small batch and shorten the context before reducing weight precision further. For a conventional FP16 attention cache, bytes per token are twice the layer count times the number of key/value heads times head width times two bytes. [The small Qwen configuration](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/blob/main/config.json) implies about 12 KiB per token, or 24 MiB at 2,048 tokens and 48 MiB at 4,096. These estimates exclude padding, weights and work buffers. Other architectures differ. A smaller cache alone cannot turn a 37 GB model into a 4 GB workload.
- Keep the model warm briefly for follow-ups. Release it after the request under pressure. File excerpts and old conversation pairs are trimmed first. The request asks Ollama to reject oversized input instead of silently discarding the latest message. A complete editor draft can still exceed the context. Shorten it or split it into sections.
- Quantized KV caches and Flash Attention can be useful for longer contexts. They are server-wide and hardware-dependent. This build leaves them at the server defaults. Measure long-context accuracy and speed before changing either.

## Heat and scheduling

An active core heats adjacent silicon and the shared package. The amount and timing depend on power, the die layout, heat spreader, cooling and ambient conditions. [Thermal scheduling research](https://www-personal.umd.umich.edu/~shqwang/papers/RTAS09-multicore.pdf) uses a thermal network including inter-core heat transfer. [Linux CPU topology](https://docs.kernel.org/5.4/admin-guide/cputopology.html) tells us which logical processors share a physical core or package. The indices do not encode distances. An alternating schedule over CPU IDs can still pick two sibling threads or nearby cores. The Python client also runs in a different process from the inference worker.

AI OS leaves placement and hardware protections to the kernel and firmware. It requests fewer worker threads and less work as pressure rises. [Apple thermal state](https://developer.apple.com/documentation/foundation/processinfo/thermalstate-swift.enum) supplies pressure categories. [Linux thermal zones](https://www.kernel.org/doc/html/latest/driver-api/thermal/sysfs-api.html) can report CPU or SoC temperature and trip points. When a QEMU guest uses Mac-hosted Ollama, it requests aggregate measurements from the existing loopback viewer using a per-boot credential. A missing sensor is shown as unavailable. No per-core temperatures are inferred from the guest. The CPU request is not a GPU power ceiling.

| Condition | CPU threads requested, at most | Context / batch / output tokens | Keep loaded |
| --- | ---: | --- | --- |
| Normal, room to spare | 4 | 4,096 / 256 / 1,024 | 2 minutes |
| Economy, small host, or unknown pressure | 2 | 2,048 / 128 / 384 | 30 seconds |
| Low available RAM, below 1,400 MiB | 2 | 2,048 / 128 / 384 | Release after response |
| Warm | 1 | 2,048 / 64 / 192 | Release after response |
| Serious or critical | 0 new calls | Hold and allow cooling | No new load |

For the two tested small Q4 tags, AI OS also caps normal operation at two requested CPU threads while retaining the larger context on a roomy host. The table shows maximums.

Linux uses 70°C, 76°C and 80°C for warm, serious and critical as early software thresholds, lowered if CPU zones report earlier trip points. These are application choices. The [Pi 5 cooling tests](https://www.raspberrypi.com/news/heating-and-cooling-raspberry-pi-5/) show the value of active cooling for sustained loads. A reported high pressure state holds new requests for 20 seconds after the last high reading. Submit again when cool. At critical pressure, AI OS interrupts local streaming at a checked chunk boundary. It cannot change the thread count of a running generation. Non-streamed responses rely on admission checks and native thermal protections. File search remains available, and a local refusal never triggers a paid retry.

## Reproducing the comparison

Run the following inside the project with the tags printed in the model library. The tool uses a synthetic prompt, checks tags locally and never downloads weights. It skips unavailable CPU counts and stops when pressure rises. Do not run another generation while measuring.

```sh
python3 scripts/bench.py qwen2.5:0.5b --threads 2 4 --runs 3
python3 scripts/bench.py granite3.1-moe:1b-instruct-q4_K_M --threads 2 4 --runs 3
```

Each thread setting gets a warm-up followed by three 64-token capped runs, fixed prompt, temperature zero, fixed seed, 2,048-token context and batch 128. Compare equal output lengths. Warm prompt reuse makes this a decode test. Report time to read fresh input separately. One [Pi 5 community benchmark](https://github.com/ggml-org/llama.cpp/discussions/30069) found two threads best for generation and four for reading prompts. Test on the actual board before making that a device-specific rule.


### Mac test on 14 December 2026

The project-local Ollama 0.40.22 CPU runner on a 16 GiB Apple silicon laptop saw eight logical CPUs. The runtime logs confirmed the requested thread counts. Each warm sample below generated 64 tokens. We varied only the CPU thread count within each model. These are end-to-end app-development conditions. The first Qwen runs overlapped the separate model download, background activity varied and the order was fixed. Do not use these numbers to predict Pi speed, relative model quality or energy consumption.

| Quantized checkpoint | Requested CPU workers | Warm decode rates in tokens/s | Median tokens/s | Median wall time |
| --- | ---: | --- | ---: | ---: |
| Qwen2.5 0.5B | 2 | 8.13, 8.58, 24.21 | 8.58 | 7.890 s |
| Qwen2.5 0.5B | 4 | 9.89, 6.57, 4.57 | 6.57 | 9.871 s |
| Granite 3.1 1B MoE | 2 | 5.06, 5.71, 10.92 | 5.71 | 11.337 s |
| Granite 3.1 1B MoE | 4 | 1.05, then interrupted | Incomplete | First warm run took 62.477 s |

The second warm four-thread Granite run exceeded two minutes, so we ended that trial to avoid continuing a slow CPU workload. It has no three-run median. The Mac still reported normal thermal pressure. These numbers favor starting with two CPU workers for these compact tags on this setup. They do not establish the cause of the slowdown or a general ranking across hardware. The expert setting remains a choice. A Pi evaluation should alternate run order, use the same cooling between trials, measure fresh prompts, monitor throttling, and check task accuracy. Measure energy per completed answer with a meter before claiming energy savings.
