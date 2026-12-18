"""Single-attempt, explicitly addressed model transports. Routing belongs to the caller."""

from contextlib import contextmanager
from functools import partial
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import os
import re
import socket
import threading
import time
from urllib.error import HTTPError
from urllib.request import (
    HTTPHandler, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
)

from . import cli_cloud, cli_image


_OLLAMA = "http://127.0.0.1:11434/api/"
_CLOUD = {
    "openai": ("https://api.openai.com/v1/responses", "gpt-5-mini"),
    "anthropic": ("https://api.anthropic.com/v1/messages", "claude-haiku-5-5"),
}
# Library names only. A dotted/slashed registry host or URL must not be
# accidentally handed to Ollama as a pull target.
_NAME = re.compile(
    r"(?:[a-zA-Z0-9_-]+/)?[a-zA-Z0-9][a-zA-Z0-9_.-]*(?::[a-zA-Z0-9][a-zA-Z0-9_.-]*)?"
)
_CLOUD_TAG = re.compile(r"(^|[-_./:])cloud($|[-_./:])", re.I)


class ProviderError(RuntimeError):
    """Safe to show to the user. Never include raw HTTP errors, bodies or keys."""


def cloud_model(provider):
    if provider in cli_cloud.COMMANDS:
        return cli_cloud.model_name(provider)
    return os.getenv("AIOS_" + provider.upper() + "_MODEL", "").strip() or _CLOUD[provider][1]


def _key(provider):
    return os.getenv(provider.upper() + "_API_KEY", "").strip()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Watch:
    """Stop one in-flight request promptly when its cancel flag is set.

    A blocking read on a stalled stream only returns when a byte arrives or the
    long read timeout expires. One short-lived daemon thread per cancellable
    request polls ``cancel.is_set()`` and shuts down that request's own socket,
    which wakes the blocked read with EOF. Nothing is retried, and no other
    socket is touched. Requests without a cancel flag start no thread.
    """

    POLL = 0.05  # The shared downloader exposes is_set() but not wait().

    def __init__(self, cancel):
        self._cancel = cancel
        self._lock = threading.Lock()
        self._sock = None
        self._done = False
        self._wake = threading.Event()
        self.fired = False
        self._thread = threading.Thread(target=self._run, name="provider-cancel", daemon=True)
        self._thread.start()

    def attach(self, sock):
        with self._lock:
            if self._cancel.is_set():
                # Cancelled during connect or the TLS handshake. Abort before
                # the connection can send request headers or a message body.
                self.fired = True
                raise InterruptedError("Cancelled")
            if not self._done:
                self._sock = sock

    def _run(self):
        while not self._wake.wait(self.POLL):
            if not self._cancel.is_set():
                continue
            with self._lock:
                # Under the lock, so no shutdown can happen after stop() returns.
                if self._done:
                    return
                if self._sock is None:
                    continue  # Cancelled before connecting. Act once attached.
                self.fired = True
                try:
                    socket.socket.shutdown(self._sock, socket.SHUT_RDWR)
                except (OSError, TypeError, ValueError):
                    pass
                return

    def stop(self):
        """Idempotent. Returns whether this watch interrupted the request."""
        with self._lock:
            if self._done:
                return self.fired
            self._done = True
            self._sock = None
        self._wake.set()
        self._thread.join(1)
        return self.fired


class _WatchedConnection:
    """Attach only after the connection (including TLS) is ready, before send."""

    def __init__(self, *args, watch, **kwargs):
        super().__init__(*args, **kwargs)
        self._watch = watch

    def connect(self):
        super().connect()
        self._watch.attach(self.sock)


class _LocalConnection(_WatchedConnection, HTTPConnection):
    pass


class _CloudConnection(_WatchedConnection, HTTPSConnection):
    pass


class _HTTP(HTTPHandler):
    def http_open(self, req):
        watch = getattr(req, "_cancel_watch", None)
        if watch is None:
            return super().http_open(req)
        return self.do_open(partial(_LocalConnection, watch=watch), req)


class _HTTPS(HTTPSHandler):
    def https_open(self, req):
        watch = getattr(req, "_cancel_watch", None)
        if watch is None:
            return super().https_open(req)
        return self.do_open(partial(_CloudConnection, watch=watch), req, context=self._context)


# In particular, neither HTTP_PROXY nor macOS proxy settings can redirect
# loopback traffic. Do not follow provider redirects with credentials.
_http = build_opener(ProxyHandler({}), _NoRedirect(), _HTTP(), _HTTPS())


