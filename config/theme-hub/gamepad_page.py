#!/usr/bin/env python3
"""
Раздел «Геймпады» Центра настроек (Theme Hub) — нативная работа с Linux evdev:
  - Автообнаружение USB и Bluetooth контроллеров (Xbox, DualSense/DS4, Switch Pro, 8BitDo и др.)
  - Заряд батареи контроллера (/sys/class/power_supply)
  - Живой визуальный тестер стиков, триггеров, D-Pad и всех кнопок (60 FPS Cairo)
  - Мастер калибровки (центр + полный диапазон осей) и настройка мёртвой зоны (EVIOCSABS)
  - Тест вибрации (Force Feedback FF_RUMBLE через EVIOCSFF)
  - Подсветка контроллера (DualSense / DualShock 4 LED в /sys/class/leds)
"""

from __future__ import annotations

import errno
import fcntl
import glob
import json
import math
import os
from pathlib import Path
import shlex
import shutil
import struct
import sys
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

import i18n
import system_pages as sp

HOME = Path.home()
CFG = HOME / ".config"
CALIB_PATH = CFG / "theme-hub" / "gamepad-calib.json"

BITS_PER_LONG = 64 if sys.maxsize > 2**32 else 32

# Linux input event constants
EV_STRUCT = struct.Struct("llHHi")
EV_SYN = 0x00
EV_KEY = 0x01
EV_ABS = 0x03
EV_FF = 0x15

ABS_X = 0x00
ABS_Y = 0x01
ABS_Z = 0x02
ABS_RX = 0x03
ABS_RY = 0x04
ABS_RZ = 0x05
ABS_HAT0X = 0x10
ABS_HAT0Y = 0x11

BTN_SOUTH = 0x130   # A / Cross
BTN_EAST = 0x131    # B / Circle
BTN_NORTH = 0x133   # Y / Triangle (или X на некоторых)
BTN_WEST = 0x134    # X / Square
BTN_TL = 0x136      # LB / L1
BTN_TR = 0x137      # RB / R1
BTN_TL2 = 0x138     # LT / L2
BTN_TR2 = 0x139     # RT / R2
BTN_SELECT = 0x13A  # Back / Share
BTN_START = 0x13B   # Start / Options
BTN_MODE = 0x13C    # Guide / PS / Xbox
BTN_THUMBL = 0x13D  # L3
BTN_THUMBR = 0x13E  # R3
BTN_DPAD_UP = 0x220
BTN_DPAD_DOWN = 0x221
BTN_DPAD_LEFT = 0x222
BTN_DPAD_RIGHT = 0x223

BTN_LABELS = [
    (BTN_SOUTH, "A/✕"),
    (BTN_EAST, "B/○"),
    (BTN_WEST, "X/□"),
    (BTN_NORTH, "Y/△"),
    (BTN_TL, "L1/LB"),
    (BTN_TR, "R1/RB"),
    (BTN_THUMBL, "L3"),
    (BTN_THUMBR, "R3"),
    (BTN_SELECT, "VIEW"),
    (BTN_START, "MENU"),
    (BTN_MODE, "HOME"),
]

# ioctl helpers (Linux x86_64/arm64)
_IOC_WRITE = 1
_IOC_READ = 2


def _ioc(d: int, t: int, nr: int, size: int) -> int:
    return (d << 30) | (size << 16) | (t << 8) | nr


def _eviocgabs(code: int) -> int:
    return _ioc(_IOC_READ, ord("E"), 0x40 + code, 24)


def _eviocsabs(code: int) -> int:
    return _ioc(_IOC_WRITE, ord("E"), 0xC0 + code, 24)


EVIOCSFF = _ioc(_IOC_WRITE, ord("E"), 0x80, 48)
EVIOCRMFF = _ioc(_IOC_WRITE, ord("E"), 0x81, 4)
FF_RUMBLE = 0x50


def _parse_cap_mask(path: str) -> int:
    try:
        words = Path(path).read_text(encoding="utf-8").strip().split()
    except OSError:
        return 0
    mask = 0
    for w in words:
        mask = (mask << BITS_PER_LONG) | int(w, 16)
    return mask


def _has_bit(mask: int, bit: int) -> bool:
    return bool((mask >> bit) & 1)


