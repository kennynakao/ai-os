"""Single-use cloud chat through a locally installed, signed-in CLI.

Discovery never runs a program. Only the approved cloud branch of Engine may
invoke generate(). No shell, session resume, user-supplied arguments or API retry.
"""
import json
import os
import re
import selectors
import shutil
import signal
import subprocess
import tempfile
import threading
import time


COMMANDS = {"claude-cli": "claude", "codex-cli": "codex"}
DEFAULT_MODEL = "CLI default"
TIMEOUT = 180
MAX_OUTPUT = 4 * 1024 * 1024


class CliError(RuntimeError):
    """Only fixed messages, safe to save in Activity."""


def executable(provider):
    name = COMMANDS[provider]
    override = os.environ.get("AIOS_" + name.upper() + "_CLI", "").strip()
    if override:
        # Explicit paths are authoritative. Never execute from a relative search directory.
        return shutil.which(override) if os.path.isabs(override) else None
    locations = [p for p in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(p)]
    home = os.environ.get("HOME")
    if home and os.path.isabs(home):
        locations.extend([os.path.join(home, ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    return shutil.which(name, path=os.pathsep.join(locations)) if locations else None


def identity(provider):
    """Bind a review to the local installation, without exposing host paths in sync."""
    try:
        command = executable(provider)
        if command:
            info = os.stat(command)
            return command, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size
    except (OSError, ValueError):
        pass
    return None


def model_name(provider):
    key = "AIOS_" + COMMANDS[provider].upper() + "_CLI_MODEL"
    model = os.environ.get(key, "").strip()
    return model or DEFAULT_MODEL


def _env(provider, folder):
    # Preserve the CLI's own account store. No provider keys, host workspace
    # configuration, injected base URLs, shell setup or inherited prompt text.
    keys = ["HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "XDG_CONFIG_HOME"]
    keys.append("CLAUDE_CONFIG_DIR" if provider == "claude-cli" else "CODEX_HOME")
    env = {k: os.environ[k] for k in keys if k in os.environ}
    env["PATH"] = os.pathsep.join(p for p in env.get("PATH", os.defpath).split(os.pathsep)
                                   if os.path.isabs(p)) or os.defpath
    env.update(TMPDIR=folder, NO_COLOR="1", DO_NOT_TRACK="1", DISABLE_TELEMETRY="1",
               DISABLE_ERROR_REPORTING="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
               CLAUDE_CODE_ENABLE_TELEMETRY="0", CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY="1",
               CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL="1")
    return env


def _run(args, folder, env, cancel, data=b"", timeout=TIMEOUT, status=False):
    """Drain while sending large inputs. Poll even when the child stops reading."""
    if cancel.is_set():
        raise InterruptedError()
    deadline = time.monotonic() + timeout
    child = subprocess.Popen(args, cwd=folder, env=env, start_new_session=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE if status else subprocess.DEVNULL)
    output = bytearray()
    error = bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            for pipe, events in [(child.stdout, selectors.EVENT_READ),
                                 (child.stderr, selectors.EVENT_READ),
                                 (child.stdin, selectors.EVENT_WRITE)]:
                if pipe is not None:
                    os.set_blocking(pipe.fileno(), False)
                    selector.register(pipe, events)
            pending = memoryview(data)
            while selector.get_map() or child.poll() is None:
                if cancel.is_set():
                    raise InterruptedError()
                if time.monotonic() >= deadline:
                    raise CliError("CLI timed out. Check the account before trying again.")
                for key, _ in selector.select(0.08):
                    pipe = key.fileobj
                    try:
                        if pipe is child.stdin:
                            if pending:
                                sent = os.write(key.fd, pending[:65536])
                                pending = pending[sent:]
                                if pending:
                                    continue
                        else:
                            chunk = os.read(key.fd, 65536)
                            if chunk:
                                if len(output) + len(error) + len(chunk) > MAX_OUTPUT:
                                    raise CliError("CLI output exceeded the size limit.")
                                (output if pipe is child.stdout else error).extend(chunk)
                                continue
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        if pending:
                            raise CliError("CLI stopped before receiving the full message.") from None
                    selector.unregister(pipe)
                    pipe.close()
        if cancel.is_set():
            raise InterruptedError()
        return child.returncode, bytes(output), bytes(error)
    finally:
        if child.returncode is None:
            # Terminate this isolated group, including CLI wrappers and children.
            # macOS can refuse a group whose members already exited (EPERM).
            # Never let that mask cancellation or skip reaping the child.
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except OSError:
                try:
                    child.kill()
                except OSError:
                    pass
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass  # Preserve the cancellation even if the OS refused both signals.
        for pipe in (child.stdin, child.stdout, child.stderr):
            if pipe is not None:
                pipe.close()


def _account(provider, binary, folder, env, cancel):
    claude = provider == "claude-cli"
    args = ["--safe-mode", "auth", "status", "--json"] if claude else ["login", "status"]
    code, out, err = _run([binary, *args], folder, env, cancel, timeout=12, status=True)
    if code == 0:
        if claude:
            status = json.loads(out)
            if (isinstance(status, dict) and status.get("loggedIn") is True
                    and status.get("authMethod") == "claude.ai"
                    and status.get("apiProvider", "firstParty") == "firstParty"):
                return
        elif any(line.strip() == b"Logged in using ChatGPT" for line in (out + b"\n" + err).splitlines()):
            return
    login = "claude auth login" if claude else "codex login"
    raise CliError("Sign in with your subscription on the AI OS host using " + login + ".")


_checking = threading.BoundedSemaphore(2)


def check_account(provider, cancel):
    """Explicit status check. Never pass a prompt or return account details."""
    if not isinstance(provider, str) or provider not in COMMANDS:
        raise ValueError("Choose a supported CLI.")
    if not _checking.acquire(blocking=False):
        raise ValueError("A sign-in check is already running. Try again shortly.")
    try:
        binary = executable(provider)
        if not binary:
            raise ValueError("CLI unavailable. Check its path on the AI OS host.")
        with tempfile.TemporaryDirectory(prefix="aios-status-") as folder:
            _account(provider, binary, folder, _env(provider, folder), cancel)
        return {"signed_in": True}
    except CliError as error:
        raise ValueError(str(error)) from None
    except (OSError, RecursionError, subprocess.SubprocessError, json.JSONDecodeError, UnicodeError):
        raise ValueError("Could not check the CLI. Verify its installation.") from None
    finally:
        _checking.release()


def _arguments(provider, model):
    model_args = [] if model == DEFAULT_MODEL else ["--model", model]
    if provider == "claude-cli":
        return ["--safe-mode", "--print", "--output-format", "json", "--tools", "",
                "--permission-mode", "dontAsk", "--strict-mcp-config", "--no-chrome",
                "--disable-slash-commands", "--no-session-persistence", *model_args]
    args = ["exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
            "--ignore-rules", "--sandbox", "read-only", "--color", "never", "--json"]
    for option in ('approval_policy="never"', 'web_search="disabled"', 'analytics.enabled=false',
                   'skills.include_instructions=false', 'features.shell_tool=false',
                   'features.unified_exec=false', 'features.apps=false', 'features.plugins=false',
                   'features.hooks=false', 'features.multi_agent=false', 'features.memories=false',
                   'features.browser_use=false', 'features.computer_use=false',
                   'features.image_generation=false', 'features.unbounded_connection_retries=false'):
        args.extend(["-c", option])
    return [*args, *model_args, "-"]


def _check_claude_error(result):
    # Do not relay provider output into a saved chat. It can contain private data.
    if (isinstance(result, dict) and result.get("type") == "result" and result.get("is_error")
            and isinstance(result.get("result"), str)
            and re.search(r"you.ve hit your (?:weekly|session|usage|monthly) limit", result["result"], re.I)):
        raise CliError("Claude usage limit reached. Check the reset time in Claude Code before retrying.")

    if (isinstance(result, dict) and result.get("type") == "result" and result.get("is_error")
            and isinstance(result.get("result"), str)
            and re.search(r"does not support this model.{0,120}?version [0-9.]+ or newer is required",
                          result["result"], re.I | re.S)):
        raise CliError("Update Claude Code on the AI OS host. This version cannot run the selected model.")


def _answer(provider, raw):
    text = None
    if provider == "claude-cli":
        result = json.loads(raw)
        _check_claude_error(result)
        if (isinstance(result, dict) and result.get("type") == "result"
                and result.get("subtype") == "success" and not result.get("is_error")
                and result.get("stop_reason") in (None, "end_turn", "stop_sequence", "refusal")):
            text = result.get("result")
    else:
        completed = False
        for line in raw.splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if not isinstance(event, dict) or completed:
                raise CliError("Codex returned an unexpected event.")
            kind = event.get("type")
            if kind in ("error", "turn.failed"):
                raise CliError("Codex could not complete the request. Check your CLI sign-in and limits.")
            if kind == "item.completed":
                item = event.get("item")
                if isinstance(item, dict) and item.get("type") == "agent_message":
                    text = item.get("text")
            if kind == "turn.completed":
                completed = True
        if not completed:
            text = None
    if not isinstance(text, str) or not text.strip():
        raise CliError("CLI did not return a complete text response. Check your sign-in and limits.")
    text.encode("utf-8")
    return text


def _request(provider, model, message, image, folder):
    args = _arguments(provider, model)
    if not image:
        return args, message.encode("utf-8")
    if provider == "codex-cli":
        # Never use a client filename. Keep the final '-' for the prompt on stdin.
        suffix = ".png" if image.mime == "image/png" else ".jpg"
        with tempfile.NamedTemporaryFile(dir=folder, suffix=suffix, delete=False) as target:
            target.write(image.data)
        args[-1:-1] = ["--image", target.name]
        return args, message.encode("utf-8")
    args[args.index("--output-format") + 1] = "stream-json"
    args.extend(["--input-format", "stream-json", "--verbose"])
    content = [
        dict(type="image", source=dict(type="base64", media_type=image.mime, data=image.encoded())),
        dict(type="text", text=message),
    ]
    envelope = dict(type="user", message=dict(role="user", content=content))
    return args, (json.dumps(envelope, ensure_ascii=False) + "\n").encode("utf-8")


def _claude_result(raw):
    result = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if result is not None or not isinstance(event, dict) or event.get("type") == "error":
            raise CliError("Claude returned an unexpected event.")
        if event.get("type") == "result":
            result = line
    if not result:
        raise CliError("Claude did not return a complete response.")
    return result


def generate(provider, message, cancel, model, *, reviewed=None, image=None):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model) and model != DEFAULT_MODEL:
        raise CliError("Check the CLI model name on the AI OS host.")
    try:
        installed = identity(provider)
        if not installed or (reviewed is not None and reviewed != installed):
            raise CliError("CLI unavailable or changed. Refresh the selection and review it again.")
        binary = installed[0]
        with tempfile.TemporaryDirectory(prefix="aios-cloud-") as folder:
            env = _env(provider, folder)
            _account(provider, binary, folder, env, cancel)
            if identity(provider) != installed:
                raise CliError("CLI changed during sign-in. Submit a new request to review.")
            args, data = _request(provider, model, message, image, folder)
            code, raw, _ = _run([binary, *args], folder, env, cancel, data)
            if code:
                if provider == "claude-cli":
                    try:
                        _check_claude_error(json.loads(_claude_result(raw) if image else raw))
                    except (ValueError, RecursionError):
                        pass
                raise CliError("CLI request failed. Check the CLI version, sign-in, model and account limits.")
            if image and provider == "claude-cli":
                raw = _claude_result(raw)
            return _answer(provider, raw)
    except InterruptedError:
        raise
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise CliError("Could not start the CLI or read its response. Check the installation and login.") from None
