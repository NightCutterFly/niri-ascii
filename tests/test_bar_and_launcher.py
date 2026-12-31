#!/usr/bin/env python3
"""Regression tests for grouped workspaces, bar scaling/hover prefs, launcher manager, and Win+P display modes."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import stat
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
EWW_SCRIPTS = REPO_ROOT / "config" / "eww" / "scripts"
THEME_HUB_DIR = REPO_ROOT / "config" / "theme-hub"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _stub_gtk_modules():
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


class GroupedWorkspacesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nw = _load_module("niri_ws_mod", EWW_SCRIPTS / "niri-workspaces.py")

    def test_single_monitor_grouped(self):
        ws = [
            {"id": 1, "idx": 1, "output": "eDP-1", "is_focused": True, "is_active": True, "active_window_id": 42},
            {"id": 2, "idx": 2, "output": "eDP-1", "is_focused": False, "is_active": False, "active_window_id": None},
        ]
        res = self.nw.build_grouped(ws, {"eDP-1": (0, 0, "eDP-1")})
        self.assertEqual(len(res), 1)
        self.assertFalse(res[0]["multi"])
        self.assertEqual(res[0]["num"], 1)
        self.assertEqual(res[0]["active_idx"], 1)
        self.assertTrue(res[0]["focused"])
        self.assertEqual(len(res[0]["workspaces"]), 2)

    def test_multi_monitor_primary_first(self):
        ws = [
            {"id": 1, "idx": 1, "output": "eDP-1", "is_focused": False, "is_active": True, "active_window_id": 10},
            {"id": 2, "idx": 2, "output": "HDMI-A-1", "is_focused": True, "is_active": True, "active_window_id": 20},
            {"id": 3, "idx": 1, "output": "HDMI-A-1", "is_focused": False, "is_active": False, "active_window_id": None},
        ]
        order = {"HDMI-A-1": (0, 1920, "HDMI-A-1"), "eDP-1": (1, 0, "eDP-1")}
        res = self.nw.build_grouped(ws, order)
        self.assertEqual([g["output"] for g in res], ["HDMI-A-1", "eDP-1"])
        self.assertEqual([g["num"] for g in res], [1, 2])
        self.assertTrue(res[0]["multi"])
        self.assertTrue(res[0]["focused"])
        self.assertEqual(res[0]["active_idx"], 2)
        self.assertFalse(res[1]["focused"])
        self.assertEqual(res[1]["active_idx"], 1)


class BarFitScalingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bf = _load_module("bar_fit_scaling_mod", EWW_SCRIPTS / "bar-fit.py")

    def test_compute_fit_tiers_for_display_scaling(self):
        self.assertEqual(self.bf.compute_fit(1920, 13)[0], "full")      # 1.0x
        self.assertEqual(self.bf.compute_fit(1536, 13)[0], "medium")    # 1.25x
        self.assertEqual(self.bf.compute_fit(1366, 13)[0], "compact")   # ~1.4x
        self.assertEqual(self.bf.compute_fit(1280, 13)[0], "tight")     # 1.5x
        self.assertEqual(self.bf.compute_fit(1097, 13)[0], "tight")     # 1.75x

    def test_get_bar_prefs_reads_state_and_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "state.json"
            self.assertEqual(
                self.bf.get_bar_prefs(sp),
                {
                    "bar_show_launcher": "true",
                    "bar_hover_workspaces": "false",
                    "bar_hover_brightness": "false",
                    "bar_hover_volume": "false",
                },
            )
            sp.write_text(json.dumps({
                "bar_show_launcher": False,
                "bar_hover_workspaces": True,
                "bar_hover_volume": True,
            }), encoding="utf-8")
            self.assertEqual(
                self.bf.get_bar_prefs(sp),
                {
                    "bar_show_launcher": "false",
                    "bar_hover_workspaces": "true",
                    "bar_hover_brightness": "false",
                    "bar_hover_volume": "true",
                },
            )


class LauncherPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if str(THEME_HUB_DIR) not in sys.path:
            sys.path.insert(0, str(THEME_HUB_DIR))
        import launcher_page
        cls.lp = launcher_page

    def test_list_rofi_presets_natural_order(self):
        presets = self.lp.list_rofi_presets(REPO_ROOT / "config" / "rofi" / "launchers")
        self.assertIn("type-1", presets)
        self.assertIn("type-7", presets)
        self.assertEqual(presets["type-1"][0], "style-1.rasi")
        self.assertIn("style-10.rasi", presets["type-1"])
        self.assertLess(presets["type-1"].index("style-2.rasi"), presets["type-1"].index("style-10.rasi"))

    def test_import_and_delete_custom_launchers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            custom_dir = root / "custom"
            src_ok = root / "my theme.rasi"
            src_ok.write_text("/* { ignored } */\nwindow { background-color: #111; }\n", encoding="utf-8")
            src_bad = root / "broken.rasi"
            src_bad.write_text("window { background-color: #111;\n", encoding="utf-8")
            src_sh = root / "my-menu.sh"
            src_sh.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")

            ok, _, info = self.lp.import_custom_launcher(src_ok, custom_dir)
            self.assertTrue(ok)
            assert info is not None
            self.assertEqual(info["kind"], "custom-rasi")
            self.assertEqual(stat.S_IMODE(Path(info["path"]).stat().st_mode), 0o644)

            ok_bad, msg_bad, _ = self.lp.import_custom_launcher(src_bad, custom_dir)
            self.assertFalse(ok_bad)
            self.assertIn("скобок", msg_bad)

            ok_sh, _, info_sh = self.lp.import_custom_launcher(src_sh, custom_dir)
            self.assertTrue(ok_sh)
            assert info_sh is not None
            self.assertEqual(info_sh["kind"], "custom-script")
            self.assertEqual(stat.S_IMODE(Path(info_sh["path"]).stat().st_mode), 0o755)

            self.assertFalse(self.lp.delete_custom_launcher("../escape.rasi", custom_dir))
            self.assertTrue(self.lp.delete_custom_launcher(info["name"], custom_dir))
            self.assertFalse(Path(info["path"]).exists())

    def test_save_launcher_config_writes_mode_and_state(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mode_p = root / "launcher-mode.json"
            state_p = root / "state.json"
            state_p.write_text(json.dumps({"theme": "monochrome"}), encoding="utf-8")

            cfg = self.lp.save_launcher_config(
                "rofi-preset",
                preset="type-2/style-5.rasi",
                custom_file="../bad.rasi",
                mode_path=mode_p,
                state_path=state_p,
            )
            self.assertEqual(cfg["mode"], "rofi-preset")
            self.assertEqual(cfg["preset"], "type-2/style-5.rasi")
            self.assertEqual(cfg["custom_file"], "bad.rasi")
            self.assertEqual(json.loads(mode_p.read_text(encoding="utf-8")), cfg)
            st = json.loads(state_p.read_text(encoding="utf-8"))
            self.assertEqual(st["launcher_mode"], "rofi-preset")
            self.assertEqual(st["launcher_rofi_preset"], "type-2/style-5.rasi")


class DisplayProjectionModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _stub_gtk_modules()
        if str(THEME_HUB_DIR) not in sys.path:
            sys.path.insert(0, str(THEME_HUB_DIR))
        import extra_pages
        cls.ep = extra_pages

    def _sample_outputs(self):
        return [
            {"name": "eDP-1", "enabled": True, "current_res": "1920x1080", "scale": 1.0, "transform": "normal", "logical_w": 1920, "x": 0, "y": 0},
            {"name": "HDMI-A-1", "enabled": True, "current_res": "1920x1200", "scale": 1.0, "transform": "normal", "logical_w": 1920, "x": 1920, "y": 0},
        ]

    def test_internal_external_extend_duplicate_plans(self):
        ok, _, plan_int = self.ep.compute_display_mode_plan("internal", self._sample_outputs())
        self.assertTrue(ok)
        self.assertTrue(plan_int[0]["enabled"])
        self.assertFalse(plan_int[1]["enabled"])

        ok, _, plan_ext = self.ep.compute_display_mode_plan("external", self._sample_outputs())
        self.assertTrue(ok)
        self.assertFalse(plan_ext[0]["enabled"])
        self.assertTrue(plan_ext[1]["enabled"])
        self.assertEqual(plan_ext[1]["x"], 0)

        ok, _, plan_exp = self.ep.compute_display_mode_plan("extend", self._sample_outputs())
        self.assertTrue(ok)
        self.assertTrue(all(o["enabled"] for o in plan_exp))
        self.assertEqual([o["x"] for o in plan_exp], [0, 1920])

        ok, _, plan_dup = self.ep.compute_display_mode_plan("duplicate", self._sample_outputs())
        self.assertTrue(ok)
        self.assertTrue(all(o["enabled"] for o in plan_dup))

    def test_start_wl_mirror_reports_missing_package(self):
        with mock.patch.object(self.ep.shutil, "which", return_value=None):
            ok, msg = self.ep.start_wl_mirror("eDP-1", "HDMI-A-1")
            self.assertFalse(ok)
            self.assertIn("wl-mirror", msg)


if __name__ == "__main__":
    unittest.main()
