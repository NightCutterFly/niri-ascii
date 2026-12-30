#!/usr/bin/env python3
"""
Фоновый слушатель кнопки PS (Guide / BTN_MODE = 316) на DualShock / DualSense / Xbox
и авто-фуллскрин для Steam Big Picture Mode в Niri:
  - Если активна запущенная игра -> ничего не перехватывает (кнопка PS работает в оверлее).
  - Если Steam не запущен -> запускает сразу в Big Picture (`-tenfoot`) на весь экран.
  - Если Steam уже запущен (в трее или обычном окне) -> открывает Big Picture (`steam://open/bigpicture`)
    и переводит окно в настоящий фуллскрин Niri.
  - Отдельный поток слушает `niri msg -j event-stream`, чтобы даже при ручном переходе в
    Big Picture мышкой окно автоматически разворачивалось на весь экран (не в тайле).

Без внешних зависимостей (чистый stdlib + /dev/input/event* + niri msg).
"""

from __future__ import annotations

import fcntl
import glob
import json
import os
from pathlib import Path
import select
import shlex
import shutil
import struct
import subprocess
import threading
import time

HOME = Path.home()
LOCK_FILE = HOME / ".cache" / "theme-hub" / "ps-button-steam.lock"
STEAM_DESKTOP_LOCAL = HOME / ".local" / "share" / "applications" / "steam.desktop"
STEAM_DESKTOP_SYS = Path("/usr/share/applications/steam.desktop")

# 64-bit Linux struct input_event: (tv_sec: long, tv_usec: long, type: u16, code: u16, value: s32)
EVENT_FMT = "llHHi"
EVENT_SIZE = struct.calcsize(EVENT_FMT)
EV_KEY = 1
BTN_MODE = 316  # Кнопка PS / Xbox Guide

GAMEPAD_INCLUDE = (
    "wireless controller",
    "dualshock",
    "dualsense",
    "sony interactive entertainment",
    "xbox",
    "x-box",
)
GAMEPAD_EXCLUDE = (
    "motion sensors",
    "touchpad",
    "keyboard",
    "mouse",
    "consumer control",
)


def _niri_env() -> dict[str, str]:
    env = dict(os.environ)
    ns = env.get("NIRI_SOCKET", "")
    if not ns or not os.path.exists(ns):
        runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        socks = sorted(glob.glob(f"{runtime}/niri.*.sock"), key=lambda p: os.path.getmtime(p), reverse=True)
        if socks:
            env["NIRI_SOCKET"] = socks[0]
    return env


def _niri_cmd(args: list[str], timeout: float = 2.5) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["niri", *args], capture_output=True, text=True, timeout=timeout, env=_niri_env())
    except Exception:
        return None


def _get_windows() -> list[dict]:
    r = _niri_cmd(["msg", "-j", "windows"])
    if r and r.returncode == 0 and r.stdout.strip():
        try:
            ws = json.loads(r.stdout)
            return ws if isinstance(ws, list) else []
        except Exception:
            pass
    return []


def _get_outputs_sizes() -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    r = _niri_cmd(["msg", "-j", "outputs"])
    if r and r.returncode == 0 and r.stdout.strip():
        try:
            data = json.loads(r.stdout)
            if isinstance(data, dict):
                for _k, info in data.items():
                    if not isinstance(info, dict):
                        continue
                    log = info.get("logical")
                    if isinstance(log, dict) and log.get("width") and log.get("height"):
                        # Сохраняем также по первому ключу "_default"
                        sz = (int(log["width"]), int(log["height"]))
                        out[_k] = sz
                        out.setdefault("_default", sz)
        except Exception:
            pass
    return out


def _get_workspace_output_map() -> dict[int, str]:
    r = _niri_cmd(["msg", "-j", "workspaces"])
    mp: dict[int, str] = {}
    if r and r.returncode == 0 and r.stdout.strip():
        try:
            for ws in json.loads(r.stdout):
                if isinstance(ws, dict) and "id" in ws and ws.get("output"):
                    mp[int(ws["id"])] = str(ws["output"])
        except Exception:
            pass
    return mp


def _is_bigpicture_window(w: dict) -> bool:
    app_id = str(w.get("app_id") or "").lower()
    title = str(w.get("title") or "").lower()
    if app_id not in ("steam", "steamwebhelper", ""):
        return False
    return "big picture" in title


