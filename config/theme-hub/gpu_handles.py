#!/usr/bin/env python3
"""
Единый модуль обнаружения процессов, удерживающих конкретную видеокарту (GPU)
по PCI BDF / vendor, включая её DRM-узлы (/dev/dri/card*, /dev/dri/renderD*)
и character-устройства NVIDIA (/dev/nvidia*).

Используется совместно:
  - GPU Manager UI (gpu_page.py)
  - gpu-switch-daemon.py
  - gpu-power-state.sh (через CLI: --vendor nvidia --pids / --json)

Гарантии:
  - Никогда не делает вывод «GPU свободна», если проверка была неполной
    (ошибка прав доступа к /proc/<pid>/fd или ошибка fuser).
  - Корректно различает устройства разных GPU (например, AMD renderD128 vs NVIDIA renderD129).
  - Устойчив к процессам, завершающимся во время сканирования.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import glob
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Callable


VENDOR_ALIASES = {
    "nvidia": "0x10de",
    "0x10de": "0x10de",
    "amd": "0x1002",
    "0x1002": "0x1002",
    "intel": "0x8086",
    "0x8086": "0x8086",
}


@dataclass
class GpuHolder:
    pid: int
    uid: int
    comm: str
    cmdline: list[str]
    devices: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "pid": self.pid,
            "uid": self.uid,
            "comm": self.comm,
            "cmdline": self.cmdline,
            "devices": self.devices,
        }


@dataclass
class GpuHoldersResult:
    gpu_bdfs: list[str] = field(default_factory=list)
    devices: list[str] = field(default_factory=list)
    holders: list[GpuHolder] = field(default_factory=list)
    complete: bool = True
    unreadable_pids: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.holders:
            return "busy"
        if not self.complete:
            return "incomplete"
        return "free"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "complete": self.complete,
            "gpu_bdfs": self.gpu_bdfs,
            "devices": self.devices,
            "holders": [h.to_dict() for h in self.holders],
            "unreadable_pids": self.unreadable_pids,
            "errors": self.errors,
        }


def _norm_vendor(vendor: str | None) -> str | None:
    if not vendor:
        return None
    return VENDOR_ALIASES.get(vendor.strip().lower(), vendor.strip().lower())


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _resolve_nvidia_minor(bdf: str, sysroot: str = "") -> int | None:
    info_path = Path(f"{sysroot}/proc/driver/nvidia/gpus/{bdf}/information")
    txt = _read_text(info_path)
    if not txt:
        return None
    m = re.search(r"Device Minor:\s*(\d+)", txt)
    return int(m.group(1)) if m else None


def discover_gpu_devices(
    pci_bdf: str | None = None,
    vendor: str | None = None,
    sysroot: str = "",
) -> tuple[list[str], list[str]]:
    """
    Возвращает (matched_bdfs, device_paths) для конкретной GPU по pci_bdf и/или vendor.
    Учитывает только DRM-узлы (card*, renderD*), привязанные к найденным PCI BDF,
    плюс NVIDIA character-устройства (/dev/nvidia*) для NVIDIA GPU.
    """
    want_vendor = _norm_vendor(vendor)
    want_bdf = pci_bdf.strip().lower() if pci_bdf else None

    pci_root = Path(f"{sysroot}/sys/bus/pci/devices")
    dri_root = Path(f"{sysroot}/dev/dri")
    matched_bdfs: list[str] = []
    nvidia_bdfs: list[str] = []
    all_nvidia_bdfs: list[str] = []
    devices: set[str] = set()

    if pci_root.is_dir():
        for dev_dir in sorted(pci_root.iterdir()):
            bdf = dev_dir.name
            cls = _read_text(dev_dir / "class").lower()
            if not cls.startswith("0x03"):
                continue
            vnd = _read_text(dev_dir / "vendor").lower()
            if vnd == "0x10de":
                all_nvidia_bdfs.append(bdf)
            if want_bdf and bdf.lower() != want_bdf:
                continue
            if want_vendor and vnd != want_vendor:
                continue

            matched_bdfs.append(bdf)
            if vnd == "0x10de":
                nvidia_bdfs.append(bdf)

            # 1. DRM-узлы из /sys/bus/pci/devices/<bdf>/drm/{card*,renderD*}
            drm_dir = dev_dir / "drm"
            if drm_dir.is_dir():
                for entry in sorted(drm_dir.iterdir()):
                    name = entry.name
                    if name.startswith(("card", "renderD")):
                        node = dri_root / name
                        if node.exists():
                            devices.add(str(node))

            # 2. DRM-узлы через /dev/dri/by-path/pci-<bdf>-{card,render}
            by_path = dri_root / "by-path"
            for suf in ("card", "render"):
                link = by_path / f"pci-{bdf}-{suf}"
                if link.exists():
                    try:
                        devices.add(str(link.resolve()))
                    except OSError:
                        devices.add(str(link))

    # 3. NVIDIA character devices (/dev/nvidia*)
    if nvidia_bdfs or (want_vendor == "0x10de" and not want_bdf):
        dev_root = Path(f"{sysroot}/dev")
        if dev_root.is_dir():
            # Определяем конкретные миноры, если в системе несколько NVIDIA GPU
            specific_minors: set[int] = set()
            if want_bdf and len(all_nvidia_bdfs) > 1:
                for bdf in nvidia_bdfs:
                    minor = _resolve_nvidia_minor(bdf, sysroot=sysroot)
                    if minor is not None:
                        specific_minors.add(minor)

            for p_str in sorted(glob.glob(f"{sysroot}/dev/nvidia*")):
                p = Path(p_str)
                if p.is_dir():
                    continue
                if specific_minors and re.fullmatch(r"nvidia\d+", p.name):
                    idx = int(p.name[len("nvidia"):])
                    if idx not in specific_minors:
                        continue
                devices.add(str(p))

    return matched_bdfs, sorted(devices)


def _read_proc_meta(pid: int, proc_root: Path) -> tuple[str, list[str], int] | None:
    pdir = proc_root / str(pid)
    try:
        uid = pdir.stat().st_uid
        comm = (pdir / "comm").read_text(encoding="utf-8", errors="ignore").strip()
        raw = (pdir / "cmdline").read_bytes()
        argv = [a.decode("utf-8", errors="ignore") for a in raw.split(b"\x00") if a]
        return comm or "?", argv, uid
    except (FileNotFoundError, ProcessLookupError, OSError):
        return None


def _default_fuser_runner(nodes: list[str], timeout: float = 2.0) -> tuple[int, str, str]:
    fuser_bin = shutil.which("fuser")
    if not fuser_bin:
        return 127, "", "fuser not found"
    try:
        r = subprocess.run(
            [fuser_bin, *nodes],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "fuser timed out"
    except OSError as exc:
        return 126, "", str(exc)


def _normalize_target_path(path_str: str, sysroot: str) -> str:
    # Убираем суффикс " (deleted)" и нормализуем с учётом sysroot
    s = path_str
    if s.endswith(" (deleted)"):
        s = s[: -len(" (deleted)")]
    if sysroot and s.startswith(sysroot):
        return s
    if sysroot and s.startswith("/dev/"):
        return f"{sysroot}{s}"
    return s


def find_gpu_holders(
    pci_bdf: str | None = None,
    vendor: str | None = "nvidia",
    sysroot: str = "",
    proc_root: str | Path | None = None,
    fuser_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    use_fuser: bool = True,
) -> GpuHoldersResult:
    """
    Обнаруживает все процессы, удерживающие устройства указанной GPU.
    """
    bdfs, devices = discover_gpu_devices(pci_bdf=pci_bdf, vendor=vendor, sysroot=sysroot)
    result = GpuHoldersResult(gpu_bdfs=bdfs, devices=devices)
    if not devices:
        return result

    device_set: set[str] = set()
    device_rdevs: dict[int, str] = {}
    for d in devices:
        device_set.add(d)
        if sysroot and d.startswith(sysroot):
            device_set.add(d[len(sysroot):])
        try:
            st = os.stat(d)
            if st.st_rdev:
                device_rdevs[st.st_rdev] = d
        except OSError:
            pass

    proot = Path(proc_root) if proc_root is not None else Path(f"{sysroot}/proc")
    pid_to_devices: dict[int, set[str]] = {}
    my_pid = os.getpid()

    # 1. Сканирование /proc/<pid>/fd (работает точно с привязкой к конкретным устройствам)
    if proot.is_dir():
        try:
            entries = list(proot.iterdir())
        except OSError as exc:
            result.complete = False
            result.errors.append(f"cannot list {proot}: {exc}")
            entries = []

        for pdir in entries:
            if not pdir.name.isdigit():
                continue
            pid = int(pdir.name)
            if pid == my_pid and proc_root is None and not sysroot:
                continue
            fd_dir = pdir / "fd"
            try:
                fd_names = os.listdir(fd_dir)
            except PermissionError:
                result.unreadable_pids += 1
                result.complete = False
                continue
            except (FileNotFoundError, ProcessLookupError, NotADirectoryError):
                # Процесс завершился во время проверки — не ошибка
                continue
            except OSError as exc:
                result.complete = False
                result.errors.append(f"fd scan error pid {pid}: {exc}")
                continue

            matched_for_pid: set[str] = set()
            for fd_name in fd_names:
                fd_path = fd_dir / fd_name
                try:
                    target = os.readlink(fd_path)
                except (FileNotFoundError, ProcessLookupError):
                    continue
                except PermissionError:
                    result.unreadable_pids += 1
                    result.complete = False
                    continue
                except OSError:
                    continue

                norm = _normalize_target_path(target, sysroot)
                if norm in device_set:
                    matched_for_pid.add(norm)
                elif target in device_set:
                    matched_for_pid.add(target)
                elif device_rdevs:
                    try:
                        rdev = os.stat(fd_path).st_rdev
                        if rdev in device_rdevs:
                            matched_for_pid.add(device_rdevs[rdev])
                    except OSError:
                        pass

            if matched_for_pid:
                pid_to_devices.setdefault(pid, set()).update(matched_for_pid)

    # 2. Дополнение / проверка через fuser (если разрешено)
    if use_fuser:
        runner = fuser_runner or _default_fuser_runner
        rc, out, err = runner(devices)
        err_clean = err.strip()
        if rc == 0:
            for tok in re.findall(r"\b\d+\b", out):
                pid = int(tok)
                if pid == my_pid and proc_root is None and not sysroot:
                    continue
                pid_to_devices.setdefault(pid, set())
        elif rc == 1 and not err_clean:
            # Стандартный код возврата fuser, когда процессов нет
            pass
        else:
            # Ошибка запуска fuser / права / таймаут — НЕ считать GPU свободной!
            result.complete = False
            result.errors.append(f"fuser failed (rc={rc}): {err_clean or 'unknown error'}")

    # 3. Сборка метаданных процессов (устойчиво к завершению процесса во время чтения)
    holders: list[GpuHolder] = []
    for pid in sorted(pid_to_devices):
        meta = _read_proc_meta(pid, proot)
        if meta is None:
            # Процесс завершился между сканированием fd/fuser и чтением /proc/<pid>
            continue
        comm, argv, uid = meta
        holders.append(
            GpuHolder(
                pid=pid,
                uid=uid,
                comm=comm,
                cmdline=argv,
                devices=sorted(pid_to_devices[pid]),
            )
        )
    result.holders = holders
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Detect processes holding a specific GPU (PCI BDF / vendor).")
    ap.add_argument("--bdf", default=None, help="PCI BDF, e.g. 0000:01:00.0")
    ap.add_argument("--vendor", default="nvidia", help="GPU vendor (nvidia/amd/intel or hex 0x10de)")
    ap.add_argument("--sysroot", default="", help="Optional sysroot prefix for testing")
    ap.add_argument("--no-fuser", action="store_true", help="Disable fuser fallback")
    ap.add_argument("--pids", action="store_true", help="Print holding PIDs (one per line)")
    ap.add_argument("--json", action="store_true", help="Output full JSON report")
    args = ap.parse_args(argv)

    res = find_gpu_holders(
        pci_bdf=args.bdf,
        vendor=None if args.bdf else args.vendor,
        sysroot=args.sysroot,
        use_fuser=not args.no_fuser,
    )
    if args.pids:
        for h in res.holders:
            print(h.pid)
        return 0 if (res.holders or res.complete) else 3
    print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    return 0 if (res.holders or res.complete) else 3


if __name__ == "__main__":
    raise SystemExit(main())
