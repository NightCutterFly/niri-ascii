#!/usr/bin/env python3
"""
Системные разделы Центра настроек (Theme Hub):
  - Дисплей (Niri outputs: разрешение/Гц, масштаб, поворот, VRR, яркость, ночной свет)
  - Питание и сон (профили, лимит батареи ASUS, подсветка клавиатуры, Hypridle, таймер выключения)
  - Время и дата (живые часы, NTP, часовой пояс, RTC, ручное время, раскладка клавиатуры)
  - Уведомления (полный редактор SwayNC: DND, позиция, таймауты, ширина, группировка, тест)
  - Горячие клавиши (визуальный редактор биндов Niri с интерактивным захватом клавиш и niri validate)
  - Ввод и устройства (тачпад, мышь, звук PipeWire, Wi-Fi, Bluetooth)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

import i18n

HOME = Path.home()
CFG = HOME / ".config"
NIRI_CFG = CFG / "niri" / "config.kdl"
NIRI_SETTINGS = CFG / "niri" / "settings.kdl"
SWAYNC_CFG = CFG / "swaync" / "config.json"
HYPRIDLE_CFG = CFG / "hypr" / "hypridle.conf"
EWW_SCRIPTS = CFG / "eww" / "scripts"
SYS_STATE_PATH = CFG / "theme-hub" / "system-state.json"


# ===================================================================== УТИЛИТЫ
def _live_niri_env() -> dict[str, str]:
    env = dict(os.environ)
    sock = env.get("NIRI_SOCKET", "")
    if not sock or not os.path.exists(sock):
        rdir = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
        try:
            socks = sorted(
                rdir.glob("niri.*.sock"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if socks:
                env["NIRI_SOCKET"] = str(socks[0])
        except OSError:
            pass
    return env


def run_cmd(args: list[str], timeout: float = 4.0) -> tuple[int, str, str]:
    try:
        env = _live_niri_env() if args and args[0] == "niri" else None
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return 1, "", str(exc)


def spawn_bg(args: list[str]) -> None:
    try:
        subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
    except Exception:
        pass


def open_directory(path: str | Path) -> None:
    """Открывает папку в GUI файловом менеджере (обходя сбитый xdg-mime на терминал)."""
    target = Path(os.path.expanduser(str(path)))
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    helper = HOME / ".config" / "niri" / "open-file-manager.sh"
    if helper.is_file() and os.access(helper, os.X_OK):
        spawn_bg([str(helper), str(target)])
        return
    for fm in ("dolphin", "thunar", "nautilus", "nemo", "pcmanfm-qt", "pcmanfm", "caja", "spacefm"):
        if shutil.which(fm):
            spawn_bg([fm, str(target)])
            return
    spawn_bg(["xdg-open", str(target)])


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def reload_niri() -> None:
    run_cmd(["niri", "msg", "action", "load-config-file"], timeout=2.0)


def ensure_polkit_agent() -> bool:
    """Гарантирует наличие GUI-агента Polkit (чтобы pkexec не падал с ошибкой tty)."""
    agents = (
        "polkit-gnome-authentication-agent-1",
        "polkit-kde-authentication-agent-1",
        "lxpolkit",
        "mate-polkit",
    )
    rc, _, _ = run_cmd(["pidof", *agents], timeout=1.5)
    if rc == 0:
        return True
    if shutil.which("systemctl"):
        rc_s, _, _ = run_cmd(["systemctl", "--user", "start", "polkit-gnome-agent.service"], timeout=2.5)
        if rc_s == 0:
            time.sleep(0.4)
            rc2, _, _ = run_cmd(["pidof", *agents], timeout=1.5)
            if rc2 == 0:
                return True
    for cand in (
        "/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1",
        "/usr/lib/polkit-kde-authentication-agent-1",
        "/usr/libexec/polkit-gnome-authentication-agent-1",
        "/usr/bin/lxpolkit",
    ):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            spawn_bg([cand])
            time.sleep(0.5)
            return True
    return False


def build_terminal_cmd(title: str, sh_cmd: str) -> list[str] | None:
    """Возвращает argv для запуска команды в первом доступном терминале (kitty, alacritty, foot, ghostty, wezterm, konsole, gnome-terminal, xfce4-terminal, xterm)."""
    env_term = os.path.basename((os.environ.get("TERMINAL") or "").strip())
    order = []
    if env_term:
        order.append(env_term)
    for t in ("kitty", "alacritty", "foot", "ghostty", "wezterm", "konsole", "gnome-terminal", "xfce4-terminal", "xterm"):
        if t not in order:
            order.append(t)
    for term in order:
        if not shutil.which(term):
            continue
        if term == "kitty":
            return ["kitty", "--title", title, "-e", "bash", "-lc", sh_cmd]
        if term == "alacritty":
            return ["alacritty", "--title", title, "-e", "bash", "-lc", sh_cmd]
        if term == "foot":
            return ["foot", "-T", title, "bash", "-lc", sh_cmd]
        if term == "ghostty":
            return ["ghostty", f"--title={title}", "-e", "bash", "-lc", sh_cmd]
        if term == "wezterm":
            return ["wezterm", "start", "--", "bash", "-lc", sh_cmd]
        if term == "konsole":
            return ["konsole", "-e", "bash", "-lc", sh_cmd]
        if term == "gnome-terminal":
            return ["gnome-terminal", f"--title={title}", "--", "bash", "-lc", sh_cmd]
        if term == "xfce4-terminal":
            return ["xfce4-terminal", f"--title={title}", "-x", "bash", "-lc", sh_cmd]
        if term == "xterm":
            return ["xterm", "-title", title, "-e", "bash", "-lc", sh_cmd]
    return None


PRIVILEGED_HELPER = Path("/usr/local/libexec/niri-ascii/niri-ascii-helper")


def _validate_privileged_helper(helper_path: Path | None = None) -> tuple[bool, str]:
    hp = helper_path if helper_path is not None else PRIVILEGED_HELPER
    try:
        st = os.lstat(hp)
    except FileNotFoundError:
        return (
            False,
            f"Системный helper {hp} не установлен. Установите его: "
            "sudo ~/niri-ascii-dotfiles/install-system-helpers.sh",
        )
    except OSError as exc:
        return False, f"Не удалось проверить {hp}: {exc}"
    if not stat.S_ISREG(st.st_mode):
        return False, f"Системный helper {hp} не является обычным файлом (симлинки запрещены)"
    if st.st_uid != 0:
        return False, f"Системный helper {hp} должен принадлежать root (uid=0, найдено {st.st_uid})"
    if (st.st_mode & 0o111) == 0:
        return False, f"Системный helper {hp} не имеет бита исполнения"
    if (st.st_mode & 0o022) != 0:
        return False, f"Системный helper {hp} доступен на запись группе/всем — требуется chmod 0755"
    return True, ""


def run_privileged_helper(
    args: list[str],
    timeout: float = 60.0,
    helper_path: Path | None = None,
) -> tuple[bool, str]:
    """
    Вызывает фиксированный root-owned helper /usr/local/libexec/niri-ascii/niri-ascii-helper
    с закрытым списком подкоманд (без временных shell-скриптов и без /bin/bash).
      1) Через pkexec <helper> <args...>.
      2) Если GUI polkit-агент отсутствует — открывает терминал с sudo <helper> <args...>.
    """
    hp = helper_path if helper_path is not None else PRIVILEGED_HELPER
    ok_hp, err_hp = _validate_privileged_helper(hp)
    if not ok_hp:
        return False, err_hp

    cmd_args = [str(a) for a in args]
    err = ""
    if shutil.which("pkexec"):
        has_agent = ensure_polkit_agent()
        if has_agent:
            rc, out, err = run_cmd(["pkexec", str(hp), *cmd_args], timeout=timeout)
            if rc == 0:
                return True, (out or err).strip()
            if "textual authentication agent" not in err and "No authentication agent" not in err:
                return False, (err or out).strip()

    # Фолбэк через терминал с sudo, если в системе не установлен polkit-агент
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"):
        rc_fd, rc_file = tempfile.mkstemp(prefix="th-rc-", suffix=".rc")
        os.close(rc_fd)
        try:
            quoted_cmd = " ".join(shlex.quote(str(x)) for x in [str(hp), *cmd_args])
            wrap = (
                "echo 'Требуются права администратора (пароль скрыт при вводе):'; "
                f"sudo {quoted_cmd}; "
                f"echo $? > {shlex.quote(rc_file)}"
            )
            term_cmd = build_terminal_cmd("Права администратора (Theme Hub)", wrap)
            if term_cmd is not None:
                trc, tout, terr = run_cmd(term_cmd, timeout=max(timeout, 90.0))
                if os.path.isfile(rc_file):
                    try:
                        sub_rc = int(Path(rc_file).read_text(encoding="utf-8").strip())
                        return sub_rc == 0, ("OK" if sub_rc == 0 else "Отменено или неверный пароль")
                    except Exception:
                        pass
                return trc == 0, (terr or tout).strip()
        finally:
            try:
                if os.path.exists(rc_file):
                    os.unlink(rc_file)
            except OSError:
                pass

    return False, err or "Не установлен GUI-агент Polkit (установите polkit-gnome)"


def validate_niri() -> tuple[bool, str]:
    rc, out, err = run_cmd(["niri", "validate"], timeout=3.0)
    return rc == 0, (err or out)


def load_sys_state() -> dict:
    defaults = {
        "outputs": {},
        "xkb_options": "grp:alt_shift_toggle",
        "numlock": True,
        "touchpad_tap": True,
        "touchpad_natural": True,
        "touchpad_dwt": False,
        "touchpad_accel": 0.0,
        "touchpad_profile": "adaptive",
        "mouse_natural": False,
        "mouse_accel": 0.0,
        "mouse_profile": "adaptive",
        "focus_follows_mouse": True,
    }
    if SYS_STATE_PATH.is_file():
        try:
            data = json.loads(SYS_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                defaults.update(data)
        except Exception:
            pass
    return defaults


def save_sys_state(st: dict) -> None:
    atomic_write(SYS_STATE_PATH, json.dumps(st, ensure_ascii=False, indent=2) + "\n")


def ensure_niri_settings_include() -> None:
    """Гарантирует наличие include \"settings.kdl\" в ~/.config/niri/config.kdl."""
    if not NIRI_SETTINGS.exists():
        atomic_write(NIRI_SETTINGS, "// Сгенерировано Центром настроек (Theme Hub)\n")
    if not NIRI_CFG.is_file():
        return
    txt = NIRI_CFG.read_text(encoding="utf-8")
    if 'include "settings.kdl"' not in txt:
        txt = txt.rstrip() + '\n\n// Параметры дисплея и ввода из Центра настроек\ninclude "settings.kdl"\n'
        atomic_write(NIRI_CFG, txt)


