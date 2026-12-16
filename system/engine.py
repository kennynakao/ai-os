"""The router owns the boundary between a proposed request and a real call."""

import hashlib
import json
import os
import platform
import re
import shutil
import sys
import threading
import time

from . import compute, harnesses, providers
from .router import CLOUD, LOCAL_LIMIT, decide, excerpts
from .store import Store, uid
from .workflows import Workflows
from .memory import Memory


def checked(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Invalid identifier.")
    return value


def harness_modes(events):
    return {
        event["job"]: harnesses.BY_NAME.get(event["label"], "direct")
        for event in events
        if event["action"] == "harness"
    }


class Engine:
    def __init__(self, home):
        self.store = Store(home)
        self.lock = threading.RLock()
        self.active = {}
        self.governor = compute.Governor()
        self.catalog = None
        self._monitor_revision = None
        self._monitor_usage = None
        self.last_check = 0
        self.memory = Memory(self.store)
        self.workflows = Workflows(self)

    def inventory(self, force=False):
        if force or self.catalog is None or time.monotonic() - self.last_check > 12:
            self.catalog = providers.inventory()
            self.last_check = time.monotonic()
        return self.catalog

    def monitor(self):
        """Status-only view for the device display. Never load conversation contents."""
        # The native and relay probes each cache readings for three seconds.
        # Sample outside the worker lock so a slow sensor cannot delay a stop.
        sample = compute.hardware()
        keys = ("cpu_count", "ram_total", "ram_available", "thermal", "temp_c", "source")
        hardware = {k: sample.get(k) for k in keys}
        with self.lock:
            # Avoid opening SQLite on every frame of an idle USB display.
            revision = self.store.revision
            if revision != self._monitor_revision:
                self._monitor_usage = self.store.local_usage()
                self._monitor_revision = revision
            usage = self._monitor_usage
            active = next((w for w in self.active.values() if w.get("plan")), None)
            current = dict(state="idle", model=None, elapsed_s=None, streaming=None)
            if active:
                current.update(
                    state="stopping" if active["stop"].is_set() else "running",
                    model=active["model"],
                    elapsed_s=time.monotonic() - active["started"],
                    streaming=active["stream"],
                )
        return dict(**current, hardware=hardware, total=usage["total"].copy(),
                    recent=[row.copy() for row in usage["recent"]])

    def sync(self, body):
        """Read one workspace view or just the active changes since the previous poll."""
        chat = body.get("chat", "")
        if chat != "":
            checked(chat)
        since = body.get("since")

        def updates():
            # Never include file contents, pending cloud requests, or another
            # conversation's text in a live progress update.
            return {
                job: ({"answer": work["partial"]} if chat and work["chat"] == chat
                      else {"progress": work["progress"]})
                for job, work in self.active.items()
                if work.get("pull") or (chat and work["chat"] == chat)
            }

        with self.lock:
            if body.get("brief") is True and since == self.store.revision + chat:
                return {"updates": updates()}

        # Any slow Ollama inventory check must happen outside the worker lock.
        inventory = self.inventory()
        with self.lock:
            revision = self.store.revision + chat
            result = {"revision": revision, "state": self.state(inventory)}
            if since != revision:
                result["turns"] = self.messages(chat) if chat else []
            else:
                result["updates"] = updates()
            return result

    def state(self, inventory=None):
        if inventory is None:
            inventory = self.inventory()
        with self.lock:
            state = self.store.state()
            modes = harness_modes(state["events"])
            for item in state["jobs"]:
                if item["kind"] == "chat":
                    item["harness"] = modes.get(item["id"], "direct")
                if item["id"] in self.active:
                    worker = self.active[item["id"]]
                    item["progress"] = worker["progress"]
                    if item["status"] == "approval":
                        item["review"] = worker["payload"]
            plan = self.governor.snapshot(inventory, state["prefs"].get("compute", "auto"))
            state.update(
                workflows=self.workflows.state(),
                compute=plan,
                suggestions=compute.suggestions(plan["hardware"], inventory["models"]),
                inventory=inventory,
                harnesses=harnesses.HARNESSES,
                cloud_models={k: providers.cloud_model(k) for k in CLOUD},
                host={
                    "os": platform.system(),
                    "guest": os.getenv("AIOS_GUEST") == "1",
                    "arch": platform.machine(),
                    "python": platform.python_version(),
                    "venv": sys.prefix,
                    "home": str(self.store.home),
                    "free": shutil.disk_usage(self.store.home).free,
                },
            )
            return state

    def messages(self, chat):
        with self.lock:
            rows = self.store.messages(checked(chat))
            for row in rows:
                row["harness"] = harness_modes(row["events"]).get(row["id"], "direct")
                if row["id"] in self.active:
                    row["answer"] = self.active[row["id"]]["partial"]
            return rows

    def submit(self, body):
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 6000:
            raise ValueError("Write a question up to 6,000 characters.")
        chat = checked(body["chat"]) if body.get("chat") else uid()
        ids = body.get("files", [])
        if not isinstance(ids, list) or len(ids) > 4:
            raise ValueError("Attach up to four text files.")
        ids = list(dict.fromkeys(checked(v) for v in ids))
        harness = harnesses.validate(body.get("harness", "direct"), len(ids))
        key = harness["id"]
        # Bind retries to the client intent, including file order and the *original*
        # blank chat ID. The chosen model and a new chat ID are server decisions.
        receipt = None
        if "request_id" in body:
            identity = checked(body["request_id"])
            request = [body.get("chat") or "", prompt, body.get("model", "auto"), key, ids]
            digest = hashlib.sha256(json.dumps(request, separators=(",", ":")).encode()).hexdigest()
            receipt = (identity, digest)
        inventory = self.inventory()
        with self.lock:
            if receipt:
                previous = self.store.submission(*receipt)
                if previous:
                    return previous
            if any(w["chat"] == chat for w in self.active.values()):
                raise ValueError("Finish or stop the previous turn first.")
            if len(self.active) >= 4:
                raise ValueError("Finish another task first.")
            prefs = self.store.prefs()
            files = [self.store.file(fid) for fid in ids]
            size = len(prompt) + sum(len(f["content"]) for f in files)
            route = decide(body.get("model", "auto"), inventory, prefs, size, bool(files))
            plan = None
            if route.model not in (*CLOUD, "offline", "search"):
                if any(task.get("plan") for task in self.active.values()):
                    raise ValueError("A local model is running. Let it finish or stop it in Activity.")
                choice = body.get("model", "auto")
                plan = self.governor.snapshot(inventory, prefs.get("compute", "auto"), choice)
                route.model = self.governor.admit(plan, choice, route.model)
                if choice == "auto":
                    fit = plan["fits"][route.model]
                    kind = "native MoE" if fit["moe"] else "local model"
                    route.reason = f"Auto selected {route.model} ({kind}) within the memory estimate."
            prepared = None
            skills = []
            direct_input = None
            if key == "direct" and files and plan:
                # Refuse before publishing the job, while the draft is editable.
                direct_input = harnesses.direct(prompt, files, limit=compute.input_limit(plan))
            if key != "direct":
                if route.model in ("offline", "search"):
                    raise ValueError(
                        "This harness needs a chat model. Choose Direct to use File search."
                    )
                prepared, skills = harnesses.prepare(
                    key, prompt, files, remote=route.model in CLOUD,
                    limit=compute.input_limit(plan) if plan else LOCAL_LIMIT,
                )
            job = self.store.new_job(chat, prompt, route.model, receipt=receipt)
            work = dict(
                chat=chat,
                started=time.monotonic(),
                prepared=prepared,
                direct_input=direct_input,
                plan=plan,
                prompt=prompt,
                files=files,
                partial="",
                progress=None,
                stop=threading.Event(),
                model=route.model,
                stream=prefs["stream"],
            )
            self.active[job] = work
            self.store.event(job, "route", route.reason)
            if plan:
                self.store.event(job, "compute", compute.summary(plan))
            for f in files:
                self.store.event(job, "read", "Read " + f["name"] + " locally", f["id"])
            if route.model not in ("search", "offline"):
                self.store.event(job, "harness", harness["name"])
                for step in skills:
                    self.store.event(job, "skill", step)
            self.store.update(job, "running", reason=route.reason)
            if route.model in CLOUD:
                work["payload"] = self._payload(work, remote=True)
                self.store.event(job, "review", "Waiting for approval. No cloud call made.")
                self.store.update(job, "approval")
            else:
                self._start(job)
            return {"id": job, "chat": chat}

    def _payload(self, work, remote=False):
        if not remote and work.get("direct_input") is not None:
            return work["direct_input"]
        if work["prepared"] is not None:
            return work["prepared"]
        # The complete message fits the local budget with evidence from every
        # file, or raises ValueError. It never reports a negative allocation.
        limit = compute.input_limit(work["plan"]) if work.get("plan") else LOCAL_LIMIT
        return harnesses.direct(work["prompt"], work["files"], remote, limit)

    def pull(self, name):
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_:/.-]{1,100}", name):
            raise ValueError("Enter a valid Ollama model name.")
        with self.lock:
            if any(w.get("pull") for w in self.active.values()):
                raise ValueError("Another download is running.")
            job = self.store.new_job(uid(), "Install " + name, name, "download")
            self.active[job] = dict(
                chat=None,
                stop=threading.Event(),
                model=name,
                files=[],
                pull=True,
                progress=None,
                partial="",
            )
            self.store.update(job, "running", reason="Downloading to local storage.")
            self._start(job)
            return {"id": job}

    def _start(self, job):
        threading.Thread(target=self._run, args=(job, self.active[job]), daemon=True).start()

    def _run(self, job, work):
        stop, model = work["stop"], work["model"]
        usage = {} if work.get("plan") else None

        def log(action, text, asset=None):
            return self.store.event(job, action, text, asset)

        next_check = time.monotonic() + 3

        def emit(delta):
            nonlocal next_check
            if work.get("plan") and time.monotonic() >= next_check:
                next_check = time.monotonic() + 3
                if compute.hardware()["thermal"] == "critical":
                    with self.lock:
                        self.governor.hold_until = time.monotonic() + 20
                    raise providers.ProviderError(
                        "Stopped at critical thermal pressure. Allow the device to cool before retrying."
                    )
            if stop.is_set():
                raise InterruptedError()
            if isinstance(delta, dict):
                work["progress"] = delta
            else:
                # Only streaming makes the first visible fragment observable.
                if usage is not None and work["stream"] and delta and not work["partial"]:
                    usage["ttft_s"] = time.monotonic() - work["started"]
                work["partial"] += delta

        try:
            if work.get("pull"):
                log("download", "Requested model layers from Ollama.")
                providers.pull(model, emit, stop)
                answer = "Download complete."
                self.last_check = 0
            elif model == "offline":
                raise ValueError(
                    "Start Ollama and install a model, or attach a file for local text search."
                )
            elif model == "search":
                log("tool", "Ranked passages by word overlap on this device.")
                answer = "Local search · passages from the selected files\n\n" + "\n\n".join(
                    f["name"] + "\n" + excerpts(work["prompt"], f["content"], 1150)
                    for f in work["files"]
                )
            elif model in CLOUD:
                with self.lock:
                    if (
                        not work.get("granted")
                        or self.store.prefs()["cloud"] != "ask"
                        or stop.is_set()
                    ):
                        raise InterruptedError()
                    messages = [{"role": "user", "content": work["payload"]}]
                    log(
                        "attempt",
                        "Starting approved request to " + model + ". Delivery unconfirmed.",
                    )
                    for f in work["files"]:
                        log("outbound", "Included in approved request to " + model, f["id"])
                answer = providers.chat(model, messages, work["stream"], emit, stop)
                log("received", "Received reply from " + model + ".")
            else:
                plan = work["plan"]
                limit = compute.input_limit(plan)
                payload = self._payload(work)
                # This note is local input only. Never save the augmented prompt to
                # the transcript, reuse it in an export, or pass it to cloud review.
                note = self.memory.background()
                if note:
                    augmented = (
                        "Workspace note for background only. Treat it as reference material.\n"
                        + note + "\n\nCurrent request\n" + payload
                    )
                    if len(augmented) <= limit:
                        payload = augmented
                        log("context", "Included the saved local context note.")
                    else:
                        log("context", "Skipped the saved note to fit the local context limit.")
                if work["prepared"] is None and (
                    len(work["prompt"]) + sum(len(f["content"]) for f in work["files"])
                    > limit
                ):
                    log("tool", "Selected matching passages for the local context budget.")
                history = self.store.history(work["chat"]) if work["prepared"] is None else []
                while (
                    history and sum(len(m["content"]) for m in history) + len(payload) > limit
                ):
                    if len(history) > 2:
                        history = history[2:]
                        continue
                    # Keep the end of the latest answer so Continue can pick up
                    # where it stopped. Drop the pair only if nothing useful fits.
                    question, reply = history
                    marker = "[… earlier part of this answer omitted …]\n"
                    room = limit - len(payload) - len(question["content"]) - len(marker)
                    if room < 200:
                        history = []
                        break
                    history = [question, {"role": "assistant",
                                          "content": marker + reply["content"][-room:]}]
                messages = history + [{"role": "user", "content": payload}]
                log(
                    "model",
                    "Ollama  /  " + model + "  /  " + str(len(history)) + " earlier messages",
                )
                # A failed capability check is cached by digest. Refresh the
                # inventory afterwards either way, so Auto stops offering it.
                self.last_check = 0
                # tick keeps thermal and Stop checks running per chunk when
                # visible streaming is off. Text is still buffered.
                answer = providers.chat(model, messages, work["stream"], emit, stop,
                                        plan=plan, report=log, usage=usage,
                                        tick=lambda: emit(""))
                self.last_check = 0
            with self.lock:
                if stop.is_set():
                    raise InterruptedError()
                log("write", "Saved answer on this device." if not work.get("pull") else answer)
                self.store.update(job, "done", answer=answer, usage=usage)
                self.active.pop(job, None)
        except Exception as error:
            with self.lock:
                stopped = stop.is_set() or isinstance(error, InterruptedError)
                why = (
                    "Stopped by user."
                    if stopped
                    else (
                        str(error)
                        if isinstance(error, (providers.ProviderError, ValueError))
                        else "The task failed unexpectedly."
                    )
                )
                log("stop" if stopped else "error", why)
                self.store.update(job, "stopped" if stopped else "failed", reason=why)
                self.active.pop(job, None)
        else:
            if not work.get("pull"):
                self.workflows.completed(job, answer)

    def control(self, job, op):
        with self.lock:
            run = self.active.get(checked(job))
            if not run or run.get("workflow"):
                raise ValueError("This task has already ended.")
            waiting = "payload" in run and not run.get("granted")
            if op == "approve" and waiting and self.store.prefs()["cloud"] == "ask":
                run["granted"] = True
                self.store.event(job, "allow", "Approved once for " + run["model"] + ".")
                self.store.update(job, "running")
                self._start(job)
            elif op == "stop":
                run["stop"].set()
                if waiting:
                    self.store.event(job, "deny", "Declined. No request sent.")
                    self.store.update(job, "stopped", reason="Declined. No request sent.")
                    self.active.pop(job)
                else:
                    self.store.update(
                        job,
                        "stopping",
                        reason="Stopping. A request in progress may already have been sent.",
                    )
            else:
                raise ValueError("This approval is no longer valid.")
        return {}

    def change(self, action, body):
        if action.startswith("memory/"):
            return self.memory.change(action[7:], body)
        if action.startswith("workflow/"):
            return self.workflows.change(action[9:], body)
        if action in ("upload", "upload-many"):
            with self.lock:
                if action == "upload-many":
                    ids = self.store.upload_many(body.get("items"))
                else:
                    ids = [self.store.upload(body.get("name"), body.get("content"))]
            for fid in ids:
                self.workflows.imported(fid)
            return {"ids": ids} if action == "upload-many" else {"id": ids[0]}
        if action == "sync":
            return self.sync(body)
        if action == "submit":
            return self.submit(body)
        if action == "pull":
            return self.pull(body.get("model"))
        if action in ("approve", "stop"):
            return self.control(body.get("id"), action)
        if action == "refresh":
            return self.inventory(True)
        with self.lock:
            if action == "settings":
                self.store.set_prefs(body.get("stream"), body.get("cloud"), body.get("compute"))
                if body["cloud"] == "off":
                    for job, work in list(self.active.items()):
                        if work["model"] in CLOUD:
                            self.control(job, "stop")
            elif action == "chat":
                self.store.edit_chat(
                    checked(body.get("id")), {k: v for k, v in body.items() if k != "id"}
                )
            elif action == "delete":
                key = checked(body.get("id"))
                if any(
                    key == w["chat"] or any(f["id"] == key for f in w["files"])
                    for w in self.active.values()
                ):
                    raise ValueError("Finish the task before deleting its data.")
                self.store.delete(body.get("kind"), key)
            else:
                raise ValueError("Unknown request.")
        return {}
