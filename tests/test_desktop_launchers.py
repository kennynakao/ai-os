"""Exercise the pre-login migration and launchers without requiring a running VM."""

import configparser
import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "desktop/overlay"
APPS = OVERLAY / "usr/share/applications"
OPENER = OVERLAY / "usr/local/bin/aios-open"
INSTALL = runpy.run_path(str(ROOT / "vm/guest/usr/local/bin/ai-shortcuts"))["install"]
KEYS = Path("xfconf/xfce-perchannel-xml/xfce4-keyboard-shortcuts.xml")
COMMANDS = "property[@name='commands']/property[@name='custom']"


class DesktopLaunchers(unittest.TestCase):
    def test_menu_routes_and_browser(self):
        with TemporaryDirectory() as folder:
            stub = Path(folder) / "chromium"
            stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            stub.chmod(0o755)

            def launch(*args):
                return subprocess.run(
                    [str(OPENER), *args], env={**os.environ, "PATH": folder},
                    capture_output=True, text=True,
                )

            routes = {route: "#" + route for route in ("chat", "library", "activity", "data", "settings")}
            routes["monitor"] = "monitor"
            found = set()
            for menu in APPS.glob("aios-*.desktop"):
                entry = configparser.ConfigParser(interpolation=None)
                entry.read(menu)
                ET.parse(OVERLAY / entry["Desktop Entry"]["Icon"].lstrip("/"))
                for section in entry.sections():
                    binary, route = entry[section]["Exec"].split()
                    if section == "Desktop Entry":
                        found.add(route)
                    self.assertEqual(binary, "/usr/local/bin/aios-open")
                    self.assertIn(route, routes)
                    call = launch(route)
                    self.assertEqual(call.returncode, 0)
                    self.assertIn("--app=http://127.0.0.1:8765/" + routes[route], call.stdout.splitlines())
                    self.assertNotIn("--no-sandbox", call.stdout)
            self.assertEqual(found, set(routes))
            self.assertIn("--new-window", launch("browser").stdout.splitlines())
            self.assertEqual(launch("https://example.com/").returncode, 2)
            key = "fa1d" * 8
            self.assertIn("--app=http://127.0.0.1:8765/#handoff/" + key,
                          launch("handoff", key).stdout.splitlines())
            for invalid in ("", key[:-1], key + "0", "/" + key[1:], key.upper(), key + "#chat"):
                self.assertEqual(launch("handoff", invalid).returncode, 2)


