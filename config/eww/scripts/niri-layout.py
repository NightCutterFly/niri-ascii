#!/usr/bin/env python3
"""
Мгновенный потоковый слушатель раскладки клавиатуры Niri для eww deflisten.
Читает NIRI_SOCKET напрямую в памяти без порождения процессов (<0.2 мс задержки,
не залипает и не отстаёт даже при 20 переключениях в секунду).
"""

import glob
import json
import os
import socket
import time


def map_short(name: str) -> str:
    low = name.lower()
    if "russian" in low or low == "ru":
        return "RU"
    if any(k in low for k in ("english", "american", "us", "gb", "uk")):
        return "EN"
    if "belarus" in low or low == "by":
        return "BY"
    if "ukrain" in low or low == "ua":
        return "UA"
    if "kazakh" in low or low == "kz":
        return "KZ"
    if "german" in low or low == "de":
        return "DE"
    if "french" in low or low == "fr":
        return "FR"
    if "spanish" in low or low == "es":
        return "ES"
    return (name[:2] or "--").upper()


def find_socket() -> str | None:
    s = os.environ.get("NIRI_SOCKET")
    if s and os.path.exists(s):
        return s
    socks = sorted(glob.glob(f"/run/user/{os.getuid()}/niri*.sock"))
    return socks[0] if socks else None


def stream_loop() -> None:
    names: list[str] = []
    cur_idx = 0
    last_emitted = ""

    def emit():
        nonlocal last_emitted
        if 0 <= cur_idx < len(names):
            code = map_short(names[cur_idx])
        else:
            code = "--"
        if code != last_emitted:
            last_emitted = code
            print(code, flush=True)

    while True:
        sock_path = find_socket()
        if not sock_path:
            time.sleep(1.0)
            continue
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.connect(sock_path)
                s.sendall(b'"EventStream"\n')
                s.shutdown(socket.SHUT_WR)
                with s.makefile("r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line or "KeyboardLayout" not in line:
                            continue
                        try:
                            ev = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if "KeyboardLayoutsChanged" in ev:
                            kl = ev["KeyboardLayoutsChanged"].get("keyboard_layouts") or {}
                            names = kl.get("names") or []
                            cur_idx = int(kl.get("current_idx", 0))
                            emit()
                        elif "KeyboardLayoutSwitched" in ev:
                            cur_idx = int(ev["KeyboardLayoutSwitched"].get("idx", 0))
                            emit()
        except Exception:
            pass
        time.sleep(0.5)


if __name__ == "__main__":
    stream_loop()
