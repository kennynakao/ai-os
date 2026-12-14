"""Exercise the guest's desktop startup policy without a running VM."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET


VM = Path(__file__).resolve().parents[1] / "vm"
GUEST = VM / "guest"
BOOT = GUEST / "usr/local/sbin/ai-boot"
START = GUEST / "usr/local/bin/ai-start"
SESSION = Path("xfconf/xfce-perchannel-xml/xfce4-session.xml")
DEFAULTS = GUEST / "usr/local/share/ai-os/xdg"


class GuestSpeedTest(unittest.TestCase):
    def test_startup_scripts_parse(self):
        for script in (VM / "init.sh", BOOT, START, GUEST / "usr/local/sbin/ai-session"):
            with self.subTest(script=script.name):
                subprocess.run(["sh", "-n", str(script)], check=True)

    def test_drivers_for_virtual_and_usb_input(self):
        script = BOOT.read_text()
        drivers = script[script.index("for mod in "):script.index("udevd --daemon")]
        drivers = drivers.replace("/sys/bus/pci/devices/*/class", "pci-class")
        with TemporaryDirectory() as tmp:
            for pci, usb in [("0x030000", False), ("0x0c0330", True)]:
                (Path(tmp) / "pci-class").write_text(pci)
                modules = subprocess.check_output(
                    ["sh", "-ec", 'modprobe() { echo "$1"; }\n' + drivers],
                    cwd=tmp, text=True,
                ).splitlines()
                self.assertTrue({"virtio_gpu", "virtio_input", "evdev"}.issubset(modules))
                for name in ("xhci_pci", "usbhid", "hid_generic"):
                    self.assertEqual(name in modules, usb)

    def test_cursor_fallback(self):
        # Use a temporary copy of the boot overlay in place of the guest root.
        conf = "etc/X11/xorg.conf.d/20-virtio.conf"
        script = BOOT.read_text()
        start = script.index('case " $(cat /proc/cmdline) "')
        policy = script[start:script.index("esac", start) + 4]
        policy = policy.replace("/" + conf, "display.conf").replace("/proc/cmdline", "cmdline")
        with TemporaryDirectory() as tmp:
            display = Path(tmp) / "display.conf"
            for flags, expected in [("", "false"), ("aios.swcursor=10", "false"),
                                    ("console=tty0 aios.swcursor=1 quiet", "true")]:
                display.write_bytes((GUEST / conf).read_bytes())
                (Path(tmp) / "cmdline").write_text(flags)
                subprocess.run(["sh", "-ec", policy], cwd=tmp, check=True)
                self.assertIn(f'Option "SWCursor" "{expected}"', display.read_text())

    def test_session_override_only_for_managed_default(self):
        policy = START.read_text().split('wm="', 1)[0]
        with TemporaryDirectory() as tmp:
            config = Path(tmp) / ".config/xfce4"
            (config / SESSION).parent.mkdir(parents=True)

            def config_dirs():
                return subprocess.check_output(
                    ["sh", "-ec", policy + 'echo "$XDG_CONFIG_DIRS"'],
                    env={"HOME": tmp, "XDG_CONFIG_DIRS": "/test"}, text=True,
                ).strip()

            self.assertEqual(config_dirs(), "/test")
            (config / ".aios-installed").touch()
            self.assertEqual(config_dirs(), "/usr/local/share/ai-os/xdg:/test")
            (config / SESSION).write_text("custom session")
            self.assertEqual(config_dirs(), "/test")
            self.assertEqual((config / SESSION).read_text(), "custom session")

    def test_session_starts_window_manager_and_settings_before_panel_and_desktop(self):
        root = ET.parse(DEFAULTS / "xfce4" / SESSION)
        default = root.find(".//property[@name='FailsafeSessionName']").get("value")
        session = root.find(f".//property[@name='{default}']")
        count = int(session.find("property[@name='Count']").get("value"))
        groups = {}
        for number in range(count):
            key = f"Client{number}"
            command = session.find(f"property[@name='{key}_Command']/value").get("value")
            priority = int(session.find(f"property[@name='{key}_Priority']").get("value"))
            groups.setdefault(priority, set()).add(command)
        self.assertEqual([groups[p] for p in sorted(groups)],
                         [{"xfwm4", "xfsettingsd"}, {"xfce4-panel", "xfdesktop"}])

    def test_common_launchers_are_warmed_outside_session_startup(self):
        for label, program in [("files", "thunar"), ("search", "xfce4-appfinder")]:
            config = (DEFAULTS / "autostart" / f"aios-{label}.desktop").read_text()
            self.assertIn(f"Exec={program} --daemon\n", config)
            self.assertIn("OnlyShowIn=XFCE;", config)
            self.assertIn("StartupNotify=false", config)
