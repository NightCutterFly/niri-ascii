#!/usr/bin/env python3
"""
Единая конечная машина состояний (FSM) питания дискретной NVIDIA dGPU.

Чётко различает 8 состояний и НЕ смешивает Runtime D3, выгрузку драйвера,
PCI remove и ASUS ACPI dgpu_disable:
  - AVAILABLE                 — карта на шине, драйвер загружен, активна, свободна
  - IN_USE                    — карта занята процессами (DRM/NVIDIA/audio) или проверка неполная
  - PREPARING_FOR_SUSPEND     — переходное состояние проверки перед отключением
  - RUNTIME_SUSPENDED         — карта на шине в Runtime PM D3 (suspended)
  - DRIVER_DETACHED           — карта на шине, модули nvidia выгружены
  - PCI_DEVICE_REMOVED        — карта снята с шины PCI (0 Вт)
  - ACPI_DISABLED             — отключена через ASUS ACPI dgpu_disable (требует ребута)
  - ERROR_RECOVERY_REQUIRED   — сбой отключения/подключения или восстановления
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gpu_handles  # noqa: E402


class GpuPowerState(str, Enum):
    AVAILABLE = "Available"
    IN_USE = "In Use"
    PREPARING_FOR_SUSPEND = "Preparing for suspend"
    RUNTIME_SUSPENDED = "Runtime Suspended"
    DRIVER_DETACHED = "Driver Detached"
    PCI_DEVICE_REMOVED = "PCI Device Removed"
    ACPI_DISABLED = "ACPI Disabled"
    ERROR_RECOVERY_REQUIRED = "Error / Recovery Required"


NV_MODULES = ("nvidia", "nvidia_modeset", "nvidia_uvm", "nvidia_drm")
UNLOAD_ORDER = ("nvidia_drm", "nvidia_uvm", "nvidia_modeset", "nvidia")


@dataclass
class GpuPowerSnapshot:
    state: GpuPowerState
    has_nvidia_pci: bool = False
    dgpu_bdf: str = ""
    pci_functions: list[str] = field(default_factory=list)
    igpu_vendor: str = ""
    igpu_bdf: str = ""
    runtime_status: str = ""
    runtime_control: str = ""
    nvidia_rtd3_status: str = ""
    nvidia_vram_status: str = ""
    loaded_modules: list[str] = field(default_factory=list)
    driver_loadable: bool = False
    holders: list[dict] = field(default_factory=list)
    holders_complete: bool = True
    holders_unreadable: int = 0
    audio_busy: bool = False
    asus_dgpu_disable: int | None = None
    asusctl_available: bool = False
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "state": self.state.value,
            "has_nvidia_pci": self.has_nvidia_pci,
            "dgpu_bdf": self.dgpu_bdf,
            "pci_functions": self.pci_functions,
            "igpu_vendor": self.igpu_vendor,
            "igpu_bdf": self.igpu_bdf,
            "runtime_status": self.runtime_status,
            "runtime_control": self.runtime_control,
            "nvidia_rtd3_status": self.nvidia_rtd3_status,
            "nvidia_vram_status": self.nvidia_vram_status,
            "loaded_modules": self.loaded_modules,
            "driver_loadable": self.driver_loadable,
            "holders": self.holders,
            "holders_complete": self.holders_complete,
            "audio_busy": self.audio_busy,
            "asus_dgpu_disable": self.asus_dgpu_disable,
            "asusctl_available": self.asusctl_available,
            "errors": self.errors,
        }


@dataclass
class OperationResult:
    ok: bool
    state: GpuPowerState
    message: str
    recovered: bool = False
    errors: list[str] = field(default_factory=list)


def _read_txt(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _default_cmd_runner(argv: list[str], timeout: float = 15.0) -> tuple[int, str, str]:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout: {' '.join(argv)}"
    except OSError as exc:
        return 127, "", str(exc)


def _discover_pci_topology(sysroot: str = "") -> tuple[str, list[str], str, str]:
    """Возвращает (nv_gpu_bdf, all_nv_slot_functions, igpu_vendor, igpu_bdf)."""
    pci_root = Path(f"{sysroot}/sys/bus/pci/devices")
    nv_gpu_bdf = ""
    nv_slot_prefix = ""
    nv_funcs: list[str] = []
    igpu_vendor = ""
    igpu_bdf = ""

    if not pci_root.is_dir():
        return "", [], "", ""

    entries = sorted(pci_root.iterdir())
    for dev in entries:
        vnd = _read_txt(dev / "vendor").lower()
        cls = _read_txt(dev / "class").lower()
        if cls.startswith("0x03"):
            if vnd == "0x10de" and not nv_gpu_bdf:
                nv_gpu_bdf = dev.name
                nv_slot_prefix = dev.name.rsplit(".", 1)[0] + "."
            elif vnd == "0x1002" and not igpu_bdf:
                igpu_vendor, igpu_bdf = "amd", dev.name
            elif vnd == "0x8086" and not igpu_bdf:
                igpu_vendor, igpu_bdf = "intel", dev.name

    if nv_slot_prefix:
        for dev in entries:
            if dev.name.startswith(nv_slot_prefix):
                nv_funcs.append(dev.name)

    return nv_gpu_bdf, nv_funcs, igpu_vendor, igpu_bdf


def _check_pci_audio_busy(
    pci_functions: list[str],
    sysroot: str = "",
    proc_root: str | Path | None = None,
) -> tuple[bool, list[str]]:
    """
    Проверяет, занята ли аудио-функция видеокарты (class 0x0403*, например 0000:01:00.1).
    Ищет открытые /dev/snd/pcmC<card>* или /dev/snd/controlC<card> в /proc/<pid>/fd.
    """
    pci_root = Path(f"{sysroot}/sys/bus/pci/devices")
    snd_targets: set[str] = set()
    for bdf in pci_functions:
        dev = pci_root / bdf
        cls = _read_txt(dev / "class").lower()
        if not cls.startswith("0x0403"):
            continue
        sound_dir = dev / "sound"
        if sound_dir.is_dir():
            for card in sound_dir.iterdir():
                if card.name.startswith("card") and card.name[4:].isdigit():
                    cnum = card.name[4:]
                    snd_dir = Path(f"{sysroot}/dev/snd")
                    if snd_dir.is_dir():
                        for node in snd_dir.iterdir():
                            if f"C{cnum}" in node.name:
                                snd_targets.add(str(node))
                                if sysroot and str(node).startswith(sysroot):
                                    snd_targets.add(str(node)[len(sysroot):])

    if not snd_targets:
        return False, []

    proot = Path(proc_root) if proc_root is not None else Path(f"{sysroot}/proc")
    busy_pids: list[str] = []
    if proot.is_dir():
        for pdir in proot.iterdir():
            if not pdir.name.isdigit():
                continue
            fd_dir = pdir / "fd"
            try:
                for fn in os.listdir(fd_dir):
                    try:
                        tgt = os.readlink(fd_dir / fn)
                    except OSError:
                        continue
                    if tgt in snd_targets or (sysroot and f"{sysroot}{tgt}" in snd_targets):
                        comm = _read_txt(pdir / "comm") or "?"
                        busy_pids.append(f"{comm}({pdir.name})")
                        break
            except OSError:
                continue
    return bool(busy_pids), busy_pids


def _loaded_nv_modules(sysroot: str = "") -> list[str]:
    mod_file = Path(f"{sysroot}/proc/modules")
    txt = _read_txt(mod_file)
    loaded: list[str] = []
    for line in txt.splitlines():
        name = line.split(" ", 1)[0]
        if name in NV_MODULES:
            loaded.append(name)
    return loaded


def _read_nvidia_proc_power(bdf: str, sysroot: str = "") -> tuple[str, str]:
    """Читает Runtime D3 status и Video Memory из /proc/driver/nvidia/gpus/<bdf>/power."""
    txt = _read_txt(Path(f"{sysroot}/proc/driver/nvidia/gpus/{bdf}/power"))
    rtd3, vram = "", ""
    for line in txt.splitlines():
        if ":" not in line:
            continue
        k, v = [x.strip() for x in line.split(":", 1)]
        if k.lower() == "runtime d3 status":
            rtd3 = v
        elif k.lower() == "video memory":
            vram = v
    return rtd3, vram


def detect_asus_dgpu_disable(sysroot: str = "") -> tuple[int | None, bool]:
    """Проверяет ASUS ACPI dgpu_disable (отдельный режим, требующий перезагрузки)."""
    p = Path(f"{sysroot}/sys/devices/platform/asus-nb-wmi/dgpu_disable")
    val: int | None = None
    txt = _read_txt(p)
    if txt in ("0", "1"):
        val = int(txt)
    return val, bool(shutil.which("asusctl"))


def inspect_dgpu_state(
    sysroot: str = "",
    proc_root: str | Path | None = None,
    cmd_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    fuser_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    use_fuser: bool = False,
) -> GpuPowerSnapshot:
    """Определяет точное текущее состояние NVIDIA dGPU согласно 8-состояний FSM."""
    runner = cmd_runner or _default_cmd_runner
    nv_bdf, nv_funcs, igpu_vendor, igpu_bdf = _discover_pci_topology(sysroot=sysroot)
    loaded_mods = _loaded_nv_modules(sysroot=sysroot)
    asus_val, has_asusctl = detect_asus_dgpu_disable(sysroot=sysroot)

    rc_mi, _, _ = runner(["modinfo", "-n", "nvidia"])
    driver_loadable = (rc_mi == 0)

    snap = GpuPowerSnapshot(
        state=GpuPowerState.PCI_DEVICE_REMOVED,
        has_nvidia_pci=bool(nv_bdf),
        dgpu_bdf=nv_bdf,
        pci_functions=nv_funcs,
        igpu_vendor=igpu_vendor,
        igpu_bdf=igpu_bdf,
        loaded_modules=loaded_mods,
        driver_loadable=driver_loadable,
        asus_dgpu_disable=asus_val,
        asusctl_available=has_asusctl,
    )

    if not nv_bdf:
        if asus_val == 1:
            snap.state = GpuPowerState.ACPI_DISABLED
        else:
            snap.state = GpuPowerState.PCI_DEVICE_REMOVED
        return snap

    pci_dev = Path(f"{sysroot}/sys/bus/pci/devices/{nv_bdf}")
    snap.runtime_status = _read_txt(pci_dev / "power" / "runtime_status")
    snap.runtime_control = _read_txt(pci_dev / "power" / "control")
    snap.nvidia_rtd3_status, snap.nvidia_vram_status = _read_nvidia_proc_power(nv_bdf, sysroot=sysroot)

    if not loaded_mods:
        snap.state = GpuPowerState.DRIVER_DETACHED
        return snap

    hres = gpu_handles.find_gpu_holders(
        pci_bdf=nv_bdf,
        vendor="nvidia",
        sysroot=sysroot,
        proc_root=proc_root,
        fuser_runner=fuser_runner,
        use_fuser=use_fuser,
    )
    audio_busy, audio_holders = _check_pci_audio_busy(nv_funcs, sysroot=sysroot, proc_root=proc_root)
    snap.holders = [h.to_dict() for h in hres.holders]
    snap.holders_complete = hres.complete
    snap.holders_unreadable = hres.unreadable_pids
    snap.audio_busy = audio_busy
    snap.errors = list(hres.errors)
    if audio_holders:
        snap.errors.append(f"PCI audio function in use: {', '.join(audio_holders)}")

    if hres.holders or audio_busy or not hres.complete:
        snap.state = GpuPowerState.IN_USE
    elif snap.runtime_status == "suspended":
        snap.state = GpuPowerState.RUNTIME_SUSPENDED
    else:
        snap.state = GpuPowerState.AVAILABLE
    return snap


def disconnect_dgpu(
    sysroot: str = "",
    proc_root: str | Path | None = None,
    cmd_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    fuser_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    use_fuser: bool = False,
) -> OperationResult:
    """
    Контролируемое отключение NVIDIA dGPU:
      1) Проверяет все держатели (DRM + NVIDIA + PCI audio) и доступность драйвера.
      2) НЕ убивает пользовательские приложения и НЕ удаляет PCI при занятости.
      3) Выгружает модули без -f; при ошибке выполняет восстановление и проверяет результат.
      4) Удаляет все PCI-функции видеокарты; при ошибке пытается восстановить через rescan + modprobe.
      5) Проверяет фактическое состояние после операции.
    """
    runner = cmd_runner or _default_cmd_runner
    snap = inspect_dgpu_state(
        sysroot=sysroot, proc_root=proc_root, cmd_runner=runner, fuser_runner=fuser_runner, use_fuser=use_fuser
    )

    if snap.state in (GpuPowerState.PCI_DEVICE_REMOVED, GpuPowerState.ACPI_DISABLED):
        return OperationResult(ok=True, state=snap.state, message=f"dGPU already in {snap.state.value}")

    if snap.state == GpuPowerState.IN_USE:
        return OperationResult(
            ok=False,
            state=GpuPowerState.IN_USE,
            message="Refusing disconnect: dGPU or its PCI audio function is in use (or handle scan incomplete)",
            errors=snap.errors,
        )

    if snap.loaded_modules and not snap.driver_loadable:
        return OperationResult(
            ok=False,
            state=snap.state,
            message="Refusing unload: nvidia kernel module not found for current kernel (reboot required)",
        )

    # Переход в PREPARING_FOR_SUSPEND и выгрузка модулей
    if snap.loaded_modules:
        unload_failed = False
        unload_errs: list[str] = []
        for mod in UNLOAD_ORDER:
            if mod in snap.loaded_modules:
                rc, _, err = runner(["modprobe", "-r", mod])
                if rc != 0:
                    unload_failed = True
                    unload_errs.append(f"modprobe -r {mod} failed (rc={rc}): {err.strip()}")
                    break

        if unload_failed or _loaded_nv_modules(sysroot=sysroot):
            # Восстановление исходного состояния после ошибки rmmod/modprobe -r
            rec_ok = True
            for mod in NV_MODULES:
                rc_r, _, err_r = runner(["modprobe", mod])
                if rc_r != 0:
                    rec_ok = False
                    unload_errs.append(f"recovery modprobe {mod} failed: {err_r.strip()}")
            post = inspect_dgpu_state(
                sysroot=sysroot, proc_root=proc_root, cmd_runner=runner, fuser_runner=fuser_runner, use_fuser=use_fuser
            )
            if rec_ok and post.state in (GpuPowerState.AVAILABLE, GpuPowerState.RUNTIME_SUSPENDED, GpuPowerState.IN_USE):
                return OperationResult(
                    ok=False,
                    state=post.state,
                    recovered=True,
                    message="Driver unload failed; original driver state recovered (PCI device not removed)",
                    errors=unload_errs,
                )
            return OperationResult(
                ok=False,
                state=GpuPowerState.ERROR_RECOVERY_REQUIRED,
                recovered=False,
                message="Driver unload failed and recovery could not restore driver state",
                errors=unload_errs,
            )

    # Удаление всех PCI-функций видеокарты (видео + аудио)
    pci_root = Path(f"{sysroot}/sys/bus/pci/devices")
    remove_errs: list[str] = []
    for bdf in snap.pci_functions:
        dev = pci_root / bdf
        try:
            ctrl = dev / "power" / "control"
            if ctrl.exists():
                ctrl.write_text("auto\n", encoding="utf-8")
            rem = dev / "remove"
            rem.write_text("1\n", encoding="utf-8")
        except OSError as exc:
            remove_errs.append(f"PCI remove failed for {bdf}: {exc}")

    post_snap = inspect_dgpu_state(
        sysroot=sysroot, proc_root=proc_root, cmd_runner=runner, fuser_runner=fuser_runner, use_fuser=use_fuser
    )
    if not remove_errs and post_snap.state == GpuPowerState.PCI_DEVICE_REMOVED:
        return OperationResult(ok=True, state=GpuPowerState.PCI_DEVICE_REMOVED, message="dGPU disconnected and PCI removed")

    # Ошибка PCI remove -> пробуем восстановиться через rescan + modprobe
    rec = reconnect_dgpu(sysroot=sysroot, proc_root=proc_root, cmd_runner=runner, fuser_runner=fuser_runner, use_fuser=use_fuser)
    if rec.ok:
        return OperationResult(
            ok=False,
            state=rec.state,
            recovered=True,
            message="PCI remove failed; dGPU reconnected and recovered",
            errors=remove_errs,
        )
    return OperationResult(
        ok=False,
        state=GpuPowerState.ERROR_RECOVERY_REQUIRED,
        recovered=False,
        message="PCI remove failed and recovery failed",
        errors=remove_errs + rec.errors,
    )


def reconnect_dgpu(
    sysroot: str = "",
    proc_root: str | Path | None = None,
    cmd_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    fuser_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    use_fuser: bool = False,
) -> OperationResult:
    """Повторное подключение dGPU (PCI rescan + modprobe) с проверкой фактического результата."""
    runner = cmd_runner or _default_cmd_runner
    errs: list[str] = []
    rescan = Path(f"{sysroot}/sys/bus/pci/rescan")
    try:
        rescan.write_text("1\n", encoding="utf-8")
    except OSError as exc:
        errs.append(f"PCI rescan failed: {exc}")

    nv_bdf, _, _, _ = _discover_pci_topology(sysroot=sysroot)
    if not nv_bdf:
        return OperationResult(
            ok=False,
            state=GpuPowerState.ERROR_RECOVERY_REQUIRED,
            message="PCI rescan did not restore NVIDIA GPU on bus",
            errors=errs or ["NVIDIA PCI device still absent after rescan"],
        )

    for mod in NV_MODULES:
        rc, _, err = runner(["modprobe", mod])
        if rc != 0:
            errs.append(f"modprobe {mod} failed (rc={rc}): {err.strip()}")

    post = inspect_dgpu_state(
        sysroot=sysroot, proc_root=proc_root, cmd_runner=runner, fuser_runner=fuser_runner, use_fuser=use_fuser
    )
    if not errs and post.state in (GpuPowerState.AVAILABLE, GpuPowerState.RUNTIME_SUSPENDED, GpuPowerState.IN_USE):
        return OperationResult(ok=True, state=post.state, message=f"dGPU reconnected ({post.state.value})")

    return OperationResult(
        ok=False,
        state=GpuPowerState.ERROR_RECOVERY_REQUIRED,
        message="dGPU reconnect failed — manual recovery or reboot required",
        errors=errs,
    )


if __name__ == "__main__":
    snap = inspect_dgpu_state()
    print(json.dumps(snap.to_dict(), ensure_ascii=False, indent=2))