def _read_sys_str(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _find_gamepad_battery(name: str, uniq: str) -> int | None:
    """Ищет заряд батареи контроллера в /sys/class/power_supply/*."""
    low_name = name.lower()
    low_uniq = uniq.lower().replace(":", "")
    for d in sorted(glob.glob("/sys/class/power_supply/*")):
        bn = os.path.basename(d).lower()
        if bn.startswith(("bat", "adp", "ac", "ucsi", "usb")):
            continue
        cap_p = os.path.join(d, "capacity")
        if not os.path.isfile(cap_p):
            continue
        # Sony DualSense/DS4, Nintendo, Xbox, generic hidpp/gamepad battery
        if (
            (low_uniq and low_uniq in bn.replace(":", ""))
            or any(k in bn for k in ("sony", "ps-controller", "nintendo", "xbox", "xpad", "gamepad", "joystick", "8bitdo"))
            or any(k in low_name for k in ("xbox", "dualsense", "dualshock", "pro controller", "8bitdo"))
        ):
            try:
                return int(_read_sys_str(cap_p))
            except ValueError:
                pass
    return None


def _find_controller_leds(ev_path: str, uniq: str) -> dict[str, Path]:
    """Ищет RGB-светодиод контроллера (DualSense / DualShock 4) через sysfs-родителя и /sys/class/leds/."""
    leds: dict[str, Path] = {}
    base = os.path.basename(ev_path)
    hid_dev: Path | None = None
    try:
        # /sys/class/input/event10/device/device -> .../0005:054C:09CC.000A
        cand = Path(f"/sys/class/input/{base}/device/device")
        if cand.exists():
            hid_dev = cand.resolve()
    except OSError:
        hid_dev = None

    def _scan_dir(led_root: Path):
        if not led_root.is_dir():
            return
        for p in sorted(led_root.iterdir()):
            bn = p.name.lower()
            if (p / "multi_intensity").is_file() and (p / "brightness").is_file():
                leds["multi"] = p
                return
            for ch in ("red", "green", "blue", "global"):
                if bn.endswith(f":{ch}") and (p / "brightness").is_file():
                    leds[ch] = p / "brightness"

    # 1. Прямой поиск внутри HID-устройства контроллера (работает для input51:red/green/blue и rgb:indicator!)
    if hid_dev is not None:
        _scan_dir(hid_dev / "leds")
        if "multi" in leds or all(k in leds for k in ("red", "green", "blue")):
            return leds

    # 2. Фолбэк по /sys/class/leds/* (проверяем и имя, и реальный sysfs-путь на 054C / MAC)
    low_uniq = uniq.lower().replace(":", "")
    hid_name = hid_dev.name.lower() if hid_dev is not None else ""
    for d in sorted(glob.glob("/sys/class/leds/*")):
        bn = os.path.basename(d).lower()
        if any(k in bn for k in ("kbd", "capslock", "numlock", "scrolllock", "lan", "phy", "wireless")):
            continue
        p = Path(d)
        try:
            real_s = str(p.resolve()).lower()
        except OSError:
            real_s = bn
        matched = (
            (hid_name and hid_name in real_s)
            or (low_uniq and (low_uniq in bn.replace(":", "") or low_uniq in real_s.replace(":", "")))
            or any(k in real_s for k in ("054c:05c4", "054c:09cc", "054c:0ce6", "054c:0df2", "playstation", "sony"))
        )
        if not matched:
            continue
        if (p / "multi_intensity").is_file() and (p / "brightness").is_file():
            leds["multi"] = p
            return leds
        for ch in ("red", "green", "blue", "global"):
            if bn.endswith(f":{ch}") and (p / "brightness").is_file():
                leds[ch] = p / "brightness"
    return leds if ("multi" in leds or all(k in leds for k in ("red", "green", "blue"))) else {}


def scan_gamepads() -> list[dict]:
    """Сканирует /dev/input/event* и возвращает список подключённых геймпадов."""
    pads: list[dict] = []
    for ev_path in sorted(glob.glob("/dev/input/event*")):
        base = os.path.basename(ev_path)
        dev_dir = f"/sys/class/input/{base}/device"
        key_mask = _parse_cap_mask(f"{dev_dir}/capabilities/key")
        abs_mask = _parse_cap_mask(f"{dev_dir}/capabilities/abs")
        ff_mask = _parse_cap_mask(f"{dev_dir}/capabilities/ff")

        is_pad = (
            _has_bit(key_mask, BTN_SOUTH)
            or _has_bit(key_mask, BTN_EAST)
            or (_has_bit(key_mask, BTN_TL) and _has_bit(key_mask, BTN_TR))
        ) and (_has_bit(abs_mask, ABS_X) or _has_bit(abs_mask, ABS_Y))
        if not is_pad:
            continue

        name = _read_sys_str(f"{dev_dir}/name") or f"Gamepad ({base})"
        bustype = _read_sys_str(f"{dev_dir}/id/bustype")
        vendor = _read_sys_str(f"{dev_dir}/id/vendor")
        product = _read_sys_str(f"{dev_dir}/id/product")
        uniq = _read_sys_str(f"{dev_dir}/uniq")
        conn = "Bluetooth" if bustype == "0005" else ("USB" if bustype == "0003" else "HID")
        readable = os.access(ev_path, os.R_OK)
        writable = os.access(ev_path, os.W_OK)

        pads.append({
            "path": ev_path,
            "name": name,
            "id": f"{vendor}:{product}:{name}",
            "conn": conn,
            "vendor": vendor,
            "product": product,
            "uniq": uniq,
            "readable": readable,
            "writable": writable,
            "has_ff": _has_bit(ff_mask, FF_RUMBLE),
            "battery": _find_gamepad_battery(name, uniq),
            "leds": _find_controller_leds(ev_path, uniq),
        })
    return pads


def _load_calib_db() -> dict:
    if CALIB_PATH.is_file():
        try:
            d = json.loads(CALIB_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def _save_calib_db(db: dict) -> None:
    sp.atomic_write(CALIB_PATH, json.dumps(db, ensure_ascii=False, indent=2) + "\n")


def _get_absinfo(fd: int, code: int) -> tuple[int, int, int, int, int, int] | None:
    buf = bytearray(24)
    try:
        fcntl.ioctl(fd, _eviocgabs(code), buf)
        return struct.unpack("6i", buf)  # value, min, max, fuzz, flat, res
    except OSError:
        return None


def _set_absinfo(fd: int, code: int, val: int, mn: int, mx: int, fuzz: int, flat: int, res: int) -> bool:
    buf = bytearray(struct.pack("6i", val, mn, mx, fuzz, flat, res))
    try:
        fcntl.ioctl(fd, _eviocsabs(code), buf)
        return True
    except OSError:
        return False


_ACTIVE_RUMBLE: dict[str, int] = {"fd": -1, "eid": -1, "timer": 0}


def _stop_active_rumble() -> None:
    if _ACTIVE_RUMBLE["timer"]:
        try:
            GLib.source_remove(_ACTIVE_RUMBLE["timer"])
        except Exception:
            pass
        _ACTIVE_RUMBLE["timer"] = 0
    fd = _ACTIVE_RUMBLE["fd"]
    eid = _ACTIVE_RUMBLE["eid"]
    _ACTIVE_RUMBLE["fd"] = -1
    _ACTIVE_RUMBLE["eid"] = -1
    if fd >= 0:
        try:
            if eid >= 0:
                os.write(fd, EV_STRUCT.pack(0, 0, EV_FF, eid, 0))
                fcntl.ioctl(fd, EVIOCRMFF, int(eid))
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def _trigger_rumble(ev_path: str, strong: int = 0xFFFF, weak: int = 0xD000, length_ms: int = 750) -> tuple[bool, str]:
    """Запускает полноценную вибрацию и НЕ закрывает fd до окончания импульса (иначе ядро Linux сразу гасит эффект!)."""
    _stop_active_rumble()
    try:
        fd = os.open(ev_path, os.O_RDWR | os.O_NONBLOCK)
    except OSError as exc:
        return False, f"Нет прав на запись в {ev_path} ({exc.strerror})"
    try:
        # struct ff_effect (48 bytes on 64-bit Linux):
        # type(H), id(h), direction(H), trigger(HH), replay(HH), pad(2x), u.rumble(HH) + padding
        eff = bytearray(48)
        struct.pack_into("<HhHHHHH", eff, 0, FF_RUMBLE, -1, 0, 0, 0, length_ms, 0)
        struct.pack_into("<HH", eff, 16, strong, weak)
        fcntl.ioctl(fd, EVIOCSFF, eff)
        eff_id = struct.unpack_from("<h", eff, 2)[0]
        # Play effect (fd остаётся открытым до завершения length_ms!)
        play_ev = EV_STRUCT.pack(0, 0, EV_FF, eff_id, 1)
        os.write(fd, play_ev)

        _ACTIVE_RUMBLE["fd"] = fd
        _ACTIVE_RUMBLE["eid"] = eff_id

        def _cleanup():
            _ACTIVE_RUMBLE["timer"] = 0
            _stop_active_rumble()
            return False

        _ACTIVE_RUMBLE["timer"] = GLib.timeout_add(length_ms + 120, _cleanup)
        return True, "OK"
    except OSError as exc:
        try:
            os.close(fd)
        except OSError:
            pass
        return False, f"Устройство не поддерживает вибрацию ({exc.strerror})"


class GamepadCanvas(Gtk.DrawingArea):
    """60 FPS визуализатор двух стиков (с кольцом мёртвой зоны), триггеров, D-Pad и кнопок."""

    def __init__(self):
        super().__init__()
        self.lx = 0.0
        self.ly = 0.0
        self.rx = 0.0
        self.ry = 0.0
        self.lt = 0.0
        self.rt = 0.0
        self.hat_x = 0
        self.hat_y = 0
        self.deadzone = 0.08
        self.buttons: dict[int, bool] = {}
        self.connected = False
        self.set_content_height(235)
        self.set_hexpand(True)
        self.set_draw_func(self._on_draw)

    def _draw_stick(self, cr, cx: float, cy: float, rad: float, vx: float, vy: float, title: str):
        # Внешний круг
        cr.set_source_rgba(0.10, 0.12, 0.16, 0.92)
        cr.arc(cx, cy, rad, 0, math.tau)
        cr.fill()
        cr.set_line_width(1.6)
        cr.set_source_rgba(0.65, 0.78, 0.95, 0.45)
        cr.arc(cx, cy, rad, 0, math.tau)
        cr.stroke()

        # Перекрестие
        cr.set_line_width(1.0)
        cr.set_source_rgba(1, 1, 1, 0.12)
        cr.move_to(cx - rad, cy)
        cr.line_to(cx + rad, cy)
        cr.move_to(cx, cy - rad)
        cr.line_to(cx, cy + rad)
        cr.stroke()

        # Кольцо мёртвой зоны
        dz_r = max(2.0, rad * self.deadzone)
        cr.set_source_rgba(0.49, 0.81, 1.0, 0.14)
        cr.arc(cx, cy, dz_r, 0, math.tau)
        cr.fill()
        cr.set_source_rgba(0.49, 0.81, 1.0, 0.55)
        cr.set_line_width(1.0)
        cr.arc(cx, cy, dz_r, 0, math.tau)
        cr.stroke()

        # Позиция стика
        px = cx + max(-1.0, min(1.0, vx)) * (rad - 6.0)
        py = cy + max(-1.0, min(1.0, vy)) * (rad - 6.0)
        mag = math.hypot(vx, vy)
        active = mag > self.deadzone
        cr.set_source_rgba(0.49, 0.81, 1.0, 0.95) if active else cr.set_source_rgba(0.75, 0.80, 0.88, 0.7)
        cr.set_line_width(2.0)
        cr.move_to(cx, cy)
        cr.line_to(px, py)
        cr.stroke()
        cr.arc(px, py, 6.5, 0, math.tau)
        cr.fill()

        # Подпись + координаты
        cr.select_font_face("monospace", 0, 1)
        cr.set_font_size(11.0)
        cr.set_source_rgba(0.92, 0.95, 1.0, 0.92)
        lbl = f"{title} ({vx:+.2f}, {vy:+.2f})"
        ext = cr.text_extents(lbl)
        cr.move_to(cx - ext.width * 0.5, cy + rad + 18)
        cr.show_text(lbl)

    def _draw_trigger(self, cr, x: float, y: float, w: float, h: float, val: float, label: str):
        v = max(0.0, min(1.0, val))
        cr.set_source_rgba(0.10, 0.12, 0.16, 0.92)
        cr.rectangle(x, y, w, h)
        cr.fill()
        if v > 0.01:
            cr.set_source_rgba(0.49, 0.81, 1.0, 0.82)
            cr.rectangle(x, y + h * (1.0 - v), w, h * v)
            cr.fill()
        cr.set_line_width(1.2)
        cr.set_source_rgba(1, 1, 1, 0.28)
        cr.rectangle(x, y, w, h)
        cr.stroke()

        cr.select_font_face("monospace", 0, 1)
        cr.set_font_size(10.5)
        cr.set_source_rgba(0.92, 0.95, 1.0, 0.92)
        t = f"{label} {int(round(v * 100))}%"
        ext = cr.text_extents(t)
        cr.move_to(x + (w - ext.width) * 0.5, y + h + 16)
        cr.show_text(t)

    def _on_draw(self, _area, cr, width: int, height: int):
        cr.set_source_rgba(0.05, 0.06, 0.08, 0.72)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        if not self.connected:
            cr.select_font_face("sans-serif", 0, 0)
            cr.set_font_size(13.0)
            cr.set_source_rgba(0.75, 0.80, 0.88, 0.75)
            msg = i18n.tr("Подключите геймпад по USB или Bluetooth и нажмите «Обновить»")
            ext = cr.text_extents(msg)
            cr.move_to((width - ext.width) * 0.5, height * 0.5)
            cr.show_text(msg)
            return

        rad = min(56.0, height * 0.27)
        cy = rad + 18.0
        # Левый триггер, Левый стик, Правый стик, Правый триггер
        self._draw_trigger(cr, 22, 16, 26, rad * 2, self.lt, "L2")
        self._draw_stick(cr, width * 0.28, cy, rad, self.lx, self.ly, "L-STICK")
        self._draw_stick(cr, width * 0.62, cy, rad, self.rx, self.ry, "R-STICK")
        self._draw_trigger(cr, width - 48, 16, 26, rad * 2, self.rt, "R2")

        # Нижняя полоса кнопок и D-Pad
        y_btn = height - 46
        chips = list(BTN_LABELS)
        dpad_up = self.hat_y < 0 or self.buttons.get(BTN_DPAD_UP, False)
        dpad_dn = self.hat_y > 0 or self.buttons.get(BTN_DPAD_DOWN, False)
        dpad_lt = self.hat_x < 0 or self.buttons.get(BTN_DPAD_LEFT, False)
        dpad_rt = self.hat_x > 0 or self.buttons.get(BTN_DPAD_RIGHT, False)
        dpad_items = [("↑", dpad_up), ("↓", dpad_dn), ("←", dpad_lt), ("→", dpad_rt)]

        all_chips = [(lbl, bool(self.buttons.get(code, False))) for code, lbl in chips] + dpad_items
        n = len(all_chips)
        gap = 5.0
        cw = max(28.0, (width - 24.0 - gap * (n - 1)) / n)
        x = 12.0
        cr.select_font_face("monospace", 0, 1)
        cr.set_font_size(9.5)
        for lbl, pressed in all_chips:
            if pressed:
                cr.set_source_rgba(0.49, 0.81, 1.0, 0.90)
            else:
                cr.set_source_rgba(0.14, 0.16, 0.21, 0.85)
            cr.rectangle(x, y_btn, cw, 28)
            cr.fill()
            cr.set_line_width(1.0)
            cr.set_source_rgba(1, 1, 1, 0.35 if pressed else 0.16)
            cr.rectangle(x, y_btn, cw, 28)
            cr.stroke()
            cr.set_source_rgba(0.05, 0.06, 0.08, 1.0) if pressed else cr.set_source_rgba(0.88, 0.92, 0.98, 0.85)
            ext = cr.text_extents(lbl)
            cr.move_to(x + (cw - ext.width) * 0.5, y_btn + 18)
            cr.show_text(lbl)
            x += cw + gap


def build_gamepad_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Геймпады", icon_name="input-gaming-symbolic")
    calib_db = _load_calib_db()
    pads: list[dict] = []
    state = {
        "fd": -1,
        "pad": None,
        "axes": {},         # code -> [min, max, fuzz, flat, res, raw]
        "orig_axes": {},    # заводские пределы до калибровки
        "calibrating": False,
        "cal_bounds": {},   # code -> [seen_min, seen_max]
        "timer_id": 0,
    }

    # 1. Выбор контроллера
    dev_group = Adw.PreferencesGroup(
        title="Подключённые геймпады (USB / Bluetooth)",
        description="Стики, калибровка, вибрация и подсветка",
    )
    rescan_btn = Gtk.Button(label="Обновить")
    dev_group.set_header_suffix(rescan_btn)
    page.add(dev_group)

    pad_row = Adw.ComboRow(title="Активный контроллер")
    dev_group.add(pad_row)

    info_row = Adw.ActionRow(title="Статус устройства", subtitle="Контроллеры не обнаружены")
    info_row.set_use_markup(False)
    dev_group.add(info_row)

    ds4_fix_script = CFG / "theme-hub" / "fix-dualshock.sh"
    needs_ds4_fix = False
    if ds4_fix_script.is_file():
        bt_in = Path("/etc/bluetooth/input.conf")
        udev_led = Path("/etc/udev/rules.d/71-sony-controller-leds.rules")
        if not udev_led.is_file():
            needs_ds4_fix = True
        elif bt_in.is_file():
            try:
                bt_txt = bt_in.read_text(encoding="utf-8", errors="ignore")
                if "ClassicBondedOnly=false" not in bt_txt:
                    needs_ds4_fix = True
            except OSError:
                pass
    if needs_ds4_fix:
        ds4_fix_row = Adw.ActionRow(
            title="Исправить подключение DualShock 4 (Bluetooth) и права LED",
            subtitle="Фикс подключения по Bluetooth и прав на подсветку",
        )
        ds4_fix_btn = Gtk.Button(label="Исправить", valign=Gtk.Align.CENTER)
        ds4_fix_btn.add_css_class("suggested-action")

        def _on_ds4_fix(_b):
            win.show_toast("Применяю фикс DualShock 4 (Bluetooth + LED)…")
            def _w():
                ok, msg = sp.run_privileged_script(f"bash {shlex.quote(str(ds4_fix_script))}", timeout=45.0)
                GLib.idle_add(lambda: (
                    win.show_toast("DualShock 4 настроен (BlueZ + права LED)!" if ok else f"Ошибка: {msg[:70]}"),
                    ds4_fix_row.set_visible(False) if ok else None,
                    _rescan() if ok else None,
                    False,
                )[3])
            threading.Thread(target=_w, daemon=True).start()

        ds4_fix_btn.connect("clicked", _on_ds4_fix)
        ds4_fix_row.add_suffix(ds4_fix_btn)
        dev_group.add(ds4_fix_row)

    # 2. Живой визуализатор
    test_group = Adw.PreferencesGroup(
        title="Живой тестер стиков, триггеров и кнопок",
        description="Отображение стиков, триггеров и кнопок в реальном времени",
    )
    page.add(test_group)

    canvas_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    canvas_card.add_css_class("theme-card")
    canvas = GamepadCanvas()
    canvas_card.append(canvas)
    test_group.add(canvas_card)

    # 3. Калибровка и мёртвая зона
    cal_group = Adw.PreferencesGroup(title="Калибровка осей и мёртвая зона")
    page.add(cal_group)

    dz_row = Adw.SpinRow.new_with_range(0, 25, 1)
    dz_row.set_title("Мёртвая зона стиков (%)")
    dz_row.set_subtitle("Убирает дрифт стиков в центре (применяется на уровне ядра evdev)")
    dz_row.set_value(8)
    cal_group.add(dz_row)

    cal_row = Adw.ActionRow(
        title="Мастер калибровки стиков и триггеров",
        subtitle="Прокрутите стики, выжмите L2/R2 и нажмите «Сохранить»",
    )
    cal_btn = Gtk.Button(label="Начать калибровку", valign=Gtk.Align.CENTER)
    cal_btn.add_css_class("suggested-action")
    cal_row.add_suffix(cal_btn)
    cal_group.add(cal_row)

    reset_cal_row = Adw.ActionRow(
        title="Сбросить калибровку контроллера",
        subtitle="Возвращает заводские границы осей для текущего геймпада",
    )
    reset_cal_btn = Gtk.Button(label="Сбросить", valign=Gtk.Align.CENTER)
    reset_cal_row.add_suffix(reset_cal_btn)
    cal_group.add(reset_cal_row)

    # 4. Вибрация и подсветка
    feat_group = Adw.PreferencesGroup(title="Вибрация и подсветка")
    page.add(feat_group)

    rumble_row = Adw.ActionRow(
        title="Проверка виброотдачи (Force Feedback)",
        subtitle="Посылает импульс на оба вибромотора геймпада",
    )
    rumble_btn = Gtk.Button(label="Тест вибрации", valign=Gtk.Align.CENTER)
    rumble_row.add_suffix(rumble_btn)
    feat_group.add(rumble_row)

    led_row = Adw.ActionRow(
        title="Цвет подсветки (DualSense / DualShock 4)",
        subtitle="Доступно для контроллеров с RGB-индикатором",
    )
    led_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
    led_presets = [
        ("Синий", (0, 110, 255)),
        ("Красный", (255, 25, 35)),
        ("Зелёный", (25, 220, 80)),
        ("Фиол.", (170, 40, 255)),
        ("Выкл", (0, 0, 0)),
    ]
    led_btns: list[Gtk.Button] = []
    for lbl, rgb in led_presets:
        b = Gtk.Button(label=lbl)
        b._rgb = rgb
        led_box.append(b)
        led_btns.append(b)
    led_color_dlg = Gtk.ColorDialog(with_alpha=False)
    led_color_btn = Gtk.ColorDialogButton(dialog=led_color_dlg, valign=Gtk.Align.CENTER)
    led_color_btn.set_tooltip_text("Выбрать произвольный RGB-цвет панели")
    _def_rgba = Gdk.RGBA()
    _def_rgba.parse("#1e8cff")
    led_color_btn.set_rgba(_def_rgba)
    led_box.append(led_color_btn)
    led_row.add_suffix(led_box)
    feat_group.add(led_row)

    # 5. Режим Xbox 360 (для NFS Unbound / EA / Frostbite)
    x360_group = Adw.PreferencesGroup(
        title="Эмуляция Xbox 360 (для NFS Unbound / EA / Frostbite)",
        description="Эмулирует геймпад Xbox 360 для игр без поддержки Sony",
    )
    page.add(x360_group)

    x360_sw = Adw.SwitchRow(
        title="Постоянный виртуальный геймпад Xbox 360",
        subtitle="Работает как Xbox 360 во всех играх (Bluetooth + вибрация)",
    )
    rc_x360, _, _ = sp.run_cmd(["pgrep", "-f", "[d]s4-xbox360\\.py"], timeout=1.5)
    x360_sw.set_active(rc_x360 == 0)
    x360_group.add(x360_sw)

    x360_cmd = f"{HOME / '.local' / 'bin' / 'xbox360-run'} %command%"
    x360_cmd_row = Adw.ActionRow(
        title="Автозапуск только для одной игры (Steam → Параметры запуска)",
        subtitle=x360_cmd,
    )
    x360_cmd_row.set_use_markup(False)
    x360_copy_btn = Gtk.Button(label="Копировать", valign=Gtk.Align.CENTER)
    x360_copy_btn.connect("clicked", lambda *_: (
        Gdk.Display.get_default().get_clipboard().set(x360_cmd),
        win.show_toast("Команда xbox360-run скопирована в буфер"),
    ))
    x360_cmd_row.add_suffix(x360_copy_btn)
    x360_group.add(x360_cmd_row)

    def _close_fd():
        if state["fd"] >= 0:
            try:
                os.close(state["fd"])
            except OSError:
                pass
            state["fd"] = -1

    def _norm_stick(code: int, raw: int) -> float:
        ax = state["axes"].get(code)
        if not ax:
            return 0.0
        mn, mx = ax[0], ax[1]
        if mx <= mn:
            return 0.0
        v = ((raw - mn) / float(mx - mn)) * 2.0 - 1.0
        return max(-1.0, min(1.0, v))

    def _norm_trig(code: int, raw: int) -> float:
        ax = state["axes"].get(code)
        if not ax:
            return 0.0
        mn, mx = ax[0], ax[1]
        if mx <= mn:
            return 0.0
        return max(0.0, min(1.0, (raw - mn) / float(mx - mn)))

    def _apply_deadzone_to_kernel(dz_pct: int):
        fd = state["fd"]
        pad = state["pad"]
        if fd < 0 or not pad:
            return
        canvas.deadzone = dz_pct / 100.0
        for code in (ABS_X, ABS_Y, ABS_RX, ABS_RY):
            ax = state["axes"].get(code)
            if not ax:
                continue
            mn, mx, fuzz, _flat, res, raw = ax
            flat = int(round(((mx - mn) * 0.5) * (dz_pct / 100.0)))
            ax[3] = flat
            _set_absinfo(fd, code, raw, mn, mx, fuzz, flat, res)
        entry = calib_db.setdefault(pad["id"], {})
        entry["deadzone_pct"] = dz_pct
        _save_calib_db(calib_db)
        canvas.queue_draw()

    def _open_selected_pad():
        _close_fd()
        state["calibrating"] = False
        cal_btn.set_label("Начать калибровку")
        canvas.buttons.clear()
        canvas.lx = canvas.ly = canvas.rx = canvas.ry = canvas.lt = canvas.rt = 0.0
        canvas.hat_x = canvas.hat_y = 0

        idx = pad_row.get_selected()
        if not pads or not (0 <= idx < len(pads)):
            state["pad"] = None
            canvas.connected = False
            info_row.set_subtitle(i18n.tr("Контроллеры не обнаружены · подключите по USB или в разделе «Ввод и устройства → Bluetooth»"))
            rumble_btn.set_sensitive(False)
            led_row.set_sensitive(False)
            cal_btn.set_sensitive(False)
            reset_cal_btn.set_sensitive(False)
            canvas.queue_draw()
            return

        pad = pads[idx]
        state["pad"] = pad
        bat_s = f" · Батарея: {pad['battery']}%" if pad["battery"] is not None else ""
        perm_s = "" if pad["readable"] else " · НЕТ ПРАВ (добавьте пользователя в группу input)"
        info_row.set_subtitle(i18n.tr(f"{pad['conn']} · {pad['path']} · ID {pad['vendor']}:{pad['product']}{bat_s}{perm_s}"))
        rumble_btn.set_sensitive(bool(pad["writable"]))
        led_row.set_sensitive(bool(pad["leds"]))
        cal_btn.set_sensitive(bool(pad["readable"]))
        reset_cal_btn.set_sensitive(bool(pad["readable"]))

        if not pad["readable"]:
            canvas.connected = False
            canvas.queue_draw()
            return

        flags = (os.O_RDWR if pad["writable"] else os.O_RDONLY) | os.O_NONBLOCK
        try:
            fd = os.open(pad["path"], flags)
        except OSError:
            try:
                fd = os.open(pad["path"], os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                canvas.connected = False
                canvas.queue_draw()
                return

        state["fd"] = fd
        state["axes"].clear()
        state["orig_axes"].clear()
        for code in (ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ, ABS_HAT0X, ABS_HAT0Y):
            ai = _get_absinfo(fd, code)
            if ai is not None:
                val, mn, mx, fuzz, flat, res = ai
                state["axes"][code] = [mn, mx, fuzz, flat, res, val]
                state["orig_axes"][code] = [mn, mx, fuzz, flat, res]

        # Применяем сохранённую калибровку для этого контроллера, если есть
        saved = calib_db.get(pad["id"])
        if isinstance(saved, dict):
            saved_dz = int(saved.get("deadzone_pct", 8))
            dz_row.set_value(saved_dz)
            canvas.deadzone = saved_dz / 100.0
            for k_str, bounds in (saved.get("axes") or {}).items():
                code = int(k_str)
                if code in state["axes"] and isinstance(bounds, list) and len(bounds) == 2:
                    ax = state["axes"][code]
                    ax[0], ax[1] = int(bounds[0]), int(bounds[1])
                    flat = int(round(((ax[1] - ax[0]) * 0.5) * (saved_dz / 100.0))) if code in (ABS_X, ABS_Y, ABS_RX, ABS_RY) else ax[3]
                    ax[3] = flat
                    _set_absinfo(fd, code, ax[5], ax[0], ax[1], ax[2], flat, ax[4])

        # Инициализируем текущие позиции стиков/триггеров
        if ABS_X in state["axes"]:
            canvas.lx = _norm_stick(ABS_X, state["axes"][ABS_X][5])
        if ABS_Y in state["axes"]:
            canvas.ly = _norm_stick(ABS_Y, state["axes"][ABS_Y][5])
        if ABS_RX in state["axes"]:
            canvas.rx = _norm_stick(ABS_RX, state["axes"][ABS_RX][5])
        if ABS_RY in state["axes"]:
            canvas.ry = _norm_stick(ABS_RY, state["axes"][ABS_RY][5])
        if ABS_Z in state["axes"]:
            canvas.lt = _norm_trig(ABS_Z, state["axes"][ABS_Z][5])
        if ABS_RZ in state["axes"]:
            canvas.rt = _norm_trig(ABS_RZ, state["axes"][ABS_RZ][5])

        canvas.connected = True
        canvas.queue_draw()

    def _poll_events() -> bool:
        fd = state["fd"]
        if fd < 0:
            return True
        dirty = False
        try:
            while True:
                data = os.read(fd, EV_STRUCT.size * 32)
                if not data:
                    break
                for off in range(0, len(data) - EV_STRUCT.size + 1, EV_STRUCT.size):
                    _sec, _usec, etype, code, val = EV_STRUCT.unpack_from(data, off)
                    if etype == EV_KEY:
                        canvas.buttons[code] = bool(val)
                        dirty = True
                    elif etype == EV_ABS:
                        if code in state["axes"]:
                            state["axes"][code][5] = val
                        if state["calibrating"] and code in (ABS_X, ABS_Y, ABS_RX, ABS_RY, ABS_Z, ABS_RZ):
                            b = state["cal_bounds"].get(code)
                            if b is None:
                                state["cal_bounds"][code] = [val, val]
                            else:
                                if val < b[0]:
                                    b[0] = val
                                if val > b[1]:
                                    b[1] = val
                        if code == ABS_X:
                            canvas.lx = _norm_stick(ABS_X, val)
                        elif code == ABS_Y:
                            canvas.ly = _norm_stick(ABS_Y, val)
                        elif code == ABS_RX:
                            canvas.rx = _norm_stick(ABS_RX, val)
                        elif code == ABS_RY:
                            canvas.ry = _norm_stick(ABS_RY, val)
                        elif code == ABS_Z:
                            canvas.lt = _norm_trig(ABS_Z, val)
                        elif code == ABS_RZ:
                            canvas.rt = _norm_trig(ABS_RZ, val)
                        elif code == ABS_HAT0X:
                            canvas.hat_x = val
                        elif code == ABS_HAT0Y:
                            canvas.hat_y = val
                        dirty = True
        except BlockingIOError:
            pass
        except OSError as exc:
            if exc.errno in (errno.ENODEV, errno.EBADF):
                _close_fd()
                canvas.connected = False
                info_row.set_subtitle("Геймпад отключён · нажмите «Обновить»")
                dirty = True
        if dirty:
            canvas.queue_draw()
        return True

    def _rescan(*_):
        pads.clear()
        pads.extend(scan_gamepads())
        if pads:
            pad_row.set_model(Gtk.StringList.new([f"{p['name']} ({p['conn']})" for p in pads]))
            pad_row.set_selected(0)
        else:
            pad_row.set_model(Gtk.StringList.new(["Геймпады не найдены"]))
            pad_row.set_selected(0)
        _open_selected_pad()

    def _on_toggle_calib(*_):
        pad = state["pad"]
        fd = state["fd"]
        if not pad or fd < 0:
            return
        if not state["calibrating"]:
            state["calibrating"] = True
            state["cal_bounds"].clear()
            for code in (ABS_X, ABS_Y, ABS_RX, ABS_RY, ABS_Z, ABS_RZ):
                if code in state["axes"]:
                    v = state["axes"][code][5]
                    state["cal_bounds"][code] = [v, v]
            cal_btn.set_label("Сохранить калибровку")
            win.show_toast("Покрутите оба стика до упора и выжмите L2/R2, затем нажмите «Сохранить»")
        else:
            state["calibrating"] = False
            cal_btn.set_label("Начать калибровку")
            entry = calib_db.setdefault(pad["id"], {})
            saved_axes = entry.setdefault("axes", {})
            dz_pct = int(round(dz_row.get_value()))
            applied = 0
            for code, (mn, mx) in state["cal_bounds"].items():
                if mx - mn < 10:
                    continue
                ax = state["axes"].get(code)
                if not ax:
                    continue
                ax[0], ax[1] = int(mn), int(mx)
                flat = int(round(((mx - mn) * 0.5) * (dz_pct / 100.0))) if code in (ABS_X, ABS_Y, ABS_RX, ABS_RY) else ax[3]
                ax[3] = flat
                _set_absinfo(fd, code, ax[5], ax[0], ax[1], ax[2], flat, ax[4])
                saved_axes[str(code)] = [int(mn), int(mx)]
                applied += 1
            entry["deadzone_pct"] = dz_pct
            _save_calib_db(calib_db)
            win.show_toast(f"Калибровка сохранена ({applied} осей)" if applied else "Стики не двигались — калибровка отменена")

    def _on_reset_calib(*_):
        pad = state["pad"]
        fd = state["fd"]
        if not pad or fd < 0:
            return
        calib_db.pop(pad["id"], None)
        _save_calib_db(calib_db)
        for code, orig in state["orig_axes"].items():
            mn, mx, fuzz, flat, res = orig
            ax = state["axes"][code]
            ax[0], ax[1], ax[2], ax[3], ax[4] = mn, mx, fuzz, flat, res
            _set_absinfo(fd, code, ax[5], mn, mx, fuzz, flat, res)
        dz_row.set_value(8)
        canvas.deadzone = 0.08
        canvas.queue_draw()
        win.show_toast("Заводская калибровка восстановлена")

    def _on_rumble(*_):
        pad = state["pad"]
        if not pad:
            return
        ok, msg = _trigger_rumble(pad["path"])
        win.show_toast("Вибрация проверена!" if ok else msg)

    def _apply_led_rgb(r: int, g: int, b: int, label: str):
        pad = state["pad"]
        if not pad or not pad["leds"]:
            return
        leds = pad["leds"]

        def _write_direct():
            if "multi" in leds:
                p = leds["multi"]
                (p / "multi_intensity").write_text(f"{r} {g} {b}\n", encoding="utf-8")
                (p / "brightness").write_text("0\n" if (r + g + b == 0) else "255\n", encoding="utf-8")
            else:
                if "global" in leds:
                    try:
                        leds["global"].write_text("1\n", encoding="utf-8")
                    except OSError:
                        pass
                leds["red"].write_text(f"{r}\n", encoding="utf-8")
                leds["green"].write_text(f"{g}\n", encoding="utf-8")
                leds["blue"].write_text(f"{b}\n", encoding="utf-8")

        try:
            _write_direct()
            win.show_toast(f"Подсветка геймпада: {label}")
        except PermissionError:
            # Нет прав на LED -> применяем цвет и сразу ставим постоянное udev-правило 71-sony-controller-leds.rules
            udev_rule_body = (
                "cat > /etc/udev/rules.d/71-sony-controller-leds.rules <<'EOF'\n"
                "# Разрешаем запись в RGB-подсветку (Lightbar) контроллеров Sony DualShock 4 и DualSense\n"
                "ACTION==\"add|change\", SUBSYSTEM==\"leds\", DEVPATH==\"*054C:05C4*|*054C:09CC*|*054C:0CE6*|*054C:0DF2*\", "
                "RUN+=\"/bin/sh -c 'chmod 666 /sys$devpath/brightness 2>/dev/null || true; chmod 666 /sys$devpath/multi_intensity 2>/dev/null || true'\"\n"
                "EOF\n"
                "chmod 644 /etc/udev/rules.d/71-sony-controller-leds.rules\n"
                "udevadm control --reload-rules 2>/dev/null || true\n"
            )
            if "multi" in leds:
                p = leds["multi"]
                br = 0 if (r + g + b == 0) else 255
                cmd = (
                    udev_rule_body
                    + f"chmod 666 {shlex.quote(str(p / 'multi_intensity'))} {shlex.quote(str(p / 'brightness'))} 2>/dev/null || true\n"
                    + f"printf '%s\\n' '{r} {g} {b}' > {shlex.quote(str(p / 'multi_intensity'))}\n"
                    + f"printf '%s\\n' '{br}' > {shlex.quote(str(p / 'brightness'))}\n"
                )
            else:
                parts = [udev_rule_body]
                for ch_k in ("global", "red", "green", "blue"):
                    if ch_k in leds:
                        parts.append(f"chmod 666 {shlex.quote(str(leds[ch_k]))} 2>/dev/null || true")
                if "global" in leds:
                    parts.append(f"printf '1\\n' > {shlex.quote(str(leds['global']))} 2>/dev/null || true")
                parts.append(f"printf '{r}\\n' > {shlex.quote(str(leds['red']))}")
                parts.append(f"printf '{g}\\n' > {shlex.quote(str(leds['green']))}")
                parts.append(f"printf '{b}\\n' > {shlex.quote(str(leds['blue']))}")
                cmd = "\n".join(parts) + "\n"

            def _w():
                ok, err = sp.run_privileged_script(cmd, timeout=45.0)
                GLib.idle_add(lambda: (
                    win.show_toast(f"Подсветка геймпада: {label} (права сохранены навсегда)" if ok else f"Нет прав на LED: {err[:75]}"),
                    False,
                )[1])
            threading.Thread(target=_w, daemon=True).start()
        except OSError as exc:
            win.show_toast(f"Ошибка LED ({exc.strerror})")

    def _on_led(btn):
        r, g, b = btn._rgb
        _apply_led_rgb(r, g, b, btn.get_label())

    def _on_led_custom(btn, _pspec):
        c = btn.get_rgba()
        r = max(0, min(255, round(c.red * 255)))
        g = max(0, min(255, round(c.green * 255)))
        b = max(0, min(255, round(c.blue * 255)))
        _apply_led_rgb(r, g, b, f"#{r:02x}{g:02x}{b:02x}")

    rescan_btn.connect("clicked", _rescan)
    canvas_click = Gtk.GestureClick()
    canvas_click.connect("pressed", lambda *_: _rescan())
    canvas.add_controller(canvas_click)
    canvas.set_tooltip_text("Нажмите, чтобы обновить подключение геймпада")
    pad_row.connect("notify::selected", lambda *_: _open_selected_pad())
    dz_row.connect("notify::value", lambda r, _: _apply_deadzone_to_kernel(int(round(r.get_value()))))
    cal_btn.connect("clicked", _on_toggle_calib)
    reset_cal_btn.connect("clicked", _on_reset_calib)
    rumble_btn.connect("clicked", _on_rumble)
    for b in led_btns:
        b.connect("clicked", _on_led)
    led_color_btn.connect("notify::rgba", _on_led_custom)

    def _on_x360_toggle(row, _pspec):
        active = bool(row.get_active())
        bridge = CFG / "theme-hub" / "ds4-xbox360.py"
        if active:
            if not bridge.is_file():
                win.show_toast("Скрипт ds4-xbox360.py не найден")
                return
            sp.run_cmd(["systemctl", "--user", "stop", "ds4-xbox360.service"], timeout=2.0)
            sp.run_cmd(["systemctl", "--user", "reset-failed", "ds4-xbox360.service"], timeout=2.0)
            rc_s, _, err_s = sp.run_cmd([
                "systemd-run", "--user", "--unit=ds4-xbox360",
                "--description=DualShock to Xbox 360 Bridge",
                "python3", str(bridge), "--wait",
            ], timeout=4.0)
            win.show_toast("Режим Xbox 360 включён (с полной вибрацией)" if rc_s == 0 else f"Ошибка: {err_s[:60]}")
        else:
            sp.run_cmd(["systemctl", "--user", "stop", "ds4-xbox360.service"], timeout=2.5)
            sp.run_cmd(["pkill", "-f", "[d]s4-xbox360\\.py"], timeout=2.0)
            win.show_toast("Режим Xbox 360 выключен — возвращён нативный DualShock")
        GLib.timeout_add(450, lambda: (_rescan(), False)[1])

    x360_sw.connect("notify::active", _on_x360_toggle)

    def _on_map(*_):
        _open_selected_pad()
        if state["timer_id"] == 0:
            state["timer_id"] = GLib.timeout_add(16, _poll_events)

    def _on_unmap(*_):
        if state["timer_id"]:
            GLib.source_remove(state["timer_id"])
            state["timer_id"] = 0
        _stop_active_rumble()
        _close_fd()

    page.connect("map", _on_map)
    page.connect("unmap", _on_unmap)
    _rescan()
    state["timer_id"] = GLib.timeout_add(16, _poll_events)
    return page