def _is_game_window(w: dict, out_sizes: dict[str, tuple[int, int]], ws_map: dict[int, str]) -> bool:
    app_id = str(w.get("app_id") or "").lower()
    if app_id.startswith("steam_app_") or app_id == "gamescope" or app_id.endswith(".exe"):
        return True
    if _is_bigpicture_window(w):
        return False
    if app_id not in ("steam", "steamwebhelper") and _is_window_fullscreen(w, out_sizes, ws_map):
        return True
    return False


def _is_window_fullscreen(w: dict, out_sizes: dict[str, tuple[int, int]], ws_map: dict[int, str]) -> bool:
    layout = w.get("layout") or {}
    win_sz = layout.get("window_size")
    off = layout.get("window_offset_in_tile")
    if not (isinstance(win_sz, list) and len(win_sz) == 2):
        return False
    wid_ws = w.get("workspace_id")
    out_name = ws_map.get(int(wid_ws)) if wid_ws is not None else None
    ow, oh = out_sizes.get(out_name or "_default", (1920, 1080))
    ww, wh = int(win_sz[0]), int(win_sz[1])
    size_match = abs(ww - ow) <= 4 and abs(wh - oh) <= 4
    off_zero = isinstance(off, list) and len(off) == 2 and abs(float(off[0])) <= 1.0 and abs(float(off[1])) <= 1.0
    return size_match and off_zero


def _ensure_bigpicture_fullscreen(win_id: int) -> None:
    windows = _get_windows()
    target = next((w for w in windows if int(w.get("id", -1)) == win_id), None)
    if not target or not _is_bigpicture_window(target):
        return
    out_sizes = _get_outputs_sizes()
    ws_map = _get_workspace_output_map()
    _niri_cmd(["msg", "action", "focus-window", "--id", str(win_id)])
    if not _is_window_fullscreen(target, out_sizes, ws_map):
        _niri_cmd(["msg", "action", "fullscreen-window", "--id", str(win_id)])


