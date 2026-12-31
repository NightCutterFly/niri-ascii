#!/usr/bin/env python3
"""
Портативный контроллер подсветки дисплея через /sys/class/backlight/*
(с опциональным fallback на ddcutil для внешних мониторов).

Особенности:
  - Динамически обнаруживает все устройства в /sys/class/backlight/ без жёсткой
    привязки к AMD/Intel/NVIDIA.
  - Учитывает тип устройства (raw > platform > firmware), связь с DRM-дисплеем
    и доступность записи.
  - Поддерживает явный выбор устройства (NIRI_BACKLIGHT_DEVICE или ~/.config/niri/backlight-device).
  - Проверяет код возврата команды записи и фактическое изменение brightness (read-back).
  - Не считает actual_brightness == 0 безусловным доказательством неисправности.
  - Честно различает программное подтверждение sysfs и физическую яркость матрицы.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Callable


TYPE_RANK = {
    "raw": 3,
    "platform": 2,
    "firmware": 1,
}


@dataclass
class BacklightDevice:
    name: str
    path: Path
    bl_type: str
    brightness: int
    max_brightness: int
    actual_brightness: int | None
    writable: bool
    display_linked: bool
    connector_enabled: bool | None = None

    @property
    def percent(self) -> int:
        if self.max_brightness <= 0:
            return 0
        return max(0, min(100, round(self.brightness * 100 / self.max_brightness)))

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "path": str(self.path),
            "type": self.bl_type,
            "brightness": self.brightness,
            "max_brightness": self.max_brightness,
            "actual_brightness": self.actual_brightness,
            "percent": self.percent,
            "writable": self.writable,
            "display_linked": self.display_linked,
            "connector_enabled": self.connector_enabled,
        }


@dataclass
class BacklightOpResult:
    ok: bool
    confirmed: bool
    message: str
    device: str = ""
    expected_raw: int | None = None
    actual_raw: int | None = None
    percent: int | None = None


def _read_txt(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _read_int(p: Path) -> int | None:
    s = _read_txt(p)
    if s.isdigit():
        return int(s)
    return None


def _is_display_linked(dev_dir: Path) -> bool:
    link = dev_dir / "device"
    if not link.exists():
        return False
    try:
        resolved = str(link.resolve()).lower()
    except OSError:
        return False
    return any(tok in resolved for tok in ("drm", "edp", "dp-", "hdmi", "card"))


def discover_backlights(sysroot: str = "") -> list[BacklightDevice]:
    bl_root = Path(f"{sysroot}/sys/class/backlight")
    if not bl_root.is_dir():
        return []
    devices: list[BacklightDevice] = []
    for entry in sorted(bl_root.iterdir()):
        if not entry.is_dir():
            continue
        br_path = entry / "brightness"
        max_path = entry / "max_brightness"
        br = _read_int(br_path)
        mx = _read_int(max_path)
        if br is None or mx is None or mx <= 0:
            continue
        bl_type = (_read_txt(entry / "type") or "unknown").lower()
        act = _read_int(entry / "actual_brightness")
        writable = os.access(br_path, os.W_OK)
        linked = _is_display_linked(entry)
        en_txt = _read_txt(entry / "device" / "enabled").lower()
        conn_en: bool | None = True if en_txt == "enabled" else (False if en_txt == "disabled" else None)
        devices.append(
            BacklightDevice(
                name=entry.name,
                path=entry,
                bl_type=bl_type,
                brightness=br,
                max_brightness=mx,
                actual_brightness=act,
                writable=writable,
                display_linked=linked,
                connector_enabled=conn_en,
            )
        )
    return devices


def select_backlight(
    preferred: str | None = None,
    sysroot: str = "",
) -> BacklightDevice | None:
    devs = discover_backlights(sysroot=sysroot)
    if not devs:
        return None

    pref = (preferred or os.environ.get("NIRI_BACKLIGHT_DEVICE") or "").strip()
    if not pref:
        cfg_file = Path.home() / ".config" / "niri" / "backlight-device"
        if not sysroot and cfg_file.is_file():
            pref = _read_txt(cfg_file)
    if pref:
        for d in devs:
            if d.name == pref:
                return d

    # Приоритет: активный коннектор (enabled > unknown > disabled) -> тип (raw > platform > firmware)
    # -> связь с DRM-дисплеем -> доступность записи -> имя
    def _en_rank(v: bool | None) -> int:
        return 0 if v is True else (1 if v is None else 2)

    devs.sort(
        key=lambda d: (
            _en_rank(d.connector_enabled),
            -TYPE_RANK.get(d.bl_type, 0),
            0 if d.display_linked else 1,
            0 if d.writable else 1,
            d.name,
        )
    )
    return devs[0]


def _compute_target_raw(cur: int, max_val: int, spec: str) -> int | None:
    s = spec.strip()
    if not s:
        return None
    m_inc = re.fullmatch(r"\+(\d+)(%?)", s)
    if m_inc:
        v, is_pct = int(m_inc.group(1)), bool(m_inc.group(2))
        delta = round(max_val * v / 100.0) if is_pct else v
        return max(1, min(max_val, cur + max(1, delta)))
    m_dec = re.fullmatch(r"(?:-(\d+)(%?)|(\d+)(%?)-)", s)
    if m_dec:
        if m_dec.group(1) is not None:
            v, is_pct = int(m_dec.group(1)), bool(m_dec.group(2))
        else:
            v, is_pct = int(m_dec.group(3)), bool(m_dec.group(4))
        delta = round(max_val * v / 100.0) if is_pct else v
        return max(1, min(max_val, cur - max(1, delta)))
    m_abs = re.fullmatch(r"(\d+)(%?)", s)
    if m_abs:
        v, is_pct = int(m_abs.group(1)), bool(m_abs.group(2))
        if is_pct:
            v = max(0, min(100, v))
            return max(0, min(max_val, round(max_val * v / 100.0)))
        return max(0, min(max_val, v))
    return None


def _default_brightnessctl_runner(dev_name: str, spec: str) -> tuple[int, str, str]:
    bctl = shutil.which("brightnessctl")
    if not bctl:
        return 127, "", "brightnessctl not found"
    norm = spec.strip()
    if norm.startswith("-") and len(norm) > 1:
        norm = norm[1:] + "-"
    try:
        r = subprocess.run([bctl, "-d", dev_name, "set", "--", norm], capture_output=True, text=True, timeout=3.0)
        return r.returncode, r.stdout or "", r.stderr or ""
    except Exception as exc:
        return 126, "", str(exc)


def set_brightness(
    spec: str,
    preferred: str | None = None,
    sysroot: str = "",
    brightnessctl_runner: Callable[[str, str], tuple[int, str, str]] | None = None,
    allow_brightnessctl: bool = True,
) -> BacklightOpResult:
    dev = select_backlight(preferred=preferred, sysroot=sysroot)
    if dev is None:
        return BacklightOpResult(
            ok=False,
            confirmed=False,
            message="Устройства подсветки не найдены в /sys/class/backlight",
        )

    target_raw = _compute_target_raw(dev.brightness, dev.max_brightness, spec)
    if target_raw is None:
        return BacklightOpResult(
            ok=False,
            confirmed=False,
            device=dev.name,
            message=f"Некорректное значение яркости: {spec!r}",
        )

    br_path = dev.path / "brightness"
    wrote = False
    last_err = ""

    # 1. Прямая запись в sysfs (если есть права)
    if os.access(br_path, os.W_OK):
        try:
            br_path.write_text(f"{target_raw}\n", encoding="utf-8")
            wrote = True
        except OSError as exc:
            last_err = f"ошибка записи в {br_path}: {exc}"

    # 2. Если прямой записи нет — пробуем brightnessctl (через systemd-logind)
    # Передаём точное вычисленное raw-значение, чтобы избежать расхождений округления при read-back
    if not wrote and allow_brightnessctl:
        runner = brightnessctl_runner or _default_brightnessctl_runner
        rc, out, err = runner(dev.name, str(target_raw))
        if rc == 0:
            wrote = True
        else:
            last_err = f"brightnessctl failed (rc={rc}): {(err or out).strip()}"

    if not wrote:
        return BacklightOpResult(
            ok=False,
            confirmed=False,
            device=dev.name,
            expected_raw=target_raw,
            message=last_err or f"Нет прав на запись в {br_path}",
        )

    # 3. Обязательная проверка фактического значения brightness после записи
    after = _read_int(br_path)
    if after is None or abs(after - target_raw) > 1:
        return BacklightOpResult(
            ok=False,
            confirmed=False,
            device=dev.name,
            expected_raw=target_raw,
            actual_raw=after,
            message=(
                f"Изменение яркости для {dev.name} не подтверждено sysfs: "
                f"ожидалось {target_raw}, фактически {after}"
            ),
        )

    pct = max(0, min(100, round(after * 100 / dev.max_brightness)))
    return BacklightOpResult(
        ok=True,
        confirmed=True,
        device=dev.name,
        expected_raw=target_raw,
        actual_raw=after,
        percent=pct,
        message=f"{dev.name}: {pct}% ({after}/{dev.max_brightness})",
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Portable backlight controller.")
    ap.add_argument("action", choices=("get", "set", "list", "diagnose"))
    ap.add_argument("value", nargs="?", default="")
    ap.add_argument("--device", default=None)
    ap.add_argument("--sysroot", default="")
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # Normalize leading "-5%" so argparse doesn't treat it as an unknown flag
    if len(raw_argv) >= 2 and raw_argv[0] == "set" and re.match(r"^-\d+%?$", raw_argv[1]):
        raw_argv[1] = raw_argv[1][1:] + "-"
    args = ap.parse_args(raw_argv)

    if args.action == "list":
        devs = discover_backlights(sysroot=args.sysroot)
        sel = select_backlight(preferred=args.device, sysroot=args.sysroot)
        out = {
            "selected": sel.name if sel else None,
            "devices": [d.to_dict() for d in devs],
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if devs else 1

    if args.action == "diagnose":
        devs = discover_backlights(sysroot=args.sysroot)
        sel = select_backlight(preferred=args.device, sysroot=args.sysroot)
        notes = []
        if not devs:
            notes.append("No devices in /sys/class/backlight (external monitor may use ddcutil).")
        elif len(devs) > 1:
            notes.append(
                f"Multiple backlight interfaces found ({', '.join(d.name for d in devs)}); "
                "set NIRI_BACKLIGHT_DEVICE or ~/.config/niri/backlight-device to override."
            )
        if sel and sel.actual_brightness == 0 and sel.brightness > 0:
            notes.append(
                f"{sel.name} reports actual_brightness=0 while brightness={sel.brightness}; "
                "physical panel response cannot be verified solely via sysfs."
            )
        print(json.dumps({"selected": sel.to_dict() if sel else None, "notes": notes}, ensure_ascii=False, indent=2))
        return 0

    if args.action == "get":
        dev = select_backlight(preferred=args.device, sysroot=args.sysroot)
        if dev is not None:
            print(dev.percent)
            return 0
        if not args.sysroot and shutil.which("ddcutil"):
            try:
                r = subprocess.run(["ddcutil", "getvcp", "10", "--brief"], capture_output=True, text=True, timeout=3.0)
                if r.returncode == 0:
                    parts = r.stdout.split()
                    if len(parts) >= 4 and parts[3].isdigit():
                        print(int(parts[3]))
                        return 0
            except Exception:
                pass
        print(0)
        return 0

    if args.action == "set":
        if not args.value:
            print("Missing brightness value", file=sys.stderr)
            return 2
        res = set_brightness(args.value, preferred=args.device, sysroot=args.sysroot)
        if res.ok:
            return 0
        # Fallback на ddcutil только если нет устройств в /sys/class/backlight
        if not args.sysroot and not discover_backlights() and shutil.which("ddcutil"):
            val = args.value
            if val.startswith("+"):
                cmd = ["ddcutil", "setvcp", "10", "+", re.sub(r"\D", "", val)]
            elif val.endswith("-") or val.startswith("-"):
                cmd = ["ddcutil", "setvcp", "10", "-", re.sub(r"\D", "", val)]
            else:
                cmd = ["ddcutil", "setvcp", "10", re.sub(r"\D", "", val)]
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=4.0)
                if r.returncode == 0:
                    return 0
            except Exception as exc:
                print(f"ddcutil failed: {exc}", file=sys.stderr)
        print(res.message, file=sys.stderr)
        return 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
