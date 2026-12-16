"""Approved, one-shot desktop actions inside the AI OS Xfce guest.

The MCP caller obtains approval. Native X11 calls run in a time-bounded child
with a fixed display and an environment independent of the model provider.
"""

import base64
import ctypes as c
import json
from pathlib import Path
import subprocess
import sys
import threading

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from system import desktop_actions as actions
else:
    from . import desktop_actions as actions


def _tool(name, description, props, *required):
    return dict(name="desktop_" + name, description=description, inputSchema=dict(
        type="object", properties=props, required=list(required), additionalProperties=False))


_AXIS = dict(type="integer", minimum=0, maximum=8191)
_APP = dict(type="string", enum=sorted(actions._OPEN))
_KEYS = {
    "enter": "Return", "escape": "Escape", "tab": "Tab", "backspace": "BackSpace",
    "delete": "Delete", "space": "space", "left": "Left", "right": "Right",
    "up": "Up", "down": "Down", "home": "Home", "end": "End", "pageup": "Page_Up",
    "pagedown": "Page_Down", "shift+tab": "Shift_L Tab", "ctrl+a": "Control_L a",
    "ctrl+f": "Control_L f", "ctrl+s": "Control_L s", "ctrl+z": "Control_L z",
    "ctrl+y": "Control_L y", "ctrl+shift+z": "Control_L Shift_L z",
}
_BUTTON = {"left": 1, "middle": 2, "right": 3}
TOOLS = [
    _tool("screenshot", "Read the entire Linux guest screen as a PNG. May contain private content.", {}),
    _tool("move", "Move the pointer to guest screen pixels from the top left.",
          dict(x=_AXIS, y=_AXIS), "x", "y"),
    _tool("click", "Click at guest screen pixels from the top left. Use count 2 for double-click.",
          dict(x=_AXIS, y=_AXIS, button=dict(type="string", enum=list(_BUTTON)),
               count=dict(type="integer", minimum=1, maximum=2)), "x", "y"),
    _tool("scroll", "Scroll at the current pointer position. Positive steps scroll down.",
          dict(steps=dict(type="integer", minimum=-15, maximum=15)), "steps"),
    _tool("key", "Press one listed shortcut in the focused guest app.",
          dict(key=dict(type="string", enum=list(_KEYS))), "key"),
    _tool("type", "Type one printable line in a focused guest app. Use desktop_key for Enter.",
          dict(text=dict(type="string", minLength=1, maxLength=1024)), "text"),
    _tool("open", "Open a supported app inside the Linux guest.", dict(app=_APP), "app"),
    _tool("focus", "Focus an existing app inside the Linux guest.", dict(app=_APP), "app"),
]
_SCHEMAS = {tool["name"]: tool["inputSchema"] for tool in TOOLS}
_INPUT = threading.Lock()


def _validate(name, args):
    spec = _SCHEMAS.get(name) if isinstance(name, str) else None
    if not spec or type(args) is not dict or not set(spec["required"]) <= args.keys() <= spec["properties"].keys():
        raise ValueError("Check the guest desktop tool name and arguments.")
    for field, value in args.items():
        rule = spec["properties"][field]
        if rule["type"] == "integer":
            if type(value) is not int or not rule["minimum"] <= value <= rule["maximum"]:
                raise ValueError("Invalid integer for " + field + ".")
        elif type(value) is not str or ("enum" in rule and value not in rule["enum"]):
            raise ValueError("Unsupported " + field + ".")
    if name == "desktop_type" and (not 1 <= len(args["text"]) <= 1024 or not args["text"].isprintable()):
        raise ValueError("Enter one line of up to 1024 printable characters.")
    if name == "desktop_scroll" and not args["steps"]:
        raise ValueError("Use a nonzero number of scroll steps.")


