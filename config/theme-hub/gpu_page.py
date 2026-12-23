#!/usr/bin/env python3
"""
Раздел «Видеокарта (dGPU)» Центра настроек (Theme Hub):
  - Живая телеметрия NVIDIA dGPU (состояние ready/absent, мощность Вт, лимит TDP, температура,
    P-state, загрузка %, VRAM, процессы-держатели dGPU)
  - Политика питания dGPU: Авто (сеть/батарея) / Всегда выгружена (0 Вт даже от сети!) / Всегда включена
  - Мгновенная загрузка и выгрузка dGPU (0 Вт) с автоматическим освобождением держателей (mpvpaper/swaync)
  - Ограничение TDP (ползунок Вт + пресеты Тихий/Баланс/Стандарт/Макс) с сохранением в /etc/gpu-power-policy.conf
  - Глобальный и поприложенческий приоритет GPU (auto / dGPU / iGPU) через ~/.local/bin/gpu-run
"""

from __future__ import annotations

from dataclasses import dataclass
import glob
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

import i18n
import gpu_detect
import gpu_power_fsm
import system_pages as sp

HOME = Path.home()
CFG = HOME / ".config"
GPU_STATE_PATH = CFG / "theme-hub" / "gpu-state.json"
POLICY_CONF = Path("/etc/gpu-power-policy.conf")
GPU_SCRIPT = Path("/usr/local/bin/gpu-power-state.sh")
GPU_HANDLES_DST = Path("/usr/local/share/niri-ascii/gpu_handles.py")
PM_CONF = Path("/etc/modprobe.d/nvidia-pm.conf")
INSTALL_BACKEND_SCRIPT = CFG / "theme-hub" / "install-gpu-policy.sh"
GPU_RUN = HOME / ".local" / "bin" / "gpu-run"
SWITCH_DAEMON = CFG / "theme-hub" / "gpu-switch-daemon.py"
USER_APPS_DIR = HOME / ".local" / "share" / "applications"
SYS_APPS_DIR = Path("/usr/share/applications")

FORCE_ALL_MODES = [
    ("none", "Авто (по состоянию dGPU и правилам приложений)"),
    ("igpu", "Принудительно ВСЕ на встройку (iGPU)"),
    ("dgpu", "Принудительно ВСЕ на дискретку (dGPU)"),
]

RECOMMENDED_AUTO_PATTERNS = (
    "steam.desktop", "portproton.desktop", "firefox.desktop",
    "spotify-launcher.desktop", "spotify.desktop",
    "vesktop.desktop", "discord.desktop", "antigravity.desktop",
    "sh.ppy.osu.desktop", "app.xmcl.voxelum.desktop", "xmcl.desktop",
    "blender.desktop", "com.obsproject.studio.desktop",
)

POLICY_MODES = [
    ("auto", "Авто по питанию (сеть → dGPU, батарея → 0 Вт)"),
    ("force-off", "Всегда выгружена (0 Вт, полная тишина даже от сети)"),
    ("force-on", "Всегда включена (даже от батареи)"),
]

RUN_MODES = [
    ("auto", "Авто: если dGPU загружена → на неё, иначе → встройка"),
    ("dgpu", "Всегда дискретная видеокарта (dGPU)"),
    ("igpu", "Всегда встройка (iGPU, тишина и экономия)"),
]

APP_OVERRIDE_MODES = [
    ("default", "По умолчанию (как в системе)"),
    ("auto", "Авто (dGPU если активна)"),
    ("dgpu", "Дискретная (dGPU)"),
    ("igpu", "Встройка (iGPU)"),
]


