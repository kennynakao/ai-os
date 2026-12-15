"""USB endpoints for the Adafruit 5483 running CircuitPython."""
import usb_cdc
import usb_hid
import usb_midi

usb_hid.disable()
usb_midi.disable()
usb_cdc.enable(console=True, data=True)
