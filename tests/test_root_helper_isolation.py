#!/usr/bin/env python3
"""
Regression tests for Prompt 2: root must NEVER execute scripts or copy sources
from user-writable ~/.config directories.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
THEME_HUB_DIR = REPO_ROOT / "config" / "theme-hub"
HELPER_PATH = THEME_HUB_DIR / "niri-ascii-helper.py"
INSTALL_HELPERS_SH = REPO_ROOT / "install-system-helpers.sh"


def _ensure_gi_stubs() -> None:
    if str(THEME_HUB_DIR) not in sys.path:
        sys.path.insert(0, str(THEME_HUB_DIR))
    _need_stub = False
    try:
        import gi  # noqa: F401
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: F401
    except (ImportError, ValueError, AttributeError):
        _need_stub = True
    if _need_stub:
        gi_mod = types.ModuleType("gi")
        gi_mod.require_version = lambda *_a, **_kw: None
        repo_mod = types.ModuleType("gi.repository")

        class _StubObj:
            def __init__(self, *args, **kwargs):
                pass

        class _StubNS:
            PreferencesPage = object
            Window = object
            Dialog = object

            def __getattr__(self, name: str):
                if name.startswith("KEY_"):
                    return 0
                return _StubObj

        for nm in ("Adw", "Gdk", "Gio", "GLib", "GObject", "Gtk", "Pango"):
            setattr(repo_mod, nm, _StubNS())
        gi_mod.repository = repo_mod
        sys.modules["gi"] = gi_mod
        sys.modules["gi.repository"] = repo_mod


def _load_mod(mod_name: str, file_path: Path):
    _ensure_gi_stubs()
    spec = importlib.util.spec_from_file_location(mod_name, file_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


helper_mod = _load_mod("niri_ascii_helper_iso", HELPER_PATH)
daemon_mod = _load_mod("gpu_switch_daemon_iso", THEME_HUB_DIR / "gpu-switch-daemon.py")
vpn_page = _load_mod("vpn_page_iso", THEME_HUB_DIR / "vpn_page.py")
gpu_page = _load_mod("gpu_page_iso", THEME_HUB_DIR / "gpu_page.py")


class HelperIsolationTests(unittest.TestCase):
    def test_no_caller_config_fallback_in_helper_source(self):
        src = HELPER_PATH.read_text(encoding="utf-8")
        self.assertNotIn("_caller_theme_hub_dir", src)
        self.assertNotIn("PKEXEC_UID", src)
        self.assertNotIn("SUDO_UID", src)
        self.assertNotIn(".config\" / \"theme-hub", src)
        self.assertTrue(str(helper_mod.XRAY_UPDATER_SYS).endswith("/xray-sub-update.py"))

    def test_helper_refuses_scripts_only_in_user_dir(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Place decoy scripts only in caller-theme-hub, NOT in usr/local/libexec/niri-ascii
            decoy = root / "caller-theme-hub"
            decoy.mkdir(parents=True)
            for nm in ("install-gpu-policy.sh", "fix-dualshock.sh", "install-vpn-helper.sh", "xray-sub-update.py"):
                f = decoy / nm
                f.write_text("#!/bin/sh\necho PWNED\nexit 0\n", encoding="utf-8")
                f.chmod(0o755)

            env = os.environ.copy()
            env.update({
                "NIRI_HELPER_TEST_MODE": "1",
                "NIRI_HELPER_SYSROOT": str(root),
            })
            for cmd in ("gpu-install-backend", "gamepad-fix-ds4", "vpn-install-helper", "vpn-rollback"):
                r = subprocess.run(
                    [sys.executable, str(HELPER_PATH), cmd],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=10.0,
                )
                self.assertNotEqual(r.returncode, 0, f"{cmd} unexpectedly succeeded from user dir!")
                self.assertNotIn("PWNED", r.stdout)

    def test_is_trusted_root_file_checks(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "libexec"
            d.mkdir(mode=0o755)
            f = d / "helper.sh"
            f.write_text("#!/bin/sh\n", encoding="utf-8")
            f.chmod(0o755)

            # Symlink rejected
            link = d / "link.sh"
            link.symlink_to(f)
            self.assertFalse(helper_mod._is_trusted_root_file(link))

            # Group-writable file rejected
            f.chmod(0o775)
            self.assertFalse(helper_mod._is_trusted_root_file(f))

            # World-writable file rejected
            f.chmod(0o777)
            self.assertFalse(helper_mod._is_trusted_root_file(f))

            # Writable parent directory rejected
            f.chmod(0o755)
            d.chmod(0o775)
            self.assertFalse(helper_mod._is_trusted_root_file(f))

            # Clean 0755 file in 0755 dir owned by root accepted
            d.chmod(0o755)
            st_dir = os.stat_result((stat.S_IFDIR | 0o755, 0, 0, 2, 0, 0, 0, 0, 0, 0))
            st_file = os.stat_result((stat.S_IFREG | 0o755, 0, 0, 1, 0, 0, 10, 0, 0, 0))
            with mock.patch.object(helper_mod, "_IS_ROOT", True), mock.patch("os.lstat", side_effect=[st_dir, st_file]):
                self.assertTrue(helper_mod._is_trusted_root_file(f))


class CallerPathIsolationTests(unittest.TestCase):
    def test_gpu_switch_daemon_uses_libexec_and_validates(self):
        self.assertEqual(daemon_mod.GPU_POLICY_HELPER, Path("/usr/local/libexec/niri-ascii/gpu-policy-helper.sh"))
        with (
            mock.patch.object(daemon_mod, "_is_trusted_policy_helper", return_value=False),
            mock.patch("shutil.which", return_value="/usr/bin/pkexec"),
            mock.patch("subprocess.run") as m_run,
        ):
            self.assertFalse(daemon_mod._apply_dgpu_action("force-off", "sleep"))
            m_run.assert_not_called()

    def test_vpn_page_prefers_system_updater_over_local(self):
        self.assertEqual(vpn_page.SYS_UPDATER, Path("/usr/local/bin/xray-sub-update.py"))
        self.assertEqual(vpn_page.LIBEXEC_UPDATER, Path("/usr/local/libexec/niri-ascii/xray-sub-update.py"))
        self.assertEqual(vpn_page.FIX_SCRIPT, Path("/usr/local/libexec/niri-ascii/install-vpn-helper.sh"))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            local = root / "local.py"
            libexec = root / "libexec.py"
            sysbin = root / "sys.py"
            local.write_text("# local\n", encoding="utf-8")
            libexec.write_text("# libexec\n", encoding="utf-8")
            sysbin.write_text("# sys\n", encoding="utf-8")

            with (
                mock.patch.object(vpn_page, "LOCAL_UPDATER", local),
                mock.patch.object(vpn_page, "LIBEXEC_UPDATER", libexec),
                mock.patch.object(vpn_page, "SYS_UPDATER", sysbin),
            ):
                self.assertEqual(vpn_page._updater_bin(), str(sysbin))

            with (
                mock.patch.object(vpn_page, "LOCAL_UPDATER", local),
                mock.patch.object(vpn_page, "LIBEXEC_UPDATER", libexec),
                mock.patch.object(vpn_page, "SYS_UPDATER", root / "missing.py"),
            ):
                self.assertEqual(vpn_page._updater_bin(), str(libexec))

    def test_gpu_page_and_gamepad_page_use_libexec(self):
        self.assertEqual(gpu_page.INSTALL_BACKEND_SCRIPT, Path("/usr/local/libexec/niri-ascii/install-gpu-policy.sh"))
        gp_src = (THEME_HUB_DIR / "gamepad_page.py").read_text(encoding="utf-8")
        self.assertIn('ds4_fix_script = Path("/usr/local/libexec/niri-ascii/fix-dualshock.sh")', gp_src)
        self.assertNotIn('CFG / "theme-hub" / "fix-dualshock.sh"', gp_src)


class SystemHelpersInstallerTests(unittest.TestCase):
    def test_install_system_helpers_requires_root_without_test_flag(self):
        if os.geteuid() == 0:
            self.skipTest("running as root")
        r = subprocess.run([str(INSTALL_HELPERS_SH)], capture_output=True, text=True, timeout=10.0)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("root", r.stderr)

    def test_install_system_helpers_and_check_mode(self):
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "libexec"
            xray_dst = Path(td) / "xray-sub-update.py"
            xray_dst.write_text("# old\n", encoding="utf-8")
            env = os.environ.copy()
            env.update({
                "NIRI_HELPERS_SKIP_ROOT_CHECK": "1",
                "NIRI_HELPERS_DST_DIR": str(dst),
                "NIRI_HELPERS_XRAY_BIN": str(xray_dst),
            })

            r1 = subprocess.run([str(INSTALL_HELPERS_SH)], capture_output=True, text=True, env=env, timeout=10.0)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            expected = (
                "niri-ascii-helper",
                "gpu-policy-helper.sh",
                "install-gpu-policy.sh",
                "gpu-power-state.sh",
                "gpu_handles.py",
                "install-vpn-helper.sh",
                "xray-sub-update.py",
                "fix-dualshock.sh",
            )
            for fn in expected:
                p = dst / fn
                self.assertTrue(p.is_file(), f"missing {fn}")
                self.assertEqual(stat.S_IMODE(p.lstat().st_mode), 0o755)
            self.assertEqual(xray_dst.read_bytes(), (THEME_HUB_DIR / "xray-sub-update.py").read_bytes())

            r_chk_ok = subprocess.run([str(INSTALL_HELPERS_SH), "--check"], env=env, timeout=10.0)
            self.assertEqual(r_chk_ok.returncode, 0)

            (dst / "fix-dualshock.sh").write_text("# tampered\n", encoding="utf-8")
            r_chk_bad = subprocess.run([str(INSTALL_HELPERS_SH), "--check"], env=env, timeout=10.0)
            self.assertNotEqual(r_chk_bad.returncode, 0)

    def test_root_installers_check_source_ownership_and_ignore_env_as_root(self):
        for fn in ("install-gpu-policy.sh", "install-vpn-helper.sh"):
            src = (THEME_HUB_DIR / fn).read_text(encoding="utf-8")
            self.assertIn("os.lstat", src)
            self.assertIn("st.st_uid != 0", src)
            self.assertIn("0o022", src)
        gph = (THEME_HUB_DIR / "gpu-policy-helper.sh").read_text(encoding="utf-8")
        self.assertIn("if [[ $EUID -eq 0 ]]; then", gph)


if __name__ == "__main__":
    unittest.main()
