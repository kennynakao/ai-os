"""Bootstrap the local helper on the machine hosting Ollama, never inside its VM relay."""

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import socket
import sys
import threading

from . import providers


MODEL = "qwen3:0.6b"
MIN_FREE = 1 << 30
# A late-starting daemon can become ready. Never loop on registry failures.
_RETRY_DELAYS = (0, 3, 12, 15)
_LOCAL = threading.Lock()
_INSTALL = Path(__file__).resolve().parents[1]
RELAY_HELP = ("The VM relay to the host's Ollama is not responding. On the host, start Ollama "
              "(./scripts/local-ollama.sh start), then restart the desktop VM without --no-host-model.")
BUSY_HELP = ("Another AI OS launcher on this computer is downloading {model}. "
             "Wait for it to finish, then retry.")


def host_label():
    """Where the model files land. A guest's Ollama is the host's, reached through the relay."""
    return "guest" if os.getenv("AIOS_GUEST") == "1" else "host"


def _relay_reachable():
    """Plain TCP probe of the guest relay. Never sends a request through it."""
    try:
        with socket.create_connection(("127.0.0.1", 11434), timeout=0.6):
            return True
    except OSError:
        return False


def _volume(root):
    """Best estimate for external services. A bundled runtime has a known model directory."""
    bundled = root / ".runtime"
    if (bundled / "ollama" / "ollama").is_file():
        return bundled / "models"
    if os.getenv("OLLAMA_MODELS"):
        return Path(os.environ["OLLAMA_MODELS"]).expanduser()
    service = Path("/usr/share/ollama/.ollama/models")
    if sys.platform.startswith("linux") and service.is_dir():
        return service
    return Path.home() / ".ollama" / "models"


def _free(root):
    directory = _volume(root).absolute()
    while not directory.exists() and directory.parent != directory:
        directory = directory.parent
    return shutil.disk_usage(directory).free


@contextmanager
def _claim_lease():
    """Yield "held", "local" (another thread here holds it) or "other" (another process)."""
    # Also guard multiple launches within one process on platforms with
    # per-process file locks. Ollama handles concurrent pulls by other users.
    if not _LOCAL.acquire(blocking=False):
        yield "local"
        return
    try:
        with _account_lease() as state:
            yield state
    finally:
        _LOCAL.release()


@contextmanager
def _account_lease():
    """Nonblocking cross-process lock for the current account."""
    if os.name != "posix":
        yield "held"
        return
    import fcntl
    folder = Path.home() / ".cache" / "ai-os"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "helper.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield "other"
            return
        yield "held"


@contextmanager
def _lease():
    """Serialize direct and VM launchers for one local account."""
    with _claim_lease() as state:
        yield state == "held"


class _Either:
    """Cancellation seen by the transport: the shared token or the driving party's stop."""

    def __init__(self, entry, stop):
        self.entry, self.stop = entry, stop

    def is_set(self):
        if self.stop is not None and self.stop.is_set():
            self.entry.cancel.set()
        return self.entry.cancel.is_set()


class Download:
    """One transfer of one model to one host. Every requester shares this token and progress."""

    def __init__(self, model, host, source):
        self.model, self.host, self.source = model, host, source
        self.cancel = threading.Event()
        self.done = threading.Event()
        self.progress = None
        self.error = None