def write_niri_settings_kdl(st: dict) -> tuple[bool, str]:
    """Генерирует ~/.config/niri/settings.kdl, проверяет niri validate и перезагружает Niri."""
    if st.get("outputs_v2"):
        try:
            import extra_pages
            return extra_pages.write_extended_niri_settings(st)
        except Exception:
            pass
    ensure_niri_settings_include()
    lines = ["// Сгенерировано Центром настроек (Theme Hub)"]

    # Дисплеи
    primary_out = str(st.get("primary_output") or "").strip()
    emitted_primary = False
    for out_name, ocfg in (st.get("outputs") or {}).items():
        if not isinstance(ocfg, dict):
            continue
        lines.append(f'output "{out_name}" {{')
        if ocfg.get("mode"):
            lines.append(f'    mode "{ocfg["mode"]}"')
        if ocfg.get("scale") is not None:
            lines.append(f'    scale {float(ocfg["scale"]):.2f}'.rstrip("0").rstrip("."))
        tr = ocfg.get("transform", "normal")
        if tr and tr != "normal":
            lines.append(f'    transform "{tr}"')
        if ocfg.get("vrr"):
            lines.append("    variable-refresh-rate")
        if primary_out and out_name == primary_out:
            lines.append("    focus-at-startup")
            emitted_primary = True
        lines.append("}")
    if primary_out and not emitted_primary:
        lines.append(f'output "{primary_out}" {{')
        lines.append("    focus-at-startup")
        lines.append("}")

    # Клавиатура, тачпад, мышь
    xkb_opt = str(st.get("xkb_options", "grp:alt_shift_toggle"))
    lines.append("input {")
    lines.append("    keyboard {")
    lines.append("        xkb {")
    lines.append('            layout "us,ru"')
    if xkb_opt:
        lines.append(f'            options "{xkb_opt}"')
    lines.append("        }")
    if st.get("numlock", True):
        lines.append("        numlock")
    lines.append("    }")

    lines.append("    touchpad {")
    if st.get("touchpad_tap", True):
        lines.append("        tap")
    if st.get("touchpad_natural", True):
        lines.append("        natural-scroll")
    if st.get("touchpad_dwt", False):
        lines.append("        dwt")
    tp_acc = float(st.get("touchpad_accel", 0.0))
    if abs(tp_acc) >= 0.01:
        lines.append(f"        accel-speed {tp_acc:.2f}")
    tp_prof = str(st.get("touchpad_profile", "adaptive"))
    if tp_prof in ("flat", "adaptive"):
        lines.append(f'        accel-profile "{tp_prof}"')
    lines.append("    }")

    lines.append("    mouse {")
    if st.get("mouse_natural", False):
        lines.append("        natural-scroll")
    m_acc = float(st.get("mouse_accel", 0.0))
    if abs(m_acc) >= 0.01:
        lines.append(f"        accel-speed {m_acc:.2f}")
    m_prof = str(st.get("mouse_profile", "adaptive"))
    if m_prof in ("flat", "adaptive"):
        lines.append(f'        accel-profile "{m_prof}"')
    lines.append("    }")

    if st.get("focus_follows_mouse", True):
        lines.append('    focus-follows-mouse max-scroll-amount="0%"')
    lines.append("}")

    new_kdl = "\n".join(lines) + "\n"
    old_kdl = NIRI_SETTINGS.read_text(encoding="utf-8") if NIRI_SETTINGS.is_file() else ""
    atomic_write(NIRI_SETTINGS, new_kdl)
    ok, msg = validate_niri()
    if not ok:
        atomic_write(NIRI_SETTINGS, old_kdl)
        return False, msg
    save_sys_state(st)
    reload_niri()
    return True, "OK"


def make_slider_row(group: Adw.PreferencesGroup, title: str, subtitle: str,
                    mn: float, mx: float, step: float, val: float,
                    on_change, fmt=None) -> Gtk.Scale:
    row = Adw.ActionRow(title=title, subtitle=subtitle)
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
    scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, mn, mx, step)
    scale.set_size_request(185, -1)
    scale.set_draw_value(False)
    scale.set_value(val)

    def _fmt(v: float) -> str:
        return fmt(v) if fmt else str(int(round(v)))

    val_lbl = Gtk.Label(label=_fmt(val), width_chars=5, xalign=1.0)
    val_lbl.add_css_class("numeric")

    def _changed(sc):
        v = sc.get_value()
        val_lbl.set_label(_fmt(v))
        on_change(v)

    scale.connect("value-changed", _changed)
    box.append(scale)
    box.append(val_lbl)
    row.add_suffix(box)
    group.add(row)
    return scale


