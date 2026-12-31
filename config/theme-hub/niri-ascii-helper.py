#!/usr/bin/env python3
"""
Фиксированный привилегированный helper Niri ASCII (/usr/local/libexec/niri-ascii/niri-ascii-helper).

Устанавливается с правами root:root 0755 и вызывается из Theme Hub через pkexec
(или sudo в терминале) без создания временных shell-скриптов, без eval и без bash -c.
Каждая подкоманда и каждый аргумент проходят строгую проверку по белому списку.
"""

from __future__ import annotations

import argparse
import glob
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

# При работе от root пути и PATH жёстко зафиксированы (переменные окружения игнорируются).
# Тестовые переопределения (NIRI_HELPER_SYSROOT / NIRI_HELPER_TEST_MODE) работают ТОЛЬКО
# когда процесс запущен НЕ от root (euid != 0).
_IS_ROOT = os.geteuid() == 0
_TEST_MODE = (not _IS_ROOT) and os.environ.get("NIRI_HELPER_TEST_MODE") == "1"
SYSROOT = Path("/") if not _TEST_MODE else Path(os.environ.get("NIRI_HELPER_SYSROOT", "/"))
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
if _IS_ROOT:
    os.environ["PATH"] = SAFE_PATH

LIBEXEC_DIR = Path("/usr/local/libexec/niri-ascii") if not _TEST_MODE else SYSROOT / "usr/local/libexec/niri-ascii"
GPU_SCRIPT = Path("/usr/local/bin/gpu-power-state.sh") if not _TEST_MODE else SYSROOT / "usr/local/bin/gpu-power-state.sh"
XRAY_UPDATER_SYS = Path("/usr/local/bin/xray-sub-update.py") if not _TEST_MODE else SYSROOT / "usr/local/bin/xray-sub-update.py"

BAT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
USB_ID_RE = re.compile(r"^[0-9]{1,4}-[0-9]{1,4}(?:\.[0-9]{1,4}){0,8}$")
LED_NAME_RE = re.compile(r"^[A-Za-z0-9:._-]{1,128}$")
PKG_NAME_RE = re.compile(r"^[a-z0-9@._+][a-z0-9@._+-]{0,127}$")
PORT_TOKEN_RE = re.compile(r"^(\d{1,5})(?:-(\d{1,5}))?(?:/(tcp|udp))?$")

ALLOWED_SERVICES = frozenset({
    "xray.service",
    "portmaster",
    "portmaster.service",
    "nftables",
    "nftables.service",
    "bluetooth.service",
    "greetd.service",
    "NetworkManager.service",
    "power-profiles-daemon.service",
    "asusd.service",
    "supergfxd.service",
})

ALLOWED_FW_PRESETS: dict[str, list[str]] = {
    "ssh": ["tcp dport 22 accept"],
    "localsend": ["tcp dport 53317 accept", "udp dport 53317 accept"],
    "kdeconnect": ["tcp dport 1714-1764 accept", "udp dport 1714-1764 accept"],
    "webdev": ["tcp dport { 80, 443, 3000, 5173, 8000, 8080 } accept"],
    "samba": ["tcp dport 445 accept"],
}

SONY_LED_MARKERS = ("054c:05c4", "054c:09cc", "054c:0ce6", "054c:0df2", "playstation", "dualshock", "dualsense")


def _syspath(rel: str) -> Path:
    return SYSROOT / rel.lstrip("/")


def _die(msg: str, code: int = 2) -> int:
    print(f"niri-ascii-helper: {msg}", file=sys.stderr)
    return code


def _run(argv: list[str], timeout: float = 60.0) -> int:
    env = os.environ.copy()
    if _IS_ROOT:
        env["PATH"] = SAFE_PATH
    try:
        res = subprocess.run(argv, env=env, timeout=timeout)
        return res.returncode
    except FileNotFoundError:
        return _die(f"команда не найдена: {argv[0]}", 127)
    except subprocess.TimeoutExpired:
        return _die(f"таймаут выполнения: {argv[0]}", 124)
    except OSError as exc:
        return _die(f"ошибка запуска {argv[0]}: {exc}", 1)


