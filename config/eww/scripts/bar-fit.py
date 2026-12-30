#!/usr/bin/env python3
"""
Автоматически подгоняет панель Eww под текущую логическую ширину монитора Niri
и размер шрифта интерфейса Theme Hub, синхронизирует :monitor в windows.yuck
с выбранным основным дисплеем (с безопасным откатом на 0 при отключении),
а при --reopen переоткрывает окно bar, чтобы wlr-layer-shell пересчитал ширину.
"""

from __future__ import annotations

import fcntl
import glob
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

HOME = Path.home()
CFG = HOME / ".config"
CACHE_EWW = HOME / ".cache" / "eww"
LOCK_PATH = CACHE_EWW / "switching.lock"
STATE_PATH = CFG / "theme-hub" / "state.json"
SYS_STATE_PATH = CFG / "theme-hub" / "system-state.json"
WINDOWS_YUCK = CFG / "eww" / "windows.yuck"
BUILTIN_PREFIXES = ("eDP-", "LVDS-", "DSI-")


def _niri_env() -> dict[str, str]:
    env = dict(os.environ)
    ns = env.get("NIRI_SOCKET", "")
    if not ns or not os.path.exists(ns):
        runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        socks = sorted(glob.glob(f"{runtime}/niri.*.sock"), key=lambda p: os.path.getmtime(p), reverse=True)
        if socks:
            env["NIRI_SOCKET"] = socks[0]
    return env


def get_niri_outputs_json() -> dict | None:
    try:
        r = subprocess.run(
            ["niri", "msg", "-j", "outputs"],
            capture_output=True,
            text=True,
            timeout=2.0,
            env=_niri_env(),
        )
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def get_primary_output(sys_state_path: Path | None = None) -> str:
    p = sys_state_path if sys_state_path is not None else SYS_STATE_PATH
    try:
        if p.is_file():
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                val = str(d.get("primary_output") or "").strip()
                if val and re.fullmatch(r"[A-Za-z0-9._-]+", val):
                    return val
    except Exception:
        pass
    return ""


def _is_enabled_output(info: object) -> bool:
    if not isinstance(info, dict):
        return False
    log = info.get("logical")
    return isinstance(log, dict) and int(log.get("width") or 0) > 0


def _eww_monitor_token_for_output(output_name: str, info: dict) -> str:
    """
    Eww (GTK3/Wayland) ищет мониторы по GdkMonitor::model (например "SyncMaster",
    "LQ156M1JW26"), а не по имени коннектора ("HDMI-A-1"). Используем model из
    `niri msg -j outputs`, а если model отсутствует — коннектор как fallback.
    """
    model = str(info.get("model") or "").strip() if isinstance(info, dict) else ""
    if model and "\n" not in model and "\r" not in model:
        return json.dumps(model, ensure_ascii=False)
    return json.dumps(output_name, ensure_ascii=False)


def resolve_effective_monitor(primary_output: str, outputs_data: dict | None) -> tuple[str, str]:
    """
    Возвращает (yuck_monitor_token, output_name):
      - если primary_output подключён и включён в Niri -> ('"<model>"', "<name>")
      - иначе -> ("0", fallback_name), чтобы Eww гарантированно открылся на доступном экране.
    """
    if isinstance(outputs_data, dict):
        info = outputs_data.get(primary_output) if primary_output else None
        if primary_output and _is_enabled_output(info):
            return _eww_monitor_token_for_output(primary_output, info), primary_output
        enabled = [name for name, oinfo in outputs_data.items() if _is_enabled_output(oinfo)]
        if enabled:
            enabled.sort(key=lambda n: (0 if n.startswith(BUILTIN_PREFIXES) else 1, n))
            return "0", enabled[0]
    return "0", ""


def _pids_by_comm(comm: str) -> list[int]:
    out: list[int] = []
    for ent in os.listdir("/proc"):
        if not ent.isdigit():
            continue
        try:
            if Path(f"/proc/{ent}/comm").read_text(encoding="utf-8").strip() == comm:
                out.append(int(ent))
        except OSError:
            continue
    return out


def sync_windows_yuck_monitor(
    primary_output: str | None = None,
    outputs_data: dict | None = None,
    windows_yuck: Path | None = None,
    restart_eww: bool = False,
) -> tuple[bool, str]:
    """
    Обновляет все директивы `:monitor ...` в windows.yuck под актуальный основной дисплей.
    Если файл меняется и restart_eww=True, останавливает eww ДО записи (защита systray)
    и запускает start.sh после записи.
    Возвращает (changed, effective_output_name).
    """
    win_path = windows_yuck if windows_yuck is not None else WINDOWS_YUCK
    if not win_path.is_file():
        return False, ""

    if primary_output is None:
        primary_output = get_primary_output()
    if outputs_data is None:
        outputs_data = get_niri_outputs_json()

    yuck_tok, eff_name = resolve_effective_monitor(primary_output, outputs_data)
    old_text = win_path.read_text(encoding="utf-8")
    new_text = re.sub(
        r"^([ \t]*:monitor[ \t]+).*$",
        lambda m: f"{m.group(1)}{yuck_tok}",
        old_text,
        flags=re.MULTILINE,
    )
    if new_text == old_text:
        return False, eff_name

    def _write_atomic() -> None:
        tmp = win_path.with_suffix(win_path.suffix + ".tmp")
        tmp.write_text(new_text, encoding="utf-8")
        os.replace(tmp, win_path)

    if not restart_eww:
        _write_atomic()
        return True, eff_name

    CACHE_EWW.mkdir(parents=True, exist_ok=True)
    try:
        LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")
        for pid in _pids_by_comm("eww"):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        for _ in range(25):
            if not _pids_by_comm("eww"):
                break
            time.sleep(0.03)
        _write_atomic()
        start_sh = CFG / "eww" / "start.sh"
        if start_sh.is_file():
            subprocess.run([str(start_sh)], capture_output=True, timeout=8.0)
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        try:
            LOCK_PATH.unlink(missing_ok=True)
        except OSError:
            pass
    return True, eff_name


