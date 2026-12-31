#!/usr/bin/env python3
"""Regression tests for Prompt 6: isolated inet niri_ascii_fw nftables table."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
THEME_HUB_DIR = REPO_ROOT / "config" / "theme-hub"
HELPER_PATH = THEME_HUB_DIR / "niri-ascii-helper.py"


def _load_mod(name: str, path: Path):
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

            def __getattr__(self, nm: str):
                return 0 if nm.startswith("KEY_") else _StubObj

        for nm in ("Adw", "Gdk", "Gio", "GLib", "GObject", "Gtk", "Pango"):
            setattr(repo_mod, nm, _StubNS())
        gi_mod.repository = repo_mod
        sys.modules["gi"] = gi_mod
        sys.modules["gi.repository"] = repo_mod
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


helper_mod = _load_mod("helper_fw_test", HELPER_PATH)
extra_mod = _load_mod("extra_fw_test", THEME_HUB_DIR / "extra_pages.py")


class FirewallNftablesTests(unittest.TestCase):
    def test_no_flush_ruleset_or_forward_drop(self):
        helper_src = HELPER_PATH.read_text(encoding="utf-8")
        self.assertNotIn('"flush", "ruleset"', helper_src)
        self.assertNotIn('"flush ruleset"', helper_src)

        def _non_comment(txt: str) -> str:
            return "\n".join(ln for ln in txt.splitlines() if not ln.lstrip().startswith("#"))

        conf_h, err = helper_mod._build_validated_nftables(["ssh"], "8080/tcp, 9000-9005/udp")
        self.assertIsNone(err)
        assert conf_h is not None
        body_h = _non_comment(conf_h)
        self.assertIn("table inet niri_ascii_fw", body_h)
        self.assertIn("delete table inet niri_ascii_fw", body_h)
        self.assertIn("udp dport 546 accept", body_h)
        self.assertNotIn("flush ruleset", body_h)
        self.assertNotIn("chain forward", body_h)

        conf_e = extra_mod._build_nftables_conf({"presets": ["ssh"], "custom_ports": "8080/tcp 70000/tcp 100-50/udp 0/tcp 443"})
        body_e = _non_comment(conf_e)
        self.assertIn("table inet niri_ascii_fw", body_e)
        self.assertIn("udp dport 546 accept", body_e)
        self.assertIn("tcp dport 8080 accept", body_e)
        self.assertIn("tcp dport 443 accept", body_e)
        self.assertNotIn("70000", body_e)
        self.assertNotIn("100-50", body_e)
        self.assertNotIn("dport 0", body_e)
        self.assertNotIn("flush ruleset", body_e)
        self.assertNotIn("chain forward", body_e)

    def test_apply_and_disable_preserve_existing_rules(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            nft_conf = root / "etc" / "nftables.conf"
            nft_conf.parent.mkdir(parents=True)
            docker_rules = "table ip docker { }\n"
            nft_conf.write_text(docker_rules, encoding="utf-8")

            env = os.environ.copy()
            env.update({"NIRI_HELPER_TEST_MODE": "1", "NIRI_HELPER_SYSROOT": str(root)})

            r_on = subprocess.run(
                [sys.executable, str(HELPER_PATH), "firewall-apply", "--preset", "ssh"],
                env=env, capture_output=True, text=True, timeout=10.0,
            )
            self.assertEqual(r_on.returncode, 0, r_on.stderr)
            self.assertTrue((root / "etc/nftables.d/niri-ascii-fw.nft").is_file())
            txt_on = nft_conf.read_text(encoding="utf-8")
            self.assertIn("table ip docker", txt_on)
            self.assertIn('include "/etc/nftables.d/niri-ascii-fw.nft"', txt_on)

            r_off = subprocess.run(
                [sys.executable, str(HELPER_PATH), "firewall-disable"],
                env=env, capture_output=True, text=True, timeout=10.0,
            )
            self.assertEqual(r_off.returncode, 0, r_off.stderr)
            self.assertFalse((root / "etc/nftables.d/niri-ascii-fw.nft").exists())
            txt_off = nft_conf.read_text(encoding="utf-8")
            self.assertIn("table ip docker", txt_off)
            self.assertNotIn("niri-ascii-fw.nft", txt_off)


if __name__ == "__main__":
    unittest.main()
