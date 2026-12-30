#!/usr/bin/env python3
"""
Расширенные системные разделы Центра настроек (GitHub-ready):
  1. Дисплей в духе wdisplays (интерактивная схема мониторов, раздельные разрешение и Гц,
     вкл/выкл экранов, все 8 трансформаций, дробный масштаб, X/Y, VRR, 15с авто-откат)
  2. Приложения и память (диски, кэш pacman, сироты, корзина, список программ с размером и удалением)
  3. Брандмауэр и сеть (Portmaster, системный nftables с пресетами портов, открытые порты ss)
  4. Автозапуск и система (железо/ОС, экспорт конфигов в .zip, автозапуск Niri, фоновые службы)
"""

from __future__ import annotations

import configparser
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

import i18n
import system_pages as sp

HOME = Path.home()
CFG = HOME / ".config"
FW_STATE_PATH = CFG / "theme-hub" / "firewall-state.json"


def _fmt_bytes(n: int | float) -> str:
    v = float(max(0, n))
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if v < 1024.0 or unit == "ТБ":
            if unit in ("Б", "КБ"):
                return f"{int(round(v))} {unit}"
            return f"{v:.2f} {unit}" if unit in ("ГБ", "ТБ") else f"{v:.1f} {unit}"
        v /= 1024.0
    return f"{v:.1f} ТБ"


def _dir_size_fast(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    try:
        for root, _dirs, files in os.walk(path):
            for fn in files:
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
    except OSError:
        pass
    return total


# ===================================================== 1. ДИСПЛЕЙ (WDISPLAYS)
TRANSFORMS = [
    ("normal", "0° — Обычная"),
    ("90", "90° против часовой"),
    ("180", "180° — Перевёрнутая"),
    ("270", "270° по часовой"),
    ("flipped", "Отразить по горизонтали"),
    ("flipped-90", "Отразить + 90°"),
    ("flipped-180", "Отразить по вертикали"),
    ("flipped-270", "Отразить + 270°"),
]

VRR_MODES = [
    ("off", "Выключена"),
    ("on", "Всегда включена"),
    ("on-demand", "По запросу (в играх / полноэкранных)"),
]


_JSON_TRANSFORM_MAP = {
    "Normal": "normal",
    "_90": "90",
    "90": "90",
    "_180": "180",
    "180": "180",
    "_270": "270",
    "270": "270",
    "Flipped": "flipped",
    "Flipped90": "flipped-90",
    "Flipped180": "flipped-180",
    "Flipped270": "flipped-270",
}


def parse_niri_outputs_full() -> list[dict]:
    rc_j, out_j, _ = sp.run_cmd(["niri", "msg", "-j", "outputs"], timeout=2.0)
    if rc_j == 0 and out_j:
        try:
            raw = json.loads(out_j)
            if isinstance(raw, dict):
                outputs: list[dict] = []
                for name, info in raw.items():
                    if not isinstance(info, dict):
                        continue
                    make = str(info.get("make") or "").strip()
                    model = str(info.get("model") or "").strip()
                    desc = " ".join(x for x in (make, model) if x) or name
                    modes_raw = info.get("modes") or []
                    modes: list[tuple[str, str, bool]] = []
                    for m in modes_raw:
                        w = int(m.get("width", 1920))
                        h = int(m.get("height", 1080))
                        rr = float(m.get("refresh_rate", 60000)) / 1000.0
                        modes.append((f"{w}x{h}", f"{rr:.3f}", bool(m.get("is_preferred", False))))
                    cm_idx = info.get("current_mode")
                    cur_res, cur_hz = "1920x1080", "60.000"
                    if isinstance(cm_idx, int) and 0 <= cm_idx < len(modes):
                        cur_res, cur_hz, _ = modes[cm_idx]
                    elif modes:
                        cur_res, cur_hz, _ = modes[0]
                    logical = info.get("logical")
                    enabled = logical is not None
                    if isinstance(logical, dict):
                        lx = int(logical.get("x", 0))
                        ly = int(logical.get("y", 0))
                        lw = int(logical.get("width", 1920))
                        lh = int(logical.get("height", 1080))
                        sc = float(logical.get("scale", 1.0))
                        tr = _JSON_TRANSFORM_MAP.get(str(logical.get("transform", "Normal")), "normal")
                    else:
                        lx, ly, sc, tr = 0, 0, 1.0, "normal"
                        lw, lh = _logical_size_for(cur_res, sc, tr)
                    vrr_sup = bool(info.get("vrr_supported", False))
                    vrr_en = bool(info.get("vrr_enabled", False))
                    vrr_mode = "on" if vrr_en else "off"
                    outputs.append({
                        "desc": desc,
                        "name": str(info.get("name") or name),
                        "enabled": enabled,
                        "current_res": cur_res,
                        "current_hz": cur_hz,
                        "custom_mode": bool(info.get("is_custom_mode", False)),
                        "modes": modes,
                        "scale": sc,
                        "transform": tr,
                        "x": lx,
                        "y": ly,
                        "auto_pos": False,
                        "logical_w": lw,
                        "logical_h": lh,
                        "vrr_supported": vrr_sup,
                        "vrr_mode": vrr_mode,
                    })
                if outputs:
                    # Восстановим vrr_mode=on-demand и primary_output из сохранённого system-state
                    saved_st = sp.load_sys_state()
                    saved_v2 = (saved_st.get("outputs_v2") or {})
                    saved_primary = str(saved_st.get("primary_output") or "").strip()
                    for o in outputs:
                        sv = saved_v2.get(o["name"])
                        if isinstance(sv, dict) and sv.get("vrr_mode") == "on-demand" and o["vrr_supported"]:
                            o["vrr_mode"] = "on-demand"
                        o["primary"] = bool(saved_primary and o["name"] == saved_primary and o["enabled"])
                    return outputs
        except Exception:
            pass

    rc, out, _ = sp.run_cmd(["niri", "msg", "outputs"], timeout=2.0)
    if rc != 0 or not out:
        return []
    outputs = []
    cur: dict | None = None
    in_modes = False
    for line in out.splitlines():
        m = re.match(r'^Output\s+"([^"]*)"\s+\(([^)]+)\)', line)
        if m:
            cur = {
                "desc": m.group(1),
                "name": m.group(2),
                "enabled": True,
                "current_res": "1920x1080",
                "current_hz": "60.000",
                "modes": [],
                "scale": 1.0,
                "transform": "normal",
                "x": 0,
                "y": 0,
                "auto_pos": False,
                "logical_w": 1920,
                "logical_h": 1080,
                "vrr_supported": False,
                "vrr_mode": "off",
                "primary": False,
            }
            outputs.append(cur)
            in_modes = False
            continue
        if cur is None:
            continue
        s = line.strip()
        if s.lower().startswith("disabled"):
            cur["enabled"] = False
        elif s.startswith("Current mode:"):
            if "none" in s.lower() or "disabled" in s.lower():
                cur["enabled"] = False
            mm = re.search(r"(\d+x\d+)\s*@\s*([\d.]+)", s)
            if mm:
                cur["current_res"] = mm.group(1)
                cur["current_hz"] = mm.group(2)
        elif s.startswith("Logical position:"):
            pm = re.search(r"(-?\d+)\s*,\s*(-?\d+)", s)
            if pm:
                cur["x"] = int(pm.group(1))
                cur["y"] = int(pm.group(2))
        elif s.startswith("Logical size:"):
            sm = re.search(r"(\d+)\s*x\s*(\d+)", s)
            if sm:
                cur["logical_w"] = int(sm.group(1))
                cur["logical_h"] = int(sm.group(2))
        elif s.startswith("Scale:"):
            try:
                cur["scale"] = float(s.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif s.startswith("Transform:"):
            raw_tr = s.split(":", 1)[1].strip().lower()
            if "flipped" in raw_tr and "270" in raw_tr:
                cur["transform"] = "flipped-270"
            elif "flipped" in raw_tr and "180" in raw_tr:
                cur["transform"] = "flipped-180"
            elif "flipped" in raw_tr and "90" in raw_tr:
                cur["transform"] = "flipped-90"
            elif "flipped" in raw_tr:
                cur["transform"] = "flipped"
            elif "270" in raw_tr:
                cur["transform"] = "270"
            elif "180" in raw_tr:
                cur["transform"] = "180"
            elif "90" in raw_tr:
                cur["transform"] = "90"
            else:
                cur["transform"] = "normal"
        elif s.startswith("Variable refresh rate:"):
            cur["vrr_supported"] = "supported" in s and "not supported" not in s
            if "on-demand" in s:
                cur["vrr_mode"] = "on-demand"
            elif "enabled" in s:
                cur["vrr_mode"] = "on"
            else:
                cur["vrr_mode"] = "off"
        elif s.startswith("Available modes:"):
            in_modes = True
        elif in_modes and "@" in s:
            tok = s.split()[0]
            if "@" in tok:
                res, hz = tok.split("@", 1)
                pref = "preferred" in s
                cur["modes"].append((res, hz, pref))
    saved_primary = str(sp.load_sys_state().get("primary_output") or "").strip()
    for o in outputs:
        o["primary"] = bool(saved_primary and o["name"] == saved_primary and o["enabled"])
    return outputs


def _logical_size_for(res: str, scale: float, transform: str) -> tuple[int, int]:
    try:
        w, h = (int(x) for x in res.split("x", 1))
    except Exception:
        w, h = 1920, 1080
    sc = max(0.5, float(scale))
    lw = max(200, round(w / sc))
    lh = max(200, round(h / sc))
    if transform in ("90", "270", "flipped-90", "flipped-270"):
        lw, lh = lh, lw
    return lw, lh


class DisplayConfirmDialog(Adw.Window):
    """15-секундный таймер подтверждения параметров дисплея (защита от чёрного экрана)."""

    def __init__(self, parent, on_keep, on_revert):
        super().__init__(transient_for=parent, modal=True)
        self._done = False
        self._left = 15
        self.on_keep = on_keep
        self.on_revert = on_revert
        self.set_title(i18n.tr("Подтверждение параметров экрана"))
        self.set_default_size(420, 200)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(20)
        box.set_margin_end(20)

        title = Gtk.Label(label=i18n.tr("Сохранить новые параметры дисплея?"), xalign=0.0)
        title.add_css_class("theme-title")
        self.sub = Gtk.Label(label=self._msg(), xalign=0.0, wrap=True)
        self.sub.add_css_class("theme-sub")

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, halign=Gtk.Align.END)
        rev_b = Gtk.Button(label=i18n.tr("Откатить"))
        rev_b.add_css_class("destructive-action")
        rev_b.connect("clicked", lambda *_: self._finish(False))

        keep_b = Gtk.Button(label=i18n.tr("Оставить"))
        keep_b.add_css_class("suggested-action")
        keep_b.connect("clicked", lambda *_: self._finish(True))

        btns.append(rev_b)
        btns.append(keep_b)
        box.append(title)
        box.append(self.sub)
        box.append(btns)
        self.set_content(box)
        self.connect("close-request", lambda *_: (self._finish(False), False)[1])
        self._tid = GLib.timeout_add(1000, self._tick)

    def _msg(self) -> str:
        if i18n.get_ui_lang() == "en":
            return f"Previous display settings will be restored automatically in {self._left} sec."
        return f"Если экран отображается некорректно, предыдущий режим вернётся через {self._left} сек."

    def _tick(self) -> bool:
        if self._done:
            return False
        self._left -= 1
        if self._left <= 0:
            self._finish(False)
            return False
        self.sub.set_label(self._msg())
        return True

    def _finish(self, keep: bool):
        if self._done:
            return
        self._done = True
        if self._tid:
            GLib.source_remove(self._tid)
            self._tid = 0
        if keep:
            self.on_keep()
        else:
            self.on_revert()
        self.close()


class MonitorCanvas(Gtk.DrawingArea):
    """Интерактивный холст мониторов в духе wdisplays с перетаскиванием и примагничиванием."""

    def __init__(self, outputs: list[dict], on_select, on_moved):
        super().__init__()
        self.outputs = outputs
        self.selected_idx = 0
        self.on_select = on_select
        self.on_moved = on_moved
        self._drag_idx = -1
        self._drag_start_xy = (0, 0)
        self._view_scale = 0.1
        self._view_origin = (0.0, 0.0)

        self.set_content_height(205)
        self.set_hexpand(True)
        self.set_draw_func(self._on_draw)

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_click)
        self.add_controller(click)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

    def _compute_transform(self, width: int, height: int):
        if not self.outputs:
            return 0.1, 0.0, 0.0
        min_x = min(o["x"] for o in self.outputs)
        min_y = min(o["y"] for o in self.outputs)
        max_x = max(o["x"] + o["logical_w"] for o in self.outputs)
        max_y = max(o["y"] + o["logical_h"] for o in self.outputs)
        span_w = max(640, max_x - min_x)
        span_h = max(480, max_y - min_y)
        pad = 28.0
        sc = min((width - 2 * pad) / span_w, (height - 2 * pad) / span_h, 0.13)
        sc = max(0.03, sc)
        ox = (width - span_w * sc) * 0.5 - min_x * sc
        oy = (height - span_h * sc) * 0.5 - min_y * sc
        return sc, ox, oy

    def _hit_test(self, px: float, py: float) -> int:
        sc, ox, oy = self._view_scale, self._view_origin[0], self._view_origin[1]
        for i, o in enumerate(self.outputs):
            rx = ox + o["x"] * sc
            ry = oy + o["y"] * sc
            rw = o["logical_w"] * sc
            rh = o["logical_h"] * sc
            if rx <= px <= rx + rw and ry <= py <= ry + rh:
                return i
        return -1

    def _on_click(self, _gest, _n, x, y):
        idx = self._hit_test(x, y)
        if idx >= 0 and idx != self.selected_idx:
            self.selected_idx = idx
            self.queue_draw()
            self.on_select(idx)

    def _on_drag_begin(self, _gest, x, y):
        idx = self._hit_test(x, y)
        if idx >= 0:
            self._drag_idx = idx
            self.selected_idx = idx
            o = self.outputs[idx]
            self._drag_start_xy = (o["x"], o["y"])
            self._drag_scale = self._view_scale
            self._drag_origin = self._view_origin
            self.on_select(idx)
        else:
            self._drag_idx = -1

    def _on_drag_update(self, _gest, dx, dy):
        sc = getattr(self, "_drag_scale", self._view_scale)
        if self._drag_idx < 0 or sc <= 0:
            return
        o = self.outputs[self._drag_idx]
        nx = round(self._drag_start_xy[0] + dx / sc)
        ny = round(self._drag_start_xy[1] + dy / sc)

        # Магнитное прилипание краёв к соседним мониторам и к (0, 0)
        snap = 40
        if abs(nx) < snap:
            nx = 0
        if abs(ny) < snap:
            ny = 0
        for j, other in enumerate(self.outputs):
            if j == self._drag_idx:
                continue
            for cand_x in (other["x"] + other["logical_w"], other["x"] - o["logical_w"], other["x"]):
                if abs(nx - cand_x) < snap:
                    nx = cand_x
            for cand_y in (other["y"] + other["logical_h"], other["y"] - o["logical_h"], other["y"]):
                if abs(ny - cand_y) < snap:
                    ny = cand_y

        o["x"] = int(nx)
        o["y"] = int(ny)
        o["auto_pos"] = False
        self.queue_draw()
        self.on_moved(self._drag_idx)

    def _on_drag_end(self, _gest, _dx, _dy):
        self._drag_idx = -1
        self.queue_draw()

    def _on_draw(self, _area, cr, width, height):
        if self._drag_idx >= 0 and getattr(self, "_drag_scale", 0) > 0:
            sc = self._drag_scale
            ox, oy = self._drag_origin
        else:
            sc, ox, oy = self._compute_transform(width, height)
            self._view_scale = sc
            self._view_origin = (ox, oy)

        # Фон холста с лёгкой сеткой
        cr.set_source_rgba(0.05, 0.06, 0.08, 0.72)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        cr.set_source_rgba(1.0, 1.0, 1.0, 0.05)
        cr.set_line_width(1.0)
        for gx in range(0, width, 24):
            cr.move_to(gx + 0.5, 0)
            cr.line_to(gx + 0.5, height)
        for gy in range(0, height, 24):
            cr.move_to(0, gy + 0.5)
            cr.line_to(width, gy + 0.5)
        cr.stroke()

        for i, o in enumerate(self.outputs):
            rx = ox + o["x"] * sc
            ry = oy + o["y"] * sc
            rw = max(48.0, o["logical_w"] * sc)
            rh = max(34.0, o["logical_h"] * sc)
            sel = (i == self.selected_idx)

            if not o["enabled"]:
                cr.set_source_rgba(0.18, 0.18, 0.22, 0.55)
            elif sel:
                cr.set_source_rgba(0.22, 0.42, 0.68, 0.52)
            else:
                cr.set_source_rgba(0.16, 0.19, 0.25, 0.85)
            cr.rectangle(rx, ry, rw, rh)
            cr.fill()

            cr.set_line_width(2.2 if sel else (1.8 if o.get("primary") else 1.2))
            if sel:
                cr.set_source_rgba(0.55, 0.78, 1.0, 0.98)
            elif o.get("primary"):
                cr.set_source_rgba(0.95, 0.78, 0.32, 0.95)
            else:
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.28)
            cr.rectangle(rx, ry, rw, rh)
            cr.stroke()

            # Подпись внутри монитора
            cr.select_font_face("monospace", 0, 1)
            cr.set_font_size(12.0)
            cr.set_source_rgba(0.95, 0.97, 1.0, 0.95 if o["enabled"] else 0.5)
            star = "★ " if o.get("primary") else ""
            label = f"{star}{o['name']}" + ("" if o["enabled"] else " [ВЫКЛ]")
            ext = cr.text_extents(label)
            cr.move_to(rx + (rw - ext.width) * 0.5, ry + rh * 0.44)
            cr.show_text(label)

            cr.select_font_face("monospace", 0, 0)
            cr.set_font_size(10.0)
            cr.set_source_rgba(0.80, 0.86, 0.95, 0.78)
            hz_lbl = f"{o['current_res']} · {float(o['current_hz']):.0f}Hz · {o['scale']:g}x"
            ext2 = cr.text_extents(hz_lbl)
            if ext2.width < rw - 6:
                cr.move_to(rx + (rw - ext2.width) * 0.5, ry + rh * 0.68)
                cr.show_text(hz_lbl)