# ============================================================= 1. ДИСПЛЕЙ
def parse_niri_outputs() -> list[dict]:
    rc, out, _ = run_cmd(["niri", "msg", "outputs"], timeout=2.0)
    if rc != 0 or not out:
        return []
    outputs: list[dict] = []
    cur: dict | None = None
    in_modes = False
    for line in out.splitlines():
        m = re.match(r'^Output\s+"([^"]*)"\s+\(([^)]+)\)', line)
        if m:
            cur = {
                "desc": m.group(1),
                "name": m.group(2),
                "current_mode": "",
                "modes": [],
                "scale": 1.0,
                "transform": "normal",
                "vrr_supported": False,
                "vrr_enabled": False,
            }
            outputs.append(cur)
            in_modes = False
            continue
        if cur is None:
            continue
        s = line.strip()
        if s.startswith("Current mode:"):
            mm = re.search(r"(\d+x\d+)\s*@\s*([\d.]+)", s)
            if mm:
                cur["current_mode"] = f"{mm.group(1)}@{mm.group(2)}"
        elif s.startswith("Scale:"):
            try:
                cur["scale"] = float(s.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif s.startswith("Transform:"):
            cur["transform"] = s.split(":", 1)[1].strip()
        elif s.startswith("Variable refresh rate:"):
            cur["vrr_supported"] = "supported" in s and "not supported" not in s
            cur["vrr_enabled"] = "enabled" in s
        elif s.startswith("Available modes:"):
            in_modes = True
        elif in_modes and "@" in s:
            mode_str = s.split()[0]
            if mode_str not in cur["modes"]:
                cur["modes"].append(mode_str)
    return outputs


def build_display_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Дисплей", icon_name="video-display-symbolic")
    st = load_sys_state()
    outputs = parse_niri_outputs()
    updating = [False]

    mon_group = Adw.PreferencesGroup(
        title="Монитор и частота обновления",
        description="Меняется сразу и сохраняется после перезагрузки",
    )
    page.add(mon_group)

    scales = [1.0, 1.25, 1.5, 1.75, 2.0]
    transforms = [
        ("normal", "Обычная (0°)"),
        ("90", "Поворот 90°"),
        ("180", "Перевёрнутая (180°)"),
        ("270", "Поворот 270°"),
    ]

    out_row = Adw.ComboRow(title="Активный дисплей")
    out_names = [f"{o['name']} · {o['desc'][:32]}" for o in outputs] or ["eDP-1"]
    out_row.set_model(Gtk.StringList.new(out_names))
    mon_group.add(out_row)

    mode_row = Adw.ComboRow(title="Разрешение и частота (Гц)")
    mon_group.add(mode_row)

    scale_row = Adw.ComboRow(title="Масштаб интерфейса")
    scale_row.set_model(Gtk.StringList.new([f"{int(s*100)}%" for s in scales]))
    mon_group.add(scale_row)

    trans_row = Adw.ComboRow(title="Ориентация экрана")
    trans_row.set_model(Gtk.StringList.new([lbl for _, lbl in transforms]))
    mon_group.add(trans_row)

    vrr_row = Adw.SwitchRow(
        title="Адаптивная частота (VRR / FreeSync)",
        subtitle="Синхронизирует частоту матрицы с FPS в играх",
    )
    mon_group.add(vrr_row)

    cur_modes: list[str] = []

    def _current_output() -> dict | None:
        idx = out_row.get_selected()
        return outputs[idx] if 0 <= idx < len(outputs) else None

    def _sync_output_controls(*_):
        o = _current_output()
        if not o:
            return
        updating[0] = True
        cur_modes.clear()
        cur_modes.extend(o["modes"] or ([o["current_mode"]] if o["current_mode"] else ["1920x1080@60.000"]))
        pretty = []
        for m in cur_modes:
            if "@" in m:
                res, hz = m.split("@", 1)
                try:
                    pretty.append(f"{res}  ·  {float(hz):.0f} Гц")
                except ValueError:
                    pretty.append(m)
            else:
                pretty.append(m)
        mode_row.set_model(Gtk.StringList.new(pretty))
        if o["current_mode"] in cur_modes:
            mode_row.set_selected(cur_modes.index(o["current_mode"]))

        sc_idx = min(range(len(scales)), key=lambda i: abs(scales[i] - o["scale"]))
        scale_row.set_selected(sc_idx)

        tr_idx = next((i for i, (k, _) in enumerate(transforms) if k == o["transform"]), 0)
        trans_row.set_selected(tr_idx)

        vrr_row.set_sensitive(bool(o["vrr_supported"]))
        vrr_row.set_active(bool(o["vrr_enabled"]))
        updating[0] = False

    def _apply_output(*_):
        if updating[0]:
            return
        o = _current_output()
        if not o:
            return
        m_idx = mode_row.get_selected()
        mode = cur_modes[m_idx] if 0 <= m_idx < len(cur_modes) else o["current_mode"]
        sc = scales[scale_row.get_selected()]
        tr = transforms[trans_row.get_selected()][0]
        vrr = bool(vrr_row.get_active()) and o["vrr_supported"]

        # Применяем сразу через niri msg
        if mode:
            run_cmd(["niri", "msg", "output", o["name"], "mode", mode], timeout=2.0)
        run_cmd(["niri", "msg", "output", o["name"], "scale", f"{sc:g}"], timeout=2.0)
        run_cmd(["niri", "msg", "output", o["name"], "transform", tr], timeout=2.0)
        if o["vrr_supported"]:
            run_cmd(["niri", "msg", "output", o["name"], "vrr", "on" if vrr else "off"], timeout=2.0)

        spawn_bg(["bash", "-c", "sleep 0.35 && python3 ~/.config/eww/scripts/bar-fit.py --reopen"])

        st.setdefault("outputs", {})[o["name"]] = {
            "mode": mode, "scale": sc, "transform": tr, "vrr": vrr,
        }
        ok, msg = write_niri_settings_kdl(st)
        if ok:
            win.show_toast(f"Дисплей {o['name']} обновлён")
        else:
            win.show_toast(f"Ошибка Niri: {msg[:80]}")

    _sync_output_controls()
    out_row.connect("notify::selected", _sync_output_controls)
    mode_row.connect("notify::selected", _apply_output)
    scale_row.connect("notify::selected", _apply_output)
    trans_row.connect("notify::selected", _apply_output)
    vrr_row.connect("notify::active", _apply_output)

    # Яркость и ночной свет
    light_group = Adw.PreferencesGroup(title="Яркость и ночной свет")
    page.add(light_group)

    _, cur_br_s, _ = run_cmd([str(EWW_SCRIPTS / "brightness.sh")], timeout=1.5)
    try:
        cur_br = max(1, min(100, int(cur_br_s)))
    except ValueError:
        cur_br = 50

    br_timer = [0]

    def _set_br(v: float):
        iv = max(1, min(100, int(round(v))))
        if br_timer[0]:
            GLib.source_remove(br_timer[0])

        def _do():
            br_timer[0] = 0
            run_cmd(["brightnessctl", "-q", "set", f"{iv}%"], timeout=1.5)
            spawn_bg(["eww", "update", f"brightness_level={iv}"])
            return False

        br_timer[0] = GLib.timeout_add(60, _do)

    make_slider_row(
        light_group,
        "Яркость подсветки",
        "Плавная регулировка подсветки матрицы (%)",
        1, 100, 1, cur_br, _set_br, fmt=lambda v: f"{int(round(v))}%",
    )

    nl_modes = [("off", "Выкл"), ("on", "Включён (тёплый 4000K)"), ("auto", "Авто по закату (21:00–07:00)")]
    _, cur_nl, _ = run_cmd([str(EWW_SCRIPTS / "night-light.sh"), "status"], timeout=1.5)
    nl_row = Adw.ComboRow(
        title="Ночной свет (wlsunset)",
        subtitle="Смягчает синий спектр вечером · хоткей Mod+Alt+N",
    )
    nl_row.set_model(Gtk.StringList.new([lbl for _, lbl in nl_modes]))
    nl_idx = next((i for i, (k, _) in enumerate(nl_modes) if k == cur_nl), 0)
    nl_row.set_selected(nl_idx)

    def _on_nl_changed(row, _pspec):
        mode = nl_modes[row.get_selected()][0]
        if mode == "auto":
            spawn_bg([str(EWW_SCRIPTS / "night-light.sh"), "auto"])
        elif mode == "on":
            spawn_bg([str(EWW_SCRIPTS / "night-light.sh"), "on"])
        else:
            # Если сейчас включён — переключить на выкл
            _, st_now, _ = run_cmd([str(EWW_SCRIPTS / "night-light.sh"), "status"], timeout=1.5)
            if st_now != "off":
                spawn_bg([str(EWW_SCRIPTS / "night-light.sh"), "toggle"])
        win.show_toast(f"Ночной свет: {nl_modes[row.get_selected()][1]}")

    nl_row.connect("notify::selected", _on_nl_changed)
    light_group.add(nl_row)
    return page


# ============================================================= 2. ПИТАНИЕ И СОН
def _parse_hypridle_timeouts() -> dict[str, int]:
    res = {"screensaver": 0, "dim": 5, "lock": 7, "dpms": 8, "suspend": 20}
    if not HYPRIDLE_CFG.is_file():
        return res
    txt = HYPRIDLE_CFG.read_text(encoding="utf-8")
    blocks = re.findall(r"listener\s*\{([^}]*)\}", txt, re.DOTALL)
    for blk in blocks:
        tm = re.search(r"timeout\s*=\s*(\d+)", blk)
        if not tm:
            continue
        mins = max(1, round(int(tm.group(1)) / 60))
        if "--screensaver" in blk:
            res["screensaver"] = mins
        elif "brightnessctl" in blk:
            res["dim"] = mins
        elif "lock-session" in blk or "ascii-lock" in blk:
            res["lock"] = mins
        elif "power-off-monitors" in blk:
            res["dpms"] = mins
        elif "suspend" in blk:
            res["suspend"] = mins
    return res


def _write_hypridle(dim_m: int, lock_m: int, dpms_m: int, susp_m: int, screensaver_m: int = 0) -> None:
    parts = ["""# Автоматическое приглушение, режим ожидания, блокировка и сон (управляется из Центра настроек)

general {
    lock_cmd = ~/.config/ascii-lock/lock.sh
    before_sleep_cmd = ~/.config/theme-hub/wallpaper-ctl.sh sleep-pause; loginctl lock-session
    after_sleep_cmd = niri msg action power-on-monitors; sleep 1 && ~/.config/theme-hub/wallpaper-ctl.sh power-sync
    ignore_dbus_inhibit = false
    ignore_systemd_inhibit = false
}
"""]
    if screensaver_m > 0:
        parts.append(f"""# {screensaver_m} мин бездействия -> экран ожидания ASCII Screensaver (выход без пароля; плавный переход в lockscreen)
listener {{
    timeout = {screensaver_m * 60}
    on-timeout = ~/.config/ascii-lock/lock.sh --screensaver
}}
""")
    if dim_m > 0:
        parts.append(f"""# {dim_m} мин бездействия -> приглушить подсветку до 15%
listener {{
    timeout = {dim_m * 60}
    on-timeout = brightnessctl -s set 15%
    on-resume = brightnessctl -r
}}
""")
    if lock_m > 0:
        parts.append(f"""# {lock_m} мин -> заблокировать экран (при активном screensaver — бесшовный переход по SIGUSR1)
listener {{
    timeout = {lock_m * 60}
    on-timeout = loginctl lock-session
}}
""")
    if dpms_m > 0:
        parts.append(f"""# {dpms_m} мин -> выключить матрицу
listener {{
    timeout = {dpms_m * 60}
    on-timeout = niri msg action power-off-monitors
    on-resume = niri msg action power-on-monitors && brightnessctl -r
}}
""")
    if susp_m > 0:
        parts.append(f"""# {susp_m} мин -> сон ТОЛЬКО при работе от батареи
listener {{
    timeout = {susp_m * 60}
    on-timeout = sh -c '"$HOME/.config/niri/suspend-if-battery.sh"'
}}
""")
    atomic_write(HYPRIDLE_CFG, "\n".join(parts))
    run_cmd(["pkill", "-x", "hypridle"], timeout=1.5)
    spawn_bg(["hypridle"])


def build_power_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Питание и сон", icon_name="battery-good-symbolic")

    # Группа 1: Профиль и статус батареи
    prof_group = Adw.PreferencesGroup(title="Режим производительности и батарея")
    page.add(prof_group)

    status_row = Adw.ActionRow(title="Состояние батареи и питания", subtitle="Загрузка телеметрии…")
    refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER)
    refresh_btn.set_tooltip_text("Обновить показатели")
    status_row.add_suffix(refresh_btn)
    prof_group.add(status_row)

    profiles = [
        ("power-saver", "Экономия (тихий режим, максимум автономности)"),
        ("balanced", "Баланс (универсальный)"),
        ("performance", "Производительность (максимум CPU/GPU)"),
    ]
    prof_row = Adw.ComboRow(title="Профиль питания")
    prof_row.set_model(Gtk.StringList.new([lbl for _, lbl in profiles]))
    _, cur_prof, _ = run_cmd(["powerprofilesctl", "get"], timeout=1.5)
    p_idx = next((i for i, (k, _) in enumerate(profiles) if k == cur_prof), 1)
    prof_row.set_selected(p_idx)
    updating = [False]

    def _on_prof(row, _pspec):
        if updating[0]:
            return
        prof = profiles[row.get_selected()][0]
        run_cmd(["powerprofilesctl", "set", prof], timeout=3.0)
        spawn_bg(["eww", "update", f"power_profile={prof}"])
        win.show_toast(f"Профиль питания: {prof}")

    prof_row.connect("notify::selected", _on_prof)
    prof_group.add(prof_row)

    # Динамический лимит заряда батареи (sysfs charge_control_end_threshold для любой BAT0/BAT1/... + asusctl fallback)
    import battery_ctl as _bctl
    _cur_thr, _bat_info = _bctl.read_charge_threshold()
    _has_asusctl = bool(shutil.which("asusctl"))
    if (_bat_info and _bat_info.supports_threshold) or _has_asusctl:
        lim_opts = ["60", "80", "100"]
        cur_lim = str(_cur_thr) if _cur_thr is not None else ""
        if not cur_lim and _has_asusctl:
            _, b_info_out, _ = run_cmd(["asusctl", "battery", "info"], timeout=2.0)
            cur_lim_m = re.search(r"(\d+)\s*%", b_info_out or "")
            cur_lim = cur_lim_m.group(1) if cur_lim_m else "80"
        if cur_lim not in lim_opts:
            cur_lim = "80"

        bat_tag = _bat_info.name if (_bat_info and _bat_info.supports_threshold) else "ASUS"
        lim_row = Adw.ComboRow(
            title=f"Лимит заряда батареи ({bat_tag})",
            subtitle="Бережёт аккумулятор при постоянной работе от сети",
        )
        lim_row.set_model(Gtk.StringList.new([f"{p}%" for p in lim_opts]))
        lim_row.set_selected(lim_opts.index(cur_lim))

        def _on_bat_limit_changed(r, _pspec):
            val = int(lim_opts[r.get_selected()])
            def _worker():
                def _priv_write(p: Path, v: int) -> tuple[bool, str]:
                    return run_privileged_helper(["battery-limit", p.parent.name, str(v)], timeout=15.0)
                res = _bctl.set_charge_threshold(
                    val,
                    privileged_writer=_priv_write,
                    asusctl_runner=_bctl.default_asusctl_runner if _has_asusctl else None,
                )
                GLib.idle_add(win.show_toast, res.message)
            threading.Thread(target=_worker, daemon=True).start()

        lim_row.connect("notify::selected", _on_bat_limit_changed)
        prof_group.add(lim_row)
    elif _bat_info is not None:
        _cons_val, _cons_path = _bctl.read_lenovo_conservation()
        if _cons_path is not None:
            cons_row = Adw.SwitchRow(
                title="Режим сохранения батареи (Lenovo)",
                subtitle="Ограничивает заряд (~60–80%) при постоянной работе от сети (ideapad_acpi)",
            )
            cons_row.set_active(bool(_cons_val))
            _cons_busy = {"v": False}

            def _on_cons_toggled(sw, _pspec):
                if _cons_busy["v"]:
                    return
                want = sw.get_active()
                def _worker():
                    res = _bctl.set_lenovo_conservation(
                        want,
                        privileged_writer=lambda _p, v: run_privileged_helper(["lenovo-conservation", str(v)], timeout=15.0),
                    )
                    def _done():
                        if not res.ok:
                            _cons_busy["v"] = True
                            sw.set_active(not want)
                            _cons_busy["v"] = False
                        win.show_toast(res.message)
                        return False
                    GLib.idle_add(_done)
                threading.Thread(target=_worker, daemon=True).start()

            cons_row.connect("notify::active", _on_cons_toggled)
            prof_group.add(cons_row)
        else:
            nosup_row = Adw.ActionRow(
                title=f"Лимит заряда батареи ({_bat_info.name})",
                subtitle="Ограничение заряда не поддерживается ядром/контроллером для этой батареи",
            )
            prof_group.add(nosup_row)

    if _has_asusctl:
        one_row = Adw.ActionRow(
            title="Разовый полный заряд до 100%",
            subtitle="Один раз зарядит до 100% перед поездкой",
        )
        one_b = Gtk.Button(label="Включить", valign=Gtk.Align.CENTER)
        one_b.add_css_class("suggested-action")
        one_b.connect("clicked", lambda *_: (
            run_cmd(["asusctl", "battery", "oneshot"], timeout=3.0),
            win.show_toast("Включён разовый заряд до 100%"),
        ))
        one_row.add_suffix(one_b)
        prof_group.add(one_row)

        kbd_levels = [("off", "Выкл"), ("low", "Низкая"), ("med", "Средняя"), ("high", "Высокая")]
        kbd_row = Adw.ComboRow(title="Подсветка клавиатуры (ASUS)")
        kbd_row.set_model(Gtk.StringList.new([lbl for _, lbl in kbd_levels]))
        _, kbd_out, _ = run_cmd(["asusctl", "leds", "get"], timeout=2.0)
        cur_kbd = kbd_out.split()[-1].lower() if kbd_out else "off"
        kbd_row.set_selected(next((i for i, (k, _) in enumerate(kbd_levels) if k == cur_kbd), 0))
        kbd_row.connect("notify::selected", lambda r, _: (
            run_cmd(["asusctl", "leds", "set", kbd_levels[r.get_selected()][0]], timeout=2.0),
            win.show_toast(f"Подсветка клавиатуры: {kbd_levels[r.get_selected()][1]}"),
        ))
        prof_group.add(kbd_row)

    def _refresh_bat_async(*_):
        def _w():
            rc, out, _ = run_cmd(["python3", str(EWW_SCRIPTS / "battery-popup.py"), "dump"], timeout=4.0)
            if rc == 0 and out:
                try:
                    d = json.loads(out)
                    sub = f"{d.get('charge', '—')} · Здоровье {d.get('health', '—')} · Лимит {d.get('limit_label', '—')} · {d.get('power', '—')}"
                    GLib.idle_add(status_row.set_subtitle, i18n.tr(sub))
                    return
                except Exception:
                    pass
            GLib.idle_add(status_row.set_subtitle, i18n.tr("Не удалось получить данные батареи"))
        threading.Thread(target=_w, daemon=True).start()

    refresh_btn.connect("clicked", _refresh_bat_async)
    _refresh_bat_async()

    # Группа 2: Таймеры бездействия (Hypridle)
    idle_group = Adw.PreferencesGroup(
        title="Автоблокировка и сон (Hypridle)",
        description="0 — отключить шаг",
    )
    page.add(idle_group)

    idle_vals = _parse_hypridle_timeouts()
    ss_sc = make_slider_row(idle_group, "Режим ожидания (Screensaver)", "ASCII-заставка без пароля с плавным переходом в lockscreen (мин)", 0, 30, 1, idle_vals["screensaver"], lambda v: idle_vals.__setitem__("screensaver", int(round(v))), fmt=lambda v: "Выкл" if int(round(v)) == 0 else f"{int(round(v))} м")
    dim_sc = make_slider_row(idle_group, "Приглушать экран", "Снижает яркость до 15% при простое (мин)", 0, 30, 1, idle_vals["dim"], lambda v: idle_vals.__setitem__("dim", int(round(v))), fmt=lambda v: "Выкл" if int(round(v)) == 0 else f"{int(round(v))} м")
    lock_sc = make_slider_row(idle_group, "Блокировать экран", "Запуск ASCII-экрана блокировки (мин)", 0, 60, 1, idle_vals["lock"], lambda v: idle_vals.__setitem__("lock", int(round(v))), fmt=lambda v: "Выкл" if int(round(v)) == 0 else f"{int(round(v))} м")
    dpms_sc = make_slider_row(idle_group, "Выключать дисплей", "Отключение питания матрицы (мин)", 0, 60, 1, idle_vals["dpms"], lambda v: idle_vals.__setitem__("dpms", int(round(v))), fmt=lambda v: "Выкл" if int(round(v)) == 0 else f"{int(round(v))} м")
    susp_sc = make_slider_row(idle_group, "Сон от батареи", "Автосон при работе без зарядки (мин)", 0, 120, 5, idle_vals["suspend"], lambda v: idle_vals.__setitem__("suspend", int(round(v))), fmt=lambda v: "Выкл" if int(round(v)) == 0 else f"{int(round(v))} м")
    _ = (ss_sc, dim_sc, lock_sc, dpms_sc, susp_sc)

    save_idle_row = Adw.ActionRow(title="Применить расписание бездействия", subtitle="Сохраняет настройки и перезапускает hypridle")
    save_idle_btn = Gtk.Button(label="Применить", valign=Gtk.Align.CENTER)
    save_idle_btn.add_css_class("suggested-action")
    save_idle_btn.connect("clicked", lambda *_: (
        _write_hypridle(idle_vals["dim"], idle_vals["lock"], idle_vals["dpms"], idle_vals["suspend"], idle_vals["screensaver"]),
        win.show_toast("Таймеры Hypridle обновлены"),
    ))
    save_idle_row.add_suffix(save_idle_btn)
    idle_group.add(save_idle_row)

    # Группа 3: Таймер выключения ПК
    timer_group = Adw.PreferencesGroup(title="Таймер выключения компьютера")
    page.add(timer_group)

    t_status_row = Adw.ActionRow(title="Текущий таймер", subtitle="Проверка…")
    cancel_t_btn = Gtk.Button(label="Отменить", valign=Gtk.Align.CENTER)
    cancel_t_btn.add_css_class("destructive-action")

    def _sync_timer_lbl():
        _, lbl, _ = run_cmd([str(EWW_SCRIPTS / "shutdown-timer.sh"), "label"], timeout=1.5)
        if lbl:
            t_status_row.set_subtitle(f"Активен · {lbl}")
            cancel_t_btn.set_sensitive(True)
        else:
            t_status_row.set_subtitle("Таймер выключения не запущен")
            cancel_t_btn.set_sensitive(False)

    def _set_timer(mins: int):
        run_cmd([str(EWW_SCRIPTS / "power-popup.sh"), "timer", str(mins)], timeout=3.0)
        _sync_timer_lbl()
        win.show_toast(f"Выключение запланировано через {mins} мин")

    cancel_t_btn.connect("clicked", lambda *_: (
        run_cmd([str(EWW_SCRIPTS / "power-popup.sh"), "cancel-timer"], timeout=3.0),
        _sync_timer_lbl(),
        win.show_toast("Таймер выключения отменён"),
    ))
    t_status_row.add_suffix(cancel_t_btn)
    timer_group.add(t_status_row)
    _sync_timer_lbl()

    q_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, homogeneous=True)
    q_box.set_margin_top(6)
    q_box.set_margin_bottom(6)
    for mins, label in ((15, "15 мин"), (30, "30 мин"), (60, "1 час"), (120, "2 часа"), (180, "3 часа")):
        b = Gtk.Button(label=label)
        b.connect("clicked", lambda _b, m=mins: _set_timer(m))
        q_box.append(b)
    timer_group.add(q_box)

    custom_t = Adw.SpinRow.new_with_range(1, 1440, 5)
    custom_t.set_title("Своё время (минуты)")
    custom_t.set_value(45)
    start_ct = Gtk.Button(label="Запустить", valign=Gtk.Align.CENTER)
    start_ct.add_css_class("suggested-action")
    start_ct.connect("clicked", lambda *_: _set_timer(int(round(custom_t.get_value()))))
    custom_t.add_suffix(start_ct)
    timer_group.add(custom_t)

    return page