def _atomic_write_root(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _write_sysfs_file(path: Path, value: str) -> None:
    flags = os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    if _TEST_MODE:
        flags |= os.O_TRUNC
    fd = os.open(str(path), flags)
    try:
        os.write(fd, value.encode("utf-8"))
    finally:
        os.close(fd)


def _is_trusted_root_file(path: Path) -> bool:
    """Проверяет, что файл и его каталог не являются симлинками и не доступны на запись группе/остальным."""
    try:
        pst = os.lstat(path.parent)
        fst = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISDIR(pst.st_mode) or not stat.S_ISREG(fst.st_mode):
        return False
    if (pst.st_mode & 0o022) != 0 or (fst.st_mode & 0o022) != 0:
        return False
    if _IS_ROOT and (pst.st_uid != 0 or fst.st_uid != 0):
        return False
    return True


def _resolve_helper_script(name: str) -> Path | None:
    sys_copy = LIBEXEC_DIR / name
    if _is_trusted_root_file(sys_copy):
        return sys_copy
    return None


def _resolve_xray_updater() -> Path | None:
    for cand in (XRAY_UPDATER_SYS, LIBEXEC_DIR / "xray-sub-update.py"):
        if _is_trusted_root_file(cand):
            return cand
    return None


def _check_no_ctrl(s: str, max_len: int, field: str) -> str | None:
    if len(s) > max_len:
        return f"{field}: превышена максимальная длина ({max_len})"
    if any(ord(c) < 32 or ord(c) == 127 for c in s):
        return f"{field}: недопустимые управляющие символы"
    return None


# ------------------------------------------------------------------ Подкоманды


def cmd_battery_limit(args: argparse.Namespace) -> int:
    bat = args.battery
    if not BAT_NAME_RE.match(bat) or bat in (".", ".."):
        return _die(f"некорректное имя батареи: {bat!r}")
    if not (20 <= args.percent <= 100):
        return _die(f"лимит заряда вне допустимого диапазона 20..100: {args.percent}")

    ps_root = _syspath("/sys/class/power_supply").resolve()
    bat_dir = _syspath(f"/sys/class/power_supply/{bat}")
    target = bat_dir / "charge_control_end_threshold"
    if not bat_dir.exists() or not target.exists():
        return _die(f"интерфейс {target} не найден", 1)
    try:
        real_bat = bat_dir.resolve(strict=True)
        real_target = target.resolve(strict=True)
    except OSError as exc:
        return _die(f"не удалось проверить путь батареи: {exc}", 1)
    if real_target.parent != real_bat or real_target.name != "charge_control_end_threshold":
        return _die("недопустимый путь charge_control_end_threshold")
    if not _TEST_MODE and not str(real_target).startswith(("/sys/", str(ps_root))):
        return _die("путь батареи выходит за пределы /sys")
    try:
        _write_sysfs_file(target, f"{args.percent}\n")
    except OSError as exc:
        return _die(f"ошибка записи лимита заряда: {exc}", 1)
    return 0


def cmd_lenovo_conservation(args: argparse.Namespace) -> int:
    if args.value not in ("0", "1"):
        return _die(f"ожидалось 0 или 1, получено: {args.value!r}")
    drv_root = _syspath("/sys/bus/platform/drivers/ideapad_acpi")
    if not drv_root.is_dir():
        return _die(f"драйвер {drv_root} не найден", 1)
    target: Path | None = None
    for entry in sorted(drv_root.iterdir()):
        cand = entry / "conservation_mode"
        if cand.exists() or cand.is_symlink():
            target = cand
            break
    if target is None:
        return _die("интерфейс conservation_mode не найден", 1)
    try:
        real_target = target.resolve(strict=True)
    except OSError as exc:
        return _die(f"не удалось проверить conservation_mode: {exc}", 1)
    if real_target.name != "conservation_mode" or not real_target.is_file():
        return _die("недопустимый путь conservation_mode")
    if not _TEST_MODE and not str(real_target).startswith("/sys/"):
        return _die("путь conservation_mode выходит за пределы /sys")
    try:
        _write_sysfs_file(target, f"{args.value}\n")
    except OSError as exc:
        return _die(f"ошибка записи conservation_mode: {exc}", 1)
    return 0


def cmd_gpu_install_backend(_args: argparse.Namespace) -> int:
    script = _resolve_helper_script("install-gpu-policy.sh")
    if script is None:
        return _die("доверенный install-gpu-policy.sh не найден в /usr/local/libexec/niri-ascii (запустите sudo ./install-system-helpers.sh)", 1)
    return _run(["/bin/bash", str(script)], timeout=60.0)


def cmd_gpu_policy(args: argparse.Namespace) -> int:
    mode = args.mode
    tdp = args.tdp
    action = args.action
    if mode not in ("auto", "force-off", "force-on"):
        return _die(f"некорректный режим dGPU: {mode!r}")
    if not (0 <= tdp <= 500):
        return _die(f"некорректный TDP (0..500 Вт): {tdp}")
    if action not in ("none", "sleep", "wake", "tdp", "policy"):
        return _die(f"некорректное действие GPU: {action!r}")

    conf = _syspath("/etc/gpu-power-policy.conf")
    try:
        _atomic_write_root(conf, f"MODE={mode}\nTDP_WATTS={tdp}\n", mode=0o644)
    except OSError as exc:
        return _die(f"не удалось записать {conf}: {exc}", 1)

    nvidia_smi = shutil.which("nvidia-smi")

    if action == "sleep":
        return _run([str(GPU_SCRIPT), "sleep"], timeout=45.0)
    if action == "wake":
        rc = _run([str(GPU_SCRIPT), "wake"], timeout=45.0)
        if rc != 0:
            return rc
        if tdp > 0 and nvidia_smi:
            return _run([nvidia_smi, "-i", "0", "-pl", str(tdp)], timeout=15.0)
        return 0
    if action == "tdp":
        if tdp <= 0:
            return _die("TDP должен быть > 0 Вт")
        if not nvidia_smi:
            return _die("nvidia-smi не найден", 1)
        return _run([nvidia_smi, "-i", "0", "-pl", str(tdp)], timeout=15.0)
    if action == "policy":
        if mode == "force-off":
            return _run([str(GPU_SCRIPT), "sleep"], timeout=45.0)
        if mode == "force-on":
            rc = _run([str(GPU_SCRIPT), "wake"], timeout=45.0)
            if rc != 0:
                return rc
            if tdp > 0 and nvidia_smi:
                return _run([nvidia_smi, "-i", "0", "-pl", str(tdp)], timeout=15.0)
            return 0
        rc = _run([str(GPU_SCRIPT), "auto"], timeout=45.0)
        if rc != 0:
            return rc
        if tdp > 0 and nvidia_smi and _syspath("/dev/nvidia0").exists():
            return _run([nvidia_smi, "-i", "0", "-pl", str(tdp)], timeout=15.0)
        return 0
    return 0


def cmd_pci_rescan(_args: argparse.Namespace) -> int:
    rescan = _syspath("/sys/bus/pci/rescan")
    if not rescan.exists():
        return _die(f"{rescan} не найден", 1)
    try:
        _write_sysfs_file(rescan, "1\n")
    except OSError as exc:
        return _die(f"ошибка PCI rescan: {exc}", 1)
    if not _TEST_MODE:
        time.sleep(0.6)
    return 0


def cmd_asus_dgpu_disable(args: argparse.Namespace) -> int:
    if args.value not in ("0", "1"):
        return _die(f"ожидалось 0 или 1, получено: {args.value!r}")
    return _run(["asusctl", "armoury", "set", "dgpu_disable", args.value], timeout=20.0)


def cmd_usb_authorize(args: argparse.Namespace) -> int:
    uid = args.usb_id
    val = args.value
    if not USB_ID_RE.match(uid):
        return _die(f"некорректный идентификатор USB-устройства: {uid!r}")
    if val not in ("0", "1"):
        return _die(f"ожидалось 0 или 1, получено: {val!r}")
    dev_dir = _syspath(f"/sys/bus/usb/devices/{uid}")
    target = dev_dir / "authorized"
    if not target.exists():
        return _die(f"{target} не найден", 1)
    try:
        real_target = target.resolve(strict=True)
        real_dev = dev_dir.resolve(strict=True)
    except OSError as exc:
        return _die(f"ошибка проверки пути USB: {exc}", 1)
    if real_target.parent != real_dev or real_target.name != "authorized":
        return _die("недопустимый путь USB authorized")
    if not _TEST_MODE and not str(real_target).startswith("/sys/"):
        return _die("путь USB выходит за пределы /sys")
    try:
        _write_sysfs_file(target, f"{val}\n")
    except OSError as exc:
        return _die(f"ошибка записи USB authorized: {exc}", 1)
    return 0


def cmd_udev_trigger(_args: argparse.Namespace) -> int:
    return _run(["udevadm", "trigger", "--action=change"], timeout=20.0)


def cmd_gamepad_fix_ds4(_args: argparse.Namespace) -> int:
    script = _resolve_helper_script("fix-dualshock.sh")
    if script is None:
        return _die("доверенный fix-dualshock.sh не найден в /usr/local/libexec/niri-ascii (запустите sudo ./install-system-helpers.sh)", 1)
    return _run(["/bin/bash", str(script)], timeout=45.0)


def _validate_sony_led_dir(led_name: str) -> Path | None:
    if not LED_NAME_RE.match(led_name) or led_name in (".", ".."):
        return None
    led_path = _syspath(f"/sys/class/leds/{led_name}")
    if not led_path.exists():
        return None
    try:
        real_p = led_path.resolve(strict=True)
    except OSError:
        return None
    if not _TEST_MODE and not str(real_p).startswith("/sys/"):
        return None
    low = (led_name + " " + str(real_p)).lower()
    if not any(m in low for m in SONY_LED_MARKERS):
        return None
    return real_p


def _set_led_permissions(path: Path) -> None:
    """Выдаёт права 0660 группе input вместо world-writable 0666."""
    if _IS_ROOT:
        import grp
        try:
            gid = grp.getgrnam("input").gr_gid
            os.chown(path, 0, gid)
        except (KeyError, OSError):
            pass
    os.chmod(path, 0o660)


def cmd_gamepad_led(args: argparse.Namespace) -> int:
    r, g, b = args.r, args.g, args.b
    for val in (r, g, b):
        if not (0 <= val <= 255):
            return _die(f"значение RGB вне 0..255: {val}")

    udev_src = LIBEXEC_DIR / "71-sony-controller-leds.rules"
    if not _is_trusted_root_file(udev_src):
        return _die(
            f"доверенный файл правила {udev_src} не найден (запустите sudo ./install-system-helpers.sh)",
            1,
        )
    udev_path = _syspath("/etc/udev/rules.d/71-sony-controller-leds.rules")
    try:
        udev_body = udev_src.read_text(encoding="utf-8")
        _atomic_write_root(udev_path, udev_body, mode=0o644)
    except OSError as exc:
        return _die(f"не удалось записать udev-правило: {exc}", 1)
    if not _TEST_MODE and shutil.which("udevadm"):
        _run(["udevadm", "control", "--reload-rules"], timeout=10.0)

    if args.led_mode == "multi":
        if len(args.leds) != 1:
            return _die("для режима multi требуется ровно 1 LED-директория")
        led_dir = _validate_sony_led_dir(args.leds[0])
        if led_dir is None:
            return _die(f"недопустимый LED-путь: {args.leds[0]!r}")
        mi = led_dir / "multi_intensity"
        br = led_dir / "brightness"
        if not (mi.is_file() and br.is_file()):
            return _die("отсутствуют multi_intensity/brightness", 1)
        try:
            _set_led_permissions(mi)
            _set_led_permissions(br)
            _write_sysfs_file(mi, f"{r} {g} {b}\n")
            _write_sysfs_file(br, "0\n" if (r + g + b == 0) else "255\n")
        except OSError as exc:
            return _die(f"ошибка записи LED: {exc}", 1)
        return 0

    if args.led_mode == "rgb":
        if len(args.leds) not in (3, 4):
            return _die("для режима rgb требуется 3 или 4 LED-директории (red green blue [global])")
        dirs: list[Path] = []
        for nm in args.leds:
            d = _validate_sony_led_dir(nm)
            if d is None or not (d / "brightness").is_file():
                return _die(f"недопустимый LED-путь: {nm!r}")
            dirs.append(d)
        try:
            for d in dirs:
                _set_led_permissions(d / "brightness")
            if len(dirs) == 4:
                try:
                    _write_sysfs_file(dirs[3] / "brightness", "1\n")
                except OSError:
                    pass
            _write_sysfs_file(dirs[0] / "brightness", f"{r}\n")
            _write_sysfs_file(dirs[1] / "brightness", f"{g}\n")
            _write_sysfs_file(dirs[2] / "brightness", f"{b}\n")
        except OSError as exc:
            return _die(f"ошибка записи LED: {exc}", 1)
        return 0

    return _die(f"неизвестный режим LED: {args.led_mode!r}")


def cmd_pkg_remove(args: argparse.Namespace) -> int:
    pkg = args.package
    if not PKG_NAME_RE.match(pkg):
        return _die(f"некорректное имя пакета: {pkg!r}")
    return _run(["pacman", "-Rns", "--noconfirm", "--", pkg], timeout=120.0)


def cmd_pkg_clean_cache(_args: argparse.Namespace) -> int:
    if shutil.which("paccache"):
        _run(["paccache", "-rk0"], timeout=120.0)
        _run(["paccache", "-ruk0"], timeout=120.0)
    else:
        _run(["pacman", "-Scc", "--noconfirm"], timeout=120.0)
    dl_pattern = str(_syspath("/var/cache/pacman/pkg/download-*"))
    for p in glob.glob(dl_pattern):
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.unlink(p)
        except OSError:
            pass
    return 0


def cmd_pkg_remove_orphans(_args: argparse.Namespace) -> int:
    env = os.environ.copy()
    if _IS_ROOT:
        env["PATH"] = SAFE_PATH
    try:
        res = subprocess.run(["pacman", "-Qdtq"], capture_output=True, text=True, env=env, timeout=30.0)
    except OSError as exc:
        return _die(f"не удалось запустить pacman: {exc}", 1)
    orphans = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
    if not orphans:
        return 0
    for pkg in orphans:
        if not PKG_NAME_RE.match(pkg):
            return _die(f"неожиданное имя пакета-сироты: {pkg!r}")
    return _run(["pacman", "-Rns", "--noconfirm", "--", *orphans], timeout=180.0)


def cmd_pkg_install_recorder(_args: argparse.Namespace) -> int:
    return _run(["pacman", "-S", "--noconfirm", "--needed", "wf-recorder", "slurp"], timeout=180.0)


def cmd_service(args: argparse.Namespace) -> int:
    if args.action not in ("start", "stop", "restart"):
        return _die(f"некорректное действие службы: {args.action!r}")
    if args.unit not in ALLOWED_SERVICES:
        return _die(f"служба не входит в разрешённый список: {args.unit!r}")
    return _run(["systemctl", args.action, args.unit], timeout=45.0)


FW_TABLE = "niri_ascii_fw"
FW_INCLUDE_LINE = 'include "/etc/nftables.d/niri-ascii-fw.nft"'


def _build_validated_nftables(presets: list[str], custom_ports: str) -> tuple[str | None, str | None]:
    for p in presets:
        if p not in ALLOWED_FW_PRESETS:
            return None, f"неизвестный пресет брандмауэра: {p!r}"

    port_rules: list[str] = []
    for tok in re.split(r"[,\s]+", (custom_ports or "").strip()):
        if not tok:
            continue
        m = PORT_TOKEN_RE.match(tok.lower())
        if not m:
            return None, f"некорректный порт/диапазон: {tok!r}"
        p1 = int(m.group(1))
        p2 = int(m.group(2)) if m.group(2) else p1
        proto = m.group(3) or "tcp"
        if not (1 <= p1 <= 65535 and 1 <= p2 <= 65535 and p1 <= p2):
            return None, f"порт вне диапазона 1..65535: {tok!r}"
        spec = f"{p1}-{p2}" if m.group(2) else str(p1)
        port_rules.append(f"    {proto} dport {spec} accept")

    rules = [
        "#!/usr/bin/nft -f",
        "# Сгенерировано Центром настроек (Theme Hub) — изолированная таблица",
        "# Не использует flush ruleset и не трогает правила Docker, libvirt и VPN.",
        f"table inet {FW_TABLE}",
        f"delete table inet {FW_TABLE}",
        "",
        f"table inet {FW_TABLE} {{",
        "  chain input {",
        "    type filter hook input priority filter; policy drop;",
        "    ct state invalid drop",
        "    ct state { established, related } accept",
        '    iifname "lo" accept',
        "    ip protocol icmp accept",
        "    ip6 nexthdr ipv6-icmp accept",
        "    udp dport 546 accept",
        "    udp dport mdns accept",
    ]
    seen_presets: set[str] = set()
    for p in presets:
        if p in seen_presets:
            continue
        seen_presets.add(p)
        for r in ALLOWED_FW_PRESETS[p]:
            rules.append(f"    {r}")
    rules.extend(port_rules)
    rules.extend([
        "  }",
        "  chain output {",
        "    type filter hook output priority filter; policy accept;",
        "  }",
        "}",
        "",
    ])
    return "\n".join(rules), None


def _ensure_nftables_include(nft_conf: Path, enabled: bool) -> None:
    """Добавляет или удаляет только нашу include-строку, сохраняя чужие правила в /etc/nftables.conf."""
    existing = ""
    if nft_conf.is_file():
        existing = nft_conf.read_text(encoding="utf-8", errors="ignore")
    lines = [ln for ln in existing.splitlines() if ln.strip() != FW_INCLUDE_LINE]
    if enabled:
        lines.append(FW_INCLUDE_LINE)
    if not lines and not nft_conf.exists():
        return
    new_text = "\n".join(lines).rstrip() + ("\n" if lines else "")
    if new_text != existing:
        _atomic_write_root(nft_conf, new_text, mode=0o644)


def cmd_firewall_apply(args: argparse.Namespace) -> int:
    conf_txt, err = _build_validated_nftables(args.preset or [], args.custom_ports or "")
    if err or conf_txt is None:
        return _die(err or "ошибка генерации правил брандмауэра")
    fw_file = _syspath("/etc/nftables.d/niri-ascii-fw.nft")
    nft_conf = _syspath("/etc/nftables.conf")
    try:
        _atomic_write_root(fw_file, conf_txt, mode=0o644)
        _ensure_nftables_include(nft_conf, enabled=True)
    except OSError as exc:
        return _die(f"не удалось записать правила брандмауэра: {exc}", 1)
    if _TEST_MODE:
        return 0
    rc = _run(["nft", "-c", "-f", str(fw_file)], timeout=15.0)
    if rc != 0:
        return rc
    rc = _run(["nft", "-f", str(fw_file)], timeout=15.0)
    if rc != 0:
        return rc
    return _run(["systemctl", "enable", "nftables"], timeout=30.0)


def cmd_firewall_disable(_args: argparse.Namespace) -> int:
    fw_file = _syspath("/etc/nftables.d/niri-ascii-fw.nft")
    nft_conf = _syspath("/etc/nftables.conf")
    try:
        if fw_file.exists():
            fw_file.unlink()
        _ensure_nftables_include(nft_conf, enabled=False)
    except OSError as exc:
        return _die(f"не удалось удалить правила брандмауэра: {exc}", 1)
    if _TEST_MODE:
        return 0
    # Удаляем строго свою таблицу, никогда не вызывая flush ruleset
    chk = subprocess.run(["nft", "list", "table", "inet", FW_TABLE], capture_output=True)
    if chk.returncode == 0:
        return _run(["nft", "delete", "table", "inet", FW_TABLE], timeout=15.0)
    return 0


def cmd_vpn_install_helper(_args: argparse.Namespace) -> int:
    script = _resolve_helper_script("install-vpn-helper.sh")
    if script is None:
        return _die("доверенный install-vpn-helper.sh не найден в /usr/local/libexec/niri-ascii (запустите sudo ./install-system-helpers.sh)", 1)
    return _run(["/bin/bash", str(script)], timeout=60.0)


def cmd_vpn_rollback(_args: argparse.Namespace) -> int:
    upd = _resolve_xray_updater()
    if upd is None:
        return _die("xray-sub-update не найден", 1)
    return _run(["python3", str(upd), "rollback"], timeout=45.0)


def cmd_vpn_apply_uri(args: argparse.Namespace) -> int:
    uri = args.uri
    err = _check_no_ctrl(uri, 4096, "uri")
    if err:
        return _die(err)
    if not uri.startswith("vless://"):
        return _die("ссылка должна начинаться с vless://")

    if not _TEST_MODE and not shutil.which("xray"):
        rc = _run(["pacman", "-S", "--needed", "--noconfirm", "xray"], timeout=120.0)
        if rc != 0:
            return rc
    if args.install_helper:
        rc = cmd_vpn_install_helper(args)
        if rc != 0:
            return rc
    else:
        etc_xray = _syspath("/etc/xray")
        etc_xray.mkdir(parents=True, exist_ok=True)
        os.chmod(etc_xray, 0o755)

    upd = _resolve_xray_updater()
    if upd is None:
        return _die("xray-sub-update не найден", 1)
    argv = ["python3", str(upd), "apply-uri", uri, "--mode", "manual"]
    if args.skip_probe:
        argv.append("--skip-probe")
    return _run(argv, timeout=60.0)


def _validate_vpn_settings(args: argparse.Namespace) -> list[str] | int:
    if args.sync_mode not in ("manual", "auto", "failover"):
        return _die(f"некорректный sync-mode: {args.sync_mode!r}")
    if args.auto_failover not in ("0", "1"):
        return _die(f"некорректный auto-failover: {args.auto_failover!r}")
    if args.keep_fragment not in ("0", "1"):
        return _die(f"некорректный keep-fragment: {args.keep_fragment!r}")
    if args.timer not in ("enable", "disable"):
        return _die(f"некорректный timer: {args.timer!r}")
    err = _check_no_ctrl(args.node_filter or "", 256, "node-filter")
    if err:
        return _die(err)
    argv = [
        "save-settings",
        "--sync-mode", args.sync_mode,
        "--auto-failover", args.auto_failover,
        "--keep-fragment", args.keep_fragment,
        "--node-filter", args.node_filter or "",
        "--timer", args.timer,
    ]
    if args.sub_url:
        err2 = _check_no_ctrl(args.sub_url, 2048, "sub-url")
        if err2:
            return _die(err2)
        if not args.sub_url.startswith("https://"):
            return _die("sub-url должен начинаться с https:// (обычный http:// запрещён)")
        argv.extend(["--sub-url", args.sub_url])
    return argv


def cmd_vpn_save_settings(args: argparse.Namespace) -> int:
    parsed = _validate_vpn_settings(args)
    if isinstance(parsed, int):
        return parsed
    upd = _resolve_xray_updater()
    if upd is None:
        return _die("xray-sub-update не найден", 1)
    return _run(["python3", str(upd), *parsed], timeout=45.0)


def cmd_vpn_sync(args: argparse.Namespace) -> int:
    upd = _resolve_xray_updater()
    if upd is None:
        return _die("xray-sub-update не найден", 1)
    if args.sync_mode is not None:
        parsed = _validate_vpn_settings(args)
        if isinstance(parsed, int):
            return parsed
        rc = _run(["python3", str(upd), *parsed], timeout=45.0)
        if rc != 0:
            return rc
    return _run(["python3", str(upd), "sync", "--force-from-sub"], timeout=60.0)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="niri-ascii-helper", description="Fixed privileged helper for Niri ASCII Theme Hub.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("battery-limit")
    s.add_argument("battery")
    s.add_argument("percent", type=int)
    s.set_defaults(func=cmd_battery_limit)

    s = sub.add_parser("lenovo-conservation")
    s.add_argument("value")
    s.set_defaults(func=cmd_lenovo_conservation)

    s = sub.add_parser("gpu-install-backend")
    s.set_defaults(func=cmd_gpu_install_backend)

    s = sub.add_parser("gpu-policy")
    s.add_argument("mode")
    s.add_argument("tdp", type=int)
    s.add_argument("action")
    s.set_defaults(func=cmd_gpu_policy)

    s = sub.add_parser("pci-rescan")
    s.set_defaults(func=cmd_pci_rescan)

    s = sub.add_parser("asus-dgpu-disable")
    s.add_argument("value")
    s.set_defaults(func=cmd_asus_dgpu_disable)

    s = sub.add_parser("usb-authorize")
    s.add_argument("usb_id")
    s.add_argument("value")
    s.set_defaults(func=cmd_usb_authorize)

    s = sub.add_parser("udev-trigger")
    s.set_defaults(func=cmd_udev_trigger)

    s = sub.add_parser("gamepad-fix-ds4")
    s.set_defaults(func=cmd_gamepad_fix_ds4)

    s = sub.add_parser("gamepad-led")
    s.add_argument("r", type=int)
    s.add_argument("g", type=int)
    s.add_argument("b", type=int)
    s.add_argument("led_mode", choices=("multi", "rgb"))
    s.add_argument("leds", nargs="+")
    s.set_defaults(func=cmd_gamepad_led)

    s = sub.add_parser("pkg-remove")
    s.add_argument("package")
    s.set_defaults(func=cmd_pkg_remove)

    s = sub.add_parser("pkg-clean-cache")
    s.set_defaults(func=cmd_pkg_clean_cache)

    s = sub.add_parser("pkg-remove-orphans")
    s.set_defaults(func=cmd_pkg_remove_orphans)

    s = sub.add_parser("pkg-install-recorder")
    s.set_defaults(func=cmd_pkg_install_recorder)

    s = sub.add_parser("service")
    s.add_argument("action")
    s.add_argument("unit")
    s.set_defaults(func=cmd_service)

    s = sub.add_parser("firewall-apply")
    s.add_argument("--preset", action="append", default=[])
    s.add_argument("--custom-ports", default="")
    s.set_defaults(func=cmd_firewall_apply)

    s = sub.add_parser("firewall-disable")
    s.set_defaults(func=cmd_firewall_disable)

    s = sub.add_parser("vpn-install-helper")
    s.set_defaults(func=cmd_vpn_install_helper)

    s = sub.add_parser("vpn-rollback")
    s.set_defaults(func=cmd_vpn_rollback)

    s = sub.add_parser("vpn-apply-uri")
    s.add_argument("uri")
    s.add_argument("--skip-probe", action="store_true")
    s.add_argument("--install-helper", action="store_true")
    s.set_defaults(func=cmd_vpn_apply_uri)

    for nm, fn in (("vpn-save-settings", cmd_vpn_save_settings), ("vpn-sync", cmd_vpn_sync)):
        s = sub.add_parser(nm)
        req = nm == "vpn-save-settings"
        s.add_argument("--sync-mode", required=req, default=None)
        s.add_argument("--auto-failover", required=req, default="0")
        s.add_argument("--keep-fragment", required=req, default="0")
        s.add_argument("--node-filter", default="")
        s.add_argument("--timer", required=req, default="disable")
        s.add_argument("--sub-url", default="")
        s.set_defaults(func=fn)

    return p


def main(argv: list[str] | None = None) -> int:
    if not _IS_ROOT and not _TEST_MODE:
        return _die("требуются права root (запускайте через pkexec/sudo)", 1)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
