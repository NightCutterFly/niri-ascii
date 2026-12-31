#!/usr/bin/env python3
"""
Фоновый монитор питания и мигратор приложений между dGPU (NVIDIA) и iGPU (AMD/Intel):
  - При отключении от сети (AC -> батарея): если какие-то приложения удерживают dGPU,
    показывает интерактивное уведомление (SwayNC / notify-send --action) с кнопкой
    «Перезапустить на встройке», чтобы освободить dGPU для выгрузки в 0 Вт.
  - При подключении к сети (батарея -> AC): когда dGPU просыпается, может предложить
    перевести запущенные на встройке тяжёлые приложения обратно на dGPU.
  - CLI-режимы для Theme Hub:
      migrate-igpu   — перезапустить все держащие dGPU приложения на встройке
      migrate-dgpu   — перезапустить запущенные тяжёлые приложения на dGPU
      status         — вывести JSON со списком приложений на dGPU / iGPU
      --daemon       — фоновый мониторинг AC <-> батарея
"""

from __future__ import annotations

import fcntl
import glob
import json
import os
from pathlib import Path
import re
import shlex
import signal
import shutil
import stat
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gpu_detect
import gpu_handles

HOME = Path.home()
CFG = HOME / ".config"
GPU_STATE_PATH = CFG / "theme-hub" / "gpu-state.json"
GPU_POLICY_HELPER = Path("/usr/local/libexec/niri-ascii/gpu-policy-helper.sh")
GPU_RUN = HOME / ".local" / "bin" / "gpu-run"
WP_CTL = CFG / "theme-hub" / "wallpaper-ctl.sh"
LOCK_FILE = HOME / ".cache" / "theme-hub" / "gpu-switch-daemon.lock"
USER_APPS_DIR = HOME / ".local" / "share" / "applications"
SYS_APPS_DIR = Path("/usr/share/applications")

# Системные процессы, которые НИКОГДА нельзя убивать при миграции
PROTECTED_COMMS = {
    "niri", "xwayland", "xwayland-satell", "xwayland-satellite",
    "eww", "kitty", "btop", "systemd", "dbus-daemon", "dbus-broker",
    "pipewire", "wireplumber", "polkit-gnome-au", "hypridle", "awww-daemon",
    "cliphist", "wl-paste", "xdg-desktop-por", "ssh-agent", "gpg-agent",
}

# Тихие фоновые процессы, которые переводятся на встройку автоматически без вопросов
BG_FREEABLE = {"swaync", "mpvpaper"}