def _normalize_output_positions(outputs: list[dict]) -> None:
    """Сдвигает все включённые мониторы так, чтобы левый верхний угол раскладки был в (0, 0),
    сохраняя точное взаимное расположение всех экранов."""
    active = [o for o in outputs if o.get("enabled", True) and not o.get("auto_pos", False)]
    if not active:
        return
    min_x = min(int(o.get("x", 0)) for o in active)
    min_y = min(int(o.get("y", 0)) for o in active)
    if min_x != 0 or min_y != 0:
        for o in active:
            o["x"] = int(o.get("x", 0)) - min_x
            o["y"] = int(o.get("y", 0)) - min_y


def save_outputs_to_settings_kdl(st: dict, outputs: list[dict]) -> tuple[bool, str]:
    _normalize_output_positions(outputs)
    fresh = sp.load_sys_state()
    fresh.update(st)
    out_dict: dict[str, dict] = {}
    primary_name = ""
    for o in outputs:
        if o.get("primary") and o.get("enabled", True):
            primary_name = o["name"]
        out_dict[o["name"]] = {
            "enabled": bool(o["enabled"]),
            "mode": f"{o['current_res']}@{o['current_hz']}",
            "custom_mode": bool(o.get("custom_mode", False)),
            "scale": float(o["scale"]),
            "transform": o["transform"],
            "x": int(o["x"]),
            "y": int(o["y"]),
            "auto_pos": bool(o.get("auto_pos", False)),
            "vrr_mode": o["vrr_mode"],
        }
    fresh["outputs_v2"] = out_dict
    st["outputs_v2"] = out_dict
    # Если ранее выбранный основной монитор отключён, сбрасываем primary_output
    cur_primary = str(fresh.get("primary_output") or "").strip()
    if primary_name:
        fresh["primary_output"] = primary_name
        st["primary_output"] = primary_name
    elif cur_primary and cur_primary in out_dict and not out_dict[cur_primary].get("enabled", True):
        fresh["primary_output"] = ""
        st["primary_output"] = ""
    return write_extended_niri_settings(fresh)


