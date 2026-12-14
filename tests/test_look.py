"""Check desktop appearance on a temporary account before Xfce logs in."""

import hashlib
import os
import shutil
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET


USR = Path(__file__).resolve().parents[1] / "desktop/overlay/usr"
XFCE = USR / "share/ai-os/xfce"
OLD_HASH = "47aedf47de9cf3bd2db46144f6402c5d0c8217d0058935db7d5c5cc4fb94d240"
OLD_CSS = b"/* stock theme before upgrade */"


class DesktopAppearance(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.config = self.home / "custom settings"
        self.profile = self.config / "xfce4"
        self.channels = self.profile / "xfconf/xfce-perchannel-xml"
        self.panel = self.channels / "xfce4-panel.xml"
        self.wm = self.channels / "xfwm4.xml"
        self.css = self.config / "gtk-3.0/gtk.css"
        self.settings = self.css.with_name("settings.ini")
        # This also works from the downloadable archive without git history.
        script = (USR / "local/bin/aios-desktop-init").read_text()
        (self.home / "usr").symlink_to(USR, target_is_directory=True)
        self.script = script.replace("=/usr/share", "=./usr/share").replace(
            "cp /usr/share", "cp ./usr/share"
        ).replace(
            OLD_HASH, hashlib.sha256(OLD_CSS).hexdigest()
        )

    def login(self):
        subprocess.run(
            ["sh", "-c", self.script], cwd=self.home,
            env=dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.config)),
            check=True,
        )

    def old_profile(self):
        shutil.copytree(XFCE / "channels", self.channels)
        (self.profile / ".aios-installed").touch()
        self.css.parent.mkdir()
        self.css.write_bytes(OLD_CSS)
        self.panel.write_text(
            self.panel.read_text()
            .replace('value="58"', 'value="62"')
            .replace('value="44"', 'value="48"')
            .replace('name="digital-layout" type="uint" value="3"',
                     'name="digital-layout" type="uint" value="1"')
        )
        self.wm.write_text("".join(
            line for line in self.wm.read_text().splitlines(True) if "box_resize" not in line
        ))

    def check_defaults(self):
        self.assertEqual(self.css.read_bytes(), (XFCE / "gtk.css").read_bytes())
        self.assertIn("gtk-application-prefer-dark-theme=1", self.settings.read_text())
        self.assertEqual(self.panel.read_bytes(), (XFCE / "channels/xfce4-panel.xml").read_bytes())
        self.assertEqual(ET.parse(self.wm).find(".//property[@name='box_resize']").get("value"), "true")
        self.assertEqual(ET.parse(self.wm).find(".//property[@name='use_compositing']").get("value"), "false")

    def test_new_desktop(self):
        self.login()
        self.check_defaults()

    def test_prior_stock_menu_and_fonts(self):
        self.old_profile()
        (self.profile / ".aios-style-v2").touch()
        (self.profile / ".aios-menu-v3").touch()
        self.panel.write_text((XFCE / "channels/xfce4-panel.xml").read_text().replace("mark.svg", "apple.svg")
                              .replace('value="38"', 'value="34"')
                              .replace('name="icon-size" type="uint" value="24"',
                                       'name="icon-size" type="uint" value="20"'))
        self.wm.write_text((XFCE / "channels/xfwm4.xml").read_text().replace("Manrope Bold 11", "Sans Bold 10"))
        settings = self.channels / "xsettings.xml"
        settings.write_text(settings.read_text().replace("Manrope 11", "Sans 10"))
        self.login()
        self.check_defaults()
        self.assertIn("Manrope 11", settings.read_text())
        self.assertIn("Manrope Bold 11", self.wm.read_text())
        self.assertIn("icons/mark.svg", self.panel.read_text())

    def test_dock_and_clock_preferences_after_the_v2_upgrade(self):
        self.old_profile()
        (self.profile / ".aios-style-v2").touch()
        previous = self.panel.read_bytes()
        self.login()
        self.assertEqual(self.panel.read_bytes(), previous)

    def test_custom_icon_and_fonts_survive(self):
        self.old_profile()
        self.panel.write_text(self.panel.read_text().replace("icons/mark.svg", "icons/custom.svg"))
        self.wm.write_text(self.wm.read_text().replace("Manrope Bold 11", "Sans Bold 12"))
        settings = self.channels / "xsettings.xml"
        settings.write_text(settings.read_text().replace("Manrope 11", "Ubuntu 12"))
        self.login()
        self.assertIn("icons/custom.svg", self.panel.read_text())
        self.assertIn("Sans Bold 12", self.wm.read_text())
        self.assertIn("Ubuntu 12", settings.read_text())

    def test_mark_matches_sidebar(self):
        web = Path(__file__).resolve().parents[1] / "web"
        self.assertEqual((XFCE.parent / "icons/mark.svg").read_bytes(), (web / "icon.svg").read_bytes())

    def test_stock_upgrade_once(self):
        self.old_profile()
        self.login()
        self.check_defaults()
        self.panel.write_text(self.panel.read_text().replace('value="58"', 'value="62"'))
        choice = self.panel.read_bytes()
        self.login()
        self.assertEqual(self.panel.read_bytes(), choice)

    def test_user_preferences_survive(self):
        self.old_profile()
        self.css.write_text("/* chosen theme */")
        self.settings.write_text("[Settings]\ngtk-enable-animations=1\n")
        self.panel.write_text(self.panel.read_text().replace('value="62"', 'value="72"')
                              .replace('value="48"', 'value="60"')
                              .replace("%a   %b %d     %H:%M", "%H:%M"))
        self.wm.write_text(self.wm.read_text().replace("use_compositing", "box_resize"))
        before = {p: p.read_bytes() for p in [self.css, self.settings, self.panel, self.wm]}
        self.login()
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_unrecognized_xml_preserved(self):
        self.old_profile()
        self.wm.write_text('<channel><property name="general" type="empty"></property></channel>')
        original = self.wm.read_bytes()
        self.login()
        self.assertEqual(self.wm.read_bytes(), original)

    def test_symlinked_styles_left_alone(self):
        self.old_profile()
        target = self.home / "shared.css"
        self.css.rename(target)
        self.css.symlink_to(target)
        self.login()
        self.assertEqual(target.read_bytes(), OLD_CSS)
        self.assertFalse(self.settings.exists())
