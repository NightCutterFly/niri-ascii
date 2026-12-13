#!/usr/bin/env python3
"""
Изолированные mock-тесты для 8-состояний FSM питания dGPU (config/theme-hub/gpu_power_fsm.py).

Покрывает все 12 обязательных сценариев:
  1. Свободная NVIDIA (AVAILABLE -> PCI_DEVICE_REMOVED -> AVAILABLE).
  2. Занятая NVIDIA (/dev/nvidia0 -> IN_USE, отказ от отключения).
  3. Открытый render node (/dev/dri/renderD129 -> IN_USE, отказ от отключения).
  4. Занятая PCI audio function (0000:01:00.1 -> IN_USE, отказ от отключения).
  5. Отсутствующий драйвер (DRIVER_DETACHED / modinfo fail).
  6. Ошибка rmmod/modprobe -r (безопасный откат, PCI не удаляется).
  7. Ошибка PCI remove (восстановление через rescan + modprobe).
  8. Ошибка повторного подключения (ERROR_RECOVERY_REQUIRED).
  9. Сбой восстановления (ERROR_RECOVERY_REQUIRED).
 10. Отсутствующая NVIDIA (iGPU-only).
 11. AMD + NVIDIA hybrid (только NVIDIA функции, AMD не трогается).
 12. Intel + NVIDIA hybrid (только NVIDIA функции, Intel не трогается).
  + Проверка разграничения RUNTIME_SUSPENDED и ACPI_DISABLED (ASUS dgpu_disable).
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "config" / "theme-hub"))

import gpu_power_fsm as fsm  # noqa: E402


class MockSystem:
    def __init__(self, root: Path, igpu: str = "amd", with_nvidia: bool = True, runtime_status: str = "active") -> None:
        self.root = root
        self.igpu = igpu
        self.with_nvidia = with_nvidia
        self.loaded = set(fsm.NV_MODULES) if with_nvidia else set()
        self.driver_loadable = True
        self.fail_unload_mod: str | None = None
        self.fail_load_mod: str | None = None
        self.rescan_restores_nv = True
        self._build_fs(runtime_status)

    def _build_fs(self, runtime_status: str) -> None:
        (self.root / "sys/bus/pci/devices").mkdir(parents=True)
        (self.root / "sys/bus/pci/rescan").write_text("")
        (self.root / "dev/dri/by-path").mkdir(parents=True)
        (self.root / "dev/snd").mkdir(parents=True)
        (self.root / "proc").mkdir(parents=True)

        # iGPU (AMD or Intel)
        if self.igpu == "amd":
            igpu_bdf, vnd, dev_id = "0000:05:00.0", "0x1002", "0x1681"
        else:
            igpu_bdf, vnd, dev_id = "0000:00:02.0", "0x8086", "0x7d51"
        id_dir = self.root / "sys/bus/pci/devices" / igpu_bdf
        (id_dir / "drm/card1").mkdir(parents=True)
        (id_dir / "drm/renderD128").mkdir(parents=True)
        (id_dir / "vendor").write_text(vnd + "\n")
        (id_dir / "device").write_text(dev_id + "\n")
        (id_dir / "class").write_text("0x030000\n")
        (self.root / "dev/dri/card1").write_text("")
        (self.root / "dev/dri/renderD128").write_text("")
        os.symlink("../card1", self.root / f"dev/dri/by-path/pci-{igpu_bdf}-card")
        os.symlink("../renderD128", self.root / f"dev/dri/by-path/pci-{igpu_bdf}-render")

        if self.with_nvidia:
            self.add_nvidia_pci(runtime_status=runtime_status)
        self.sync_proc_modules()

    def add_nvidia_pci(self, runtime_status: str = "active") -> None:
        # 0000:01:00.0 VGA
        nv_vga = self.root / "sys/bus/pci/devices/0000:01:00.0"
        (nv_vga / "drm/card0").mkdir(parents=True, exist_ok=True)
        (nv_vga / "drm/renderD129").mkdir(parents=True, exist_ok=True)
        (nv_vga / "power").mkdir(parents=True, exist_ok=True)
        (nv_vga / "vendor").write_text("0x10de\n")
        (nv_vga / "device").write_text("0x25a2\n")
        (nv_vga / "class").write_text("0x030000\n")
        (nv_vga / "power/runtime_status").write_text(runtime_status + "\n")
        (nv_vga / "power/control").write_text("auto\n")
        (nv_vga / "remove").write_text("")
        (self.root / "dev/dri/card0").write_text("")
        (self.root / "dev/dri/renderD129").write_text("")
        for n in ("nvidia0", "nvidiactl", "nvidia-modeset", "nvidia-uvm"):
            (self.root / "dev" / n).write_text("")

        # 0000:01:00.1 Audio
        nv_aud = self.root / "sys/bus/pci/devices/0000:01:00.1"
        (nv_aud / "sound/card0").mkdir(parents=True, exist_ok=True)
        (nv_aud / "power").mkdir(parents=True, exist_ok=True)
        (nv_aud / "vendor").write_text("0x10de\n")
        (nv_aud / "class").write_text("0x040300\n")
        (nv_aud / "power/control").write_text("auto\n")
        (nv_aud / "remove").write_text("")
        (self.root / "dev/snd/pcmC0D3p").write_text("")

    def remove_nvidia_pci(self) -> None:
        for bdf in ("0000:01:00.0", "0000:01:00.1"):
            shutil.rmtree(self.root / "sys/bus/pci/devices" / bdf, ignore_errors=True)

    def sync_proc_modules(self) -> None:
        lines = [f"{m} 100000 0 - Live 0x0" for m in sorted(self.loaded)]
        (self.root / "proc/modules").write_text("\n".join(lines) + ("\n" if lines else ""))

    def add_proc(self, pid: int, comm: str, fds: list[str]) -> None:
        pdir = self.root / "proc" / str(pid)
        (pdir / "fd").mkdir(parents=True, exist_ok=True)
        (pdir / "comm").write_text(comm + "\n")
        (pdir / "cmdline").write_bytes(comm.encode() + b"\x00")
        for i, tgt in enumerate(fds):
            os.symlink(tgt, pdir / "fd" / str(i + 3))

    def cmd_runner(self, argv: list[str]) -> tuple[int, str, str]:
        if argv[:2] == ["modinfo", "-n"]:
            return (0, "/lib/modules/nvidia.ko", "") if self.driver_loadable else (1, "", "not found")
        if argv[:2] == ["modprobe", "-r"]:
            mod = argv[2]
            if self.fail_unload_mod == mod:
                return 1, "", f"modprobe: FATAL: Module {mod} is in use."
            self.loaded.discard(mod)
            self.sync_proc_modules()
            return 0, "", ""
        if argv[0] == "modprobe":
            mod = argv[1]
            if self.fail_load_mod == mod:
                return 1, "", f"modprobe: FATAL: Module {mod} failed to load"
            self.loaded.add(mod)
            self.sync_proc_modules()
            return 0, "", ""
        return 0, "", ""


class TestGpuPowerLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _simulate_pci_remove_effect(self, ms: MockSystem) -> None:
        # В реальном ядре запись "1" в .../remove удаляет каталог устройства из sysfs.
        # Проверяем, что remove был записан, и эмулируем удаление в sysfs через monkeypatch Path.write_text.
        pass

    def test_01_free_nvidia_disconnect_and_reconnect(self) -> None:
        ms = MockSystem(self.root, igpu="amd", with_nvidia=True)
        snap = fsm.inspect_dgpu_state(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertEqual(snap.state, fsm.GpuPowerState.AVAILABLE)

        orig_write = Path.write_text

        def fake_write(p: Path, data: str, *args, **kwargs):
            res = orig_write(p, data, *args, **kwargs)
            if p.name == "remove" and data.strip() == "1":
                shutil.rmtree(p.parent, ignore_errors=True)
            elif p.name == "rescan" and data.strip() == "1" and ms.rescan_restores_nv:
                ms.add_nvidia_pci()
            return res

        from unittest import mock
        with mock.patch.object(Path, "write_text", autospec=True, side_effect=fake_write):
            res_off = fsm.disconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
            self.assertTrue(res_off.ok)
            self.assertEqual(res_off.state, fsm.GpuPowerState.PCI_DEVICE_REMOVED)

            res_on = fsm.reconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
            self.assertTrue(res_on.ok)
            self.assertEqual(res_on.state, fsm.GpuPowerState.AVAILABLE)

    def test_02_busy_nvidia_refuses_disconnect(self) -> None:
        ms = MockSystem(self.root)
        ms.add_proc(2001, "game", ["/dev/nvidia0"])
        res = fsm.disconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertFalse(res.ok)
        self.assertEqual(res.state, fsm.GpuPowerState.IN_USE)
        self.assertTrue((self.root / "sys/bus/pci/devices/0000:01:00.0").is_dir())

    def test_03_open_render_node_refuses_disconnect(self) -> None:
        ms = MockSystem(self.root)
        ms.add_proc(5487, "swaync", ["/dev/dri/renderD129"])
        res = fsm.disconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertFalse(res.ok)
        self.assertEqual(res.state, fsm.GpuPowerState.IN_USE)

    def test_04_busy_pci_audio_function_refuses_disconnect(self) -> None:
        ms = MockSystem(self.root)
        ms.add_proc(3001, "pipewire", ["/dev/snd/pcmC0D3p"])
        snap = fsm.inspect_dgpu_state(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertTrue(snap.audio_busy)
        self.assertEqual(snap.state, fsm.GpuPowerState.IN_USE)
        res = fsm.disconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertFalse(res.ok)
        self.assertEqual(res.state, fsm.GpuPowerState.IN_USE)

    def test_05_missing_driver_detected(self) -> None:
        ms = MockSystem(self.root)
        ms.loaded.clear()
        ms.sync_proc_modules()
        snap = fsm.inspect_dgpu_state(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertEqual(snap.state, fsm.GpuPowerState.DRIVER_DETACHED)

        # Also test loaded module but missing on disk (kernel upgraded without reboot)
        ms.loaded = set(fsm.NV_MODULES)
        ms.sync_proc_modules()
        ms.driver_loadable = False
        res = fsm.disconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertFalse(res.ok)
        self.assertIn("reboot required", res.message)

    def test_06_rmmod_failure_recovers_driver(self) -> None:
        ms = MockSystem(self.root)
        ms.fail_unload_mod = "nvidia_drm"
        res = fsm.disconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertFalse(res.ok)
        self.assertTrue(res.recovered)
        self.assertEqual(res.state, fsm.GpuPowerState.AVAILABLE)
        self.assertTrue((self.root / "sys/bus/pci/devices/0000:01:00.0").is_dir())

    def test_07_pci_remove_failure_recovers(self) -> None:
        ms = MockSystem(self.root)
        orig_write = Path.write_text

        def fail_remove(p: Path, data: str, *args, **kwargs):
            if p.name == "remove":
                raise OSError("Device or resource busy")
            return orig_write(p, data, *args, **kwargs)

        from unittest import mock
        with mock.patch.object(Path, "write_text", autospec=True, side_effect=fail_remove):
            res = fsm.disconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertFalse(res.ok)
        self.assertTrue(res.recovered)
        self.assertEqual(res.state, fsm.GpuPowerState.AVAILABLE)

    def test_08_reconnect_failure_sets_error_recovery_required(self) -> None:
        ms = MockSystem(self.root, with_nvidia=False)
        ms.rescan_restores_nv = False
        res = fsm.reconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertFalse(res.ok)
        self.assertEqual(res.state, fsm.GpuPowerState.ERROR_RECOVERY_REQUIRED)

    def test_09_recovery_failure_sets_error_recovery_required(self) -> None:
        ms = MockSystem(self.root)
        ms.fail_unload_mod = "nvidia_drm"
        ms.fail_load_mod = "nvidia"
        res = fsm.disconnect_dgpu(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertFalse(res.ok)
        self.assertFalse(res.recovered)
        self.assertEqual(res.state, fsm.GpuPowerState.ERROR_RECOVERY_REQUIRED)

    def test_10_missing_nvidia_igpu_only(self) -> None:
        ms = MockSystem(self.root, igpu="intel", with_nvidia=False)
        snap = fsm.inspect_dgpu_state(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertFalse(snap.has_nvidia_pci)
        self.assertEqual(snap.igpu_vendor, "intel")
        self.assertEqual(snap.state, fsm.GpuPowerState.PCI_DEVICE_REMOVED)

    def test_11_amd_plus_nvidia_hybrid_isolation(self) -> None:
        ms = MockSystem(self.root, igpu="amd", with_nvidia=True)
        ms.add_proc(100, "niri", ["/dev/dri/renderD128"])  # AMD only!
        snap = fsm.inspect_dgpu_state(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertEqual(snap.igpu_vendor, "amd")
        self.assertEqual(snap.dgpu_bdf, "0000:01:00.0")
        self.assertEqual(snap.pci_functions, ["0000:01:00.0", "0000:01:00.1"])
        self.assertEqual(snap.state, fsm.GpuPowerState.AVAILABLE)

    def test_12_intel_plus_nvidia_hybrid_isolation(self) -> None:
        ms = MockSystem(self.root, igpu="intel", with_nvidia=True)
        ms.add_proc(101, "niri", ["/dev/dri/renderD128"])  # Intel only!
        snap = fsm.inspect_dgpu_state(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertEqual(snap.igpu_vendor, "intel")
        self.assertEqual(snap.dgpu_bdf, "0000:01:00.0")
        self.assertEqual(snap.state, fsm.GpuPowerState.AVAILABLE)

    def test_13_runtime_suspended_and_asus_acpi_disabled_distinct(self) -> None:
        ms = MockSystem(self.root, igpu="amd", with_nvidia=True, runtime_status="suspended")
        nv_proc = self.root / "proc/driver/nvidia/gpus/0000:01:00.0"
        nv_proc.mkdir(parents=True)
        (nv_proc / "power").write_text("Runtime D3 status:          Enabled (fine-grained)\nVideo Memory:               Active\n")
        snap_d3 = fsm.inspect_dgpu_state(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertEqual(snap_d3.state, fsm.GpuPowerState.RUNTIME_SUSPENDED)
        self.assertEqual(snap_d3.nvidia_rtd3_status, "Enabled (fine-grained)")
        self.assertEqual(snap_d3.nvidia_vram_status, "Active")

        # ASUS ACPI dgpu_disable=1
        ms.remove_nvidia_pci()
        asus_p = self.root / "sys/devices/platform/asus-nb-wmi"
        asus_p.mkdir(parents=True)
        (asus_p / "dgpu_disable").write_text("1\n")
        snap_acpi = fsm.inspect_dgpu_state(sysroot=str(self.root), cmd_runner=ms.cmd_runner)
        self.assertEqual(snap_acpi.state, fsm.GpuPowerState.ACPI_DISABLED)


if __name__ == "__main__":
    unittest.main(verbosity=2)