class ShortcutMigration(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.system = Path(folder.name)
        self.profile = self.system / "profile"
        self.keys = self.profile / KEYS
        self.keys.parent.mkdir(parents=True)
        (self.profile / ".aios-installed").touch()
        stock = self.system / "etc/xdg/xfce4" / KEYS
        stock.parent.mkdir(parents=True)
        stock.write_text("""<channel name="xfce4-keyboard-shortcuts" version="1.0">
          <property name="commands" type="empty"><property name="default" type="empty">
            <property name="&lt;Alt&gt;F3" type="string" value="xfce4-appfinder"/>
            <property name="&lt;Primary&gt;&lt;Alt&gt;t" type="string" value="exo-open --launch TerminalEmulator"/>
          </property></property>
        </channel>""")

    def shortcuts(self):
        section = ET.parse(self.keys).find(COMMANDS)
        return {child.get("name"): child.get("value") for child in section}

    def test_fresh_profile_keeps_existing_defaults(self):
        stock = self.system / "etc/xdg/Thunar/uca.xml"
        stock.parent.mkdir(parents=True)
        stock.write_text("<actions><action><name>Open terminal</name></action></actions>")
        INSTALL(self.profile, self.system)
        hotkeys = self.shortcuts()
        self.assertEqual(hotkeys["<Alt>F3"], "xfce4-appfinder")
        self.assertEqual(hotkeys["<Super>space"], "xfce4-appfinder")
        self.assertEqual(hotkeys["<Super>Return"], "/usr/local/bin/aios-open chat")
        self.assertEqual(hotkeys["<Super>b"], "/usr/local/bin/aios-open browser")
        self.assertEqual(hotkeys["<Super>e"], "thunar")
        self.assertEqual(hotkeys["<Primary><Alt>t"], "xfce4-terminal")
        self.assertEqual(hotkeys["override"], "true")
        self.assertEqual(hotkeys["<Primary><Alt>a"], "/usr/local/bin/aios-ask --selection")
        original, ask = ET.parse(self.profile.parent / "Thunar/uca.xml").findall("action")
        self.assertEqual(original.findtext("name"), "Open terminal")
        self.assertEqual(ask.findtext("name"), "Ask AI OS")
        self.assertEqual(ask.findtext("command"), "/usr/local/bin/aios-ask --files %F")
        self.assertEqual(ask.findtext("range"), "1-4")
        self.assertIn("*.md", ask.findtext("patterns").split(";"))
        self.assertIsNotNone(ask.find("text-files"))
        self.assertIsNone(ask.find("directories"))

    def test_upgrade_only_adds_new_actions_and_respects_later_deletion(self):
        (self.profile / ".aios-launchers-v1").touch()
        uca = self.profile.parent / "Thunar/uca.xml"
        uca.parent.mkdir()
        custom = "<actions><!--mine--><action><name>Tools</name><command>x %F</command></action></actions>"
        uca.write_text(custom)
        self.keys.write_text("""<channel name="xfce4-keyboard-shortcuts" version="1.0">
          <property name="commands" type="empty"><property name="custom" type="empty">
            <property name="&lt;Primary&gt;&lt;Alt&gt;a" type="string" value="custom-app"/>
            <property name="override" type="bool" value="true"/>
          </property></property>
        </channel>""")
        INSTALL(self.profile, self.system)
        self.assertEqual(self.shortcuts(), {"<Primary><Alt>a": "custom-app", "override": "true"})
        self.assertIn("<!--mine-->", uca.read_text())
        self.assertEqual([n.text for n in ET.parse(uca).findall("action/name")], ["Tools", "Ask AI OS"])
        uca.write_text(custom)
        INSTALL(self.profile, self.system)
        self.assertEqual(uca.read_text(), custom)

    def test_linked_thunar_settings_left_untouched(self):
        target = self.system / "shared.xml"
        target.write_text("<actions/>")
        (self.profile.parent / "Thunar").mkdir()
        (self.profile.parent / "Thunar/uca.xml").symlink_to(target)
        INSTALL(self.profile, self.system)
        self.assertEqual(target.read_text(), "<actions/>")
        self.assertIn("<Primary><Alt>a", self.shortcuts())

    def test_custom_commands_windows_and_pins_survive_upgrade(self):
        self.keys.write_text("""<channel name="xfce4-keyboard-shortcuts" version="1.0">
          <property name="commands" type="empty"><property name="custom" type="empty">
            <property name="&lt;Super&gt;b" type="string" value="custom-browser"/>
            <property name="override" type="bool" value="true"/>
          </property></property>
          <property name="xfwm4" type="empty"><property name="custom" type="empty">
            <property name="&lt;Super&gt;Return" type="string" value="maximize_window_key"/>
          </property></property>
        </channel>""")
        pin = self.profile / "panel/launcher-26/26.desktop"
        pin.parent.mkdir(parents=True)
        pin.write_text("custom launcher")
        INSTALL(self.profile, self.system)
        self.assertEqual(pin.read_text(), "custom launcher")
        self.assertEqual(self.shortcuts()["<Super>b"], "custom-browser")
        self.assertNotIn("<Super>Return", self.shortcuts())
        self.assertEqual(self.shortcuts()["<Super>space"], "xfce4-appfinder")

        # A user can delete an added shortcut in Xfce. The next boot must respect that.
        tree = ET.parse(self.keys)
        section = tree.find(COMMANDS)
        section.remove(section.find("property[@name='<Super>space']"))
        tree.write(self.keys)
        INSTALL(self.profile, self.system)
        self.assertNotIn("<Super>space", self.shortcuts())


if __name__ == "__main__":
    unittest.main()
