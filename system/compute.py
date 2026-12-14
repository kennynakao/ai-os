"""Local inference admission and request sizing. This module never authorizes a cloud call."""
import time
from . import sensors, relay

MIB = 1 << 20
GIB = 1 << 30
GRANITE = "granite3.1-moe:1b-instruct-q4_k_m"



def hardware():
    host = relay.host_sample()
    return host if host is not None else sensors.sample()


def native_moe(model):
    # Family tags describe an architecture. Expert counts come from /show at call time.
    family = str(model.get("family", "")).lower()
    return ("moe" in family or family in {"qwen4exp", "mixtral"}
            or model["name"].lower() == GRANITE)


def memory_check(model, hw):
    """Heuristic, not an allocation guarantee. Never budget just the active experts."""
    size = max(0, model.get("size", 0))
    total, available = hw.get("ram_total"), hw.get("ram_available")
    reserve = min(512 * MIB, max(192 * MIB, (total or 0) // 10))
    estimate = size + size // 8 + 192 * MIB
    incremental = max(96 * MIB, estimate - min(estimate, model.get("resident", 0)))
    if total and estimate + reserve > total:
        message = "Estimated working set exceeds this device’s memory budget."
    elif available is not None and incremental + reserve > available:
        message = "Low available memory. Close other apps or choose a smaller model."
    elif (not total or available is None) and size > 2 * GIB:
        message = "Cannot verify enough memory to load a large model."
    else:
        message = ""
    return dict(estimated=estimate, blocked=message, moe=native_moe(model))


def rank(model, mode, small):
    # Prefer native sparse models only when requested or when a known small MoE
    # is already loaded and fits with headroom for OS and context. Unknown sparse
    # models do not get a performance bonus from a name alone.
    compact = model["name"].lower() == GRANITE
    preferred = (mode == "experts" and native_moe(model)) or (
        mode == "auto" and small and compact and model.get("loaded")
    )
    return (not preferred, (False if small else not model.get("loaded")), model["size"])


class Governor:
    """Keep one local generation in flight and apply backoff at request boundaries."""

    def __init__(self):
        self.hold_until = 0

    def snapshot(self, inventory, mode, selected='auto'):
        hw = hardware()
        now = time.monotonic()
        thermal = hw["thermal"]
        if thermal in ("serious", "critical"):
            self.hold_until = now + 20
        paused = now < self.hold_until
        available, total = hw.get("ram_available"), hw.get("ram_total")
        tight = available is not None and available < 1400 * MIB
        small = not total or total <= 6 * GIB or tight or hw["cpu_count"] <= 4
        warm = thermal in ("fair", "serious", "critical")
        economy = mode == "eco" or small or warm or thermal == "unknown"
        threads = min(max(1, hw["cpu_count"]), 1 if warm else 2 if economy else 4)
        options = dict(num_thread=threads, num_ctx=2048 if economy else 4096,
                       num_predict=192 if warm else 384 if economy else 1024,
                       num_batch=64 if warm else 128 if economy else 256)
        retention = "0s" if tight or warm else "30s" if economy else "2m"
        note = ("Cooling down. Try again after thermal pressure falls." if paused
                else "Warm device. Limiting CPU work and answer length." if warm
                else "Low available memory. Release weights after each response." if tight
                else "Economy mode selected." if mode == "eco"
                else "Compact settings for this device." if small
                else "Thermal readings unavailable. Using compact settings." if thermal == "unknown"
                else "Room for a longer conversation.")
        models = inventory["models"]
        fits = {m["name"]: memory_check(m, hw) for m in models}
        eligible = [m for m in models if not fits[m["name"]]["blocked"]]
        best = min(eligible, key=lambda m: rank(m, mode, small or mode == 'eco'), default=None)
        # On the tested small CPU models, four workers did not consistently
        # beat two. Keep the longer context on larger hosts without extra workers.
        target = best["name"] if selected == "auto" and best else selected
        if target.lower() in ("qwen2.5:0.5b", GRANITE):
            options["num_thread"] = min(2, threads)
        return dict(hardware=hw, mode=mode, economy=economy, paused=paused,
                    options=options, keep_alive=retention, note=note, fits=fits,
                    recommended=best["name"] if best else None)

    def admit(self, plan, requested, selected):
        if plan["paused"]:
            raise ValueError(plan["note"] + " File search is still available.")
        chosen = plan["recommended"] if requested == "auto" else selected
        if not chosen:
            raise ValueError("No installed model fits the current memory estimate. "
                             "Free memory, choose a smaller model or use File search.")
        fit = plan["fits"][chosen]
        if fit["blocked"]:
            raise ValueError(fit["blocked"])
        return chosen


def input_limit(plan):
    # Character budget only for file excerpt selection and pruning old pairs.
    # Never truncate the current question or a draft for editing.
    return 3000 if plan["economy"] else 8000


def summary(plan):
    opt = plan["options"]
    return (f'{plan["note"]} Requested {opt["num_thread"]} CPU thread(s), '
            f'{opt["num_ctx"]} context tokens, {opt["num_batch"]} batch, '
            f'{opt["num_predict"]} output tokens. Keep loaded for {plan["keep_alive"]}.')
