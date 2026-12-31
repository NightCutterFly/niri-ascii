#!/usr/bin/env python3
"""
Regression tests for Prompt 1: fixed root helper replacing temp shell scripts
in config/theme-hub/system_pages.py (TOCTOU prevention).
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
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


def _load_system_pages():
    """Imports system_pages with lightweight GTK/Adw stubs for headless CI."""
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

    spec = importlib.util.spec_from_file_location("system_pages_test", THEME_HUB_DIR / "system_pages.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


system_pages = _load_system_pages()


class PrivilegedHelperStaticTests(unittest.TestCase):
    def test_no_temp_script_helpers_in_theme_hub(self):
        forbidden = (
            re.compile(r"\brun_privileged_script\b"),
            re.compile(r"\b_pkexec_sh\b"),
            re.compile(r"\b_pkexec_script\b"),
            re.compile(r"th-priv-"),
            re.compile(r"pkexec[^\n]*/bin/bash"),
            re.compile(r"sudo[^\n]*/bin/bash"),
        )
        hits: list[str] = []
        for py in sorted(THEME_HUB_DIR.glob("*.py")):
            txt = py.read_text(encoding="utf-8")
            for pat in forbidden:
                for m in pat.finditer(txt):
                    line_no = txt.count("\n", 0, m.start()) + 1
                    hits.append(f"{py.name}:{line_no}: {m.group(0)}")
        self.assertEqual(hits, [], f"Found forbidden temp-script privilege patterns:\n" + "\n".join(hits))


class SystemPagesHelperValidationTests(unittest.TestCase):
    def test_validate_missing(self):
        with tempfile.TemporaryDirectory() as td:
            ok, msg = system_pages._validate_privileged_helper(Path(td) / "missing")
        self.assertFalse(ok)
        self.assertIn("не установлен", msg)

    def test_validate_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            real_f = Path(td) / "real"
            real_f.write_text("#!/bin/sh\n", encoding="utf-8")
            link = Path(td) / "link"
            link.symlink_to(real_f)
            ok, msg = system_pages._validate_privileged_helper(link)
        self.assertFalse(ok)
        self.assertIn("симлинк", msg)

    def test_validate_non_root_rejected(self):
        fake_st = os.stat_result((stat.S_IFREG | 0o755, 0, 0, 1, 1000, 1000, 10, 0, 0, 0))
        with mock.patch("os.lstat", return_value=fake_st):
            ok, msg = system_pages._validate_privileged_helper(Path("/usr/local/libexec/niri-ascii/niri-ascii-helper"))
        self.assertFalse(ok)
        self.assertIn("root", msg)

    def test_validate_writable_rejected(self):
        fake_st = os.stat_result((stat.S_IFREG | 0o775, 0, 0, 1, 0, 0, 10, 0, 0, 0))
        with mock.patch("os.lstat", return_value=fake_st):
            ok, msg = system_pages._validate_privileged_helper(Path("/usr/local/libexec/niri-ascii/niri-ascii-helper"))
        self.assertFalse(ok)
        self.assertIn("запись", msg)

    def test_validate_root_0755_accepted(self):
        fake_st = os.stat_result((stat.S_IFREG | 0o755, 0, 0, 1, 0, 0, 10, 0, 0, 0))
        with mock.patch("os.lstat", return_value=fake_st):
            ok, msg = system_pages._validate_privileged_helper(Path("/usr/local/libexec/niri-ascii/niri-ascii-helper"))
        self.assertTrue(ok, msg)

    def test_run_privileged_helper_uses_pkexec_directly_no_bash(self):
        hp = Path("/usr/local/libexec/niri-ascii/niri-ascii-helper")
        with (
            mock.patch.object(system_pages, "_validate_privileged_helper", return_value=(True, "")),
            mock.patch.object(system_pages, "ensure_polkit_agent", return_value=True),
            mock.patch("shutil.which", return_value="/usr/bin/pkexec"),
            mock.patch.object(system_pages, "run_cmd", return_value=(0, "ok", "")) as m_run,
        ):
            ok, out = system_pages.run_privileged_helper(["service", "restart", "xray.service"], helper_path=hp)
        self.assertTrue(ok)
        self.assertEqual(out, "ok")
        m_run.assert_called_once()
        argv = m_run.call_args[0][0]
        self.assertEqual(argv, ["pkexec", str(hp), "service", "restart", "xray.service"])
        self.assertNotIn("/bin/bash", argv)

    def test_sudo_fallback_runs_only_helper_not_temp_script(self):
        hp = Path("/usr/local/libexec/niri-ascii/niri-ascii-helper")
        captured: list[list[str]] = []

        def fake_run(cmd, timeout=60.0):
            captured.append(cmd)
            return (0, "", "")

        with (
            mock.patch.object(system_pages, "_validate_privileged_helper", return_value=(True, "")),
            mock.patch("shutil.which", return_value=None),
            mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}),
            mock.patch.object(system_pages, "build_terminal_cmd", side_effect=lambda _t, s: ["term", s]),
            mock.patch.object(system_pages, "run_cmd", side_effect=fake_run),
        ):
            ok, _ = system_pages.run_privileged_helper(["battery-limit", "BAT1", "80"], helper_path=hp)
        self.assertTrue(ok)
        self.assertEqual(len(captured), 1)
        wrap_cmd = captured[0][1]
        self.assertIn(f"sudo {hp} battery-limit BAT1 80;", wrap_cmd)
        self.assertNotIn("/bin/bash", wrap_cmd)
        self.assertNotIn("th-priv-", wrap_cmd)


class HelperCliValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env.update({
            "NIRI_HELPER_TEST_MODE": "1",
            "NIRI_HELPER_SYSROOT": str(self.root),
        })

    def tearDown(self):
        self.tmp.cleanup()

    def _run_helper(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(HELPER_PATH), *args],
            capture_output=True,
            text=True,
            env=env if env is not None else self.env,
            timeout=10.0,
        )

    def test_refuses_non_root_without_test_mode(self):
        if os.geteuid() == 0:
            self.skipTest("running as root")
        clean_env = os.environ.copy()
        clean_env.pop("NIRI_HELPER_TEST_MODE", None)
        clean_env.pop("NIRI_HELPER_SYSROOT", None)
        r = self._run_helper("pci-rescan", env=clean_env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("root", r.stderr)

    def test_battery_limit_valid_and_invalid(self):
        bat = self.root / "sys/class/power_supply/BAT1"
        bat.mkdir(parents=True)
        thr = bat / "charge_control_end_threshold"
        thr.write_text("100\n", encoding="utf-8")

        self.assertEqual(self._run_helper("battery-limit", "BAT1", "80").returncode, 0)
        self.assertEqual(thr.read_text(encoding="utf-8"), "80\n")

        self.assertNotEqual(self._run_helper("battery-limit", "../escape", "80").returncode, 0)
        self.assertNotEqual(self._run_helper("battery-limit", "BAT1", "10").returncode, 0)
        self.assertNotEqual(self._run_helper("battery-limit", "BAT1", "150").returncode, 0)

    def test_usb_authorize_valid_and_invalid(self):
        dev = self.root / "sys/bus/usb/devices/1-2.3"
        dev.mkdir(parents=True)
        auth = dev / "authorized"
        auth.write_text("1\n", encoding="utf-8")

        self.assertEqual(self._run_helper("usb-authorize", "1-2.3", "0").returncode, 0)
        self.assertEqual(auth.read_text(encoding="utf-8"), "0\n")

        self.assertNotEqual(self._run_helper("usb-authorize", "1-2; id", "0").returncode, 0)
        self.assertNotEqual(self._run_helper("usb-authorize", "../../etc/passwd", "1").returncode, 0)
        self.assertNotEqual(self._run_helper("usb-authorize", "1-2.3", "2").returncode, 0)

    def test_service_whitelist(self):
        self.assertNotEqual(self._run_helper("service", "restart", "sshd.service").returncode, 0)
        self.assertNotEqual(self._run_helper("service", "restart", "xray.service; id").returncode, 0)
        self.assertNotEqual(self._run_helper("service", "reload", "xray.service").returncode, 0)

    def test_pkg_remove_rejects_flags_and_injection(self):
        self.assertNotEqual(self._run_helper("pkg-remove", "--config=/tmp/x").returncode, 0)
        self.assertNotEqual(self._run_helper("pkg-remove", "pkg; rm -rf /").returncode, 0)

    def test_firewall_apply_valid_and_invalid(self):
        r = self._run_helper("firewall-apply", "--preset", "ssh", "--custom-ports", "8080/tcp, 9000-9010/udp")
        self.assertEqual(r.returncode, 0, r.stderr)
        conf = (self.root / "etc/nftables.d/niri-ascii-fw.nft").read_text(encoding="utf-8")
        conf_body = "\n".join(ln for ln in conf.splitlines() if not ln.lstrip().startswith("#"))
        self.assertIn("table inet niri_ascii_fw", conf_body)
        self.assertNotIn("flush ruleset", conf_body)
        self.assertIn("tcp dport 22 accept", conf)
        self.assertIn("tcp dport 8080 accept", conf)
        self.assertIn("udp dport 9000-9010 accept", conf)

        self.assertNotEqual(self._run_helper("firewall-apply", "--preset", "evil").returncode, 0)
        self.assertNotEqual(self._run_helper("firewall-apply", "--custom-ports", "80; drop table inet filter").returncode, 0)
        self.assertNotEqual(self._run_helper("firewall-apply", "--custom-ports", "70000/tcp").returncode, 0)
        self.assertNotEqual(self._run_helper("firewall-apply", "--custom-ports", "0/tcp").returncode, 0)
        self.assertNotEqual(self._run_helper("firewall-apply", "--custom-ports", "100-50/tcp").returncode, 0)

    def test_gpu_policy_valid_and_invalid(self):
        r = self._run_helper("gpu-policy", "force-off", "80", "none")
        self.assertEqual(r.returncode, 0, r.stderr)
        conf = (self.root / "etc/gpu-power-policy.conf").read_text(encoding="utf-8")
        self.assertEqual(conf, "MODE=force-off\nTDP_WATTS=80\n")

        self.assertNotEqual(self._run_helper("gpu-policy", "invalid", "80", "none").returncode, 0)
        self.assertNotEqual(self._run_helper("gpu-policy", "auto", "-5", "none").returncode, 0)
        self.assertNotEqual(self._run_helper("gpu-policy", "auto", "999", "none").returncode, 0)
        self.assertNotEqual(self._run_helper("gpu-policy", "auto", "0", "rm-rf").returncode, 0)

    def test_gamepad_led_sony_only(self):
        libexec = self.root / "usr/local/libexec/niri-ascii"
        libexec.mkdir(parents=True, mode=0o755)
        rule_dst = libexec / "71-sony-controller-leds.rules"
        rule_dst.write_bytes((THEME_HUB_DIR / "71-sony-controller-leds.rules").read_bytes())
        rule_dst.chmod(0o644)

        sony = self.root / "sys/class/leds/0005:054C:09CC.0001:rgb:indicator"
        sony.mkdir(parents=True)
        (sony / "multi_intensity").write_text("0 0 0\n", encoding="utf-8")
        (sony / "brightness").write_text("0\n", encoding="utf-8")

        kbd = self.root / "sys/class/leds/asus::kbd_backlight"
        kbd.mkdir(parents=True)
        (kbd / "multi_intensity").write_text("0 0 0\n", encoding="utf-8")
        (kbd / "brightness").write_text("0\n", encoding="utf-8")

        r = self._run_helper("gamepad-led", "10", "20", "30", "multi", sony.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((sony / "multi_intensity").read_text(encoding="utf-8"), "10 20 30\n")
        self.assertEqual((sony / "brightness").read_text(encoding="utf-8"), "255\n")
        self.assertEqual(stat.S_IMODE((sony / "multi_intensity").lstat().st_mode), 0o660)
        self.assertTrue((self.root / "etc/udev/rules.d/71-sony-controller-leds.rules").is_file())

        self.assertNotEqual(self._run_helper("gamepad-led", "10", "20", "30", "multi", kbd.name).returncode, 0)
        self.assertNotEqual(self._run_helper("gamepad-led", "10", "20", "30", "multi", "../escape").returncode, 0)
        self.assertNotEqual(self._run_helper("gamepad-led", "300", "0", "0", "multi", sony.name).returncode, 0)

    def test_vpn_validation(self):
        self.assertNotEqual(self._run_helper("vpn-apply-uri", "http://example.com").returncode, 0)
        self.assertNotEqual(self._run_helper("vpn-apply-uri", "vless://abc\ndef").returncode, 0)
        self.assertNotEqual(
            self._run_helper(
                "vpn-save-settings",
                "--sync-mode", "bogus",
                "--auto-failover", "0",
                "--keep-fragment", "0",
                "--timer", "disable",
            ).returncode,
            0,
        )

    def test_lenovo_conservation_validation_and_write(self):
        cons_dir = self.root / "sys/bus/platform/drivers/ideapad_acpi/VPC2004:00"
        cons_dir.mkdir(parents=True)
        cons = cons_dir / "conservation_mode"
        cons.write_text("0\n", encoding="utf-8")

        r1 = self._run_helper("lenovo-conservation", "1")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(cons.read_text(encoding="utf-8"), "1\n")

        r0 = self._run_helper("lenovo-conservation", "0")
        self.assertEqual(r0.returncode, 0, r0.stderr)
        self.assertEqual(cons.read_text(encoding="utf-8"), "0\n")

        self.assertNotEqual(self._run_helper("lenovo-conservation", "2").returncode, 0)
        self.assertNotEqual(self._run_helper("lenovo-conservation", "../x").returncode, 0)

    def test_root_ignores_test_mode_source_guard(self):
        src = HELPER_PATH.read_text(encoding="utf-8")
        self.assertIn("_TEST_MODE = (not _IS_ROOT)", src)


if __name__ == "__main__":
    unittest.main()