# Известные семейства тяжёлых GUI-приложений: ключ -> (название, desktop_id, comm-подстроки, cmd_fallback)
KNOWN_APPS: dict[str, dict] = {
    "firefox": {
        "name": "Firefox",
        "desktop": "firefox.desktop",
        "comms": ("firefox", "web content", "isolated web co", "webextensions", "rdd process", "utility process"),
        "fallback": ["/usr/lib/firefox/firefox"],
        "heavy": True,
    },
    "telegram": {
        "name": "Telegram",
        "desktop": "org.telegram.desktop.desktop",
        "comms": ("telegram", "telegram-deskto"),
        "fallback": ["Telegram"],
        "quit_cmd": ["Telegram", "-quit"],
        "heavy": False,  # Держим на iGPU (Mesa EGL нужен для Telegram Mini Apps)
    },
    "spotify": {
        "name": "Spotify",
        "desktop": "spotify-launcher.desktop",
        "comms": ("spotify", "spotify-launche"),
        "fallback": ["spotify-launcher"],
        "heavy": True,
    },
    "steam": {
        "name": "Steam",
        "desktop": "steam.desktop",
        "comms": ("steam", "steamwebhelper", "steam-runtime", "srt-bwrap", "pressure-vessel"),
        "fallback": ["/usr/bin/steam"],
        "quit_cmd": ["/usr/bin/steam", "-shutdown"],
        "heavy": True,
    },
    "vesktop": {
        "name": "Vesktop",
        "desktop": "vesktop.desktop",
        "comms": ("vesktop",),
        "fallback": ["/usr/bin/vesktop"],
        "heavy": True,
    },
    "discord": {
        "name": "Discord",
        "desktop": "discord.desktop",
        "comms": ("discord",),
        "fallback": ["discord"],
        "heavy": True,
    },
    "antigravity": {
        "name": "Antigravity",
        "desktop": "antigravity.desktop",
        "comms": ("antigravity",),
        "fallback": ["/opt/Antigravity/antigravity"],
        "heavy": False,  # Не трогаем IDE авто-уведомлением на AC, но переводим по кнопке или если держит dGPU на батарее
    },
    "chromium": {
        "name": "Chromium",
        "desktop": "chromium.desktop",
        "comms": ("chromium", "chrome"),
        "fallback": ["chromium"],
        "heavy": True,
    },
    "brave": {
        "name": "Brave",
        "desktop": "brave-browser.desktop",
        "comms": ("brave",),
        "fallback": ["brave"],
        "heavy": True,
    },
    "nautilus": {
        "name": "Nautilus",
        "desktop": "org.gnome.Nautilus.desktop",
        "comms": ("nautilus",),
        "fallback": ["nautilus"],
        "quit_cmd": ["nautilus", "-q"],
        "heavy": False,
    },
    "dolphin": {
        "name": "Dolphin",
        "desktop": "org.kde.dolphin.desktop",
        "comms": ("dolphin",),
        "fallback": ["dolphin"],
        "heavy": False,
    },
    "thunar": {
        "name": "Thunar",
        "desktop": "thunar.desktop",
        "comms": ("thunar",),
        "fallback": ["thunar"],
        "quit_cmd": ["thunar", "-q"],
        "heavy": False,
    },
    "obs": {
        "name": "OBS Studio",
        "desktop": "com.obsproject.Studio.desktop",
        "comms": ("obs",),
        "fallback": ["obs"],
        "heavy": True,
    },
    "blender": {
        "name": "Blender",
        "desktop": "blender.desktop",
        "comms": ("blender",),
        "fallback": ["blender"],
        "heavy": True,
    },
    "portproton": {
        "name": "PortProton",
        "desktop": "portproton.desktop",
        "comms": ("portproton",),
        "fallback": ["portproton"],
        "heavy": True,
    },
}


