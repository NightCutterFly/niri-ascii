#!/usr/bin/env python3
"""
Авто-защита от чёрного экрана в Niri:
Если все физически подключённые мониторы оказались выключены (`off`) — например,
ноутбук отключили от внешнего монитора, а встроенный eDP-1 остался выключен в
~/.config/niri/settings.kdl — скрипт мгновенно включает встроенный дисплей
(или первый доступный) и убирает `off` из settings.kdl и system.json.

Использование:
  display-failsafe.py --once    # разовая проверка (например, при старте Niri)
  display-failsafe.py --watch   # проверка при старте + отслеживание отключения мониторов
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

HOME = Path.home()
NIRI_SETTINGS = HOME / ".config" / "niri" / "settings.kdl"
SYS_STATE = HOME / ".config" / "theme-hub" / "system-state.json"
LOCK_FILE = HOME / ".cache" / "theme-hub" / "display-failsafe.lock"
BAR_FIT_PY = HOME / ".config" / "eww" / "scripts" / "bar-fit.py"

BUILTIN_PREFIXES = ("eDP-", "LVDS-", "DSI-")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def get_niri_outputs() -> dict | None:
    try:
        res = subprocess.run(
            ["niri", "msg", "-j", "outputs"],
            capture_output=True,
            text=True,
            timeout=2.5,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None
        data = json.loads(res.stdout)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def is_output_enabled(info: dict) -> bool:
    if not isinstance(info, dict):
        return False
    return info.get("logical") is not None or info.get("current_mode") is not None


def pick_fallback_output(outputs: dict) -> str | None:
    if not outputs:
        return None
    for name in sorted(outputs.keys()):
        if name.startswith(BUILTIN_PREFIXES):
            return name
    return sorted(outputs.keys())[0]


def strip_off_from_kdl(output_name: str) -> bool:
    """Убирает строку `off` внутри блока `output "<output_name>" { ... }` в settings.kdl."""
    if not NIRI_SETTINGS.is_file():
        return False
    try:
        text = NIRI_SETTINGS.read_text(encoding="utf-8")
    except OSError:
        return False

    block_re = re.compile(
        r'(output\s+"' + re.escape(output_name) + r'"\s*\{)([^}]*)(\})',
        re.DOTALL,
    )

    changed = False

    def _repl(m: re.Match) -> str:
        nonlocal changed
        body = m.group(2)
        new_body, count = re.subn(r'^[ \t]*off[ \t]*\r?\n?', '', body, flags=re.MULTILINE)
        if count > 0:
            changed = True
        return m.group(1) + new_body + m.group(3)

    new_text = block_re.sub(_repl, text)
    if changed and new_text != text:
        _atomic_write(NIRI_SETTINGS, new_text)
        return True
    return False


def clear_off_in_system_json(output_name: str) -> bool:
    if not SYS_STATE.is_file():
        return False
    try:
        data = json.loads(SYS_STATE.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    ov2 = data.get("outputs_v2")
    if isinstance(ov2, dict) and isinstance(ov2.get(output_name), dict):
        if ov2[output_name].get("enabled") is False:
            ov2[output_name]["enabled"] = True
            _atomic_write(SYS_STATE, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            return True
    return False


def notify(title: str, body: str) -> None:
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(
                ["notify-send", "-a", "Theme Hub", "-i", "video-display-symbolic", title, body],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


def sync_primary_on_hotplug(outputs: dict) -> None:
    """Синхронизирует :monitor в Eww и xrandr --primary при подключении/отключении экранов."""
    if BAR_FIT_PY.is_file():
        try:
            subprocess.run(
                ["python3", str(BAR_FIT_PY), "--sync-monitor"],
                capture_output=True,
                timeout=8.0,
            )
        except Exception:
            pass
    if shutil.which("xrandr") and os.environ.get("DISPLAY") and SYS_STATE.is_file():
        try:
            data = json.loads(SYS_STATE.read_text(encoding="utf-8"))
            prim = str(data.get("primary_output") or "").strip() if isinstance(data, dict) else ""
            if prim and is_output_enabled(outputs.get(prim)):
                subprocess.Popen(
                    ["xrandr", "--output", prim, "--primary"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception:
            pass


def _outputs_signature(outputs: dict) -> tuple:
    """Сигнатура топологии и состояния мониторов для пропуска лишних вызовов bar-fit/xrandr."""
    items = []
    for name in sorted(outputs.keys()):
        info = outputs.get(name) or {}
        if not isinstance(info, dict):
            continue
        log = info.get("logical") or {}
        if not isinstance(log, dict):
            log = {}
        items.append((
            name,
            is_output_enabled(info),
            log.get("x"),
            log.get("y"),
            log.get("width"),
            log.get("height"),
            log.get("scale"),
            info.get("model"),
        ))
    return tuple(items)


def check_and_recover_with_sig(
    dry_run: bool = False,
    last_sig: tuple | None = None,
) -> tuple[bool, str, tuple | None]:
    """Проверяет подключённые экраны и возвращает (recovered, msg, current_sig)."""
    outputs = get_niri_outputs()
    if outputs is None:
        return False, "niri-unavailable", last_sig
    if not outputs:
        return False, "no-outputs", last_sig

    cur_sig = _outputs_signature(outputs)
    enabled = [name for name, info in outputs.items() if is_output_enabled(info)]
    if enabled:
        if not dry_run and cur_sig != last_sig:
            sync_primary_on_hotplug(outputs)
        return False, f"ok ({', '.join(sorted(enabled))})", cur_sig

    target = pick_fallback_output(outputs)
    if not target:
        return False, "no-target", cur_sig

    if dry_run:
        return True, f"would-enable {target}", cur_sig

    # 1. Мгновенно включаем матрицу через Niri IPC
    subprocess.run(["niri", "msg", "output", target, "on"], capture_output=True, timeout=2.5)
    # 2. Убираем `off` из settings.kdl и system.json, чтобы не погасло после перезагрузки
    strip_off_from_kdl(target)
    clear_off_in_system_json(target)
    notify(
        "Авто-восстановление дисплея",
        f"Все подключённые экраны были отключены — включён {target}.",
    )
    return True, f"recovered {target}", None


def check_and_recover(dry_run: bool = False) -> tuple[bool, str]:
    """Проверяет подключённые экраны. Если все выключены — включает встроенный/первый."""
    recovered, msg, _sig = check_and_recover_with_sig(dry_run=dry_run, last_sig=None)
    return recovered, msg


def watch_loop() -> int:
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = open(LOCK_FILE, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0

    last_sig: tuple | None = None
    # Проверка сразу при старте Niri (плюс повтор через 1.5с после подгрузки settings.kdl)
    for delay in (0.0, 0.8, 1.5):
        if delay:
            time.sleep(delay)
        _rec, _msg, last_sig = check_and_recover_with_sig(last_sig=last_sig)

    # Подписываемся на event-stream Niri (нулевая нагрузка на CPU в простое)
    while True:
        proc = None
        try:
            proc = subprocess.Popen(
                ["niri", "msg", "-j", "event-stream"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            assert proc.stdout is not None
            last_check = time.monotonic()
            for line in proc.stdout:
                if not line.strip():
                    continue
                # События, которые могут сопровождать отключение/изменение монитора
                if any(k in line for k in ("WorkspacesChanged", "ConfigLoaded", "Output")):
                    now = time.monotonic()
                    if now - last_check >= 0.35:
                        last_check = now
                        _rec, _msg, last_sig = check_and_recover_with_sig(last_sig=last_sig)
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Авто-защита от чёрного экрана в Niri")
    parser.add_argument("--once", action="store_true", help="Выполнить разовую проверку и выйти")
    parser.add_argument("--watch", action="store_true", help="Проверить при старте и следить за мониторами")
    parser.add_argument("--dry-run", action="store_true", help="Показать статус без изменений")
    args = parser.parse_args()

    if args.watch:
        return watch_loop()

    recovered, msg = check_and_recover(dry_run=args.dry_run)
    print(f"[display-failsafe] {msg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
