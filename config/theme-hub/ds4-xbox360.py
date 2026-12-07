#!/usr/bin/env python3
"""
Нативный эмулятор Microsoft X-Box 360 pad (045E:028E) поверх DualShock 4 / DualSense
через Linux uinput с полной двусторонней передачей вибрации (Force Feedback).

Решает баг Frostbite (NFS Unbound / Heat / Battlefield) и старых игр в Proton,
где DualShock 4 (054C:09CC) по Bluetooth определяется криво и без вибрации.

Использование:
  ds4-xbox360.py [--grab] [--no-grab] [--pidfile PATH]
"""

from __future__ import annotations

import argparse
import errno
import fcntl
import glob
import os
from pathlib import Path
import select
import signal
import struct
import sys
import time

# Linux input constants
EV_SYN = 0x00
EV_KEY = 0x01
EV_ABS = 0x03
EV_FF = 0x15
EV_UINPUT = 0x0101

SYN_REPORT = 0

UI_FF_UPLOAD = 1
UI_FF_ERASE = 2

BTN_SOUTH = 0x130
BTN_EAST = 0x131
BTN_NORTH = 0x133
BTN_WEST = 0x134
BTN_TL = 0x136
BTN_TR = 0x137
BTN_SELECT = 0x13A
BTN_START = 0x13B
BTN_MODE = 0x13C
BTN_THUMBL = 0x13D
BTN_THUMBR = 0x13E

XBOX_BUTTONS = (
    BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST,
    BTN_TL, BTN_TR, BTN_SELECT, BTN_START, BTN_MODE,
    BTN_THUMBL, BTN_THUMBR,
)

ABS_X = 0x00
ABS_Y = 0x01
ABS_Z = 0x02
ABS_RX = 0x03
ABS_RY = 0x04
ABS_RZ = 0x05
ABS_HAT0X = 0x10
ABS_HAT0Y = 0x11

FF_RUMBLE = 0x50
FF_PERIODIC = 0x51
FF_CONSTANT = 0x52
FF_GAIN = 0x60

# Exact x86_64 Linux ioctl numbers (verified against kernel headers)
EVIOCGRAB = 0x40044590
EVIOCSFF = 0x40304580
EVIOCRMFF = 0x40044581

UI_DEV_SETUP = 0x405C5503
UI_ABS_SETUP = 0x401C5504
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_ABSBIT = 0x40045567
UI_SET_FFBIT = 0x4004556B
UI_BEGIN_FF_UPLOAD = 0xC06855C8
UI_END_FF_UPLOAD = 0x406855C9
UI_BEGIN_FF_ERASE = 0xC00C55CA
UI_END_FF_ERASE = 0x400C55CB

EV_STRUCT = struct.Struct("llHHi")  # 24 bytes on 64-bit Linux
SONY_VENDORS = {"054c"}
SONY_GAMEPAD_PIDS = {"05c4", "09cc", "0ba0", "0ce6", "0df2"}


def _eviocgabs(axis: int) -> int:
    return (2 << 30) | (24 << 16) | (ord("E") << 8) | (0x40 + axis)


def _read_sys(p: str) -> str:
    try:
        return Path(p).read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _parse_mask(p: str) -> int:
    txt = _read_sys(p)
    if not txt:
        return 0
    val = 0
    for word in txt.split():
        val = (val << 64) | int(word, 16)
    return val


def find_sony_gamepad() -> str | None:
    """Находит основной evdev-узел DualShock 4 / DualSense (игнорируя Motion Sensors и Touchpad)."""
    for ev in sorted(glob.glob("/dev/input/event*")):
        base = os.path.basename(ev)
        dev = f"/sys/class/input/{base}/device"
        vendor = _read_sys(f"{dev}/id/vendor").lower()
        product = _read_sys(f"{dev}/id/product").lower()
        name = _read_sys(f"{dev}/name").lower()
        if vendor not in SONY_VENDORS:
            continue
        if product and product not in SONY_GAMEPAD_PIDS:
            continue
        if "motion" in name or "touchpad" in name:
            continue
        key_mask = _parse_mask(f"{dev}/capabilities/key")
        abs_mask = _parse_mask(f"{dev}/capabilities/abs")
        if ((key_mask >> BTN_SOUTH) & 1) and ((abs_mask >> ABS_X) & 1):
            return ev
    return None


