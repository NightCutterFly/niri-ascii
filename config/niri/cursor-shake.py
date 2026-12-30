#!/usr/bin/env python3
"""
Shake-to-find cursor для Niri (как на macOS / KDE Plasma).

Слушает мышь и тачпад через /dev/input/event* (без root, пользователь в группе input).
При резкой тряске курсора (быстрые смены направления) плавно увеличивает размер
курсора через ~/.config/niri/cursor-size.kdl + Niri IPC + gsettings,
а после остановки возвращает обратно на базовый размер.

В полноэкранных окнах (игры, видео) автоматически не срабатывает.
"""

from collections import deque
import fcntl
import glob
import json
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import time

# ---------------- НАСТРОЙКИ ----------------
BASE_SIZE = 24
GROW_STEPS = [48, 72, 96]          # размеры темы Adwaita: 24, 30, 36, 48, 72, 96
SHRINK_STEPS = [72, 48, 36, 24]
GROW_STEP_SEC = 0.035              # интервал между шагами увеличения
SHRINK_STEP_SEC = 0.070            # интервал между шагами уменьшения (+55% плавнее)
HOLD_SEC = 1.0                     # сколько держать увеличенным после остановки тряски (+50%)

WINDOW_SEC = 0.50                  # окно времени для быстрой тряски
MIN_STROKE = 40.0                  # минимальный ход в одну сторону для разворота
REVERSALS_TO_TRIGGER = 5           # >= 5 быстрых разворотов по ОДНОЙ оси за 0.50 с (золотая середина)
MIN_TRAVEL = 480.0                 # минимальный суммарный путь за окно
MIN_RETRACE_RATIO = 2.8            # путь / размах >= 2.8 (тряска на месте, не перелёт по странице)
SKIP_FULLSCREEN = True             # не увеличивать в полноэкранных играх/видео

RESCAN_SEC = 3.0                   # как часто проверять подключённые/отключённые мыши
# -------------------------------------------

NIRI_DIR = os.path.expanduser("~/.config/niri")
CURSOR_KDL = os.path.join(NIRI_DIR, "cursor-size.kdl")
LOCK_PATH = os.path.expanduser("~/.cache/niri-cursor-shake.lock")

EV_STRUCT = struct.Struct("llHHi")
EV_SYN = 0x00
EV_KEY = 0x01
EV_REL = 0x02
EV_ABS = 0x03

REL_X = 0x00
REL_Y = 0x01

ABS_X = 0x00
ABS_Y = 0x01
ABS_MT_SLOT = 0x2F
ABS_MT_POSITION_X = 0x35
ABS_MT_POSITION_Y = 0x36
ABS_MT_TRACKING_ID = 0x39

BTN_TOUCH = 330
BTN_TOOL_DOUBLETAP = 333
BTN_TOOL_TRIPLETAP = 334
BTN_TOOL_QUADTAP = 335

BITS_PER_LONG = 64 if sys.maxsize > 2**32 else 32


def parse_cap_mask(path: str) -> int:
    try:
        words = open(path, "r", encoding="utf-8").read().strip().split()
    except OSError:
        return 0
    mask = 0
    for w in words:
        mask = (mask << BITS_PER_LONG) | int(w, 16)
    return mask


def has_bit(mask: int, bit: int) -> bool:
    return bool((mask >> bit) & 1)


def get_abs_range(fd: int, code: int) -> tuple[int, int] | None:
    eviocgabs = (2 << 30) | (24 << 16) | (ord("E") << 8) | (0x40 + code)
    buf = bytearray(24)
    try:
        fcntl.ioctl(fd, eviocgabs, buf)
        _, mn, mx, _, _, _ = struct.unpack("6i", buf)
        if mx > mn:
            return mn, mx
    except OSError:
        pass
    return None


class PointerDevice:
    __slots__ = (
        "path", "fd", "kind", "scale_x", "scale_y",
        "slot", "touching", "multi",
        "prev_x", "prev_y", "cur_x", "cur_y", "last_ts",
        "pending_dx", "pending_dy",
    )

    def __init__(self, path: str, fd: int, kind: str):
        self.path = path
        self.fd = fd
        self.kind = kind
        self.scale_x = 1.0
        self.scale_y = 1.0
        if kind == "abs":
            rx = get_abs_range(fd, ABS_MT_POSITION_X) or get_abs_range(fd, ABS_X) or (0, 4000)
            ry = get_abs_range(fd, ABS_MT_POSITION_Y) or get_abs_range(fd, ABS_Y) or (0, 4000)
            mn_x, mx_x = rx
            mn_y, mx_y = ry
            self.scale_x = 1200.0 / max(1, mx_x - mn_x)
            self.scale_y = 750.0 / max(1, mx_y - mn_y)
        self.slot = 0
        self.touching = False
        self.multi = False
        self.prev_x = None
        self.prev_y = None
        self.cur_x = None
        self.cur_y = None
        self.last_ts = 0.0
        self.pending_dx = 0.0
        self.pending_dy = 0.0

    def reset_abs(self):
        self.prev_x = None
        self.prev_y = None
        self.cur_x = None
        self.cur_y = None


