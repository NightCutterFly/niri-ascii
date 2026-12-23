#!/usr/bin/env python3
"""
ASCII Lock & Greetd Login Screen for Niri (GTK4 + Gtk4SessionLock + Gtk4LayerShell + C core).

Stages:
  1. Live Desktop -> Colored ASCII mosaic crystallization (radial scanner wave)
  2. Smooth cell-by-cell density/color morph into chosen ASCII animation + HUD box build-up
  3. Seamless 60/120 FPS ASCII animation + interactive password HUD (PAM or greetd)
  4. Instant 0ms handoff to transparent click-through overlay + gravity shatter over live desktop
"""

from __future__ import annotations

import os
import sys

# gtk4-layer-shell MUST be preloaded before libwayland-client (loaded by GTK4 / ascii_core.so)
_LAYER_SO = "/usr/lib/libgtk4-layer-shell.so"
if os.path.exists(_LAYER_SO) and _LAYER_SO not in os.environ.get("LD_PRELOAD", ""):
    _cur = os.environ.get("LD_PRELOAD", "")
    os.environ["LD_PRELOAD"] = f"{_LAYER_SO}:{_cur}" if _cur else _LAYER_SO
    os.execv(sys.executable, [sys.executable, *sys.argv])

import argparse
import ctypes
import ctypes.util
import datetime as dt_mod
import fcntl
import json
import math
import pwd
import socket
import stat
import struct
import tempfile
import threading
import time
from pathlib import Path
import numpy as np

import cairo
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
gi.require_version("Gtk4SessionLock", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Gtk4LayerShell, Gtk4SessionLock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from atlas import (  # noqa: E402
    CELL_H,
    CELL_W,
    CHAR_TO_GLYPH,
    DEFAULT_COLS,
    DEFAULT_ROWS,
    G_BSLASH,
    G_DASH,
    G_PIPE,
    G_SLASH,
    G_SPACE,
    NO_GLYPH,
    NUM_GLYPHS,
    PARTICLE_DTYPE,
    RAMP_GLYPHS,
    build_glyph_atlas,
    glyph_id,
    load_core_lib,
)
from converter import (  # noqa: E402
    getpass_user,
    hex_to_u32,
    load_active_theme_colors,
    load_config,
    pick_animation_for_session,
)

HANDOFF_PATH = Path("/dev/shm/ascii-login-handoff.bin")
HANDOFF_MAGIC = b"ASHNDOFF"

WEEKDAYS_RU = ("ПН", "ВТ", "СР", "ЧТ", "ПТ", "СБ", "ВС")
MONTHS_RU = ("ЯНВ", "ФЕВ", "МАР", "АПР", "МАЯ", "ИЮН", "ИЮЛ", "АВГ", "СЕН", "ОКТ", "НОЯ", "ДЕК")

LOCK_CSS = """
window, window * {
  background: transparent;
  background-color: transparent;
  border: none;
  box-shadow: none;
  outline: none;
}
"""


# ============================================================================
# Non-blocking PAM Authenticator (ctypes libpam.so.0 + libc calloc/strdup)
# ============================================================================

class PamMessage(ctypes.Structure):
    _fields_ = [("msg_style", ctypes.c_int), ("msg", ctypes.c_char_p)]


class PamResponse(ctypes.Structure):
    _fields_ = [("resp", ctypes.c_char_p), ("resp_retcode", ctypes.c_int)]


CONV_FUNC = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(ctypes.POINTER(PamMessage)),
    ctypes.POINTER(ctypes.POINTER(PamResponse)),
    ctypes.c_void_p,
)


class PamConv(ctypes.Structure):
    _fields_ = [("conv", CONV_FUNC), ("appdata_ptr", ctypes.c_void_p)]


def pam_verify_password(username: str, password: str) -> bool:
    try:
        libpam = ctypes.CDLL("libpam.so.0")
        libc = ctypes.CDLL("libc.so.6")
    except OSError:
        return False

    libc.calloc.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
    libc.calloc.restype = ctypes.c_void_p
    libc.strdup.argtypes = [ctypes.c_char_p]
    libc.strdup.restype = ctypes.c_void_p

    libpam.pam_start.argtypes = [
        ctypes.c_char_p, ctypes.c_char_p, ctypes.POINTER(PamConv), ctypes.POINTER(ctypes.c_void_p)
    ]
    libpam.pam_start.restype = ctypes.c_int
    libpam.pam_authenticate.argtypes = [ctypes.c_void_p, ctypes.c_int]
    libpam.pam_authenticate.restype = ctypes.c_int
    libpam.pam_acct_mgmt.argtypes = [ctypes.c_void_p, ctypes.c_int]
    libpam.pam_acct_mgmt.restype = ctypes.c_int
    libpam.pam_end.argtypes = [ctypes.c_void_p, ctypes.c_int]
    libpam.pam_end.restype = ctypes.c_int

    pw_bytes = password.encode("utf-8")

    @CONV_FUNC
    def _conv(n_msg, msg_list, resp_ptr, _appdata):
        if n_msg <= 0:
            return 0
        arr_mem = libc.calloc(n_msg, ctypes.sizeof(PamResponse))
        if not arr_mem:
            return 19  # PAM_CONV_ERR
        resp_arr = ctypes.cast(arr_mem, ctypes.POINTER(PamResponse))
        for i in range(n_msg):
            m = msg_list[i].contents
            # PAM_PROMPT_ECHO_OFF = 1, PAM_PROMPT_ECHO_ON = 2
            if m.msg_style in (1, 2):
                dup = libc.strdup(pw_bytes)
                resp_arr[i].resp = ctypes.cast(dup, ctypes.c_char_p)
            else:
                resp_arr[i].resp = None
            resp_arr[i].resp_retcode = 0
        resp_ptr[0] = resp_arr
        return 0

    conv = PamConv(_conv, None)
    user_b = username.encode("utf-8")

    # Используем строго собственный PAM-сервис ascii-lock без перебора других сервисов.
    # Вызываем pam_acct_mgmt() после pam_authenticate() для проверки статуса учётной записи.
    service = b"ascii-lock"
    if not (os.path.isfile("/etc/pam.d/ascii-lock") or os.path.isfile("/usr/lib/pam.d/ascii-lock")):
        return False
    handle = ctypes.c_void_p()
    rc = libpam.pam_start(service, user_b, ctypes.byref(conv), ctypes.byref(handle))
    if rc == 0 and handle.value:
        auth_rc = libpam.pam_authenticate(handle, 0)
        if auth_rc == 0:
            auth_rc = libpam.pam_acct_mgmt(handle, 0)
        libpam.pam_end(handle, auth_rc)
        return auth_rc == 0
    return False


# ============================================================================
# Greetd IPC Client (GREETD_SOCK JSON protocol)
# ============================================================================

