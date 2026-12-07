#!/usr/bin/env python3
"""
Закрывает всплывающие окна Eww (календарь) по нажатию Esc.

Устройство ввода НЕ захватывается — EVIOCGRAB не используется, поэтому
клавиша по-прежнему уходит в приложение, мы лишь дублируем своё
действие. Esc в других программах из-за этого не ломается.

Нужен доступ к /dev/input/event* — пользователь должен быть в группе
`input` (проверяется: `id | grep input`).

Как это работает:
  * находятся устройства, умеющие отдавать KEY_ESC (проверка по битовой
    маске возможностей, ioctl EVIOCGBIT) — обычно это 1-2 клавиатуры;
  * читаются события; при нажатии Esc проверяется, открыто ли окно
    Eww, и если да — оно закрывается;
  * при отключении устройства скрипт переоткрывает список.
"""
import fcntl
import glob
import os
import select
import struct
import subprocess
import sys
import time

EWW = os.environ.get("EWW_BIN", "eww").split()
CLOSE_ON_ESC = os.environ.get(
    "EWW_ESC_WINDOWS",
    "calendar brightness-input volume-input media-popup battery-popup power-popup popup-backdrop",
).split()
KEEP_OPEN = {"bar"}

EV_KEY = 1
KEY_ESC = 1
# _IOC(_IOC_READ, 'E', 0x20 + EV_KEY, 128)
EVIOCGBIT = 0x80804521
EVENT = struct.Struct("llHHi")


def supports_esc(fd):
    """Умеет ли устройство отдавать KEY_ESC."""
    try:
        buf = fcntl.ioctl(fd, EVIOCGBIT, b"\x00" * 128)
    except OSError:
        return False
    return bool(buf[0] & (1 << KEY_ESC))


def open_devices(exclude=None):
    """Открыть только те устройства, на которых возможен Esc."""
    exclude = exclude or ()
    out = []
    for path in sorted(glob.glob("/dev/input/event*")):
        if path in exclude:
            continue
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        if supports_esc(fd):
            out.append((path, fd))
        else:
            try:
                os.close(fd)
            except OSError:
                pass
    return out


def open_windows():
    """Имена открытых окон Eww."""
    try:
        out = subprocess.run(
            EWW + ["active-windows"], capture_output=True, text=True, timeout=2
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    names = set()
    for line in out.splitlines():
        name = line.split(":")[0].strip()
        if name:
            names.add(name)
    return names


def close_windows(names):
    targets = [n for n in names if n in CLOSE_ON_ESC and n not in KEEP_OPEN]
    if not targets:
        return
    popup_ctl = os.path.expanduser("~/.config/eww/scripts/popup-ctl.sh")
    if os.path.isfile(popup_ctl):
        try:
            subprocess.run([popup_ctl, "close-all"], capture_output=True, timeout=2)
            return
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        subprocess.run(EWW + ["close"] + targets, capture_output=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def main():
    if not glob.glob("/dev/input/event*"):
        print("Нет доступа к /dev/input — нужен ввод с клавиатуры напрямую.",
              file=sys.stderr)
        return
    known = {}
    while True:
        # (пере)сканируем устройства: новая клавиатура тоже должна
        # работать, а не только та, что была при запуске
        for path, fd in open_devices(known):
            known[path] = fd
        if not known:
            time.sleep(3)
            continue
        try:
            last_scan = time.monotonic()
            while True:
                fd_to_path = {fd: path for path, fd in known.items()}
                r, _, _ = select.select(list(fd_to_path.keys()), [], [], 1.0)
                for fd in r:
                    try:
                        data = os.read(fd, 24 * 64)
                    except BlockingIOError:
                        continue
                    except OSError:
                        path = fd_to_path.get(fd)
                        if path is not None:
                            known.pop(path, None)
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                        continue
                    for i in range(0, len(data) - 23, 24):
                        _, _, typ, code, val = EVENT.unpack_from(data, i)
                        if typ == EV_KEY and code == KEY_ESC and val == 1:
                            close_windows(open_windows())
                if not known:
                    break
                now = time.monotonic()
                if now - last_scan >= 30.0:  # раз в полминуты — новые устройства
                    for path, fd in open_devices(known):
                        known[path] = fd
                    last_scan = now
        except KeyboardInterrupt:
            return
        except OSError:
            pass
        finally:
            for fd in known.values():
                try:
                    os.close(fd)
                except OSError:
                    pass
            known = {}


if __name__ == "__main__":
    main()