def sync_swaync_primary_output(name: str, swaync_cfg_path: Path | None = None) -> bool:
    """Обновляет предпочтительный монитор уведомлений и центра управления в SwayNC."""
    cfg_path = swaync_cfg_path if swaync_cfg_path is not None else sp.SWAYNC_CFG
    if not cfg_path.is_file():
        return False
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
    except Exception:
        return False
    clean = str(name or "").strip()
    changed = False
    for key in ("notification-window-preferred-output", "control-center-preferred-output"):
        if data.get(key, "") != clean:
            if clean:
                data[key] = clean
            else:
                data.pop(key, None)
            changed = True
    if changed:
        sp.atomic_write(cfg_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return changed


def apply_primary_output(name: str, st: dict, outputs: list[dict] | None = None) -> tuple[bool, str]:
    """
    Назначает основной дисплей (или '' для авто):
      1. Сохраняет primary_output в system-state.json и пишет focus-at-startup в settings.kdl.
      2. Переносит уведомления и панель SwayNC на выбранный монитор.
      3. Обновляет :monitor в ~/.config/eww/windows.yuck и переносит панель Eww.
      4. Выставляет фокус Niri и XWayland primary (xrandr --primary) при наличии.
    """
    clean = str(name or "").strip()
    if clean and not re.fullmatch(r"[A-Za-z0-9._-]+", clean):
        return False, "Некорректное имя монитора"

    fresh = sp.load_sys_state()
    fresh.update(st)
    fresh["primary_output"] = clean
    st["primary_output"] = clean
    if outputs is not None:
        for o in outputs:
            o["primary"] = bool(clean and o["name"] == clean and o.get("enabled", True))

    ok, msg = write_extended_niri_settings(fresh)
    if not ok:
        return False, msg

    if sync_swaync_primary_output(clean) and shutil.which("swaync-client"):
        sp.spawn_bg(["swaync-client", "--reload-config"])

    if clean:
        sp.run_cmd(["niri", "msg", "action", "focus-monitor", clean], timeout=2.0)
        if shutil.which("xrandr") and os.environ.get("DISPLAY"):
            sp.spawn_bg(["xrandr", "--output", clean, "--primary"])

    bar_fit = sp.EWW_SCRIPTS / "bar-fit.py"
    if bar_fit.is_file():
        sp.spawn_bg(["python3", str(bar_fit), "--sync-monitor", "--reopen"])

    return True, "OK"


def write_extended_niri_settings(st: dict) -> tuple[bool, str]:
    sp.ensure_niri_settings_include()
    lines = ["// Сгенерировано Центром настроек (Theme Hub)"]

    primary_out = str(st.get("primary_output") or "").strip()
    out_v2 = st.get("outputs_v2") or {}
    emitted_primary = False
    for out_name, ocfg in out_v2.items():
        if not isinstance(ocfg, dict):
            continue
        lines.append(f'output "{out_name}" {{')
        if not ocfg.get("enabled", True):
            lines.append("    off")
        else:
            if ocfg.get("mode"):
                flag = " custom=true" if ocfg.get("custom_mode") else ""
                lines.append(f'    mode "{ocfg["mode"]}"{flag}')
            if ocfg.get("scale") is not None:
                sc_str = f"{float(ocfg['scale']):.2f}".rstrip("0").rstrip(".")
                lines.append(f"    scale {sc_str}")
            tr = ocfg.get("transform", "normal")
            if tr and tr != "normal":
                lines.append(f'    transform "{tr}"')
            if not ocfg.get("auto_pos", False):
                lines.append(f"    position x={int(ocfg.get('x', 0))} y={int(ocfg.get('y', 0))}")
            vm = ocfg.get("vrr_mode", "off")
            if vm == "on":
                lines.append("    variable-refresh-rate")
            elif vm == "on-demand":
                lines.append("    variable-refresh-rate on-demand=true")
            if primary_out and out_name == primary_out:
                lines.append("    focus-at-startup")
                emitted_primary = True
        lines.append("}")
    if primary_out and not emitted_primary and primary_out not in out_v2:
        lines.append(f'output "{primary_out}" {{')
        lines.append("    focus-at-startup")
        lines.append("}")

    # Секция input из system_pages
    xkb_opt = str(st.get("xkb_options", "grp:alt_shift_toggle"))
    lines.append("input {")
    lines.append("    keyboard {")
    lines.append("        xkb {")
    lines.append('            layout "us,ru"')
    if xkb_opt:
        lines.append(f'            options "{xkb_opt}"')
    lines.append("        }")
    if st.get("numlock", True):
        lines.append("        numlock")
    lines.append("    }")
    lines.append("    touchpad {")
    if st.get("touchpad_tap", True):
        lines.append("        tap")
    if st.get("touchpad_natural", True):
        lines.append("        natural-scroll")
    if st.get("touchpad_dwt", False):
        lines.append("        dwt")
    tp_acc = float(st.get("touchpad_accel", 0.0))
    if abs(tp_acc) >= 0.01:
        lines.append(f"        accel-speed {tp_acc:.2f}")
    tp_prof = str(st.get("touchpad_profile", "adaptive"))
    if tp_prof in ("flat", "adaptive"):
        lines.append(f'        accel-profile "{tp_prof}"')
    lines.append("    }")
    lines.append("    mouse {")
    if st.get("mouse_natural", False):
        lines.append("        natural-scroll")
    m_acc = float(st.get("mouse_accel", 0.0))
    if abs(m_acc) >= 0.01:
        lines.append(f"        accel-speed {m_acc:.2f}")
    m_prof = str(st.get("mouse_profile", "adaptive"))
    if m_prof in ("flat", "adaptive"):
        lines.append(f'        accel-profile "{m_prof}"')
    lines.append("    }")
    if st.get("focus_follows_mouse", True):
        lines.append('    focus-follows-mouse max-scroll-amount="0%"')
    lines.append("}")

    new_kdl = "\n".join(lines) + "\n"
    old_kdl = sp.NIRI_SETTINGS.read_text(encoding="utf-8") if sp.NIRI_SETTINGS.is_file() else ""
    sp.atomic_write(sp.NIRI_SETTINGS, new_kdl)
    ok, msg = sp.validate_niri()
    if not ok:
        sp.atomic_write(sp.NIRI_SETTINGS, old_kdl)
        return False, msg
    sp.save_sys_state(st)
    sp.reload_niri()
    return True, "OK"


def classify_outputs_for_mode(outputs: list[dict]) -> tuple[dict | None, list[dict]]:
    """Делит мониторы на встроенный (eDP/LVDS/DSI) и внешние."""
    builtin = None
    externals: list[dict] = []
    for o in outputs:
        nm = str(o.get("name") or "")
        if builtin is None and nm.startswith(("eDP-", "LVDS-", "DSI-")):
            builtin = o
        else:
            externals.append(o)
    return builtin, externals


def compute_display_mode_plan(mode: str, outputs: list[dict]) -> tuple[bool, str, list[dict]]:
    """
    Строит план конфигурации мониторов для режимов как в Windows (Win+P):
      - internal:  только встроенный экран ноутбука
      - external:  только внешний экран(ы)
      - extend:    расширить (все экраны в ряд от x=0, y=0)
      - duplicate: все экраны активны (для запуска wl-mirror поверх внешнего)
    Возвращает (ok, error_or_msg, new_outputs).
    """
    if not outputs:
        return False, "Не найдено ни одного монитора", []
    cloned = [dict(o) for o in outputs]
    builtin, externals = classify_outputs_for_mode(cloned)

    if mode == "internal":
        if builtin is None:
            return False, "Встроенный дисплей ноутбука (eDP/LVDS/DSI) не найден", cloned
        for o in cloned:
            o["enabled"] = (o is builtin)
            o["x"] = 0
            o["y"] = 0
            o["auto_pos"] = False
        return True, "OK", cloned

    if mode == "external":
        if not externals:
            return False, "Внешний монитор не подключён", cloned
        x_cur = 0
        for o in cloned:
            if o is builtin:
                o["enabled"] = False
            else:
                o["enabled"] = True
                o["x"] = x_cur
                o["y"] = 0
                o["auto_pos"] = False
                lw, _ = _logical_size_for(o.get("current_res", "1920x1080"), o.get("scale", 1.0), o.get("transform", "normal"))
                x_cur += int(o.get("logical_w") or lw)
        return True, "OK", cloned

    if mode in ("extend", "duplicate"):
        ordered = ([builtin] if builtin is not None else []) + externals
        x_cur = 0
        for o in ordered:
            o["enabled"] = True
            o["x"] = x_cur
            o["y"] = 0
            o["auto_pos"] = False
            lw, _ = _logical_size_for(o.get("current_res", "1920x1080"), o.get("scale", 1.0), o.get("transform", "normal"))
            x_cur += int(o.get("logical_w") or lw)
        return True, "OK", cloned

    return False, f"Неизвестный режим: {mode}", cloned


def stop_wl_mirror() -> None:
    if shutil.which("pkill"):
        try:
            subprocess.run(["pkill", "-x", "wl-mirror"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.5)
        except Exception:
            pass


def start_wl_mirror(src_output: str, dst_output: str) -> tuple[bool, str]:
    """Запускает зеркалирование src_output -> dst_output через wl-mirror (требуется для Niri)."""
    if not shutil.which("wl-mirror"):
        return (
            False,
            "Для дублирования экрана в Niri требуется пакет wl-mirror (установите: sudo pacman -S wl-mirror)",
        )
    stop_wl_mirror()
    sp.spawn_bg(["wl-mirror", "--fullscreen-output", dst_output, src_output])
    return True, "OK"


def build_wdisplays_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Дисплей", icon_name="video-display-symbolic")
    st = sp.load_sys_state()
    outputs = parse_niri_outputs_full()
    updating = [False]

    # 0. Режимы отображения как в Windows (Win+P)
    proj_group = Adw.PreferencesGroup(
        title="Режим отображения (как Win+P)",
        description="Быстрое переключение между экраном ноутбука и внешним монитором",
    )
    page.add(proj_group)

    proj_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, homogeneous=True)
    proj_row.set_margin_top(4)
    proj_row.set_margin_bottom(4)
    btn_internal = Gtk.Button(label="Только экран ПК")
    btn_extend = Gtk.Button(label="Расширить")
    btn_external = Gtk.Button(label="Только внешний")
    btn_duplicate = Gtk.Button(label="Дублировать")
    for b in (btn_internal, btn_extend, btn_external, btn_duplicate):
        proj_row.append(b)
    proj_group.add(proj_row)

    # 1. Схема мониторов
    canvas_group = Adw.PreferencesGroup(
        title="Схема расположения мониторов",
        description="Перетаскивайте мониторы для настройки расположения",
    )
    page.add(canvas_group)

    canvas_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    canvas_frame.add_css_class("theme-card")

    def _on_canvas_select(idx: int):
        out_row.set_selected(idx)

    def _on_canvas_moved(idx: int):
        if idx == out_row.get_selected() and 0 <= idx < len(outputs):
            updating[0] = True
            pos_x_row.set_value(outputs[idx]["x"])
            pos_y_row.set_value(outputs[idx]["y"])
            updating[0] = False

    canvas = MonitorCanvas(outputs, _on_canvas_select, _on_canvas_moved)
    canvas_frame.append(canvas)

    reload_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
    rescan_btn = Gtk.Button(label="Обновить")
    apply_canvas_btn = Gtk.Button(label="Применить расположение")
    apply_canvas_btn.add_css_class("suggested-action")
    reload_bar.append(rescan_btn)
    reload_bar.append(apply_canvas_btn)
    canvas_frame.append(reload_bar)
    canvas_group.add(canvas_frame)

    # 2. Тонкие настройки выбранного дисплея
    cfg_group = Adw.PreferencesGroup(title="Параметры выбранного дисплея")
    page.add(cfg_group)

    out_row = Adw.ComboRow(title="Активный дисплей")
    out_row.set_model(Gtk.StringList.new([f"{o['name']} · {o['desc'][:32]}" for o in outputs] or ["eDP-1"]))
    prim_init = next((i for i, o in enumerate(outputs) if o.get("primary")), 0)
    if outputs and 0 <= prim_init < len(outputs):
        out_row.set_selected(prim_init)
    cfg_group.add(out_row)

    enable_row = Adw.SwitchRow(
        title="Включить этот дисплей",
        subtitle="С авто-возвратом через 15 сек при отключении",
    )
    cfg_group.add(enable_row)

    primary_row = Adw.SwitchRow(
        title="Основной дисплей",
        subtitle="Панель Eww, уведомления SwayNC, фокус Niri и XWayland",
    )
    cfg_group.add(primary_row)

    res_row = Adw.ComboRow(title="Разрешение экрана")
    cfg_group.add(res_row)

    hz_row = Adw.ComboRow(title="Частота обновления (Гц)")
    cfg_group.add(hz_row)

    custom_mode_row = Adw.EntryRow(title="Пользовательский режим (Ш×В@Гц)")
    custom_mode_row.set_text("")
    custom_btn = Gtk.Button(label="Установить", valign=Gtk.Align.CENTER)
    custom_mode_row.add_suffix(custom_btn)
    cfg_group.add(custom_mode_row)

    scale_spin = Adw.SpinRow.new_with_range(0.50, 3.00, 0.05)
    scale_spin.set_digits(2)
    scale_spin.set_title("Точный масштаб (дробный)")
    cfg_group.add(scale_spin)

    scale_chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, homogeneous=True)
    scale_chips.set_margin_top(6)
    scale_chips.set_margin_bottom(6)
    scale_chip_btns: list[tuple[float, Gtk.Button]] = []
    for preset in (1.0, 1.25, 1.5, 1.75, 2.0):
        b = Gtk.Button(label=f"{int(preset*100)}%")
        scale_chip_btns.append((preset, b))
        scale_chips.append(b)
    cfg_group.add(scale_chips)

    def _highlight_scale_chips(cur_scale: float):
        for preset, btn in scale_chip_btns:
            if abs(cur_scale - preset) < 0.01:
                btn.add_css_class("suggested-action")
            else:
                btn.remove_css_class("suggested-action")

    trans_row = Adw.ComboRow(title="Ориентация и отражение")
    trans_row.set_model(Gtk.StringList.new([lbl for _, lbl in TRANSFORMS]))
    cfg_group.add(trans_row)

    pos_x_row = Adw.SpinRow.new_with_range(-16384, 16384, 10)
    pos_x_row.set_title("Позиция по X (логическая)")
    cfg_group.add(pos_x_row)

    pos_y_row = Adw.SpinRow.new_with_range(-16384, 16384, 10)
    pos_y_row.set_title("Позиция по Y (логическая)")
    auto_pos_btn = Gtk.Button(label="Авто", valign=Gtk.Align.CENTER)
    pos_y_row.add_suffix(auto_pos_btn)
    cfg_group.add(pos_y_row)

    vrr_row = Adw.ComboRow(title="Адаптивная синхронизация (VRR / FreeSync)")
    vrr_row.set_model(Gtk.StringList.new([lbl for _, lbl in VRR_MODES]))
    cfg_group.add(vrr_row)

    apply_row = Adw.ActionRow(
        title="Применить настройки дисплея",
        subtitle="Применяет с 15-секундной проверкой и сохраняет",
    )
    apply_btn = Gtk.Button(label="Применить", valign=Gtk.Align.CENTER)
    apply_btn.add_css_class("suggested-action")
    apply_row.add_suffix(apply_btn)
    cfg_group.add(apply_row)

    cur_res_list: list[str] = []
    cur_hz_list: list[str] = []

    def _cur_out() -> dict | None:
        idx = out_row.get_selected()
        return outputs[idx] if 0 <= idx < len(outputs) else None

    def _populate_hz_for_res(o: dict, res: str):
        cur_hz_list.clear()
        pretty_hz: list[str] = []
        for r, hz, pref in o["modes"]:
            if r == res and hz not in cur_hz_list:
                cur_hz_list.append(hz)
                tag = " ★" if pref else ""
                try:
                    pretty_hz.append(f"{float(hz):.2f} Гц{tag}")
                except ValueError:
                    pretty_hz.append(hz + tag)
        if not cur_hz_list:
            cur_hz_list.append(o["current_hz"])
            pretty_hz.append(f"{o['current_hz']} Гц")
        hz_row.set_model(Gtk.StringList.new(pretty_hz))
        if o["current_hz"] in cur_hz_list:
            hz_row.set_selected(cur_hz_list.index(o["current_hz"]))
        else:
            hz_row.set_selected(0)

    def _sync_controls(*_):
        o = _cur_out()
        if not o:
            return
        updating[0] = True
        canvas.selected_idx = out_row.get_selected()
        canvas.queue_draw()

        enable_row.set_active(bool(o["enabled"]))
        primary_row.set_active(bool(o.get("primary")))
        primary_row.set_sensitive(bool(o["enabled"]))

        # Уникальные разрешения по убыванию площади
        seen_r: list[str] = []
        for r, _hz, _p in o["modes"]:
            if r not in seen_r:
                seen_r.append(r)
        if o["current_res"] and o["current_res"] not in seen_r:
            seen_r.insert(0, o["current_res"])
        cur_res_list.clear()
        cur_res_list.extend(seen_r or ["1920x1080"])
        res_row.set_model(Gtk.StringList.new([r.replace("x", " × ") for r in cur_res_list]))
        r_idx = cur_res_list.index(o["current_res"]) if o["current_res"] in cur_res_list else 0
        res_row.set_selected(r_idx)

        _populate_hz_for_res(o, cur_res_list[r_idx])

        scale_spin.set_value(float(o["scale"]))
        _highlight_scale_chips(float(o["scale"]))
        tr_idx = next((i for i, (k, _) in enumerate(TRANSFORMS) if k == o["transform"]), 0)
        trans_row.set_selected(tr_idx)
        pos_x_row.set_value(int(o["x"]))
        pos_y_row.set_value(int(o["y"]))
        vrr_row.set_sensitive(bool(o["vrr_supported"]))
        vrr_idx = next((i for i, (k, _) in enumerate(VRR_MODES) if k == o["vrr_mode"]), 0)
        vrr_row.set_selected(vrr_idx)
        updating[0] = False

    def _on_res_selected(*_):
        if updating[0]:
            return
        o = _cur_out()
        if not o or not cur_res_list:
            return
        updating[0] = True
        res = cur_res_list[res_row.get_selected()]
        o["current_res"] = res
        _populate_hz_for_res(o, res)
        o["current_hz"] = cur_hz_list[hz_row.get_selected()]
        o["logical_w"], o["logical_h"] = _logical_size_for(res, o["scale"], o["transform"])
        canvas.queue_draw()
        updating[0] = False

    def _on_live_field(*_):
        if updating[0]:
            return
        o = _cur_out()
        if not o:
            return
        o["enabled"] = bool(enable_row.get_active())
        if not o["enabled"] and o.get("primary"):
            o["primary"] = False
            updating[0] = True
            primary_row.set_active(False)
            updating[0] = False
        primary_row.set_sensitive(bool(o["enabled"]))
        if cur_hz_list and 0 <= hz_row.get_selected() < len(cur_hz_list):
            o["current_hz"] = cur_hz_list[hz_row.get_selected()]
        o["scale"] = round(float(scale_spin.get_value()), 2)
        _highlight_scale_chips(o["scale"])
        o["transform"] = TRANSFORMS[trans_row.get_selected()][0]
        o["x"] = int(round(pos_x_row.get_value()))
        o["y"] = int(round(pos_y_row.get_value()))
        o["auto_pos"] = False
        o["vrr_mode"] = VRR_MODES[vrr_row.get_selected()][0] if o["vrr_supported"] else "off"
        o["logical_w"], o["logical_h"] = _logical_size_for(o["current_res"], o["scale"], o["transform"])
        canvas.queue_draw()

    def _apply_live_niri(out_snapshot: list[dict]):
        for o in out_snapshot:
            nm = o["name"]
            if not o["enabled"]:
                sp.run_cmd(["niri", "msg", "output", nm, "off"], timeout=2.0)
                continue
            sp.run_cmd(["niri", "msg", "output", nm, "on"], timeout=2.0)
            mode_s = f"{o['current_res']}@{o['current_hz']}"
            if o.get("custom_mode"):
                sp.run_cmd(["niri", "msg", "output", nm, "custom-mode", mode_s], timeout=2.0)
            else:
                sp.run_cmd(["niri", "msg", "output", nm, "mode", mode_s], timeout=2.0)
            rc_sc, _out_sc, err_sc = sp.run_cmd(["niri", "msg", "output", nm, "scale", f"{o['scale']:g}"], timeout=2.0)
            if rc_sc != 0:
                win.show_toast(f"Ошибка масштаба ({nm}): {(err_sc or 'не удалось применить')[:80]}")
            sp.run_cmd(["niri", "msg", "output", nm, "transform", o["transform"]], timeout=2.0)
            if o.get("auto_pos"):
                sp.run_cmd(["niri", "msg", "output", nm, "position", "auto"], timeout=2.0)
            else:
                sp.run_cmd(["niri", "msg", "output", nm, "position", "set", "--", str(int(o["x"])), str(int(o["y"]))], timeout=2.0)
            if o["vrr_supported"]:
                if o["vrr_mode"] == "on-demand":
                    sp.run_cmd(["niri", "msg", "output", nm, "vrr", "--on-demand", "on"], timeout=2.0)
                else:
                    sp.run_cmd(["niri", "msg", "output", nm, "vrr", "on" if o["vrr_mode"] == "on" else "off"], timeout=2.0)
        # Переоткрываем bar в Eww после изменения масштаба/разрешения, чтобы wlr-layer-shell пересчитал ширину
        sp.spawn_bg(["bash", "-c", "sleep 0.35 && python3 ~/.config/eww/scripts/bar-fit.py --sync-monitor --reopen"])

    def _on_apply_clicked(*_):
        if not outputs:
            return
        for sp_row in (scale_spin, pos_x_row, pos_y_row):
            try:
                sp_row.update()
            except AttributeError:
                pass
        _on_live_field()
        if not any(o["enabled"] for o in outputs):
            win.show_toast("Нельзя отключить все экраны одновременно!")
            return
        prev_snapshot = parse_niri_outputs_full()
        _normalize_output_positions(outputs)
        _sync_controls()
        _apply_live_niri(outputs)

        def _keep():
            ok, msg = save_outputs_to_settings_kdl(st, outputs)
            if ok:
                _apply_live_niri(outputs)
                _sync_controls()
            win.show_toast("Настройки дисплеев сохранены" if ok else f"Ошибка KDL: {msg[:80]}")

        def _revert():
            _apply_live_niri(prev_snapshot)
            outputs.clear()
            outputs.extend(prev_snapshot)
            canvas.outputs = outputs
            _sync_controls()
            win.show_toast("Возвращены предыдущие настройки экрана")

        dlg = DisplayConfirmDialog(win, _keep, _revert)
        dlg.present()

    def _on_projection_mode(mode: str):
        if mode == "duplicate" and not shutil.which("wl-mirror"):
            win.show_toast("Для дублирования экрана установите wl-mirror: sudo pacman -S wl-mirror")
            return
        ok_plan, msg_plan, planned = compute_display_mode_plan(mode, outputs)
        if not ok_plan:
            win.show_toast(msg_plan)
            return
        prev_snapshot = parse_niri_outputs_full()
        stop_wl_mirror()
        outputs.clear()
        outputs.extend(planned)
        canvas.outputs = outputs
        _sync_controls()
        _apply_live_niri(outputs)

        def _after_keep():
            ok_s, msg_s = save_outputs_to_settings_kdl(st, outputs)
            if ok_s:
                _apply_live_niri(outputs)
                if mode == "duplicate":
                    bi, exts = classify_outputs_for_mode(outputs)
                    if bi is not None and exts:
                        ok_m, msg_m = start_wl_mirror(bi["name"], exts[0]["name"])
                        if not ok_m:
                            win.show_toast(msg_m)
                            return
                _sync_controls()
                win.show_toast("Режим отображения сохранён")
            else:
                win.show_toast(f"Ошибка KDL: {msg_s[:80]}")

        def _after_revert():
            stop_wl_mirror()
            _apply_live_niri(prev_snapshot)
            outputs.clear()
            outputs.extend(prev_snapshot)
            canvas.outputs = outputs
            _sync_controls()
            win.show_toast("Возвращены предыдущие настройки экрана")

        dlg = DisplayConfirmDialog(win, _after_keep, _after_revert)
        dlg.present()

    btn_internal.connect("clicked", lambda *_: _on_projection_mode("internal"))
    btn_extend.connect("clicked", lambda *_: _on_projection_mode("extend"))
    btn_external.connect("clicked", lambda *_: _on_projection_mode("external"))
    btn_duplicate.connect("clicked", lambda *_: _on_projection_mode("duplicate"))

    def _on_custom_mode(*_):
        o = _cur_out()
        raw = custom_mode_row.get_text().strip()
        if not o or "@" not in raw or "x" not in raw:
            win.show_toast("Формат режима: 1920x1080@144")
            return
        res, hz = raw.split("@", 1)
        o["current_res"] = res.strip()
        o["current_hz"] = hz.strip()
        o["custom_mode"] = True
        _on_apply_clicked()

    def _on_rescan(*_):
        fresh = parse_niri_outputs_full()
        outputs.clear()
        outputs.extend(fresh)
        canvas.outputs = outputs
        out_row.set_model(Gtk.StringList.new([f"{o['name']} · {o['desc'][:32]}" for o in outputs] or ["eDP-1"]))
        _sync_controls()

    def _on_primary_toggled(*_):
        if updating[0]:
            return
        o = _cur_out()
        if not o or not o.get("enabled", True):
            return
        new_primary = o["name"] if primary_row.get_active() else ""
        ok, msg = apply_primary_output(new_primary, st, outputs)
        canvas.queue_draw()
        if ok:
            win.show_toast(
                f"Основной дисплей: {new_primary}" if new_primary else i18n.tr("Основной дисплей: авто")
            )
        else:
            win.show_toast(f"Ошибка KDL: {msg[:80]}")

    _sync_controls()
    for _preset, _btn in scale_chip_btns:
        _btn.connect("clicked", lambda _b, v=_preset: (scale_spin.set_value(v), _on_live_field()))
    out_row.connect("notify::selected", _sync_controls)
    res_row.connect("notify::selected", _on_res_selected)
    hz_row.connect("notify::selected", _on_live_field)
    enable_row.connect("notify::active", _on_live_field)
    primary_row.connect("notify::active", _on_primary_toggled)
    scale_spin.connect("notify::value", _on_live_field)
    trans_row.connect("notify::selected", _on_live_field)
    pos_x_row.connect("notify::value", _on_live_field)
    pos_y_row.connect("notify::value", _on_live_field)
    vrr_row.connect("notify::selected", _on_live_field)
    auto_pos_btn.connect("clicked", lambda *_: (_cur_out().__setitem__("auto_pos", True) if _cur_out() else None, win.show_toast("Включена автопозиция для экрана")))
    custom_btn.connect("clicked", _on_custom_mode)
    apply_btn.connect("clicked", _on_apply_clicked)
    apply_canvas_btn.connect("clicked", _on_apply_clicked)
    rescan_btn.connect("clicked", _on_rescan)

    # 3. Яркость и ночной свет
    light_group = Adw.PreferencesGroup(title="Яркость и ночной свет")
    page.add(light_group)

    _, cur_br_s, _ = sp.run_cmd([str(sp.EWW_SCRIPTS / "brightness.sh")], timeout=1.5)
    try:
        cur_br = max(1, min(100, int(cur_br_s)))
    except ValueError:
        cur_br = 50
    br_timer = [0]

    def _set_br(v: float):
        iv = max(1, min(100, int(round(v))))
        if br_timer[0]:
            GLib.source_remove(br_timer[0])
        br_timer[0] = GLib.timeout_add(60, lambda: (
            br_timer.__setitem__(0, 0),
            sp.run_cmd(["brightnessctl", "-q", "set", f"{iv}%"], timeout=1.5),
            sp.spawn_bg(["eww", "update", f"brightness_level={iv}"]),
            False,
        )[3])

    sp.make_slider_row(light_group, "Яркость подсветки", "Подсветка матрицы (%)", 1, 100, 1, cur_br, _set_br, fmt=lambda v: f"{int(round(v))}%")

    nl_modes = [("off", "Выкл"), ("on", "Включён (тёплый 4000K)"), ("auto", "Авто по закату (21:00–07:00)")]
    _, cur_nl, _ = sp.run_cmd([str(sp.EWW_SCRIPTS / "night-light.sh"), "status"], timeout=1.5)
    cur_nl = (cur_nl or "off").strip()
    nl_cur = [cur_nl]
    nl_row = Adw.ComboRow(title="Ночной свет (wlsunset)", subtitle="Снижает нагрузку на глаза вечером · Mod+Alt+N")
    nl_row.set_model(Gtk.StringList.new([lbl for _, lbl in nl_modes]))
    nl_row.set_selected(next((i for i, (k, _) in enumerate(nl_modes) if k == cur_nl), 0))

    def _on_nl_changed(r, _p):
        if i18n.SUPPRESS_SIGNALS:
            return
        idx = r.get_selected()
        if not (0 <= idx < len(nl_modes)):
            return
        mode, lbl = nl_modes[idx]
        if mode == nl_cur[0]:
            return
        nl_cur[0] = mode
        sp.spawn_bg([str(sp.EWW_SCRIPTS / "night-light.sh"), mode])
        win.show_toast(f"Ночной свет: {lbl}")

    nl_row.connect("notify::selected", _on_nl_changed)
    light_group.add(nl_row)
    return page


