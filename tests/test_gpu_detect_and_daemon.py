#!/usr/bin/env python3
"""Regression tests for gpu_detect.py and gpu-switch-daemon.py."""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

THEME_HUB_DIR = Path(__file__).resolve().parent.parent / "config" / "theme-hub"
sys.path.insert(0, str(THEME_HUB_DIR))

import gpu_detect
import gpu_handles


def _load_switch_daemon():
    spec = importlib.util.spec_from_file_location(
        "gpu_switch_daemon", THEME_HUB_DIR / "gpu-switch-daemon.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


gsd = _load_switch_daemon()


class TestGpuDetect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pci = self.root / "sys/bus/pci/devices"
        self.pci.mkdir(parents=True)
        self.cache_path = self.root / "gpu-hw.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _add_pci_gpu(self, bdf: str, vendor: str, cls: str = "0x030000", boot_vga: str = "0"):
        d = self.pci / bdf
        d.mkdir(parents=True, exist_ok=True)
        (d / "vendor").write_text(vendor + "\n")
        (d / "class").write_text(cls + "\n")
        (d / "boot_vga").write_text(boot_vga + "\n")

    def _run_detect(self, mid: str = "machine-a", lspci_names: dict | None = None, use_cache: bool = True):
        lspci_names = lspci_names or {}

        def fake_glob(pattern: str):
            if pattern == "/sys/bus/pci/devices/*":
                return sorted(str(p) for p in self.pci.iterdir())
            return []

        def fake_lspci(bdf: str, vendor: str) -> str:
            return lspci_names.get(bdf, f"{vendor.upper()} {bdf}")

        with (
            mock.patch.object(gpu_detect, "HW_CACHE_PATH", self.cache_path),
            mock.patch.object(gpu_detect, "get_machine_id", return_value=mid),
            mock.patch.object(gpu_detect.glob, "glob", side_effect=fake_glob),
            mock.patch.object(gpu_detect, "_lspci_name", side_effect=fake_lspci),
        ):
            return gpu_detect.detect_gpus(use_cache=use_cache)

    def test_hybrid_amd_igpu_and_nvidia_dgpu(self):
        self._add_pci_gpu("0000:01:00.0", "0x10de", "0x030000", "0")
        self._add_pci_gpu("0000:05:00.0", "0x1002", "0x030000", "1")
        res = self._run_detect(
            lspci_names={
                "0000:01:00.0": "NVIDIA GeForce RTX 3050 Mobile",
                "0000:05:00.0": "AMD Radeon 680M",
            }
        )
        self.assertTrue(res["has_dgpu"])
        self.assertTrue(res["dgpu_on_bus"])
        self.assertEqual(res["dgpu_vendor"], "nvidia")
        self.assertEqual(res["dgpu_bdf"], "0000:01:00.0")
        self.assertEqual(res["dgpu_short"], "NVIDIA RTX 3050")
        self.assertEqual(res["igpu_vendor"], "amd")
        self.assertEqual(res["igpu_bdf"], "0000:05:00.0")

    def test_hybrid_intel_igpu_and_nvidia_dgpu(self):
        self._add_pci_gpu("0000:00:02.0", "0x8086", "0x030000", "1")
        self._add_pci_gpu("0000:01:00.0", "0x10de", "0x030200", "0")
        res = self._run_detect()
        self.assertTrue(res["has_dgpu"])
        self.assertEqual(res["igpu_vendor"], "intel")
        self.assertEqual(res["dgpu_vendor"], "nvidia")

    def test_hybrid_intel_and_amd_uses_boot_vga(self):
        self._add_pci_gpu("0000:00:02.0", "0x8086", "0x030000", "1")
        self._add_pci_gpu("0000:03:00.0", "0x1002", "0x030000", "0")
        res = self._run_detect()
        self.assertTrue(res["has_dgpu"])
        self.assertEqual(res["igpu_vendor"], "intel")
        self.assertEqual(res["dgpu_vendor"], "amd")

    def test_igpu_only_intel_and_unknown_vendor(self):
        self._add_pci_gpu("0000:00:02.0", "0x8086", "0x030000", "1")
        res = self._run_detect()
        self.assertFalse(res["has_dgpu"])
        self.assertFalse(res["dgpu_on_bus"])
        self.assertEqual(res["igpu_vendor"], "intel")

        # Unknown vendor ID (e.g. VirtIO 0x1af4) preserves raw hex vendor string cleanly
        for p in list(self.pci.iterdir()):
            for f in p.iterdir():
                f.unlink()
            p.rmdir()
        self._add_pci_gpu("0000:00:01.0", "0x1af4", "0x030000", "1")
        res_unk = self._run_detect(mid="machine-vm", use_cache=False)
        self.assertFalse(res_unk["has_dgpu"])
        self.assertEqual(res_unk["igpu_vendor"], "0x1af4")

    def test_cached_dgpu_persists_when_removed_from_bus_only_for_same_machine_id(self):
        self._add_pci_gpu("0000:01:00.0", "0x10de", "0x030000", "0")
        self._add_pci_gpu("0000:05:00.0", "0x1002", "0x030000", "1")
        first = self._run_detect(mid="machine-tuf")
        self.assertTrue(first["has_dgpu"])

        # Remove NVIDIA from PCI bus (simulated 0W sleep)
        for f in (self.pci / "0000:01:00.0").iterdir():
            f.unlink()
        (self.pci / "0000:01:00.0").rmdir()

        # Same machine-id remembers dGPU
        off_bus = self._run_detect(mid="machine-tuf")
        self.assertTrue(off_bus["has_dgpu"])
        self.assertFalse(off_bus["dgpu_on_bus"])
        self.assertEqual(off_bus["dgpu_vendor"], "nvidia")

        # Different machine-id (copied dotfiles) must NOT inherit foreign dGPU cache
        foreign = self._run_detect(mid="machine-other-igpu-only")
        self.assertFalse(foreign["has_dgpu"])
        self.assertFalse(foreign["dgpu_on_bus"])

    def test_clean_and_short_gpu_name(self):
        cleaned = gpu_detect._clean_gpu_name(
            "01:00.0 VGA compatible controller: NVIDIA Corporation GA107M [GeForce RTX 3050 Mobile / Max-Q] (rev a1)",
            "nvidia",
        )
        self.assertEqual(cleaned, "NVIDIA GeForce RTX 3050 Mobile")
        self.assertEqual(gpu_detect.short_gpu_name(cleaned, "nvidia"), "NVIDIA RTX 3050")


class TestGpuSwitchDaemon(unittest.TestCase):
    def test_identify_family_protects_system_and_bg_processes(self):
        for protected in ("niri", "eww", "kitty", "swaync", "mpvpaper"):
            self.assertIsNone(gsd._identify_family(protected, [protected]))
        self.assertIsNone(gsd._identify_family("python3", ["python3", "/home/u/.config/theme-hub/app.py"]))
        self.assertIsNone(gsd._identify_family("electron-helper", ["electron-helper", "--type=gpu-process"]))

        fam = gsd._identify_family("firefox", ["/usr/lib/firefox/firefox"])
        self.assertIsNotNone(fam)
        self.assertEqual(fam[0], "firefox")

        custom = gsd._identify_family("mygame", ["/opt/mygame/bin/game"])
        self.assertIsNotNone(custom)
        self.assertEqual(custom[0], "custom:mygame")

    def test_get_dgpu_holder_apps_groups_user_apps_and_filters_root_and_protected(self):
        my_uid = os.getuid()
        fake_res = gpu_handles.GpuHoldersResult(
            gpu_bdfs=["0000:01:00.0"],
            devices=["/dev/nvidia0", "/dev/dri/renderD129"],
            holders=[
                gpu_handles.GpuHolder(pid=101, comm="firefox", cmdline=["/usr/lib/firefox/firefox"], uid=my_uid, devices=["/dev/dri/renderD129"]),
                gpu_handles.GpuHolder(pid=102, comm="Web Content", cmdline=["/usr/lib/firefox/firefox", "-contentproc"], uid=my_uid, devices=["/dev/nvidia0"]),
                gpu_handles.GpuHolder(pid=103, comm="swaync", cmdline=["swaync"], uid=my_uid, devices=["/dev/dri/renderD129"]),
                gpu_handles.GpuHolder(pid=104, comm="rootproc", cmdline=["/usr/bin/rootproc"], uid=0 if my_uid != 0 else 65534, devices=["/dev/nvidia0"]),
                gpu_handles.GpuHolder(pid=105, comm="niri", cmdline=["niri"], uid=my_uid, devices=["/dev/dri/renderD129"]),
            ],
            complete=True,
            errors=[],
        )
        with mock.patch.object(gsd.gpu_handles, "find_gpu_holders", return_value=fake_res):
            apps = gsd.get_dgpu_holder_apps()
        self.assertEqual(set(apps.keys()), {"firefox"})
        self.assertEqual(sorted(apps["firefox"]["pids"]), [101, 102])

    def test_ac_online_reads_mains_supply(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            usb = root / "ucsi-source-psy"
            usb.mkdir()
            (usb / "type").write_text("USB\n")
            (usb / "online").write_text("0\n")
            ac = root / "ADP0"
            ac.mkdir()
            (ac / "type").write_text("Mains\n")
            (ac / "online").write_text("1\n")
            with mock.patch.object(gsd.glob, "glob", return_value=[str(usb), str(ac)]):
                self.assertEqual(gsd.ac_online(), 1)
            (ac / "online").write_text("0\n")
            with mock.patch.object(gsd.glob, "glob", return_value=[str(usb), str(ac)]):
                self.assertEqual(gsd.ac_online(), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
