#!/usr/bin/env python3
"""
Сбор данных о расходе энергии и оценка времени работы по режимам питания.

Команды:
  sample      записать замер (если ноутбук на батарее) и напечатать активный режим
  profile     напечатать активный режим (power-saver | balanced | performance)
  info        одна строка для меню: текущий расход, состояние dGPU
  estimates   TSV для меню: <режим> <TAB> <активен 0/1> <TAB> <название> <TAB> <оценка>
  bar         короткая оценка времени работы для панели: "4 ч 20 м" или "—"

Что собирается (и больше ничего):
  - power_now (или current_now * voltage_now) батареи, только при разрядке
  - активный режим power-profiles-daemon
  - состояние дискретной NVIDIA-карты (active / suspended)
  - energy_now (остаток энергии, Вт·ч) — только для пересчёта в часы

Хранится в ~/.cache/eww/power-stats.json: по паре «режим|dGPU» — скользящее
среднее потребления (Вт) и число замеров. Сеть не используется.

Важно: таймер «успокоения» (SETTLE_SECONDS) хранится ДЛЯ КАЖДОЙ пары
«режим|dGPU» отдельно. Раньше он был общим, и когда состояние dGPU
мигало, счётчик замеров постоянно сбрасывался — оценка так и оставалась
примерной («?») часами.
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.environ.get("PS_SYSROOT", "")  # для тестов; в обычной работе пусто
STATE = os.environ.get(
    "PS_STATE", os.path.expanduser("~/.cache/eww/power-stats.json")
)

PROFILES = ["power-saver", "balanced", "performance"]
LABELS = {
    "power-saver": "Экономия",
    "balanced": "Баланс",
    "performance": "Производительность",
}

# Запасные значения (Вт) для типичной нагрузки на ROG Strix G15 (5900HX + 3070).
# Нужны только пока нет своих замеров; потом их заменяют реальные данные.
SEED = {
    "off": {"power-saver": 9.0, "balanced": 12.0, "performance": 16.0},
    "on": {"power-saver": 20.0, "balanced": 24.0, "performance": 30.0},
}

MIN_SAMPLES = 2         # столько замеров нужно, чтобы доверять данным
MIN_W, MAX_W = 1.0, 150.0
SETTLE_SECONDS = 5      # короткая пауза после смены режима/dGPU
MIN_ALPHA = 0.20        # историческая память профиля ≈ 5 замеров (50 сек)
LIVE_ALPHA = 0.35       # живая оценка текущего расхода (реагирует за 10–20 сек)
STEP_ALPHA = 0.70       # резкий скачок расхода (выгрузка dGPU / закрытие игры)
STEP_RATIO = 0.30       # порог резкого изменения (≥30%)
LIVE_STALE_SEC = 45     # после паузы >45с (сон/зарядка) начинаем с текущего замера


def p(path):
    return ROOT + path


def read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def num(path):
    v = read(path)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def battery():
    """Возвращает dict: status, energy_wh, power_w (или None)."""
    for bat in sorted(glob.glob(p("/sys/class/power_supply/*"))):
        if read(bat + "/type") != "Battery":
            continue
        status = read(bat + "/status")
        if status is None:
            continue
        volt = num(bat + "/voltage_now")  # µV
        energy = num(bat + "/energy_now")  # µWh
        if energy is not None:
            energy_wh = energy / 1e6
        else:
            charge = num(bat + "/charge_now")  # µAh
            energy_wh = charge * volt / 1e12 if charge and volt else None
        power = num(bat + "/power_now")  # µW
        if power is not None:
            power_w = abs(power) / 1e6
        else:
            cur = num(bat + "/current_now")  # µA
            power_w = abs(cur) * volt / 1e12 if cur is not None and volt else None
        return {"status": status, "energy_wh": energy_wh, "power_w": power_w}
    return None


def dgpu_state():
    """'on' если дискретная NVIDIA не в режиме сна, иначе 'off'."""
    for dev in glob.glob(p("/sys/bus/pci/devices/*")):
        if read(dev + "/vendor") != "0x10de":
            continue
        if not (read(dev + "/class", "") or "").startswith("0x03"):
            continue
        return "on" if read(dev + "/power/runtime_status") == "active" else "off"
    return "off"


def active_profile():
    env = os.environ.get("PS_PROFILE")
    if env:
        return env
    # powerprofilesctl — это Python-скрипт с PyGObject, он стартует
    # ~100 мс. Тот же запрос напрямую через D-Bus занимает ~4 мс.
    out = _query_profile_dbus()
    if out in PROFILES:
        return out
    # power-profiles-daemon может быть замаскирован (так делает auto-cpufreq,
    # который сам управляет CPU по зарядке/батарее). Тогда честный источник —
    # governor масштабирования частоты, который выставляет auto-cpufreq.
    gov = read(p("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"), "")
    by_gov = {"powersave": "power-saver", "performance": "performance"}
    if gov in by_gov:
        return by_gov[gov]
    # иначе пробуем платформенный профиль (сantiago ASUS: quiet/balanced/performance)
    plat = read(p("/sys/firmware/acpi/platform_profile"), "")
    return {
        "low-power": "power-saver", "quiet": "power-saver",
        "balanced": "balanced", "performance": "performance",
    }.get(plat, "balanced")


def _query_profile_dbus():
    """Активный профиль питания напрямую через D-Bus (без powerprofilesctl)."""
    try:
        out = subprocess.run(
            ["gdbus", "call", "--system",
             "--dest", "org.freedesktop.UPower.PowerProfiles",
             "--object-path", "/org/freedesktop/UPower/PowerProfiles",
             "--method", "org.freedesktop.DBus.Properties.Get",
             "org.freedesktop.UPower.PowerProfiles", "ActiveProfile"],
            capture_output=True, text=True, timeout=3,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    # формат ответа: (<'performance'>,)
    m = re.search(r"'([^']+)'", out)
    return m.group(1) if m else ""


def load():
    try:
        with open(STATE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data):
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, STATE)
    except OSError:
        pass


def _record_sample(data, prof, gpu, bat, now):
    """Обновляет быструю живую оценку (_live) и историю пары «режим|dGPU»."""
    key = f"{prof}|{gpu}"
    entry = data.get(key)
    if not isinstance(entry, dict):
        entry = {"ema": 0.0, "n": 0, "ts": 0}
        data[key] = entry
    since = float(entry.get("since", now))
    entry["since"] = since
    settled = now - since >= SETTLE_SECONDS

    if (
        bat and bat["status"] == "Discharging"
        and bat["power_w"] is not None
        and MIN_W <= bat["power_w"] <= MAX_W
    ):
        pw = float(bat["power_w"])

        # 1. Быстрая живая оценка для текущего режима (мгновенно реагирует на выгрузку dGPU)
        live = data.get("_live")
        if (
            not isinstance(live, dict)
            or live.get("key") != key
            or (now - float(live.get("ts", 0))) > LIVE_STALE_SEC
            or not live.get("w")
        ):
            live_w = pw
        else:
            prev_w = float(live["w"])
            ratio = abs(pw - prev_w) / max(prev_w, 1.0)
            a_live = STEP_ALPHA if ratio >= STEP_RATIO else LIVE_ALPHA
            live_w = prev_w + (pw - prev_w) * a_live
        data["_live"] = {"key": key, "w": round(live_w, 3), "ts": int(now)}

        # 2. Историческое среднее для конкретной пары «режим|dGPU»
        if settled:
            n = int(entry.get("n", 0))
            ema = float(entry.get("ema") or pw)
            ratio_h = abs(pw - ema) / max(ema, 1.0) if n > 0 else 0.0
            alpha = STEP_ALPHA if ratio_h >= STEP_RATIO else max(1.0 / (n + 1), MIN_ALPHA)
            entry["ema"] = round(ema + (pw - ema) * alpha, 3)
            entry["n"] = n + 1
            entry["ts"] = int(now)
    else:
        data.pop("_live", None)
    data.pop("_last", None)  # служебное поле старой версии


def _live_watts(data, prof, gpu, bat, now=None):
    """Возвращает свежую живую мощность (Вт) для активного режима, если она актуальна."""
    if not bat or bat["status"] != "Discharging":
        return None
    now = time.time() if now is None else now
    key = f"{prof}|{gpu}"
    live = data.get("_live")
    if (
        isinstance(live, dict)
        and live.get("key") == key
        and (now - float(live.get("ts", 0))) <= LIVE_STALE_SEC
        and live.get("w")
    ):
        return float(live["w"])
    pw = bat.get("power_w")
    if pw is not None and MIN_W <= pw <= MAX_W:
        return float(pw)
    return None


def cmd_sample():
    prof = active_profile()
    gpu = dgpu_state()
    bat = battery()
    data = load()
    _record_sample(data, prof, gpu, bat, time.time())
    try:
        save(data)
    except OSError:
        pass
    print(prof)


def fmt_hours(h):
    if h is None or h <= 0:
        return "—"
    if h > 99:
        return ">99 ч"
    total = int(round(h * 60))
    hh, mm = divmod(total, 60)
    return f"{hh} ч {mm:02d} м" if hh else f"{mm} м"


def _measured(data, prof, gpu):
    """Замеры конкретной пары «режим|dGPU»."""
    e = data.get(f"{prof}|{gpu}")
    if isinstance(e, dict) and int(e.get("n", 0)) >= MIN_SAMPLES:
        val = float(e.get("ema", 0.0))
        if val > 0.1:
            return val
    return None


def estimate(data, prof, gpu, energy_wh):
    """Возвращает (ватты, источник, метка).

    source: measured — свои замеры; scaled — пересчёт по замерам другого
    режима/состояния dGPU; seed — запасные значения (реальных данных нет).
    """
    own = _measured(data, prof, gpu)
    if own is not None:
        return own, "measured", ""

    # Замеры есть, но для другого режима при том же состоянии dGPU.
    for other in PROFILES:
        if other == prof:
            continue
        val = _measured(data, other, gpu)
        if val is not None:
            return val * SEED[gpu][prof] / SEED[gpu][other], "scaled", "≈"

    # Замеры есть для другого состояния dGPU (включая тот же профиль).
    other_gpu = "off" if gpu == "on" else "on"
    for other in [prof] + [p for p in PROFILES if p != prof]:
        val = _measured(data, other, other_gpu)
        if val is not None:
            factor = SEED[gpu][prof] / SEED[other_gpu][other]
            return val * factor, "scaled", "≈"

    return SEED[gpu][prof], "seed", "?"


def cmd_estimates():
    """TSV: <режим> <TAB> <активен 0/1> <TAB> <название> <TAB> <оценка>."""
    data = load()
    gpu = dgpu_state()
    active = active_profile()
    bat = battery()
    energy = bat["energy_wh"] if bat else None
    for prof in PROFILES:
        lw = _live_watts(data, prof, gpu, bat) if prof == active else None
        if lw is not None:
            watts, mark = lw, ""
        else:
            watts, _src, mark = estimate(data, prof, gpu, energy)
        hours = energy / watts if energy else None
        text = f"~{fmt_hours(hours)} · {watts:.0f} Вт{mark}"
        print(f"{prof}\t{int(prof == active)}\t{LABELS[prof]}\t{text}")


def cmd_bar():
    """Оценка времени работы для панели. Пусто, если данных нет."""
    data = load()
    gpu = dgpu_state()
    prof = active_profile()
    bat = battery()
    if not bat or bat["status"] != "Discharging":
        print("—")
        return
    energy = bat["energy_wh"]
    if not energy:
        print("—")
        return
    lw = _live_watts(data, prof, gpu, bat)
    if lw is not None and lw > 0.1:
        print(fmt_hours(energy / lw))
        return
    watts, src, mark = estimate(data, prof, gpu, energy)
    hours = energy / max(watts, 0.5)
    print(fmt_hours(hours) + ("" if src == "measured" else mark))


def _gpu_label_short(gpu):
    try:
        sys.path.insert(0, os.path.expanduser("~/.config/theme-hub"))
        import gpu_detect
        hw = gpu_detect.detect_gpus()
        if not hw.get("has_dgpu"):
            return "встройка"
    except Exception:
        pass
    return "dGPU активна" if gpu == "on" else "dGPU спит"


def cmd_menu():
    """Всё для меню батареи одним запуском: строка info + оценки."""
    data = load()
    gpu = dgpu_state()
    active = active_profile()
    bat = battery()
    energy = bat["energy_wh"] if bat else None
    gpu_txt = _gpu_label_short(gpu)
    if bat and bat["power_w"] is not None and bat["status"] == "Discharging":
        info = f"Сейчас: {bat['power_w']:.1f} Вт · {gpu_txt}"
    else:
        info = f"Не на батарее · {gpu_txt}"
    print("INFO\t" + info)
    for prof in PROFILES:
        lw = _live_watts(data, prof, gpu, bat) if prof == active else None
        if lw is not None:
            watts, mark = lw, ""
        else:
            watts, _src, mark = estimate(data, prof, gpu, energy)
        hours = energy / watts if energy else None
        text = f"~{fmt_hours(hours)} · {watts:.0f} Вт{mark}"
        print(f"P\t{prof}\t{int(prof == active)}\t{LABELS[prof]}\t{text}")


def cmd_info():
    bat = battery()
    gpu = dgpu_state()
    gpu_txt = _gpu_label_short(gpu)
    if bat and bat["power_w"] is not None and bat["status"] == "Discharging":
        print(f"Сейчас: {bat['power_w']:.1f} Вт · {gpu_txt}")
    else:
        print(f"Не на батарее · {gpu_txt}")


def cmd_bar_sync():
    """За один запуск: записывает сэмпл, обновляет battery_estimate в eww и печатает профиль."""
    prof = active_profile()
    gpu = dgpu_state()
    bat = battery()
    data = load()
    now = time.time()
    _record_sample(data, prof, gpu, bat, now)
    try:
        save(data)
    except OSError:
        pass

    est = "—"
    if bat and bat["status"] == "Discharging" and bat["energy_wh"]:
        lw = _live_watts(data, prof, gpu, bat, now)
        if lw is not None:
            est = fmt_hours(bat["energy_wh"] / lw)
        else:
            watts, src, mark = estimate(data, prof, gpu, bat["energy_wh"])
            est = fmt_hours(bat["energy_wh"] / watts) + ("" if src == "measured" else mark)

    try:
        subprocess.run(["eww", "update", f"battery_estimate={est}"],
                       capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        pass
    print(prof)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "sample":
        cmd_sample()
    elif cmd == "bar-sync":
        cmd_bar_sync()
    elif cmd == "profile":
        print(active_profile())
    elif cmd == "info":
        cmd_info()
    elif cmd == "estimates":
        cmd_estimates()
    elif cmd == "bar":
        cmd_bar()
    elif cmd == "menu":
        cmd_menu()
    else:
        print("Usage: power-stats.py {sample|bar-sync|profile|info|estimates|bar|menu}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
