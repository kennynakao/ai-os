"""Bootstrap the local helper on the machine hosting Ollama, never inside its VM relay."""

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import sys
import threading

from . import providers


MODEL = "qwen3:0.6b"
MIN_FREE = 1 << 30
# A late-starting daemon can become ready. Never loop on registry failures.
_RETRY_DELAYS = (0, 3, 12, 15)
_LOCAL = threading.Lock()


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
def _lease():
    """Serialize direct and VM launchers for one local account."""
    # Also guard multiple launches within one process on platforms with
    # per-process file locks. Ollama handles concurrent pulls by other users.
    if not _LOCAL.acquire(blocking=False):
        yield False
        return
    try:
        if os.name != "posix":
            yield True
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
                yield False
                return
            yield True
    finally:
        _LOCAL.release()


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


class HelperSetup:
    """Safe status for UI or logs. No model prompts or user data enter setup."""

    def __init__(self, root):
        self.root = Path(root)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._status = dict(model=MODEL, state="checking", message="Checking local Ollama.", progress=None)
        self.thread = threading.Thread(target=self._run, name="local-helper-setup", daemon=True)

    def status(self):
        with self._lock:
            return dict(self._status)

    def close(self):
        self._stop.set()

    def _set(self, state, message, progress=None):
        with self._lock:
            self._status.update(state=state, message=message, progress=progress)
        print(f"Local helper · {message}", file=sys.stderr, flush=True)

    def _progress(self, part):
        total = part["total"]
        if total > 0:
            percent = min(100, max(0, 100 * part["completed"] // total))
            with self._lock:
                self._status["progress"] = percent

    def _run(self):
        if os.getenv("AIOS_GUEST") == "1":
            return self._set("external", "The host manages the helper model.")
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
            if not present:
                if os.getenv("AIOS_OFFLINE") == "1" or os.getenv("AIOS_METERED") == "1":
                    return self._set("deferred", "Automatic download paused for this connection.")
                with _lease() as acquired:
                    if not acquired:
                        return self._set("external", "Another launcher is setting up the helper.")
                    if not _installed():
                        if _free(self.root) < MIN_FREE:
                            return self._set("deferred", "Free at least 1 GiB on the model drive and restart.")
                        if self._stop.is_set():
                            return self._set("deferred", "Setup cancelled.")
                        self._set("downloading", f"Downloading {MODEL} from Ollama (about 523 MB).")
                        providers.pull(MODEL, self._progress, self._stop)
            # Ollama can also report success for aliases. Require a local chat
            # model, even if another launcher installed it during our check.
            providers._check_local(MODEL)
            self._set("ready", f"{MODEL} is installed locally.", 100)
        except InterruptedError:
            self._set("deferred", "Setup cancelled.")
        except OSError:
            self._set("failed", "Check the model drive and helper cache permissions, then restart.")
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError, providers.ProviderError):
            self._set("failed", f"Could not verify a local copy of {MODEL}. "
                      "Check Ollama and the connection, then restart to retry.")


def start(install=None):
    """Call only from normal app startup, never for disposable sessions or test fixtures."""
    helper = HelperSetup(install or Path(__file__).resolve().parents[1])
    helper.thread.start()
    return helper


if __name__ == "__main__":
    # The explicit installer waits for the model. Ordinary app launches never do.
    job = start()
    try:
        job.thread.join()
    except KeyboardInterrupt:
        job.close()
        raise SystemExit(130)
    raise SystemExit(0 if job.status()["state"] in {"ready", "disabled", "external"} else 1)