def load_state() -> dict:
    st = {
        "policy_mode": "auto",
        "tdp_watts": 0,
        "default_mode": "auto",
        "force_all": "none",
        "notify_on_battery": True,
        "notify_on_ac": True,
        "app_modes": {},
    }
    if GPU_STATE_PATH.is_file():
        try:
            d = json.loads(GPU_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                st.update(d)
        except Exception:
            pass
    return st


def ac_online() -> int | None:
    for p in glob.glob("/sys/class/power_supply/*"):
        try:
            if Path(f"{p}/type").read_text().strip() == "Mains":
                return int(Path(f"{p}/online").read_text().strip())
        except Exception:
            continue
    return None


def dgpu_ready() -> bool:
    if not os.path.exists("/dev/nvidia0"):
        return False
    try:
        return any(ln.startswith("nvidia ") for ln in Path("/proc/modules").read_text().splitlines())
    except OSError:
        return False


def _nv_device_nodes() -> list[str]:
    nodes = [p for p in glob.glob("/dev/nvidia*") if not os.path.isdir(p)]
    for d in glob.glob("/sys/bus/pci/devices/*"):
        try:
            if Path(f"{d}/vendor").read_text().strip() == "0x10de":
                bdf = Path(d).name
                for suf in ("card", "render"):
                    link = Path(f"/dev/dri/by-path/pci-{bdf}-{suf}")
                    if link.exists():
                        nodes.append(str(link.resolve()))
        except OSError:
            pass
    return sorted(set(nodes))


def _proc_info(pid: int) -> tuple[str, list[str], int] | None:
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        argv = [a.decode("utf-8", errors="ignore") for a in raw.split(b"\x00") if a]
        uid = Path(f"/proc/{pid}").stat().st_uid
        return comm, argv, uid
    except OSError:
        return None


def _identify_family(comm: str, argv: list[str]) -> tuple[str, dict] | None:
    cl = comm.lower()
    if cl in PROTECTED_COMMS or cl in BG_FREEABLE:
        return None
    full_cmd = " ".join(argv).lower()
    if "theme-hub" in full_cmd or "gpu-switch-daemon" in full_cmd:
        return None
    # Ищем среди известных семейств
    for key, meta in KNOWN_APPS.items():
        for c in meta["comms"]:
            if cl == c or cl.startswith(c):
                return key, meta
        if key in ("firefox", "telegram", "spotify", "steam", "vesktop", "antigravity", "blender", "obs", "portproton"):
            if f"/{key}" in full_cmd or f" {key}" in full_cmd:
                return key, meta
    # Пропускаем вспомогательные процессы без известного семейства
    if any(tok in full_cmd for tok in ("--type=gpu-process", "--type=renderer", "--type=utility", "-contentproc", "language_server")):
        return None
    if not argv:
        return None
    return f"custom:{cl}", {
        "name": comm,
        "desktop": "",
        "comms": (cl,),
        "fallback": argv,
        "heavy": False,
    }


def get_dgpu_holder_apps() -> dict[str, dict]:
    """Возвращает словарь семейств пользовательских GUI-приложений, удерживающих dGPU."""
    hres = gpu_handles.find_gpu_holders(vendor="nvidia")
    my_uid = os.getuid()
    found: dict[str, dict] = {}
    for h in hres.holders:
        if h.pid == os.getpid() or h.uid != my_uid:
            continue
        ident = _identify_family(h.comm, h.cmdline)
        if not ident:
            continue
        key, meta = ident
        entry = found.setdefault(key, {
            "key": key,
            "name": meta["name"],
            "desktop": meta.get("desktop", ""),
            "fallback": meta.get("fallback", h.cmdline),
            "quit_cmd": meta.get("quit_cmd"),
            "pids": [],
        })
        entry["pids"].append(h.pid)
    return found


def get_running_heavy_apps(exclude_keys: set[str] | None = None) -> dict[str, dict]:
    """Находит запущенные тяжёлые GUI-приложения пользователя (для перевода на dGPU)."""
    exclude = exclude_keys or set()
    my_uid = os.getuid()
    found: dict[str, dict] = {}
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        pi = _proc_info(pid)
        if not pi:
            continue
        comm, argv, uid = pi
        if uid != my_uid or not argv:
            continue
        cl = comm.lower()
        if cl in PROTECTED_COMMS or cl in BG_FREEABLE:
            continue
        for key, meta in KNOWN_APPS.items():
            if not meta.get("heavy") or key in exclude:
                continue
            if any(cl == c or cl.startswith(c) for c in meta["comms"]):
                item = found.setdefault(key, {
                    "key": key,
                    "name": meta["name"],
                    "desktop": meta.get("desktop", ""),
                    "fallback": meta.get("fallback", []),
                    "quit_cmd": meta.get("quit_cmd"),
                    "pids": [],
                })
                item["pids"].append(pid)
                break
    return found


def _all_pids_for_family(key: str, seed_pids: list[int]) -> list[int]:
    """Собирает все PID пользователя, относящиеся к семейству приложения."""
    my_uid = os.getuid()
    meta = KNOWN_APPS.get(key)
    if not meta:
        return list(seed_pids)
    pids = set(seed_pids)
    comms = meta["comms"]
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        pi = _proc_info(pid)
        if not pi or pi[2] != my_uid:
            continue
        cl = pi[0].lower()
        if any(cl == c or cl.startswith(c) for c in comms):
            pids.add(pid)
    return sorted(pids)


def _desktop_exec_argv(desktop_id: str, fallback: list[str]) -> list[str]:
    """Извлекает чистый Exec= из .desktop (с приоритетом ~/.local/share/applications), без gpu-run и %U/%F."""
    if desktop_id:
        for base in (USER_APPS_DIR, SYS_APPS_DIR):
            p = base / desktop_id
            if p.is_file():
                try:
                    in_entry = False
                    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
                        s = ln.strip()
                        if s.startswith("["):
                            in_entry = (s == "[Desktop Entry]")
                            continue
                        if in_entry and s.startswith("Exec="):
                            raw = s[5:].strip()
                            raw = re.sub(r"^.*?gpu-run\s+(?:--strict\s+)?--mode\s+\w+\s+--\s+", "", raw)
                            parts = shlex.split(raw)
                            clean = [a for a in parts if not re.fullmatch(r"%[a-zA-Z]", a) and a not in ("@@", "@@u")]
                            if clean:
                                return clean
                except Exception:
                    pass
    return list(fallback)


def free_bg_holders(to_igpu: bool = True) -> None:
    """Переводит mpvpaper и swaync на встройку (единый swaync-ctl.sh + systemd --user)."""
    if to_igpu:
        subprocess.run(["pkill", "-x", "mpvpaper"], capture_output=True, timeout=2)
        swaync_ctl = CFG / "niri" / "swaync-ctl.sh"
        if swaync_ctl.is_file():
            subprocess.run(["bash", str(swaync_ctl), "restart"], capture_output=True, timeout=5)
        elif shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "restart", "swaync.service"], capture_output=True, timeout=4)
    if WP_CTL.is_file():
        subprocess.run([str(WP_CTL), "power-sync"], capture_output=True, timeout=5)