def _greetd_roundtrip(sock: socket.socket, req: dict) -> dict:
    data = json.dumps(req).encode("utf-8")
    sock.sendall(struct.pack("=I", len(data)) + data)
    hdr = b""
    while len(hdr) < 4:
        chunk = sock.recv(4 - len(hdr))
        if not chunk:
            raise ConnectionError("greetd socket closed")
        hdr += chunk
    (length,) = struct.unpack("=I", hdr)
    body = b""
    while len(body) < length:
        chunk = sock.recv(length - len(body))
        if not chunk:
            raise ConnectionError("greetd socket truncated")
        body += chunk
    return json.loads(body.decode("utf-8"))


def greetd_authenticate_and_prepare(username: str, password: str) -> tuple[bool, socket.socket | None, str]:
    sock_path = os.environ.get("GREETD_SOCK", "")
    if not sock_path:
        return False, None, "GREETD_SOCK не задан"
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(8.0)
    try:
        s.connect(sock_path)
        resp = _greetd_roundtrip(s, {"type": "create_session", "username": username})
        for _ in range(6):
            rtype = resp.get("type")
            if rtype == "auth_message":
                mtype = resp.get("auth_message_type", "")
                ans = password if mtype in ("secret", "visible") else None
                resp = _greetd_roundtrip(s, {"type": "post_auth_message_response", "response": ans})
            elif rtype == "success":
                return True, s, ""
            elif rtype == "error":
                desc = resp.get("description", "Ошибка входа")
                try:
                    _greetd_roundtrip(s, {"type": "cancel_session"})
                except Exception:
                    pass
                s.close()
                return False, None, desc
            else:
                break
        try:
            _greetd_roundtrip(s, {"type": "cancel_session"})
        except Exception:
            pass
        s.close()
        return False, None, "Не удалось завершить вход"
    except Exception as exc:
        try:
            s.close()
        except Exception:
            pass
        return False, None, str(exc)


def greetd_start_niri(sock: socket.socket) -> bool:
    try:
        cmd = ["niri-session"] if Path("/usr/bin/niri-session").exists() else ["niri", "--session"]
        resp = _greetd_roundtrip(
            sock,
            {
                "type": "start_session",
                "cmd": cmd,
                "env": ["XDG_SESSION_TYPE=wayland", "XDG_CURRENT_DESKTOP=niri"],
            },
        )
        sock.close()
        return resp.get("type") == "success"
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        return False


def detect_default_login_user() -> str:
    cur = getpass_user()
    if cur and cur not in ("greeter", "root", "sddm", "gdm"):
        return cur
    try:
        users = [
            p.pw_name for p in pwd.getpwall()
            if 1000 <= p.pw_uid < 60000 and not p.pw_shell.endswith(("nologin", "false"))
        ]
        if users:
            return users[0]
    except Exception:
        pass
    return "user"


def read_battery_label() -> str:
    ps_root = Path("/sys/class/power_supply")
    if not ps_root.is_dir():
        return ""
    for bat in sorted(ps_root.glob("BAT*")):
        try:
            cap = int((bat / "capacity").read_text().strip())
            st = (bat / "status").read_text().strip().lower()
            mark = "+" if st in ("charging", "full") else ""
            return f"БАТ {cap}%{mark}"
        except Exception:
            continue
    return ""


# ============================================================================
# Particle Handoff Serialization (/dev/shm/ascii-login-handoff.bin)
# ============================================================================

def save_handoff_particles(particles: np.ndarray, cols: int, rows: int, bg_u32: int) -> None:
    tmp_path = None
    try:
        hdr = struct.pack("<8sIIIId", HANDOFF_MAGIC, len(particles), cols, rows, bg_u32, time.time())
        fd, tmp_name = tempfile.mkstemp(prefix=".ascii-handoff-", suffix=".tmp", dir=str(HANDOFF_PATH.parent))
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "wb") as fh:
            fh.write(hdr)
            fh.write(particles.tobytes())
        os.chmod(tmp_path, 0o644)
        tmp_path.replace(HANDOFF_PATH)
    except OSError:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def load_handoff_particles(max_age_sec: float = 18.0) -> tuple[np.ndarray, int, int, int] | None:
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(HANDOFF_PATH), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read()
        fd = -1
        try:
            HANDOFF_PATH.unlink()
        except OSError:
            pass
        hdr_size = struct.calcsize("<8sIIIId")
        if len(raw) < hdr_size:
            return None
        magic, count, cols, rows, bg_u32, ts = struct.unpack("<8sIIIId", raw[:hdr_size])
        if magic != HANDOFF_MAGIC or not math.isfinite(ts) or (time.time() - ts) > max_age_sec:
            return None
        arr = np.frombuffer(raw[hdr_size:], dtype=PARTICLE_DTYPE, count=count).copy()
        if len(arr) > 0:
            valid = np.isfinite(arr["max_life"]) & (arr["max_life"] > 0.001) & np.isfinite(arr["life"]) & (arr["life"] > 0.0)
            arr = arr[valid]
        if len(arr) == 0:
            return None
        return arr, int(cols), int(rows), int(bg_u32)
    except Exception:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        return None


# ============================================================================
# Main ASCII Lock / Demo / Greeter / Startup-Shatter Application
# ============================================================================

