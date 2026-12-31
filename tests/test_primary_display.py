#!/usr/bin/env python3
"""Regression tests for Primary Display selection (Niri, Eww, SwayNC, hotplug fallback)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
THEME_HUB_DIR = REPO_ROOT / "config" / "theme-hub"
BAR_FIT_PATH = REPO_ROOT / "config" / "eww" / "scripts" / "bar-fit.py"


def _load_bar_fit():
    spec = importlib.util.spec_from_file_location("bar_fit_mod", BAR_FIT_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bar_fit_mod"] = mod
    spec.loader.exec_module(mod)
    return mod


def _stub_gtk_modules():
    """Minimal GTK/Adw stubs so extra_pages/system_pages can be imported in headless CI."""
    _need_stub = False
    try:
        import gi  # noqa: F401
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: F401
    except (ImportError, ValueError, AttributeError):
        _need_stub = True

    if not _need_stub:
        return

    class _StubObj:
        def __init__(self, *args, **kwargs):
            pass

    class _StubNS:
        PreferencesPage = object
        Window = object
        Dialog = object

        def __getattr__(self, name: str):
            return 0 if name.startswith("KEY_") else _StubObj

    gi_mod = types.ModuleType("gi")
    gi_mod.require_version = lambda *_a, **_kw: None
    repo_mod = types.ModuleType("gi.repository")
    for _nm in ("Adw", "Gdk", "Gio", "GLib", "GObject", "Gtk", "Pango"):
        setattr(repo_mod, _nm, _StubNS())
    gi_mod.repository = repo_mod
    sys.modules["gi"] = gi_mod
    sys.modules["gi.repository"] = repo_mod


class PrimaryDisplayBarFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bf = _load_bar_fit()

    def test_resolve_effective_monitor_prefers_connected_primary(self):
        outputs = {
            "eDP-1": {"model": "LQ156M1JW26", "logical": {"width": 1920, "height": 1080}},
            "HDMI-A-1": {"model": "SyncMaster", "logical": {"width": 2560, "height": 1440}},
        }
        tok, name = self.bf.resolve_effective_monitor("HDMI-A-1", outputs)
        self.assertEqual(tok, '"SyncMaster"')
        self.assertEqual(name, "HDMI-A-1")

        # Fallback to connector name if model is missing
        outputs_no_model = {
            "HDMI-A-1": {"model": "", "logical": {"width": 2560, "height": 1440}},
        }
        tok_fb, _ = self.bf.resolve_effective_monitor("HDMI-A-1", outputs_no_model)
        self.assertEqual(tok_fb, '"HDMI-A-1"')

    def test_resolve_effective_monitor_falls_back_when_disconnected_or_disabled(self):
        outputs_unplugged = {
            "eDP-1": {"logical": {"width": 1920, "height": 1080}},
        }
        tok, name = self.bf.resolve_effective_monitor("HDMI-A-1", outputs_unplugged)
        self.assertEqual(tok, "0")
        self.assertEqual(name, "eDP-1")

        outputs_disabled = {
            "eDP-1": {"logical": {"width": 1920, "height": 1080}},
            "HDMI-A-1": {"logical": None},
        }
        tok2, name2 = self.bf.resolve_effective_monitor("HDMI-A-1", outputs_disabled)
        self.assertEqual(tok2, "0")
        self.assertEqual(name2, "eDP-1")

        tok3, name3 = self.bf.resolve_effective_monitor("", outputs_unplugged)
        self.assertEqual(tok3, "0")
        self.assertEqual(name3, "eDP-1")

    def test_sync_windows_yuck_monitor_rewrites_and_is_idempotent(self):
        sample = (
            "(defwindow bar\n  :monitor 0\n  :stacking \"fg\")\n"
            "(defwindow osd-popup\n  :monitor 0\n  :stacking \"overlay\")\n"
        )
        outputs = {
            "eDP-1": {"model": "LQ156M1JW26", "logical": {"width": 1920, "height": 1080}},
            "HDMI-A-1": {"model": "SyncMaster", "logical": {"width": 1920, "height": 1200}},
        }
        with tempfile.TemporaryDirectory() as td:
            win_yuck = Path(td) / "windows.yuck"
            win_yuck.write_text(sample, encoding="utf-8")

            changed, eff = self.bf.sync_windows_yuck_monitor(
                primary_output="HDMI-A-1",
                outputs_data=outputs,
                windows_yuck=win_yuck,
                restart_eww=False,
            )
            self.assertTrue(changed)
            self.assertEqual(eff, "HDMI-A-1")
            txt = win_yuck.read_text(encoding="utf-8")
            self.assertEqual(txt.count(':monitor "SyncMaster"'), 2)
            self.assertNotIn(":monitor 0", txt)

            # Second call is a no-op
            changed2, _ = self.bf.sync_windows_yuck_monitor(
                primary_output="HDMI-A-1",
                outputs_data=outputs,
                windows_yuck=win_yuck,
                restart_eww=False,
            )
            self.assertFalse(changed2)

            # Unplugging HDMI-A-1 reverts safely to :monitor 0
            changed3, eff3 = self.bf.sync_windows_yuck_monitor(
                primary_output="HDMI-A-1",
                outputs_data={"eDP-1": {"logical": {"width": 1920, "height": 1080}}},
                windows_yuck=win_yuck,
                restart_eww=False,
            )
            self.assertTrue(changed3)
            self.assertEqual(eff3, "eDP-1")
            self.assertEqual(win_yuck.read_text(encoding="utf-8").count(":monitor 0"), 2)

    def test_get_logical_width_uses_primary_output(self):
        outputs = {
            "eDP-1": {"logical": {"width": 1920, "height": 1080}},
            "HDMI-A-1": {"logical": {"width": 1280, "height": 720}},
        }
        self.assertEqual(self.bf.get_logical_width(outputs, "HDMI-A-1"), 1280)
        self.assertEqual(self.bf.get_logical_width(outputs, "DP-99"), 1920)


class DisplayFailsafeHotplugSignatureTests(unittest.TestCase):
    def test_unchanged_outputs_skip_redundant_sync(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "display_failsafe_mod", THEME_HUB_DIR / "display-failsafe.py"
        )
        assert spec and spec.loader
        df = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(df)

        outputs = {
            "eDP-1": {"model": "PanelA", "logical": {"x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0}},
        }
        with mock.patch.object(df, "get_niri_outputs", return_value=outputs), \
             mock.patch.object(df, "sync_primary_on_hotplug") as sync_mock:
            _rec, _msg, sig1 = df.check_and_recover_with_sig(last_sig=None)
            self.assertEqual(sync_mock.call_count, 1)
            _rec, _msg, sig2 = df.check_and_recover_with_sig(last_sig=sig1)
            self.assertEqual(sync_mock.call_count, 1)
            self.assertEqual(sig1, sig2)

            outputs_changed = {
                "eDP-1": {"model": "PanelA", "logical": {"x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.25}},
            }
            with mock.patch.object(df, "get_niri_outputs", return_value=outputs_changed):
                _rec, _msg, sig3 = df.check_and_recover_with_sig(last_sig=sig2)
            self.assertEqual(sync_mock.call_count, 2)
            self.assertNotEqual(sig2, sig3)


class PrimaryDisplayThemeHubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _stub_gtk_modules()
        if str(THEME_HUB_DIR) not in sys.path:
            sys.path.insert(0, str(THEME_HUB_DIR))
        import system_pages
        import extra_pages
        cls.sp = system_pages
        cls.ep = extra_pages

    def test_write_extended_niri_settings_emits_focus_at_startup(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            niri_settings = root / "settings.kdl"
            niri_cfg = root / "config.kdl"
            niri_cfg.write_text('include "settings.kdl"\n', encoding="utf-8")
            sys_state = root / "system-state.json"

            st = {
                "primary_output": "HDMI-A-1",
                "outputs_v2": {
                    "eDP-1": {"enabled": True, "mode": "1920x1080@240.000", "scale": 1.0, "transform": "normal", "x": 0, "y": 0, "auto_pos": False, "vrr_mode": "off"},
                    "HDMI-A-1": {"enabled": True, "mode": "1920x1200@59.950", "scale": 1.0, "transform": "normal", "x": 1920, "y": 0, "auto_pos": False, "vrr_mode": "off"},
                },
            }
            with mock.patch.object(self.sp, "NIRI_SETTINGS", niri_settings), \
                 mock.patch.object(self.sp, "NIRI_CFG", niri_cfg), \
                 mock.patch.object(self.sp, "SYS_STATE_PATH", sys_state), \
                 mock.patch.object(self.sp, "validate_niri", return_value=(True, "OK")), \
                 mock.patch.object(self.sp, "reload_niri"):
                ok, _ = self.ep.write_extended_niri_settings(st)
                self.assertTrue(ok)
                kdl = niri_settings.read_text(encoding="utf-8")
                self.assertEqual(kdl.count("focus-at-startup"), 1)
                hdmi_block = kdl.split('output "HDMI-A-1" {')[1].split("}")[0]
                edp_block = kdl.split('output "eDP-1" {')[1].split("}")[0]
                self.assertIn("focus-at-startup", hdmi_block)
                self.assertNotIn("focus-at-startup", edp_block)

    def test_write_extended_niri_settings_minimal_block_when_no_outputs_v2(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            niri_settings = root / "settings.kdl"
            niri_cfg = root / "config.kdl"
            niri_cfg.write_text('include "settings.kdl"\n', encoding="utf-8")
            sys_state = root / "system-state.json"

            st = {"primary_output": "HDMI-A-1", "outputs_v2": {}}
            with mock.patch.object(self.sp, "NIRI_SETTINGS", niri_settings), \
                 mock.patch.object(self.sp, "NIRI_CFG", niri_cfg), \
                 mock.patch.object(self.sp, "SYS_STATE_PATH", sys_state), \
                 mock.patch.object(self.sp, "validate_niri", return_value=(True, "OK")), \
                 mock.patch.object(self.sp, "reload_niri"):
                ok, _ = self.ep.write_extended_niri_settings(st)
                self.assertTrue(ok)
                kdl = niri_settings.read_text(encoding="utf-8")
                self.assertIn('output "HDMI-A-1" {\n    focus-at-startup\n}', kdl)

    def test_sync_swaync_primary_output_sets_and_clears(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "config.json"
            cfg.write_text(json.dumps({"positionX": "right"}) + "\n", encoding="utf-8")

            self.assertTrue(self.ep.sync_swaync_primary_output("HDMI-A-1", cfg))
            data = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(data["notification-window-preferred-output"], "HDMI-A-1")
            self.assertEqual(data["control-center-preferred-output"], "HDMI-A-1")

            self.assertTrue(self.ep.sync_swaync_primary_output("", cfg))
            data2 = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertNotIn("notification-window-preferred-output", data2)
            self.assertNotIn("control-center-preferred-output", data2)


if __name__ == "__main__":
    unittest.main()
