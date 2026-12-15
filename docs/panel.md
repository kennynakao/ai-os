# Pocket status display

Run the optional display bridge beside AI OS on Linux or macOS. It reads the same local metrics as [Device Monitor](http://127.0.0.1:8765/monitor). The workspace, model service and chat work normally with no display attached.

## Preview without hardware

Start the updated workspace. In a second terminal at the project root, use Python 3.9 or newer.

```sh
python3 companion/panel.py --preview --once
```

Omit `--once` to watch for changes. Start a local chat. The terminal prints the JSON that the screen would receive. For a [Pi workspace forwarded through the companion](companion.md), add `--port 8766` in the terminal on the laptop. Use the workspace port, not the Linux desktop viewer port.

| Display | Meaning |
| --- | --- |
| Generating or stopping | Current local model and elapsed seconds, including load and prompt processing. |
| Idle / last completion | Most recently completed local model, its final generation rate, and input and output token counts. |
| All out | Sum of reported output tokens across retained local generations. Deleting a chat removes its counts. |
| CPU | Inference host temperature when available, otherwise its thermal state. Missing metrics show dashes. |
| Workspace offline | The bridge cannot read a valid monitor response. It retries every two seconds. |

The bridge samples once per second while online. Very short tasks can finish between samples. Generation speed uses the final model timing, so a previous answer's speed never appears as a live rate. Prompt and answer text, filenames, chat identifiers and credentials stay off the display. The model tag is visible to anyone who can see the screen. Cloud calls, file searches and downloads do not count as local model generations.

## Set up the USB screen

1. Use the standard [Adafruit 5483 TFT Feather](https://www.adafruit.com/product/5483) with a 240 × 135 screen and a USB data cable. Back up any files already on the board. Follow the [board-specific CircuitPython installation guide](https://circuitpython.org/board/adafruit_feather_esp32s3_tft/).
2. Get the [CircuitPython bundle](https://circuitpython.org/libraries) matching the installed major version. Copy `adafruit_display_text` and its dependencies to `CIRCUITPY/lib`.
3. Copy [boot.py](../companion/panel/boot.py) and [code.py](../companion/panel/code.py) into the root of `CIRCUITPY`. Safely eject the volume and reconnect power. These files turn off USB MIDI and HID on the accessory and enable separate [console and data interfaces](https://docs.circuitpython.org/en/latest/shared-bindings/usb_cdc/index.html).
4. Identify the new **data** interface by comparing the ports present before and after connecting the board. On Linux check `/dev/ttyACM*` and on macOS check `/dev/cu.usbmodem*`. Use the correct interface for this board in the command below. The example names are placeholders.

```sh
# Linux
python3 companion/panel.py --serial /dev/ttyACM1

# macOS
python3 companion/panel.py --serial /dev/cu.usbmodem12302
```

Keep the bridge running. Stop it with **Ctrl+C**. The firmware clears the previous values when the USB data connection closes or when it misses updates for six seconds. If you unplug the board, confirm its device name again before restarting the bridge.

## Troubleshooting

- **No panel greeting** means the selected port did not send `AIOS-PANEL-1`. Check that the data interface is selected, both updated firmware files are installed, no serial console is holding the port, and the board has been power cycled. The earlier standalone benchmark firmware lacks this greeting. The bridge waits for it before transmitting any measurements.
- **Permission denied** means the current account cannot open that device. Check local serial device permissions and close other monitor programs. The bridge needs no administrator privileges or network port forwarding on a native installation.
- **Workspace offline** can also indicate a previous AI OS build without the monitor endpoint. Run `--preview --once` against the same port. An offline snapshot exits with status 1.
- **Testing** uses `python3 -m unittest discover -s tests -p 'test_panel.py'`. The suite covers a pseudo-terminal and simulated display, including malformed, partial and stale packets. A physical screen, USB timing and the final enclosure still require bench testing.