class Desktop:
    def call(self, name, arguments):
        _validate(name, arguments)
        if not actions.available():
            raise RuntimeError("Open AI OS in its Linux virtual desktop as the guest user.")
        with _INPUT:
            if name in ("desktop_open", "desktop_focus"):
                step = dict(action=name[8:] + "_app", app=arguments["app"])
                return {"message": actions.execute(step, approved=True)}
            env = actions._session()
            env["AIOS_GUEST"] = "1"
            try:
                result = subprocess.run(
                    [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--guest"],
                    cwd="/home/ai", env=env, input=json.dumps([name, arguments]).encode(),
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8, shell=False)
                if result.returncode:
                    raise RuntimeError("Could not contact the guest X11 display.")
                response = json.loads(result.stdout)
            except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
                raise RuntimeError("The guest desktop action could not finish.") from exc
            if "error" in response:
                raise RuntimeError(response["error"])
            return response

    def close(self):
        """Each request releases its display and exits independently."""


# X11 bindings live only in the bounded child. GTK already authenticates :0.
_P, _I, _U, _L = c.c_void_p, c.c_int, c.c_uint, c.c_ulong


def _bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


class _Screen:
    def __init__(self):
        gtk = c.CDLL("libgtk-3.so.0")
        gdk = c.CDLL("libgdk-3.so.0")
        if not _bind(gtk, "gtk_init_check", _I, _P, _P)(None, None):
            raise RuntimeError("Guest display unavailable. Open the Linux desktop first.")
        self.gdk = gdk
        self.root = _bind(gdk, "gdk_get_default_root_window", _P)()
        display = _bind(gdk, "gdk_display_get_default", _P)()
        if not self.root or not display:
            raise RuntimeError("No active guest screen.")
        self.display = _bind(gdk, "gdk_x11_display_get_xdisplay", _P, _P)(display)
        self.width = _bind(gdk, "gdk_window_get_width", _I, _P)(self.root)
        self.height = _bind(gdk, "gdk_window_get_height", _I, _P)(self.root)
        scale = _bind(gdk, "gdk_window_get_scale_factor", _I, _P)(self.root)
        if not self.display or scale != 1 or not 0 < self.width * self.height <= 8388608:
            raise RuntimeError("Use the standard AI OS guest display at 100% scale.")

    def screenshot(self):
        snap = _bind(self.gdk, "gdk_pixbuf_get_from_window", _P, _P, _I, _I, _I, _I)
        pixbuf = snap(self.root, 0, 0, self.width, self.height)
        if not pixbuf:
            raise RuntimeError("Could not capture the guest screen.")
        # This short-lived process is the only owner of the native image.
        png = c.CDLL("libgdk_pixbuf-2.0.so.0")
        save = _bind(png, "gdk_pixbuf_save_to_bufferv", _I, _P, _P, _P, c.c_char_p, _P, _P, _P)
        buf, size = _P(), c.c_size_t()
        if not save(pixbuf, c.byref(buf), c.byref(size), b"png", None, None, None) or not buf:
            raise RuntimeError("Could not encode the guest screen.")
        return {"png": base64.b64encode(c.string_at(buf, size.value)).decode("ascii")}

    def _focus(self):
        # Walk from the current focus widget up to its owning client. Constrain
        # key events to supported applications, including the guest editor.
        x, d = self.x, self.display
        get = _bind(x, "XGetInputFocus", _I, _P, _P, _P)
        hint = _bind(x, "XGetClassHint", _I, _P, _L, _P)
        tree = _bind(x, "XQueryTree", _I, _P, _L, _P, _P, _P, _P)
        free = _bind(x, "XFree", _I, _P)
        win, revert = _L(), _I()
        get(d, c.byref(win), c.byref(revert))
        for _ in range(12):
            if win.value < 2:
                break
            fields = (_P * 2)()
            if hint(d, win, fields):
                group = c.string_at(fields[1]).lower() if fields[1] else b""
                for field in fields:
                    if field:
                        free(field)
                if group in (b"mousepad", b"thunar", b"chromium", b"chromium-browser", b"google-chrome"):
                    return group
                if group:
                    break
            root, parent, children, count = _L(), _L(), _P(), _U()
            if not tree(d, win, c.byref(root), c.byref(parent), c.byref(children), c.byref(count)):
                break
            if children:
                free(children)
            win = parent
        raise RuntimeError("Focus the guest editor, file manager or browser before sending keys.")

    def _chords(self, name, args):
        group = self._focus()
        x, d = self.x, self.display
        sym = _bind(x, "XStringToKeysym", _L, c.c_char_p)
        code = _bind(x, "XKeysymToKeycode", c.c_ubyte, _P, _L)
        value = _bind(x, "XkbKeycodeToKeysym", _L, _P, c.c_ubyte, _I, _I)

        def named(key):
            result = code(d, sym(key.encode("ascii")))
            if not result:
                raise RuntimeError("Shortcut unavailable on this keyboard.")
            return result

        if name == "desktop_key":
            return [[named(key) for key in _KEYS[args["key"]].split()]]
        shift = named("Shift_L")
        chords = []
        for char in args["text"]:
            k = code(d, ord(char)) if ord(char) <= 255 else 0
            if k and value(d, k, 0, 0) == ord(char):
                chords.append([k])
            elif k and value(d, k, 0, 1) == ord(char):
                chords.append([shift, k])
            elif group == b"mousepad":
                # GTK's Unicode composition requires no clipboard or keymap writes.
                chords.append([named("Control_L"), shift, named("u")])
                chords.extend([named(ch)] for ch in format(ord(char), "x"))
                chords.append([named("Return")])
            else:
                raise RuntimeError("Use the text editor for characters outside the guest keyboard layout.")
        return chords

    def run(self, name, args):
        if name == "desktop_screenshot":
            return self.screenshot()
        self.x = c.CDLL("libX11.so.6")
        xt = c.CDLL("libXtst.so.6")
        d = self.display
        query = _bind(xt, "XTestQueryExtension", _I, _P, _P, _P, _P, _P)
        if not query(d, *(c.byref(_I()) for _ in range(4))):
            raise RuntimeError("The guest display needs the XTEST extension.")
        motion = _bind(xt, "XTestFakeMotionEvent", _I, _P, _I, _I, _I, _L)
        button = _bind(xt, "XTestFakeButtonEvent", _I, _P, _U, _I, _L)
        key = _bind(xt, "XTestFakeKeyEvent", _I, _P, _U, _I, _L)
        if name in ("desktop_move", "desktop_click"):
            x, y = args["x"], args["y"]
            if x >= self.width or y >= self.height:
                raise RuntimeError("Coordinates lie outside the current guest screenshot.")
            if not motion(d, 0, x, y, 0):
                raise RuntimeError("The guest pointer could not move.")
        if name in ("desktop_click", "desktop_scroll"):
            steps = args.get("steps", 0)
            which = (5 if steps > 0 else 4) if steps else _BUTTON[args.get("button", "left")]
            for _ in range(abs(steps) or args.get("count", 1)):
                down = button(d, which, 1, 0)
                up = button(d, which, 0, 0)
                if not down or not up:
                    raise RuntimeError("Could not send a guest pointer event.")
        if name in ("desktop_key", "desktop_type"):
            for chord in self._chords(name, args):
                pressed = []
                try:
                    for k in chord:
                        if not key(d, k, 1, 0):
                            raise RuntimeError("Could not send a guest key.")
                        pressed.append(k)
                finally:
                    for k in reversed(pressed):
                        key(d, k, 0, 0)
        _bind(self.x, "XSync", _I, _P, _I)(d, 0)
        return {"sent": name}


def _main():
    if sys.argv[1:] != ["--guest"] or not actions.available():
        return 2
    try:
        name, args = json.loads(sys.stdin.buffer.read(32768))
        _validate(name, args)
        if name not in ("desktop_open", "desktop_focus"):
            print(json.dumps(_Screen().run(name, args)))
            return 0
    except (OSError, AttributeError):
        print(json.dumps({"error": "Install GTK 3, GDK Pixbuf, X11 and libXtst inside the Linux guest."}))
        return 0
    except (RuntimeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(_main())