def _terminate_family(app: dict) -> None:
    pids = _all_pids_for_family(app["key"], app.get("pids", []))
    if not pids:
        return
    qcmd = app.get("quit_cmd")
    if qcmd:
        try:
            subprocess.run(qcmd, capture_output=True, timeout=3)
        except Exception:
            pass
    deadline = time.monotonic() + 3.0
    if qcmd:
        while time.monotonic() < deadline:
            if not any(Path(f"/proc/{p}").exists() for p in pids):
                return
            time.sleep(0.2)
    # Мягкий SIGTERM
    for p in pids:
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        alive = [p for p in pids if Path(f"/proc/{p}").exists()]
        if not alive:
            return
        time.sleep(0.2)


def _launch_with_gpu_run(argv: list[str], target_mode: str) -> None:
    if not argv:
        return
    if GPU_RUN.is_file():
        cmd = [str(GPU_RUN), "--strict", "--mode", target_mode, "--", *argv]
    else:
        cmd = argv
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def migrate_apps(target_mode: str, only_holders: bool = True, notify: bool = True) -> list[str]:
    """Перезапускает приложения с нужным приоритетом GPU ('igpu' или 'dgpu')."""
    if target_mode == "igpu":
        free_bg_holders(to_igpu=True)
        apps = get_dgpu_holder_apps()
    else:
        if not dgpu_ready():
            if notify and shutil.which("notify-send"):
                subprocess.run([
                    "notify-send", "-u", "normal", "-i", "video-display-symbolic",
                    "Дискретная видеокарта выгружена",
                    "Сначала загрузите dGPU во вкладке «Видеокарта (dGPU)».",
                ], capture_output=True, timeout=3)
            return []
        holders = get_dgpu_holder_apps()
        apps = get_running_heavy_apps(exclude_keys=set(holders.keys()))

    migrated: list[str] = []
    for key, app in apps.items():
        argv = _desktop_exec_argv(app.get("desktop", ""), app.get("fallback", []))
        if not argv:
            continue
        _terminate_family(app)
        time.sleep(0.35)
        _launch_with_gpu_run(argv, target_mode)
        migrated.append(app["name"])

    if target_mode == "dgpu":
        free_bg_holders(to_igpu=False)

    if notify and shutil.which("notify-send"):
        if migrated:
            names = ", ".join(migrated)
            if target_mode == "igpu":
                subprocess.run([
                    "notify-send", "-u", "normal", "-i", "battery-good-symbolic",
                    "Приложения переведены на встройку",
                    f"Перезапущены на iGPU: {names}.\nДискретная видеокарта теперь свободна для выгрузки (0 Вт).",
                ], capture_output=True, timeout=3)
            else:
                _hw = gpu_detect.detect_gpus()
                dgpu_nm = _hw.get("dgpu_short") or _hw.get("dgpu_name") or "дискретную видеокарту"
                subprocess.run([
                    "notify-send", "-u", "normal", "-i", "video-display-symbolic",
                    "Приложения переведены на dGPU",
                    f"Перезапущены на {dgpu_nm}: {names}.",
                ], capture_output=True, timeout=3)
        else:
            msg = "Нет приложений, удерживающих dGPU — карта уже свободна." if target_mode == "igpu" else "Нет запущенных тяжёлых приложений на встройке."
            subprocess.run([
                "notify-send", "-u", "low", "-i", "video-display-symbolic",
                "Переключение GPU", msg,
            ], capture_output=True, timeout=3)
    return migrated


