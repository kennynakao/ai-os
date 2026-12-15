"""AI OS local monitor. Adafruit ESP32-S3 TFT Feather, 240 × 135 pixels."""
import json
import time
import board
import displayio
import terminalio
import usb_cdc
from adafruit_display_text import label

group = displayio.Group()
board.DISPLAY.root_group = group


def line(y, scale, color):
    item = label.Label(terminalio.FONT, text=" ", scale=scale, color=color, x=6, y=y)
    group.append(item)
    return item


model = line(15, 2, 0xB9D6F0)
state = line(40, 1, 0xFFAC52)
speed = line(68, 3, 0xF5F6E9)
counts = line(100, 1, 0xE2E6EB)
footer = line(119, 1, 0xA7BCCF)


def clear(status):
    model.text = "AI OS"
    state.text = status
    speed.text = "-- tok/s"
    counts.text = footer.text = " "


def metric(value, maximum, fmt="%d"):
    if type(value) in (int, float) and 0 <= value <= maximum:
        return fmt % value
    return "--"


def draw(data):
    status = data.get("state")
    if status == "offline":
        clear("WORKSPACE OFFLINE")
        return
    if status not in ("idle", "running", "stopping"):
        raise ValueError("Unknown state")
    name = data.get("model") or "AI OS"
    if not isinstance(name, str) or any(ord(c) < 32 or ord(c) > 126 for c in name):
        raise ValueError("Invalid model")
    model.text = name[:19]
    if status == "idle":
        state.text = "IDLE  /  LAST COMPLETION" if data.get("model") else "IDLE"
        speed.text = metric(data.get("tps"), 9999, "%.1f") + " tok/s"
        counts.text = "In %s   Out %s" % (metric(data.get("prompt"), 10**9),
                                          metric(data.get("tokens"), 10**9))
    else:
        state.text = "GENERATING" if status == "running" else "STOPPING"
        speed.text = metric(data.get("elapsed"), 9999999, "%.1f") + " s"
        counts.text = "Rate available after completion"
    temp = metric(data.get("temp"), 150)
    heat = data.get("thermal")
    if temp != "--":
        reading = temp + " C"
    elif heat in ("nominal", "fair", "serious", "critical"):
        reading = heat.upper()
    else:
        reading = "--"
    footer.text = "All out %s CPU %s" % (metric(data.get("total"), 10**15), reading)


port = usb_cdc.data
clear("WAITING FOR USB")
if port is None:
    state.text = "CHECK BOOT.PY AND POWER CYCLE"
else:
    port.timeout = 0
    port.write_timeout = 0
    buf = bytearray()
    drop = False
    last = None
    hello_at = 0
    while True:
        now = time.monotonic()
        if not port.connected:
            if last is not None:
                clear("WAITING FOR USB")
            last = None
            if buf:
                buf = bytearray()
            drop = False
        else:
            if last is not None and now - last > 6:
                clear("WAITING FOR BRIDGE")
                last = None
            if last is None and now >= hello_at:
                port.write(b"AIOS-PANEL-1\n")
                hello_at = now + 0.5
            n = min(256, port.in_waiting)
            if n:
                for byte in port.read(n) or b"":
                    if byte == 10:
                        if buf and not drop:
                            try:
                                draw(json.loads(buf.decode("ascii")))
                                last = now
                            except (ValueError, TypeError, AttributeError, OverflowError):
                                clear("INVALID STATUS RECORD")
                        buf = bytearray()
                        drop = False
                    elif len(buf) < 384:
                        buf.append(byte)
                    else:
                        drop = True
        time.sleep(0.05)
