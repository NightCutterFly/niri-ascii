#!/usr/bin/env python3
"""Regression tests for Prompt 7: no world-writable 666 gamepad LED permissions; single udev rule."""

from __future__ import annotations

from pathlib import Path
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
TH = REPO_ROOT / "config" / "theme-hub"
RULE_FILE = TH / "71-sony-controller-leds.rules"


class GamepadLedUdevTests(unittest.TestCase):
    def test_single_udev_rule_uses_uaccess_and_0660(self):
        self.assertTrue(RULE_FILE.is_file())
        txt = RULE_FILE.read_text(encoding="utf-8")
        self.assertIn('TAG+="uaccess"', txt)
        self.assertIn("chgrp input", txt)
        self.assertIn("chmod 0660", txt)
        self.assertNotIn("chmod 666", txt)

    def test_no_666_or_duplicate_rule_in_scripts(self):
        for fn in ("fix-dualshock.sh", "gamepad_page.py", "niri-ascii-helper.py"):
            txt = (TH / fn).read_text(encoding="utf-8")
            self.assertNotIn("chmod 666", txt, f"{fn} still uses chmod 666")
            self.assertNotIn("0o666", txt, f"{fn} still uses 0o666")
            self.assertNotIn('ACTION=="add|change", SUBSYSTEM=="leds"', txt, f"{fn} duplicates udev rule")


if __name__ == "__main__":
    unittest.main()
