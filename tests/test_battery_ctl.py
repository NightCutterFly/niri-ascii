#!/usr/bin/env python3
"""
Mock sysfs-тесты для динамического обнаружения батарей и управления
charge_control_end_threshold (config/theme-hub/battery_ctl.py).

Покрывает все 7 обязательных сценариев:
  1. BAT0
  2. BAT1 (ASUS TUF Gaming A15)
  3. Несколько батарей (BAT0 без порога + BAT1 с порогом)
  4. Отсутствующий charge_control_end_threshold
  5. Read-only атрибут
  6. Некорректное значение порога
  7. Успешная запись + read-back верификация
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "config" / "theme-hub"))

import battery_ctl as bctl  # noqa: E402


def _add_battery(
    root: Path,
    name: str,
    capacity: int = 75,
    status: str = "Discharging",
    threshold: int | None = 100,
    writable: bool = True,
    scope: str = "",
) -> Path:
    bdir = root / "sys/class/power_supply" / name
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "type").write_text("Battery\n")
    (bdir / "capacity").write_text(f"{capacity}\n")
    (bdir / "status").write_text(f"{status}\n")
    if scope:
        (bdir / "scope").write_text(f"{scope}\n")
    if threshold is not None:
        tp = bdir / "charge_control_end_threshold"
        tp.write_text(f"{threshold}\n")
        os.chmod(tp, 0o644 if writable else 0o444)
    return bdir


class TestBatteryCtl(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "sys/class/power_supply").mkdir(parents=True)

    def tearDown(self) -> None:
        # Восстанавливаем права на запись перед удалением temp dir
        for p in self.root.rglob("charge_control_end_threshold"):
            try:
                os.chmod(p, 0o644)
            except OSError:
                pass
        self._tmp.cleanup()

    def test_1_bat0_discovery_and_read(self) -> None:
        _add_battery(self.root, "BAT0", capacity=82, threshold=80)
        val, bat = bctl.read_charge_threshold(sysroot=str(self.root))
        self.assertIsNotNone(bat)
        self.assertEqual(bat.name, "BAT0")
        self.assertEqual(val, 80)

    def test_2_bat1_asus_tuf_discovery_and_write(self) -> None:
        _add_battery(self.root, "BAT1", capacity=64, threshold=100)
        res = bctl.set_charge_threshold(80, sysroot=str(self.root))
        self.assertTrue(res.ok)
        self.assertEqual(res.battery_name, "BAT1")
        self.assertEqual(res.actual_value, 80)
        self.assertEqual((self.root / "sys/class/power_supply/BAT1/charge_control_end_threshold").read_text().strip(), "80")

    def test_3_multiple_batteries_and_peripheral_ignored(self) -> None:
        _add_battery(self.root, "ps-controller-battery-1", capacity=50, threshold=None, scope="Device")
        _add_battery(self.root, "BAT0", capacity=90, threshold=None)
        _add_battery(self.root, "BAT1", capacity=70, threshold=100)

        bats = bctl.discover_batteries(sysroot=str(self.root))
        self.assertEqual([b.name for b in bats], ["BAT0", "BAT1"])

        res = bctl.set_charge_threshold(80, sysroot=str(self.root))
        self.assertTrue(res.ok)
        self.assertEqual(res.battery_name, "BAT1")
        self.assertEqual(res.actual_value, 80)

    def test_4_missing_threshold_attribute(self) -> None:
        _add_battery(self.root, "BATT", capacity=88, threshold=None)
        res = bctl.set_charge_threshold(80, sysroot=str(self.root))
        self.assertFalse(res.ok)
        self.assertFalse(res.supported)
        self.assertIn("не поддерживается", res.message)

    def test_5_readonly_threshold_attribute(self) -> None:
        _add_battery(self.root, "BAT1", capacity=70, threshold=100, writable=False)
        res = bctl.set_charge_threshold(80, sysroot=str(self.root))
        if os.geteuid() != 0:
            self.assertFalse(res.ok)
            self.assertFalse(res.writable)
            self.assertIn("Нет прав", res.message)

    def test_6_invalid_threshold_values(self) -> None:
        _add_battery(self.root, "BAT1", capacity=70, threshold=100)
        for bad in (-10, 0, 19, 101, "abc", ""):
            res = bctl.set_charge_threshold(bad, sysroot=str(self.root))
            self.assertFalse(res.ok, f"Expected failure for {bad!r}")
        # Исходное значение не изменено
        self.assertEqual((self.root / "sys/class/power_supply/BAT1/charge_control_end_threshold").read_text().strip(), "100")

    def test_7_successful_write_and_readback_verification(self) -> None:
        _add_battery(self.root, "CMB0", capacity=55, threshold=100)
        res = bctl.set_charge_threshold(60, sysroot=str(self.root))
        self.assertTrue(res.ok)
        self.assertEqual(res.battery_name, "CMB0")
        self.assertEqual(res.actual_value, 60)

    def test_8_lenovo_conservation_mode_direct_and_threshold_fallback(self) -> None:
        _add_battery(self.root, "BAT0", capacity=72, threshold=None)
        cons_dir = self.root / "sys/bus/platform/drivers/ideapad_acpi/VPC2004:00"
        cons_dir.mkdir(parents=True, exist_ok=True)
        cons_file = cons_dir / "conservation_mode"
        cons_file.write_text("0\n")

        val, p = bctl.read_lenovo_conservation(sysroot=str(self.root))
        self.assertFalse(val)
        self.assertEqual(p, cons_file)

        # set_charge_threshold(80) enables conservation_mode=1
        res_on = bctl.set_charge_threshold(80, sysroot=str(self.root))
        self.assertTrue(res_on.ok)
        self.assertEqual(res_on.battery_name, "Lenovo")
        self.assertEqual(cons_file.read_text().strip(), "1")

        # set_charge_threshold(100) disables conservation_mode=0
        res_off = bctl.set_charge_threshold(100, sysroot=str(self.root))
        self.assertTrue(res_off.ok)
        self.assertEqual(cons_file.read_text().strip(), "0")

    def test_9_lenovo_conservation_mode_readonly_uses_privileged_writer(self) -> None:
        _add_battery(self.root, "BAT0", capacity=72, threshold=None)
        cons_dir = self.root / "sys/bus/platform/drivers/ideapad_acpi/VPC2004:00"
        cons_dir.mkdir(parents=True, exist_ok=True)
        cons_file = cons_dir / "conservation_mode"
        cons_file.write_text("0\n")
        os.chmod(cons_file, 0o444)

        calls: list[tuple[Path, int]] = []

        def fake_priv(path: Path, val: int) -> tuple[bool, str]:
            calls.append((path, val))
            os.chmod(path, 0o644)
            path.write_text(f"{val}\n")
            os.chmod(path, 0o444)
            return True, ""

        try:
            res = bctl.set_lenovo_conservation(True, sysroot=str(self.root), privileged_writer=fake_priv)
            if os.geteuid() != 0:
                self.assertTrue(res.ok)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][1], 1)
                self.assertEqual(cons_file.read_text().strip(), "1")
        finally:
            os.chmod(cons_file, 0o644)


if __name__ == "__main__":
    unittest.main(verbosity=2)
