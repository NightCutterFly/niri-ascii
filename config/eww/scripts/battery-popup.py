#!/usr/bin/env python3
"""
Бэкенд для Eww-попапа «Батарея и питание» (battery-popup).

Команды:
  battery-popup.py sync
  battery-popup.py dump
  battery-popup.py profile <power-saver|balanced|performance>
  battery-popup.py limit <60|80|100>
  battery-popup.py oneshot
"""
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

EWW = shlex.split(os.environ.get("EWW_BIN", "eww"))
STATS = os.path.expanduser("~/.config/eww/scripts/power-stats.py")

STATUS_RU = {
    "Charging": "Заряд идёт",
    "Discharging": "Разряд",
    "Not charging": "Заряд не идёт",
    "Full": "Полный заряд",
}

STATUS_EN = {
    "Charging": "Charging",
    "Discharging": "Discharging",
    "Not charging": "Not charging",
    "Full": "Full",
}


def get_ui_lang():
    return "en" if read_text(os.path.expanduser("~/.cache/eww/lang"), "ru") == "en" else "ru"


def fmt_est_lang(txt, is_en):
    if not is_en or not txt:
        return txt
    s = re.sub(r"(\d+)\s*ч\b", r"\1h", txt)
    s = re.sub(r"(\d+)\s*м\b", r"\1m", s)
    s = s.replace(" Вт", " W").replace("нет данных", "n/a")
    return s


def run(args, timeout=4):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)