def _load_gpu_state() -> dict:
    st = {
        "policy_mode": "auto",
        "tdp_watts": 0,          # 0 = не ограничивать / заводской
        "default_mode": "auto",
        "force_all": "none",     # none | igpu | dgpu
        "notify_on_battery": True,
        "notify_on_ac": True,
        "app_modes": {},         # desktop_id -> "auto"|"dgpu"|"igpu"
    }
    if GPU_STATE_PATH.is_file():
        try:
            d = json.loads(GPU_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                st.update(d)
        except Exception:
            pass
    if POLICY_CONF.is_file():
        try:
            for ln in POLICY_CONF.read_text(encoding="utf-8").splitlines():
                if "=" in ln and not ln.strip().startswith("#"):
                    k, v = ln.split("=", 1)
                    k, v = k.strip(), v.strip().strip('"')
                    if k == "MODE" and v in ("auto", "force-off", "force-on"):
                        st["policy_mode"] = v
                    elif k == "TDP_WATTS" and v.isdigit():
                        st["tdp_watts"] = int(v)
        except OSError:
            pass
    return st


def _save_gpu_state(st: dict) -> None:
    sp.atomic_write(GPU_STATE_PATH, json.dumps(st, ensure_ascii=False, indent=2) + "\n")


def _ensure_polkit_agent() -> None:
    """Гарантирует, что запущен GUI-агент Polkit, чтобы pkexec показал окно пароля вместо ошибки /dev/tty."""
    rc, _, _ = sp.run_cmd(["pidof", "polkit-gnome-authentication-agent-1", "polkit-kde-authentication-agent-1"], timeout=1.5)
    if rc == 0:
        return
    if shutil.which("systemctl"):
        rc_s, _, _ = sp.run_cmd(["systemctl", "--user", "start", "polkit-gnome-agent.service"], timeout=2.5)
        if rc_s == 0:
            import time
            time.sleep(0.4)
            return
    for cand in (
        "/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1",
        "/usr/lib/polkit-kde-authentication-agent-1",
        "/usr/libexec/polkit-gnome-authentication-agent-1",
    ):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            sp.spawn_bg([cand])
            import time
            time.sleep(0.5)
            return


def _pkexec(script: str, timeout: float = 45.0) -> tuple[bool, str]:
    return sp.run_privileged_script(script, timeout=timeout)


def _read_gpu_telemetry() -> dict:
    info = {
        "present": False,
        "ready": False,
        "name": "Дискретная GPU не обнаружена / выгружена",
        "draw_w": None,
        "limit_w": None,
        "min_w": 35,
        "max_w": 130,
        "def_w": 115,
        "temp": None,
        "pstate": "—",
        "util": None,
        "vram_used": None,
        "vram_total": None,
        "holders": [],
        "holders_complete": True,
        "holders_status": "free",
        "holders_unreadable": 0,
        "holders_errors": [],
        "fsm_state": "Available",
        "runtime_status": "",
        "nvidia_rtd3_status": "",
        "nvidia_vram_status": "",
        "asus_dgpu_disable": None,
        "asusctl_available": False,
    }
    # Проверяем наличие NVIDIA на шине PCI и модуля ядра
    for d in glob.glob("/sys/bus/pci/devices/*"):
        try:
            if Path(f"{d}/vendor").read_text().strip() == "0x10de" and Path(f"{d}/class").read_text().strip().startswith("0x03"):
                info["present"] = True
                break
        except OSError:
            pass

    if os.path.exists("/dev/nvidia0") and shutil.which("nvidia-smi"):
        rc, out, _ = sp.run_cmd([
            "nvidia-smi", "-i", "0",
            "--query-gpu=name,power.draw,power.limit,enforced.power.limit,power.min_limit,power.max_limit,power.default_limit,temperature.gpu,pstate,utilization.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ], timeout=2.5)
        if rc == 0 and out:
            parts = [p.strip() for p in out.splitlines()[0].split(",")]
            if len(parts) >= 12:
                info["ready"] = True
                info["present"] = True
                info["name"] = parts[0]
                def _flt(x):
                    try:
                        return float(x)
                    except ValueError:
                        return None
                info["draw_w"] = _flt(parts[1])
                info["limit_w"] = _flt(parts[2]) or _flt(parts[3])
                mn = _flt(parts[4])
                mx = _flt(parts[5])
                df = _flt(parts[6])
                if mn is not None:
                    info["min_w"] = max(25, int(round(mn)))
                if mx is not None and mx >= 40:
                    info["max_w"] = int(round(mx))
                if df is not None:
                    info["def_w"] = int(round(df))
                info["temp"] = _flt(parts[7])
                info["pstate"] = parts[8]
                info["util"] = _flt(parts[9])
                info["vram_used"] = _flt(parts[10])
                info["vram_total"] = _flt(parts[11])

    # Единый снимок состояния FSM + процессов-держателей (PCI BDF + DRM + NVIDIA + PCI audio)
    fsm_snap = gpu_power_fsm.inspect_dgpu_state(use_fuser=True)
    info["holders"] = [
        f"{h['comm']} ({h['pid']})" + (" [root]" if h.get("uid") == 0 else "")
        for h in fsm_snap.holders
    ]
    info["holders_complete"] = fsm_snap.holders_complete
    info["holders_status"] = fsm_snap.state.value
    info["holders_unreadable"] = fsm_snap.holders_unreadable
    info["holders_errors"] = fsm_snap.errors
    info["fsm_state"] = fsm_snap.state.value
    info["runtime_status"] = fsm_snap.runtime_status
    info["nvidia_rtd3_status"] = fsm_snap.nvidia_rtd3_status
    info["nvidia_vram_status"] = fsm_snap.nvidia_vram_status
    info["asus_dgpu_disable"] = fsm_snap.asus_dgpu_disable
    info["asusctl_available"] = fsm_snap.asusctl_available

    return info


def _scan_launchable_apps() -> list[dict]:
    """Сканирует установленные GUI-приложения и игры для настройки приоритета GPU."""
    apps: dict[str, dict] = {}
    for base in (SYS_APPS_DIR, USER_APPS_DIR):
        if not base.is_dir():
            continue
        for fp in sorted(base.glob("*.desktop")):
            try:
                txt = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            in_entry = False
            name = ""
            exec_line = ""
            no_display = False
            cats = ""
            for ln in txt.splitlines():
                s = ln.strip()
                if s.startswith("["):
                    in_entry = (s == "[Desktop Entry]")
                    continue
                if not in_entry or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                if k == "Name" and not name:
                    name = v.strip()
                elif k == "Exec" and not exec_line:
                    exec_line = v.strip()
                elif k == "NoDisplay" and v.strip().lower() == "true":
                    no_display = True
                elif k == "Categories":
                    cats = v.strip()
            if no_display or not name or not exec_line:
                continue
            did = fp.name
            is_game = any(k in (cats + " " + name + " " + did).lower() for k in (
                "game", "steam", "proton", "lutris", "heroic", "prism", "minecraft", "blender", "obs", "kdenlive", "davinci", "godot", "unity"
            ))
            apps[did] = {
                "id": did,
                "name": name,
                "exec": exec_line,
                "is_game": is_game,
                "sys_path": SYS_APPS_DIR / did,
                "user_path": USER_APPS_DIR / did,
            }
    # Игры и тяжёлые 3D-программы поднимаем вверх списка
    return sorted(apps.values(), key=lambda a: (0 if a["is_game"] else 1, a["name"].lower()))


def _apply_app_gpu_override(app_info: dict, mode: str) -> tuple[bool, str]:
    """Безопасно настраивает ~/.local/share/applications/<id>.desktop с обёрткой gpu-run,
    сохраняя пользовательские переменные среды (LD_AUDIT, HTTP_PROXY и др.)."""
    sys_p: Path = app_info["sys_path"]
    usr_p: Path = app_info["user_path"]

    if mode == "default":
        if usr_p.is_file():
            try:
                txt = usr_p.read_text(encoding="utf-8", errors="replace")
                # Удаляем файл только если он был создан нами целиком из системного .desktop
                if "X-ThemeHub-GpuManaged=true" in txt and sys_p.is_file():
                    usr_p.unlink()
                else:
                    cleaned = re.sub(r"^(Exec=).*?gpu-run\s+(?:--strict\s+)?--mode\s+\w+\s+--\s+", r"\1", txt, flags=re.MULTILINE)
                    cleaned = re.sub(r"^X-ThemeHub-GpuManaged=true\n?", "", cleaned, flags=re.MULTILINE)
                    sp.atomic_write(usr_p, cleaned)
            except OSError:
                pass
        return True, "Сброшено на системное значение"

    # ВАЖНО: сначала читаем существующий пользовательский .desktop, чтобы не потерять LD_AUDIT / HTTP_PROXY!
    created_from_sys = False
    if usr_p.is_file():
        src = usr_p
    elif sys_p.is_file():
        src = sys_p
        created_from_sys = True
    else:
        return False, "Не найден .desktop файл"
    try:
        txt = src.read_text(encoding="utf-8", errors="replace")
        # Убираем предыдущую обёртку gpu-run, если была
        txt = re.sub(r"^(Exec=).*?gpu-run\s+(?:--strict\s+)?--mode\s+\w+\s+--\s+", r"\1", txt, flags=re.MULTILINE)
        gpu_run_s = str(GPU_RUN)
        new_txt, n = re.subn(
            r"^(Exec=)(.+)$",
            rf"\1{gpu_run_s} --mode {mode} -- \2",
            txt,
            count=1,
            flags=re.MULTILINE,
        )
        if n == 0:
            return False, "В .desktop нет строки Exec="
        if created_from_sys and "X-ThemeHub-GpuManaged=" not in new_txt:
            new_txt = new_txt.rstrip("\n") + "\nX-ThemeHub-GpuManaged=true\n"
        USER_APPS_DIR.mkdir(parents=True, exist_ok=True)
        # Если usr_p был симлинком (например Flatpak), atomic_write заменит ссылку локальной копией, не трогая оригинал
        sp.atomic_write(usr_p, new_txt)
        if shutil.which("update-desktop-database"):
            sp.spawn_bg(["update-desktop-database", str(USER_APPS_DIR)])
        return True, "OK"
    except Exception as exc:
        return False, str(exc)


def apply_recommended_auto_modes(st: dict | None = None) -> list[str]:
    """Назначает умный режим auto (dGPU если загружена -> иначе iGPU) для игр и тяжёлых программ."""
    if st is None:
        st = _load_gpu_state()
    apps = _scan_launchable_apps()
    am = st.setdefault("app_modes", {})
    applied: list[str] = []
    for a in apps:
        did_l = a["id"].lower()
        if did_l.startswith("wine-extension-"):
            continue
        if did_l == "org.telegram.desktop.desktop":
            ok, _ = _apply_app_gpu_override(a, "igpu")
            if ok:
                am[a["id"]] = "igpu"
                applied.append(a["name"])
            continue
        is_target = a["is_game"] or did_l in RECOMMENDED_AUTO_PATTERNS
        if not is_target:
            continue
        ok, _ = _apply_app_gpu_override(a, "auto")
        if ok:
            am[a["id"]] = "auto"
            applied.append(a["name"])
    _save_gpu_state(st)
    return applied


@dataclass
class GpuBackendStatus:
    state: str  # "not_installed" | "needs_setup" | "ready" | "check_failed"
    detail: str
    installer_available: bool = True


def check_gpu_backend_status(
    gpu_script: Path | None = None,
    policy_conf: Path | None = None,
    pm_conf: Path | None = None,
    handles_dst: Path | None = None,
    patch_script: Path | None = None,
) -> GpuBackendStatus:
    """
    Явно определяет состояние системного GPU backend (/usr/local/bin/gpu-power-state.sh):
      - not_installed : скрипт отсутствует или не исполняем
      - needs_setup   : скрипт установлен, но не настроен (нет policy-поддержки, конфига или патча VRAM)
      - ready         : backend установлен и готов к работе
      - check_failed  : не удалось проверить состояние из-за ошибки ОС / прав доступа
    """
    script_p = gpu_script if gpu_script is not None else GPU_SCRIPT
    policy_p = policy_conf if policy_conf is not None else POLICY_CONF
    pm_p = pm_conf if pm_conf is not None else PM_CONF
    handles_p = handles_dst if handles_dst is not None else GPU_HANDLES_DST
    installer_p = patch_script if patch_script is not None else INSTALL_BACKEND_SCRIPT

    try:
        installer_ok = installer_p.is_file()
    except OSError:
        installer_ok = False

    try:
        exists = script_p.exists()
    except OSError as exc:
        return GpuBackendStatus("check_failed", f"Ошибка проверки {script_p}: {exc}", installer_ok)

    if not exists:
        return GpuBackendStatus(
            "not_installed",
            f"Системный скрипт {script_p} не установлен",
            installer_ok,
        )

    try:
        is_file = script_p.is_file()
        is_exec = os.access(script_p, os.X_OK)
    except OSError as exc:
        return GpuBackendStatus("check_failed", f"Ошибка доступа к {script_p}: {exc}", installer_ok)

    if not is_file or not is_exec:
        return GpuBackendStatus(
            "not_installed",
            f"{script_p} не является исполняемым файлом",
            installer_ok,
        )

    reasons: list[str] = []
    try:
        txt = script_p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return GpuBackendStatus("check_failed", f"Не удалось прочитать {script_p}: {exc}", installer_ok)

    if "gpu-power-policy.conf" not in txt:
        reasons.append("нет поддержки /etc/gpu-power-policy.conf")

    try:
        if not policy_p.is_file():
            reasons.append(f"отсутствует {policy_p}")
    except OSError as exc:
        return GpuBackendStatus("check_failed", f"Ошибка проверки {policy_p}: {exc}", installer_ok)

    try:
        if pm_p.is_file():
            pm_txt = pm_p.read_text(encoding="utf-8", errors="replace")
            if "NVreg_PreserveVideoMemoryAllocations=0" in pm_txt:
                reasons.append("отключено сохранение VRAM при сне (nvidia-pm.conf)")
    except OSError as exc:
        return GpuBackendStatus("check_failed", f"Не удалось прочитать {pm_p}: {exc}", installer_ok)

    src_handles = installer_p.parent / "gpu_handles.py"
    try:
        if src_handles.is_file() and not handles_p.is_file():
            reasons.append(f"не установлен {handles_p}")
    except OSError:
        pass

    if reasons:
        return GpuBackendStatus("needs_setup", "; ".join(reasons), installer_ok)

    return GpuBackendStatus("ready", f"{script_p} установлен и настроен", installer_ok)


def install_gpu_backend(
    patch_script: Path | None = None,
    gpu_script: Path | None = None,
    policy_conf: Path | None = None,
    pm_conf: Path | None = None,
    handles_dst: Path | None = None,
) -> tuple[bool, str]:
    """Запускает установщик/патчер GPU backend с правами root и перепроверяет результат."""
    installer_p = patch_script if patch_script is not None else INSTALL_BACKEND_SCRIPT
    if not installer_p.is_file():
        return False, f"Установщик GPU backend не найден: {installer_p}"

    ok, msg = _pkexec(f"bash {shlex.quote(str(installer_p))}")
    if not ok:
        return False, msg or "Установщик GPU backend завершился с ошибкой"

    st = check_gpu_backend_status(
        gpu_script=gpu_script,
        policy_conf=policy_conf,
        pm_conf=pm_conf,
        handles_dst=handles_dst,
        patch_script=installer_p,
    )
    if st.state != "ready":
        return False, f"Установщик завершился, но backend не готов ({st.state}): {st.detail}"
    return True, msg or "GPU backend установлен и настроен"


def _verify_gpu_action_outcome(action: str | None, mode: str) -> tuple[bool, str]:
    """Проверяет фактическое состояние dGPU после команды переключения."""
    if action not in ("sleep", "wake", "policy"):
        return True, ""

    want_off = (action == "sleep") or (action == "policy" and mode == "force-off")
    want_on = (action == "wake") or (action == "policy" and mode == "force-on")
    if not want_off and not want_on:
        return True, ""

    try:
        snap = gpu_power_fsm.inspect_dgpu_state(use_fuser=False)
    except Exception as exc:
        return False, f"Не удалось подтвердить состояние GPU после переключения: {exc}"

    off_states = {
        gpu_power_fsm.GpuPowerState.PCI_DEVICE_REMOVED,
        gpu_power_fsm.GpuPowerState.DRIVER_DETACHED,
        gpu_power_fsm.GpuPowerState.ACPI_DISABLED,
    }
    on_states = {
        gpu_power_fsm.GpuPowerState.AVAILABLE,
        gpu_power_fsm.GpuPowerState.IN_USE,
        gpu_power_fsm.GpuPowerState.RUNTIME_SUSPENDED,
    }

    if want_off and snap.state not in off_states:
        return False, f"Конфигурация сохранена, но dGPU не выгружена (фактическое состояние: {snap.state.value})"
    if want_on and snap.state not in on_states:
        return False, f"Конфигурация сохранена, но dGPU не активна (фактическое состояние: {snap.state.value})"
    return True, ""


def _write_policy_and_apply(
    mode: str,
    tdp_w: int,
    action: str | None = None,
    verify_state: bool = True,
) -> tuple[bool, str]:
    """Сохраняет /etc/gpu-power-policy.conf и применяет режим/TDP через pkexec с проверкой backend и результата."""
    if mode not in ("auto", "force-off", "force-on"):
        return False, f"Некорректный режим политики dGPU: {mode}"

    needs_backend = action in ("sleep", "wake", "policy")
    if needs_backend:
        bst = check_gpu_backend_status()
        if bst.state == "not_installed":
            return False, f"GPU backend не установлен ({bst.detail}). Сначала нажмите «Установить backend»."
        if bst.state == "check_failed":
            return False, f"Не удалось проверить GPU backend: {bst.detail}"
        if bst.state == "needs_setup":
            return False, f"GPU backend требует настройки ({bst.detail}). Сначала нажмите «Настроить backend»."

    if action == "tdp" and int(tdp_w) <= 0:
        return False, "Некорректный лимит TDP (должен быть > 0 Вт)"

    cmds = [
        "set -euo pipefail",
        "cat > /etc/gpu-power-policy.conf <<'EOF'",
        f"MODE={mode}",
        f"TDP_WATTS={int(tdp_w)}",
        "EOF",
        "chmod 644 /etc/gpu-power-policy.conf",
    ]
    if action == "sleep":
        cmds.append(f"{shlex.quote(str(GPU_SCRIPT))} sleep")
    elif action == "wake":
        cmds.append(f"{shlex.quote(str(GPU_SCRIPT))} wake")
        if tdp_w > 0:
            cmds.append(f"if command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi -i 0 -pl {int(tdp_w)}; fi")
    elif action == "tdp":
        cmds.append("command -v nvidia-smi >/dev/null 2>&1 || { echo 'nvidia-smi не найден' >&2; exit 1; }")
        cmds.append(f"nvidia-smi -i 0 -pl {int(tdp_w)}")
    elif action == "policy":
        if mode == "force-off":
            cmds.append(f"{shlex.quote(str(GPU_SCRIPT))} sleep")
        elif mode == "force-on":
            cmds.append(f"{shlex.quote(str(GPU_SCRIPT))} wake")
            if tdp_w > 0:
                cmds.append(f"if command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi -i 0 -pl {int(tdp_w)}; fi")
        elif mode == "auto":
            cmds.append(f"{shlex.quote(str(GPU_SCRIPT))} auto")
            if tdp_w > 0:
                cmds.append(f"if command -v nvidia-smi >/dev/null 2>&1 && [ -e /dev/nvidia0 ]; then nvidia-smi -i 0 -pl {int(tdp_w)}; fi")

    ok, msg = _pkexec("\n".join(cmds))
    if not ok:
        return False, msg or "Команда управления GPU завершилась с ошибкой"

    if verify_state:
        v_ok, v_msg = _verify_gpu_action_outcome(action, mode)
        if not v_ok:
            return False, v_msg

    return True, msg


def build_gpu_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Видеокарта (dGPU)", icon_name="video-display-symbolic")
    hw = gpu_detect.detect_gpus()

    # Если на ПК только встроенная графика (дискретной карты нет) — не показываем NVIDIA/dGPU меню
    if not hw.get("has_dgpu"):
        igpu_name = hw.get("igpu_name") or "Встроенная графика"
        only_group = Adw.PreferencesGroup(
            title="Видеокарта (только встроенная графика)",
            description="Дискретная видеокарта не найдена — службы dGPU отключены",
        )
        page.add(only_group)

        igpu_row = Adw.ActionRow(
            title=igpu_name,
            subtitle="Активна встроенная графика",
        )
        igpu_row.set_use_markup(False)
        only_group.add(igpu_row)

        diag_row = Adw.ActionRow(
            title="Проверка шины PCI (диагностика)",
            subtitle="Пересканировать шину, если дискретка пропала после сбоя",
        )
        rescan_btn = Gtk.Button(label="Пересканировать PCI", valign=Gtk.Align.CENTER)
        rescan_btn.add_css_class("suggested-action")

        def _on_rescan_pci(_b):
            win.show_toast("Проверяю шину PCI…")
            def _w():
                gpu_detect.forget_cached_dgpu()
                fresh = gpu_detect.detect_gpus(use_cache=False)
                if not fresh.get("has_dgpu"):
                    # Пробуем мягкий rescan PCI на случай, если dGPU была снята с шины
                    _pkexec("echo 1 > /sys/bus/pci/rescan && sleep 0.6", timeout=20.0)
                    fresh = gpu_detect.detect_gpus(use_cache=False)
                def _ui():
                    if fresh.get("has_dgpu"):
                        win.show_toast(f"Найдена dGPU: {fresh.get('dgpu_name')}! Переоткройте вкладку.")
                    else:
                        win.show_toast(f"Дискретная GPU не найдена (только {fresh.get('igpu_name')})")
                    return False
                GLib.idle_add(_ui)
            threading.Thread(target=_w, daemon=True).start()

        rescan_btn.connect("clicked", _on_rescan_pci)
        diag_row.add_suffix(rescan_btn)
        only_group.add(diag_row)
        return page

    dgpu_label = hw.get("dgpu_name") or "Дискретная видеокарта"
    st = _load_gpu_state()
    timer_id = [0]
    updating = [False]

    # 1. Живая телеметрия и состояние
    stat_group = Adw.PreferencesGroup(
        title=f"Состояние дискретной видеокарты ({dgpu_label})",
        description="Потребление, температура, TDP и активные процессы",
    )
    refresh_btn = Gtk.Button(label="Обновить")
    stat_group.set_header_suffix(refresh_btn)
    page.add(stat_group)

    gpu_row = Adw.ActionRow(title="Определение видеокарты…", subtitle="Считывание nvidia-smi…")
    gpu_row.set_use_markup(False)
    stat_group.add(gpu_row)

    holders_row = Adw.ActionRow(
        title="Процессы на dGPU",
        subtitle="Проверка…",
    )
    holders_row.set_use_markup(False)
    free_btn = Gtk.Button(label="Освободить", valign=Gtk.Align.CENTER)
    free_btn.set_tooltip_text("Переводит приложения и фоновые процессы (swaync, mpvpaper, Telegram, Nautilus и др.) на встройку")
    holders_row.add_suffix(free_btn)
    stat_group.add(holders_row)

    # 2. Загрузка / выгрузка и политика питания dGPU
    pwr_group = Adw.PreferencesGroup(title="Управление питанием dGPU (загрузка / выгрузка)")
    page.add(pwr_group)

    patch_script = INSTALL_BACKEND_SCRIPT
    backend_row = Adw.ActionRow(
        title="Системный GPU backend",
        subtitle="Проверка состояния…",
    )
    backend_row.set_use_markup(False)
    backend_btn = Gtk.Button(label="Установить backend", valign=Gtk.Align.CENTER)
    backend_row.add_suffix(backend_btn)
    pwr_group.add(backend_row)

    def _update_backend_row() -> GpuBackendStatus:
        bst = check_gpu_backend_status(patch_script=patch_script)
        backend_btn.remove_css_class("suggested-action")
        if bst.state == "not_installed":
            backend_row.set_title("GPU backend не установлен")
            backend_row.set_subtitle(f"{bst.detail} · требуется для загрузки/выгрузки dGPU и политики питания")
            backend_btn.set_label("Установить backend")
            backend_btn.set_sensitive(bst.installer_available)
            backend_btn.add_css_class("suggested-action")
        elif bst.state == "needs_setup":
            backend_row.set_title("GPU backend требует настройки")
            backend_row.set_subtitle(bst.detail)
            backend_btn.set_label("Настроить backend")
            backend_btn.set_sensitive(bst.installer_available)
            backend_btn.add_css_class("suggested-action")
        elif bst.state == "check_failed":
            backend_row.set_title("Не удалось проверить GPU backend")
            backend_row.set_subtitle(bst.detail)
            backend_btn.set_label("Повторить проверку")
            backend_btn.set_sensitive(True)
        else:
            backend_row.set_title("GPU backend установлен и готов")
            backend_row.set_subtitle(bst.detail)
            backend_btn.set_label("Обновить backend")
            backend_btn.set_sensitive(bst.installer_available)
        return bst

    def _on_backend_btn(_b):
        cur_bst = check_gpu_backend_status(patch_script=patch_script)
        if cur_bst.state == "check_failed":
            new_bst = _update_backend_row()
            win.show_toast(f"Статус GPU backend: {new_bst.state}")
            return
        win.show_toast("Установка / настройка системного GPU backend…")
        backend_btn.set_sensitive(False)

        def _w():
            ok, msg = install_gpu_backend(patch_script=patch_script)

            def _after():
                _update_backend_row()
                if ok:
                    win.show_toast("GPU backend установлен и готов к работе")
                else:
                    win.show_toast(f"Ошибка установки GPU backend: {msg[:90]}")
                return False

            GLib.idle_add(_after)

        threading.Thread(target=_w, daemon=True).start()

    backend_btn.connect("clicked", _on_backend_btn)
    _update_backend_row()

    pol_row = Adw.ComboRow(title="Политика работы dGPU")
    pol_row.set_model(Gtk.StringList.new([lbl for _, lbl in POLICY_MODES]))
    cur_pol = st.get("policy_mode", "auto")
    pol_row.set_selected(next((i for i, (k, _) in enumerate(POLICY_MODES) if k == cur_pol), 0))
    pwr_group.add(pol_row)

    wake_row = Adw.ActionRow(
        title="Загрузить дискретную видеокарту",
        subtitle=f"Возвращает {dgpu_label} на шину PCI и загружает драйвер",
    )
    wake_btn = Gtk.Button(label="Загрузить dGPU", valign=Gtk.Align.CENTER)
    wake_btn.add_css_class("suggested-action")
    wake_row.add_suffix(wake_btn)
    pwr_group.add(wake_row)

    sleep_row = Adw.ActionRow(
        title="Выгрузить дискретную видеокарту (0 Вт)",
        subtitle=f"Снимает {dgpu_label} с шины PCI — тишина и минимальный нагрев даже от сети",
    )
    sleep_btn = Gtk.Button(label="Выгрузить (0 Вт)", valign=Gtk.Align.CENTER)
    sleep_btn.add_css_class("destructive-action")
    sleep_row.add_suffix(sleep_btn)
    pwr_group.add(sleep_row)

    asus_val, has_asusctl = gpu_power_fsm.detect_asus_dgpu_disable()
    if asus_val is not None or has_asusctl:
        asus_row = Adw.ActionRow(
            title="ASUS ACPI dgpu_disable (требует перезагрузки)",
            subtitle=(
                f"Текущее состояние: {'отключена (1)' if asus_val == 1 else 'включена (0)' if asus_val == 0 else 'неизвестно'} · "
                "Отдельный ACPI-режим (НЕ горячее переключение; применяется только после ребута)"
            ),
        )
        asus_row.set_use_markup(False)
        if has_asusctl:
            target_val = "0" if asus_val == 1 else "1"
            asus_btn = Gtk.Button(
                label=("Включить dGPU (ребут)" if target_val == "0" else "Отключить dGPU (ребут)"),
                valign=Gtk.Align.CENTER,
            )

            def _on_asus_dgpu(*_, _tv=target_val):
                win.show_toast(f"Переключаю ASUS ACPI dgpu_disable={_tv} (понадобится перезагрузка)…")
                def _w():
                    ok, msg = _pkexec(f"asusctl armoury set dgpu_disable {_tv}")
                    GLib.idle_add(lambda: (
                        win.show_toast(
                            f"ASUS dgpu_disable={_tv} установлен — перезагрузите ПК для применения"
                            if ok else f"Ошибка asusctl: {msg[:70]}"
                        ),
                        _refresh_telemetry(),
                        False,
                    )[2])
                threading.Thread(target=_w, daemon=True).start()

            asus_btn.connect("clicked", _on_asus_dgpu)
            asus_row.add_suffix(asus_btn)
        pwr_group.add(asus_row)

    # 3. Ограничение TDP (лимит мощности в Ваттах)
    tdp_group = Adw.PreferencesGroup(
        title="Ограничение TDP (лимит мощности dGPU)",
        description="Снижает шум вентиляторов и нагрев",
    )
    page.add(tdp_group)

    tdp_spin = Adw.SpinRow.new_with_range(35, 130, 5)
    tdp_spin.set_title("Лимит мощности TDP (Вт)")
    tdp_spin.set_value(st.get("tdp_watts") or 80)
    apply_tdp_btn = Gtk.Button(label="Применить TDP", valign=Gtk.Align.CENTER)
    apply_tdp_btn.add_css_class("suggested-action")
    tdp_spin.add_suffix(apply_tdp_btn)
    tdp_group.add(tdp_spin)

    presets_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, homogeneous=True)
    presets_box.set_margin_top(6)
    presets_box.set_margin_bottom(6)
    for lbl, w_val in (("Тихий (55 Вт)", 55), ("Баланс (80 Вт)", 80), ("Стандарт (115 Вт)", 115), ("Макс (130 Вт)", 130)):
        b = Gtk.Button(label=lbl)
        b.connect("clicked", lambda _b, w=w_val: (tdp_spin.set_value(w), _apply_tdp(w)))
        presets_box.append(b)
    tdp_group.add(presets_box)

    # 4. Принудительное переключение всех процессов и уведомления при смене питания
    mig_group = Adw.PreferencesGroup(
        title="Перевод всех процессов (встройка ↔ dGPU) и уведомления",
        description="Перенос приложений между видеокартами",
    )
    page.add(mig_group)

    force_row = Adw.ComboRow(title="Принудительный приоритет для всех приложений")
    force_row.set_model(Gtk.StringList.new([lbl for _, lbl in FORCE_ALL_MODES]))
    cur_fa = st.get("force_all", "none")
    force_row.set_selected(next((i for i, (k, _) in enumerate(FORCE_ALL_MODES) if k == cur_fa), 0))
    mig_group.add(force_row)

    mig_igpu_row = Adw.ActionRow(
        title="Перевести все процессы на встройку (iGPU)",
        subtitle=f"Перезапускает приложения с dGPU на встройке, освобождая {dgpu_label} для выгрузки (0 Вт)",
    )
    mig_igpu_btn = Gtk.Button(label="Всё на iGPU", valign=Gtk.Align.CENTER)
    mig_igpu_btn.add_css_class("destructive-action")
    mig_igpu_row.add_suffix(mig_igpu_btn)
    mig_group.add(mig_igpu_row)

    mig_dgpu_row = Adw.ActionRow(
        title=f"Перевести тяжёлые приложения на dGPU ({dgpu_label})",
        subtitle="Перезапускает браузер, Steam, Spotify и др. на dGPU",
    )
    mig_dgpu_btn = Gtk.Button(label="Тяжёлые на dGPU", valign=Gtk.Align.CENTER)
    mig_dgpu_btn.add_css_class("suggested-action")
    mig_dgpu_row.add_suffix(mig_dgpu_btn)
    mig_group.add(mig_dgpu_row)

    nbat_row = Adw.SwitchRow(
        title="Уведомлять при отключении зарядки о процессах на dGPU",
        subtitle="Уведомление с переводом на встройку для 0 Вт",
    )
    nbat_row.set_active(bool(st.get("notify_on_battery", True)))
    mig_group.add(nbat_row)

    nac_row = Adw.SwitchRow(
        title="Предлагать перевод на dGPU при подключении к сети",
        subtitle="Если тяжёлые приложения остались на встройке",
    )
    nac_row.set_active(bool(st.get("notify_on_ac", True)))
    mig_group.add(nac_row)

    # 5. Глобальный и поприложенческий приоритет GPU
    prio_group = Adw.PreferencesGroup(
        title="Приоритет GPU для игр и приложений",
        description="Приоритет dGPU, когда активна; иначе встройка",
    )
    page.add(prio_group)

    auto_preset_row = Adw.ActionRow(
        title="Настроить все игры и тяжёлые приложения в режим «Авто»",
        subtitle="Автовыбор GPU для Steam, игр, браузера и мессенджеров",
    )
    auto_preset_btn = Gtk.Button(label="Настроить всё", valign=Gtk.Align.CENTER)
    auto_preset_btn.add_css_class("suggested-action")
    auto_preset_row.add_suffix(auto_preset_btn)
    prio_group.add(auto_preset_row)

    def_mode_row = Adw.ComboRow(title="Глобальный режим gpu-run")
    def_mode_row.set_model(Gtk.StringList.new([lbl for _, lbl in RUN_MODES]))
    cur_dm = st.get("default_mode", "auto")
    def_mode_row.set_selected(next((i for i, (k, _) in enumerate(RUN_MODES) if k == cur_dm), 0))
    prio_group.add(def_mode_row)

    steam_cmd = f"{GPU_RUN} --mode auto -- %command%"
    steam_row = Adw.ActionRow(
        title="Параметр запуска для Steam / PortProton",
        subtitle=steam_cmd,
    )
    steam_row.set_use_markup(False)
    copy_steam_btn = Gtk.Button(label="Копировать", valign=Gtk.Align.CENTER)
    copy_steam_btn.connect("clicked", lambda *_: (
        Gdk.Display.get_default().get_clipboard().set(steam_cmd),
        win.show_toast("Команда запуска скопирована в буфер"),
    ))
    steam_row.add_suffix(copy_steam_btn)
    prio_group.add(steam_row)

    app_search = Gtk.SearchEntry(placeholder_text="Поиск игры или программы для назначения GPU…")
    prio_group.add(app_search)

    app_rows_widgets: list[Gtk.Widget] = []
    all_apps = _scan_launchable_apps()

    def _render_app_list(*_):
        for w in app_rows_widgets:
            prio_group.remove(w)
        app_rows_widgets.clear()

        q = app_search.get_text().strip().lower()
        overrides = st.get("app_modes") or {}
        filtered = [a for a in all_apps if not q or q in a["name"].lower() or q in a["id"].lower()]
        # Показываем сначала с назначенным правилом, потом игры, ограничивая до 30 строк для скорости
        filtered.sort(key=lambda a: (0 if a["id"] in overrides else 1, 0 if a["is_game"] else 1, a["name"].lower()))
        for app_info in filtered[:30]:
            did = app_info["id"]
            r = Adw.ComboRow(title=app_info["name"], subtitle=did)
            r.set_use_markup(False)
            r.set_model(Gtk.StringList.new([lbl for _, lbl in APP_OVERRIDE_MODES]))
            cur_m = overrides.get(did, "default")
            r.set_selected(next((i for i, (k, _) in enumerate(APP_OVERRIDE_MODES) if k == cur_m), 0))

            def _on_app_mode(row, _pspec, info=app_info):
                m_key = APP_OVERRIDE_MODES[row.get_selected()][0]
                ok, msg = _apply_app_gpu_override(info, m_key)
                if ok:
                    am = st.setdefault("app_modes", {})
                    if m_key == "default":
                        am.pop(info["id"], None)
                    else:
                        am[info["id"]] = m_key
                    _save_gpu_state(st)
                    win.show_toast(f"{info['name']}: {APP_OVERRIDE_MODES[row.get_selected()][1]}")
                else:
                    win.show_toast(f"Ошибка: {msg}")

            r.connect("notify::selected", _on_app_mode)
            prio_group.add(r)
            app_rows_widgets.append(r)

    def _refresh_telemetry(*_):
        def _w():
            t = _read_gpu_telemetry()
            def _ui():
                if t["ready"]:
                    draw_s = f"{t['draw_w']:.1f} Вт" if t["draw_w"] is not None else "?"
                    lim_s = f"{t['limit_w']:.0f} Вт" if t["limit_w"] is not None else f"{t['def_w']} Вт"
                    tmp_s = f"{t['temp']:.0f}°C" if t["temp"] is not None else "?"
                    ut_s = f"{t['util']:.0f}%" if t["util"] is not None else "?"
                    vr_s = f"{t['vram_used']:.0f}/{t['vram_total']:.0f} МБ" if t["vram_used"] is not None else "?"
                    rtd3_info = ""
                    if t.get("nvidia_rtd3_status") or t.get("nvidia_vram_status"):
                        rtd3_info = f" · RTD3: {t.get('nvidia_rtd3_status') or '?'} / VRAM: {t.get('nvidia_vram_status') or '?'}"
                    gpu_row.set_title(i18n.tr(f"{t['name']}  [{t['fsm_state']}]"))
                    gpu_row.set_subtitle(i18n.tr(f"Мощность: {draw_s} / {lim_s} · {tmp_s} · {t['pstate']} · Загрузка: {ut_s} · VRAM: {vr_s}{rtd3_info}"))
                    tdp_spin.set_sensitive(True)
                    apply_tdp_btn.set_sensitive(True)
                else:
                    st_lbl = t.get("fsm_state") or "PCI Device Removed"
                    if st_lbl == "ACPI Disabled":
                        gpu_row.set_title(i18n.tr("Дискретная видеокарта отключена через ASUS ACPI (требует ребута)"))
                        gpu_row.set_subtitle(i18n.tr("Режим dgpu_disable=1 · для включения используйте asusctl и перезагрузитесь"))
                    elif st_lbl == "Driver Detached":
                        gpu_row.set_title(i18n.tr("Драйвер NVIDIA выгружен (карта на шине PCI)"))
                        gpu_row.set_subtitle(i18n.tr("Состояние: Driver Detached"))
                    else:
                        gpu_row.set_title(i18n.tr(f"Дискретная видеокарта выгружена ({st_lbl})"))
                        gpu_row.set_subtitle(i18n.tr("Снята с шины PCI · система работает полностью на встройке"))
                    tdp_spin.set_sensitive(False)
                    apply_tdp_btn.set_sensitive(False)
                if t["holders"]:
                    suffix = " · проверка неполная (скрытые root-процессы)" if not t["holders_complete"] else ""
                    holders_row.set_subtitle(", ".join(t["holders"]) + suffix)
                elif not t["holders_complete"]:
                    reason = "; ".join(t["holders_errors"]) if t["holders_errors"] else f"недоступно {t['holders_unreadable']} системных процессов"
                    holders_row.set_subtitle(f"Проверка неполная ({reason}) — возможны скрытые процессы на dGPU")
                else:
                    holders_row.set_subtitle("Никто не держит dGPU (готова к сну / выгрузке)")
                return False
            GLib.idle_add(_ui)
        threading.Thread(target=_w, daemon=True).start()
        return True

    def _free_holders_then(callback=None):
        """Останавливает mpvpaper, переводит swaync и GUI-приложения на встройку, чтобы отпустить dGPU."""
        def _w():
            sp.run_cmd(["pkill", "-x", "mpvpaper"], timeout=2.0)
            swaync_ctl = CFG / "niri" / "swaync-ctl.sh"
            if swaync_ctl.is_file():
                sp.run_cmd(["bash", str(swaync_ctl), "restart"], timeout=5.0)
            elif shutil.which("systemctl"):
                sp.run_cmd(["systemctl", "--user", "restart", "swaync.service"], timeout=4.0)
            wp_ctl = CFG / "theme-hub" / "wallpaper-ctl.sh"
            if wp_ctl.is_file():
                sp.run_cmd([str(wp_ctl), "power-sync"], timeout=4.0)
            mig_msg = ""
            if SWITCH_DAEMON.is_file():
                rc, out, _ = sp.run_cmd(["python3", str(SWITCH_DAEMON), "migrate-igpu"], timeout=25.0)
                if rc == 0 and out.strip():
                    last_line = out.strip().splitlines()[-1]
                    try:
                        parsed = json.loads(last_line)
                        if isinstance(parsed, dict):
                            m = parsed.get("migrated") or []
                            if m:
                                mig_msg = f"Переведено на встройку: {', '.join(str(x) for x in m)}"
                            elif parsed.get("message"):
                                mig_msg = str(parsed["message"])
                        else:
                            mig_msg = last_line
                    except Exception:
                        mig_msg = last_line
            toast = mig_msg or "Процессы переведены на встройку (iGPU)"
            GLib.idle_add(lambda: (
                win.show_toast(toast),
                _refresh_telemetry(),
                callback() if callback else None,
                False,
            )[3])
        threading.Thread(target=_w, daemon=True).start()

    def _apply_tdp(w_val: int):
        st["tdp_watts"] = int(w_val)
        _save_gpu_state(st)
        def _w():
            ok, msg = _write_policy_and_apply(st.get("policy_mode", "auto"), int(w_val), action="tdp")
            GLib.idle_add(lambda: (
                win.show_toast(f"Лимит TDP установлен: {int(w_val)} Вт" if ok else f"Ошибка TDP: {msg[:70]}"),
                _refresh_telemetry(),
                False,
            )[2])
        threading.Thread(target=_w, daemon=True).start()

    def _do_gpu_action(action: str, new_policy: str | None = None):
        prev_policy = st.get("policy_mode", "auto")
        target_policy = new_policy if new_policy is not None else prev_policy

        def _run_pk():
            win.show_toast("Применяю режим dGPU…")
            def _w():
                ok, msg = _write_policy_and_apply(target_policy, int(st.get("tdp_watts", 0)), action=action)
                def _after():
                    if ok:
                        if new_policy is not None:
                            st["policy_mode"] = new_policy
                            _save_gpu_state(st)
                            updating[0] = True
                            pol_row.set_selected(next((i for i, (k, _) in enumerate(POLICY_MODES) if k == new_policy), 0))
                            updating[0] = False
                        win.show_toast("dGPU выгружена (0 Вт)" if action == "sleep" else ("dGPU загружена" if action == "wake" else "Политика dGPU обновлена"))
                    else:
                        updating[0] = True
                        pol_row.set_selected(next((i for i, (k, _) in enumerate(POLICY_MODES) if k == prev_policy), 0))
                        updating[0] = False
                        win.show_toast(f"Ошибка переключения dGPU: {(msg or 'проверьте GPU backend и процессы')[:95]}")
                    _update_backend_row()
                    _refresh_telemetry()
                    return False
                GLib.idle_add(_after)
            threading.Thread(target=_w, daemon=True).start()

        if action == "sleep" or target_policy == "force-off":
            _free_holders_then(_run_pk)
        else:
            _run_pk()

    def _on_policy_changed(row, _pspec):
        if updating[0]:
            return
        mode = POLICY_MODES[row.get_selected()][0]
        _do_gpu_action("policy", new_policy=mode)

    def _on_def_mode_changed(row, _pspec):
        st["default_mode"] = RUN_MODES[row.get_selected()][0]
        _save_gpu_state(st)
        win.show_toast(f"Приоритет gpu-run: {RUN_MODES[row.get_selected()][1]}")

    def _on_force_all_changed(row, _pspec):
        fa = FORCE_ALL_MODES[row.get_selected()][0]
        st["force_all"] = fa
        _save_gpu_state(st)
        win.show_toast(f"Принудительный режим: {FORCE_ALL_MODES[row.get_selected()][1]}")

    def _run_migrate(target: str):
        win.show_toast("Перевожу процессы на встройку…" if target == "igpu" else "Перевожу тяжёлые приложения на dGPU…")
        def _w():
            rc, out, err = sp.run_cmd(["python3", str(SWITCH_DAEMON), f"migrate-{target}"], timeout=45.0)
            def _after():
                if rc == 0:
                    try:
                        res = json.loads(out).get("migrated", [])
                    except Exception:
                        res = []
                    if res:
                        win.show_toast(f"Перезапущены ({target.upper()}): {', '.join(res[:5])}")
                    else:
                        win.show_toast("Нечего переносить — процессы уже на нужной GPU")
                else:
                    win.show_toast(f"Ошибка миграции: {(err or out)[:70]}")
                _refresh_telemetry()
                return False
            GLib.idle_add(_after)
        threading.Thread(target=_w, daemon=True).start()

    def _on_auto_preset(_b):
        applied = apply_recommended_auto_modes(st)
        _render_app_list()
        if applied:
            win.show_toast(f"Режим «Авто» включён для {len(applied)} игр и программ")
        else:
            win.show_toast("Подходящие игры и программы не найдены")

    refresh_btn.connect("clicked", _refresh_telemetry)
    free_btn.connect("clicked", lambda *_: _free_holders_then())
    pol_row.connect("notify::selected", _on_policy_changed)
    wake_btn.connect("clicked", lambda *_: _do_gpu_action("wake", new_policy="force-on"))
    sleep_btn.connect("clicked", lambda *_: _do_gpu_action("sleep", new_policy="force-off"))
    apply_tdp_btn.connect("clicked", lambda *_: _apply_tdp(int(round(tdp_spin.get_value()))))
    force_row.connect("notify::selected", _on_force_all_changed)
    mig_igpu_btn.connect("clicked", lambda *_: _run_migrate("igpu"))
    mig_dgpu_btn.connect("clicked", lambda *_: _run_migrate("dgpu"))
    nbat_row.connect("notify::active", lambda r, _: (st.__setitem__("notify_on_battery", bool(r.get_active())), _save_gpu_state(st)))
    nac_row.connect("notify::active", lambda r, _: (st.__setitem__("notify_on_ac", bool(r.get_active())), _save_gpu_state(st)))
    auto_preset_btn.connect("clicked", _on_auto_preset)
    def_mode_row.connect("notify::selected", _on_def_mode_changed)
    app_search.connect("search-changed", _render_app_list)

    def _on_map(*_):
        _refresh_telemetry()
        if timer_id[0] == 0:
            timer_id[0] = GLib.timeout_add(2500, _refresh_telemetry)

    def _on_unmap(*_):
        if timer_id[0]:
            GLib.source_remove(timer_id[0])
            timer_id[0] = 0

    page.connect("map", _on_map)
    page.connect("unmap", _on_unmap)
    _render_app_list()
    _refresh_telemetry()
    return page