def _watch_niri_bigpicture() -> None:
    """Автоматически разворачивает окно Big Picture в фуллскрин при открытии (даже вручную мышкой)."""
    auto_fullscreened_ids: set[int] = set()
    while True:
        proc = None
        try:
            proc = subprocess.Popen(
                ["niri", "msg", "-j", "event-stream"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env=_niri_env(),
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                if "WindowOpenedOrChanged" not in line and "WindowClosed" not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                if "WindowClosed" in ev:
                    cid = ev["WindowClosed"].get("id")
                    if cid is not None:
                        auto_fullscreened_ids.discard(int(cid))
                    continue
                if "WindowOpenedOrChanged" in ev:
                    w = ev["WindowOpenedOrChanged"].get("window")
                    if isinstance(w, dict) and _is_bigpicture_window(w):
                        wid = int(w.get("id", -1))
                        if wid >= 0 and wid not in auto_fullscreened_ids:
                            auto_fullscreened_ids.add(wid)
                            threading.Thread(
                                target=lambda xid=wid: (time.sleep(0.25), _ensure_bigpicture_fullscreen(xid)),
                                daemon=True,
                            ).start()
        except Exception:
            pass
        finally:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        time.sleep(2.0)


def _read_device_name(event_path: str) -> str:
    ev_name = os.path.basename(event_path)
    name_file = f"/sys/class/input/{ev_name}/device/name"
    try:
        return Path(name_file).read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _is_gamepad_event(event_path: str) -> bool:
    name = _read_device_name(event_path).lower()
    if not name:
        return False
    if any(bad in name for bad in GAMEPAD_EXCLUDE):
        return False
    return any(good in name for good in GAMEPAD_INCLUDE)


def _notify(title: str, body: str) -> None:
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(
                ["notify-send", "-a", "Steam", "-i", "steam", title, body],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


def _parse_steam_cmd() -> list[str]:
    """Берёт первую строку Exec= из ~/.local/share/applications/steam.desktop (или системного)."""
    for p in (STEAM_DESKTOP_LOCAL, STEAM_DESKTOP_SYS):
        if not p.is_file():
            continue
        try:
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("Exec="):
                    raw = line.split("=", 1)[1].strip()
                    parts = [tok for tok in shlex.split(raw) if tok not in ("%U", "%u", "%F", "%f")]
                    if parts:
                        return parts
        except Exception:
            pass
    return ["/usr/bin/steam"]


def _steam_is_running() -> bool:
    res = subprocess.run(["pgrep", "-x", "steam"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return res.returncode == 0


def _wait_and_fullscreen_bigpicture(max_wait_s: float, step_s: float) -> None:
    deadline = time.monotonic() + max_wait_s
    while time.monotonic() < deadline:
        for w in _get_windows():
            if _is_bigpicture_window(w):
                time.sleep(0.25)
                _ensure_bigpicture_fullscreen(int(w["id"]))
                return
        time.sleep(step_s)


def on_ps_button_pressed() -> None:
    windows = _get_windows()
    out_sizes = _get_outputs_sizes()
    ws_map = _get_workspace_output_map()

    # 1. Если сейчас в фокусе запущенная игра (или сторонний фуллскрин) — отдаём кнопку PS в Steam Overlay
    focused = next((w for w in windows if w.get("is_focused")), None)
    if focused and _is_game_window(focused, out_sizes, ws_map):
        return

    # 2. Если окно Big Picture уже открыто — фокусируем его и принудительно переводим в фуллскрин
    existing_bp = next((w for w in windows if _is_bigpicture_window(w)), None)
    if existing_bp is not None:
        _ensure_bigpicture_fullscreen(int(existing_bp["id"]))
        return

    cmd = _parse_steam_cmd()
    if not _steam_is_running():
        _notify("Кнопка PS", "Запускаю Steam Big Picture…")
        subprocess.Popen(
            cmd + ["-tenfoot"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        threading.Thread(target=_wait_and_fullscreen_bigpicture, args=(35.0, 0.5), daemon=True).start()
        return

    # Steam уже запущен (в трее или обычном окне) — открываем Big Picture и ждём окно для фуллскрина
    subprocess.Popen(
        cmd + ["steam://open/bigpicture"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    threading.Thread(target=_wait_and_fullscreen_bigpicture, args=(12.0, 0.4), daemon=True).start()


def main() -> int:
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = open(LOCK_FILE, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0

    threading.Thread(target=_watch_niri_bigpicture, daemon=True).start()

    open_fds: dict[str, int] = {}
    press_ts: dict[int, float] = {}
    last_scan = 0.0
    last_trigger = 0.0
    MAX_TAP_SEC = 1.2

    def _close_path(path: str) -> None:
        fd_closed = open_fds.pop(path, None)
        if fd_closed is not None:
            press_ts.pop(fd_closed, None)
            try:
                os.close(fd_closed)
            except OSError:
                pass

    def _scan_devices() -> None:
        for path in list(open_fds.keys()):
            if not os.path.exists(path):
                _close_path(path)
        for path in sorted(glob.glob("/dev/input/event*")):
            if path in open_fds:
                continue
            if not _is_gamepad_event(path):
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                open_fds[path] = fd
                print(f"[ps-button] подключён: {path} ({_read_device_name(path)})", flush=True)
            except OSError:
                pass

    while True:
        now = time.monotonic()
        if now - last_scan >= 2.0:
            _scan_devices()
            last_scan = now

        if not open_fds:
            time.sleep(1.0)
            continue

        fd_to_path = {fd: p for p, fd in open_fds.items()}
        try:
            readable, _, _ = select.select(list(fd_to_path.keys()), [], [], 1.5)
        except (OSError, ValueError):
            _scan_devices()
            continue

        for fd in readable:
            path = fd_to_path.get(fd)
            try:
                data = os.read(fd, EVENT_SIZE * 32)
            except BlockingIOError:
                continue
            except OSError:
                if path:
                    _close_path(path)
                continue

            if not data:
                if path:
                    _close_path(path)
                continue

            for offset in range(0, len(data) - (len(data) % EVENT_SIZE), EVENT_SIZE):
                _sec, _usec, ev_type, code, value = struct.unpack_from(EVENT_FMT, data, offset)
                if ev_type == EV_KEY and code == BTN_MODE:
                    t = time.monotonic()
                    if value == 1:
                        press_ts[fd] = t
                    elif value == 0:
                        t0 = press_ts.pop(fd, None)
                        if t0 is not None and (t - t0) <= MAX_TAP_SEC and (t - last_trigger) >= 2.0:
                            last_trigger = t
                            on_ps_button_pressed()


if __name__ == "__main__":
    raise SystemExit(main())
