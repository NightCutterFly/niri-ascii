#!/usr/bin/env python3
"""
Mock-тесты для единого модуля обнаружения GPU handles (config/theme-hub/gpu_handles.py).

Покрывает все 8 обязательных сценариев:
  1. NVIDIA используется через /dev/nvidia0.
  2. NVIDIA используется только через /dev/dri/renderD129.
  3. AMD GPU используется через собственный render node (/dev/dri/renderD128).
  4. Процесс работает от root (UID 0).
  5. Процесс завершился во время проверки (исчезает между listdir и чтением).
  6. Недостаточно прав для получения информации (PermissionError / ошибка fuser -> status='incomplete').
  7. Одновременно используются две видеокарты (AMD + NVIDIA) — строгая изоляция по PCI BDF.
  8. Процесс использует сразу несколько устройств одной GPU (renderD129, nvidia0, nvidiactl, nvidia-modeset).
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "config" / "theme-hub"))

import gpu_handles  # noqa: E402


def _create_mock_sysroot(root: Path) -> None:
    """Создаёт mock-дерево с гибридной графикой: AMD (0000:05:00.0) + NVIDIA (0000:01:00.0)."""
    # PCI NVIDIA: 0000:01:00.0 -> card0, renderD129
    nv_pci = root / "sys/bus/pci/devices/0000:01:00.0"
    (nv_pci / "drm/card0").mkdir(parents=True)
    (nv_pci / "drm/renderD129").mkdir(parents=True)
    (nv_pci / "vendor").write_text("0x10de\n")
    (nv_pci / "class").write_text("0x030000\n")

    # PCI AMD: 0000:05:00.0 -> card1, renderD128
    amd_pci = root / "sys/bus/pci/devices/0000:05:00.0"
    (amd_pci / "drm/card1").mkdir(parents=True)
    (amd_pci / "drm/renderD128").mkdir(parents=True)
    (amd_pci / "vendor").write_text("0x1002\n")
    (amd_pci / "class").write_text("0x030000\n")

    # /dev/dri nodes & by-path symlinks
    dri = root / "dev/dri"
    by_path = dri / "by-path"
    by_path.mkdir(parents=True)
    for name in ("card0", "card1", "renderD128", "renderD129"):
        (dri / name).write_text("")
    os.symlink("../card0", by_path / "pci-0000:01:00.0-card")
    os.symlink("../renderD129", by_path / "pci-0000:01:00.0-render")
    os.symlink("../card1", by_path / "pci-0000:05:00.0-card")
    os.symlink("../renderD128", by_path / "pci-0000:05:00.0-render")

    # /dev/nvidia* char devices
    for name in ("nvidia0", "nvidiactl", "nvidia-modeset", "nvidia-uvm"):
        (root / "dev" / name).write_text("")

    (root / "proc").mkdir(parents=True)


def _add_mock_proc(root: Path, pid: int, comm: str, argv: list[str], fds: list[str]) -> Path:
    pdir = root / "proc" / str(pid)
    fd_dir = pdir / "fd"
    fd_dir.mkdir(parents=True)
    (pdir / "comm").write_text(comm + "\n")
    (pdir / "cmdline").write_bytes(b"\x00".join(a.encode() for a in argv) + b"\x00")
    for idx, target in enumerate(fds):
        os.symlink(target, fd_dir / str(idx + 3))
    return pdir


class TestGpuHandles(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _create_mock_sysroot(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_1_nvidia_via_dev_nvidia0(self) -> None:
        _add_mock_proc(self.root, 1001, "game-bin", ["/usr/bin/game-bin"], ["/dev/nvidia0"])
        res = gpu_handles.find_gpu_holders(vendor="nvidia", sysroot=str(self.root), use_fuser=False)
        self.assertEqual(res.status, "busy")
        self.assertTrue(res.complete)
        self.assertEqual([h.pid for h in res.holders], [1001])
        self.assertEqual(res.holders[0].comm, "game-bin")

    def test_2_nvidia_only_via_renderD129(self) -> None:
        _add_mock_proc(self.root, 1002, "swaync", ["/usr/bin/swaync"], ["/dev/dri/renderD129"])
        res = gpu_handles.find_gpu_holders(vendor="nvidia", sysroot=str(self.root), use_fuser=False)
        self.assertEqual(res.status, "busy")
        self.assertEqual([h.pid for h in res.holders], [1002])
        self.assertIn(f"{self.root}/dev/dri/renderD129", res.holders[0].devices)

    def test_3_amd_via_own_render_node(self) -> None:
        _add_mock_proc(self.root, 1003, "niri", ["/usr/bin/niri"], ["/dev/dri/renderD128"])
        res_amd = gpu_handles.find_gpu_holders(vendor="amd", sysroot=str(self.root), use_fuser=False)
        res_nv = gpu_handles.find_gpu_holders(vendor="nvidia", sysroot=str(self.root), use_fuser=False)
        self.assertEqual(res_amd.status, "busy")
        self.assertEqual([h.pid for h in res_amd.holders], [1003])
        self.assertEqual(res_nv.status, "free")
        self.assertEqual(res_nv.holders, [])

    def test_4_root_process_uid_0(self) -> None:
        _add_mock_proc(self.root, 774, "cardwired", ["/usr/bin/cardwired"], ["/dev/dri/card0"])
        orig_stat = Path.stat

        def fake_stat(p: Path, *args, **kwargs):
            st = orig_stat(p, *args, **kwargs)
            if p == self.root / "proc" / "774":
                return mock.Mock(st_uid=0, st_rdev=st.st_rdev)
            return st

        with mock.patch.object(Path, "stat", autospec=True, side_effect=fake_stat):
            res = gpu_handles.find_gpu_holders(vendor="nvidia", sysroot=str(self.root), use_fuser=False)
        self.assertEqual(res.status, "busy")
        self.assertEqual(len(res.holders), 1)
        self.assertEqual(res.holders[0].pid, 774)
        self.assertEqual(res.holders[0].uid, 0)
        self.assertEqual(res.holders[0].comm, "cardwired")

    def test_5_process_exits_during_scan(self) -> None:
        _add_mock_proc(self.root, 2001, "ephemeral", ["/bin/ephemeral"], ["/dev/nvidia0"])
        orig_listdir = os.listdir

        def vanishing_listdir(path):
            if str(path).endswith("/proc/2001/fd"):
                raise FileNotFoundError("process exited")
            return orig_listdir(path)

        with mock.patch("os.listdir", side_effect=vanishing_listdir):
            res = gpu_handles.find_gpu_holders(vendor="nvidia", sysroot=str(self.root), use_fuser=False)
        self.assertTrue(res.complete)
        self.assertEqual(res.status, "free")
        self.assertEqual(res.holders, [])

    def test_6_insufficient_permissions_never_reports_free(self) -> None:
        _add_mock_proc(self.root, 3001, "root-daemon", ["/usr/bin/root-daemon"], ["/dev/nvidia0"])
        orig_listdir = os.listdir

        def denied_listdir(path):
            if str(path).endswith("/proc/3001/fd"):
                raise PermissionError("Permission denied")
            return orig_listdir(path)

        def failing_fuser(_nodes):
            return 2, "", "fuser: permission denied"

        with mock.patch("os.listdir", side_effect=denied_listdir):
            res = gpu_handles.find_gpu_holders(
                vendor="nvidia",
                sysroot=str(self.root),
                fuser_runner=failing_fuser,
                use_fuser=True,
            )
        self.assertFalse(res.complete)
        self.assertEqual(res.status, "incomplete")
        self.assertNotEqual(res.status, "free")
        self.assertEqual(res.unreadable_pids, 1)
        self.assertTrue(res.errors)

    def test_7_two_gpus_used_simultaneously(self) -> None:
        _add_mock_proc(self.root, 4001, "niri", ["/usr/bin/niri"], ["/dev/dri/card1", "/dev/dri/renderD128"])
        _add_mock_proc(self.root, 4002, "blender", ["/usr/bin/blender"], ["/dev/dri/renderD129", "/dev/nvidia0"])

        res_amd = gpu_handles.find_gpu_holders(pci_bdf="0000:05:00.0", vendor=None, sysroot=str(self.root), use_fuser=False)
        res_nv = gpu_handles.find_gpu_holders(pci_bdf="0000:01:00.0", vendor=None, sysroot=str(self.root), use_fuser=False)

        self.assertEqual([h.pid for h in res_amd.holders], [4001])
        self.assertEqual([h.pid for h in res_nv.holders], [4002])

    def test_8_single_process_multiple_devices_same_gpu(self) -> None:
        _add_mock_proc(
            self.root,
            5487,
            "swaync",
            ["/usr/bin/swaync"],
            ["/dev/dri/renderD129", "/dev/nvidia0", "/dev/nvidiactl", "/dev/nvidia-modeset"],
        )
        res = gpu_handles.find_gpu_holders(vendor="nvidia", sysroot=str(self.root), use_fuser=False)
        self.assertEqual(res.status, "busy")
        self.assertEqual(len(res.holders), 1)
        self.assertEqual(res.holders[0].pid, 5487)
        self.assertEqual(len(res.holders[0].devices), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