class Downloads:
    """Process-wide download registry shared by first launch setup and the Library."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active = {}
        self._listeners = []

    @staticmethod
    def key(model):
        return host_label(), model.lower()

    def active(self, model):
        with self._lock:
            return self._active.get(self.key(model))

    def listen(self, callback):
        """Call callback(entry) when a download starts. Used to show helper pulls in Library."""
        with self._lock:
            self._listeners.append(callback)

    def unlisten(self, callback):
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def claim(self, model, source):
        """Return (entry, created). Only the creator transfers; others follow the same entry."""
        key = self.key(model)
        with self._lock:
            entry = self._active.get(key)
            if entry is not None:
                return entry, False
            entry = self._active[key] = Download(model, key[0], source)
            listeners = list(self._listeners)
        # Outside the registry lock: a listener may take the engine lock.
        for callback in listeners:
            try:
                callback(entry)
            except Exception:
                pass
        return entry, True

    def release(self, entry, error=None):
        """End an entry without transferring, for example when preflight declined it."""
        entry.error = error
        with self._lock:
            if self._active.get(self.key(entry.model)) is entry:
                del self._active[self.key(entry.model)]
        entry.done.set()

    def run(self, entry, created, emit=None, stop=None, preflight=None):
        """Transfer as the creator or wait as a follower. Cancelling either cancels both."""
        if not created:
            return self._follow(entry, emit, stop)
        cancel = _Either(entry, stop)
        error = None
        try:
            if preflight is not None:
                preflight(entry)

            def relay(part):
                part = dict(part, host=entry.host)
                entry.progress = part
                if cancel.is_set():
                    raise InterruptedError()
                if emit is not None:
                    emit(part)

            providers.pull(entry.model, relay, cancel)
            if cancel.is_set():
                raise InterruptedError()
            if entry.model.lower() == MODEL:
                # Verify before release, so the Library row and helper setup that
                # share this entry see one outcome. Never mark a helper pull done
                # and then fail it afterwards.
                providers._check_local(MODEL)
        except BaseException as exc:
            error = exc
            if isinstance(exc, InterruptedError) or (isinstance(exc, Exception) and cancel.is_set()):
                # A cancelled transfer often ends with a transport error. Every
                # party sharing the token reports it as cancelled, never failed.
                entry.cancel.set()
                if not isinstance(exc, InterruptedError):
                    error = InterruptedError()
                    raise error from None
            elif entry.host == "guest" and isinstance(exc, providers.ProviderError) \
                    and not _relay_reachable():
                error = providers.ProviderError(RELAY_HELP)
                raise error from None
            raise
        finally:
            self.release(entry, error)

    @staticmethod
    def _follow(entry, emit, stop):
        # A follower that stops still waits for the creator to end the entry and
        # reports its outcome. Leaving early could say "cancelled" while the
        # creator finishes the same transfer successfully.
        seen = None
        quiet = False
        while not entry.done.wait(0.1):
            if stop is not None and stop.is_set():
                entry.cancel.set()
                quiet = True
            part = entry.progress
            if not quiet and emit is not None and part is not None and part is not seen:
                seen = part
                try:
                    emit(part)
                except InterruptedError:
                    entry.cancel.set()
                    quiet = True
        error = entry.error
        if error is None:
            # Completed (and for the helper model, verified) before the stop took effect.
            return
        if isinstance(error, InterruptedError) or entry.cancel.is_set():
            raise InterruptedError()
        if isinstance(error, providers.ProviderError):
            raise providers.ProviderError(str(error))
        raise providers.ProviderError(f"The shared download of {entry.model} failed. Retry it.")


DOWNLOADS = Downloads()


def library_preflight(root=None):
    """Checks for a Library download that this process transfers itself."""
    root = Path(root or _INSTALL)

    def check(entry):
        if entry.host == "guest":
            # The host's model drive is not visible from the guest.
            if not _relay_reachable():
                raise providers.ProviderError(RELAY_HELP)
            return
        if _free(root) < MIN_FREE:
            raise providers.ProviderError(
                f"Free at least 1 GiB on the model drive ({_volume(root)}) and retry.")
    return check


@contextmanager
def library_guard(model):
    """A Library pull of the helper model must not race a launcher in another process."""
    if model.lower() != MODEL:
        yield
        return
    with _claim_lease() as state:
        if state == "other":
            raise providers.ProviderError(BUSY_HELP.format(model=MODEL))
        # "local": this process's helper holds the lease and follows the shared entry.
        yield


def _installed():
    # Inspect raw inventory first. An existing cloud alias must never be
    # overwritten or treated as a local installation.
    models = providers._local("tags").get("models")
    if not isinstance(models, list) or any(
        not isinstance(m, dict) or not isinstance(m.get("name"), str) for m in models
    ):
        raise providers.ProviderError("Invalid Ollama inventory.")
    for m in models:
        if m["name"].lower() == MODEL:
            if providers._remote(m):
                raise ValueError("Remote model alias")
            return True
    return False


def stale_status(online):
    """Status for a helper that was ready but whose model is no longer listed. Allows Retry."""
    if online:
        return dict(model=MODEL, state="deferred", progress=None, host=host_label(),
                    message=f"{MODEL} is no longer installed locally. Retry to download it again.")
    return dict(model=MODEL, state="unavailable", progress=None, host=host_label(),
                message="Ollama is not responding. Start Ollama on this host, then retry.")


class HelperSetup:
    """Safe status for UI or logs. No model prompts or user data enter setup."""

    def __init__(self, root):
        self.root = Path(root)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._entry = None
        self._status = dict(model=MODEL, state="checking", message="Checking local Ollama.", progress=None,
                            host=host_label())
        self.thread = threading.Thread(target=self._run, name="local-helper-setup", daemon=True)

    def status(self):
        with self._lock:
            return dict(self._status)

    def close(self):
        self.cancel()

    def _set(self, state, message, progress=None):
        with self._lock:
            self._status.update(state=state, message=message, progress=progress)
        print(f"Local helper · {message}", file=sys.stderr, flush=True)

    def _progress(self, part):
        total = part.get("total", 0)
        if total > 0:
            percent = min(100, max(0, 100 * part.get("completed", 0) // total))
            with self._lock:
                self._status["progress"] = percent

    def cancel(self):
        """Cancel this setup, including a shared transfer it started or follows."""
        # Under the status lock: a cancel that lands before setup joins a shared
        # transfer stops setup only, never a Library pull it had not joined yet.
        with self._lock:
            self._stop.set()
            if self._entry is not None and not self._entry.done.is_set():
                self._entry.cancel.set()

    def invalidate(self, online):
        """Leave "ready" when the model is gone or Ollama stopped, so Retry is offered.

        Returns True if the status changed. A running setup is left alone.
        """
        stale = stale_status(online)
        with self._lock:
            if self.thread.is_alive():
                return False
            # The VM may accept local TCP connections while its upstream is
            # down. Check the existing inventory result, with no extra probe.
            if self._status.get("state") == "external" and host_label() == "guest" and not online:
                self._status.update(state="unavailable", message=RELAY_HELP, progress=None)
                return True
            if self._status.get("state") != "ready":
                return False
            self._status.update(state=stale["state"], message=stale["message"], progress=None)
        return True

    def recover_external(self, online):
        """Offer Retry once the other launcher this host setup deferred to has ended.

        Call only when the model is not listed. Returns True if the status changed.
        A launcher still holding the lease, or any active transfer, is left alone.
        """
        if host_label() != "host" or self.status().get("state") != "external":
            return False
        if _LOCAL.locked() or DOWNLOADS.active(MODEL) is not None:
            return False
        try:
            # Do not acquire _LOCAL here. library_guard treats a local owner
            # as a real installer it can share, even before flock returns.
            with _account_lease() as state:
                if state != "held":
                    return False
        except OSError:
            return False
        with self._lock:
            if (self.thread.is_alive() or self._status.get("state") != "external"
                    or _LOCAL.locked() or DOWNLOADS.active(MODEL) is not None):
                return False
            stale = stale_status(online)
            if online:
                stale["message"] = f"{MODEL} is not installed yet. Retry to download it."
            self._status.update(stale)
        return True

    def retry(self):
        """Run setup again after it ended. Returns False while it is still running."""
        with self._lock:
            if self.thread.is_alive():
                return False
            self._stop = threading.Event()
            self._status.update(state="checking", message="Checking local Ollama.", progress=None)
            self.thread = threading.Thread(target=self._run, name="local-helper-setup", daemon=True)
            self._start_locked()
        return True

    def _start_locked(self):
        # Serialize publication and launch so a second Retry cannot replace
        # a thread that hasn't started yet. Leave the workspace usable if
        # the host temporarily cannot create another thread.
        try:
            self.thread.start()
        except RuntimeError:
            self._status.update(state="failed", message="Could not start setup. Free resources and retry.",
                                progress=None)

    def _guest(self):
        # A late VM relay can still come up. Never leave a dead relay as "external".
        for delay in _RETRY_DELAYS:
            if self._stop.wait(delay):
                return self._set("deferred", "Setup cancelled.")
            if _relay_reachable():
                return self._set("external", "The host manages the helper model.")
        return self._set("unavailable", RELAY_HELP)

    def _shared(self, entry, created):
        """Transfer or follow; on success the entry already verified the local model."""
        where = "the host computer" if entry.host == "guest" else "this computer"
        message = f"Downloading {MODEL} from Ollama to {where} (about 523 MB)."
        with self._lock:
            cancelled = self._stop.is_set()
            if not cancelled:
                self._entry = entry
                self._status.update(state="downloading", message=message, progress=None)
        if cancelled:
            if created:
                # Nobody transfers this entry. End it so a Library follower stops too.
                DOWNLOADS.release(entry, InterruptedError())
            raise InterruptedError()
        print(f"Local helper · {message}", file=sys.stderr, flush=True)
        try:
            DOWNLOADS.run(entry, created, self._progress, self._stop)
        finally:
            with self._lock:
                self._entry = None

    def _run(self):
        if os.getenv("AIOS_GUEST") == "1":
            return self._guest()
        if os.getenv("AIOS_HELPER_AUTO", "1") != "1":
            return self._set("disabled", "Automatic model setup is off.")
        try:
            for delay in _RETRY_DELAYS:
                if self._stop.wait(delay):
                    return self._set("deferred", "Setup cancelled.")
                try:
                    present = _installed()
                    break
                except providers.ProviderError:
                    continue
            else:
                return self._set("unavailable", "Start Ollama on this host and restart the workspace. "
                                 "On Apple Silicon you can run ./scripts/local-ollama.sh setup.")
            verified = False
            if not present:
                if os.getenv("AIOS_OFFLINE") == "1" or os.getenv("AIOS_METERED") == "1":
                    return self._set("deferred", "Automatic download paused for this connection.")
                shared = DOWNLOADS.active(MODEL)
                if shared is None or shared.source == "helper":
                    with _lease() as acquired:
                        if acquired:
                            shared = None
                            if not _installed():
                                if _free(self.root) < MIN_FREE:
                                    return self._set("deferred", "Free at least 1 GiB on the model "
                                                     f"drive ({_volume(self.root)}) and retry.")
                                if self._stop.is_set():
                                    return self._set("deferred", "Setup cancelled.")
                                self._shared(*DOWNLOADS.claim(MODEL, "helper"))
                                verified = True
                        else:
                            # A Library pull in this process may have taken the lease first.
                            shared = DOWNLOADS.active(MODEL)
                            if shared is None or shared.source == "helper":
                                return self._set("external", "Another launcher is setting up the helper.")
                if shared is not None:
                    # A Library install of the same tag is running. Share its transfer and status.
                    self._shared(shared, False)
                    verified = True
            # Ollama can also report success for aliases. Require a local chat
            # model, even if another launcher installed it during our check. A
            # shared transfer of this model already verified it before ending.
            if not verified:
                providers._check_local(MODEL)
            self._set("ready", f"{MODEL} is installed locally.", 100)
        except InterruptedError:
            self._set("deferred", "Setup cancelled.")
        except OSError:
            self._set("failed", "Check the model drive and helper cache permissions, then retry.")
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError, providers.ProviderError):
            self._set("failed", f"Could not verify a local copy of {MODEL}. "
                      "Check Ollama and the connection, then retry.")


def start(install=None):
    """Call only from normal app startup, never for disposable sessions or test fixtures."""
    helper = HelperSetup(install or Path(__file__).resolve().parents[1])
    with helper._lock:
        helper._start_locked()
    return helper


if __name__ == "__main__":
    # The explicit installer waits for the model. Ordinary app launches never do.
    job = start()
    try:
        if job.thread.ident is not None:
            job.thread.join()
    except KeyboardInterrupt:
        job.close()
        raise SystemExit(130)
    raise SystemExit(0 if job.status()["state"] in {"ready", "disabled", "external"} else 1)