# ===================================================== 2. ПРИЛОЖЕНИЯ И ПАМЯТЬ
def _load_desktop_icons() -> dict[str, str]:
    """Сопоставляет имя бинарника/пакета с иконкой из .desktop файлов."""
    mapping: dict[str, str] = {}
    dirs = [Path("/usr/share/applications"), HOME / ".local/share/applications", Path("/var/lib/flatpak/exports/share/applications")]
    for d in dirs:
        if not d.is_dir():
            continue
        for fp in d.glob("*.desktop"):
            try:
                cp = configparser.ConfigParser(interpolation=None, strict=False)
                cp.read(fp, encoding="utf-8")
                if "Desktop Entry" not in cp:
                    continue
                sec = cp["Desktop Entry"]
                icon = sec.get("Icon", "").strip()
                if not icon:
                    continue
                stem = fp.stem.lower()
                mapping.setdefault(stem, icon)
                ex = sec.get("Exec", "").strip().split()
                if ex:
                    bin_name = os.path.basename(ex[0].strip('"')).lower()
                    mapping.setdefault(bin_name, icon)
            except Exception:
                pass
    return mapping


def _scan_packages() -> tuple[list[dict], int, list[str]]:
    """Мгновенно читает базу /var/lib/pacman/local/*/desc + flatpak."""
    icons = _load_desktop_icons()
    pkgs: list[dict] = []
    total_bytes = 0
    local_db = Path("/var/lib/pacman/local")
    if local_db.is_dir():
        for entry in local_db.iterdir():
            desc_f = entry / "desc"
            if not desc_f.is_file():
                continue
            try:
                raw = desc_f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fields: dict[str, str] = {}
            cur_k = ""
            buf: list[str] = []
            for ln in raw.splitlines():
                s = ln.strip()
                if s.startswith("%") and s.endswith("%"):
                    if cur_k:
                        fields[cur_k] = "\n".join(buf).strip()
                    cur_k = s.strip("%")
                    buf = []
                elif cur_k:
                    buf.append(ln)
            if cur_k:
                fields[cur_k] = "\n".join(buf).strip()

            name = fields.get("NAME", "")
            if not name:
                continue
            try:
                sz = int(fields.get("SIZE", "0"))
            except ValueError:
                sz = 0
            total_bytes += sz
            explicit = fields.get("REASON", "0") != "1"
            ico = icons.get(name.lower()) or icons.get(name.split("-")[0].lower()) or "package-x-generic-symbolic"
            pkgs.append({
                "id": name,
                "name": name,
                "version": fields.get("VERSION", ""),
                "desc": fields.get("DESC", ""),
                "size": sz,
                "explicit": explicit,
                "source": "pacman",
                "icon": ico,
            })

    # Flatpak приложения
    if shutil.which("flatpak"):
        rc, out, _ = sp.run_cmd(["flatpak", "list", "--app", "--columns=application,name,version,size"], timeout=3.0)
        if rc == 0 and out:
            for ln in out.splitlines():
                parts = ln.split("\t")
                if len(parts) >= 2:
                    app_id = parts[0].strip()
                    nm = parts[1].strip() or app_id
                    ver = parts[2].strip() if len(parts) > 2 else ""
                    sz_s = parts[3].strip() if len(parts) > 3 else ""
                    sz_b = 0
                    m = re.search(r"([\d.,]+)\s*([KMGTP]?B)", sz_s, re.IGNORECASE)
                    if m:
                        val = float(m.group(1).replace(",", "."))
                        mult = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}.get(m.group(2).upper(), 1024**2)
                        sz_b = int(val * mult)
                    pkgs.append({
                        "id": app_id,
                        "name": f"{nm} (Flatpak)",
                        "version": ver,
                        "desc": app_id,
                        "size": sz_b,
                        "explicit": True,
                        "source": "flatpak",
                        "icon": icons.get(app_id.lower(), "package-x-generic-symbolic"),
                    })

    _, orph_out, _ = sp.run_cmd(["pacman", "-Qdtq"], timeout=2.0)
    orphans = [x.strip() for x in orph_out.splitlines() if x.strip()]
    return pkgs, total_bytes, orphans