def detect_device_kind(ev_path: str) -> str | None:
    base = os.path.basename(ev_path)
    cap_dir = f"/sys/class/input/{base}/device/capabilities"
    rel_mask = parse_cap_mask(f"{cap_dir}/rel")
    if has_bit(rel_mask, REL_X) and has_bit(rel_mask, REL_Y):
        return "rel"
    abs_mask = parse_cap_mask(f"{cap_dir}/abs")
    key_mask = parse_cap_mask(f"{cap_dir}/key")
    has_mt = has_bit(abs_mask, ABS_MT_POSITION_X) and has_bit(abs_mask, ABS_MT_POSITION_Y)
    has_xy = has_bit(abs_mask, ABS_X) and has_bit(abs_mask, ABS_Y)
    if (has_mt or has_xy) and has_bit(key_mask, BTN_TOUCH):
        return "abs"
    return None


def scan_devices(devices: dict[str, PointerDevice]) -> None:
    current = set(glob.glob("/dev/input/event*"))
    for p in list(devices.keys()):
        if p not in current:
            try:
                os.close(devices[p].fd)
            except OSError:
                pass
            del devices[p]

    for p in sorted(current):
        if p in devices:
            continue
        kind = detect_device_kind(p)
        if not kind:
            continue
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        devices[p] = PointerDevice(p, fd, kind)


def find_niri_socket() -> str | None:
    sock = os.environ.get("NIRI_SOCKET")
    if sock and os.path.exists(sock):
        return sock
    socks = sorted(
        glob.glob(f"/run/user/{os.getuid()}/niri*.sock"),
        key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0,
        reverse=True,
    )
    return socks[0] if socks else None


def niri_ipc(req_json: str) -> dict | None:
    sock_path = find_niri_socket()
    if not sock_path:
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.25)
    try:
        s.connect(sock_path)
        s.sendall((req_json + "\n").encode("utf-8"))
        s.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            data = s.recv(65536)
            if not data:
                break
            chunks.append(data)
        return json.loads(b"".join(chunks).decode("utf-8"))
    except Exception:
        return None
    finally:
        s.close()


def is_fullscreen_window() -> bool:
    if not SKIP_FULLSCREEN:
        return False
    fw = niri_ipc('"FocusedWindow"')
    fo = niri_ipc('"FocusedOutput"')
    if not fw or not fo:
        return False
    win = (fw.get("Ok") or {}).get("FocusedWindow")
    out = (fo.get("Ok") or {}).get("FocusedOutput")
    if not win or not out:
        return False
    wsize = (win.get("layout") or {}).get("window_size")
    logical = out.get("logical")
    if not wsize or not logical:
        return False
    return wsize[0] >= logical.get("width", 99999) and wsize[1] >= logical.get("height", 99999)