class AsciiLockApp(Gtk.Application):
    STAGE1_DUR = 0.62   # Live desktop -> colored ASCII mosaic
    STAGE2_DUR = 0.80   # Desktop ASCII -> Video Frame 0 morph + HUD construction
    SHATTER_DUR = 0.90  # Gravity shatter over live desktop

    def __init__(self, args: argparse.Namespace):
        app_id = None  # Non-unique so --demo and --startup-shatter never clash with D-Bus names
        super().__init__(application_id=app_id, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.args = args
        self.mode = (
            "startup-shatter" if args.startup_shatter
            else "greeter" if args.greeter
            else "demo" if args.demo
            else "lock"
        )

        self.lib = load_core_lib()
        self.atlas = build_glyph_atlas()
        self.cfg = load_config()
        self.palette = load_active_theme_colors()

        self.bg_u32 = hex_to_u32(self.palette.get("bg", "#07080b"), 0x07080B)
        # Keep CRT background deep dark even on bright themes so phosphor ASCII pops
        br = min(18, (self.bg_u32 >> 16) & 0xFF)
        bg = min(20, (self.bg_u32 >> 8) & 0xFF)
        bb = min(26, self.bg_u32 & 0xFF)
        self.bg_u32 = (br << 16) | (bg << 8) | bb

        self.accent_u32 = hex_to_u32(self.palette.get("accent", "#7dcfff"), 0x7DCFFF)
        self.fg_u32 = hex_to_u32(self.palette.get("fg", "#e8ecf2"), 0xE8ECF2)
        self.warn_u32 = hex_to_u32(self.palette.get("warn", "#ff6b7b"), 0xFF6B7B)

        cm_str = str(self.cfg.get("color_mode", "original"))
        self.color_mode = {"original": 0, "theme": 1, "blend": 2}.get(cm_str, 0)
        self.scanlines = 1 if self.cfg.get("scanlines", True) else 0

        self.cols = DEFAULT_COLS
        self.rows = DEFAULT_ROWS
        self.buf_w = self.cols * CELL_W
        self.buf_h = self.rows * CELL_H

        # Double-buffered ARGB32 surfaces so GSK snapshots never collide with active C writes
        self.frame_bufs = [
            np.zeros((self.buf_h, self.buf_w), dtype=np.uint32),
            np.zeros((self.buf_h, self.buf_w), dtype=np.uint32),
        ]
        self.front_idx = 0

        # HUD buffers
        self.hud_glyph = np.full((self.rows, self.cols), NO_GLYPH, dtype=np.uint8)
        self.hud_fg = np.zeros((self.rows, self.cols), dtype=np.uint32)
        self.hud_bg = np.zeros((self.rows, self.cols), dtype=np.uint32)

        # Auth & UI state
        self.username = detect_default_login_user()
        self.editing_user = False
        self.password_chars: list[str] = []
        self.verifying = False
        self.error_until = 0.0
        self.error_msg = ""
        self.last_type_ts = 0.0
        self.kb_layout = "EN"
        self.caps_lock = False
        self.battery_str = read_battery_label()
        self.last_bat_check = time.monotonic()

        # Animation & stage state (accumulated clamped clocks prevent any frame-skip stutter)
        self.t_start = 0.0
        self.anim_elapsed = 0.0
        self.last_tick_t = 0.0
        self.shattering = False
        self.shatter_start = 0.0
        self.shatter_elapsed = 0.0
        self.shatter_last_t = 0.0
        self.particles: np.ndarray | None = None

        self.desktop_argb: np.ndarray | None = None
        self.desk_rgb = np.zeros((self.rows, self.cols, 3), dtype=np.uint8)
        self.desk_dens = np.zeros((self.rows, self.cols), dtype=np.uint8)
        self.desk_glyph = np.full((self.rows, self.cols), G_SPACE, dtype=np.uint8)

        self.anim = None
        self.anim_meta: dict = {}

        self.lock_inst: Gtk4SessionLock.Instance | None = None
        self.lock_windows: list[Gtk.Window] = []
        self.overlay_win: Gtk.Window | None = None
        self.draw_areas: list[Gtk.DrawingArea] = []

        if self.mode == "startup-shatter":
            hp = load_handoff_particles()
            if hp is None:
                # Nothing to shatter — exit cleanly in 0ms
                sys.exit(0)
            self.particles, _, _, self.bg_u32 = hp
            self.shattering = True
        else:
            self._prepare_desktop_and_video()

    def _prepare_desktop_and_video(self) -> None:
        u8_p = ctypes.POINTER(ctypes.c_uint8)
        captured = False

        if self.mode in ("lock", "demo"):
            raw = np.zeros((self.buf_h, self.buf_w, 4), dtype=np.uint8)
            rc = self.lib.capture_screen_bgra(raw.ctypes.data_as(u8_p), self.buf_w, self.buf_h)
            if rc == 0:
                captured = True
                self.desktop_argb = raw.view(np.uint32).reshape((self.buf_h, self.buf_w))
                self.lib.analyze_bgra_cells(
                    raw.ctypes.data_as(u8_p), self.buf_w, self.buf_h,
                    self.cols, self.rows, CELL_W, CELL_H,
                    self.desk_rgb.ctypes.data_as(u8_p),
                    self.desk_dens.ctypes.data_as(u8_p),
                    self.desk_glyph.ctypes.data_as(u8_p),
                    RAMP_GLYPHS.ctypes.data_as(u8_p), len(RAMP_GLYPHS),
                    G_DASH, G_PIPE, G_SLASH, G_BSLASH,
                )

        if not captured:
            # Greeter or fallback: synthesize subtle cyber phosphor noise grid for Stage 2 morph
            rng = np.random.default_rng(int(time.time() * 1000) & 0xFFFF)
            d = rng.choice([0, 0, 1, 2, 3, 5], size=(self.rows, self.cols), p=[0.45, 0.25, 0.12, 0.08, 0.06, 0.04]).astype(np.uint8)
            self.desk_dens[:] = d
            self.desk_glyph[:] = RAMP_GLYPHS[d]
            ar = (self.accent_u32 >> 16) & 0xFF
            ag = (self.accent_u32 >> 8) & 0xFF
            ab = self.accent_u32 & 0xFF
            scale = (d.astype(np.float32) / 10.0)[..., None]
            self.desk_rgb[:] = np.clip(np.array([ar, ag, ab], dtype=np.float32) * scale, 0, 255).astype(np.uint8)

        self.anim, self.anim_meta = pick_animation_for_session(override_id=self.args.anim)
        # Warm up frame 0 pages + OpenMP thread pool + pre-render initial frame BEFORE mapping window
        if self.anim is not None and self.anim.frames > 0:
            _ = int(self.anim.rgb[0, 0, 0, 0])
            if self.desktop_argb is not None:
                np.copyto(self.frame_bufs[0], self.desktop_argb)
                self.front_idx = 0

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        prov = Gtk.CssProvider()
        prov.load_from_string(LOCK_CSS)
        dpy = Gdk.Display.get_default()
        if dpy:
            Gtk.StyleContext.add_provider_for_display(
                dpy, prov, Gtk.STYLE_PROVIDER_PRIORITY_USER
            )

    def do_activate(self) -> None:
        self.t_start = 0.0
        self.anim_elapsed = 0.0
        self.last_tick_t = 0.0
        self._sync_keyboard_indicators()

        if self.mode == "startup-shatter":
            self.shatter_start = 0.0
            self.shatter_last_t = 0.0
            # Pre-render frame 0 (t=0.0, exact match of locked screen) BEFORE presenting window
            self._render_shatter_step_at(0.0, 0.0)
            self._spawn_clickthrough_shatter_window()
            # Flush Wayland requests so layer-shell surface is registered with Niri before lock unlocks
            dpy = Gdk.Display.get_default()
            if dpy is not None:
                try:
                    dpy.sync()
                except Exception:
                    pass
            if self.args.ready_file:
                try:
                    Path(self.args.ready_file).write_text("1", encoding="utf-8")
                except OSError:
                    pass
            # Safety timeout so shatter overlay can never linger if monitor is asleep
            GLib.timeout_add(1600, lambda: (self.quit(), False)[1])
            return

        if self.mode in ("demo", "greeter"):
            self._spawn_interactive_overlay_window()
            return

        # Real session lock via ext-session-lock-v1
        if not Gtk4SessionLock.is_supported():
            sys.exit(2)
        self.hold()
        self.lock_inst = Gtk4SessionLock.Instance.new()
        self.lock_inst.connect("monitor", self._on_lock_monitor)
        self.lock_inst.connect("failed", self._on_lock_failed)
        self.lock_inst.connect("unlocked", self._on_session_unlocked)
        if not self.lock_inst.lock():
            sys.exit(2)

    def _on_lock_failed(self, _inst) -> None:
        sys.exit(2)

    def _on_session_unlocked(self, _inst) -> None:
        for w in list(self.lock_windows):
            try:
                w.destroy()
            except Exception:
                pass
        self.lock_windows.clear()
        self.quit()

    def _make_drawing_area(self, interactive: bool = True) -> Gtk.DrawingArea:
        area = Gtk.DrawingArea()
        area.set_hexpand(True)
        area.set_vexpand(True)
        area.set_can_target(interactive)
        area.set_focusable(interactive)
        area.set_draw_func(self._on_draw)
        if not self.draw_areas:
            # Primary area drives frame updates
            area.add_tick_callback(self._on_tick)
        self.draw_areas.append(area)
        return area

    def _attach_key_controller(self, win: Gtk.Window) -> None:
        ctrl = Gtk.EventControllerKey()
        ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        ctrl.connect("key-pressed", self._on_key_pressed)
        ctrl.connect("key-released", self._on_key_released)
        win.add_controller(ctrl)

    def _on_lock_monitor(self, inst: Gtk4SessionLock.Instance, monitor: Gdk.Monitor) -> None:
        win = Gtk.Window(application=self)
        inst.assign_window_to_monitor(win, monitor)
        area = self._make_drawing_area(interactive=True)
        win.set_child(area)
        self._attach_key_controller(win)
        self.lock_windows.append(win)
        win.present()
        area.grab_focus()

    def _spawn_interactive_overlay_window(self) -> None:
        win = Gtk.Window(application=self)
        Gtk4LayerShell.init_for_window(win)
        Gtk4LayerShell.set_namespace(win, "ascii-lock-overlay")
        Gtk4LayerShell.set_layer(win, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_exclusive_zone(win, -1)
        Gtk4LayerShell.set_keyboard_mode(win, Gtk4LayerShell.KeyboardMode.EXCLUSIVE)
        for edge in (
            Gtk4LayerShell.Edge.TOP,
            Gtk4LayerShell.Edge.BOTTOM,
            Gtk4LayerShell.Edge.LEFT,
            Gtk4LayerShell.Edge.RIGHT,
        ):
            Gtk4LayerShell.set_anchor(win, edge, True)

        area = self._make_drawing_area(interactive=True)
        win.set_child(area)
        self._attach_key_controller(win)
        self.overlay_win = win
        win.present()
        area.grab_focus()

    def _make_window_clickthrough(self, win: Gtk.Window) -> None:
        win.set_can_target(False)
        Gtk4LayerShell.set_keyboard_mode(win, Gtk4LayerShell.KeyboardMode.NONE)
        surf = win.get_surface()
        if surf is not None:
            try:
                surf.set_input_region(cairo.Region())
            except Exception:
                pass

    def _spawn_clickthrough_shatter_window(self) -> None:
        self.draw_areas.clear()
        win = Gtk.Window(application=self)
        Gtk4LayerShell.init_for_window(win)
        Gtk4LayerShell.set_namespace(win, "ascii-shatter")
        Gtk4LayerShell.set_layer(win, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_exclusive_zone(win, -1)
        Gtk4LayerShell.set_keyboard_mode(win, Gtk4LayerShell.KeyboardMode.NONE)
        for edge in (
            Gtk4LayerShell.Edge.TOP,
            Gtk4LayerShell.Edge.BOTTOM,
            Gtk4LayerShell.Edge.LEFT,
            Gtk4LayerShell.Edge.RIGHT,
        ):
            Gtk4LayerShell.set_anchor(win, edge, True)

        area = self._make_drawing_area(interactive=False)
        win.set_child(area)
        win.connect("realize", lambda w: self._make_window_clickthrough(w))
        self.overlay_win = win
        win.present()
        self._make_window_clickthrough(win)

    # ========================================================================
    # Keyboard & Auth Handling
    # ========================================================================

    def _sync_keyboard_indicators(self) -> None:
        try:
            dpy = Gdk.Display.get_default()
            if not dpy:
                return
            kbd = dpy.get_default_seat().get_keyboard()
            if not kbd:
                return
            self.caps_lock = bool(kbd.get_caps_lock_state())
            names = kbd.get_layout_names() or []
            idx = kbd.get_active_layout_index()
            if 0 <= idx < len(names):
                nm = names[idx].lower()
                if "rus" in nm or "ru" == nm[:2] or "рус" in nm:
                    self.kb_layout = "RU"
                else:
                    self.kb_layout = "EN"
        except Exception:
            pass

    def _on_key_released(self, _ctrl, _keyval, _keycode, _state) -> None:
        self._sync_keyboard_indicators()

    def _on_key_pressed(self, _ctrl, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        if self.shattering:
            return False
        self._sync_keyboard_indicators()

        if self.mode == "demo" and keyval == Gdk.KEY_Escape:
            self._begin_shatter_unlock()
            return True

        if self.verifying:
            return True

        if keyval == Gdk.KEY_Escape:
            self.password_chars.clear()
            self.editing_user = False
            return True

        if self.mode == "greeter" and keyval == Gdk.KEY_Tab:
            self.editing_user = not self.editing_user
            return True

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.editing_user:
                self.editing_user = False
                return True
            self._submit_password()
            return True

        if keyval == Gdk.KEY_BackSpace:
            if self.editing_user:
                if self.username:
                    self.username = self.username[:-1]
            elif self.password_chars:
                self.password_chars.pop()
            self.last_type_ts = time.monotonic()
            return True

        ctrl_down = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl_down and keyval in (Gdk.KEY_u, Gdk.KEY_U, Gdk.KEY_w, Gdk.KEY_W):
            if self.editing_user:
                self.username = ""
            else:
                self.password_chars.clear()
            self.last_type_ts = time.monotonic()
            return True

        cp = Gdk.keyval_to_unicode(keyval)
        if cp >= 32 and cp != 127 and not ctrl_down and not (state & Gdk.ModifierType.ALT_MASK):
            ch = chr(cp)
            if "А" <= ch <= "я" or ch in ("Ё", "ё"):
                self.kb_layout = "RU"
            elif "A" <= ch <= "Z" or "a" <= ch <= "z":
                self.kb_layout = "EN"

            if self.editing_user:
                if len(self.username) < 28 and (ch.isalnum() or ch in ("-", "_", ".")):
                    self.username += ch
            else:
                if len(self.password_chars) < 128:
                    self.password_chars.append(ch)
            self.last_type_ts = time.monotonic()
            self.error_until = 0.0
            return True

        return False

    def _submit_password(self) -> None:
        if self.mode == "demo":
            self._begin_shatter_unlock()
            return

        pw = "".join(self.password_chars)
        if not pw:
            self.error_msg = "ВВЕДИТЕ ПАРОЛЬ"
            self.error_until = time.monotonic() + 0.55
            return

        self.verifying = True
        user = self.username.strip() or detect_default_login_user()

        if self.mode == "greeter":
            def _worker_greeter():
                ok, sock, err = greetd_authenticate_and_prepare(user, pw)
                GLib.idle_add(self._on_greeter_result, ok, sock, err)

            threading.Thread(target=_worker_greeter, daemon=True).start()
        else:
            def _worker_pam():
                ok = pam_verify_password(user, pw)
                GLib.idle_add(self._on_pam_result, ok)

            threading.Thread(target=_worker_pam, daemon=True).start()

    def _on_pam_result(self, ok: bool) -> bool:
        self.verifying = False
        self.password_chars.clear()
        if ok:
            self._begin_shatter_unlock()
        else:
            self.error_msg = "ДОСТУП ЗАПРЕЩЁН · НЕВЕРНЫЙ ПАРОЛЬ"
            self.error_until = time.monotonic() + 0.75
        return False

    def _on_greeter_result(self, ok: bool, sock: socket.socket | None, _err: str) -> bool:
        self.verifying = False
        self.password_chars.clear()
        if ok and sock is not None:
            particles = self._snapshot_particles_now()
            save_handoff_particles(particles, self.cols, self.rows, self.bg_u32)
            greetd_start_niri(sock)
            try:
                import subprocess
                subprocess.Popen(
                    ["niri", "msg", "action", "quit", "--skip-confirmation"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
            self.quit()
        else:
            self.error_msg = "ОШИБКА ВХОДА · ПРОВЕРЬТЕ ПАРОЛЬ"
            self.error_until = time.monotonic() + 0.80
        return False

    # ========================================================================
    # HUD Terminal Box Construction & Rendering
    # ========================================================================

    def _put_hud_str(self, row: int, col: int, text: str, fg_argb: int, max_chars: int = -1) -> None:
        if not (0 <= row < self.rows):
            return
        if max_chars >= 0:
            text = text[:max_chars]
        for i, ch in enumerate(text):
            c = col + i
            if 0 <= c < self.cols:
                self.hud_glyph[row, c] = glyph_id(ch)
                self.hud_fg[row, c] = fg_argb

    def _build_hud(self, now: float, hud_prog: float) -> None:
        self.hud_glyph.fill(NO_GLYPH)
        self.hud_fg.fill(0)
        self.hud_bg.fill(0)
        if hud_prog <= 0.01:
            return

        # Horizontal shake on wrong password
        shake_dx = 0
        in_error = now < self.error_until
        if in_error:
            rem = self.error_until - now
            shake_dx = int(round(math.sin(rem * 58.0) * 3.0 * min(1.0, rem * 2.0)))

        box_w = 64
        box_h = 10
        x0 = (self.cols - box_w) // 2 + shake_dx
        y0 = 56  # Lower section (rows 56..65), keeping center artwork 100% clear!
        x1 = x0 + box_w - 1
        y1 = y0 + box_h - 1
        cx_mid = (x0 + x1) // 2
        cy_mid = (y0 + y1) // 2

        # Phase 1 (0.0..0.35): horizontal beam expands from center
        h_span = min(1.0, hud_prog / 0.35)
        cur_half_w = max(1, int(round((box_w // 2) * h_span)))
        lx = max(0, cx_mid - cur_half_w)
        rx = min(self.cols - 1, cx_mid + cur_half_w - 1)

        # Phase 2 (0.25..0.65): vertical unfold from cy_mid to y0..y1
        v_span = max(0.0, min(1.0, (hud_prog - 0.22) / 0.42))
        cur_half_h = int(round((box_h // 2) * v_span))
        ty = max(y0, cy_mid - cur_half_h)
        by = min(y1, cy_mid + cur_half_h - (0 if cur_half_h == box_h // 2 else 0))
        if v_span >= 0.99:
            ty, by = y0, y1

        # Backdrop alpha inside unfolded area
        bg_alpha = int(218 * min(1.0, hud_prog * 1.25))
        box_bg_col = (bg_alpha << 24) | 0x080A10
        for r in range(ty, by + 1):
            if 0 <= r < self.rows:
                self.hud_bg[r, max(0, lx):min(self.cols, rx + 1)] = box_bg_col

        border_rgb = self.warn_u32 if in_error else self.accent_u32
        border_fg = 0xFF000000 | border_rgb
        dim_fg = (195 << 24) | self.fg_u32
        bright_fg = 0xFF000000 | self.fg_u32
        accent_fg = 0xFF000000 | self.accent_u32
        warn_fg = 0xFF000000 | self.warn_u32

        # Draw unfolded outer double frame
        if ty == by:
            for c in range(lx, rx + 1):
                self.hud_glyph[ty, c] = glyph_id("═")
                self.hud_fg[ty, c] = border_fg
            return

        for c in range(lx + 1, rx):
            self.hud_glyph[ty, c] = glyph_id("═")
            self.hud_fg[ty, c] = border_fg
            self.hud_glyph[by, c] = glyph_id("═")
            self.hud_fg[by, c] = border_fg
        for r in range(ty + 1, by):
            self.hud_glyph[r, lx] = glyph_id("║")
            self.hud_fg[r, lx] = border_fg
            self.hud_glyph[r, rx] = glyph_id("║")
            self.hud_fg[r, rx] = border_fg

        self.hud_glyph[ty, lx] = glyph_id("╔")
        self.hud_fg[ty, lx] = border_fg
        self.hud_glyph[ty, rx] = glyph_id("╗")
        self.hud_fg[ty, rx] = border_fg
        self.hud_glyph[by, lx] = glyph_id("╚")
        self.hud_fg[by, lx] = border_fg
        self.hud_glyph[by, rx] = glyph_id("╝")
        self.hud_fg[by, rx] = border_fg

        if hud_prog < 0.55:
            return

        # Phase 3 (0.55..1.0): Type-in contents & inner password box
        text_reveal = min(1.0, max(0.0, (hud_prog - 0.55) / 0.44))

        def rev_len(s: str) -> int:
            return len(s) if text_reveal >= 0.995 else int(round(len(s) * text_reveal))

        dt_now = dt_mod.datetime.now()
        wd = WEEKDAYS_RU[dt_now.weekday()]
        mo = MONTHS_RU[dt_now.month - 1]
        hdr_title = f"╡ {dt_now:%H:%M} ▪ {wd} {dt_now.day:02d} {mo} ╞"
        hx = x0 + (box_w - len(hdr_title)) // 2
        self._put_hud_str(y0, hx, hdr_title, bright_fg, rev_len(hdr_title))

        # Row y0 + 2: User + Layout / Caps
        u_prefix = "▸ ВХОД В NIRI : " if self.mode == "greeter" else "▸ СЕАНС : "
        u_cur = "█" if self.editing_user and (int(now * 3.0) % 2 == 0) else ""
        left_info = f"{u_prefix}{self.username}{u_cur}"
        self._put_hud_str(y0 + 2, x0 + 4, left_info, accent_fg if self.editing_user else bright_fg, rev_len(left_info))

        caps_tag = " [CAPS]" if self.caps_lock else ""
        lay_tag = f"[{self.kb_layout}]"
        if caps_tag:
            self._put_hud_str(y0 + 2, x1 - 4 - len(lay_tag) - len(caps_tag), caps_tag, warn_fg)
        self._put_hud_str(y0 + 2, x1 - 4 - len(lay_tag), lay_tag, accent_fg, rev_len(lay_tag))

        # Rows y0 + 4..6: Inner password input box
        ix0 = x0 + 4
        ix1 = x1 - 4
        iw = ix1 - ix0 + 1
        pulse = max(0.0, 1.0 - (now - self.last_type_ts) / 0.16)
        in_border_col = warn_fg if in_error else (accent_fg if (pulse > 0.1 or self.verifying) else (225 << 24 | self.accent_u32))

        in_span = iw if text_reveal >= 0.995 else max(2, int(round(iw * text_reveal)))
        for i in range(in_span):
            c = ix0 + i
            ch_t = "┌" if i == 0 else ("┐" if i == iw - 1 else "─")
            ch_b = "└" if i == 0 else ("┘" if i == iw - 1 else "─")
            self.hud_glyph[y0 + 4, c] = glyph_id(ch_t)
            self.hud_fg[y0 + 4, c] = in_border_col
            self.hud_glyph[y0 + 6, c] = glyph_id(ch_b)
            self.hud_fg[y0 + 6, c] = in_border_col

        self.hud_glyph[y0 + 5, ix0] = glyph_id("│")
        self.hud_fg[y0 + 5, ix0] = in_border_col
        if in_span >= iw:
            self.hud_glyph[y0 + 5, ix1] = glyph_id("│")
            self.hud_fg[y0 + 5, ix1] = in_border_col

        # Darker recessed input field background
        self.hud_bg[y0 + 5, ix0 + 1:ix1] = (238 << 24) | 0x040508

        if text_reveal > 0.35:
            prompt = " ПАРОЛЬ ▸ "
            self._put_hud_str(y0 + 5, ix0 + 2, prompt, accent_fg)
            px = ix0 + 2 + len(prompt)
            avail = (ix1 - 2) - px

            if self.verifying:
                spin = ("◐", "◓", "◑", "◒")
                dots = "." * (1 + int(now * 6) % 3)
                msg = f"ПРОВЕРКА ДОСТУПА{dots}"
                self._put_hud_str(y0 + 5, px, msg, accent_fg)
            elif in_error:
                glitch_pool = "#$%&?!*+xX@"
                gl = "".join(glitch_pool[(i * 7 + int(now * 40)) % len(glitch_pool)] for i in range(14))
                self._put_hud_str(y0 + 5, px, gl, warn_fg)
            else:
                n_pw = len(self.password_chars)
                vis_n = min(n_pw, max(1, avail - 7))
                bullets = "•" * vis_n
                self._put_hud_str(y0 + 5, px, bullets, bright_fg)
                cur_on = (not self.editing_user) and (math.sin(now * 6.5) > -0.25 or pulse > 0.05)
                if cur_on and (px + vis_n < ix1 - 1):
                    self.hud_glyph[y0 + 5, px + vis_n] = glyph_id("█")
                    self.hud_fg[y0 + 5, px + vis_n] = accent_fg
                if n_pw > 0:
                    cnt = f"[{n_pw:02d}]"
                    self._put_hud_str(y0 + 5, ix1 - 1 - len(cnt), cnt, dim_fg)

        # Row y0 + 8: Status footer + Battery
        if now - self.last_bat_check > 15.0:
            self.last_bat_check = now
            self.battery_str = read_battery_label()

        if in_error:
            foot = f"◆ {self.error_msg}"
            foot_col = warn_fg
        elif self.mode == "demo":
            foot = "◆ ПРЕДПРОСМОТР ▪ ENTER / ESC - РАССЫПАТЬ"
            foot_col = accent_fg
        elif self.mode == "greeter":
            foot = "◆ ENTER - ВОЙТИ В NIRI ▪ TAB - СМЕНИТЬ ИМЯ"
            foot_col = dim_fg
        else:
            foot = "◆ ВВЕДИТЕ ПАРОЛЬ ДЛЯ РАЗБЛОКИРОВКИ"
            foot_col = dim_fg

        self._put_hud_str(y0 + 8, x0 + 4, foot, foot_col, rev_len(foot))
        if self.battery_str and not in_error:
            self._put_hud_str(
                y0 + 8,
                x1 - 4 - len(self.battery_str),
                self.battery_str,
                dim_fg,
                rev_len(self.battery_str),
            )

    # ========================================================================
    # Stage 4 Shatter Snapshot & Unlock Transition
    # ========================================================================

    def _current_video_frame_idx(self, _now: float) -> int:
        if self.anim is None or self.anim.frames <= 1:
            return 0
        t_vid = max(0.0, self.anim_elapsed - (self.STAGE1_DUR + self.STAGE2_DUR * 0.65))
        raw_f = int(t_vid * self.anim.fps)
        ls = getattr(self.anim, "loop_start", 0)
        if raw_f < ls:
            return raw_f
        loop_len = max(1, self.anim.frames - ls)
        return ls + ((raw_f - ls) % loop_len)

    def _snapshot_particles_now(self) -> np.ndarray:
        now = time.monotonic()
        f_idx = self._current_video_frame_idx(now)
        v_rgb = np.array(self.anim.rgb[f_idx], copy=True)     # (rows, cols, 3)
        v_glyph = np.array(self.anim.glyph[f_idx], copy=True) # (rows, cols)

        # Apply active color mode to video RGB so particles match exact on-screen color
        if self.color_mode != 0:
            luma = (77 * v_rgb[..., 0].astype(np.int32) + 150 * v_rgb[..., 1].astype(np.int32) + 29 * v_rgb[..., 2].astype(np.int32)) >> 8
            ar, ag, ab = (self.accent_u32 >> 16) & 0xFF, (self.accent_u32 >> 8) & 0xFF, self.accent_u32 & 0xFF
            fr, fg, fb = (self.fg_u32 >> 16) & 0xFF, (self.fg_u32 >> 8) & 0xFF, self.fg_u32 & 0xFF
            low = luma < 170
            f_low = (luma * 256) // 170
            f_hi = ((luma - 170) * 256) // 85
            tr = np.where(low, (ar * f_low) >> 8, ar + (((fr - ar) * f_hi) >> 8))
            tg = np.where(low, (ag * f_low) >> 8, ag + (((fg - ag) * f_hi) >> 8))
            tb = np.where(low, (ab * f_low) >> 8, ab + (((fb - ab) * f_hi) >> 8))
            if self.color_mode == 1:
                v_rgb[..., 0] = np.clip(tr, 0, 255)
                v_rgb[..., 1] = np.clip(tg, 0, 255)
                v_rgb[..., 2] = np.clip(tb, 0, 255)
            else:
                v_rgb[..., 0] = np.clip((v_rgb[..., 0].astype(np.int32) * 159 + tr * 97) >> 8, 0, 255)
                v_rgb[..., 1] = np.clip((v_rgb[..., 1].astype(np.int32) * 159 + tg * 97) >> 8, 0, 255)
                v_rgb[..., 2] = np.clip((v_rgb[..., 2].astype(np.int32) * 159 + tb * 97) >> 8, 0, 255)

        has_hud = (self.hud_glyph != NO_GLYPH) & (self.hud_glyph != G_SPACE) & ((self.hud_fg >> 24) > 0)
        has_vid = (v_glyph != G_SPACE) & ((v_rgb.sum(axis=-1)) > 8)

        final_glyph = np.where(has_hud, self.hud_glyph, v_glyph)
        vid_u32 = (
            (v_rgb[..., 0].astype(np.uint32) << 16)
            | (v_rgb[..., 1].astype(np.uint32) << 8)
            | v_rgb[..., 2].astype(np.uint32)
        )
        final_rgb = np.where(has_hud, self.hud_fg & 0x00FFFFFF, vid_u32)

        mask = has_hud | has_vid
        ys, xs = np.nonzero(mask)
        n = len(xs)
        if n == 0:
            return np.zeros(0, dtype=PARTICLE_DTYPE)

        rng = np.random.default_rng(int(now * 1000) & 0xFFFFFFFF)
        pts = np.zeros(n, dtype=PARTICLE_DTYPE)
        pts["x"] = (xs * CELL_W).astype(np.float32)
        pts["y"] = (ys * CELL_H).astype(np.float32)

        # Shockwave centered near HUD / lower-middle so HUD bursts first and artwork peels outward
        dx = (xs - self.cols * 0.5) / (self.cols * 0.5)
        dy = (ys - self.rows * 0.56) / (self.rows * 0.56)
        dist = np.sqrt(dx * dx + dy * dy)

        is_h = has_hud[ys, xs]
        pts["vx"] = (dx * rng.uniform(95.0, 290.0, size=n) + rng.normal(0.0, 65.0, size=n)).astype(np.float32)
        pts["vy"] = (
            np.where(is_h, rng.uniform(-240.0, -40.0, size=n), rng.uniform(-160.0, 95.0, size=n))
            + dy * 85.0
        ).astype(np.float32)
        pts["delay"] = np.where(is_h, rng.uniform(0.0, 0.04, size=n), np.clip(dist * 0.13 + rng.uniform(0.0, 0.05, size=n), 0.0, 0.18)).astype(np.float32)
        max_l = rng.uniform(0.52, 0.84, size=n).astype(np.float32)
        pts["life"] = max_l
        pts["max_life"] = max_l
        pts["rgb"] = final_rgb[ys, xs]
        pts["bg_argb"] = np.where(is_h, (180 << 24) | 0x080A10, 0).astype(np.uint32)
        pts["glyph"] = final_glyph[ys, xs]
        return pts

    def _begin_shatter_unlock(self) -> None:
        if self.shattering:
            return
        self.particles = self._snapshot_particles_now()
        self.shattering = True
        now = time.monotonic()
        self.shatter_start = now
        self.shatter_elapsed = 0.0
        self.shatter_last_t = now

        if self.mode == "demo":
            if self.overlay_win is not None:
                self._make_window_clickthrough(self.overlay_win)
            return

        if self.mode == "lock" and self.lock_inst is not None:
            # Hand off particles to an independent LayerShell process and wait until it is
            # fully initialized & registered with Wayland before unlocking (0ms desktop flash).
            save_handoff_particles(self.particles, self.cols, self.rows, self.bg_u32)
            ready_path = Path(f"/dev/shm/ascii-shatter-ready-{os.getpid()}")
            try:
                ready_path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                import subprocess
                env = os.environ.copy()
                if os.path.exists(_LAYER_SO) and _LAYER_SO not in env.get("LD_PRELOAD", ""):
                    cur_lp = env.get("LD_PRELOAD", "")
                    env["LD_PRELOAD"] = f"{_LAYER_SO}:{cur_lp}" if cur_lp else _LAYER_SO
                subprocess.Popen(
                    [
                        sys.executable, str(Path(__file__).resolve()),
                        "--startup-shatter", "--ready-file", str(ready_path),
                    ],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    start_new_session=True,
                )
            except Exception:
                self._unlock_session_now()
                GLib.timeout_add(150, lambda: (self.quit(), False)[1])
                return

            deadline = time.monotonic() + 0.55

            def _wait_ready() -> bool:
                if ready_path.is_file() or time.monotonic() >= deadline:
                    try:
                        ready_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    self._unlock_session_now()
                    GLib.timeout_add(180, lambda: (self.quit(), False)[1])
                    return False
                return True

            GLib.timeout_add(8, _wait_ready)

    def _unlock_session_now(self) -> bool:
        if self.lock_inst is not None:
            try:
                self.lock_inst.unlock()
            except Exception:
                self.quit()
        return False

    # ========================================================================
    # VSync Frame Render Loop
    # ========================================================================

    def _render_shatter_step_at(self, elapsed: float, dt: float) -> int:
        back_idx = 1 - self.front_idx
        dst_buf = self.frame_bufs[back_idx]
        if self.particles is None or len(self.particles) == 0:
            dst_buf.fill(0)
            self.front_idx = back_idx
            return 0

        u8_p = ctypes.POINTER(ctypes.c_uint8)
        u32_p = ctypes.POINTER(ctypes.c_uint32)
        alive = self.lib.step_and_render_particles(
            dst_buf.ctypes.data_as(u32_p), self.buf_w, self.buf_h,
            CELL_W, CELL_H,
            self.atlas.ctypes.data_as(u8_p), NUM_GLYPHS,
            self.particles.ctypes.data_as(ctypes.c_void_p), len(self.particles),
            float(elapsed), float(dt), 1820.0,
            ctypes.c_uint32(self.bg_u32),
        )
        self.front_idx = back_idx
        return int(alive)

    def _render_shatter_step(self, now: float) -> int:
        if self.shatter_last_t <= 0.0:
            self.shatter_last_t = now
            return self._render_shatter_step_at(0.0, 0.0)
        # Clamp per-frame dt to 20ms so compositor unlock redraws never cause a particle jump
        dt = max(0.0, min(0.020, now - self.shatter_last_t))
        self.shatter_last_t = now
        self.shatter_elapsed += dt
        return self._render_shatter_step_at(self.shatter_elapsed, dt)

    def _on_tick(self, _widget: Gtk.Widget, _frame_clock: Gdk.FrameClock) -> bool:
        now = time.monotonic()

        if self.shattering:
            if self.mode == "lock":
                # Keep last crisp locked frame frozen while child --startup-shatter initializes
                return GLib.SOURCE_REMOVE
            if self.shatter_start <= 0.0:
                self.shatter_start = now
                self.shatter_elapsed = 0.0
                self.shatter_last_t = now
            alive = self._render_shatter_step(now)
            for da in self.draw_areas:
                da.queue_draw()
            if alive <= 0 or self.shatter_elapsed >= self.SHATTER_DUR + 0.15:
                self.quit()
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        if self.last_tick_t <= 0.0:
            self.t_start = now
            self.last_tick_t = now
            self.anim_elapsed = 0.0
        else:
            # Clamp dt to 22ms so initial surface map / page fault never causes a Stage 1 jump
            self.anim_elapsed += max(0.0, min(0.022, now - self.last_tick_t))
            self.last_tick_t = now

        elapsed = self.anim_elapsed

        # Auto-shatter after 4.8s in --demo mode if user hasn't pressed Enter/Esc yet
        if self.mode == "demo" and elapsed >= 4.80 and len(self.password_chars) == 0:
            self._begin_shatter_unlock()
            return GLib.SOURCE_CONTINUE

        # Determine Stage (1, 2, or 3)
        s1 = self.STAGE1_DUR if self.desktop_argb is not None else 0.0
        s2 = self.STAGE2_DUR

        if elapsed < s1:
            stage = 1
            prog = elapsed / max(0.001, s1)
            hud_prog = 0.0
            f_idx = 0
        elif elapsed < s1 + s2:
            stage = 2
            prog = (elapsed - s1) / max(0.001, s2)
            hud_prog = max(0.0, (prog - 0.12) / 0.88)
            f_idx = 0
        else:
            stage = 3
            prog = 1.0
            hud_prog = 1.0
            f_idx = self._current_video_frame_idx(now)

        self._build_hud(now, hud_prog)

        v_rgb = np.ascontiguousarray(self.anim.rgb[f_idx])
        v_dens = np.ascontiguousarray(self.anim.dens[f_idx])
        v_glyph = np.ascontiguousarray(self.anim.glyph[f_idx])

        u8_p = ctypes.POINTER(ctypes.c_uint8)
        u32_p = ctypes.POINTER(ctypes.c_uint32)
        desk_ptr = self.desktop_argb.ctypes.data_as(u32_p) if self.desktop_argb is not None else None

        back_idx = 1 - self.front_idx
        dst_buf = self.frame_bufs[back_idx]

        self.lib.render_lock_frame(
            dst_buf.ctypes.data_as(u32_p), self.buf_w, self.buf_h,
            self.cols, self.rows, CELL_W, CELL_H,
            self.atlas.ctypes.data_as(u8_p), NUM_GLYPHS,
            RAMP_GLYPHS.ctypes.data_as(u8_p), len(RAMP_GLYPHS),
            stage, float(prog),
            desk_ptr,
            self.desk_rgb.ctypes.data_as(u8_p),
            self.desk_dens.ctypes.data_as(u8_p),
            self.desk_glyph.ctypes.data_as(u8_p),
            v_rgb.ctypes.data_as(u8_p),
            v_dens.ctypes.data_as(u8_p),
            v_glyph.ctypes.data_as(u8_p),
            self.color_mode,
            ctypes.c_uint32(self.bg_u32),
            ctypes.c_uint32(self.accent_u32),
            ctypes.c_uint32(self.fg_u32),
            self.scanlines,
            self.hud_glyph.ctypes.data_as(u8_p),
            self.hud_fg.ctypes.data_as(u32_p),
            self.hud_bg.ctypes.data_as(u32_p),
        )
        self.front_idx = back_idx

        for da in self.draw_areas:
            da.queue_draw()
        return GLib.SOURCE_CONTINUE

    def _on_draw(self, _area: Gtk.DrawingArea, cr: cairo.Context, width: int, height: int) -> None:
        cur_buf = self.frame_bufs[self.front_idx]
        surf = cairo.ImageSurface.create_for_data(
            memoryview(cur_buf), cairo.FORMAT_ARGB32, self.buf_w, self.buf_h, self.buf_w * 4
        )
        cr.save()
        if width != self.buf_w or height != self.buf_h:
            cr.scale(width / float(self.buf_w), height / float(self.buf_h))
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_surface(surf, 0, 0)
        cr.paint()
        cr.restore()


def acquire_single_instance_lock() -> object | None:
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/ascii-lock-{os.getuid()}"))
    runtime_dir.mkdir(parents=True, exist_ok=True)
    lf_path = runtime_dir / "ascii-lock.flock"
    fh = open(lf_path, "w")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except BlockingIOError:
        fh.close()
        return None


def main() -> None:
    ap = argparse.ArgumentParser(description="ASCII Lock & Login Screen for Niri")
    ap.add_argument("--demo", action="store_true", help="Run non-locking preview with auto-shatter")
    ap.add_argument("--greeter", action="store_true", help="Run as greetd Wayland greeter")
    ap.add_argument("--startup-shatter", action="store_true", help="Play post-login shatter in Niri")
    ap.add_argument("--ready-file", type=str, default="", help="Signal file written when shatter overlay is ready")
    ap.add_argument("--anim", type=str, default=None, help="Override animation ID")
    args = ap.parse_args()

    lock_fh = None
    if not args.demo and not args.greeter and not args.startup_shatter:
        lock_fh = acquire_single_instance_lock()
        if lock_fh is None:
            # Already locked
            sys.exit(0)

    app = AsciiLockApp(args)
    rc = app.run([])
    if lock_fh is not None:
        lock_fh.close()
    sys.exit(rc)


if __name__ == "__main__":
    main()