@contextmanager
def _open(url, body=None, headers=None, timeout=180, cancel=None):
    label = "Ollama" if url.startswith(_OLLAMA) else "Cloud provider"
    watch = None
    try:
        data = None if body is None else json.dumps(body).encode()
        request = Request(
            url, data=data, headers={"Content-Type": "application/json", **(headers or {})}
        )
        if cancel is not None:
            try:
                watch = request._cancel_watch = _Watch(cancel)
            except RuntimeError:
                watch = None  # No thread available: cancel at chunk boundaries as before.
        try:
            with _http.open(request, timeout=timeout) as response:
                try:
                    yield response
                finally:
                    if watch is not None:
                        watch.stop()  # Before the response releases its socket.
        except Exception as exc:
            # A read woken by our shutdown surfaces as EOF, a truncated body or
            # a socket error. Report it as the cancellation it is.
            if watch is None or not watch.stop():
                raise
            if isinstance(exc, HTTPError):
                exc.close()
            raise InterruptedError("Cancelled") from None
        finally:
            if watch is not None:
                watch.stop()
    except HTTPError as exc:
        exc.close()
        raise ProviderError(f"{label} rejected the request (HTTP {exc.code}).") from None
    except InterruptedError:
        raise
    except (OSError, HTTPException):
        raise ProviderError(f"{label} is unreachable or the connection was interrupted.") from None
    except (ValueError, TypeError, AttributeError, KeyError):
        raise ProviderError(f"Invalid {label} request or response.") from None


def _decode(raw):
    obj = json.loads(raw)
    if not isinstance(obj, dict) or obj.get("error"):
        raise ProviderError("Provider returned an error or invalid response.")
    return obj


def _local(path, body=None, timeout=3):
    with _open(_OLLAMA + path, body, timeout=timeout) as response:
        return _decode(response.read())


def _remote(meta):
    return bool(meta.get("remote_host") or meta.get("remote_model"))


def _local_name(name):
    return (
        isinstance(name, str)
        and len(name) <= 200
        and _NAME.fullmatch(name)
        and not _CLOUD_TAG.search(name)
        and name not in _CLOUD and name not in cli_cloud.COMMANDS
    )


def _tags():
    entries = _local("tags").get("models", [])
    if not isinstance(entries, list):
        raise ProviderError("Invalid model list.")
    return [
        entry
        for entry in entries
        if isinstance(entry, dict) and _local_name(entry.get("name")) and not _remote(entry)
    ]


# Chat capability by content digest. /show runs at most once per installed
# digest, so periodic inventory refreshes stay at two cheap local calls.
_CAPS = {}
_CAPS_MAX = 256
# Used only when Ollama gives no digest or /show is unavailable.
_EMBED_FAMILIES = {"bert", "nomic-bert", "xlm-roberta", "jina-bert", "jina-bert-v2"}


def _key_for_capabilities(entry):
    digest = entry.get("digest")
    if isinstance(digest, str) and digest:
        return digest
    # Older servers can omit the digest. Never cache a guess indefinitely.
    return (entry["name"], str(entry.get("modified_at")), str(entry.get("size")))


def _remember(entry, meta):
    """Record the verified capabilities of one installed digest. Returns (chat, capabilities)."""
    caps = meta.get("capabilities") or entry.get("capabilities")
    caps = tuple(c for c in caps if isinstance(c, str)) if isinstance(caps, list) else ()
    result = ("completion" in caps, caps) if caps else _guess(entry)
    if _remote(meta):
        result = (False, caps)
    key = _key_for_capabilities(entry)
    if len(_CAPS) >= _CAPS_MAX:
        _CAPS.clear()
    _CAPS[key] = (time.monotonic(), result)
    return result


def _guess(entry):
    """Fallback without a verified digest. A wrong guess is still rejected at chat time."""
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    families = details.get("families") if isinstance(details.get("families"), list) else []
    names = {str(f).lower() for f in [details.get("family"), *families] if f}
    if "embed" in entry["name"].lower() or (names and names <= _EMBED_FAMILIES):
        return False, ("embedding",)
    return True, ()


def _capabilities(entry, deadline):
    key = _key_for_capabilities(entry)
    cached = _CAPS.get(key)
    if cached and (isinstance(key, str) or time.monotonic() - cached[0] < 60):
        return cached[1]
    if isinstance(entry.get("capabilities"), list) and entry["capabilities"]:
        return _remember(entry, entry)
    remaining = deadline - time.monotonic()
    if not isinstance(key, str) or remaining < 0.01:
        return _guess(entry)
    try:
        return _remember(entry, _local("show", {"model": entry["name"]}, timeout=remaining))
    except ProviderError:
        return _guess(entry)  # Not cached. Retry on a later refresh.