# ============================================================= 3. ВРЕМЯ И ДАТА
def _read_timedate() -> dict:
    _, out, _ = run_cmd(["timedatectl", "show"], timeout=2.0)
    res: dict[str, str] = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            res[k.strip()] = v.strip()
    return res


def _run_timedatectl(args: list[str]) -> tuple[bool, str]:
    rc, out, err = run_cmd(["timedatectl"] + args, timeout=4.0)
    if rc == 0:
        return True, out
    if shutil.which("pkexec"):
        rc2, out2, err2 = run_cmd(["pkexec", "timedatectl"] + args, timeout=30.0)
        return rc2 == 0, (err2 or out2)
    return False, (err or out)


def build_time_page(win) -> Adw.PreferencesPage:
    import i18n
    page = Adw.PreferencesPage(title="Язык и время", icon_name="preferences-system-time-symbolic")
    td = _read_timedate()
    st = load_sys_state()

    # Группа 0: Язык оболочки и системная локаль
    lang_group = Adw.PreferencesGroup(title="Язык интерфейса и системы")
    page.add(lang_group)

    ui_langs = i18n.SUPPORTED_UI_LANGS
    ui_lang_row = Adw.ComboRow(
        title="Язык оболочки (Центр настроек, Eww, SwayNC)",
        subtitle="Меняет язык настроек, панели Eww и уведомлений",
    )
    ui_lang_row.set_model(Gtk.StringList.new([lbl for _, lbl in ui_langs]))
    cur_ul = i18n.get_ui_lang()
    ui_lang_row.set_selected(next((i for i, (k, _) in enumerate(ui_langs) if k == cur_ul), 0))

    def _on_ui_lang(row, _pspec):
        code = ui_langs[row.get_selected()][0]
        if code == i18n.get_ui_lang():
            return
        win.set_ui_language(code)

    ui_lang_row.connect("notify::selected", _on_ui_lang)
    lang_group.add(ui_lang_row)

    sys_locs, cur_sys_loc = i18n.list_installed_locales()
    sys_loc_row = Adw.ComboRow(
        title="Системная локаль Linux (LANG)",
        subtitle="Для всех приложений (нужен перезаход в сессию)",
    )
    sys_loc_row.set_model(Gtk.StringList.new(sys_locs))
    if cur_sys_loc in sys_locs:
        sys_loc_row.set_selected(sys_locs.index(cur_sys_loc))

    loc_busy = [False]

    def _on_sys_loc(row, _pspec):
        if i18n.SUPPRESS_SIGNALS or loc_busy[0]:
            return
        idx = row.get_selected()
        if not (0 <= idx < len(sys_locs)):
            return
        loc = sys_locs[idx]
        _, cur_now = i18n.list_installed_locales()
        if loc == cur_now:
            return
        loc_busy[0] = True
        row.set_sensitive(False)

        def _w():
            ok, err = i18n.set_system_locale(loc)

            def _done():
                row.set_sensitive(True)
                if not ok:
                    if cur_now in sys_locs:
                        row.set_selected(sys_locs.index(cur_now))
                    win.show_toast(f"Ошибка локали: {err[:70]}" if err else "Смена локали отменена")
                else:
                    win.show_toast(f"Системная локаль: {loc} (перезайдите в сессию)")
                loc_busy[0] = False
                return False

            GLib.idle_add(_done)

        threading.Thread(target=_w, daemon=True).start()

    sys_loc_row.connect("notify::selected", _on_sys_loc)
    lang_group.add(sys_loc_row)

    # Крупные живые часы
    clock_group = Adw.PreferencesGroup(title="Текущее системное время")
    page.add(clock_group)

    clock_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    clock_card.add_css_class("theme-card")
    big_lbl = Gtk.Label(label=time.strftime("%H:%M:%S"), xalign=0.0)
    big_lbl.add_css_class("big-clock-lbl")
    date_lbl = Gtk.Label(
        label=i18n.tr(f"{time.strftime('%A, %d.%m.%Y')}  ·  {td.get('Timezone', 'UTC')}"),
        xalign=0.0,
    )
    date_lbl.add_css_class("theme-sub")
    clock_card.append(big_lbl)
    clock_card.append(date_lbl)
    clock_group.add(clock_card)

    def _tick_clock() -> bool:
        if win.get_visible() and win.current_page_id == "time":
            big_lbl.set_label(time.strftime("%H:%M:%S"))
        return True

    GLib.timeout_add(1000, _tick_clock)

    # Синхронизация и часовой пояс
    sync_group = Adw.PreferencesGroup(
        title="Синхронизация и часовой пояс",
        description="Синхронизация времени и часовой пояс",
    )
    page.add(sync_group)

    ntp_on = td.get("NTP", "yes") == "yes"
    ntp_row = Adw.SwitchRow(
        title="Автосинхронизация времени по сети (NTP)",
        subtitle="Автоматически поддерживает точное время через интернет",
    )
    ntp_row.set_active(ntp_on)

    manual_row = Adw.EntryRow(title="Ручная дата и время (ГГГГ-ММ-ДД ЧЧ:ММ:СС)")
    manual_row.set_text(time.strftime("%Y-%m-%d %H:%M:%S"))
    manual_row.set_sensitive(not ntp_on)
    set_time_btn = Gtk.Button(label="Установить", valign=Gtk.Align.CENTER)
    set_time_btn.connect("clicked", lambda *_: _apply_manual_time())
    manual_row.add_suffix(set_time_btn)

    def _apply_manual_time():
        val = manual_row.get_text().strip()
        def _worker():
            ok, err = _run_timedatectl(["set-time", val])
            GLib.idle_add(win.show_toast, "Время обновлено" if ok else f"Ошибка: {err[:80]}")
        threading.Thread(target=_worker, daemon=True).start()

    def _on_ntp(row, _pspec):
        want = row.get_active()
        def _worker():
            ok, err = _run_timedatectl(["set-ntp", "true" if want else "false"])
            def _ui():
                if ok:
                    manual_row.set_sensitive(not want)
                    win.show_toast("NTP синхронизация " + ("включена" if want else "отключена"))
                else:
                    win.show_toast(f"Не удалось изменить NTP: {err[:70]}")
                return False
            GLib.idle_add(_ui)
        threading.Thread(target=_worker, daemon=True).start()

    ntp_row.connect("notify::active", _on_ntp)
    sync_group.add(ntp_row)
    sync_group.add(manual_row)

    popular_tz = [
        "Europe/Moscow", "Europe/Minsk", "Europe/Kaliningrad", "Europe/Samara",
        "Asia/Yekaterinburg", "Asia/Novosibirsk", "Asia/Almaty", "Europe/Kyiv",
        "Europe/Warsaw", "Europe/Berlin", "Europe/London", "America/New_York", "UTC",
    ]
    cur_tz = td.get("Timezone", "Europe/Moscow")
    if cur_tz and cur_tz not in popular_tz:
        popular_tz.insert(0, cur_tz)

    tz_row = Adw.ComboRow(title="Часовой пояс")
    tz_row.set_model(Gtk.StringList.new(popular_tz))
    if cur_tz in popular_tz:
        tz_row.set_selected(popular_tz.index(cur_tz))

    def _on_tz(row, _pspec):
        tz = popular_tz[row.get_selected()]
        def _worker():
            if tz == _read_timedate().get("Timezone"):
                return
            ok, err = _run_timedatectl(["set-timezone", tz])
            def _ui():
                if ok:
                    date_lbl.set_label(f"{time.strftime('%A, %d.%m.%Y')}  ·  {tz}")
                    win.show_toast(f"Часовой пояс: {tz}")
                else:
                    win.show_toast(f"Ошибка смены пояса: {err[:70]}")
                return False
            GLib.idle_add(_ui)
        threading.Thread(target=_worker, daemon=True).start()

    tz_row.connect("notify::selected", _on_tz)
    sync_group.add(tz_row)

    rtc_row = Adw.SwitchRow(
        title="Аппаратные часы (RTC) в локальном времени",
        subtitle="Если в dual-boot с Windows сбивается время",
    )
    rtc_row.set_active(td.get("LocalRTC", "no") == "yes")
    def _on_rtc(r, _pspec):
        want_local = "1" if r.get_active() else "0"
        def _worker():
            ok, err = _run_timedatectl(["set-local-rtc", want_local, "--adjust-system-clock"])
            GLib.idle_add(win.show_toast, "RTC обновлён" if ok else f"Ошибка RTC: {err[:70]}")
        threading.Thread(target=_worker, daemon=True).start()
    rtc_row.connect("notify::active", _on_rtc)
    sync_group.add(rtc_row)

    # Раскладка клавиатуры
    kbd_group = Adw.PreferencesGroup(title="Язык ввода и раскладка (Niri)")
    page.add(kbd_group)

    xkb_opts = [
        ("grp:alt_shift_toggle", "Alt + Shift"),
        ("grp:win_space_toggle", "Super (Win) + Пробел"),
        ("grp:ctrl_shift_toggle", "Ctrl + Shift"),
        ("grp:caps_toggle", "Caps Lock"),
    ]
    xkb_row = Adw.ComboRow(title="Переключение раскладки EN / RU")
    xkb_row.set_model(Gtk.StringList.new([lbl for _, lbl in xkb_opts]))
    cur_xkb = str(st.get("xkb_options", "grp:alt_shift_toggle"))
    xkb_row.set_selected(next((i for i, (k, _) in enumerate(xkb_opts) if k == cur_xkb), 0))

    def _on_xkb(row, _pspec):
        st["xkb_options"] = xkb_opts[row.get_selected()][0]
        ok, msg = write_niri_settings_kdl(st)
        win.show_toast(f"Переключение раскладки: {xkb_opts[row.get_selected()][1]}" if ok else f"Ошибка: {msg[:70]}")

    xkb_row.connect("notify::selected", _on_xkb)
    kbd_group.add(xkb_row)

    num_row = Adw.SwitchRow(title="Включать NumLock при старте")
    num_row.set_active(bool(st.get("numlock", True)))
    num_row.connect("notify::active", lambda r, _: (
        st.__setitem__("numlock", bool(r.get_active())),
        write_niri_settings_kdl(st),
        win.show_toast("Настройка NumLock сохранена"),
    ))
    kbd_group.add(num_row)

    return page


