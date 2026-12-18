"""The router owns the boundary between a proposed request and a real call."""

import hashlib
import hmac
import json
import os
import platform
import re
import shutil
import sys
import threading
import time

from . import cli_cloud, cli_image, compute, harnesses, helper_setup, providers
from .router import CLOUD, LOCAL_LIMIT, decide, excerpts
from .store import Store, uid
from .workflows import Workflows
from .memory import Memory
from . import skills as skill_library


class StaleTurn(ValueError):
    """The client is replying to a transcript that has since changed."""


def checked(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Invalid identifier.")
    return value


PREF_KEYS = ("stream", "cloud", "compute")


def prefs_revision(prefs):
    """Opaque content version of the saved preferences, for stale-window checks."""
    text = json.dumps(prefs, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def consent_digest(token, job, model, provider_model, message, image=None):
    """Bind one review opening to the exact message, provider and provider model."""
    fields = [token, job, model, provider_model, message]
    if image:
        fields.append(image.fingerprint())
    text = json.dumps(fields, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


CLOSING = "AI OS is shutting down. Try again after it restarts."
# Shutdown outcomes. A visible partial is kept, exactly as after a user stop.
SHUTDOWN_STOP = "Stopped because AI OS shut down."
SHUTDOWN_DECLINE = "Declined because AI OS shut down. No request sent."


def harness_modes(events):
    return {
        event["job"]: (event.get("asset") or harnesses.BY_NAME.get(event["label"], "direct"))
        for event in events
        if event["action"] == "harness"
    }


def live_turn(work):
    """The connected chat gets only assistant text and fixed, non-sensitive progress."""
    result = {"answer": work["partial"]}
    if "cli_started" in work:
        result.update(cli_stage=work.get("cli_stage", "checking"),
                      cli_seconds=max(0, int(time.monotonic() - work["cli_started"])))
    return result


class Engine:
    def __init__(self, home):
        self.store = Store(home)
        self.lock = threading.RLock()
        self.active = {}
        self.governor = compute.Governor()
        self.catalog = None
        self._monitor_revision = None
        self._monitor_usage = None
        self._catalog_lock = threading.Lock()
        self._catalog_sequence = 0
        self.last_check = 0
        # Final outcomes whose write failed. Retried, never re-run.
        self._unsettled = {}
        self._retry_at = 0
        # Set once shutdown starts: no new generation, download, approval or import.
        self.closing = threading.Event()
        # Set if shutdown gave up waiting. A straggler then keeps its outcome in
        # memory and never writes after the lease is handed to a successor.
        self._released = False
        self.memory = Memory(self.store)
        self.skills = skill_library.Library(self)
        self.workflows = Workflows(self)

    def _invalidate_inventory(self):
        # A scan started before an install or capability check may still return.
        with self._catalog_lock:
            self._catalog_sequence += 1
            self.catalog = None

    def inventory(self, force=False):
        with self._catalog_lock:
            if not force and self.catalog is not None and time.monotonic() - self.last_check <= 12:
                return self.catalog
            self._catalog_sequence += 1
            ticket = self._catalog_sequence
        # Keep both the engine and catalog locks free while probing Ollama.
        result = providers.inventory()
        with self._catalog_lock:
            if ticket == self._catalog_sequence:
                self.catalog = result
                self.last_check = time.monotonic()
            return self.catalog if self.catalog is not None else result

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
                job: (live_turn(work) if chat and work["chat"] == chat
                      else {"progress": work["progress"]})
                for job, work in self.active.items()
                if work.get("pull") or (chat and work["chat"] == chat)
            }

        with self.lock:
            # Retry unsaved outcomes once space returns, at most every few seconds.
            if self._unsettled and time.monotonic() >= self._retry_at:
                self._settle()
            if body.get("brief") is True and since == self.store.revision + chat:
                return {"updates": updates()}

            # During an approved CLI call (and on the poll that picks up its
            # result), use the last model list. A local probe can block for
            # seconds even when the CLI has already finished.
            cli_chat = any(w.get("model") in cli_cloud.COMMANDS and w["chat"] == chat
                           for w in self.active.values())
            foreground = body.get("brief") is True or cli_chat
        with self._catalog_lock:
            inventory = self.catalog if foreground else None
        if inventory is None and cli_chat:
            # A model install can invalidate the catalog between review and
            # approval. Never put an Ollama scan on a CLI's critical path.
            # Leave the cache empty so the next regular poll can refresh it.
            inventory = dict(cloud=providers.configured_cloud(), models=[], online=False)
        if inventory is None:
            inventory = self.inventory()
        with self.lock:
            # Workflow recovery can change the cursor. Capture it after
            # recovery and read every part of the view from one snapshot.
            with self.workflows.snapshot() as workflows:
                revision = self.store.revision + chat
                fresh = since != revision
                rows = self.store.state()
                turns = self.store.messages(chat) if fresh and chat else []
            result = {"revision": revision, "state": self._state_view(rows, inventory, workflows)}
            if fresh:
                result["turns"] = self._turns(turns)
            else:
                result["updates"] = updates()
            return result

    def state(self, inventory=None):
        if inventory is None:
            inventory = self.inventory()
        with self.lock:
            with self.workflows.snapshot() as workflows:
                rows = self.store.state()
            return self._state_view(rows, inventory, workflows)

    def _state_view(self, state, inventory, workflows):
        """Add live data after releasing the vault lock. Hold self.lock."""
        if self._unsettled:
            state["storage_warning"] = (
                "Some results are only in memory. Free disk space and keep this workspace "
                "open while it retries saving."
            )
        modes = harness_modes(state["events"])
        for item in state["jobs"]:
            if item["kind"] == "chat":
                item["harness"] = modes.get(item["id"], "direct")
            pending = self._unsettled.get(item["id"])
            if pending:
                item["status"] = pending["status"]
                item["reason"] = pending["changes"].get("reason", item["reason"])
            if item["id"] in self.active:
                # Progress only. A pending cloud message is loaded on demand by
                # the person who opens its review, never in ordinary sync.
                item["progress"] = self.active[item["id"]]["progress"]
        plan = self.governor.snapshot(inventory, state["prefs"].get("compute", "auto"))
        state.update(
            # Active reviews stay visible even after newer jobs push them out of
            # the bounded activity feed. Summaries only, never the message body.
            reviews=self._pending_reviews(),
            prefs_revision=prefs_revision(state["prefs"]),
            workflows=workflows,
            compute=plan,
            suggestions=compute.suggestions(plan["hardware"], inventory["models"]),
            inventory=inventory,
            harnesses=harnesses.HARNESSES + [skill_library.card(row) for row in state.pop("saved_skills", [])],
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

    def _waiting(self, job):
        run = self.active.get(job)
        if (
            not run
            or run.get("workflow")
            or "payload" not in run
            or run.get("granted")
            or run.get("model") not in CLOUD
        ):
            return None
        return run

    def _pending_reviews(self):
        return [
            dict(id=job, chat=run["chat"], model=run["model"],
                 title=str(run.get("prompt") or "")[:100])
            for job in list(self.active)
            for run in [self._waiting(job)]
            if run is not None
        ]

    def review(self, job, *, images=True):
        """Return the exact pending cloud message once its reviewer opens it.

        Each opening issues a fresh consent token, which replaces any earlier one,
        so only the most recently shown preview can be approved, and only once.
        """
        with self.lock:
            job = checked(job)
            run = self._waiting(job)
            if run is None:
                raise ValueError("Request no longer pending.")
            if self.store.prefs()["cloud"] != "ask":
                raise ValueError("Cloud access is off. No request sent.")
            image = run.get("image")
            if image and not images:
                raise ValueError("Refresh AI OS to review the attached image.")
            provider_model = providers.cloud_model(run["model"])
            if run["model"] in cli_cloud.COMMANDS:
                run["reviewed_cli"] = cli_cloud.identity(run["model"])
                if not run["reviewed_cli"]:
                    run.pop("consent", None)
                    raise ValueError("CLI unavailable. Check its path on the AI OS host.")
            token = uid()
            digest = consent_digest(token, job, run["model"], provider_model, run["payload"], image)
            # Both choices belong to one review. Using either consumes both.
            quick = None
            if (run["model"] == "codex-cli" and provider_model == cli_cloud.DEFAULT_MODEL
                    and not image and not run["files"] and run["payload"] == run["prompt"]
                    and len(run["payload"]) <= 512):
                quick = consent_digest(token + "/quick", job, run["model"], provider_model, run["payload"])
            run["consent"] = (token, digest, quick)
            return dict(
                id=job,
                chat=run["chat"],
                model=run["model"],
                provider_model=provider_model,
                message=run["payload"],
                digest=digest,
                **({"quick_digest": quick} if quick else {}),
                **({"image": image.encoded(), "mime": image.mime} if image else {}),
            )

    def messages(self, chat):
        with self.lock:
            return self._turns(self.store.messages(checked(chat)))

    def _turns(self, rows):
        """Overlay unsaved outcomes and live partial answers. Hold self.lock."""
        for row in rows:
            row["harness"] = harness_modes(row["events"]).get(row["id"], "direct")
            pending = self._unsettled.get(row["id"])
            if pending:
                row["status"] = pending["status"]
                row.update({k: v for k, v in pending["changes"].items() if k in ("answer", "reason")})
            if row["id"] in self.active:
                row.update(live_turn(self.active[row["id"]]))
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
        key = body.get("harness", "direct")
        imported = isinstance(key, str) and re.fullmatch(r"skill-[a-f0-9]{64}", key)
        if not imported:
            harness = harnesses.validate(key, len(ids))
        if "images" in body:
            raise ValueError("Attach one PNG or JPEG using the image field.")
        selected = body.get("model")
        image = None
        if "image" in body:
            if (not isinstance(selected, str) or selected in ("auto", "search", "offline")
                    or (selected in CLOUD and selected not in cli_cloud.COMMANDS)):
                raise ValueError("Choose an installed vision model, Claude Code CLI or Codex CLI for images.")
            image = cli_image.parse(body["image"])
        # Bind retries to the client intent, including file order and the *original*
        # blank chat ID. The chosen model and a new chat ID are server decisions.
        expected = None
        if "expected_last_turn" in body:
            if not body.get("chat"):
                raise ValueError("A follow-up needs an existing conversation.")
            expected = checked(body["expected_last_turn"])
        receipt = None
        if "request_id" in body:
            identity = checked(body["request_id"])
            request = [body.get("chat") or "", prompt, body.get("model", "auto"), key, ids]
            if expected is not None:
                request.append(expected)
            if image:
                request.append(image.fingerprint())
            digest = hashlib.sha256(json.dumps(request, separators=(",", ":")).encode()).hexdigest()
            receipt = (identity, digest)
        if selected == "search":
            # File search only reads the selected documents. A slow or
            # unavailable model service must not delay submission or replay.
            inventory = dict(models=[], cloud=[])
        elif isinstance(selected, str) and selected in cli_cloud.COMMANDS:
            # An explicit CLI route has no dependency on local model discovery.
            inventory = dict(models=[], cloud=[selected] if cli_cloud.identity(selected) else [])
        else:
            inventory = self.inventory()
        with self.lock:
            if self.closing.is_set():
                raise ValueError(CLOSING)
            # Pending outcomes keep their own write, separate from this request.
            self._settle()
            previous, prefs, files, saved_skill = self._submit_reads(
                receipt, chat, expected, ids, key if imported else None)
            if previous:
                return previous
            # A lost receipt remains replayable even if the model was removed.
            # New image jobs must target an explicit model, never Auto.
            if image and selected not in cli_cloud.COMMANDS and not any(
                    m["name"] == selected and providers.supports_vision(m)
                    for m in inventory["models"]):
                raise ValueError("Choose an installed vision model, Claude Code CLI or Codex CLI for images.")
            question = prompt
            if imported:
                harness = saved_skill
                question = skill_library.PREFIX + harness["content"] + skill_library.REQUEST + prompt
            size = len(question) + sum(len(f["content"]) for f in files)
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
            sampled = 0
            if key == "direct" and plan:
                # Refuse before publishing the job, while the draft is editable.
                # Without files the question alone must still fit the plan.
                direct_input, sampled = harnesses.direct_details(prompt, files, limit=compute.input_limit(plan))
            if key != "direct":
                if route.model in ("offline", "search"):
                    raise ValueError(
                        "This harness needs a chat model. Choose Direct to use File search."
                    )
                limit = compute.input_limit(plan) if plan else LOCAL_LIMIT
                if imported:
                    if plan and len(question) > limit:
                        raise ValueError(f"This skill and question need {len(question):,} characters. "
                                         f"Use a shorter skill or question to fit the {limit:,}-character local budget.")
                    prepared, sampled = harnesses.direct_details(
                        question, files, remote=route.model in CLOUD, limit=limit, rank_by=prompt)
                    skills = ["Reviewed instructions · SHA-256 " + key[6:18]]
                else:
                    prepared, skills = harnesses.prepare(
                        key, prompt, files, remote=route.model in CLOUD, limit=limit,
                    )
            work = dict(
                chat=chat,
                started=time.monotonic(),
                prepared=prepared,
                direct_input=direct_input,
                plan=plan,
                prompt=prompt,
                image=image,
                files=files,
                partial="",
                progress=None,
                stop=threading.Event(),
                model=route.model,
                stream=prefs["stream"],
            )
            events = [("route", route.reason)]
            if image:
                destination = "CLI review" if route.model in CLOUD else "local Ollama"
                events.append(("image", f"Attached one {image.mime} for {destination}. Image is not saved in chat."))
            if plan:
                events.append(("compute", compute.summary(plan)))
            for f in files:
                events.append(("read", "Read " + f["name"] + " locally", f["id"]))
            if sampled:
                events.append(("tool", f"Selected passages from {sampled} of {len(files)} sources "
                                       "to fit the local context budget."))
            if route.model not in ("search", "offline"):
                events.append(("harness", harness["name"], key if imported else None))
                events.extend(("skill", step) for step in skills)
            status = "running"
            if route.model in CLOUD:
                work["payload"] = self._payload(work, remote=True)
                events.append(("review", "Waiting for approval. No cloud call made."))
                status = "approval"
            # One write for the job and its opening events. Nothing is reserved
            # or shown unless it commits.
            with self.store.batch():
                job = self.store.new_job(chat, prompt, route.model, receipt=receipt)
                for event in events:
                    self.store.event(job, *event)
                self.store.update(job, status, reason=route.reason)
            self.active[job] = work
            if status == "running":
                self._launch(job, work, "failed", "Could not start the task. Try again.")
            return {"id": job, "chat": chat}

    def _submit_reads(self, receipt, chat, expected, ids, skill_id):
        """Everything submit needs from the workspace, from one decrypted snapshot.

        Hold self.lock. Return (previous, prefs, files, skill); previous is the saved
        reply for an exact retry, in which case nothing else is read. Read-only:
        the vault publishes nothing for it, so a successful chat still costs
        exactly the job write in submit and the outcome write when it ends.

        Checks keep their original order: a lost-reply retry is answered before
        the stale-turn and busy checks, and those come before attachment errors.
        Only in-memory checks and store reads run under the batch. A raised
        ValueError (or StaleTurn) leaves it unchanged and releases the vault lock;
        nothing here catches an error from a nested store call, which would
        otherwise turn it into a failed batch.
        """
        with self.store.batch() as db:
            if receipt:
                previous = self.store.submission(*receipt)
                if previous:
                    return previous, None, None, None
            if expected is not None:
                # Enforce the transcript the sender saw. Other clients can
                # append or delete turns between rendering and clicking Send.
                latest = db.execute(
                    "SELECT id FROM jobs WHERE chat=? AND kind='chat' ORDER BY rowid DESC LIMIT 1",
                    (chat,),
                ).fetchone()
                if latest is None or latest["id"] != expected:
                    raise StaleTurn("This conversation changed or was deleted. Review the latest messages and try again.")
            # The transcript overlays unsaved outcomes. Local inference reads
            # committed history only. If settlement just failed again, do not
            # send a follow-up without the reply its author is looking at.
            if self._unsettled and any(
                row[0] in self._unsettled for row in db.execute(
                    "SELECT id FROM jobs WHERE chat=? AND kind='chat'", (chat,))
            ):
                raise ValueError(
                    "The previous reply is still waiting to be saved. "
                    "Check free disk space and try again."
                )
            if any(w["chat"] == chat for w in self.active.values()):
                raise ValueError("Finish or stop the previous turn first.")
            if len(self.active) >= 4:
                raise ValueError("Finish another task first.")
            prefs = self.store.prefs()
            files = [self.store.file(fid) for fid in ids]
            skill = self.skills.get(skill_id) if skill_id else None
        return None, prefs, files, skill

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
            if self.closing.is_set():
                raise ValueError(CLOSING)
            self._settle()
            for job, work in self.active.items():
                if work.get("pull"):
                    if work["model"].lower() == name.lower():
                        return {"id": job, "shared": True}
                    raise ValueError("Another download is running.")
            entry, owner = helper_setup.DOWNLOADS.claim(name, "engine")
            try:
                where = ("the host computer through the VM relay" if entry.host == "guest"
                         else "this computer's model drive")
                reason = ("Downloading to " if owner else "Sharing the running download to ")
                with self.store.batch():
                    job = self.store.new_job(uid(), "Install " + name, name, "download")
                    self.store.update(job, "running", reason=reason + where + ".")
                work = self.active[job] = dict(
                    chat=None, stop=threading.Event(), model=name, files=[], pull=True,
                    progress=entry.progress, partial="", download=entry, owner=owner,
                )
                self._launch(job, work, "failed", "Could not start the download. Try again.")
            except Exception as exc:
                if owner and not entry.done.is_set():
                    helper_setup.DOWNLOADS.release(entry, exc)
                raise
            return {"id": job}

    def _start(self, job):
        threading.Thread(target=self._run, args=(job, self.active[job]), daemon=True).start()

    def _launch(self, job, work, status, why):
        """Start a committed job, or release its reservation and record why it did not run."""
        try:
            if self.closing.is_set():
                # Shutdown began after this caller's own closing check.
                raise RuntimeError("closing")
            self._start(job)
        except Exception:
            work.setdefault("log", []).append(("error", why, None, time.time()))
            self._finish(job, work, status, reason=why)
            raise ValueError(why) from None

    def _finish(self, job, work, status, *, usage=None, **changes):
        """Publish the final outcome before releasing the active reservation.

        Hold self.lock. Never raises. If storage fails, the outcome stays pending,
        is shown in state and is retried. The task itself never runs again.
        """
        events = work.pop("log", [])
        earlier = self._unsettled.pop(job, None)
        if earlier:
            events = earlier["events"] + events
        self._unsettled[job] = dict(events=events, status=status, usage=usage, changes=changes)
        try:
            if self._settle():
                return True
            # Nothing new was committed. Make polling clients refresh the overlay.
            self.store.revision = uid()
            return False
        finally:
            if self.active.get(job) is work:
                del self.active[job]

    def _settle(self):
        """Write every pending outcome in one transaction. Hold self.lock."""
        if not self._unsettled:
            return True
        if self._released:
            # The lease may already belong to a successor. Keep it in memory only.
            return False
        pending = list(self._unsettled.items())
        try:
            with self.store.batch():
                for job, entry in pending:
                    self.store.record_outcome(job, entry["events"], entry["status"],
                                      usage=entry["usage"], **entry["changes"])
        except Exception:
            self._retry_at = time.monotonic() + 5
            return False
        for job, entry in pending:
            if self._unsettled.get(job) is entry:
                del self._unsettled[job]
        return True

    def _flush(self, job, work):
        """Durably save buffered events before a step that must leave a record."""
        events = work.get("log")
        if self._released:
            raise RuntimeError("The workspace was released.")
        if events:
            self.store.record_outcome(job, events)
            work["log"] = []

    def _run(self, job, work):
        stop, model = work["stop"], work["model"]
        usage = {} if work.get("plan") else None
        work.setdefault("log", [])

        def log(action, text, asset=None):
            # Buffered. Saved with the next checkpoint or the final status, so a
            # job costs a few snapshot writes instead of one per entry.
            work["log"].append((action, text, asset, time.time()))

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
                entry = work.get("download")
                if entry is None:
                    entry, work["owner"] = helper_setup.DOWNLOADS.claim(model, "engine")
                if work["owner"]:
                    log("download", "Requested model layers from Ollama (" + entry.host + ").")
                    try:
                        with helper_setup.library_guard(model):
                            helper_setup.DOWNLOADS.run(entry, True, emit, stop,
                                                       helper_setup.library_preflight())
                    except BaseException as error:
                        # Preflight or guard refusals end the entry so a retry can start.
                        if not entry.done.is_set():
                            helper_setup.DOWNLOADS.release(entry, error)
                        raise
                else:
                    log("download", "Following the download already running (" + entry.host + ").")
                    helper_setup.DOWNLOADS.run(entry, False, emit, stop)
                answer = "Download complete."
                # Late cancellation cannot undo a verified, finished install.
                work["completed"] = True
                self._invalidate_inventory()
            elif model == "offline":
                raise ValueError(
                    "Start Ollama and install a model, or attach a file for local text search."
                )
            elif model == "search":
                log("tool", "Searched for literal text, then ranked partial matches when needed.")
                answer = "Local search · passages from the selected files\n\n" + "\n\n".join(
                    f["name"] + "\n" + excerpts(work["prompt"], f["content"], 1150, matches_only=True)
                    for f in work["files"]
                )
            elif model in CLOUD:
                with self.lock:
                    if (
                        self.closing.is_set() or not work.get("granted")
                        or self.store.prefs()["cloud"] != "ask"
                        or stop.is_set()
                    ):
                        raise InterruptedError()
                    messages = [{"role": "user", "content": work["payload"]}]
                    before = len(work["log"])
                    log(
                        "attempt",
                        "Starting approved request to " + model + ". Delivery unconfirmed.",
                    )
                    for f in work["files"]:
                        log("outbound", "Included in approved request to " + model, f["id"])
                    # Nothing leaves the device unless this record is saved first.
                    try:
                        self._flush(job, work)
                    except Exception:
                        del work["log"][before:]
                        raise ValueError("Could not save the request record. No request was sent.") from None
                if model in cli_cloud.COMMANDS:
                    # CLI calls are confined to this approved branch. Local agent,
                    # workflow and Ollama transports cannot invoke a CLI.
                    def preview(stage, text="", replace=False):
                        if stop.is_set():
                            raise InterruptedError()
                        work["cli_stage"] = stage
                        if text and work["stream"]:
                            text.encode("utf-8")
                            work["partial"] = text if replace else work["partial"] + text

                    if work.get("quick"):
                        log("route", "Quick reply · compact chat instructions and low reasoning effort.")
                    try:
                        answer = cli_cloud.generate(
                            model, messages[0]["content"], stop, work["approved_model"],
                            reviewed=work["reviewed_cli"], image=work.get("image"),
                            update=preview, quick=work.get("quick", False))
                    except cli_cloud.CliError as error:
                        raise providers.ProviderError(str(error)) from None
                else:
                    answer = providers.chat(model, messages, work["stream"], emit, stop)
                log("received", "Received reply from " + model + ".")
            else:
                if stop.is_set():
                    # Stopped (for example by shutdown) before it began: no call.
                    raise InterruptedError()
                plan = work["plan"]
                limit = compute.input_limit(plan)
                payload = self._payload(work)
                if len(payload) > limit:
                    # Backstop. Submit refuses first. Never send, or truncate,
                    # a current message over the plan's input budget.
                    raise ValueError(
                        f"The request needs {len(payload):,} characters, over the "
                        f"{limit:,}-character local input budget. No request was sent."
                    )
                # This note is local input only. Never save the augmented prompt to
                # the transcript, reuse it in an export, or pass it to cloud review.
                # Use the latest note and history from one consistent snapshot.
                # Release the file lock before constructing or sending the prompt.
                with self.store.batch():
                    note = self.memory.background()
                    history = self.store.history(work["chat"]) if work["prepared"] is None else []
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
                self._invalidate_inventory()
                # tick keeps thermal and Stop checks running per chunk when
                # visible streaming is off. Text is still buffered.
                answer = providers.chat(model, messages, work["stream"], emit, stop,
                                        plan=plan, report=log, usage=usage,
                                        tick=lambda: emit(""),
                                        **({"image": work["image"]} if work.get("image") else {}))
                self._invalidate_inventory()
            with self.lock:
                # chat() raises once stop is set, so a returned answer is whole.
                # A user stop still discards it; shutdown keeps what was received.
                if stop.is_set() and not work.get("completed") and not work.get("shutdown"):
                    raise InterruptedError()
                log("write", "Saved answer on this device." if not work.get("pull") else answer)
                saved = self._finish(job, work, "done", answer=answer, usage=usage)
        except Exception as error:
            with self.lock:
                stopped = stop.is_set() or isinstance(error, InterruptedError)
                why = (
                    (SHUTDOWN_STOP if work.get("shutdown") else "Stopped by user.")
                    if stopped
                    else (
                        str(error)
                        if isinstance(error, (providers.ProviderError, ValueError))
                        else "The task failed unexpectedly."
                    )
                )
                log("stop" if stopped else "error", why)
                # A CLI preview is provisional until the terminal event and exit
                # status agree. Never commit rejected CLI text to the workspace.
                partial = {}
                if model not in cli_cloud.COMMANDS and work.get("partial") and not work.get("pull"):
                    partial["answer"] = work["partial"]
                self._finish(job, work, "stopped" if stopped else "failed", reason=why, **partial)
        else:
            # Hooks see only answers that are saved. A pending answer is kept
            # for retry but does not trigger automation later.
            # Workflows are closing during shutdown and accept no new runs.
            if (saved and not work.get("pull") and not self.closing.is_set()
                    and not (usage or {}).get("incomplete")):
                self.workflows.completed(job, answer)

    def _consent(self, job, run, digest):
        """Consume the one-use consent and confirm it matches what is about to be sent."""
        consent = run.pop("consent", None)
        if consent is None or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            return False
        token, issued, quick = consent
        use_quick = quick is not None and hmac.compare_digest(quick, digest)
        if use_quick:
            token, issued = token + "/quick", quick
        if run["model"] in cli_cloud.COMMANDS and (
                not run.get("reviewed_cli") or run["reviewed_cli"] != cli_cloud.identity(run["model"])):
            return False
        provider_model = providers.cloud_model(run["model"])
        current = consent_digest(token, job, run["model"], provider_model, run["payload"], run.get("image"))
        if hmac.compare_digest(digest, issued) and hmac.compare_digest(current, issued):
            run["approved_model"] = provider_model
            run["quick"] = use_quick
            return True
        return False

    def control(self, job, op, digest=None):
        with self.lock:
            self._settle()
            run = self.active.get(checked(job))
            if not run or run.get("workflow"):
                raise ValueError("This task has already ended.")
            waiting = "payload" in run and not run.get("granted")
            if op == "approve" and self.closing.is_set():
                # Shutdown declines every review. Never start a paid request now.
                raise ValueError(CLOSING)
            if op == "approve" and waiting and self.store.prefs()["cloud"] == "ask":
                # Approval is bound to the exact preview the reviewer opened. A
                # missing, stale or reused digest fails closed without sending.
                if not self._consent(job, run, digest):
                    raise ValueError(
                        "Open Review again. This approval does not match the current request."
                    )
                # Save the approval before granting it. If this write fails the
                # review stays pending and nothing is sent.
                self.store.record_outcome(
                    job, [("allow", "Approved once for " + run["model"] + ".", None, time.time())],
                    "running",
                )
                run["granted"] = True
                if run["model"] in cli_cloud.COMMANDS:
                    run["cli_started"] = time.monotonic()
                # Never reuse an approval whose worker did not start.
                self._launch(job, run, "interrupted",
                             "Could not start the approved request. No request was sent. "
                             "Submit it again to review.")
            elif op == "stop":
                run["stop"].set()
                # A Library follower may be sleeping between progress updates.
                # Signal its exact transfer now, before a short pull can finish.
                entry = run.get("download")
                if entry is not None and not entry.done.is_set():
                    entry.cancel.set()
                if waiting:
                    why = "Declined. No request sent."
                    run.setdefault("log", []).append(("deny", why, None, time.time()))
                    # Releases the reservation even if storage is unavailable.
                    self._finish(job, run, "stopped", reason=why)
                else:
                    try:
                        self.store.update(
                            job,
                            "stopping",
                            reason="Stopping. A request in progress may already have been sent.",
                        )
                    except Exception:
                        # Informational only. The worker saves the final status.
                        pass
            else:
                raise ValueError("This approval is no longer valid.")
        return {}

    def shutdown(self, timeout=5.0):
        """Quiesce engine workers before the service releases its lease.

        Call from the shutdown path, never from a signal handler: it takes the
        engine lock (bounded) and waits. It rejects new work, declines every
        unapproved cloud review, signals every engine worker to stop, then waits
        up to timeout seconds, without holding the lock, for their outcomes and
        any earlier unsaved outcomes to be written. A visible partial is saved
        as after a user stop. Nothing is sent or re-run to wind down, and a
        stalled worker is abandoned at the deadline: afterwards the engine
        writes no outcome, so nothing lands after the lease is released.

        Workflow model calls (workflow=True) belong to Workflows.close.
        Return True if every engine worker ended and every outcome is saved.
        """
        deadline = time.monotonic() + timeout
        self.closing.set()
        if self.lock.acquire(timeout=max(0.0, timeout)):
            try:
                self._signal_workers(decline=True)
            finally:
                self.lock.release()
        else:
            # A stuck lock holder. Stop events are thread safe; reviews stay
            # pending and startup recovery marks them interrupted.
            self._signal_workers(decline=False)
        next_retry = 0.0
        while True:
            left = deadline - time.monotonic()
            if self.lock.acquire(timeout=max(0.0, min(left, 0.25))):
                try:
                    busy = any(not w.get("workflow") for w in list(self.active.values()))
                    if self._unsettled and time.monotonic() >= next_retry:
                        # One transaction for every pending outcome. Disk writes only.
                        self._settle()
                        next_retry = time.monotonic() + 0.5
                    if not busy and not self._unsettled:
                        self._released = True
                        return True
                finally:
                    self.lock.release()
            if left <= 0:
                break
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
        # Abandon stragglers. Plain attribute store: no lock needed.
        self._released = True
        return False

    def _signal_workers(self, decline):
        """Ask every engine worker to stop. Hold self.lock if decline is True."""
        try:
            runs = list(self.active.items())
        except RuntimeError:  # Changed during the copy without the lock.
            runs = []
        for job, work in runs:
            if work.get("workflow"):
                continue
            if not work["stop"].is_set():
                # Not already stopped by the user: record why it ended.
                work["shutdown"] = True
            work["stop"].set()
            entry = work.get("download")
            if entry is not None and not entry.done.is_set():
                entry.cancel.set()
            if decline and "payload" in work and not work.get("granted"):
                # A review that was never approved. Nothing was sent.
                work.pop("consent", None)
                work.setdefault("log", []).append(("deny", SHUTDOWN_DECLINE, None, time.time()))
                self._finish(job, work, "stopped", reason=SHUTDOWN_DECLINE)

    def settings(self, body):
        """Patch only the preferences named in the request.

        A client may send the `revision` it last displayed. If another window saved
        preferences since then, nothing is written and the caller must reload.
        """
        if not isinstance(body, dict):
            raise ValueError("Invalid preferences.")
        fields = set(body) - {"revision"}
        if not fields or fields - set(PREF_KEYS):
            raise ValueError("Invalid preferences.")
        with self.lock:
            current = self.store.prefs()
            base = body.get("revision")
            if base is not None and (
                not isinstance(base, str) or not re.fullmatch("[0-9a-f]{32}", base)
                or not hmac.compare_digest(base, prefs_revision(current))
            ):
                raise ValueError(
                    "Settings changed in another window. Review the current settings and try again."
                )
            merged = dict(current)
            merged.update((k, body[k]) for k in fields)
            self.store.set_prefs(merged["stream"], merged["cloud"], merged.get("compute"))
            if merged["cloud"] == "off":
                for job, work in list(self.active.items()):
                    if work.get("model") in CLOUD and not work.get("workflow"):
                        self.control(job, "stop")
            prefs = self.store.prefs()
        return dict(prefs=prefs, revision=prefs_revision(prefs),
                    cloud_changed=prefs["cloud"] != current["cloud"])

    def change(self, action, body):
        if action == "cli-status":
            if self.closing.is_set():
                raise ValueError(CLOSING)
            if self.store.prefs()["cloud"] != "ask":
                raise ValueError("Choose Ask before cloud to check sign-in.")
            return cli_cloud.check_account(body.get("provider"), self.closing)
        if action.startswith("skills/"):
            return self.skills.change(action[7:], body)
        if action.startswith("memory/"):
            return self.memory.change(action[7:], body)
        if action.startswith("workflow/"):
            return self.workflows.change(action[9:], body)
        if action in ("upload", "upload-many"):
            replayed = False
            with self.lock:
                if self.closing.is_set():
                    raise ValueError(CLOSING)
                if "request_id" in body or "replay_only" in body:
                    # A retry after a lost response returns the original import.
                    # The files, their receipt and nothing else commit together.
                    identity = checked(body.get("request_id"))
                    items = (body.get("items") if action == "upload-many"
                             else [{"name": body.get("name"), "content": body.get("content")}])
                    ids, replayed = self.store.receipted_upload(
                        action, items, identity, replay_only=body.get("replay_only", False))
                elif action == "upload-many":
                    ids = self.store.upload_many(body.get("items"))
                else:
                    ids = [self.store.upload(body.get("name"), body.get("content"))]
            if not replayed:
                # Hooks fire once, for the request that actually imported the files.
                for fid in ids:
                    self.workflows.imported(fid)
            result = {"ids": ids} if action == "upload-many" else {"id": ids[0]}
            if replayed:
                result["replayed"] = True
            return result
        if action == "sync":
            return self.sync(body)
        if action == "submission-status":
            # Looking up an unacknowledged request must never enqueue it.
            identity = checked(body.get("request_id"))
            with self.lock:
                return {"receipt": self.store.receipt(identity)}
        if action == "submit":
            return self.submit(body)
        if action == "pull":
            return self.pull(body.get("model"))
        if action == "approve":
            return self.control(body.get("id"), action, body.get("digest"))
        if action == "stop":
            return self.control(body.get("id"), action)
        if action == "review":
            return self.review(body.get("id"), images=body.get("images") is True)
        if action == "refresh":
            return self.inventory(True)
        if action == "settings":
            return self.settings(body)
        with self.lock:
            if action == "chat":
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
