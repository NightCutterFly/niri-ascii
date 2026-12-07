#!/usr/bin/env python3
"""
Авто-определение видеокарт (iGPU и dGPU) по реальному железу (PCI / lspci).
Никаких зашитых моделей («RTX 3070» и т.п.): имя берётся прямо с ПК пользователя.

Кэш (~/.cache/theme-hub/gpu-hw.json) привязан к /etc/machine-id, чтобы:
  1) при временной выгрузке dGPU с шины PCI (0 Вт) на ноутбуке с гибридной графикой
     система помнила, что dGPU есть и как она называется;
  2) при переносе конфигов на ПК только со встройкой чужой кэш никогда не подтягивался,
     и система точно знала, что дискретной видеокарты нет.
"""

from __future__ import annotations

import glob
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

HOME = Path.home()
HW_CACHE_PATH = HOME / ".cache" / "theme-hub" / "gpu-hw.json"

VENDOR_MAP = {
    "0x10de": "nvidia",
    "0x1002": "amd",
    "0x8086": "intel",
}


def _read_txt(path: str | Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def get_machine_id() -> str:
    for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        v = _read_txt(p)
        if v:
            return v
    return ""


def _clean_gpu_name(raw: str, vendor: str) -> str:
    """Превращает длинную строку lspci в аккуратное имя: 'GeForce RTX 3070 Mobile', 'AMD Radeon Graphics' и т.п."""
    s = raw.strip()
    # Убираем префикс типа '01:00.0 VGA compatible controller: '
    if ": " in s:
        s = s.split(": ", 1)[1].strip()
    # Убираем хвост '(rev a1)'
    s = re.sub(r"\s*\(rev\s+[0-9a-fA-F]+\)\s*$", "", s).strip()
    # Если есть квадратные скобки с моделью — например 'NVIDIA Corporation GA104M [GeForce RTX 3070 Mobile / Max-Q]'
    brackets = re.findall(r"\[([^\]]+)\]", s)
    if brackets:
        # Берём самую содержательную скобку (не [AMD/ATI])
        good = [b.strip() for b in brackets if "/" not in b or "Max-Q" in b or "Mobile" in b]
        if good:
            name = good[-1]
            name = re.sub(r"\s*/\s*Max-Q$", "", name).strip()
            if vendor == "nvidia" and not name.lower().startswith("nvidia"):
                return f"NVIDIA {name}"
            if vendor == "amd" and not name.lower().startswith(("amd", "radeon")):
                return f"AMD {name}"
            if vendor == "intel" and not name.lower().startswith("intel"):
                return f"Intel {name}"
            return name
    # Убираем лишние 'Corporation', 'Advanced Micro Devices, Inc.'
    s = re.sub(r"\b(?:Corporation|Inc\.|Advanced Micro Devices,\s*)\b", "", s).strip()
    s = re.sub(r"\s{2,}", " ", s)
    return s or vendor.upper()


def short_gpu_name(name: str, vendor: str = "") -> str:
    """
    Компактное имя с производителем чипа для узких UI-строк (Eww попап и т.п.):
      'NVIDIA GeForce RTX 3070 Mobile' -> 'NVIDIA RTX 3070'
      'Radeon Vega Series / Radeon Vega Mobile Series' -> 'AMD Radeon Vega'
      'Intel Iris Xe Graphics' -> 'Intel Iris Xe'
    """
    v = (vendor or "").lower()
    prefix_map = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}
    prefix = prefix_map.get(v, "")
    s = (name or "").strip()
    if not s:
        return f"{prefix} GPU".strip() if prefix else "GPU"

    # Берём первую часть до '/' (убираем дубли вроде 'Radeon Vega Series / Radeon Vega Mobile Series')
    if "/" in s:
        s = s.split("/", 1)[0].strip()

    # Убираем производителя из тела, чтобы потом красиво поставить один раз в начало
    for word, p in (("nvidia", "NVIDIA"), ("amd", "AMD"), ("ati", "AMD"), ("intel", "Intel")):
        if re.match(rf"^{word}\b", s, flags=re.I):
            if not prefix:
                prefix = p
            s = re.sub(rf"^{word}\b\s*", "", s, flags=re.I).strip()

    # Убираем шумные слова, не меняющие модель
    s = re.sub(
        r"\b(?:GeForce|Laptop\s+GPU|Mobile|Max-Q|Series|Graphics|Controller|PCIe|Integrated|Family)\b",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(r"\s{2,}", " ", s).strip(" -·,")

    if not s:
        s = "GPU"
    if prefix:
        return f"{prefix} {s}"
    return s


def _lspci_name(bdf: str, vendor: str) -> str:
    if shutil.which("lspci"):
        try:
            r = subprocess.run(["lspci", "-s", bdf], capture_output=True, text=True, timeout=2.0)
            if r.returncode == 0 and r.stdout.strip():
                return _clean_gpu_name(r.stdout.splitlines()[0], vendor)
        except Exception:
            pass
    return {"nvidia": "NVIDIA GPU", "amd": "AMD Radeon Graphics", "intel": "Intel Graphics"}.get(vendor, "GPU")


def _load_hw_cache(mid: str) -> dict:
    if not mid or not HW_CACHE_PATH.is_file():
        return {}
    try:
        d = json.loads(HW_CACHE_PATH.read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("machine_id") == mid:
            return d
    except Exception:
        pass
    return {}


def _save_hw_cache(mid: str, data: dict) -> None:
    if not mid:
        return
    try:
        HW_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(data)
        payload["machine_id"] = mid
        tmp = HW_CACHE_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, HW_CACHE_PATH)
    except OSError:
        pass


def detect_gpus(use_cache: bool = True) -> dict:
    """
    Возвращает словарь:
      has_dgpu: bool          — есть ли на этом ПК дискретная видеокарта (на шине или временно выгружена)
      dgpu_on_bus: bool       — видна ли dGPU прямо сейчас на шине PCI
      dgpu_vendor: str        — 'nvidia' | 'amd' | 'intel' | ''
      dgpu_name: str          — человекочитаемое имя dGPU (или '')
      dgpu_bdf: str           — PCI BDF (например '0000:01:00.0') или ''
      igpu_vendor: str        — 'amd' | 'intel' | ''
      igpu_name: str          — человекочитаемое имя встройки
      igpu_bdf: str           — PCI BDF встройки
    """
    mid = get_machine_id()
    cache = _load_hw_cache(mid) if use_cache else {}

    gpus: list[dict] = []
    for dev in sorted(glob.glob("/sys/bus/pci/devices/*")):
        cls = _read_txt(f"{dev}/class")
        if not cls.startswith("0x03"):
            continue
        ven_hex = _read_txt(f"{dev}/vendor").lower()
        vendor = VENDOR_MAP.get(ven_hex, ven_hex)
        bdf = os.path.basename(dev)
        boot_vga = _read_txt(f"{dev}/boot_vga") == "1"
        gpus.append({
            "bdf": bdf,
            "vendor": vendor,
            "class": cls,
            "boot_vga": boot_vga,
            "name": _lspci_name(bdf, vendor),
        })

    igpu = None
    dgpu = None

    # 1. NVIDIA всегда считаем дискретной (если это не единственный GPU на десктопе — тогда всё равно dGPU)
    nv_list = [g for g in gpus if g["vendor"] == "nvidia"]
    non_nv = [g for g in gpus if g["vendor"] != "nvidia"]

    if nv_list:
        dgpu = nv_list[0]
        if non_nv:
            igpu = next((g for g in non_nv if g["boot_vga"]), non_nv[0])
    elif len(gpus) >= 2:
        # Гибридная связка AMD+AMD или Intel+AMD или Intel+Intel
        igpu = next((g for g in gpus if g["boot_vga"]), gpus[0])
        others = [g for g in gpus if g["bdf"] != igpu["bdf"]]
        dgpu = others[0] if others else None
    elif len(gpus) == 1:
        igpu = gpus[0]

    dgpu_on_bus = dgpu is not None
    has_dgpu = dgpu_on_bus

    # Если dGPU сейчас не на шине, но на ЭТОМ ЖЕ ПК (machine-id) она раньше была обнаружена
    # (например, временно выгружена через gpu-power-state.sh sleep в 0 Вт) — помним её имя!
    if not dgpu_on_bus and cache.get("has_dgpu"):
        has_dgpu = True
        dgpu = {
            "bdf": cache.get("dgpu_bdf", ""),
            "vendor": cache.get("dgpu_vendor", ""),
            "name": cache.get("dgpu_name", "Дискретная видеокарта"),
        }

    # Сохраняем кэш: если нашли dGPU на шине — запоминаем её; если это новая машина без dGPU — фиксируем has_dgpu=False
    if dgpu_on_bus:
        _save_hw_cache(mid, {
            "has_dgpu": True,
            "dgpu_vendor": dgpu["vendor"],
            "dgpu_name": dgpu["name"],
            "dgpu_bdf": dgpu["bdf"],
            "igpu_vendor": igpu["vendor"] if igpu else "",
            "igpu_name": igpu["name"] if igpu else "",
        })
    elif not cache:
        _save_hw_cache(mid, {
            "has_dgpu": False,
            "dgpu_vendor": "",
            "dgpu_name": "",
            "dgpu_bdf": "",
            "igpu_vendor": igpu["vendor"] if igpu else "",
            "igpu_name": igpu["name"] if igpu else "",
        })

    dgpu_vendor = dgpu["vendor"] if dgpu else ""
    dgpu_name = dgpu["name"] if dgpu else ""
    igpu_vendor = igpu["vendor"] if igpu else ""
    igpu_name = igpu["name"] if igpu else "Встроенная графика"

    return {
        "has_dgpu": has_dgpu,
        "dgpu_on_bus": dgpu_on_bus,
        "dgpu_vendor": dgpu_vendor,
        "dgpu_name": dgpu_name,
        "dgpu_short": short_gpu_name(dgpu_name, dgpu_vendor) if dgpu_name else "",
        "dgpu_bdf": dgpu["bdf"] if dgpu else "",
        "igpu_vendor": igpu_vendor,
        "igpu_name": igpu_name,
        "igpu_short": short_gpu_name(igpu_name, igpu_vendor),
        "igpu_bdf": igpu["bdf"] if igpu else "",
    }


def forget_cached_dgpu() -> None:
    """Сбрасывает кэш железа (для принудительного пересканирования PCI)."""
    try:
        HW_CACHE_PATH.unlink(missing_ok=True)
    except OSError:
        pass


if __name__ == "__main__":
    print(json.dumps(detect_gpus(), ensure_ascii=False, indent=2))