# ============================================================= 4. УВЕДОМЛЕНИЯ (SWAYNC)
def _load_swaync() -> dict:
    if SWAYNC_CFG.is_file():
        try:
            return json.loads(SWAYNC_CFG.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_swaync(cfg: dict) -> None:
    atomic_write(SWAYNC_CFG, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    spawn_bg(["swaync-client", "-R"])


def build_notifications_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Уведомления", icon_name="preferences-system-notifications-symbolic")
    cfg = _load_swaync()
    updating = [False]

    ctrl_group = Adw.PreferencesGroup(
        title="Управление уведомлениями (SwayNC)",
        description="Применяется мгновенно без перезапуска сессии",
    )
    page.add(ctrl_group)

    _, dnd_out, _ = run_cmd(["swaync-client", "-D"], timeout=1.5)
    dnd_row = Adw.SwitchRow(
        title="Режим «Не беспокоить» (DND)",
        subtitle="Скрывает всплывающие уведомления (остаются в центре)",
    )
    dnd_row.set_active(dnd_out.lower() == "true")
    dnd_row.connect("notify::active", lambda r, _: spawn_bg(["swaync-client", "-d", "-sw"]))
    ctrl_group.add(dnd_row)

    test_row = Adw.ActionRow(title="Тестовое уведомление", subtitle="Показывает пример всплывающей карточки SwayNC")
    test_btn = Gtk.Button(label="Отправить", valign=Gtk.Align.CENTER)
    test_btn.add_css_class("suggested-action")
    test_btn.connect("clicked", lambda *_: spawn_bg([
        "notify-send", "-a", "Центр настроек",
        "Проверка уведомлений", "Так сейчас выглядят уведомления SwayNC",
    ]))
    test_row.add_suffix(test_btn)
    ctrl_group.add(test_row)

    clr_row = Adw.ActionRow(title="Очистить историю уведомлений", subtitle="Удаляет все накопленные карточки из бокового центра")
    clr_btn = Gtk.Button(label="Очистить все", valign=Gtk.Align.CENTER)
    clr_btn.connect("clicked", lambda *_: (
        spawn_bg(["swaync-client", "-C"]),
        win.show_toast("Уведомления очищены"),
    ))
    clr_row.add_suffix(clr_btn)
    ctrl_group.add(clr_row)

    # Позиция и размеры
    pos_group = Adw.PreferencesGroup(title="Расположение и размеры")
    page.add(pos_group)

    pos_x_opts = [("right", "Справа"), ("left", "Слева"), ("center", "По центру")]
    pos_y_opts = [("top", "Сверху"), ("bottom", "Снизу")]

    def _combo(title: str, opts: list[tuple[str, str]], key: str, default: str):
        row = Adw.ComboRow(title=title)
        row.set_model(Gtk.StringList.new([lbl for _, lbl in opts]))
        cur = str(cfg.get(key, default))
        row.set_selected(next((i for i, (k, _) in enumerate(opts) if k == cur), 0))

        def _ch(r, _):
            if updating[0]:
                return
            cfg[key] = opts[r.get_selected()][0]
            _save_swaync(cfg)
            win.show_toast("Настройки SwayNC применены")

        row.connect("notify::selected", _ch)
        pos_group.add(row)

    _combo("Всплывающие уведомления (по горизонтали)", pos_x_opts, "positionX", "right")
    _combo("Всплывающие уведомления (по вертикали)", pos_y_opts, "positionY", "top")
    _combo("Центр уведомлений (сторона экрана)", pos_x_opts, "control-center-positionX", "right")

    s_timer = [0]

    def _debounced_save():
        if s_timer[0]:
            GLib.source_remove(s_timer[0])

        def _do():
            s_timer[0] = 0
            _save_swaync(cfg)
            return False

        s_timer[0] = GLib.timeout_add(220, _do)

    make_slider_row(
        pos_group, "Ширина уведомлений", "Ширина всплывающих карточек (px)",
        300, 600, 10, int(cfg.get("notification-window-width", 430)),
        lambda v: (cfg.__setitem__("notification-window-width", int(round(v))), _debounced_save()),
    )
    make_slider_row(
        pos_group, "Ширина центра уведомлений", "Боковая панель SwayNC (px)",
        340, 620, 10, int(cfg.get("control-center-width", 460)),
        lambda v: (cfg.__setitem__("control-center-width", int(round(v))), _debounced_save()),
    )

    # Таймауты и поведение
    beh_group = Adw.PreferencesGroup(title="Длительность показа и поведение")
    page.add(beh_group)

    make_slider_row(
        beh_group, "Обычные уведомления", "Время показа до автоскрытия (сек)",
        2, 30, 1, int(cfg.get("timeout", 8)),
        lambda v: (cfg.__setitem__("timeout", int(round(v))), _debounced_save()),
        fmt=lambda v: f"{int(round(v))} с",
    )
    make_slider_row(
        beh_group, "Низкий приоритет", "Время показа фоновых уведомлений (сек)",
        1, 20, 1, int(cfg.get("timeout-low", 5)),
        lambda v: (cfg.__setitem__("timeout-low", int(round(v))), _debounced_save()),
        fmt=lambda v: f"{int(round(v))} с",
    )
    make_slider_row(
        beh_group, "Критические уведомления", "0 = не скрывать автоматически (сек)",
        0, 60, 1, int(cfg.get("timeout-critical", 0)),
        lambda v: (cfg.__setitem__("timeout-critical", int(round(v))), _debounced_save()),
        fmt=lambda v: "∞" if int(round(v)) == 0 else f"{int(round(v))} с",
    )

    for key, title, sub, default in (
        ("notification-grouping", "Группировать по приложениям", "Складывает однотипные уведомления в стопку", True),
        ("relative-timestamps", "Относительное время", "Показывать «5 мин назад» вместо точного времени", True),
        ("hide-on-action", "Скрывать центр после клика по уведомлению", "Автоматически закрывает боковую панель при переходе", True),
        ("hide-on-clear", "Скрывать центр после «Очистить все»", "Закрывает панель, когда список пуст", False),
    ):
        sw = Adw.SwitchRow(title=title, subtitle=sub)
        sw.set_active(bool(cfg.get(key, default)))
        sw.connect("notify::active", lambda r, _, k=key: (cfg.__setitem__(k, bool(r.get_active())), _save_swaync(cfg)))
        beh_group.add(sw)

    return page


# ============================================================= 5. ГОРЯЧИЕ КЛАВИШИ (NIRI)
_BIND_LINE_RE = re.compile(
    r'^(\s*)([A-Za-z0-9_+]+)'
    r'((?:\s+[A-Za-z0-9_-]+=(?:"[^"]*"|\S+))*)'
    r'\s*\{\s*([^}]+?)\s*\}\s*$'
)


def _parse_niri_binds() -> list[dict]:
    if not NIRI_CFG.is_file():
        return []
    lines = NIRI_CFG.read_text(encoding="utf-8").splitlines()
    in_binds = False
    depth = 0
    binds: list[dict] = []
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not in_binds:
            if re.match(r"^binds\s*\{", stripped):
                in_binds = True
                depth = 1
            continue
        # Считаем фигурные скобки вне комментариев
        code = stripped.split("//", 1)[0]
        if not code.strip():
            continue
        m = _BIND_LINE_RE.match(line)
        if m and depth == 1:
            indent, combo, props, action = m.groups()
            title_m = re.search(r'hotkey-overlay-title="([^"]*)"', props)
            binds.append({
                "line_idx": idx,
                "indent": indent,
                "combo": combo,
                "props": props.strip(),
                "title": title_m.group(1) if title_m else "",
                "action": action.strip(),
            })
        depth += code.count("{") - code.count("}")
        if depth <= 0:
            break
    return binds


def _format_bind_line(indent: str, combo: str, title: str, extra_props: str, action: str) -> str:
    # Обновляем или добавляем hotkey-overlay-title
    props = re.sub(r'\s*hotkey-overlay-title=(?:"[^"]*"|null)', "", extra_props or "").strip()
    if title.strip():
        safe_t = title.strip().replace('"', "'")
        props = f'hotkey-overlay-title="{safe_t}"' + (f" {props}" if props else "")
    act = action.strip()
    if not act.endswith(";"):
        act += ";"
    prop_part = f" {props}" if props else ""
    return f"{indent}{combo}{prop_part} {{ {act} }}"


def _save_niri_bind_edit(line_idx: int | None, new_line: str | None) -> tuple[bool, str]:
    """Безопасно правит/добавляет/удаляет хоткей в config.kdl с проверкой niri validate."""
    old_txt = NIRI_CFG.read_text(encoding="utf-8")
    lines = old_txt.splitlines()
    if line_idx is not None:
        if not (0 <= line_idx < len(lines)):
            return False, "Строка не найдена"
        if new_line is None:
            del lines[line_idx]
        else:
            lines[line_idx] = new_line
    else:
        # Вставляем перед закрывающей } блока binds
        in_binds = False
        depth = 0
        insert_at = None
        for i, ln in enumerate(lines):
            st = ln.strip()
            if not in_binds:
                if re.match(r"^binds\s*\{", st):
                    in_binds = True
                    depth = 1
                continue
            code = st.split("//", 1)[0]
            depth += code.count("{") - code.count("}")
            if depth <= 0:
                insert_at = i
                break
        if insert_at is None or new_line is None:
            return False, "Блок binds не найден в config.kdl"
        lines.insert(insert_at, new_line)

    atomic_write(NIRI_CFG, "\n".join(lines) + "\n")
    ok, msg = validate_niri()
    if not ok:
        atomic_write(NIRI_CFG, old_txt)
        return False, msg
    reload_niri()
    return True, "OK"


_GDK_KEY_MAP = {
    "Return": "Return", "KP_Enter": "Return", "Escape": "Escape", "space": "Space",
    "Tab": "Tab", "ISO_Left_Tab": "Tab", "BackSpace": "BackSpace", "Delete": "Delete",
    "Left": "Left", "Right": "Right", "Up": "Up", "Down": "Down",
    "Page_Up": "Page_Up", "Page_Down": "Page_Down", "Home": "Home", "End": "End",
    "slash": "Slash", "minus": "Minus", "equal": "Equal", "plus": "Equal",
    "comma": "Comma", "period": "Period", "grave": "Grave", "Print": "Print",
    "bracketleft": "BracketLeft", "bracketright": "BracketRight",
}
_MOD_KEYS = {
    Gdk.KEY_Super_L, Gdk.KEY_Super_R, Gdk.KEY_Control_L, Gdk.KEY_Control_R,
    Gdk.KEY_Alt_L, Gdk.KEY_Alt_R, Gdk.KEY_Shift_L, Gdk.KEY_Shift_R,
    Gdk.KEY_Meta_L, Gdk.KEY_Meta_R, Gdk.KEY_ISO_Level3_Shift,
}


def _gdk_to_niri_combo(keyval: int, state: Gdk.ModifierType) -> str | None:
    if keyval in _MOD_KEYS:
        return None
    parts: list[str] = []
    if state & Gdk.ModifierType.SUPER_MASK:
        parts.append("Mod")
    if state & Gdk.ModifierType.CONTROL_MASK:
        parts.append("Ctrl")
    if state & Gdk.ModifierType.ALT_MASK:
        parts.append("Alt")
    if state & Gdk.ModifierType.SHIFT_MASK:
        parts.append("Shift")

    name = Gdk.keyval_name(keyval) or ""
    if name in _GDK_KEY_MAP:
        k = _GDK_KEY_MAP[name]
    elif len(name) == 1 and name.isalpha():
        k = name.upper()
    elif len(name) == 1 and name.isdigit():
        k = name
    elif re.match(r"^F\d{1,2}$", name) or name.startswith("XF86"):
        k = name
    else:
        k = name
    if not k:
        return None
    parts.append(k)
    return "+".join(parts)


class HotkeyEditDialog(Adw.Window):
    """Диалог добавления/редактирования хоткея Niri с живым захватом клавиш."""

    def __init__(self, parent, item: dict | None, on_saved):
        super().__init__(transient_for=parent, modal=True)
        self.item = item
        self.on_saved = on_saved
        self._capturing = False
        self.set_title("Редактировать хоткей" if item else "Новый хоткей")
        self.set_default_size(460, 390)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        cancel_btn = Gtk.Button(label="Отмена")
        cancel_btn.connect("clicked", lambda *_: self.close())
        header.pack_start(cancel_btn)

        save_btn = Gtk.Button(label="Сохранить")
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", self._on_save)
        header.pack_end(save_btn)

        page = Adw.PreferencesPage()
        grp = Adw.PreferencesGroup(title="Комбинация и действие")
        page.add(grp)

        self.combo_row = Adw.EntryRow(title="Комбинация клавиш (Niri KDL)")
        self.combo_row.set_text(item["combo"] if item else "Mod+Shift+X")
        self.cap_btn = Gtk.Button(label="Захватить…", valign=Gtk.Align.CENTER)
        self.cap_btn.connect("clicked", self._toggle_capture)
        self.combo_row.add_suffix(self.cap_btn)
        grp.add(self.combo_row)

        self.title_row = Adw.EntryRow(title="Описание (необязательно)")
        self.title_row.set_text(item["title"] if item else "")
        grp.add(self.title_row)

        self.action_row = Adw.EntryRow(title="Действие Niri или команда")
        if item:
            self.action_row.set_text(item["action"].rstrip(";"))
        else:
            self.action_row.set_text('spawn-sh "kitty"')
        grp.add(self.action_row)

        hint_grp = Adw.PreferencesGroup(
            title="Подсказка",
            description='Для запуска программы пишите: spawn "firefox" или spawn-sh "команда с аргументами". Встроенные действия Niri: close-window, toggle-overview, toggle-window-floating и т.д.',
        )
        page.add(hint_grp)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_ctrl.connect("key-pressed", self._on_key_captured)
        self.add_controller(key_ctrl)

        toolbar.set_content(page)
        self.set_content(toolbar)

    def _toggle_capture(self, _btn):
        self._capturing = not self._capturing
        self.cap_btn.set_label("Нажмите клавиши…" if self._capturing else "Захватить…")

    def _on_key_captured(self, _ctrl, keyval, _keycode, state):
        if not self._capturing:
            return False
        if keyval == Gdk.KEY_Escape and not (state & (Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)):
            self._capturing = False
            self.cap_btn.set_label("Захватить…")
            return True
        combo = _gdk_to_niri_combo(keyval, state)
        if combo:
            self.combo_row.set_text(combo)
            self._capturing = False
            self.cap_btn.set_label("Захватить…")
            return True
        return True

    def _on_save(self, _btn):
        combo = self.combo_row.get_text().strip()
        action = self.action_row.get_text().strip()
        title = self.title_row.get_text().strip()
        if not combo or not action:
            return
        indent = self.item["indent"] if self.item else "    "
        extra = self.item["props"] if self.item else ""
        line = _format_bind_line(indent, combo, title, extra, action)
        ok, msg = _save_niri_bind_edit(self.item["line_idx"] if self.item else None, line)
        self.on_saved(ok, msg)
        if ok:
            self.close()


def build_hotkeys_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Горячие клавиши", icon_name="preferences-desktop-keyboard-shortcuts-symbolic")

    top_group = Adw.PreferencesGroup(
        title="Хоткеи Niri",
        description="Поиск и переназначение клавиш Niri",
    )
    page.add(top_group)

    bar_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    search = Gtk.SearchEntry(hexpand=True, placeholder_text="Поиск по клавише, названию или команде…")
    add_btn = Gtk.Button(label="+ Добавить")
    add_btn.add_css_class("suggested-action")
    bar_box.append(search)
    bar_box.append(add_btn)
    top_group.add(bar_box)

    list_group = Adw.PreferencesGroup()
    page.add(list_group)
    rows_holder: list[Gtk.Widget] = []

    def _rebuild_list(*_):
        for r in rows_holder:
            list_group.remove(r)
        rows_holder.clear()
        q = search.get_text().strip().lower()
        binds = _parse_niri_binds()
        shown = 0
        for b in binds:
            hay = f"{b['combo']} {b['title']} {b['action']}".lower()
            if q and q not in hay:
                continue
            title = b["title"] or b["action"].rstrip(";")
            sub = b["action"].rstrip(";") if b["title"] else ""
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(title)
            row.set_subtitle(sub)

            suffix = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
            k_lbl = Gtk.Label(label=b["combo"])
            k_lbl.add_css_class("keycap-badge")
            suffix.append(k_lbl)

            edit_b = Gtk.Button(icon_name="document-edit-symbolic")
            edit_b.add_css_class("flat")
            edit_b.set_tooltip_text("Изменить хоткей")
            edit_b.connect("clicked", lambda _b, it=b: _open_editor(it))
            suffix.append(edit_b)

            del_b = Gtk.Button(icon_name="user-trash-symbolic")
            del_b.add_css_class("flat")
            del_b.set_tooltip_text("Удалить хоткей")
            del_b.connect("clicked", lambda _b, it=b: _delete_bind(it))
            suffix.append(del_b)

            row.add_suffix(suffix)
            list_group.add(row)
            rows_holder.append(row)
            shown += 1
        list_group.set_title(f"Назначенные комбинации ({shown})")

    def _on_saved(ok: bool, msg: str):
        if ok:
            _rebuild_list()
            win.show_toast("Хоткеи Niri обновлены")
        else:
            win.show_toast(f"Ошибка валидации Niri: {msg[:80]}")

    def _open_editor(it: dict | None):
        dlg = HotkeyEditDialog(win, it, _on_saved)
        dlg.present()

    def _delete_bind(it: dict):
        ok, msg = _save_niri_bind_edit(it["line_idx"], None)
        _on_saved(ok, msg)

    add_btn.connect("clicked", lambda *_: _open_editor(None))
    search.connect("search-changed", _rebuild_list)
    _rebuild_list()
    return page


# ============================================================= 6. ВВОД И УСТРОЙСТВА
def _list_audio_sinks() -> tuple[list[tuple[str, str]], str]:
    _, def_sink, _ = run_cmd(["pactl", "get-default-sink"], timeout=1.5)
    _, out, _ = run_cmd(["pactl", "list", "sinks"], timeout=2.0)
    sinks: list[tuple[str, str]] = []
    cur_name = ""
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("Name:"):
            cur_name = s.split(":", 1)[1].strip()
        elif s.startswith("Description:") and cur_name:
            desc = s.split(":", 1)[1].strip()
            sinks.append((cur_name, desc))
            cur_name = ""
    return sinks, def_sink


def build_input_devices_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Ввод и устройства", icon_name="input-mouse-symbolic")
    st = load_sys_state()

    def _save_input():
        ok, msg = write_niri_settings_kdl(st)
        if not ok:
            win.show_toast(f"Ошибка Niri: {msg[:70]}")

    # Тачпад
    tp_group = Adw.PreferencesGroup(title="Тачпад")
    page.add(tp_group)

    for key, title, sub in (
        ("touchpad_tap", "Касание вместо клика (Tap to click)", "Лёгкое касание тачпада работает как ЛКМ"),
        ("touchpad_natural", "Естественная прокрутка", "Контент движется в сторону пальцев"),
        ("touchpad_dwt", "Отключать тачпад при наборе текста", "Защита от случайных касаний ладонью (DWT)"),
    ):
        sw = Adw.SwitchRow(title=title, subtitle=sub)
        sw.set_active(bool(st.get(key, True)))
        sw.connect("notify::active", lambda r, _, k=key: (st.__setitem__(k, bool(r.get_active())), _save_input()))
        tp_group.add(sw)

    tp_timer = [0]

    def _set_tp_acc(v: float):
        st["touchpad_accel"] = round(v, 2)
        if tp_timer[0]:
            GLib.source_remove(tp_timer[0])
        tp_timer[0] = GLib.timeout_add(200, lambda: (tp_timer.__setitem__(0, 0), _save_input(), False)[2])

    make_slider_row(
        tp_group, "Скорость указателя тачпада", "От -1.0 (медленно) до +1.0 (быстро)",
        -1.0, 1.0, 0.1, float(st.get("touchpad_accel", 0.0)), _set_tp_acc,
        fmt=lambda v: f"{v:+.1f}",
    )

    acc_profs = [("adaptive", "Адаптивное (с ускорением)"), ("flat", "Прямое (без ускорения)")]
    tp_prof_row = Adw.ComboRow(title="Профиль ускорения тачпада")
    tp_prof_row.set_model(Gtk.StringList.new([lbl for _, lbl in acc_profs]))
    tp_prof_row.set_selected(0 if st.get("touchpad_profile", "adaptive") == "adaptive" else 1)
    tp_prof_row.connect("notify::selected", lambda r, _: (
        st.__setitem__("touchpad_profile", acc_profs[r.get_selected()][0]),
        _save_input(),
    ))
    tp_group.add(tp_prof_row)

    # Мышь
    m_group = Adw.PreferencesGroup(title="Мышь и фокус окон")
    page.add(m_group)

    m_nat = Adw.SwitchRow(title="Естественная прокрутка колёсика мыши")
    m_nat.set_active(bool(st.get("mouse_natural", False)))
    m_nat.connect("notify::active", lambda r, _: (st.__setitem__("mouse_natural", bool(r.get_active())), _save_input()))
    m_group.add(m_nat)

    m_timer = [0]

    def _set_m_acc(v: float):
        st["mouse_accel"] = round(v, 2)
        if m_timer[0]:
            GLib.source_remove(m_timer[0])
        m_timer[0] = GLib.timeout_add(200, lambda: (m_timer.__setitem__(0, 0), _save_input(), False)[2])

    make_slider_row(
        m_group, "Скорость указателя мыши", "От -1.0 (медленно) до +1.0 (быстро)",
        -1.0, 1.0, 0.1, float(st.get("mouse_accel", 0.0)), _set_m_acc,
        fmt=lambda v: f"{v:+.1f}",
    )

    m_prof_row = Adw.ComboRow(title="Профиль ускорения мыши")
    m_prof_row.set_model(Gtk.StringList.new([lbl for _, lbl in acc_profs]))
    m_prof_row.set_selected(0 if st.get("mouse_profile", "adaptive") == "adaptive" else 1)
    m_prof_row.connect("notify::selected", lambda r, _: (
        st.__setitem__("mouse_profile", acc_profs[r.get_selected()][0]),
        _save_input(),
    ))
    m_group.add(m_prof_row)

    ffm_row = Adw.SwitchRow(
        title="Фокус следует за курсором мыши",
        subtitle="Активирует окно при наведении курсора без клика",
    )
    ffm_row.set_active(bool(st.get("focus_follows_mouse", True)))
    ffm_row.connect("notify::active", lambda r, _: (st.__setitem__("focus_follows_mouse", bool(r.get_active())), _save_input()))
    m_group.add(ffm_row)

    # Звук (PipeWire)
    aud_group = Adw.PreferencesGroup(title="Звук (PipeWire)")
    page.add(aud_group)

    _, vol_s, _ = run_cmd([str(EWW_SCRIPTS / "volume.sh")], timeout=1.5)
    try:
        cur_vol = max(0, min(100, int(vol_s)))
    except ValueError:
        cur_vol = 50
    v_timer = [0]

    def _set_vol(v: float):
        iv = max(0, min(100, int(round(v))))
        if v_timer[0]:
            GLib.source_remove(v_timer[0])
        v_timer[0] = GLib.timeout_add(60, lambda: (
            v_timer.__setitem__(0, 0),
            run_cmd(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{iv}%"], timeout=1.5),
            False,
        )[2])

    make_slider_row(
        aud_group, "Громкость вывода", "Основной уровень звука (%)",
        0, 100, 1, cur_vol, _set_vol, fmt=lambda v: f"{int(round(v))}%",
    )

    _, muted_s, _ = run_cmd([str(EWW_SCRIPTS / "volume-mute.sh")], timeout=1.5)
    mute_row = Adw.SwitchRow(title="Выключить звук (Mute)")
    mute_row.set_active(muted_s == "muted")
    mute_row.connect("notify::active", lambda r, _: run_cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if r.get_active() else "0"], timeout=1.5))
    aud_group.add(mute_row)

    sinks, def_sink = _list_audio_sinks()
    if sinks:
        sink_row = Adw.ComboRow(title="Устройство вывода")
        sink_row.set_model(Gtk.StringList.new([desc for _, desc in sinks]))
        s_idx = next((i for i, (nm, _) in enumerate(sinks) if nm == def_sink), 0)
        sink_row.set_selected(s_idx)
        sink_row.connect("notify::selected", lambda r, _: (
            run_cmd(["pactl", "set-default-sink", sinks[r.get_selected()][0]], timeout=2.0),
            win.show_toast(f"Вывод звука: {sinks[r.get_selected()][1][:36]}"),
        ))
        aud_group.add(sink_row)

    _, mic_s, _ = run_cmd([str(EWW_SCRIPTS / "mic-mute.sh")], timeout=1.5)
    mic_row = Adw.SwitchRow(title="Выключить микрофон (Mute)")
    mic_row.set_active(mic_s == "muted")
    mic_row.connect("notify::active", lambda r, _: run_cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1" if r.get_active() else "0"], timeout=1.5))
    aud_group.add(mic_row)

    if shutil.which("pavucontrol"):
        pavu_row = Adw.ActionRow(title="Расширенный микшер звука", subtitle="Тонкая настройка потоков в Pavucontrol")
        pavu_btn = Gtk.Button(label="Открыть", valign=Gtk.Align.CENTER)
        pavu_btn.connect("clicked", lambda *_: spawn_bg(["pavucontrol"]))
        pavu_row.add_suffix(pavu_btn)
        aud_group.add(pavu_row)

    # Сеть и Bluetooth
    net_group = Adw.PreferencesGroup(title="Сеть и Bluetooth")
    page.add(net_group)

    _, wifi_radio, _ = run_cmd(["nmcli", "radio", "wifi"], timeout=1.5)
    _, wifi_st, _ = run_cmd([str(EWW_SCRIPTS / "wifi.sh"), "status"], timeout=1.5)
    wifi_row = Adw.SwitchRow(title="Wi-Fi", subtitle=wifi_st or "Статус сети")
    wifi_row.set_active(wifi_radio == "enabled")
    wifi_row.connect("notify::active", lambda r, _: (
        run_cmd(["nmcli", "radio", "wifi", "on" if r.get_active() else "off"], timeout=3.0),
        win.show_toast("Wi-Fi " + ("включён" if r.get_active() else "выключен")),
    ))
    wifi_pick = Gtk.Button(label="Сети…", valign=Gtk.Align.CENTER)
    wifi_pick.connect("clicked", lambda *_: spawn_bg([str(EWW_SCRIPTS / "rofi-wifi.sh")]))
    wifi_row.add_suffix(wifi_pick)
    net_group.add(wifi_row)

    _, bt_st, _ = run_cmd([str(EWW_SCRIPTS / "bluetooth.sh"), "status"], timeout=1.5)
    bt_row = Adw.SwitchRow(title="Bluetooth", subtitle=bt_st or "Статус Bluetooth")
    bt_low = (bt_st or "").strip().lower()
    bt_row.set_active(bool(bt_low) and bt_low not in ("выключен", "off", "disabled", "нет", "недоступен"))
    bt_row.connect("notify::active", lambda r, _: (
        run_cmd(["bluetoothctl", "power", "on" if r.get_active() else "off"], timeout=3.0),
        win.show_toast("Bluetooth " + ("включён" if r.get_active() else "выключен")),
    ))
    bt_pick = Gtk.Button(label="Устройства…", valign=Gtk.Align.CENTER)
    bt_pick.connect("clicked", lambda *_: spawn_bg(["blueman-manager"] if shutil.which("blueman-manager") else [str(EWW_SCRIPTS / "rofi-bluetooth.sh")]))
    bt_row.add_suffix(bt_pick)
    net_group.add(bt_row)

    return page