def set_cursor_size(size: int, sync_gsettings: bool = False) -> None:
    tmp = f"{CURSOR_KDL}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"cursor {{\n    xcursor-size {size}\n}}\n")
        os.replace(tmp, CURSOR_KDL)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return

    if niri_ipc('{"Action":{"LoadConfigFile":{}}}') is None:
        subprocess.Popen(
            ["niri", "msg", "action", "load-config-file"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    if sync_gsettings:
        subprocess.Popen(
            ["gsettings", "set", "org.gnome.desktop.interface", "cursor-size", str(size)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


class AxisTracker:
    __slots__ = ("dir", "accum")

    def __init__(self):
        self.dir = 0
        self.accum = 0.0

    def feed(self, delta: float) -> bool:
        if delta == 0.0:
            return False
        d = 1 if delta > 0 else -1
        if self.dir == 0:
            self.dir = d
            self.accum = abs(delta)
            return False
        if d == self.dir:
            self.accum += abs(delta)
            return False
        # Смена направления: засчитываем разворот только если предыдущий ход был заметным.
        reversed_ok = self.accum >= MIN_STROKE
        self.dir = d
        self.accum = abs(delta)
        return reversed_ok

    def reset(self):
        self.dir = 0
        self.accum = 0.0


class ShakeDetector:
    def __init__(self):
        self.ax_x = AxisTracker()
        self.ax_y = AxisTracker()
        self.rev_x: deque[float] = deque()
        self.rev_y: deque[float] = deque()
        # (ts, dist, x_pos, y_pos) в относительных координатах для расчёта размаха (bbox)
        self.samples: deque[tuple[float, float, float, float]] = deque()
        self.pos_x = 0.0
        self.pos_y = 0.0
        self.last_motion = 0.0

    def prune(self, now: float) -> None:
        cutoff = now - WINDOW_SEC
        while self.rev_x and self.rev_x[0] < cutoff:
            self.rev_x.popleft()
        while self.rev_y and self.rev_y[0] < cutoff:
            self.rev_y.popleft()
        while self.samples and self.samples[0][0] < cutoff:
            self.samples.popleft()

    def feed(self, now: float, dx: float, dy: float) -> tuple[bool, bool]:
        """Возвращает (shake_triggered, active_wiggle)."""
        if now - self.last_motion > 0.18:
            self.ax_x.reset()
            self.ax_y.reset()
            self.pos_x = 0.0
            self.pos_y = 0.0
            self.samples.clear()
        self.last_motion = now

        if not self.samples:
            self.samples.append((now, 0.0, self.pos_x, self.pos_y))
        self.pos_x += dx
        self.pos_y += dy
        dist = (dx * dx + dy * dy) ** 0.5
        if dist > 0.5:
            self.samples.append((now, dist, self.pos_x, self.pos_y))

        if self.ax_x.feed(dx):
            self.rev_x.append(now)
        if self.ax_y.feed(dy):
            self.rev_y.append(now)

        self.prune(now)
        if not self.samples:
            return False, False

        total_travel = sum(s[1] for s in self.samples)
        xs = [s[2] for s in self.samples]
        ys = [s[3] for s in self.samples]
        span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
        retrace = total_travel / span

        same_axis_revs = max(len(self.rev_x), len(self.rev_y))
        triggered = (
            same_axis_revs >= REVERSALS_TO_TRIGGER
            and total_travel >= MIN_TRAVEL
            and retrace >= MIN_RETRACE_RATIO
        )
        active_wiggle = same_axis_revs >= 3 and total_travel >= 260.0 and retrace >= 2.2
        return triggered, active_wiggle


def main() -> int:
    os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
    lock_fd = open(LOCK_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0

    running = True

    def handle_stop(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)
    # Автоматическая уборка дочерних gsettings-процессов без зомби.
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)

    devices: dict[str, PointerDevice] = {}
    scan_devices(devices)
    fd_map: dict[int, PointerDevice] = {dev.fd: dev for dev in devices.values()}
    fds: list[int] = list(fd_map.keys())
    last_scan = time.monotonic()
    last_idle_feed = 0.0
    read_size = EV_STRUCT.size * 256

    detector = ShakeDetector()
    cur_size = BASE_SIZE
    state = "idle"  # idle | growing | holding | shrinking
    anim_queue: deque[int] = deque()
    next_step_at = 0.0
    hold_until = 0.0

    # Убеждаемся, что при старте базовый размер записан корректно.
    set_cursor_size(BASE_SIZE, sync_gsettings=True)

    try:
        while running:
            now = time.monotonic()

            if now - last_scan >= RESCAN_SEC:
                scan_devices(devices)
                fd_map = {dev.fd: dev for dev in devices.values()}
                fds = list(fd_map.keys())
                last_scan = now

            # Продвигаем анимацию / возврат размера
            if state == "growing" and now >= next_step_at:
                if anim_queue:
                    nxt = anim_queue.popleft()
                    is_peak = len(anim_queue) == 0
                    if nxt != cur_size:
                        set_cursor_size(nxt, sync_gsettings=is_peak)
                        cur_size = nxt
                    next_step_at = now + GROW_STEP_SEC
                if not anim_queue:
                    state = "holding"
            elif state == "holding" and now >= hold_until:
                state = "shrinking"
                anim_queue = deque(s for s in SHRINK_STEPS if s < cur_size)
                if not anim_queue or anim_queue[-1] != BASE_SIZE:
                    anim_queue.append(BASE_SIZE)
                next_step_at = now
            elif state == "shrinking" and now >= next_step_at:
                if anim_queue:
                    nxt = anim_queue.popleft()
                    is_done = len(anim_queue) == 0
                    if nxt != cur_size:
                        set_cursor_size(nxt, sync_gsettings=is_done)
                        cur_size = nxt
                    next_step_at = now + SHRINK_STEP_SEC
                if not anim_queue:
                    state = "idle"

            # Расчёт таймаута select()
            if state in ("growing", "shrinking"):
                timeout = max(0.005, next_step_at - time.monotonic())
            elif state == "holding":
                timeout = max(0.01, min(0.15, hold_until - time.monotonic()))
            else:
                timeout = RESCAN_SEC

            if not fds:
                time.sleep(min(timeout, 1.0))
                continue

            try:
                rlist, _, _ = select.select(fds, [], [], timeout)
            except (InterruptedError, ValueError):
                fd_map = {dev.fd: dev for dev in devices.values()}
                fds = list(fd_map.keys())
                continue

            now = time.monotonic()
            for fd in rlist:
                dev = fd_map.get(fd)
                if dev is None:
                    continue
                try:
                    raw = os.read(fd, read_size)
                except BlockingIOError:
                    continue
                except OSError:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    devices.pop(dev.path, None)
                    fd_map = {d.fd: d for d in devices.values()}
                    fds = list(fd_map.keys())
                    continue

                if not raw:
                    continue

                n_events = len(raw) // EV_STRUCT.size
                if dev.kind == "rel":
                    batch_dx = dev.pending_dx
                    batch_dy = dev.pending_dy
                    has_syn = False
                    for i in range(n_events):
                        _, _, ev_type, code, value = EV_STRUCT.unpack_from(raw, i * EV_STRUCT.size)
                        if ev_type == EV_REL:
                            if code == REL_X:
                                batch_dx += value
                            elif code == REL_Y:
                                batch_dy += value
                        elif ev_type == EV_SYN:
                            has_syn = True
                    if has_syn and (batch_dx or batch_dy) and (state != "idle" or (now - last_idle_feed) >= 0.008):
                        dev.pending_dx = 0.0
                        dev.pending_dy = 0.0
                        last_idle_feed = now
                        triggered, wiggle = detector.feed(now, batch_dx, batch_dy)
                        if triggered:
                            if state == "idle":
                                if not is_fullscreen_window():
                                    state = "growing"
                                    anim_queue = deque(s for s in GROW_STEPS if s > cur_size)
                                    next_step_at = now
                                    hold_until = now + HOLD_SEC
                            elif state == "shrinking":
                                state = "growing"
                                anim_queue = deque(s for s in GROW_STEPS if s > cur_size)
                                next_step_at = now
                                hold_until = now + HOLD_SEC
                            else:
                                hold_until = now + HOLD_SEC
                        elif wiggle and state in ("growing", "holding"):
                            hold_until = now + HOLD_SEC
                    else:
                        dev.pending_dx = batch_dx
                        dev.pending_dy = batch_dy
                    continue

                for i in range(n_events):
                    _, _, ev_type, code, value = EV_STRUCT.unpack_from(raw, i * EV_STRUCT.size)
                    if False:
                        pass
                    else:
                        # Тачпад (EV_ABS)
                        if ev_type == EV_KEY:
                            if code == BTN_TOUCH:
                                dev.touching = bool(value)
                                if not dev.touching:
                                    dev.reset_abs()
                            elif code in (BTN_TOOL_DOUBLETAP, BTN_TOOL_TRIPLETAP, BTN_TOOL_QUADTAP):
                                dev.multi = bool(value)
                                if dev.multi:
                                    dev.reset_abs()
                        elif ev_type == EV_ABS:
                            if code == ABS_MT_SLOT:
                                dev.slot = value
                            elif code == ABS_MT_TRACKING_ID and dev.slot == 0:
                                if value == -1:
                                    dev.reset_abs()
                            elif dev.slot == 0 and not dev.multi:
                                if code in (ABS_MT_POSITION_X, ABS_X):
                                    dev.cur_x = value
                                elif code in (ABS_MT_POSITION_Y, ABS_Y):
                                    dev.cur_y = value
                        elif ev_type == EV_SYN:
                            if dev.touching and not dev.multi and dev.cur_x is not None and dev.cur_y is not None:
                                if dev.prev_x is not None and dev.prev_y is not None and (now - dev.last_ts) < 0.15:
                                    dx = (dev.cur_x - dev.prev_x) * dev.scale_x
                                    dy = (dev.cur_y - dev.prev_y) * dev.scale_y
                                    if dx or dy:
                                        triggered, wiggle = detector.feed(now, dx, dy)
                                        if triggered:
                                            if state == "idle":
                                                if not is_fullscreen_window():
                                                    state = "growing"
                                                    anim_queue = deque(s for s in GROW_STEPS if s > cur_size)
                                                    next_step_at = now
                                                    hold_until = now + HOLD_SEC
                                            elif state == "shrinking":
                                                state = "growing"
                                                anim_queue = deque(s for s in GROW_STEPS if s > cur_size)
                                                next_step_at = now
                                                hold_until = now + HOLD_SEC
                                            else:
                                                hold_until = now + HOLD_SEC
                                        elif wiggle and state in ("growing", "holding"):
                                            hold_until = now + HOLD_SEC
                                dev.prev_x = dev.cur_x
                                dev.prev_y = dev.cur_y
                                dev.last_ts = now
    finally:
        for dev in devices.values():
            try:
                os.close(dev.fd)
            except OSError:
                pass
        if cur_size != BASE_SIZE:
            set_cursor_size(BASE_SIZE, sync_gsettings=True)
        try:
            lock_fd.close()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
