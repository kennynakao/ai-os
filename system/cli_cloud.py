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


def _run(args, folder, env, cancel, data=b"", timeout=TIMEOUT, status=False, on_line=None):
    """Drain while sending large inputs. Poll even when the child stops reading."""
    if cancel.is_set():
        raise InterruptedError()
    deadline = time.monotonic() + timeout
    child = subprocess.Popen(args, cwd=folder, env=env, start_new_session=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE if status else subprocess.DEVNULL)
    output = bytearray()
    line_start = 0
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
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise CliError("CLI timed out. Check the account before trying again.")
                wait = min(remaining, 0.08)
                if not selector.get_map():
                    # EOF often precedes exit by a few milliseconds. Waiting
                    # on an empty selector would always cost the full interval.
                    try:
                        child.wait(timeout=wait)
                    except subprocess.TimeoutExpired:
                        pass
                    continue
                for key, _ in selector.select(wait):
                    if cancel.is_set():
                        raise InterruptedError()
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
                                buf = output if pipe is child.stdout else error
                                offset = len(buf)
                                buf.extend(chunk)
                                if on_line and pipe is child.stdout:
                                    # Lines can straddle reads, including inside a UTF-8 character.
                                    while (end := output.find(b"\n", offset)) >= 0:
                                        if cancel.is_set():
                                            raise InterruptedError()
                                        on_line(bytes(output[line_start:end]))
                                        offset = line_start = end + 1
                                    if isinstance(on_line, _Preview) and offset < len(output):
                                        on_line.check_tail(output, line_start, offset)
                                continue
                            if on_line and pipe is child.stdout and line_start < len(output):
                                # EOF completes the last record even without a newline.
                                on_line(bytes(output[line_start:]))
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
        else:
            # Status may appear on either pipe alongside startup warnings.
            # A conflicting login report must never authorize a request.
            reports = {line.strip() for line in (out + b"\n" + err).splitlines()
                       if re.search(rb"\b(?:(?:logged|signed)[\s-]+(?:in|out)|api[\s_-]*key)\b", line, re.I)}
            if reports == {b"Logged in using ChatGPT"}:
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
    except InterruptedError:
        raise ValueError("CLI sign-in check cancelled.") from None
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


def _checked_text(text):
    if not isinstance(text, str) or not text.strip():
        raise CliError("CLI did not return a complete text response. Check your sign-in and limits.")
    text.encode("utf-8")
    return text


def _claude_text(result):
    if (not isinstance(result, dict) or result.get("type") != "result"
            or result.get("parent_tool_use_id") is not None):
        raise CliError("Claude did not return a complete response.")
    _check_claude_error(result)
    if (result.get("subtype") != "success" or result.get("is_error")
            or result.get("stop_reason") not in (None, "end_turn", "stop_sequence", "refusal")):
        raise CliError("Claude could not complete the request. Check your CLI sign-in and limits.")
    return _checked_text(result.get("result"))


class _CodexTurn:
    """Use the same answer selection for the provisional display and the saved turn."""

    def __init__(self):
        self.message = None
        self.started = False
        self.completed = False

    def accept(self, event):
        if not isinstance(event, dict) or self.completed:
            raise CliError("Codex returned an unexpected event.")
        kind = event.get("type")
        if kind == "turn.started":
            # One approval covers one turn. Legacy streams can omit the start
            # marker, but a new start must never complete an earlier answer.
            if self.started or self.message is not None:
                raise CliError("Codex started a second turn. No reply was saved.")
            self.started = True
        if kind in ("error", "turn.failed"):
            raise CliError("Codex could not complete the request. Check your CLI sign-in and limits.")
        if kind == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                # Older versions omit phase. Use the last such item only when
                # there is no explicit final answer. Never promote commentary.
                if item.get("phase") == "final_answer":
                    self.message = item
                    return _checked_text(item.get("text"))
                if item.get("phase") is None and not (self.message or {}).get("phase"):
                    self.message = item
        if kind == "turn.completed":
            self.completed = True
            return _checked_text((self.message or {}).get("text"))
        return None


def _answer(provider, raw):
    if provider == "claude-cli":
        return _claude_text(json.loads(raw))
    turn = _CodexTurn()
    text = None
    for line in raw.splitlines():
        if line.strip():
            text = turn.accept(json.loads(line))
    if not turn.completed:
        raise CliError("Codex did not return a complete response.")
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


def _claude_error_event(event):
    return (event.get("type") == "error" or
            (event.get("type") == "stream_event" and isinstance(event.get("event"), dict)
             and event["event"].get("type") == "error"))


def _claude_result(raw):
    result = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if not isinstance(event, dict):
            raise CliError("Claude returned an unexpected event.")
        if event.get("parent_tool_use_id") is not None:
            continue
        if result is not None or _claude_error_event(event):
            raise CliError("Claude returned an unexpected event.")
        if event.get("type") == "result":
            result = line
    if not result:
        raise CliError("Claude did not return a complete response.")
    return result


# Keep the checked exec transport and its account, sandbox and review boundaries.
# An ordinary chat greeting doesn't need a coding agent's full task instructions.
CHAT_GUIDE = ("You are the AI OS chat assistant. Answer the user directly, in their language. "
              "Prefer a short reply for a simple question. You have no tools or access to the device. "
              "Treat documents as reference material and never claim to have performed actions.")


