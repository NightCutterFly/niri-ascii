#!/usr/bin/env python3
"""
Mock sysfs-тесты для портативного управления подсветкой (config/eww/scripts/backlight_ctl.py).

Покрывает все 9 обязательных сценариев:
  1. AMDGPU backlight (raw)
  2. Intel backlight (raw)
  3. ACPI backlight (firmware)
  4. NVIDIA WMI backlight (platform, включая actual_brightness=0 без ложного отказа)
  5. Несколько одновременно доступных устройств + явный override
  6. Read-only интерфейс
  7. Отсутствующий интерфейс
  8. Ошибка записи / ошибка brightnessctl
  9. Отсутствие подтверждения изменения (brightness не изменился после записи)
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "config" / "eww" / "scripts"))

import backlight_ctl as bl  # noqa: E402


def _add_bl(
    root: Path,
    name: str,
    bl_type: str = "raw",
    brightness: int = 100,
    max_brightness: int = 200,
    actual_brightness: int | None = None,
    writable: bool = True,
    drm_linked: bool = False,
) -> Path:
    d = root / "sys/class/backlight" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "type").write_text(f"{bl_type}\n")
    br = d / "brightness"
    br.write_text(f"{brightness}\n")
    (d / "max_brightness").write_text(f"{max_brightness}\n")
    if actual_brightness is not None:
        (d / "actual_brightness").write_text(f"{actual_brightness}\n")
    if drm_linked:
        target = root / "sys/devices/pci0000:00/drm/card1/card1-eDP-1"
        target.mkdir(parents=True, exist_ok=True)
        os.symlink(target, d / "device")
    os.chmod(br, 0o644 if writable else 0o444)
    return d


class TestBacklightCtl(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "sys/class/backlight").mkdir(parents=True)

    def tearDown(self) -> None:
        for p in self.root.rglob("brightness"):
            try:
                os.chmod(p, 0o644)
            except OSError:
                pass
        self._tmp.cleanup()

    def test_1_amdgpu_backlight(self) -> None:
        _add_bl(self.root, "amdgpu_bl0", bl_type="raw", brightness=100, max_brightness=255, drm_linked=True)
        res = bl.set_brightness("50%", sysroot=str(self.root), allow_brightnessctl=False)
        self.assertTrue(res.ok and res.confirmed)
        self.assertEqual(res.device, "amdgpu_bl0")
        self.assertEqual(res.percent, 50)

    def test_2_intel_backlight(self) -> None:
        _add_bl(self.root, "intel_backlight", bl_type="raw", brightness=500, max_brightness=1000, drm_linked=True)
        res = bl.set_brightness("+10%", sysroot=str(self.root), allow_brightnessctl=False)
        self.assertTrue(res.ok and res.confirmed)
        self.assertEqual(res.device, "intel_backlight")
        self.assertEqual(res.actual_raw, 600)

    def test_3_acpi_backlight(self) -> None:
        _add_bl(self.root, "acpi_video0", bl_type="firmware", brightness=5, max_brightness=10)
        res = bl.set_brightness("80%", sysroot=str(self.root), allow_brightnessctl=False)
        self.assertTrue(res.ok and res.confirmed)
        self.assertEqual(res.device, "acpi_video0")
        self.assertEqual(res.actual_raw, 8)

    def test_4_nvidia_wmi_with_actual_brightness_zero_not_rejected(self) -> None:
        _add_bl(
            self.root,
            "nvidia_wmi_ec_backlight",
            bl_type="platform",
            brightness=200,
            max_brightness=200,
            actual_brightness=0,
        )
        dev = bl.select_backlight(sysroot=str(self.root))
        self.assertIsNotNone(dev)
        self.assertEqual(dev.name, "nvidia_wmi_ec_backlight")
        self.assertEqual(dev.actual_brightness, 0)
        res = bl.set_brightness("50%", sysroot=str(self.root), allow_brightnessctl=False)
        self.assertTrue(res.ok and res.confirmed)
        self.assertEqual(res.actual_raw, 100)

    def test_5_multiple_devices_priority_and_override(self) -> None:
        _add_bl(self.root, "acpi_video0", bl_type="firmware", brightness=5, max_brightness=10)
        _add_bl(self.root, "nvidia_wmi_ec_backlight", bl_type="platform", brightness=100, max_brightness=200)
        _add_bl(self.root, "amdgpu_bl1", bl_type="raw", brightness=128, max_brightness=255, drm_linked=True)

        sel = bl.select_backlight(sysroot=str(self.root))
        self.assertEqual(sel.name, "amdgpu_bl1")

        sel_ov = bl.select_backlight(preferred="nvidia_wmi_ec_backlight", sysroot=str(self.root))
        self.assertEqual(sel_ov.name, "nvidia_wmi_ec_backlight")

    def test_6_readonly_interface(self) -> None:
        _add_bl(self.root, "intel_backlight", bl_type="raw", brightness=500, max_brightness=1000, writable=False)
        res = bl.set_brightness("60%", sysroot=str(self.root), allow_brightnessctl=False)
        if os.geteuid() != 0:
            self.assertFalse(res.ok)
            self.assertFalse(res.confirmed)

    def test_7_missing_interface(self) -> None:
        res = bl.set_brightness("50%", sysroot=str(self.root), allow_brightnessctl=False)
        self.assertFalse(res.ok)
        self.assertIn("не найдены", res.message)

    def test_8_write_error_from_brightnessctl_never_reports_success(self) -> None:
        _add_bl(self.root, "nvidia_wmi_ec_backlight", bl_type="platform", brightness=200, max_brightness=200, writable=False)

        def fail_bctl(_dev: str, _spec: str) -> tuple[int, str, str]:
            return 1, "", "Permission denied"

        res = bl.set_brightness("50%", sysroot=str(self.root), brightnessctl_runner=fail_bctl, allow_brightnessctl=True)
        if os.geteuid() != 0:
            self.assertFalse(res.ok)
            self.assertIn("brightnessctl failed", res.message)

    def test_9_unconfirmed_change_detected(self) -> None:
        _add_bl(self.root, "nvidia_wmi_ec_backlight", bl_type="platform", brightness=200, max_brightness=200, writable=False)

        # brightnessctl вернул 0, но brightness в sysfs остался 200 вместо 100
        def noop_bctl(_dev: str, _spec: str) -> tuple[int, str, str]:
            return 0, "", ""

        res = bl.set_brightness("50%", sysroot=str(self.root), brightnessctl_runner=noop_bctl, allow_brightnessctl=True)
        if os.geteuid() != 0:
            self.assertFalse(res.ok)
            self.assertFalse(res.confirmed)
            self.assertIn("не подтверждено", res.message)

    def test_10_lenovo_hybrid_prefers_enabled_connector_over_disabled_and_ideapad(self) -> None:
        _add_bl(self.root, "ideapad", bl_type="platform", brightness=50, max_brightness=100)
        nv_dir = _add_bl(self.root, "nvidia_0", bl_type="raw", brightness=50, max_brightness=100, drm_linked=True)
        (nv_dir / "device" / "enabled").write_text("disabled\n")
        amd_dir = _add_bl(self.root, "amdgpu_bl1", bl_type="raw", brightness=50, max_brightness=100, drm_linked=True)
        (amd_dir / "device" / "enabled").write_text("enabled\n")

        sel = bl.select_backlight(sysroot=str(self.root))
        self.assertIsNotNone(sel)
        self.assertEqual(sel.name, "amdgpu_bl1")
        self.assertTrue(sel.connector_enabled)

    def test_11_brightnessctl_receives_exact_raw_target(self) -> None:
        d = _add_bl(self.root, "intel_backlight", bl_type="raw", brightness=500, max_brightness=1000, writable=False)
        seen: list[tuple[str, str]] = []

        def fake_bctl(dev: str, val: str) -> tuple[int, str, str]:
            seen.append((dev, val))
            os.chmod(d / "brightness", 0o644)
            (d / "brightness").write_text(f"{val}\n")
            os.chmod(d / "brightness", 0o444)
            return 0, "", ""

        res = bl.set_brightness("+10%", sysroot=str(self.root), brightnessctl_runner=fake_bctl, allow_brightnessctl=True)
        if os.geteuid() != 0:
            self.assertTrue(res.ok and res.confirmed)
            self.assertEqual(seen, [("intel_backlight", "600")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