def build_apps_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Приложения и память", icon_name="system-software-install-symbolic")

    disk_group = Adw.PreferencesGroup(title="Дисковое пространство и очистка")
    page.add(disk_group)

    # Диск /
    du = shutil.disk_usage("/")
    used_pct = (du.used / max(1, du.total))
    disk_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    disk_card.add_css_class("theme-card")
    d_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    d_title = Gtk.Label(label="Системный раздел (/)", xalign=0.0, hexpand=True)
    d_title.add_css_class("theme-title")
    d_stat = Gtk.Label(label=f"Занято {_fmt_bytes(du.used)} из {_fmt_bytes(du.total)} · свободно {_fmt_bytes(du.free)}")
    d_stat.add_css_class("theme-sub")
    d_top.append(d_title)
    d_top.append(d_stat)
    pbar = Gtk.ProgressBar(fraction=min(1.0, used_pct))
    disk_card.append(d_top)
    disk_card.append(pbar)
    disk_group.add(disk_card)

    summary_row = Adw.ActionRow(title="Установленные пакеты", subtitle="Подсчёт занятого места…")
    disk_group.add(summary_row)

    cache_row = Adw.ActionRow(title="Кэш пакетов Pacman", subtitle="/var/cache/pacman/pkg · подсчёт…")
    btn_cache = Gtk.Button(label="Очистить", valign=Gtk.Align.CENTER)
    cache_row.add_suffix(btn_cache)
    disk_group.add(cache_row)

    orph_row = Adw.ActionRow(title="Осиротевшие зависимости", subtitle="Неиспользуемые пакеты · подсчёт…")
    btn_orph = Gtk.Button(label="Удалить", valign=Gtk.Align.CENTER)
    orph_row.add_suffix(btn_orph)
    disk_group.add(orph_row)

    trash_row = Adw.ActionRow(title="Корзина пользователя", subtitle="~/.local/share/Trash · подсчёт…")
    btn_trash = Gtk.Button(label="Очистить", valign=Gtk.Align.CENTER)
    trash_row.add_suffix(btn_trash)
    disk_group.add(trash_row)

    USER_SAFE_CACHES = ("uv", "yay", "paru", "pip", "go-build", "winetricks", "npm")
    ucache_row = Adw.ActionRow(title="Кэши сборок и пакетов (~/.cache)", subtitle="uv, yay, paru, pip, go-build · подсчёт…")
    btn_ucache = Gtk.Button(label="Очистить", valign=Gtk.Align.CENTER)
    ucache_row.add_suffix(btn_ucache)
    disk_group.add(ucache_row)

    # Список приложений
    apps_group = Adw.PreferencesGroup(title="Установленные приложения и пакеты")
    page.add(apps_group)

    ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    search = Gtk.SearchEntry(hexpand=True, placeholder_text="Поиск приложения или пакета…")
    flt_dd = Gtk.DropDown.new_from_strings(["Программы (явные)", "Все пакеты", "Flatpak"])
    sort_dd = Gtk.DropDown.new_from_strings(["По размеру ↓", "По имени А–Я"])
    ctrl_box.append(search)
    ctrl_box.append(flt_dd)
    ctrl_box.append(sort_dd)
    apps_group.add(ctrl_box)

    list_group = Adw.PreferencesGroup()
    page.add(list_group)

    more_btn = Gtk.Button(label="Показать ещё (+100)", halign=Gtk.Align.CENTER)
    more_btn.set_visible(False)
    page_limit = [100]
    all_pkgs: list[dict] = []
    orphan_list: list[str] = []
    rendered_rows: list[Gtk.Widget] = []

    def _render_rows(*_):
        for r in rendered_rows:
            list_group.remove(r)
        rendered_rows.clear()

        q = search.get_text().strip().lower()
        f_mode = flt_dd.get_selected()
        s_mode = sort_dd.get_selected()

        filtered: list[dict] = []
        shown_bytes = 0
        for p in all_pkgs:
            if f_mode == 0 and not p["explicit"]:
                continue
            if f_mode == 2 and p["source"] != "flatpak":
                continue
            if q and q not in p["name"].lower() and q not in p["desc"].lower():
                continue
            filtered.append(p)
            shown_bytes += p["size"]

        if s_mode == 0:
            filtered.sort(key=lambda x: x["size"], reverse=True)
        else:
            filtered.sort(key=lambda x: x["name"].lower())

        list_group.set_title(i18n.tr(f"Найдено пакетов: {len(filtered)} · {_fmt_bytes(shown_bytes)}"))

        slice_items = filtered[:page_limit[0]]
        for it in slice_items:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(f"{it['name']}  {it['version']}".strip())
            row.set_subtitle(it["desc"])
            ico = Gtk.Image.new_from_icon_name(it["icon"])
            ico.set_pixel_size(24)
            row.add_prefix(ico)

            suf = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
            sz_lbl = Gtk.Label(label=_fmt_bytes(it["size"]))
            sz_lbl.add_css_class("keycap-badge")
            suf.append(sz_lbl)

            rm_b = Gtk.Button(label=i18n.tr("Удалить"))
            rm_b.add_css_class("destructive-action")
            rm_b.connect("clicked", lambda _b, pkg=it: _confirm_remove(pkg))
            suf.append(rm_b)

            row.add_suffix(suf)
            list_group.add(row)
            rendered_rows.append(row)

        if len(filtered) > page_limit[0]:
            more_btn.set_visible(True)
            if more_btn.get_parent() is None:
                list_group.add(more_btn)
                rendered_rows.append(more_btn)
        else:
            more_btn.set_visible(False)

    def _confirm_remove(pkg: dict):
        dlg = Adw.Window(transient_for=win, modal=True, title=i18n.tr("Удаление приложения"))
        dlg.set_default_size(400, 190)
        vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        vb.set_margin_top(18)
        vb.set_margin_bottom(18)
        vb.set_margin_start(18)
        vb.set_margin_end(18)
        t = Gtk.Label(label=f"Удалить «{pkg['name']}» ({_fmt_bytes(pkg['size'])})?", xalign=0.0, wrap=True)
        t.add_css_class("theme-title")
        s = Gtk.Label(label="Пакет и его ненужные зависимости будут удалены из системы.", xalign=0.0, wrap=True)
        s.add_css_class("theme-sub")
        hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cb = Gtk.Button(label=i18n.tr("Отмена"))
        cb.connect("clicked", lambda *_: dlg.close())
        okb = Gtk.Button(label=i18n.tr("Удалить"))
        okb.add_css_class("destructive-action")

        def _do_rm(*_):
            dlg.close()
            win.show_toast(f"Удаление {pkg['id']}…")

            def _w():
                if pkg["source"] == "flatpak":
                    rc, _, err = sp.run_cmd(["flatpak", "uninstall", "-y", pkg["id"]], timeout=120.0)
                    ok = rc == 0
                else:
                    ok, err = sp.run_privileged_helper(["pkg-remove", str(pkg["id"])], timeout=120.0)
                GLib.idle_add(_after_action, ok, f"Удалено: {pkg['name']}" if ok else f"Ошибка удаления: {err[:80]}")

            threading.Thread(target=_w, daemon=True).start()

        okb.connect("clicked", _do_rm)
        hb.append(cb)
        hb.append(okb)
        vb.append(t)
        vb.append(s)
        vb.append(hb)
        dlg.set_content(vb)
        dlg.present()

    def _after_action(ok: bool, msg: str) -> bool:
        win.show_toast(msg)
        if ok:
            _reload_all_async()
        return False

    def _reload_all_async():
        def _w():
            pkgs, tot_b, orphans = _scan_packages()
            cache_b = _dir_size_fast(Path("/var/cache/pacman/pkg"))
            trash_b = _dir_size_fast(HOME / ".local/share/Trash")
            ucache_b = sum(_dir_size_fast(HOME / ".cache" / d) for d in USER_SAFE_CACHES)
            du_now = shutil.disk_usage("/")

            def _apply():
                all_pkgs.clear()
                all_pkgs.extend(pkgs)
                orphan_list.clear()
                orphan_list.extend(orphans)
                d_stat.set_label(i18n.tr(f"Занято {_fmt_bytes(du_now.used)} из {_fmt_bytes(du_now.total)} · свободно {_fmt_bytes(du_now.free)}"))
                pbar.set_fraction(min(1.0, (du_now.used / du_now.total) if du_now.total else 0.0))
                summary_row.set_subtitle(i18n.tr(f"Всего в системе: {len(pkgs)} пакетов · суммарный вес {_fmt_bytes(tot_b)}"))
                cache_row.set_subtitle(i18n.tr(f"/var/cache/pacman/pkg · {_fmt_bytes(cache_b)}"))
                orph_row.set_subtitle(i18n.tr(
                    f"Неиспользуемых пакетов: {len(orphans)} ({', '.join(orphans[:4])}{'…' if len(orphans) > 4 else ''})"
                    if orphans else "Осиротевших зависимостей нет"
                ))
                trash_row.set_subtitle(i18n.tr(f"~/.local/share/Trash · {_fmt_bytes(trash_b)}"))
                ucache_row.set_subtitle(i18n.tr(f"uv, yay, paru, pip, go-build · {_fmt_bytes(ucache_b)}"))
                btn_orph.set_sensitive(len(orphans) > 0)
                btn_trash.set_sensitive(trash_b > 0)
                btn_ucache.set_sensitive(ucache_b > 0)
                _render_rows()
                return False

            GLib.idle_add(_apply)
        threading.Thread(target=_w, daemon=True).start()

    btn_cache.connect("clicked", lambda *_: threading.Thread(
        target=lambda: GLib.idle_add(_after_action, *(
            lambda ok, err: (ok, "Кэш пакетов очищен" if ok else f"Ошибка: {err[:70]}")
        )(*sp.run_privileged_helper(["pkg-clean-cache"], timeout=120.0))),
        daemon=True,
    ).start())

    btn_orph.connect("clicked", lambda *_: threading.Thread(
        target=lambda: GLib.idle_add(_after_action, *(
            lambda ok, err: (ok, "Осиротевшие пакеты удалены" if ok else f"Ошибка: {err[:70]}")
        )(*sp.run_privileged_helper(["pkg-remove-orphans"], timeout=180.0))),
        daemon=True,
    ).start())

    def _empty_trash(*_):
        tr_dir = HOME / ".local/share/Trash"
        for sub in ("files", "info"):
            p = tr_dir / sub
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
                p.mkdir(parents=True, exist_ok=True)
        _after_action(True, "Корзина очищена")

    btn_trash.connect("clicked", _empty_trash)

    def _clean_user_caches(*_):
        btn_ucache.set_sensitive(False)
        win.show_toast("Очистка кэшей ~/.cache…")

        def _w():
            for d in USER_SAFE_CACHES:
                p = HOME / ".cache" / d
                if p.exists():
                    shutil.rmtree(p, ignore_errors=True)
            GLib.idle_add(_after_action, True, "Кэши сборок и пакетов очищены")

        threading.Thread(target=_w, daemon=True).start()

    btn_ucache.connect("clicked", _clean_user_caches)
    more_btn.connect("clicked", lambda *_: (page_limit.__setitem__(0, page_limit[0] + 100), _render_rows()))
    search.connect("search-changed", lambda *_: (page_limit.__setitem__(0, 100), _render_rows()))
    flt_dd.connect("notify::selected", lambda *_: (page_limit.__setitem__(0, 100), _render_rows()))
    sort_dd.connect("notify::selected", lambda *_: _render_rows())

    _reload_all_async()
    return page


# ===================================================== 3. БРАНДМАУЭР И СЕТЬ
FW_PRESETS = [
    ("ssh", "SSH-сервер (22/tcp)", "Удалённый доступ по SSH", ["tcp dport 22 accept"]),
    ("localsend", "LocalSend (53317/tcp+udp)", "Передача файлов в локальной сети", ["tcp dport 53317 accept", "udp dport 53317 accept"]),
    ("kdeconnect", "KDE Connect (1714–1764)", "Синхронизация со смартфоном", ["tcp dport 1714-1764 accept", "udp dport 1714-1764 accept"]),
    ("webdev", "Веб и разработка (80, 443, 3000, 5173, 8000, 8080)", "Локальные серверы и веб-приложения", ["tcp dport { 80, 443, 3000, 5173, 8000, 8080 } accept"]),
    ("samba", "Samba / Общие папки (445/tcp)", "Доступ к сетевым папкам Windows/SMB", ["tcp dport 445 accept"]),
]


