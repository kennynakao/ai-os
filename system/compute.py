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
    return ("moe" in family or family in {"qwen4exp", "qwen3next", "mixtral"}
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


# Published download sizes in decimal bytes. Final admission uses the actual
# installed weights, runtime residency and current host measurements.
CATALOG = (
    ("qwen2.5:0.5b", 398, "qwen2", "Compact 4-bit chat for small devices."),
    ("gemma3:1b", 806, "gemma3", "Short answers and multilingual tasks."),
    ("granite3.1-moe:1b-instruct-q4_K_M", 834, "granitemoe", "Uses 8 of 32 routed experts per token."),
    ("llama3.2:1b", 1300, "llama", "Everyday chat and short summaries."),
    ("qwen3:4b", 2500, "qwen3", "General chat, writing and coding."),
    ("qwen3:30b", 19000, "qwen3moe", "30B model with about 3B active parameters per token."),
    ("qwen3-next:80b-a3b-instruct-q4_K_M", 50000, "qwen3next",
     "80B instruction model with about 3B active parameters per token."),
)


def suggestions(hw, installed):
    present = {m["name"].lower() for m in installed}
    cards = []
    for name, mb, family, note in CATALOG:
        if name.lower() in present:
            continue
        model = dict(name=name, size=mb * 1_000_000, family=family)
        fit = memory_check(model, hw)
        if not hw.get("ram_total") or hw.get("ram_available") is None:
            # Known total can still rule a model out even with no free RAM reading.
            if not hw.get("ram_total") or fit["estimated"] <= hw["ram_total"]:
                fit["blocked"] = "Available memory is unknown."
        cards.append(dict(**model, **fit, note=note))
    return cards


def chat_capable(model):
    caps = model.get("capabilities")
    return model.get("chat", True) is not False and (
        not isinstance(caps, list) or not caps or "completion" in caps)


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
        # Rank only chat-capable models. providers.inventory already filters;
        # this also covers callers that pass an annotated model list.
        models = [m for m in inventory["models"] if chat_capable(m)]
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
        fit = plan["fits"].get(chosen)
        if fit is None:
            raise ValueError("That model cannot chat. Choose an installed chat model or Auto.")
        if fit["blocked"]:
            raise ValueError(fit["blocked"])
        return chosen


def input_limit(plan):
    # Character budget for the complete first user message (harness text,
    # labelled excerpts and the question) and for pruning old pairs.
    # Never truncate the current question or a draft for editing; refuse
    # before a job is created instead. See harnesses.prepare and direct.
    return 3000 if plan["economy"] else 8000


def summary(plan):
    opt = plan["options"]
    return (f'{plan["note"]} Requested {opt["num_thread"]} CPU thread(s), '
            f'{opt["num_ctx"]} context tokens, {opt["num_batch"]} batch, '
            f'{opt["num_predict"]} output tokens. Keep loaded for {plan["keep_alive"]}.')
