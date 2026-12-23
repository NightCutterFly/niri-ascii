#!/usr/bin/env python3
"""
Автоматически подгоняет панель Eww под текущую логическую ширину монитора Niri
и размер шрифта интерфейса Theme Hub, а при --reopen переоткрывает окно bar,
чтобы wlr-layer-shell пересчитал ширину после изменения масштаба дисплея.
"""

from __future__ import annotations

import glob
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HOME = Path.home()
CFG = HOME / ".config"
CACHE_EWW = HOME / ".cache" / "eww"
LOCK_PATH = CACHE_EWW / "switching.lock"
STATE_PATH = CFG / "theme-hub" / "state.json"


def _niri_env() -> dict[str, str]:
    env = dict(os.environ)
    ns = env.get("NIRI_SOCKET", "")
    if not ns or not os.path.exists(ns):
        runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        socks = sorted(glob.glob(f"{runtime}/niri.*.sock"), key=lambda p: os.path.getmtime(p), reverse=True)
        if socks:
            env["NIRI_SOCKET"] = socks[0]
    return env


def get_logical_width() -> int:
    try:
        r = subprocess.run(["niri", "msg", "-j", "outputs"], capture_output=True, text=True, timeout=2.0, env=_niri_env())
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            if isinstance(data, dict):
                # Приоритет — активный (focused) или первый включённый (prefer eDP-1)
                cands: list[tuple[int, int]] = []
                for name, info in data.items():
                    if not isinstance(info, dict):
                        continue
                    log = info.get("logical")
                    if isinstance(log, dict) and int(log.get("width") or 0) > 0:
                        prio = 0 if name.startswith("eDP-") else 1
                        cands.append((prio, int(log["width"])))
                if cands:
                    cands.sort(key=lambda x: x[0])
                    return cands[0][1]
    except Exception:
        pass
    return 1920


def get_ui_font_size() -> int:
    try:
        if STATE_PATH.is_file():
            d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("ui_font_size"):
                return max(10, int(d["ui_font_size"]))
    except Exception:
        pass
    return 13


def compute_fit(logical_w: int, ui_font_size: int) -> tuple[str, int, int]:
    eff_w = logical_w * (13.0 / max(11, ui_font_size))
    if eff_w >= 1760:
        return "full", 18, 68
    if eff_w >= 1420:
        return "medium", 8, 46
    return "compact", 0, 36


def main() -> int:
    reopen = "--reopen" in sys.argv[1:]
    logical_w = get_logical_width()
    ui_size = get_ui_font_size()
    bar_mode, media_limit, scale_w = compute_fit(logical_w, ui_size)

    if reopen:
        CACHE_EWW.mkdir(parents=True, exist_ok=True)
        try:
            LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")
            ping = subprocess.run(["eww", "ping"], capture_output=True, timeout=1.5)
            if ping.returncode == 0:
                subprocess.run(["eww", "close", "bar"], capture_output=True, timeout=2.0)
                time.sleep(0.15)
                subprocess.run(["eww", "open", "bar"], capture_output=True, timeout=4.0)
            else:
                start_sh = CFG / "eww" / "start.sh"
                if start_sh.is_file():
                    subprocess.run([str(start_sh)], capture_output=True, timeout=6.0)
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            try:
                LOCK_PATH.unlink(missing_ok=True)
            except OSError:
                pass

    try:
        subprocess.run(
            [
                "eww",
                "update",
                f"bar_mode={bar_mode}",
                f"media_limit={media_limit}",
                f"scale_w={scale_w}",
            ],
            capture_output=True,
            timeout=2.0,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
