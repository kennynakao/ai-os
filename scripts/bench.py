"""Compare warm local decoding with a fixed text workload. No downloads, no prompts from users."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from system import providers, sensors  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+", help="Exact installed Ollama tags")
    parser.add_argument("--runs", type=int, default=3, choices=range(1, 11))
    parser.add_argument("--threads", type=int, nargs="+", default=[2])
    args = parser.parse_args()
    inventory = {m["name"]: m for m in providers.inventory()["models"]}
    for name in args.models:
        if name not in inventory:
            raise SystemExit("Choose an installed model. Available: " + ", ".join(inventory))
        providers._check_local(name)
        for count in args.threads:
            snapshot = sensors.sample()
            if not 1 <= count <= snapshot["cpu_count"]:
                print("Skipping unsupported thread count", count)
                continue
            available = snapshot.get("ram_available")
            if available is not None and not inventory[name]["loaded"] and available < inventory[name]["size"] + (320 << 20):
                print("Insufficient estimated headroom. Skipping", name)
                continue
            speeds, durations, results = [], [], []
            for i in range(args.runs + 1):
                before = sensors.sample()
                if before["thermal"] in ("fair", "serious", "critical"):
                    raise SystemExit("Device warm. Stop and allow it to cool.")
                start = time.monotonic()
                result = providers._local("chat", {
                    "model": name, "stream": False, "keep_alive": "30s",
                    "messages": [{"role": "user", "content":
                        "Write a numbered list of 50 distinct common fruits, one fruit on each line. Start now."}],
                    "options": {"temperature": 0, "seed": 42, "num_predict": 64,
                                "num_batch": 128, "num_ctx": 2048, "num_thread": count},
                }, timeout=120)
                wall = time.monotonic() - start
                tokens, ns = result.get("eval_count", 0), result.get("eval_duration", 0)
                if not result.get("done") or not tokens or not ns or not result.get("message", {}).get("content"):
                    raise SystemExit("Incomplete generation or metrics unavailable")
                rate = tokens * 1e9 / ns
                print(json.dumps(dict(model=name, threads=count, run=i, warmup=i == 0, tokens=tokens,
                      tokens_s=round(rate, 2), wall_s=round(wall, 3),
                      load_ms=round(result.get("load_duration", 0) / 1e6, 1),
                      thermal=before["thermal"], temp_c=before["temp_c"])), flush=True)
                if i and wall > 60:
                    print("Slow warm run. Skipping further runs at this thread count.", flush=True)
                    break
                if i:
                    speeds.append(rate)
                    durations.append(wall)
                    results.append(tokens)
            if len(speeds) < args.runs:
                continue
            print("median", name, "threads", count, "decode", round(statistics.median(speeds), 2),
                  "tokens/s, wall", round(statistics.median(durations), 3), "s, lengths", results, flush=True)


if __name__ == "__main__":
    main()