def supports_vision(meta):
    """Never infer image support from a name, family, or a successful text request."""
    caps = meta.get("capabilities")
    return (isinstance(caps, list) and "completion" in caps and "vision" in caps
            and not _remote(meta))


def configured_cloud():
    """Discover configured cloud routes without contacting a model service."""
    cloud = [name for name in cli_cloud.COMMANDS if cli_cloud.executable(name)]
    cloud.extend(name for name in _CLOUD if _key(name))
    return cloud


def inventory():
    """Read local inventory only. Cloud availability indicates configuration, not login.

    ``models`` lists only chat-capable local models, so every chat and agent
    selector, Auto and the router share one filter. Installed models that
    cannot chat (for example embedding models) are listed under ``other``.
    """
    result = {"cloud": configured_cloud(), "models": [], "online": False}
    try:
        entries = _tags()
    except ProviderError:
        return result
    result["online"] = True
    other = []
    chat_entries = []
    # A large library shares one probe budget. Dispatch still verifies each
    # selected model with _check_local before sending any prompt.
    deadline = time.monotonic() + 2
    for entry in entries:
        chat, caps = _capabilities(entry, deadline)
        if chat:
            chat_entries.append((entry, caps))
        else:
            size = entry.get("size")
            other.append({"name": entry["name"], "size": size if isinstance(size, int) else 0,
                          "capabilities": list(caps)})
    entries = chat_entries
    if other:
        result["other"] = other
    try:
        loaded = {
            m["name"]: m for m in _local("ps").get("models", [])
            if isinstance(m, dict) and isinstance(m.get("name"), str) and not _remote(m)
        }
    except (ProviderError, TypeError):
        loaded = {}
    for entry, caps in entries:
        name = entry["name"]
        size = entry.get("size")
        model = {
            "name": name,
            "size": size if isinstance(size, int) else 0,
            "loaded": name in loaded,
        }
        if caps:
            model["capabilities"] = list(caps)
        running = loaded.get(name, {})
        resident = running.get("size")
        if type(resident) is int and resident >= 0:
            model["resident"] = resident
        for details in (running.get("details"), entry.get("details")):
            if not isinstance(details, dict):
                continue
            for key, field in (
                ("family", "family"), ("quant", "quantization_level"), ("params", "parameter_size")
            ):
                if isinstance(details.get(field), str) and details[field].strip():
                    model[key] = details[field].strip()
        result["models"].append(model)
    return result


def _check(cancel):
    if cancel.is_set():
        raise InterruptedError("Cancelled")


def _check_local(name):
    entry = next((m for m in _tags() if m["name"] == name), None) if _local_name(name) else None
    if entry is None:
        raise ProviderError("Select an installed local Ollama model.")
    # An ordinary-looking name can alias a cloud model. Check before sending
    # any messages, including when the model was already listed in inventory.
    meta = _local("show", {"model": name}, timeout=15)
    can_chat, _ = _remember(entry, meta)
    if _remote(meta):
        raise ProviderError("Remote Ollama aliases cannot be used as local models.")
    if not can_chat:
        raise ProviderError("The selected Ollama model does not support chat.")
    return meta


def _experts(info, report):
    """Report GGUF architecture counts, never guessed per-token routing decisions."""
    for key in info:
        if key != "expert_count" and not key.endswith(".expert_count"):
            continue
        prefix = key[:-len("expert_count")]
        total, used = info[key], info.get(prefix + "expert_used_count")
        if type(total) is not int or type(used) is not int or not 0 < used <= total:
            continue
        label = f"{used} of {total} routed experts per token"
        shared = info.get(prefix + "expert_shared_count", info.get(prefix + "shared_expert_count"))
        if type(shared) is int and shared >= 0:
            label += f" · {shared} shared"
        report("experts", label)
        return