def _prompt_battery_migrate() -> None:
    """Показывает интерактивное уведомление с предложением перезапустить держателей dGPU на встройке."""
    if not shutil.which("notify-send"):
        return
    free_bg_holders(to_igpu=True)
    time.sleep(1.2)
    holders = get_dgpu_holder_apps()
    if not holders:
        return
    names = ", ".join(a["name"] for a in holders.values())
    try:
        r = subprocess.run(
            [
                "notify-send",
                "-u", "normal",
                "-t", "35000",
                "-i", "battery-good-symbolic",
                "-A", "migrate_igpu=Перезапустить на встройке",
                "-A", "ignore=Оставить",
                "Питание от батареи · dGPU занята",
                f"Видеокарту удерживают: {names}.\nПерезапустить их на встройке, чтобы выгрузить dGPU в 0 Вт?",
            ],
            capture_output=True,
            text=True,
            timeout=45,
        )
        if r.stdout.strip() == "migrate_igpu":
            migrate_apps("igpu", only_holders=True, notify=True)
    except Exception:
        pass


def _prompt_ac_migrate() -> None:
    """Показывает ненавязчивое уведомление при подключении к сети, если тяжёлые приложения остались на встройке."""
    if not shutil.which("notify-send"):
        return
    time.sleep(4.0)
    st = load_state()
    if st.get("policy_mode") == "force-off" or st.get("force_all") == "igpu":
        return
    if not dgpu_ready():
        return
    holders = get_dgpu_holder_apps()
    heavy = get_running_heavy_apps(exclude_keys=set(holders.keys()))
    if not heavy:
        return
    names = ", ".join(a["name"] for a in heavy.values())
    try:
        r = subprocess.run(
            [
                "notify-send",
                "-u", "low",
                "-t", "20000",
                "-i", "video-display-symbolic",
                "-A", "migrate_dgpu=Перевести на dGPU",
                "-A", "ignore=Оставить",
                "Питание от сети · dGPU активна",
                f"На встройке работают: {names}.\nПерезапустить их на дискретной видеокарте?",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if r.stdout.strip() == "migrate_dgpu":
            migrate_apps("dgpu", only_holders=False, notify=True)
    except Exception:
        pass


def _save_policy_state(policy_mode: str, default_mode: str | None = None) -> None:
    st = load_state()
    st["policy_mode"] = policy_mode
    if default_mode is not None:
        st["default_mode"] = default_mode
    try:
        GPU_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        GPU_STATE_PATH.write_text(json.dumps(st, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass


def _nvidia_module_available() -> bool:
    if not shutil.which("modinfo"):
        return True
    try:
        r = subprocess.run(["modinfo", "-n", "nvidia"], capture_output=True, timeout=2.0)
        return r.returncode == 0
    except Exception:
        return True


def _is_trusted_policy_helper(path: Path) -> bool:
    """Проверяет, что helper принадлежит root, не симлинк и не доступен на запись группе/остальным."""
    try:
        pst = os.lstat(path.parent)
        fst = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISDIR(pst.st_mode) or not stat.S_ISREG(fst.st_mode):
        return False
    if pst.st_uid != 0 or fst.st_uid != 0:
        return False
    if (pst.st_mode & 0o022) != 0 or (fst.st_mode & 0o022) != 0:
        return False
    if (fst.st_mode & 0o111) == 0:
        return False
    return True


def _apply_dgpu_action(policy_mode: str, action: str) -> bool:
    """Применяет режим dGPU через root-owned /usr/local/libexec/niri-ascii/gpu-policy-helper.sh."""
    if not _is_trusted_policy_helper(GPU_POLICY_HELPER) or not shutil.which("pkexec"):
        return False
    try:
        r = subprocess.run(
            ["pkexec", str(GPU_POLICY_HELPER), policy_mode, action],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if r.returncode == 0:
            _save_policy_state(policy_mode, default_mode="auto" if policy_mode == "auto" else None)
            return True
    except Exception:
        pass
    return False


def _prompt_dgpu_mismatch(on_startup: bool = False) -> None:
    """
    Проверяет несоответствие между источником питания и состоянием dGPU:
      - От батареи, но dGPU всё ещё загружена -> предлагает освободить и выгрузить dGPU (0 Вт).
      - От сети, но dGPU выгружена -> предлагает загрузить dGPU.
    """
    if not shutil.which("notify-send"):
        return
    hw = gpu_detect.detect_gpus()
    if not hw.get("has_dgpu"):
        return
    dgpu_nm = hw.get("dgpu_short") or hw.get("dgpu_name") or "дискретная видеокарта"

    # Даём время SwayNC и системному gpu-power-apply.service отработать первыми
    time.sleep(4.0 if on_startup else 3.0)

    cur_ac = ac_online()
    if cur_ac is None:
        return
    st = load_state()
    loaded = dgpu_ready()

    # Сценарий 1: Работа от батареи, а dGPU всё ещё загружена
    if cur_ac == 0 and loaded:
        if not st.get("notify_on_battery", True):
            return
        free_bg_holders(to_igpu=True)
        time.sleep(0.8)
        holders = get_dgpu_holder_apps()
        if holders:
            names = ", ".join(a["name"] for a in holders.values())
            body = (
                f"Ноут от батареи, но {dgpu_nm} загружена (удерживают: {names}).\n"
                "Перевести приложения на встройку и выгрузить dGPU в 0 Вт?"
            )
            btn = "Выгрузить dGPU (0 Вт)"
        else:
            body = (
                f"Ноут запущен от батареи, но {dgpu_nm} всё ещё загружена.\n"
                "Выгрузить её в 0 Вт и включить авто-режим?"
            )
            btn = "Выгрузить dGPU (0 Вт)"
        try:
            r = subprocess.run(
                [
                    "notify-send",
                    "-u", "normal",
                    "-t", "40000",
                    "-i", "battery-good-symbolic",
                    "-A", f"unload_dgpu={btn}",
                    "-A", "ignore=Оставить",
                    f"Питание от батареи · {dgpu_nm}",
                    body,
                ],
                capture_output=True,
                text=True,
                timeout=50,
            )
            if r.stdout.strip() == "unload_dgpu":
                if holders:
                    migrate_apps("igpu", only_holders=True, notify=False)
                    time.sleep(1.5)
                ok = _apply_dgpu_action("auto", "sleep")
                if ok and not dgpu_ready():
                    subprocess.run([
                        "notify-send", "-u", "normal", "-i", "battery-good-symbolic",
                        f"{dgpu_nm} выгружена (0 Вт)",
                        "Дискретная видеокарта отключена, включён авто-режим (сеть / батарея).",
                    ], capture_output=True, timeout=3)
                elif ok:
                    subprocess.run([
                        "notify-send", "-u", "normal", "-i", "battery-good-symbolic",
                        "Авто-режим включён",
                        f"{dgpu_nm} выгрузится сама, как только приложения освободят видеокарту.",
                    ], capture_output=True, timeout=3)
        except Exception:
            pass
        return

    # Сценарий 2: Работа от сети, а dGPU выгружена
    if cur_ac == 1 and not loaded:
        if not st.get("notify_on_ac", True):
            return
        if hw.get("dgpu_vendor") == "nvidia" and not _nvidia_module_available():
            subprocess.run([
                "notify-send", "-u", "normal", "-i", "dialog-warning-symbolic",
                f"Питание от сети · нет модуля для {dgpu_nm}",
                "Текущее ядро загружено без модуля nvidia — перезагрузись в нужное ядро или поставь nvidia-open-dkms.",
            ], capture_output=True, timeout=4)
            return
        try:
            r = subprocess.run(
                [
                    "notify-send",
                    "-u", "normal",
                    "-t", "40000",
                    "-i", "video-display-symbolic",
                    "-A", f"load_dgpu=Загрузить {dgpu_nm}",
                    "-A", "ignore=Оставить на встройке",
                    f"Питание от сети · {dgpu_nm} выгружена",
                    f"Ноут подключён к розетке, но {dgpu_nm} сейчас выключена.\nЗагрузить её и включить авто-режим?",
                ],
                capture_output=True,
                text=True,
                timeout=50,
            )
            if r.stdout.strip() == "load_dgpu":
                ok = _apply_dgpu_action("auto", "wake")
                if ok and dgpu_ready():
                    if WP_CTL.is_file():
                        subprocess.Popen([str(WP_CTL), "power-sync"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    subprocess.run([
                        "notify-send", "-u", "normal", "-i", "video-display-symbolic",
                        f"{dgpu_nm} загружена",
                        "Дискретная видеокарта активна, включён авто-режим (сеть / батарея).",
                    ], capture_output=True, timeout=3)
                elif ok:
                    subprocess.run([
                        "notify-send", "-u", "normal", "-i", "dialog-warning-symbolic",
                        f"Не удалось поднять {dgpu_nm}",
                        "Проверь Theme Hub → Видеокарта (dGPU) или журнал gpu-power-apply.service.",
                    ], capture_output=True, timeout=3)
        except Exception:
            pass
        return

    # Сценарий 3: От сети и dGPU уже активна (после подключения зарядки) — предложить перевести тяжёлые приложения
    if not on_startup and cur_ac == 1 and loaded and st.get("notify_on_ac", True):
        _prompt_ac_migrate()


def run_daemon() -> None:
    # На ПК без дискретной видеокарты фоновый демон не нужен — выходим чисто (0% RAM/CPU)
    hw = gpu_detect.detect_gpus()
    if not hw.get("has_dgpu"):
        print(f"[gpu-switch-daemon] Дискретная видеокарта не обнаружена (только {hw.get('igpu_name')}) — демон отключён.")
        return

    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    lf = open(LOCK_FILE, "w", encoding="utf-8")
    try:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # уже запущен

    last_ac = ac_online()
    prompt_busy = threading.Lock()

    def _run_prompt(fn, *args):
        if not prompt_busy.acquire(blocking=False):
            return
        try:
            fn(*args)
        finally:
            prompt_busy.release()

    # Проверка при старте системы: если ноут запустили от батареи с загруженной dGPU
    # или от розетки с выгруженной dGPU — показываем уведомление с кнопкой переключения!
    threading.Thread(target=_run_prompt, args=(_prompt_dgpu_mismatch, True), daemon=True).start()

    def _handle_ac_check() -> None:
        nonlocal last_ac
        cur_ac = ac_online()
        if cur_ac is None or cur_ac == last_ac:
            return
        prev = last_ac
        last_ac = cur_ac
        if prev == 1 and cur_ac == 0:
            # Отключили зарядку!
            threading.Thread(target=_run_prompt, args=(_prompt_dgpu_mismatch, False), daemon=True).start()
        elif prev == 0 and cur_ac == 1:
            # Подключили зарядку!
            if WP_CTL.is_file():
                subprocess.Popen([str(WP_CTL), "power-sync"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            threading.Thread(target=_run_prompt, args=(_prompt_dgpu_mismatch, False), daemon=True).start()

    while True:
        if shutil.which("udevadm"):
            proc = None
            try:
                proc = subprocess.Popen(
                    ["udevadm", "monitor", "--udev", "--subsystem-match=power_supply"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    if "power_supply" in line:
                        _handle_ac_check()
            except Exception:
                pass
            finally:
                if proc is not None and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            time.sleep(5.0)
            _handle_ac_check()
        else:
            time.sleep(5.0)
            _handle_ac_check()


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "--daemon":
        run_daemon()
        return 0
    if cmd == "migrate-igpu":
        res = migrate_apps("igpu", only_holders=True, notify=True)
        print(json.dumps({"migrated": res}, ensure_ascii=False))
        return 0
    if cmd == "migrate-dgpu":
        res = migrate_apps("dgpu", only_holders=False, notify=True)
        print(json.dumps({"migrated": res}, ensure_ascii=False))
        return 0
    if cmd == "test-notify-battery":
        _prompt_battery_migrate()
        return 0
    if cmd == "status":
        holders = get_dgpu_holder_apps()
        heavy_igpu = get_running_heavy_apps(exclude_keys=set(holders.keys()))
        print(json.dumps({
            "ac": ac_online(),
            "dgpu_ready": dgpu_ready(),
            "dgpu_apps": [a["name"] for a in holders.values()],
            "igpu_heavy_apps": [a["name"] for a in heavy_igpu.values()],
        }, ensure_ascii=False, indent=2))
        return 0
    print("Usage: gpu-switch-daemon.py [--daemon|migrate-igpu|migrate-dgpu|status|test-notify-battery]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
