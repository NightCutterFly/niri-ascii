#!/usr/bin/env python3
"""Regression tests for HUD launcher reorder/unhide helpers and Eww mic hover isolation."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
HUD_PATH = REPO_ROOT / "config" / "rofi" / "scripts" / "hud-launcher.py"
EWW_YUCK = REPO_ROOT / "config" / "eww" / "eww.yuck"


def _load_hud():
    import types
    _need_stub = False
    try:
        import gi  # noqa: F401
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: F401
    except (ImportError, ValueError, AttributeError):
        _need_stub = True

    if _need_stub:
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
        for ns in ("Adw", "Gdk", "Gio", "GLib", "GObject", "Gtk", "Pango"):
            setattr(repo_mod, ns, _StubNS())
        gi_mod.repository = repo_mod
        sys.modules["gi"] = gi_mod
        sys.modules["gi.repository"] = repo_mod
    elif "gi.repository" in sys.modules and not hasattr(sys.modules["gi.repository"], "GObject"):
        sys.modules["gi.repository"].GObject = type("_StubGObject", (), {})()
    spec = importlib.util.spec_from_file_location("hud_launcher_mod", HUD_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hud_launcher_mod"] = mod
    spec.loader.exec_module(mod)
    return mod


class HudLauncherLogicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hud = _load_hud()

    def test_move_item_relative_skips_stale_ids(self):
        raw = [
            "a.desktop",
            "deleted-ghost.desktop",
            "b.desktop",
            {"type": "folder", "id": "f1", "name": "Games", "items": []},
        ]
        valid = {"a.desktop", "b.desktop"}
        # Moving b.desktop up skips deleted-ghost.desktop and swaps with a.desktop
        self.assertTrue(self.hud.move_item_relative(raw, "app:b.desktop", -1, valid))
        self.assertEqual(raw[0], "b.desktop")
        self.assertEqual(raw[2], "a.desktop")
        # Boundary: cannot move first item further up or last item further down
        self.assertFalse(self.hud.move_item_relative(raw, "app:b.desktop", -1, valid))
        self.assertFalse(self.hud.move_item_relative(raw, "folder:f1", 1, valid))
        # Moving folder up swaps with a.desktop
        self.assertTrue(self.hud.move_item_relative(raw, "folder:f1", -1, valid))
        self.assertIsInstance(raw[2], dict)
        self.assertEqual(raw[3], "a.desktop")

    def test_unhide_app_restores_into_custom_top_items_without_duplicates(self):
        cfg = {"hidden": ["foo.desktop", "bar.desktop"]}
        ui = {
            "top_items": [
                {"type": "folder", "id": "f1", "name": "Work", "items": ["bar.desktop"]},
            ]
        }
        self.hud.unhide_app_in_state("foo.desktop", "foo.desktop", cfg, ui)
        self.assertNotIn("foo.desktop", cfg["hidden"])
        self.assertIn("foo.desktop", ui["top_items"])

        # bar.desktop is already inside folder f1 -> must not duplicate at root
        self.hud.unhide_app_in_state("bar.desktop", "bar.desktop", cfg, ui)
        self.assertNotIn("bar.desktop", cfg["hidden"])
        self.assertNotIn("bar.desktop", ui["top_items"])

    def test_compute_autoscroll_velocity(self):
        self.assertLess(self.hud.compute_autoscroll_velocity(10.0, 400.0), 0.0)
        self.assertEqual(self.hud.compute_autoscroll_velocity(200.0, 400.0), 0.0)
        self.assertGreater(self.hud.compute_autoscroll_velocity(390.0, 400.0), 0.0)
        self.assertEqual(self.hud.compute_autoscroll_velocity(10.0, 0.0), 0.0)


class EwwMicHoverIsolationTests(unittest.TestCase):
    def test_mic_button_is_outside_vol_hover_eventbox(self):
        txt = EWW_YUCK.read_text(encoding="utf-8")
        vol_block = txt.split("(defwidget volume_control []", 1)[1].split("(defwidget net_control []", 1)[0]
        hover_pos = vol_block.index('vol_hover=true')
        mic_pos = vol_block.index('toggle-mute.sh source')
        divider_pos = vol_block.index('(box :class "divider")')
        self.assertLess(hover_pos, divider_pos)
        self.assertLess(divider_pos, mic_pos)
        # Ensure outer widget is (box ..., not (eventbox ...
        first_line = vol_block.lstrip().splitlines()[0]
        self.assertTrue(first_line.startswith("(box"), f"Expected outer (box in volume_control, got: {first_line}")


if __name__ == "__main__":
    unittest.main()