def _metrics(chunk, report, usage=None):
    """Ollama timings are in nanoseconds. Generation rate excludes loading and prompt evaluation."""
    # Ignore malformed counters instead of letting them overflow SQLite's SUM.
    values = {
        k: v for k, v in chunk.items()
        if type(v) is int and 0 <= v < (2**31 if k.endswith("_count") else 2**63)
    }
    fields = []
    tokens = values.get("eval_count")
    tps = load_s = None
    if tokens is not None:
        fields.append(f"{tokens} generated tokens")
        if values.get("eval_duration"):
            tps = tokens * 1_000_000_000 / values["eval_duration"]
            fields.append(f"{tps:.1f} tokens/s")
    if "total_duration" in values:
        fields.append(f"{values['total_duration'] / 1_000_000_000:.2f}s total")
    elif "eval_duration" in values and values["eval_duration"]:
        fields.append(f"{values['eval_duration'] / 1_000_000_000:.2f}s generation")
    if "load_duration" in values:
        load_s = values["load_duration"] / 1_000_000_000
        fields.append(f"{load_s:.2f}s load")
    if "prompt_eval_count" in values:
        fields.append(f"{values['prompt_eval_count']} prompt tokens")
    if usage is not None:
        usage.update(prompt=values.get("prompt_eval_count"), tokens=tokens, tps=tps, load_s=load_s)
    if fields and report:
        report("metrics", " · ".join(fields))


def pull(name, emit, cancel):
    """Download a Library model. Progress totals are per Ollama layer."""
    _check(cancel)
    if not _local_name(name):
        raise ProviderError("Choose a local Ollama Library model.")
    with _open(_OLLAMA + "pull", {"model": name, "stream": True}, timeout=300,
               cancel=cancel) as response:
        for line in response:
            _check(cancel)
            if not line.strip():
                continue
            item = _decode(line)
            status = item["status"]
            emit(
                {
                    "status": str(status),
                    "completed": int(item.get("completed", 0)),
                    "total": int(item.get("total", 0)),
                }
            )
            if status == "success":
                return
    # A socket shutdown can look like a normal EOF to the line iterator.
    _check(cancel)
    raise ProviderError("Model download ended without confirmation.")


def _sse(response):
    """Read JSON server-sent events, ignoring keepalives and event labels."""
    fields = []
    for line in response:
        if line.startswith(b"data:"):
            fields.append(line[5:].strip())
        elif not line.strip() and fields:
            raw = b"\n".join(fields)
            if raw == b"[DONE]":
                return
            yield _decode(raw)
            fields.clear()
    if fields and fields != [b"[DONE]"]:
        yield _decode(b"\n".join(fields))


def _cloud_request(provider, messages, stream):
    key = _key(provider)
    if not key:
        raise ProviderError("No API key configured for the selected provider.")
    payload = {"model": cloud_model(provider), "stream": stream}
    if provider == "openai":
        payload.update(input=messages, store=False, max_output_tokens=4096)
        headers = {"Authorization": "Bearer " + key}
    else:
        payload.update(messages=messages, max_tokens=4096)
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return _CLOUD[provider][0], payload, headers


def _check_claude_stop(reason):
    # No tool execution or server-side resumption is available in this client.
    # Preserve compatibility with transports that omit the optional reason.
    if reason == "max_tokens":
        raise ProviderError("Claude reached its output limit.")
    if reason not in (None, "end_turn", "stop_sequence", "refusal"):
        raise ProviderError("Claude did not complete the response.")


def _final(provider, obj):
    if provider == "openai":
        if obj.get("status", "completed") != "completed":
            raise ProviderError("OpenAI did not complete the response.")
        for message in obj["output"]:
            if message.get("type") == "message":
                for part in message["content"]:
                    if part["type"] == "output_text":
                        yield part["text"]
                    elif part["type"] == "refusal":
                        yield part["refusal"]
    else:
        _check_claude_stop(obj.get("stop_reason"))
        for part in obj["content"]:
            if part["type"] == "text":
                yield part["text"]


class _Notice(str):
    """A status line appended to visible text. Never counts as an answer."""


def _chunks(model, response, stream, cancel, limit=None, report=None, usage=None):
    if model not in _CLOUD:
        for raw in response if stream else [response.read()]:
            _check(cancel)
            if not raw.strip():
                continue
            chunk = _decode(raw)
            if _remote(chunk):
                raise ProviderError("Unexpected remote response from Ollama.")
            yield chunk.get("message", {}).get("content", "")
            if chunk.get("done") is True:
                _check(cancel)
                reason, count = chunk.get("done_reason"), chunk.get("eval_count")
                if reason not in (None, "", "stop", "length"):
                    raise ProviderError("Ollama did not complete the response.")
                _metrics(chunk, report, usage)
                capped = type(limit) is int and limit > 0
                if reason == "length" and not capped:
                    raise ProviderError("Ollama reached its output limit.")
                if capped and (
                    reason == "length" or (not reason and type(count) is int and count >= limit)
                ):
                    note = f"Reached the {limit}-token output limit. Ask me to continue."
                    if report:
                        report("limit", note)
                    if usage is not None:
                        usage["incomplete"] = True
                    yield _Notice(f"\n\n[{note}]")
                return
    elif not stream:
        yield from _final(model, _decode(response.read()))
        return
    else:
        for event in _sse(response):
            _check(cancel)
            yield ""  # Lets the caller's tick run during hidden reasoning events.
            kind = event.get("type")
            if kind in ("error", "response.failed", "response.incomplete"):
                raise ProviderError("Cloud generation did not complete.")
            if model == "openai":
                if kind == "response.completed":
                    if event.get("response", {}).get("status", "completed") != "completed":
                        raise ProviderError("OpenAI did not complete the response.")
                    return
                if kind in ("response.output_text.delta", "response.refusal.delta"):
                    yield event["delta"]
            elif kind == "message_stop":
                return
            elif kind == "message_delta":
                _check_claude_stop(event["delta"].get("stop_reason"))
            elif kind == "content_block_delta" and event["delta"]["type"] == "text_delta":
                yield event["delta"]["text"]
    raise ProviderError("Response ended before the provider confirmed completion.")