def read_text(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def find_battery():
    for b in sorted(glob.glob("/sys/class/power_supply/BAT*")):
        if os.path.isfile(b + "/capacity") and os.path.isfile(b + "/status"):
            return b
    return None


def find_dgpu():
    for d in sorted(glob.glob("/sys/bus/pci/devices/*")):
        if read_text(d + "/vendor") != "0x10de":
            continue
        if not read_text(d + "/class").startswith("0x03"):
            continue
        return d
    return None


def get_health(bat):
    for f_full, f_des in (("energy_full", "energy_full_design"), ("charge_full", "charge_full_design")):
        full = read_text(f"{bat}/{f_full}")
        des = read_text(f"{bat}/{f_des}")
        if full.isdigit() and des.isdigit() and int(des) > 0:
            return f"{round(int(full) * 100 / int(des))}%"
    return "нет данных"


def get_limit(bat):
    val = read_text(f"{bat}/charge_control_end_threshold")
    if val.isdigit():
        return val
    if shutil.which("asusctl"):
        _, out, _ = run(["asusctl", "battery", "info"], timeout=3)
        m = re.search(r"(?:limit|threshold)[^0-9]{0,24}(\d{1,3})", out, re.I)
        if m:
            return m.group(1)
    return ""


def _detect_hw_gpu():
    try:
        sys.path.insert(0, os.path.expanduser("~/.config/theme-hub"))
        import gpu_detect
        return gpu_detect.detect_gpus()
    except Exception:
        return None


def read_igpu_watts(igpu_bdf):
    """Возвращает текущее потребление iGPU/APU в целых ваттах (строка) или ''."""
    candidates = []
    if igpu_bdf:
        candidates.extend(sorted(glob.glob(f"/sys/bus/pci/devices/{igpu_bdf}/hwmon/hwmon*")))
    for h in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        if read_text(f"{h}/name") in ("amdgpu", "i915", "xe"):
            if h not in candidates:
                candidates.append(h)
    for h in candidates:
        for fname in ("power1_average", "power1_input"):
            raw = read_text(f"{h}/{fname}")
            if raw.isdigit():
                val = int(raw)
                if val >= 0:
                    return str(round(val / 1e6))
    return ""


def get_gpu_and_power(bat, status_raw, is_en=False):
    hw = _detect_hw_gpu()
    has_dgpu = bool(hw.get("has_dgpu")) if isinstance(hw, dict) else bool(find_dgpu())
    dgpu_short = (hw.get("dgpu_short") or hw.get("dgpu_name") or "dGPU") if isinstance(hw, dict) else "dGPU"
    igpu_short = (hw.get("igpu_short") or hw.get("igpu_name") or "iGPU") if isinstance(hw, dict) else "iGPU"
    igpu_bdf = (hw.get("igpu_bdf") or "") if isinstance(hw, dict) else ""
    dgpu = find_dgpu()
    gpu_status = ""
    gpu_pw = ""
    gpu_lim = ""
    igpu_pw = ""
    w = "W" if is_en else "Вт"

    if not has_dgpu:
        igpu_pw = read_igpu_watts(igpu_bdf)
        gpu_label = igpu_short
        gpu_text = f"iGPU {igpu_pw} {w}" if igpu_pw else "iGPU"
    elif not dgpu:
        igpu_pw = read_igpu_watts(igpu_bdf)
        gpu_label = igpu_short
        gpu_text = f"iGPU {igpu_pw} {w} · dGPU 0 {w}" if igpu_pw else f"iGPU · dGPU 0 {w}"
    else:
        rt = read_text(dgpu + "/power/runtime_status")
        if rt == "active":
            gpu_status = "active"
            gpu_label = dgpu_short
            _, line, _ = run([
                "nvidia-smi", "--query-gpu=power.draw,power.limit",
                "--format=csv,noheader,nounits",
            ], timeout=3)
            first = line.splitlines()[0] if line else ""
            parts = [p.strip() for p in first.split(",")] if first else []
            if len(parts) >= 1 and re.match(r"^\d+(\.\d+)?$", parts[0]):
                gpu_pw = str(round(float(parts[0])))
            if len(parts) >= 2 and re.match(r"^\d+(\.\d+)?$", parts[1]) and float(parts[1]) > 0:
                gpu_lim = str(round(float(parts[1])))
            if not gpu_lim:
                _, qout, _ = run(["nvidia-smi", "-q", "-d", "POWER"], timeout=3)
                m = re.search(r"Current Power Limit\s*:\s*(\d+(?:\.\d+)?)", qout)
                if m:
                    gpu_lim = str(round(float(m.group(1))))
            if gpu_pw:
                lim_word = "limit" if is_en else "лимит"
                gpu_text = f"{gpu_pw} {w} · {lim_word} {gpu_lim or '?'} {w}"
            else:
                gpu_text = "active" if is_en else "активна"
        else:
            igpu_pw = read_igpu_watts(igpu_bdf)
            gpu_label = igpu_short
            slp = "sleeping" if is_en else "спит"
            gpu_text = f"iGPU {igpu_pw} {w} · dGPU {slp}" if igpu_pw else f"iGPU · dGPU {slp}"

    if status_raw == "Discharging":
        pnow = read_text(f"{bat}/power_now")
        if pnow.isdigit():
            bat_word = "battery" if is_en else "батарея"
            power_text = f"{int(pnow) / 1e6:.1f} {w} ({bat_word})"
        else:
            power_text = "n/a" if is_en else "нет данных"
    else:
        ac_word = "AC" if is_en else "от сети"
        if gpu_status == "active" and gpu_pw:
            power_text = f"{ac_word} · dGPU {gpu_pw} {w}"
        elif igpu_pw:
            power_text = f"{ac_word} · iGPU {igpu_pw} {w}"
        else:
            power_text = f"{ac_word} · iGPU"

    return power_text, gpu_label, gpu_text


def get_profiles():
    est = {"power-saver": "", "balanced": "", "performance": ""}
    active_prof = "balanced"
    if os.access(STATS, os.X_OK):
        _, out, _ = run([STATS, "menu"], timeout=4)
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 5 and parts[0] == "P":
                pid, is_act, estimate_txt = parts[1], parts[2] == "1", parts[4]
                if is_act:
                    active_prof = pid
                if pid in est:
                    est[pid] = estimate_txt
    return active_prof, est


def build_state():
    bat = find_battery()
    if not bat:
        return {
            "charge": "Батарея не найдена",
            "bar": "[░░░░░░░░░░]",
            "health": "—",
            "limit": "",
            "limit_label": "—",
            "power": "—",
            "gpu_label": "GPU",
            "gpu": "—",
            "profile": "balanced",
            "has_asusctl": bool(shutil.which("asusctl")),
            "est_eco": "",
            "est_bal": "",
            "est_perf": "",
        }

    cap = read_text(f"{bat}/capacity", "?")
    cap_int = int(cap) if cap.isdigit() else 0
    filled = max(0, min(10, (cap_int + 5) // 10))
    bat_bar = "[" + ("█" * filled) + ("░" * (10 - filled)) + "]"
    is_en = get_ui_lang() == "en"
    st_raw = read_text(f"{bat}/status", "Unknown")
    st_lbl = (STATUS_EN if is_en else STATUS_RU).get(st_raw, st_raw)
    health = get_health(bat)
    limit = get_limit(bat)
    power_text, gpu_label, gpu_text = get_gpu_and_power(bat, st_raw, is_en=is_en)
    active_prof, est = get_profiles()

    return {
        "charge": f"{cap}% · {st_lbl}",
        "bar": bat_bar,
        "health": health,
        "limit": limit,
        "limit_label": f"{limit}%" if limit else ("n/a" if is_en else "не определён"),
        "power": power_text,
        "gpu_label": gpu_label,
        "gpu": gpu_text,
        "profile": active_prof,
        "has_asusctl": bool(shutil.which("asusctl")),
        "est_eco": fmt_est_lang(est["power-saver"], is_en),
        "est_bal": fmt_est_lang(est["balanced"], is_en),
        "est_perf": fmt_est_lang(est["performance"], is_en),
    }


def notify(msg):
    if shutil.which("notify-send"):
        run(["notify-send", "Eww — Батарея", msg], timeout=2)


def push_eww(st):
    payload = json.dumps(st, ensure_ascii=False, separators=(",", ":"))
    run(EWW + [
        "update",
        f"bat_pop={payload}",
        f"power_profile={st['profile']}",
    ], timeout=4)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "sync"

    if cmd == "dump":
        print(json.dumps(build_state(), ensure_ascii=False, indent=2))
        return

    if cmd == "json":
        print(json.dumps(build_state(), ensure_ascii=False, separators=(",", ":")))
        return

    if cmd == "sync":
        push_eww(build_state())
        return

    if cmd == "profile" and len(sys.argv) >= 3:
        prof = sys.argv[2]
        if prof not in ("power-saver", "balanced", "performance"):
            sys.exit(1)
        # Мгновенный отклик в UI
        run(EWW + ["update", f"power_profile={prof}"], timeout=2)
        rc, out, err = run(["powerprofilesctl", "set", prof], timeout=4)
        if rc != 0:
            notify(f"Не удалось включить режим {prof}: {err or out}")
        push_eww(build_state())
        return

    if cmd == "limit" and len(sys.argv) >= 3:
        lim = sys.argv[2]
        if not lim.isdigit() or not (20 <= int(lim) <= 100):
            sys.exit(1)
        ok = False
        if shutil.which("asusctl"):
            rc, out, err = run(["asusctl", "battery", "limit", lim], timeout=4)
            ok = (rc == 0)
            if not ok:
                notify(f"Ошибка asusctl: {err or out}")
        else:
            bat = find_battery()
            path = f"{bat}/charge_control_end_threshold" if bat else ""
            if path and os.access(path, os.W_OK):
                try:
                    with open(path, "w") as f:
                        f.write(lim + "\n")
                    ok = True
                except OSError as exc:
                    notify(f"Не удалось записать лимит: {exc}")
        if ok:
            notify(f"Лимит зарядки установлен: {lim}%")
        push_eww(build_state())
        return

    if cmd == "oneshot":
        if shutil.which("asusctl"):
            rc, out, err = run(["asusctl", "battery", "oneshot"], timeout=4)
            if rc == 0:
                notify("Разовая зарядка до 100% включена")
            else:
                notify(f"Ошибка asusctl oneshot: {err or out}")
        push_eww(build_state())
        return

    sys.exit(1)


if __name__ == "__main__":
    main()
