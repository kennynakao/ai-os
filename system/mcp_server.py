"""Local-only MCP over stdio. The launching operator grants tool families.

Start with .venv/bin/python -B -m system.mcp_server. Never listen on a network
socket. The in-app client additionally requires consent for each operation.
"""
import argparse
import json
import os
from pathlib import Path
import sys

from . import __version__, agent_browser, agent_desktop, agent_files, desktop_actions

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
INFO = {"name": "ai-os-local", "version": __version__}
READ = {"file_list", "file_find", "file_read"}
NAMESPACE = "io.modelcontextprotocol/"
LIMIT = 2 * 1024 * 1024


def agent_root(root=None, workspace=None):
    """The operator picks the directory. The model never supplies this path."""
    base = Path(root or os.environ.get("AIOS_AGENT_ROOT") or Path.home() / "Agent").expanduser()
    if not base.is_absolute() or ".." in base.parts:
        raise ValueError("Select an absolute agent folder.")
    target = base.resolve()
    home = Path.home()
    protected = [
        Path(__file__).resolve().parents[1],
        Path(workspace or os.environ.get("AIOS_HOME") or Path(__file__).resolve().parents[1] / ".runtime/data"),
        Path(os.environ.get("AIOS_KEY_DIR") or home / ".config/ai-os/keys"),
        home / ".config", home / ".ssh", home / ".gnupg", home / ".ollama",
        home / "Library", home / ".local/share/ai-os",
    ]
    for item in protected:
        item = item.expanduser().resolve()
        if target == item or item in target.parents or target in item.parents:
            raise ValueError("Choose a dedicated folder outside workspace data, keys and application code.")
    return base


class Tools:
    def __init__(self, root=None, *, write=False, browser=False, desktop=False,
                 headless=False, workspace=None):
        self.root = agent_root(root, workspace)
        self.backends = {"file": agent_files.Files(self.root)}
        tools = [v for v in agent_files.TOOLS if write or v["name"] in READ]
        if browser:
            self.backends["browser"] = agent_browser.Browser(headless=headless)
            tools += agent_browser.TOOLS
        if desktop:
            if not desktop_actions.available():
                self.close()
                raise RuntimeError("Desktop control requires the active AI OS Linux guest.")
            self.backends["desktop"] = agent_desktop.Desktop()
            tools += agent_desktop.TOOLS
        self.specs = {v["name"]: v for v in tools}

    def call(self, name, args):
        if not isinstance(name, str) or name not in self.specs or not isinstance(args, dict):
            raise ValueError("Unavailable tool or invalid arguments.")
        return self.backends[name.split("_", 1)[0]].call(name, args)

    def close(self):
        for impl in self.backends.values():
            impl.close()


def _text(value):
    return {"type": "text", "text": value}


class Protocol:
    """Serve a single client per process. No remote control over launch policy."""
    def __init__(self, tools):
        self.tools = tools
        self.handshake = None
        self.initialized = False

    def handle(self, msg):
        request_id = msg.get("id") if type(msg) is dict else None

        def error(code, message, **data):
            obj = dict(code=code, message=message)
            if data:
                obj["data"] = data
            return dict(jsonrpc="2.0", id=request_id, error=obj)

        if type(msg) is not dict or msg.get("jsonrpc") != "2.0" or type(msg.get("method")) is not str:
            request_id = None
            return error(-32600, "Invalid request")
        method, params = msg["method"], msg.get("params", {})
        if "id" not in msg:
            if method == "notifications/initialized" and self.handshake:
                self.initialized = True
            return None
        if type(request_id) not in (str, int):
            request_id = None
            return error(-32600, "Invalid request ID")
        if type(params) is not dict or type(params.get("_meta", {})) is not dict:
            return error(-32602, "Invalid parameters")
        meta = params.get("_meta", {})
        version = meta.get(NAMESPACE + "protocolVersion")
        modern = version == MODERN
        if version is not None and not modern and version not in LEGACY:
            return error(-32022, "Unsupported protocol version", supported=[MODERN, *LEGACY], requested=version)

        def reply(**result):
            if modern:
                result["resultType"] = "complete"
            return dict(jsonrpc="2.0", id=request_id, result=result)

        if method == "server/discover":
            modern = True
            return reply(supportedVersions=[MODERN, *LEGACY], capabilities={"tools": {}},
                         _meta={NAMESPACE + "serverInfo": INFO})
        if method == "initialize" and not modern:
            if self.handshake or type(params.get("protocolVersion")) is not str:
                return error(-32602, "Expected a single initialization with a protocol version")
            self.handshake = params["protocolVersion"] if params["protocolVersion"] in LEGACY else LEGACY[0]
            return reply(protocolVersion=self.handshake, serverInfo=INFO, capabilities={"tools": {}})
        if method == "ping":
            return reply()
        if not modern and not self.initialized:
            return error(-32002, "Initialize the local session first")
        if method == "tools/list":
            return reply(tools=list(self.tools.specs.values()))
        if method != "tools/call":
            return error(-32601, "Method not found")
        name, args = params.get("name"), params.get("arguments", {})
        if type(name) is not str or name not in self.tools.specs or type(args) is not dict:
            return error(-32602, "Unknown tool or invalid arguments")
        try:
            result = self.tools.call(name, args)
            image = result.get("png")
            if image:
                return reply(content=[dict(type="image", mimeType="image/png", data=image)], isError=False)
            return reply(content=[_text(json.dumps(result, ensure_ascii=False))], isError=False)
        except (ValueError, RuntimeError) as exc:
            return reply(content=[_text(str(exc)[:350])], isError=True)
        except OSError:
            return reply(content=[_text("Local operation failed. Check permissions and app availability.")],
                         isError=True)


def _bad_number(_):
    raise ValueError("Nonfinite number")


def serve(tools, source, output):
    peer = Protocol(tools)
    while True:
        raw = source.readline(LIMIT + 1)
        if not raw:
            break
        try:
            if len(raw) > LIMIT:
                while raw and not raw.endswith(b"\n"):
                    raw = source.readline(LIMIT + 1)
                raise ValueError("Message too long")
            ans = peer.handle(json.loads(raw.decode("utf-8"), parse_constant=_bad_number))
        except (UnicodeError, ValueError, RecursionError):
            ans = dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Invalid JSON"))
        if ans is not None:
            output.write(json.dumps(ans, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n")
            output.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="Absolute private folder, defaults to ~/Agent")
    parser.add_argument("--write", action="store_true", help="Enable file changes and trash")
    parser.add_argument("--browser", action="store_true", help="Enable isolated Chromium controls")
    parser.add_argument("--headless", action="store_true", help="Run the isolated browser without a window")
    parser.add_argument("--desktop", action="store_true", help="Enable verified guest input and screenshots")
    try:
        tools = Tools(**vars(parser.parse_args()))
    except (ValueError, RuntimeError, OSError) as exc:
        raise SystemExit(str(exc)) from None
    try:
        serve(tools, sys.stdin.buffer, sys.stdout)
    finally:
        tools.close()


if __name__ == "__main__":
    main()