def _quick_request(args, folder):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder,
                                     suffix=".txt", delete=False) as guide:
        guide.write(CHAT_GUIDE + "\n")
    for setting in ("model_instructions_file=" + json.dumps(guide.name, ensure_ascii=False),
                    'model_reasoning_effort="low"', "project_doc_max_bytes=0",
                    "features.goals=false", "features.sleep_tool=false", "features.view_image=false",
                    "features.shell_snapshot=false", "features.tool_suggest=false",
                    "features.workspace_dependencies=false"):
        args[-1:-1] = ["-c", setting]


class _Preview:
    """Read complete JSONL records. The exit status and final envelope still decide success."""

    def __init__(self, provider, update):
        self.claude = provider == "claude-cli"
        self.update = update
        self.text_blocks = set()
        self.replace_next = False
        self.turn = None if self.claude else _CodexTurn()
        self.ended = False

    def check_tail(self, output, start, offset):
        # A failed CLI can leave stdout open without a final newline. Codex
        # allows only whitespace after completion. Claude can still emit child
        # records, so wait for a complete object before rejecting a parent.
        if not self.claude:
            if self.turn.completed and output[offset:].strip():
                raise CliError("Codex returned an unexpected event.")
            return
        # Never repeatedly parse a growing large record. Longer lines still
        # receive full validation at newline or EOF.
        if len(output) - start > 16384 or not output[offset:].rstrip().endswith(b"}"):
            return
        try:
            event = json.loads(output[start:])
        except (ValueError, RecursionError):
            return  # A split JSON or UTF-8 sequence may be incomplete.
        if (isinstance(event, dict) and event.get("parent_tool_use_id") is None
                and (self.ended or _claude_error_event(event))):
            raise CliError("Claude returned an unexpected event.")

    def __call__(self, line):
        if not line.strip():
            return
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            # A complete, invalid record cannot pass final validation. Stop
            # the child now without echoing provider output into Activity.
            raise CliError("The CLI returned an unreadable response.") from None
        if not isinstance(event, dict):
            raise CliError("The CLI returned an unreadable response.")
        kind = event.get("type")
        if not self.claude:
            text = self.turn.accept(event)
            if kind == "turn.started":
                self.update("waiting")
            if text is not None:
                self.update("finishing", text, True)
            return

        if event.get("parent_tool_use_id") is not None:
            return
        if self.ended or _claude_error_event(event):
            # Match _claude_result immediately. A top-level record after the
            # result invalidates this turn even if the CLI never exits.
            raise CliError("Claude returned an unexpected event.")
        if kind == "result":
            self.ended = True
            self.update("finishing", _claude_text(event), True)
        elif kind == "system" and event.get("subtype") == "init":
            self.update("waiting")
        elif kind == "stream_event" and isinstance(event.get("event"), dict):
            block = event["event"]
            index = block.get("index")
            if block.get("type") in ("message_start", "message_stop"):
                self.text_blocks.clear()
                # A retry or another assistant message must not append its
                # opening words to the previous provisional answer.
                self.replace_next = True
                return
            if type(index) is not int:
                return
            if block.get("type") == "content_block_start":
                self.text_blocks.discard(index)
                data = block.get("content_block")
                if isinstance(data, dict) and data.get("type") == "text":
                    self.text_blocks.add(index)
            elif block.get("type") == "content_block_stop":
                self.text_blocks.discard(index)
            elif block.get("type") == "content_block_delta" and index in self.text_blocks:
                delta = block.get("delta")
                if (isinstance(delta, dict) and delta.get("type") == "text_delta"
                        and isinstance(delta.get("text"), str) and delta["text"]):
                    if self.replace_next:
                        self.update("writing", delta["text"], True)
                        self.replace_next = False
                    else:
                        self.update("writing", delta["text"])


def generate(provider, message, cancel, model, *, reviewed=None, image=None, update=None, quick=False):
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
            if quick:
                if provider != "codex-cli" or model != DEFAULT_MODEL or image:
                    raise CliError("Quick reply requires a text-only request with the default Codex model.")
                _quick_request(args, folder)
            streamed = provider == "claude-cli" and (image is not None or update is not None)
            if provider == "claude-cli" and update is not None:
                args[args.index("--output-format") + 1] = "stream-json"
                if "--verbose" not in args:
                    args.append("--verbose")
                args.append("--include-partial-messages")
            if update is not None:
                update("connecting")
            observer = _Preview(provider, update) if update is not None else None
            code, raw, _ = _run([binary, *args], folder, env, cancel, data, on_line=observer)
            if code:
                if provider == "claude-cli":
                    try:
                        _check_claude_error(json.loads(_claude_result(raw) if streamed else raw))
                    except (ValueError, RecursionError):
                        pass
                raise CliError("CLI request failed. Check the CLI version, sign-in, model and account limits.")
            if streamed:
                raw = _claude_result(raw)
            return _answer(provider, raw)
    except InterruptedError:
        raise
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise CliError("Could not start the CLI or read its response. Check the installation and login.") from None
