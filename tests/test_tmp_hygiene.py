#!/usr/bin/env python3
"""Regression tests for Prompt 8: no predictable /tmp paths in Eww or screenshot-edit.sh."""

from __future__ import annotations

from pathlib import Path
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
EWW_YUCK = REPO_ROOT / "config" / "eww" / "eww.yuck"
SHOT_SH = REPO_ROOT / "config" / "niri" / "screenshot-edit.sh"


class TmpHygieneTests(unittest.TestCase):
    def test_eww_yuck_has_no_tmp_logs(self):
        txt = EWW_YUCK.read_text(encoding="utf-8")
        self.assertNotIn("/tmp/", txt)
        self.assertIn("XDG_RUNTIME_DIR", txt)

    def test_screenshot_edit_uses_private_mktemp_in_runtime_dir(self):
        txt = SHOT_SH.read_text(encoding="utf-8")
        self.assertNotIn("/tmp/", txt)
        self.assertIn("XDG_RUNTIME_DIR", txt)
        self.assertIn("mktemp", txt)
        self.assertIn("umask 077", txt)
        self.assertIn("chmod 0600", txt)
        self.assertIn("trap 'rm -f \"$TMP_IMG\"' EXIT INT TERM", txt)


if __name__ == "__main__":
    unittest.main()
