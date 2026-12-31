#!/usr/bin/env python3
"""
Динамическое обнаружение системных батарей и управление порогом заряда
через /sys/class/power_supply/* (без привязки к BAT0/BAT1).

Поддерживает:
  - Автообнаружение всех системных батарей (type == "Battery", scope != "Device")
  - Множественные батареи (выбор поддерживающей charge_control_end_threshold)
  - Валидацию допустимого диапазона (20..100%)
  - Проверку прав записи и чтение фактического значения после записи (read-back verification)
  - Опциональный fallback на asusctl / привилегированную запись
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
from typing import Callable


MIN_THRESHOLD = 20
MAX_THRESHOLD = 100


@dataclass
class BatteryInfo:
    name: str
    path: Path
    capacity: int | None
    status: str
    threshold_path: Path | None
    threshold: int | None
    threshold_writable: bool

    @property
    def supports_threshold(self) -> bool:
        return self.threshold_path is not None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "path": str(self.path),
            "capacity": self.capacity,
            "status": self.status,
            "supports_threshold": self.supports_threshold,
            "threshold_path": str(self.threshold_path) if self.threshold_path else "",
            "threshold": self.threshold,
            "threshold_writable": self.threshold_writable,
        }


@dataclass
class ThresholdResult:
    ok: bool
    message: str
    battery_name: str = ""
    threshold_path: str = ""
    actual_value: int | None = None
    supported: bool = True
    writable: bool = True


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


def discover_batteries(sysroot: str = "") -> list[BatteryInfo]:
    """
    Находит все реальные системные батареи в <sysroot>/sys/class/power_supply/.
    Исключает батареи периферии (scope == "Device", например геймпады/мыши).
    """
    ps_root = Path(f"{sysroot}/sys/class/power_supply")
    if not ps_root.is_dir():
        return []

    found: list[BatteryInfo] = []
    for entry in sorted(ps_root.iterdir()):
        if not entry.is_dir():
            continue
        if _read_txt(entry / "type") != "Battery":
            continue
        if _read_txt(entry / "scope").lower() == "device":
            continue

        cap = _read_int(entry / "capacity")
        status = _read_txt(entry / "status") or "Unknown"
        thr_p = entry / "charge_control_end_threshold"
        if thr_p.exists():
            thr_val = _read_int(thr_p)
            writable = os.access(thr_p, os.W_OK)
        else:
            thr_p = None
            thr_val = None
            writable = False

        found.append(
            BatteryInfo(
                name=entry.name,
                path=entry,
                capacity=cap,
                status=status,
                threshold_path=thr_p,
                threshold=thr_val,
                threshold_writable=writable,
            )
        )
    return found


def pick_threshold_battery(
    battery_name: str | None = None,
    sysroot: str = "",
) -> BatteryInfo | None:
    bats = discover_batteries(sysroot=sysroot)
    if not bats:
        return None
    if battery_name:
        for b in bats:
            if b.name == battery_name:
                return b
        return None
    for b in bats:
        if b.supports_threshold:
            return b
    return bats[0]


def read_charge_threshold(
    battery_name: str | None = None,
    sysroot: str = "",
) -> tuple[int | None, BatteryInfo | None]:
    bat = pick_threshold_battery(battery_name=battery_name, sysroot=sysroot)
    if bat is None or not bat.supports_threshold or bat.threshold_path is None:
        return None, bat
    return _read_int(bat.threshold_path), bat


def discover_lenovo_conservation(sysroot: str = "") -> Path | None:
    """Находит sysfs-файл conservation_mode драйвера ideapad_acpi (Lenovo Legion / IdeaPad / LOQ)."""
    drv_root = Path(f"{sysroot}/sys/bus/platform/drivers/ideapad_acpi")
    if not drv_root.is_dir():
        return None
    for entry in sorted(drv_root.iterdir()):
        cand = entry / "conservation_mode"
        if cand.is_file():
            return cand
    return None


def read_lenovo_conservation(sysroot: str = "") -> tuple[bool | None, Path | None]:
    p = discover_lenovo_conservation(sysroot=sysroot)
    if p is None:
        return None, None
    val = _read_int(p)
    if val is None:
        return None, p
    return val != 0, p


def set_lenovo_conservation(
    enabled: bool,
    sysroot: str = "",
    privileged_writer: Callable[[Path, int], tuple[bool, str]] | None = None,
) -> ThresholdResult:
    """Переключает режим сохранения батареи Lenovo (conservation_mode: 1=вкл ~60–80%, 0=выкл 100%)."""
    cons_path = discover_lenovo_conservation(sysroot=sysroot)
    if cons_path is None:
        return ThresholdResult(
            ok=False,
            supported=False,
            message="Режим сохранения батареи Lenovo (conservation_mode) не найден",
        )
    want = 1 if enabled else 0
    if os.access(cons_path, os.W_OK):
        try:
            cons_path.write_text(f"{want}\n", encoding="utf-8")
        except OSError as exc:
            return ThresholdResult(
                ok=False,
                battery_name="Lenovo",
                threshold_path=str(cons_path),
                writable=False,
                message=f"Ошибка записи в {cons_path}: {exc}",
            )
    elif privileged_writer is not None:
        ok_p, msg_p = privileged_writer(cons_path, want)
        if not ok_p:
            return ThresholdResult(
                ok=False,
                battery_name="Lenovo",
                threshold_path=str(cons_path),
                writable=False,
                message=f"Не удалось переключить conservation_mode: {msg_p}",
            )
    else:
        return ThresholdResult(
            ok=False,
            battery_name="Lenovo",
            threshold_path=str(cons_path),
            writable=False,
            message=f"Нет прав на запись в {cons_path} (атрибут только для чтения)",
        )

    actual = _read_int(cons_path)
    if actual != want:
        return ThresholdResult(
            ok=False,
            battery_name="Lenovo",
            threshold_path=str(cons_path),
            actual_value=actual,
            message=f"Изменение conservation_mode не подтвердилось: ожидалось {want}, фактически {actual}",
        )
    return ThresholdResult(
        ok=True,
        battery_name="Lenovo",
        threshold_path=str(cons_path),
        actual_value=80 if enabled else 100,
        message=(
            "Режим сохранения батареи Lenovo включён (~60–80%)"
            if enabled
            else "Режим сохранения батареи Lenovo выключен (заряд до 100%)"
        ),
    )


def set_charge_threshold(
    value: int | str,
    battery_name: str | None = None,
    sysroot: str = "",
    privileged_writer: Callable[[Path, int], tuple[bool, str]] | None = None,
    asusctl_runner: Callable[[int], tuple[bool, str]] | None = None,
) -> ThresholdResult:
    """
    Устанавливает charge_control_end_threshold с валидацией диапазона,
    проверкой прав на запись и обязательной проверкой фактического значения после записи.
    """
    try:
        ival = int(str(value).strip())
    except (TypeError, ValueError):
        return ThresholdResult(
            ok=False,
            message=f"Некорректное значение порога заряда: {value!r} (допустимо {MIN_THRESHOLD}–{MAX_THRESHOLD}%)",
        )
    if not (MIN_THRESHOLD <= ival <= MAX_THRESHOLD):
        return ThresholdResult(
            ok=False,
            message=f"Значение {ival}% вне допустимого диапазона ({MIN_THRESHOLD}–{MAX_THRESHOLD}%)",
        )

    bats = discover_batteries(sysroot=sysroot)
    if not bats:
        return ThresholdResult(
            ok=False,
            supported=False,
            message="Системная батарея не найдена в /sys/class/power_supply",
        )

    targets = [b for b in bats if (not battery_name or b.name == battery_name) and b.supports_threshold]
    if not targets:
        if not battery_name and discover_lenovo_conservation(sysroot=sysroot) is not None:
            return set_lenovo_conservation(
                enabled=(ival < 100),
                sysroot=sysroot,
                privileged_writer=privileged_writer,
            )
        if asusctl_runner is not None:
            ok_a, msg_a = asusctl_runner(ival)
            if ok_a:
                return ThresholdResult(ok=True, actual_value=ival, message=f"Лимит заряда установлен через asusctl: {ival}%")
            return ThresholdResult(ok=False, supported=False, message=f"Ограничение заряда не поддерживается (asusctl: {msg_a})")
        names = ", ".join(b.name for b in bats)
        return ThresholdResult(
            ok=False,
            supported=False,
            battery_name=bats[0].name,
            message=f"Ограничение заряда не поддерживается (нет charge_control_end_threshold у {names})",
        )

    bat = targets[0]
    assert bat.threshold_path is not None
    thr_path = bat.threshold_path

    # 1. Прямая запись в sysfs, если есть права
    if os.access(thr_path, os.W_OK):
        try:
            thr_path.write_text(f"{ival}\n", encoding="utf-8")
        except OSError as exc:
            return ThresholdResult(
                ok=False,
                battery_name=bat.name,
                threshold_path=str(thr_path),
                writable=False,
                message=f"Ошибка записи в {thr_path}: {exc}",
            )
    elif privileged_writer is not None:
        ok_p, msg_p = privileged_writer(thr_path, ival)
        if not ok_p:
            return ThresholdResult(
                ok=False,
                battery_name=bat.name,
                threshold_path=str(thr_path),
                writable=False,
                message=f"Не удалось записать {thr_path}: {msg_p}",
            )
    elif asusctl_runner is not None:
        ok_a, msg_a = asusctl_runner(ival)
        if not ok_a:
            return ThresholdResult(
                ok=False,
                battery_name=bat.name,
                threshold_path=str(thr_path),
                writable=False,
                message=f"Нет прав записи в {thr_path}, а asusctl вернул ошибку: {msg_a}",
            )
    else:
        return ThresholdResult(
            ok=False,
            battery_name=bat.name,
            threshold_path=str(thr_path),
            writable=False,
            message=f"Нет прав на запись в {thr_path} (атрибут только для чтения)",
        )

    # 2. Обязательная проверка фактического значения после записи (read-back)
    actual = _read_int(thr_path)
    if actual != ival:
        return ThresholdResult(
            ok=False,
            battery_name=bat.name,
            threshold_path=str(thr_path),
            actual_value=actual,
            message=f"Запись не подтвердилась для {bat.name}: ожидалось {ival}%, фактически {actual}%",
        )

    return ThresholdResult(
        ok=True,
        battery_name=bat.name,
        threshold_path=str(thr_path),
        actual_value=actual,
        message=f"Лимит заряда {bat.name} установлен и подтверждён: {actual}%",
    )


def default_asusctl_runner(val: int) -> tuple[bool, str]:
    if not shutil.which("asusctl"):
        return False, "asusctl not found"
    try:
        r = subprocess.run(["asusctl", "battery", "limit", str(val)], capture_output=True, text=True, timeout=4.0)
        return r.returncode == 0, (r.stderr or r.stdout).strip()
    except Exception as exc:
        return False, str(exc)