def _load_fw_state() -> dict:
    d = {"enabled": False, "presets": ["localsend", "kdeconnect"], "custom_ports": ""}
    if FW_STATE_PATH.is_file():
        try:
            d.update(json.loads(FW_STATE_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    else:
        rc, _, _ = sp.run_cmd(["nft", "list", "table", "inet", "niri_ascii_fw"], timeout=1.5)
        d["enabled"] = (rc == 0) or Path("/etc/nftables.d/niri-ascii-fw.nft").is_file()
    return d


def _build_nftables_conf(fw: dict) -> str:
    rules = [
        "#!/usr/bin/nft -f",
        "# Сгенерировано Центром настроек (Theme Hub) — изолированная таблица",
        "# Не использует flush ruleset и не трогает правила Docker, libvirt и VPN.",
        "table inet niri_ascii_fw",
        "delete table inet niri_ascii_fw",
        "",
        "table inet niri_ascii_fw {",
        "  chain input {",
        "    type filter hook input priority filter; policy drop;",
        "    ct state invalid drop",
        "    ct state { established, related } accept",
        "    iifname \"lo\" accept",
        "    ip protocol icmp accept",
        "    ip6 nexthdr ipv6-icmp accept",
        "    udp dport 546 accept",
        "    udp dport mdns accept",
    ]
    enabled_set = set(fw.get("presets") or [])
    for key, _t, _s, rlist in FW_PRESETS:
        if key in enabled_set:
            for r in rlist:
                rules.append(f"    {r}")

    for tok in re.split(r"[,\s]+", str(fw.get("custom_ports", "")).strip()):
        if not tok:
            continue
        m = re.match(r"^(\d{1,5})(?:-(\d{1,5}))?(?:/(tcp|udp))?$", tok.lower())
        if not m:
            continue
        p1 = int(m.group(1))
        p2 = int(m.group(2)) if m.group(2) else p1
        if not (1 <= p1 <= 65535 and 1 <= p2 <= 65535 and p1 <= p2):
            continue
        proto = m.group(3) or "tcp"
        spec = f"{p1}-{p2}" if m.group(2) else str(p1)
        rules.append(f"    {proto} dport {spec} accept")

    rules.extend([
        "  }",
        "  chain output {",
        "    type filter hook output priority filter; policy accept;",
        "  }",
        "}",
        "",
    ])
    return "\n".join(rules)


def _list_listening_ports() -> list[tuple[str, str, str]]:
    _, out, _ = sp.run_cmd(["ss", "-tulnp"], timeout=2.0)
    res: list[tuple[str, str, str]] = []
    for ln in out.splitlines()[1:]:
        cols = ln.split()
        if len(cols) < 5:
            continue
        proto = cols[0].upper()
        local_addr = cols[4]
        proc = ""
        pm = re.search(r'users:\(\("([^"]+)"', ln)
        if pm:
            proc = pm.group(1)
        res.append((proto, local_addr, proc or "системный процесс"))
    return res


def build_firewall_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Брандмауэр и сеть", icon_name="security-high-symbolic")
    fw = _load_fw_state()

    top_group = Adw.PreferencesGroup(title="Межсетевой экран (nftables) и Portmaster")
    page.add(top_group)

    # Portmaster (если установлен)
    pm_rc, pm_st, _ = sp.run_cmd(["systemctl", "is-active", "portmaster"], timeout=1.5)
    if pm_st in ("active", "inactive", "activating"):
        pm_row = Adw.ActionRow(
            title="Служба Portmaster",
            subtitle="Активен · контролирует соединения приложений" if pm_rc == 0 else "Остановлен",
        )
        pm_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        pm_bin = next((p for p in ("/opt/safing/portmaster/portmaster-start", "/usr/bin/portmaster") if os.path.exists(p)), None)
        if pm_bin:
            open_pm = Gtk.Button(label="Открыть")
            open_pm.connect("clicked", lambda *_: sp.spawn_bg([pm_bin, "app"] if "portmaster-start" in pm_bin else [pm_bin]))
            pm_box.append(open_pm)
        pm_active = [pm_rc == 0]
        toggle_pm = Gtk.Button(label="Остановить" if pm_active[0] else "Запустить")
        def _toggle_pm_clicked(_b):
            want_stop = pm_active[0]
            def _worker():
                ok, err = sp.run_privileged_helper(["service", "stop" if want_stop else "start", "portmaster"], timeout=45.0)
                def _ui():
                    if ok:
                        pm_active[0] = not want_stop
                        toggle_pm.set_label("Остановить" if pm_active[0] else "Запустить")
                        win.show_toast("Статус Portmaster обновлён")
                    else:
                        win.show_toast(f"Ошибка Portmaster: {(err or 'отменено')[:70]}")
                    return False
                GLib.idle_add(_ui)
            threading.Thread(target=_worker, daemon=True).start()
        toggle_pm.connect("clicked", _toggle_pm_clicked)
        pm_box.append(toggle_pm)
        pm_row.add_suffix(pm_box)
        top_group.add(pm_row)

    fw_sw = Adw.SwitchRow(
        title="Включить защиту входящих подключений",
        subtitle="Фильтр входящих портов (nftables)",
    )
    fw_sw.set_active(bool(fw.get("enabled", False)))
    fw_sw.connect("notify::active", lambda r, _: fw.__setitem__("enabled", bool(r.get_active())))
    top_group.add(fw_sw)

    # Пресеты портов
    rules_group = Adw.PreferencesGroup(title="Разрешённые входящие сервисы и порты")
    page.add(rules_group)

    cur_set = set(fw.get("presets") or [])
    for key, title, sub, _r in FW_PRESETS:
        sw = Adw.SwitchRow(title=title, subtitle=sub)
        sw.set_active(key in cur_set)

        def _toggle(r, _, k=key):
            s = set(fw.get("presets") or [])
            if r.get_active():
                s.add(k)
            else:
                s.discard(k)
            fw["presets"] = sorted(s)

        sw.connect("notify::active", _toggle)
        rules_group.add(sw)

    custom_p = Adw.EntryRow(title="Дополнительные порты (например: 25565/tcp, 7777/udp)")
    custom_p.set_text(str(fw.get("custom_ports", "")))
    custom_p.connect("changed", lambda r: fw.__setitem__("custom_ports", r.get_text()))
    rules_group.add(custom_p)

    apply_fw_row = Adw.ActionRow(title="Применить правила брандмауэра", subtitle="Сохраняет правила и обновляет nftables")
    apply_fw_btn = Gtk.Button(label="Применить", valign=Gtk.Align.CENTER)
    apply_fw_btn.add_css_class("suggested-action")

    def _apply_fw(*_):
        sp.atomic_write(FW_STATE_PATH, json.dumps(fw, ensure_ascii=False, indent=2) + "\n")

        def _w():
            if fw.get("enabled"):
                argv = ["firewall-apply"]
                for preset in (fw.get("presets") or []):
                    argv.extend(["--preset", str(preset)])
                cports = str(fw.get("custom_ports", "")).strip()
                if cports:
                    argv.extend(["--custom-ports", cports])
                ok, err = sp.run_privileged_helper(argv, timeout=45.0)
            else:
                ok, err = sp.run_privileged_helper(["firewall-disable"], timeout=45.0)
            GLib.idle_add(win.show_toast, "Правила брандмауэра применены" if ok else f"Ошибка: {err[:80]}")

        threading.Thread(target=_w, daemon=True).start()

    apply_fw_btn.connect("clicked", _apply_fw)
    apply_fw_row.add_suffix(apply_fw_btn)
    rules_group.add(apply_fw_row)

    # Открытые порты
    ports_group = Adw.PreferencesGroup(title="Открытые сетевые порты сейчас (ss)")
    page.add(ports_group)
    ref_ports_btn = Gtk.Button(label="Обновить", halign=Gtk.Align.END)
    ports_group.set_header_suffix(ref_ports_btn)
    port_rows: list[Gtk.Widget] = []

    def _refresh_ports(*_):
        for r in port_rows:
            ports_group.remove(r)
        port_rows.clear()
        items = _list_listening_ports()
        ports_group.set_title(i18n.tr(f"Открытые порты ({len(items)})"))
        for proto, addr, proc in items[:35]:
            r = Adw.ActionRow(title=addr, subtitle=proc)
            b = Gtk.Label(label=proto, valign=Gtk.Align.CENTER)
            b.add_css_class("keycap-badge")
            r.add_suffix(b)
            ports_group.add(r)
            port_rows.append(r)

    ref_ports_btn.connect("clicked", _refresh_ports)
    _refresh_ports()
    return page


# ===================================================== 4. АВТОЗАПУСК И О СИСТЕМЕ
def _collect_hw_summary() -> dict[str, str]:
    info = {"host": "Linux PC", "cpu": "—", "gpu": "—", "ram": "—", "kernel": os.uname().release, "niri": "—"}
    try:
        v = Path("/sys/devices/virtual/dmi/id/product_name").read_text().strip()
        if v:
            info["host"] = v
    except Exception:
        pass
    try:
        for ln in Path("/proc/cpuinfo").read_text().splitlines():
            if "model name" in ln:
                info["cpu"] = ln.split(":", 1)[1].strip()
                break
    except Exception:
        pass
    try:
        mem_kb = 0
        for ln in Path("/proc/meminfo").read_text().splitlines():
            if ln.startswith("MemTotal:"):
                mem_kb = int(ln.split()[1])
                break
        info["ram"] = _fmt_bytes(mem_kb * 1024)
    except Exception:
        pass
    _, lspci_out, _ = sp.run_cmd(["lspci"], timeout=2.0)
    gpus = []
    for ln in lspci_out.splitlines():
        if any(k in ln for k in ("VGA", "3D controller", "Display controller")):
            gpus.append(ln.split(": ", 1)[-1].strip())
    if gpus:
        info["gpu"] = "  +  ".join(gpus)
    _, niri_v, _ = sp.run_cmd(["niri", "--version"], timeout=1.5)
    if niri_v:
        info["niri"] = niri_v.splitlines()[0]
    return info


def _parse_autostart_lines() -> list[dict]:
    if not sp.NIRI_CFG.is_file():
        return []
    res: list[dict] = []
    for idx, ln in enumerate(sp.NIRI_CFG.read_text(encoding="utf-8").splitlines()):
        m = re.match(r"^(\s*)(//\s*)?(spawn(?:-sh)?-at-startup)\s+(.+)$", ln)
        if m:
            indent, commented, kind, rest = m.groups()
            # Пропускаем пример из комментария по умолчанию
            if "MyAwesomeShell" in rest or "swaybg" in rest:
                continue
            res.append({
                "line_idx": idx,
                "indent": indent,
                "enabled": not bool(commented),
                "kind": kind,
                "rest": rest.strip(),
            })
    return res


def build_about_startup_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Автозапуск и система", icon_name="computer-symbolic")

    # 1. Сводка о железе + бэкап конфигов
    hw_group = Adw.PreferencesGroup(title="Сводка о системе и резервная копия")
    page.add(hw_group)

    hw = _collect_hw_summary()
    summary_text = (
        f"Устройство: {hw['host']}\n"
        f"Процессор: {hw['cpu']}\n"
        f"Графика: {hw['gpu']}\n"
        f"Память: {hw['ram']}  ·  Ядро: {hw['kernel']}  ·  Niri: {hw['niri']}"
    )
    hw_row = Adw.ActionRow(title=hw["host"], subtitle=f"{hw['cpu']} · {hw['ram']} · {hw['kernel']}\n{hw['gpu']}")
    copy_btn = Gtk.Button(icon_name="edit-copy-symbolic", valign=Gtk.Align.CENTER)
    copy_btn.set_tooltip_text("Скопировать информацию о системе")
    copy_btn.connect("clicked", lambda *_: (
        Gdk.Display.get_default().get_clipboard().set(summary_text),
        win.show_toast("Сводка о системе скопирована в буфер"),
    ))
    hw_row.add_suffix(copy_btn)
    hw_group.add(hw_row)

    bak_row = Adw.ActionRow(
        title="Экспорт всех конфигов оформления (.zip)",
        subtitle="Архив всех конфигов рабочего стола",
    )
    bak_btn = Gtk.Button(label="Экспортировать .zip…", valign=Gtk.Align.CENTER)
    bak_btn.add_css_class("suggested-action")

    def _on_export_dotfiles(*_):
        fd = Gtk.FileDialog(title="Сохранить бэкап конфигов (.zip)")
        fd.set_initial_name(f"niri-eww-dotfiles-{time.strftime('%Y%m%d')}.zip")
        fd.save(win, None, _on_export_done)

    def _on_export_done(fd: Gtk.FileDialog, res):
        try:
            gf = fd.save_finish(res)
        except Exception:
            return
        if not gf or not gf.get_path():
            return
        dst = Path(gf.get_path())
        dirs = ("niri", "eww", "rofi", "swaync", "kitty", "theme-hub", "ascii-lock", "hypr")
        count = 0
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
            for dname in dirs:
                src_d = CFG / dname
                if not src_d.is_dir():
                    continue
                for root, subdirs, files in os.walk(src_d):
                    subdirs[:] = [s for s in subdirs if s != "__pycache__"]
                    for fn in files:
                        if fn.endswith((".pyc", ".so", ".o")):
                            continue
                        fp = Path(root) / fn
                        try:
                            if fp.is_symlink() and not fp.exists():
                                continue
                            if fp.stat().st_size > 15 * 1024 * 1024:
                                continue
                        except OSError:
                            continue
                        zf.write(fp, fp.relative_to(CFG))
                        count += 1
        win.show_toast(f"Архив сохранён ({count} файлов): {dst.name}")

    bak_btn.connect("clicked", _on_export_dotfiles)
    bak_row.add_suffix(bak_btn)
    hw_group.add(bak_row)

    dbg_row = Adw.ActionRow(
        title="Собрать отчёт об ошибке",
        subtitle="Ядро, lspci, мониторы и логи в один .txt (без VPN и паролей)",
    )
    dbg_btn = Gtk.Button(label="Собрать отчёт", valign=Gtk.Align.CENTER)

    def _on_debug_report(*_):
        dbg_btn.set_sensitive(False)
        win.show_toast("Сбор отчёта об ошибке…")

        def _w():
            script = HOME / ".local/bin/niri-debug-report"
            cmd = [str(script)] if script.is_file() else ["niri-debug-report"]
            rc, out, err = sp.run_cmd(cmd, timeout=20.0)
            path_str = out.splitlines()[-1].strip() if (rc == 0 and out) else ""

            def _done():
                dbg_btn.set_sensitive(True)
                if rc == 0 and path_str:
                    if shutil.which("wl-copy"):
                        subprocess.Popen(["wl-copy", path_str], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    win.show_toast(f"Отчёт сохранён (проверьте перед отправкой): {Path(path_str).name}")
                else:
                    win.show_toast(f"Ошибка отчёта: {(err or 'niri-debug-report не найден')[:70]}")
                return False

            GLib.idle_add(_done)

        threading.Thread(target=_w, daemon=True).start()

    dbg_btn.connect("clicked", _on_debug_report)
    dbg_row.add_suffix(dbg_btn)
    hw_group.add(dbg_row)

    if (CFG / "theme-hub" / "repo_builder.py").is_file():
        gh_row = Adw.ActionRow(
            title="Собрать готовый GitHub-репозиторий",
            subtitle="Чистые конфиги, install.sh и README в ~/niri-ascii-dotfiles",
        )
        gh_btn = Gtk.Button(label="Собрать пакет", valign=Gtk.Align.CENTER)
        gh_btn.add_css_class("suggested-action")

        def _on_build_gh(*_):
            import repo_builder
            dst = HOME / "niri-ascii-dotfiles"
            cnt, out_p = repo_builder.build_github_repo(dst)
            win.show_toast(f"Репозиторий собран ({cnt} файлов): {out_p}")
            sp.open_directory(out_p)

        gh_btn.connect("clicked", _on_build_gh)
        gh_row.add_suffix(gh_btn)
        hw_group.add(gh_row)

    # 2. Автозапуск программ в Niri
    auto_group = Adw.PreferencesGroup(title="Автозапуск программ (Niri)")
    page.add(auto_group)

    add_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    cmd_entry = Gtk.Entry(hexpand=True, placeholder_text="Команда для запуска при входе (например: telegram-desktop)…")
    add_auto_btn = Gtk.Button(label="+ Добавить")
    add_auto_btn.add_css_class("suggested-action")
    add_box.append(cmd_entry)
    add_box.append(add_auto_btn)
    auto_group.add(add_box)

    auto_list_group = Adw.PreferencesGroup()
    page.add(auto_list_group)
    auto_rows: list[Gtk.Widget] = []

    def _rebuild_autostart():
        for r in auto_rows:
            auto_list_group.remove(r)
        auto_rows.clear()
        items = _parse_autostart_lines()
        auto_list_group.set_title(i18n.tr(f"Автозапуск при входе ({len(items)})"))
        for it in items:
            clean_lbl = it["rest"].strip('"')
            row = Adw.SwitchRow()
            row.set_use_markup(False)
            row.set_title(clean_lbl[:58])
            row.set_subtitle(it["kind"])
            row.set_active(it["enabled"])

            def _toggle(r, _, item=it):
                old = sp.NIRI_CFG.read_text(encoding="utf-8")
                lines = old.splitlines()
                prefix = "" if r.get_active() else "// "
                lines[item["line_idx"]] = f"{item['indent']}{prefix}{item['kind']} {item['rest']}"
                sp.atomic_write(sp.NIRI_CFG, "\n".join(lines) + "\n")
                ok, msg = sp.validate_niri()
                if not ok:
                    sp.atomic_write(sp.NIRI_CFG, old)
                    win.show_toast(f"Ошибка: {msg[:60]}")
                else:
                    sp.reload_niri()

            row.connect("notify::active", _toggle)
            del_b = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
            del_b.add_css_class("flat")

            def _del(_b, item=it):
                old = sp.NIRI_CFG.read_text(encoding="utf-8")
                lines = old.splitlines()
                del lines[item["line_idx"]]
                sp.atomic_write(sp.NIRI_CFG, "\n".join(lines) + "\n")
                if sp.validate_niri()[0]:
                    sp.reload_niri()
                    _rebuild_autostart()
                else:
                    sp.atomic_write(sp.NIRI_CFG, old)

            del_b.connect("clicked", _del)
            row.add_suffix(del_b)
            auto_list_group.add(row)
            auto_rows.append(row)

    def _add_autostart(*_):
        cmd = cmd_entry.get_text().strip()
        if not cmd:
            return
        old = sp.NIRI_CFG.read_text(encoding="utf-8")
        lines = old.splitlines()
        safe = cmd.replace('"', '\\"')
        new_ln = f'spawn-sh-at-startup "{safe}"'
        insert_idx = next((it["line_idx"] + 1 for it in reversed(_parse_autostart_lines())), len(lines))
        lines.insert(insert_idx, new_ln)
        sp.atomic_write(sp.NIRI_CFG, "\n".join(lines) + "\n")
        ok, msg = sp.validate_niri()
        if ok:
            cmd_entry.set_text("")
            sp.reload_niri()
            _rebuild_autostart()
            win.show_toast("Добавлено в автозапуск Niri")
        else:
            sp.atomic_write(sp.NIRI_CFG, old)
            win.show_toast(f"Ошибка Niri: {msg[:70]}")

    add_auto_btn.connect("clicked", _add_autostart)
    _rebuild_autostart()

    # 3. Службы
    svc_group = Adw.PreferencesGroup(title="Системные и пользовательские службы")
    page.add(svc_group)

    services = [
        ("pipewire.service", "PipeWire (Звуковой сервер)", True),
        ("wireplumber.service", "WirePlumber (Менеджер аудиосессий)", True),
        ("bluetooth.service", "Bluetooth (Системная служба)", False),
        ("greetd.service", "Greetd (Экран входа при загрузке)", False),
    ]
    for unit, label, is_user in services:
        base_cmd = ["systemctl", "--user"] if is_user else ["systemctl"]
        rc, st_s, _ = sp.run_cmd(base_cmd + ["is-active", unit], timeout=1.5)
        row = Adw.ActionRow(title=label, subtitle=f"{unit} · {'активна' if rc == 0 else st_s or 'неактивна'}")
        rst_b = Gtk.Button(label="Перезапустить", valign=Gtk.Align.CENTER)

        def _restart(_b, u=unit, usr=is_user, r=row):
            if usr:
                sp.run_cmd(["systemctl", "--user", "restart", u], timeout=4.0)
                rc2, s2, _ = sp.run_cmd(["systemctl", "--user", "is-active", u], timeout=1.5)
                r.set_subtitle(f"{u} · {'активна' if rc2 == 0 else s2}")
                win.show_toast(f"Перезапущено: {u}")
            else:
                def _sys_restart(unit=u):
                    ok, err = sp.run_privileged_helper(["service", "restart", unit], timeout=45.0)
                    msg = f"Перезапущено: {unit}" if ok else f"Ошибка перезапуска {unit}: {(err or 'отменено')[:60]}"
                    GLib.idle_add(win.show_toast, msg)
                threading.Thread(target=_sys_restart, daemon=True).start()

        rst_b.connect("clicked", _restart)
        row.add_suffix(rst_b)
        svc_group.add(row)

    return page


# ===================================================== 5. ПРИЛОЖЕНИЯ ПО УМОЛЧАНИЮ (MIME)
MIME_ROLES = [
    ("browser", "Веб-браузер", "Ссылки http / https и HTML-страницы",
     ["x-scheme-handler/http", "x-scheme-handler/https", "text/html"],
     ("WebBrowser",)),
    ("files", "Файловый менеджер", "Открытие папок и каталогов",
     ["inode/directory"],
     ("FileManager",)),
    ("video", "Видеоплеер", "Файлы MP4, MKV, WebM, AVI",
     ["video/mp4", "video/x-matroska", "video/webm", "video/x-msvideo"],
     ("Video", "Player")),
    ("audio", "Аудиоплеер", "Музыка MP3, FLAC, OGG, WAV",
     ["audio/mpeg", "audio/flac", "audio/ogg", "audio/x-wav"],
     ("Audio", "Music")),
    ("image", "Просмотр изображений", "Картинки PNG, JPEG, WebP, GIF",
     ["image/png", "image/jpeg", "image/webp", "image/gif"],
     ("Viewer", "RasterGraphics", "Photography")),
    ("pdf", "Документы PDF", "Чтение книг и PDF-документов",
     ["application/pdf"],
     ("Viewer", "Office")),
    ("editor", "Текстовый редактор", "Текстовые файлы и конфиги",
     ["text/plain"],
     ("TextEditor", "Development")),
]


def _scan_desktop_apps() -> list[dict]:
    apps: dict[str, dict] = {}
    dirs = [
        Path("/usr/share/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
        HOME / ".local/share/applications",
    ]
    for d in dirs:
        if not d.is_dir():
            continue
        for fp in sorted(d.glob("*.desktop")):
            try:
                cp = configparser.ConfigParser(interpolation=None, strict=False)
                cp.read(fp, encoding="utf-8")
                if "Desktop Entry" not in cp:
                    continue
                sec = cp["Desktop Entry"]
                if sec.get("NoDisplay", "").lower() == "true" or sec.get("Hidden", "").lower() == "true":
                    continue
                nm = sec.get("Name[ru]") or sec.get("Name") or fp.stem
                mimes = {m.strip().lower() for m in sec.get("MimeType", "").split(";") if m.strip()}
                cats = {c.strip() for c in sec.get("Categories", "").split(";") if c.strip()}
                apps[fp.name] = {
                    "desktop": fp.name,
                    "name": nm.strip(),
                    "mimes": mimes,
                    "cats": cats,
                }
            except Exception:
                pass
    return sorted(apps.values(), key=lambda x: x["name"].lower())


def build_default_apps_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Приложения по умолчанию", icon_name="preferences-desktop-default-applications-symbolic")
    grp = Adw.PreferencesGroup(
        title="Стандартные программы (xdg-mime)",
        description="Программы для ссылок, папок, медиа и файлов",
    )
    page.add(grp)

    apps = _scan_desktop_apps()

    for role_id, title, sub, mimes, cat_hints in MIME_ROLES:
        primary_mime = mimes[0]
        _, cur_desk, _ = sp.run_cmd(["xdg-mime", "query", "default", primary_mime], timeout=1.5)
        cur_desk = cur_desk.strip()

        cands: list[dict] = []
        for a in apps:
            if any(m in a["mimes"] for m in mimes) or any(c in a["cats"] for c in cat_hints) or a["desktop"] == cur_desk:
                cands.append(a)
        if not cands:
            continue

        row = Adw.ComboRow()
        row.set_use_markup(False)
        row.set_title(title)
        row.set_subtitle(sub)
        row.set_model(Gtk.StringList.new([f"{c['name']} ({c['desktop']})" for c in cands]))

        sel_i = next((i for i, c in enumerate(cands) if c["desktop"] == cur_desk), 0)
        row.set_selected(sel_i)

        def _on_pick(r, _pspec, cand_list=cands, m_list=mimes, rid=role_id, r_title=title):
            idx = r.get_selected()
            if not (0 <= idx < len(cand_list)):
                return
            desk = cand_list[idx]["desktop"]
            sp.run_cmd(["xdg-mime", "default", desk] + m_list, timeout=3.0)
            if rid == "browser" and shutil.which("xdg-settings"):
                sp.run_cmd(["xdg-settings", "set", "default-web-browser", desk], timeout=3.0)
            win.show_toast(f"{r_title}: {cand_list[idx]['name']}")

        row.connect("notify::selected", _on_pick)
        grp.add(row)

    return page


# ===================================================== 6. СНИМКИ И ЗАПИСЬ ЭКРАНА
CAPTURE_STATE_PATH = CFG / "theme-hub" / "capture-state.json"
RECORD_SCRIPT = CFG / "niri" / "screen-record.sh"


def _load_capture_state() -> dict:
    d = {
        "shot_dir": "~/Pictures/Screenshots",
        "save_to_disk": True,
        "video_dir": "~/Видео/Screencasts",
        "fps": 60,
        "audio": "off",
    }
    if sp.NIRI_CFG.is_file():
        txt = sp.NIRI_CFG.read_text(encoding="utf-8")
        if re.search(r"^\s*screenshot-path\s+null\b", txt, re.MULTILINE):
            d["save_to_disk"] = False
        m = re.search(r'^\s*screenshot-path\s+"([^"]+)"', txt, re.MULTILINE)
        if m:
            d["shot_dir"] = os.path.dirname(m.group(1)) or "~/Pictures/Screenshots"
    if CAPTURE_STATE_PATH.is_file():
        try:
            d.update(json.loads(CAPTURE_STATE_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    return d


def _save_capture_state(d: dict) -> None:
    sp.atomic_write(CAPTURE_STATE_PATH, json.dumps(d, ensure_ascii=False, indent=2) + "\n")
    if sp.NIRI_CFG.is_file():
        old = sp.NIRI_CFG.read_text(encoding="utf-8")
        if d.get("save_to_disk", True):
            sdir = str(d.get("shot_dir", "~/Pictures/Screenshots")).rstrip("/")
            Path(os.path.expanduser(sdir)).mkdir(parents=True, exist_ok=True)
            new_stmt = f'screenshot-path "{sdir}/Screenshot from %Y-%m-%d %H-%M-%S.png"'
        else:
            new_stmt = "screenshot-path null"
        new_txt, n = re.subn(r'^\s*screenshot-path\s+(?:"[^"]*"|null).*$', new_stmt, old, count=1, flags=re.MULTILINE)
        if n == 0:
            new_txt = old.rstrip() + f"\n{new_stmt}\n"
        sp.atomic_write(sp.NIRI_CFG, new_txt)
        if sp.validate_niri()[0]:
            sp.reload_niri()
        else:
            sp.atomic_write(sp.NIRI_CFG, old)


def build_capture_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Снимки и запись", icon_name="applets-screenshooter-symbolic")
    cst = _load_capture_state()

    # 1. Скриншоты Niri + Satty
    shot_group = Adw.PreferencesGroup(
        title="Снимки экрана (Niri и Satty)",
        description="Mod+P область · Ctrl+Print экран · Alt+Print окно",
    )
    page.add(shot_group)

    save_sw = Adw.SwitchRow(
        title="Сохранять скриншоты на диск",
        subtitle="При отключении снимки копируются только в буфер обмена",
    )
    save_sw.set_active(bool(cst.get("save_to_disk", True)))
    save_sw.connect("notify::active", lambda r, _: (
        cst.__setitem__("save_to_disk", bool(r.get_active())),
        _save_capture_state(cst),
    ))
    shot_group.add(save_sw)

    dir_row = Adw.EntryRow(title="Папка сохранения скриншотов")
    dir_row.set_text(str(cst.get("shot_dir", "~/Pictures/Screenshots")))
    open_sdir = Gtk.Button(label="Открыть", valign=Gtk.Align.CENTER)
    open_sdir.connect("clicked", lambda *_: sp.open_directory(dir_row.get_text().strip() or "~/Pictures/Screenshots"))
    save_sdir = Gtk.Button(label="Применить", valign=Gtk.Align.CENTER)
    save_sdir.connect("clicked", lambda *_: (
        cst.__setitem__("shot_dir", dir_row.get_text().strip() or "~/Pictures/Screenshots"),
        _save_capture_state(cst),
        win.show_toast("Папка скриншотов обновлена"),
    ))
    def _pick_folder_into(title_s: str, target_entry: Adw.EntryRow, state_key: str, toast_s: str):
        dlg = Gtk.FileDialog(title=title_s)
        def _done(d, res):
            try:
                f = d.select_folder_finish(res)
                if f and f.get_path():
                    p = f.get_path()
                    target_entry.set_text(p)
                    cst[state_key] = p
                    _save_capture_state(cst)
                    win.show_toast(toast_s)
            except Exception:
                pass
        dlg.select_folder(win, None, _done)

    pick_sdir = Gtk.Button(label="Выбрать…", valign=Gtk.Align.CENTER)
    pick_sdir.connect("clicked", lambda *_: _pick_folder_into("Выберите папку для скриншотов", dir_row, "shot_dir", "Папка скриншотов обновлена"))
    dir_row.add_suffix(pick_sdir)
    dir_row.add_suffix(save_sdir)
    dir_row.add_suffix(open_sdir)
    shot_group.add(dir_row)

    def _hide_and_shoot(cmd: list[str]):
        win.set_visible(False)
        GLib.timeout_add(240, lambda: (sp.spawn_bg(cmd), False)[1])

    btns_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, homogeneous=True)
    btns_box.set_margin_top(6)
    btns_box.set_margin_bottom(6)
    for lbl, cmd in (
        ("Область", ["niri", "msg", "action", "screenshot"]),
        ("Весь экран", ["niri", "msg", "action", "screenshot-screen"]),
        ("Окно", ["niri", "msg", "action", "screenshot-window"]),
        ("Редактор Satty", [str(CFG / "niri" / "screenshot-edit.sh")]),
    ):
        b = Gtk.Button(label=lbl)
        b.connect("clicked", lambda _b, c=cmd: _hide_and_shoot(c))
        btns_box.append(b)
    shot_group.add(btns_box)

    # 2. Запись экрана (wf-recorder)
    rec_group = Adw.PreferencesGroup(title="Запись видео с экрана (Screencast)")
    page.add(rec_group)

    has_wf = bool(shutil.which("wf-recorder"))
    if not has_wf:
        inst_row = Adw.ActionRow(
            title="Установить рекордер экрана (wf-recorder + slurp)",
            subtitle="Лёгкая аппаратная запись экрана Wayland в MP4",
        )
        inst_b = Gtk.Button(label="Установить", valign=Gtk.Align.CENTER)
        inst_b.add_css_class("suggested-action")
        def _install_wf(*_):
            def _worker():
                ok, err = sp.run_privileged_helper(["pkg-install-recorder"], timeout=180.0)
                msg = "wf-recorder установлен! Переоткройте вкладку." if ok else f"Ошибка установки: {(err or 'отменено')[:70]}"
                GLib.idle_add(win.show_toast, msg)
            threading.Thread(target=_worker, daemon=True).start()
        inst_b.connect("clicked", _install_wf)
        inst_row.add_suffix(inst_b)
        rec_group.add(inst_row)

    vdir_row = Adw.EntryRow(title="Папка сохранения видеозаписей")
    vdir_row.set_text(str(cst.get("video_dir", "~/Видео/Screencasts")))
    open_vdir = Gtk.Button(label="Открыть", valign=Gtk.Align.CENTER)
    open_vdir.connect("clicked", lambda *_: sp.open_directory(vdir_row.get_text().strip() or "~/Видео/Screencasts"))
    pick_vdir = Gtk.Button(label="Выбрать…", valign=Gtk.Align.CENTER)
    pick_vdir.connect("clicked", lambda *_: _pick_folder_into("Выберите папку для видеозаписей", vdir_row, "video_dir", "Папка видеозаписей обновлена"))
    _vdir_timer = [0]
    def _flush_vdir():
        _vdir_timer[0] = 0
        cst["video_dir"] = vdir_row.get_text().strip()
        _save_capture_state(cst)
        return False
    def _on_vdir_changed(_r):
        if _vdir_timer[0]:
            GLib.source_remove(_vdir_timer[0])
        _vdir_timer[0] = GLib.timeout_add(650, _flush_vdir)
    vdir_row.connect("changed", _on_vdir_changed)
    vdir_row.add_suffix(pick_vdir)
    vdir_row.add_suffix(open_vdir)
    rec_group.add(vdir_row)

    fps_opts = [30, 60, 120]
    fps_row = Adw.ComboRow(title="Частота кадров записи (FPS)")
    fps_row.set_model(Gtk.StringList.new([f"{f} FPS" for f in fps_opts]))
    cur_fps = int(cst.get("fps", 60))
    fps_row.set_selected(fps_opts.index(cur_fps) if cur_fps in fps_opts else 1)
    fps_row.connect("notify::selected", lambda r, _: (cst.__setitem__("fps", fps_opts[r.get_selected()]), _save_capture_state(cst)))
    rec_group.add(fps_row)

    aud_opts = [("off", "Без звука"), ("system", "Системный звук (динамики)"), ("mic", "Микрофон")]
    aud_row = Adw.ComboRow(title="Запись аудиодорожки")
    aud_row.set_model(Gtk.StringList.new([lbl for _, lbl in aud_opts]))
    cur_aud = str(cst.get("audio", "off"))
    aud_row.set_selected(next((i for i, (k, _) in enumerate(aud_opts) if k == cur_aud), 0))
    aud_row.connect("notify::selected", lambda r, _: (cst.__setitem__("audio", aud_opts[r.get_selected()][0]), _save_capture_state(cst)))
    rec_group.add(aud_row)

    _, rec_st, _ = sp.run_cmd([str(RECORD_SCRIPT), "status"], timeout=1.5)
    rec_ctrl_row = Adw.ActionRow(
        title="Управление записью",
        subtitle="Идёт запись экрана…" if rec_st == "recording" else "Готов к записи",
    )
    rec_btn = Gtk.Button(label="■ Остановить" if rec_st == "recording" else "● Записать экран", valign=Gtk.Align.CENTER)
    rec_btn.add_css_class("destructive-action" if rec_st == "recording" else "suggested-action")

    def _toggle_rec(*_):
        _, st_now, _ = sp.run_cmd([str(RECORD_SCRIPT), "status"], timeout=1.5)
        if st_now == "recording":
            sp.run_cmd([str(RECORD_SCRIPT), "toggle"], timeout=2.0)
            rec_ctrl_row.set_subtitle("Запись сохранена")
            rec_btn.set_label("● Записать экран")
            rec_btn.remove_css_class("destructive-action")
            rec_btn.add_css_class("suggested-action")
        else:
            win.set_visible(False)
            GLib.timeout_add(250, lambda: (sp.spawn_bg([str(RECORD_SCRIPT), "toggle", "full"]), False)[1])

    rec_btn.connect("clicked", _toggle_rec)
    rec_ctrl_row.add_suffix(rec_btn)
    rec_group.add(rec_ctrl_row)

    return page


# ===================================================== 7. ОБОИ (ВСТРОЕННЫЙ МЕНЕДЖЕР)
WP_STATE_PATH = CFG / "theme-hub" / "wallpaper.json"
WP_CTL_SCRIPT = CFG / "theme-hub" / "wallpaper-ctl.sh"
WP_THUMB_DIR = HOME / ".cache" / "theme-hub" / "wp-thumbs"
WP_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
WP_VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}
WP_ALL_EXTS = WP_EXTS | WP_VIDEO_EXTS

WP_TRANSITIONS = [
    ("grow", "Волна из точки (grow)"),
    ("wipe", "Шторка (wipe)"),
    ("wave", "Волна (wave)"),
    ("fade", "Плавное затухание (fade)"),
    ("outer", "К центру (outer)"),
    ("any", "Случайный переход (any)"),
    ("none", "Мгновенно (none)"),
]

WP_RESIZE_MODES = [
    ("crop", "Заполнить экран (crop)"),
    ("fit", "Вместить целиком (fit)"),
    ("no", "Оригинальный размер (no)"),
]


def _default_wp_folder() -> str:
    for cand in (HOME / "Wallpapers", HOME / "Pictures", HOME / "Изображения"):
        if cand.is_dir():
            return str(cand)
    return str(HOME / "Wallpapers")


def _load_wp_state() -> dict:
    st = {
        "folder": _default_wp_folder(),
        "current": "",
        "per_output": {},
        "transition": "grow",
        "duration": 0.65,
        "fps": 60,
        "resize": "crop",
        "auto_theme": False,
    }
    if WP_STATE_PATH.is_file():
        try:
            d = json.loads(WP_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                st.update(d)
        except Exception:
            pass
    if not st.get("current"):
        wp_ini = CFG / "waypaper" / "config.ini"
        if wp_ini.is_file():
            try:
                cp = configparser.ConfigParser()
                cp.read(wp_ini, encoding="utf-8")
                raw = cp.get("Settings", "wallpaper", fallback="").strip()
                if raw:
                    ep = os.path.expanduser(raw)
                    if os.path.isfile(ep):
                        st["current"] = ep
                        st["folder"] = str(Path(ep).parent)
            except Exception:
                pass
    return st


def _save_wp_state(st: dict) -> None:
    sp.atomic_write(WP_STATE_PATH, json.dumps(st, ensure_ascii=False, indent=2) + "\n")


def _make_wp_thumb(src: Path) -> Path | None:
    import hashlib
    WP_THUMB_DIR.mkdir(parents=True, exist_ok=True)
    try:
        stat = src.stat()
    except OSError:
        return None
    key = hashlib.md5(f"{src}|{stat.st_mtime_ns}|{stat.st_size}".encode("utf-8")).hexdigest()[:16]
    dst = WP_THUMB_DIR / f"{key}.jpg"
    if dst.is_file():
        return dst
    if src.suffix.lower() in WP_VIDEO_EXTS:
        if shutil.which("ffmpeg"):
            vf = "scale=220:124:force_original_aspect_ratio=increase,crop=220:124"
            for ss in ("00:00:00.5", "00:00:00"):
                rc, _, _ = sp.run_cmd(
                    ["ffmpeg", "-y", "-ss", ss, "-i", str(src), "-frames:v", "1", "-vf", vf, "-q:v", "4", str(dst)],
                    timeout=8.0,
                )
                if rc == 0 and dst.is_file():
                    return dst
        return None
    try:
        from PIL import Image, ImageOps
        with Image.open(src) as im:
            im = im.convert("RGB")
            im = ImageOps.fit(im, (220, 124), method=Image.Resampling.LANCZOS)
            im.save(dst, "JPEG", quality=84)
        return dst
    except Exception:
        return src if src.is_file() else None


def build_wallpapers_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Обои", icon_name="preferences-desktop-wallpaper-symbolic")
    wst = _load_wp_state()
    outs = parse_niri_outputs_full()
    out_opts = [("all", "Все мониторы")] + [(o["name"], f"{o['name']} · {o['current_res']}") for o in outs]
    selected_out = ["all"]
    card_map: dict[str, Gtk.Widget] = {}

    # 1. Папка и действия
    ctrl_group = Adw.PreferencesGroup(
        title="Управление обоями (awww / mpvpaper)",
        description="Картинки, GIF/WebP и видео-обои (MP4/WebM/MKV)",
    )
    page.add(ctrl_group)

    folder_row = Adw.ActionRow(title="Папка с обоями", subtitle=str(wst.get("folder", "")))
    folder_row.set_use_markup(False)
    pick_dir_btn = Gtk.Button(label="Выбрать папку…", valign=Gtk.Align.CENTER)
    folder_row.add_suffix(pick_dir_btn)
    ctrl_group.add(folder_row)

    file_row = Adw.ActionRow(
        title="Установить отдельный файл",
        subtitle=Path(wst["current"]).name if wst.get("current") else "Обои ещё не выбраны",
    )
    file_row.set_use_markup(False)
    pick_file_btn = Gtk.Button(label="Выбрать файл…", valign=Gtk.Align.CENTER)
    file_row.add_suffix(pick_file_btn)
    ctrl_group.add(file_row)

    rand_row = Adw.ActionRow(
        title="Случайные обои",
        subtitle="Выбирает случайное изображение из текущей папки",
    )
    rand_btn = Gtk.Button(label="Случайные", valign=Gtk.Align.CENTER)
    rand_btn.add_css_class("suggested-action")
    rand_row.add_suffix(rand_btn)
    ctrl_group.add(rand_row)

    # 2. Параметры перехода и монитор
    opt_group = Adw.PreferencesGroup(title="Параметры отображения и перехода")
    page.add(opt_group)

    mon_row = Adw.ComboRow(title="Применять к монитору")
    mon_row.set_model(Gtk.StringList.new([lbl for _, lbl in out_opts]))
    mon_row.set_selected(0)
    mon_row.connect("notify::selected", lambda r, _: selected_out.__setitem__(0, out_opts[r.get_selected()][0]))
    opt_group.add(mon_row)

    tr_row = Adw.ComboRow(title="Анимация смены обоев")
    tr_row.set_model(Gtk.StringList.new([lbl for _, lbl in WP_TRANSITIONS]))
    cur_tr = str(wst.get("transition", "grow"))
    tr_row.set_selected(next((i for i, (k, _) in enumerate(WP_TRANSITIONS) if k == cur_tr), 0))
    tr_row.connect("notify::selected", lambda r, _: (wst.__setitem__("transition", WP_TRANSITIONS[r.get_selected()][0]), _save_wp_state(wst)))
    opt_group.add(tr_row)

    dur_row = Adw.SpinRow.new_with_range(0.15, 2.50, 0.05)
    dur_row.set_digits(2)
    dur_row.set_title("Длительность перехода (сек)")
    dur_row.set_value(float(wst.get("duration", 0.65)))
    dur_row.connect("notify::value", lambda r, _: (wst.__setitem__("duration", round(float(r.get_value()), 2)), _save_wp_state(wst)))
    opt_group.add(dur_row)

    res_row = Adw.ComboRow(title="Режим масштабирования")
    res_row.set_model(Gtk.StringList.new([lbl for _, lbl in WP_RESIZE_MODES]))
    cur_rs = str(wst.get("resize", "crop"))
    res_row.set_selected(next((i for i, (k, _) in enumerate(WP_RESIZE_MODES) if k == cur_rs), 0))
    res_row.connect("notify::selected", lambda r, _: (wst.__setitem__("resize", WP_RESIZE_MODES[r.get_selected()][0]), _save_wp_state(wst)))
    opt_group.add(res_row)

    auto_th_row = Adw.SwitchRow(
        title="Подстраивать цвета темы под обои",
        subtitle="Подбирает цвета темы под текущие обои",
    )
    auto_th_row.set_active(bool(wst.get("auto_theme", False)))
    auto_th_row.connect("notify::active", lambda r, _: (wst.__setitem__("auto_theme", bool(r.get_active())), _save_wp_state(wst)))
    opt_group.add(auto_th_row)

    # 3. Галерея миниатюр
    gal_group = Adw.PreferencesGroup(title="Галерея обоев")
    gal_hdr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
    open_wp_dir_btn = Gtk.Button(icon_name="folder-open-symbolic")
    open_wp_dir_btn.set_tooltip_text("Открыть папку с обоями")
    rescan_wp_btn = Gtk.Button(label="Пересканировать")
    rescan_wp_btn.set_tooltip_text("Пересканировать папку и обновить галерею обоев")
    gal_hdr_box.append(open_wp_dir_btn)
    gal_hdr_box.append(rescan_wp_btn)
    gal_group.set_header_suffix(gal_hdr_box)
    page.add(gal_group)

    flow = Gtk.FlowBox()
    flow.set_selection_mode(Gtk.SelectionMode.NONE)
    flow.set_max_children_per_line(3)
    flow.set_min_children_per_line(2)
    flow.set_column_spacing(10)
    flow.set_row_spacing(10)
    flow.set_homogeneous(True)
    gal_group.add(flow)

    def _highlight_active(cur_path: str):
        for p_str, card in card_map.items():
            if p_str == cur_path:
                card.add_css_class("active")
            else:
                card.remove_css_class("active")

    def _apply_wp(path_str: str):
        if not os.path.isfile(path_str):
            win.show_toast("Файл не найден")
            return
        wst["current"] = path_str
        _save_wp_state(wst)
        file_row.set_subtitle(Path(path_str).name)
        _highlight_active(path_str)
        target = selected_out[0]

        def _worker():
            rc, _o, err = sp.run_cmd([str(WP_CTL_SCRIPT), "set", path_str, target], timeout=10.0)
            def _after():
                if rc == 0:
                    win.show_toast(f"Обои установлены: {Path(path_str).name}")
                    if wst.get("auto_theme") and hasattr(win, "_on_from_wallpaper"):
                        win._on_from_wallpaper(None)
                else:
                    win.show_toast(f"Не удалось установить обои: {(err or 'проверьте awww')[:110]}")
                return False
            GLib.idle_add(_after)

        threading.Thread(target=_worker, daemon=True).start()

    def _populate_gallery():
        child = flow.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            flow.remove(child)
            child = nxt
        card_map.clear()

        folder = Path(os.path.expanduser(str(wst.get("folder") or _default_wp_folder())))
        folder_row.set_subtitle(str(folder))
        imgs: list[Path] = []
        if folder.is_dir():
            imgs = sorted(
                (f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in WP_ALL_EXTS),
                key=lambda f: f.stat().st_mtime,
                reverse=True,
            )[:60]
        gal_group.set_description(f"Найдено обоев: {len(imgs)} (фото, GIF, видео) · нажмите на карточку")
        if not imgs:
            empty_lbl = Gtk.Label(label="В выбранной папке нет обоев (.jpg, .png, .webp, .gif, .mp4, .webm)")
            empty_lbl.add_css_class("theme-sub")
            empty_lbl.set_margin_top(16)
            empty_lbl.set_margin_bottom(16)
            flow.append(empty_lbl)
            return

        cur_path = str(wst.get("current", ""))
        pic_widgets: list[tuple[Path, Gtk.Picture]] = []
        for img_p in imgs:
            p_str = str(img_p)
            btn = Gtk.Button()
            btn.add_css_class("theme-card")
            btn.set_has_frame(False)
            if p_str == cur_path:
                btn.add_css_class("active")

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            pic = Gtk.Picture()
            pic.set_size_request(200, 112)
            pic.set_content_fit(Gtk.ContentFit.COVER)
            pic.set_can_shrink(True)

            is_vid = img_p.suffix.lower() in WP_VIDEO_EXTS or img_p.suffix.lower() == ".gif"
            prefix = "▶ " if is_vid else ""
            lbl = Gtk.Label(label=f"{prefix}{img_p.stem}"[:26], xalign=0.0, ellipsize=3)
            lbl.add_css_class("theme-sub")
            vbox.append(pic)
            vbox.append(lbl)
            btn.set_child(vbox)
            btn.connect("clicked", lambda _b, ps=p_str: _apply_wp(ps))
            flow.append(btn)
            card_map[p_str] = btn
            pic_widgets.append((img_p, pic))

        def _thumb_worker():
            for img_p, pic in pic_widgets:
                th = _make_wp_thumb(img_p)
                if th is not None:
                    GLib.idle_add(lambda p=pic, t=str(th): (p.set_filename(t), False)[1])

        threading.Thread(target=_thumb_worker, daemon=True).start()

    def _on_pick_folder(*_):
        dlg = Gtk.FileDialog(title="Выберите папку с обоями")
        def _done(d, res):
            try:
                f = d.select_folder_finish(res)
                if f and f.get_path():
                    wst["folder"] = f.get_path()
                    _save_wp_state(wst)
                    _populate_gallery()
            except Exception:
                pass
        dlg.select_folder(win, None, _done)

    def _on_pick_file(*_):
        dlg = Gtk.FileDialog(title="Выберите изображение или видео для обоев")
        flt = Gtk.FileFilter()
        flt.set_name("Обои и видео (*.jpg, *.png, *.webp, *.gif, *.mp4, *.webm, *.mkv)")
        for pat in ("*.jpg", "*.jpeg", "*.png", "*.webp", "*.gif", "*.bmp", "*.mp4", "*.webm", "*.mkv", "*.mov", "*.m4v"):
            flt.add_pattern(pat)
        lst = Gio.ListStore.new(Gtk.FileFilter)
        lst.append(flt)
        dlg.set_filters(lst)
        def _done(d, res):
            try:
                f = d.open_finish(res)
                if f and f.get_path():
                    fp = f.get_path()
                    wst["folder"] = str(Path(fp).parent)
                    _save_wp_state(wst)
                    _populate_gallery()
                    _apply_wp(fp)
            except Exception:
                pass
        dlg.open(win, None, _done)

    def _on_random(*_):
        def _w():
            rc, out_p, _ = sp.run_cmd([str(WP_CTL_SCRIPT), "random", selected_out[0]], timeout=10.0)
            def _after():
                if rc == 0 and out_p:
                    wst["current"] = out_p
                    file_row.set_subtitle(Path(out_p).name)
                    _highlight_active(out_p)
                    win.show_toast(f"Случайные обои: {Path(out_p).name}")
                    if wst.get("auto_theme") and hasattr(win, "_on_from_wallpaper"):
                        win._on_from_wallpaper(None)
                else:
                    win.show_toast("В папке нет изображений для случайного выбора")
                return False
            GLib.idle_add(_after)
        threading.Thread(target=_w, daemon=True).start()

    def _on_rescan_wp(*_):
        _populate_gallery()
        win.show_toast("Галерея обоев обновлена")

    def _on_open_wp_dir(*_):
        folder = Path(os.path.expanduser(str(wst.get("folder") or _default_wp_folder())))
        sp.open_directory(folder)

    pick_dir_btn.connect("clicked", _on_pick_folder)
    pick_file_btn.connect("clicked", _on_pick_file)
    rand_btn.connect("clicked", _on_random)
    rescan_wp_btn.connect("clicked", _on_rescan_wp)
    open_wp_dir_btn.connect("clicked", _on_open_wp_dir)
    _populate_gallery()
    return page