def get_abs_bounds(fd: int, axis: int) -> tuple[int, int]:
    buf = bytearray(24)
    try:
        fcntl.ioctl(fd, _eviocgabs(axis), buf)
        _val, mn, mx, _fuzz, _flat, _res = struct.unpack("6i", buf)
        if mx > mn:
            return mn, mx
    except OSError:
        pass
    return (0, 255)


def scale_axis(val: int, src_min: int, src_max: int, dst_min: int, dst_max: int) -> int:
    if src_max <= src_min:
        return (dst_min + dst_max) // 2
    t = (val - src_min) / float(src_max - src_min)
    t = max(0.0, min(1.0, t))
    return int(round(dst_min + t * (dst_max - dst_min)))


def create_xbox360_uinput() -> int:
    ufd = os.open("/dev/uinput", os.O_RDWR | os.O_NONBLOCK)
    try:
        for ev in (EV_SYN, EV_KEY, EV_ABS, EV_FF):
            fcntl.ioctl(ufd, UI_SET_EVBIT, ev)
        for btn in XBOX_BUTTONS:
            fcntl.ioctl(ufd, UI_SET_KEYBIT, btn)
        for ff in (FF_RUMBLE, FF_PERIODIC, FF_CONSTANT, FF_GAIN):
            fcntl.ioctl(ufd, UI_SET_FFBIT, ff)

        # Стандартные оси Microsoft X-Box 360 pad (xpad)
        axes = [
            (ABS_X, -32768, 32767, 16, 128),
            (ABS_Y, -32768, 32767, 16, 128),
            (ABS_RX, -32768, 32767, 16, 128),
            (ABS_RY, -32768, 32767, 16, 128),
            (ABS_Z, 0, 255, 0, 0),
            (ABS_RZ, 0, 255, 0, 0),
            (ABS_HAT0X, -1, 1, 0, 0),
            (ABS_HAT0Y, -1, 1, 0, 0),
        ]
        for code, mn, mx, fuzz, flat in axes:
            fcntl.ioctl(ufd, UI_SET_ABSBIT, code)
            # struct uinput_abs_setup { __u16 code; __u16 pad; struct input_absinfo (6*i32); } = 28 bytes
            abs_setup = struct.pack("<HH6i", code, 0, 0, mn, mx, fuzz, flat, 0)
            fcntl.ioctl(ufd, UI_ABS_SETUP, abs_setup)

        # struct uinput_setup { struct input_id (4*u16); char name[80]; __u32 ff_effects_max; } = 92 bytes
        # ВАЖНО: имя "Microsoft Xbox 360 Wired Controller" (а НЕ "Microsoft X-Box 360 pad"),
        # чтобы SDL2 не путал наш uinput-геймпад со Steam Virtual Gamepad при ALLOW_STEAM_VIRTUAL_GAMEPAD=0!
        name_b = b"Microsoft Xbox 360 Wired Controller".ljust(80, b"\x00")[:80]
        setup = struct.pack("<HHHH80sI", 0x0003, 0x045E, 0x028E, 0x0110, name_b, 16)
        fcntl.ioctl(ufd, UI_DEV_SETUP, setup)
        fcntl.ioctl(ufd, UI_DEV_CREATE)
        return ufd
    except Exception:
        os.close(ufd)
        raise