def get_logical_width(outputs_data: dict | None = None, primary_output: str | None = None) -> int:
    data = outputs_data if outputs_data is not None else get_niri_outputs_json()
    prim = primary_output if primary_output is not None else get_primary_output()
    if isinstance(data, dict):
        if prim and _is_enabled_output(data.get(prim)):
            return int(data[prim]["logical"]["width"])
        cands: list[tuple[int, int]] = []
        for name, info in data.items():
            if not _is_enabled_output(info):
                continue
            prio = 0 if name.startswith(BUILTIN_PREFIXES) else 1
            cands.append((prio, int(info["logical"]["width"])))
        if cands:
            cands.sort(key=lambda x: x[0])
            return cands[0][1]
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


def get_bar_prefs(state_path: Path | None = None) -> dict[str, str]:
    """Читает пользовательские настройки виджетов панели из Theme Hub state.json."""
    prefs = {
        "bar_show_launcher": "true",
        "bar_hover_workspaces": "false",
        "bar_hover_brightness": "false",
        "bar_hover_volume": "false",
    }
    p = state_path if state_path is not None else STATE_PATH
    try:
        if p.is_file():
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                for key in list(prefs.keys()):
                    if key in d:
                        prefs[key] = "true" if bool(d[key]) else "false"
    except Exception:
        pass
    return prefs


def compute_fit(logical_w: int, ui_font_size: int) -> tuple[str, int, int]:
    """
    Возвращает (bar_mode, media_limit, scale_w) с учётом логической ширины (после
    масштабирования дисплея) и размера шрифта:
      - full:    >= 1760
      - medium:  1460..1759 (компактные подписи, без длинных sys_stats)
      - compact: 1320..1459 (без текста трека и даты, узкие ползунки)
      - tight:   <  1320    (масштаб 1.5x+ на 1080p — авто-сворачивание ползунков
                             и рабочих столов в hover-режим, чтобы панель не выпирала)
    """
    eff_w = logical_w * (13.0 / max(11, ui_font_size))
    if eff_w >= 1760:
        return "full", 18, 68
    if eff_w >= 1460:
        return "medium", 8, 46
    if eff_w >= 1320:
        return "compact", 0, 36
    return "tight", 0, 44


def main() -> int:
    args = set(sys.argv[1:])
    sync_only = "--sync-monitor-only" in args
    sync_mon = "--sync-monitor" in args or sync_only
    reopen = "--reopen" in args

    outputs_data = get_niri_outputs_json()
    primary = get_primary_output()

    restarted = False
    if sync_mon:
        changed, _ = sync_windows_yuck_monitor(
            primary_output=primary,
            outputs_data=outputs_data,
            restart_eww=(not sync_only),
        )
        restarted = changed and (not sync_only)
        if sync_only:
            return 0

    logical_w = get_logical_width(outputs_data=outputs_data, primary_output=primary)
    ui_size = get_ui_font_size()
    bar_mode, media_limit, scale_w = compute_fit(logical_w, ui_size)

    if reopen and not restarted:
        CACHE_EWW.mkdir(parents=True, exist_ok=True)
        reopen_lock_path = CACHE_EWW / "bar-fit-reopen.lock"
        lock_fd = open(reopen_lock_path, "w", encoding="utf-8")
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_fd.close()
            return 0
        try:
            LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")
            # Полный перезапуск демона необходим после смены scale в Niri:
            # `eww close/open bar` не сбрасывает закэшированный размер GdkMonitor.
            subprocess.run(["eww", "kill"], capture_output=True, timeout=2.0)
            for _ in range(25):
                if not _pids_by_comm("eww"):
                    break
                time.sleep(0.03)
            for pid in _pids_by_comm("eww"):
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            for _ in range(15):
                if not _pids_by_comm("eww"):
                    break
                time.sleep(0.03)
            runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
            for sock in runtime_dir.glob("eww-server_*"):
                try:
                    sock.unlink(missing_ok=True)
                except OSError:
                    pass
            start_sh = CFG / "eww" / "start.sh"
            if start_sh.is_file():
                subprocess.run([str(start_sh)], capture_output=True, timeout=8.0)
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            try:
                LOCK_PATH.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                lock_fd.close()
            except OSError:
                pass

    bar_prefs = get_bar_prefs()
    try:
        subprocess.run(
            [
                "eww",
                "update",
                f"bar_mode={bar_mode}",
                f"media_limit={media_limit}",
                f"scale_w={scale_w}",
                f"bar_show_launcher={bar_prefs['bar_show_launcher']}",
                f"bar_hover_workspaces={bar_prefs['bar_hover_workspaces']}",
                f"bar_hover_brightness={bar_prefs['bar_hover_brightness']}",
                f"bar_hover_volume={bar_prefs['bar_hover_volume']}",
            ],
            capture_output=True,
            timeout=2.0,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
