#!/usr/bin/env python3
"""Regression tests for Prompt 3: dedicated /etc/pam.d/ascii-lock PAM service."""

from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
PAM_FILE = REPO_ROOT / "config" / "ascii-lock" / "ascii-lock.pam"
ASCII_LOCK_C = REPO_ROOT / "config" / "ascii-lock" / "ascii_lock.c"
LOCK_PY = REPO_ROOT / "config" / "ascii-lock" / "lock.py"
LOCK_SH = REPO_ROOT / "config" / "ascii-lock" / "lock.sh"
INSTALL_HELPERS_SH = REPO_ROOT / "install-system-helpers.sh"


class AsciiLockPamTests(unittest.TestCase):
    def test_pam_service_file_contents(self):
        self.assertTrue(PAM_FILE.is_file())
        txt = PAM_FILE.read_text(encoding="utf-8")
        self.assertIn("auth", txt)
        self.assertIn("account", txt)
        self.assertIn("system-auth", txt)

    def test_c_implementation_uses_only_ascii_lock_and_acct_mgmt(self):
        src = ASCII_LOCK_C.read_text(encoding="utf-8")
        self.assertIn('static const char *const svc = "ascii-lock";', src)
        self.assertIn('"pam_acct_mgmt"', src)
        self.assertNotIn('"system-auth", "login", "hyprlock", "su"', src)
        self.assertIn('!pam_service_exists("ascii-lock")', src)

    def test_legacy_lock_py_removed_and_not_referenced(self):
        self.assertFalse(LOCK_PY.exists(), "Legacy Python lockscreen config/ascii-lock/lock.py must be removed")
        app_src = (REPO_ROOT / "config" / "theme-hub" / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("lock.py", app_src)

    def test_lock_sh_falls_back_to_hyprlock_when_pam_missing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            bin_dir = root / "bin"
            al_dir = home / ".config" / "ascii-lock"
            al_dir.mkdir(parents=True)
            bin_dir.mkdir(parents=True)
            marker = root / "hyprlock_called"

            fake_al = al_dir / "ascii-lock"
            fake_al.write_text("#!/bin/sh\nexit 4\n", encoding="utf-8")
            fake_al.chmod(0o755)

            fake_hl = bin_dir / "hyprlock"
            fake_hl.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 0\n", encoding="utf-8")
            fake_hl.chmod(0o755)

            env = os.environ.copy()
            env.update({
                "HOME": str(home),
                "XDG_RUNTIME_DIR": str(root / "run"),
                "PATH": f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}",
            })
            (root / "run").mkdir()
            r = subprocess.run(["bash", str(LOCK_SH)], env=env, capture_output=True, text=True, timeout=10.0)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(marker.is_file(), "lock.sh did not fall back to hyprlock when ascii-lock returned 4")

    def test_install_system_helpers_installs_pam_file(self):
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "libexec"
            pam_dst = Path(td) / "pam.d" / "ascii-lock"
            env = os.environ.copy()
            env.update({
                "NIRI_HELPERS_SKIP_ROOT_CHECK": "1",
                "NIRI_HELPERS_DST_DIR": str(dst),
                "NIRI_HELPERS_PAM_FILE": str(pam_dst),
            })
            r = subprocess.run([str(INSTALL_HELPERS_SH)], env=env, capture_output=True, text=True, timeout=10.0)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(pam_dst.is_file())
            self.assertEqual(stat.S_IMODE(pam_dst.lstat().st_mode), 0o644)
            self.assertEqual(pam_dst.read_bytes(), PAM_FILE.read_bytes())


if __name__ == "__main__":
    unittest.main()