def run_bridge(ev_path: str, grab: bool = True, stop_flag: list[bool] | None = None) -> None:
    src_fd = os.open(ev_path, os.O_RDWR | os.O_NONBLOCK)
    ufd = -1
    # Отображение виртуального ff effect_id -> реального effect_id на DualShock 4
    ff_map: dict[int, int] = {}
    try:
        if grab:
            try:
                fcntl.ioctl(src_fd, EVIOCGRAB, 1)
            except OSError:
                pass

        bounds = {
            ax: get_abs_bounds(src_fd, ax)
            for ax in (ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ)
        }
        ufd = create_xbox360_uinput()

        # Внимание! В Linux ядре у hid-playstation (DualShock 4 / DualSense):
        #   BTN_SOUTH (0x130) = Cross    -> Xbox A (BTN_SOUTH = 0x130)
        #   BTN_EAST  (0x131) = Circle   -> Xbox B (BTN_EAST  = 0x131)
        #   BTN_NORTH (0x133) = Triangle -> в xpad (Xbox 360) 0x133 это BTN_X, а Y это 0x134!
        #   BTN_WEST  (0x134) = Square   -> в xpad (Xbox 360) 0x134 это BTN_Y, а X это 0x133!
        # Поэтому меняем 0x133 <-> 0x134 местами!
        btn_map = {b: b for b in XBOX_BUTTONS}
        btn_map[BTN_NORTH] = BTN_WEST   # Triangle -> Xbox Y (b3)
        btn_map[BTN_WEST] = BTN_NORTH   # Square   -> Xbox X (b2)

        while not (stop_flag and stop_flag[0]):
            try:
                rlist, _, _ = select.select([src_fd, ufd], [], [], 0.25)
            except InterruptedError:
                continue

            # 1. События с физического DualShock 4 -> виртуальный Xbox 360
            if src_fd in rlist:
                try:
                    raw = os.read(src_fd, EV_STRUCT.size * 64)
                except BlockingIOError:
                    raw = b""
                except OSError as exc:
                    if exc.errno in (errno.ENODEV, errno.EBADF):
                        break
                    raw = b""

                out_buf = bytearray()
                for off in range(0, len(raw) - EV_STRUCT.size + 1, EV_STRUCT.size):
                    sec, usec, etype, code, val = EV_STRUCT.unpack_from(raw, off)
                    if etype == EV_KEY:
                        mapped = btn_map.get(code)
                        if mapped is not None:
                            out_buf += EV_STRUCT.pack(sec, usec, EV_KEY, mapped, val)
                    elif etype == EV_ABS:
                        if code in (ABS_X, ABS_Y, ABS_RX, ABS_RY):
                            mn, mx = bounds[code]
                            sval = scale_axis(val, mn, mx, -32768, 32767)
                            out_buf += EV_STRUCT.pack(sec, usec, EV_ABS, code, sval)
                        elif code in (ABS_Z, ABS_RZ):
                            mn, mx = bounds[code]
                            sval = scale_axis(val, mn, mx, 0, 255)
                            out_buf += EV_STRUCT.pack(sec, usec, EV_ABS, code, sval)
                        elif code in (ABS_HAT0X, ABS_HAT0Y):
                            out_buf += EV_STRUCT.pack(sec, usec, EV_ABS, code, max(-1, min(1, val)))
                    elif etype == EV_SYN and code == SYN_REPORT and out_buf:
                        out_buf += EV_STRUCT.pack(sec, usec, EV_SYN, SYN_REPORT, 0)

                if out_buf:
                    try:
                        os.write(ufd, out_buf)
                    except OSError:
                        pass

            # 2. Обратная связь (Force Feedback / вибрация) от игры -> на физический DualShock 4
            if ufd in rlist:
                try:
                    uraw = os.read(ufd, EV_STRUCT.size * 32)
                except BlockingIOError:
                    uraw = b""
                except OSError:
                    uraw = b""

                for off in range(0, len(uraw) - EV_STRUCT.size + 1, EV_STRUCT.size):
                    _sec, _usec, etype, code, val = EV_STRUCT.unpack_from(uraw, off)
                    if etype == EV_UINPUT and code == UI_FF_UPLOAD:
                        up = bytearray(104)
                        struct.pack_into("<I", up, 0, val)
                        try:
                            fcntl.ioctl(ufd, UI_BEGIN_FF_UPLOAD, up)
                            eff = bytearray(up[8:56])
                            virt_id = struct.unpack_from("<h", eff, 2)[0]
                            eff_type = struct.unpack_from("<H", eff, 0)[0]
                            ret = 0
                            # Конвертируем periodic/constant в rumble, если игра шлёт их вместо FF_RUMBLE
                            if eff_type != FF_RUMBLE:
                                length_ms = struct.unpack_from("<H", eff, 10)[0] or 500
                                delay_ms = struct.unpack_from("<H", eff, 12)[0]
                                mag = abs(struct.unpack_from("<h", eff, 16)[0])
                                strong = min(0xFFFF, mag * 2) if mag else 0x8000
                                eff = bytearray(48)
                                struct.pack_into("<HhHHHHH", eff, 0, FF_RUMBLE, -1, 0, 0, 0, length_ms, delay_ms)
                                struct.pack_into("<HH", eff, 16, strong, strong // 2)
                            real_id = ff_map.get(virt_id, -1)
                            struct.pack_into("<h", eff, 2, real_id)
                            try:
                                fcntl.ioctl(src_fd, EVIOCSFF, eff)
                                ff_map[virt_id] = struct.unpack_from("<h", eff, 2)[0]
                            except OSError:
                                ret = -errno.EINVAL
                            struct.pack_into("<i", up, 4, ret)
                            fcntl.ioctl(ufd, UI_END_FF_UPLOAD, up)
                        except OSError:
                            pass

                    elif etype == EV_UINPUT and code == UI_FF_ERASE:
                        er = bytearray(12)
                        struct.pack_into("<I", er, 0, val)
                        try:
                            fcntl.ioctl(ufd, UI_BEGIN_FF_ERASE, er)
                            virt_id = struct.unpack_from("<I", er, 8)[0]
                            real_id = ff_map.pop(virt_id, None)
                            if real_id is not None:
                                try:
                                    fcntl.ioctl(src_fd, EVIOCRMFF, struct.pack("i", real_id))
                                except OSError:
                                    pass
                            struct.pack_into("<i", er, 4, 0)
                            fcntl.ioctl(ufd, UI_END_FF_ERASE, er)
                        except OSError:
                            pass

                    elif etype == EV_FF:
                        if code == FF_GAIN:
                            try:
                                os.write(src_fd, EV_STRUCT.pack(0, 0, EV_FF, FF_GAIN, val))
                            except OSError:
                                pass
                        else:
                            real_id = ff_map.get(code)
                            if real_id is not None:
                                try:
                                    os.write(src_fd, EV_STRUCT.pack(0, 0, EV_FF, real_id, val))
                                except OSError:
                                    pass
    finally:
        for rid in list(ff_map.values()):
            try:
                os.write(src_fd, EV_STRUCT.pack(0, 0, EV_FF, rid, 0))
                fcntl.ioctl(src_fd, EVIOCRMFF, struct.pack("i", rid))
            except OSError:
                pass
        if ufd >= 0:
            try:
                fcntl.ioctl(ufd, UI_DEV_DESTROY)
            except OSError:
                pass
            try:
                os.close(ufd)
            except OSError:
                pass
        if grab:
            try:
                fcntl.ioctl(src_fd, EVIOCGRAB, 0)
            except OSError:
                pass
        try:
            os.close(src_fd)
        except OSError:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-grab", action="store_true", help="Не захватывать физический DS4 монопольно")
    ap.add_argument("--wait", action="store_true", help="Ждать появления DualShock 4 и переподключаться")
    ap.add_argument("--pidfile", default="", help="Записать PID в файл")
    args = ap.parse_args()

    if args.pidfile:
        Path(args.pidfile).parent.mkdir(parents=True, exist_ok=True)
        Path(args.pidfile).write_text(f"{os.getpid()}\n", encoding="utf-8")

    stop_flag = [False]

    def _sig(_s, _f):
        stop_flag[0] = True

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    try:
        while not stop_flag[0]:
            ev = find_sony_gamepad()
            if not ev:
                if not args.wait:
                    return 0
                time.sleep(1.0)
                continue
            try:
                run_bridge(ev, grab=not args.no_grab, stop_flag=stop_flag)
            except OSError:
                pass
            if not args.wait:
                break
            time.sleep(1.0)
    finally:
        if args.pidfile:
            try:
                Path(args.pidfile).unlink(missing_ok=True)
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