def chat(model, messages, stream, emit, cancel, *, plan=None, report=None, usage=None,
         tick=None, image=None):
    """Dispatch exactly one generation. Only visible text reaches the caller.

    ``tick`` is called with no arguments for each received chunk that is not
    passed to ``emit``, including hidden reasoning chunks. When given, the
    request streams on the wire even if ``stream`` is False, so progress,
    thermal and cancellation checks run mid-response while visible text is
    still buffered into one finished reply. Every provider here streams, so
    none needs a buffered fallback.
    """
    _check(cancel)
    wire = bool(stream) or tick is not None
    if not isinstance(model, str) or not isinstance(messages, list) or not messages:
        raise ProviderError("A model and messages are required.")
    clean = []
    for msg in messages:
        if (
            not isinstance(msg, dict)
            or msg.get("role") not in ("user", "assistant")
            or not isinstance(msg.get("content"), str)
        ):
            raise ProviderError("Only user and assistant text messages are supported.")
        if "images" in msg or "image" in msg:
            raise ProviderError("Images must be attached separately to the current question.")
        clean.append({"role": msg["role"], "content": msg["content"]})
    if image is not None and (not isinstance(image, cli_image.Image)
                              or clean[-1]["role"] != "user" or not _local_name(model)):
        raise ProviderError("Choose an installed local vision model for this image.")
    limit = None
    if model in _CLOUD:
        url, body, headers = _cloud_request(model, clean, wire)
    else:
        meta = _check_local(model)
        if image is not None:
            # Check /show again at dispatch. The selected tag may have changed
            # since discovery. Only the current user message receives the image.
            if not supports_vision(meta):
                raise ProviderError("Ollama could not confirm vision support. No message was sent.")
            clean[-1]["images"] = [image.encoded()]
        info = meta.get("model_info")
        if not isinstance(info, dict):
            info = {}
        if report:
            _experts(info, report)
        url, headers = _OLLAMA + "chat", {}
        body = {
            "model": model,
            "stream": wire,
            "messages": clean,
            "options": {"num_ctx": 4096},
        }
        if plan is not None:
            body.update(options=plan["options"], keep_alive=plan["keep_alive"], truncate=False)
            if plan.get("workflow_schema"):
                body["format"] = plan["workflow_schema"]
                body["options"] = dict(body["options"], temperature=0, seed=17)
            limit = plan["options"].get("num_predict")
            # Other Qwen releases may require thinking even in economy mode.
            base, _, tag = model.lower().partition(":")
            if (
                (plan.get("economy") or plan.get("workflow_schema")) and base == "qwen3"
                and info.get("general.architecture", "qwen3") in ("qwen3", "qwen3moe")
                and "thinking" not in tag and "instruct" not in tag
            ):
                body["think"] = False
    _check(cancel)
    parts = []
    visible = False
    notice = False
    with _open(url, body, headers, cancel=cancel) as response:
        for part in _chunks(model, response, wire, cancel, limit, report, usage):
            _check(cancel)
            if not isinstance(part, str):
                raise ProviderError("Received invalid message content.")
            if part:
                parts.append(part)
                if isinstance(part, _Notice):
                    notice = True
                elif part.strip():
                    visible = True
            if part and stream:
                emit(part)
            elif tick is not None:
                tick()
    _check(cancel)
    if not visible:
        # A limit notice or whitespace alone is never a completed answer.
        if notice:
            raise ProviderError(
                "The model reached its output limit before writing a visible answer. "
                "Try a shorter request, or use a model that answers without long reasoning."
            )
        raise ProviderError("Provider returned no text.")
    return "".join(parts)
