#!/usr/bin/env python3
"""
Theme Hub Engine — единый генератор и live-применитель тем и макетов для:
Eww (+ окна и SVG-иконки), Niri, SwayNC, Rofi, Kitty и Hyprlock.

Поддерживает:
- цветовые пресеты (~/.config/theme-hub/themes/*.json) и автопалитру из обоев;
- макеты интерфейса (~/.config/theme-hub/layouts/*.json) с кардинальной сменой вида;
- пользовательские конфиги-оверрайды (~/.config/theme-hub/overrides/<id>/).
"""

import colorsys
import configparser
import glob
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

HOME = Path.home()
CFG = HOME / ".config"
HUB_DIR = CFG / "theme-hub"
THEMES_DIR = HUB_DIR / "themes"
LAYOUTS_DIR = HUB_DIR / "layouts"
OVERRIDES_DIR = HUB_DIR / "overrides"
LAYOUT_OVERRIDES_DIR = HUB_DIR / "layout-overrides"
TPL_ICONS_DIR = HUB_DIR / "icon-templates"
TPL_ICONS_ASCII_DIR = HUB_DIR / "icon-templates-ascii"
STATE_PATH = HUB_DIR / "state.json"

ALLOWED_LAYOUT_FILES = (
    "eww.scss",
    "windows.yuck",
    "rofi.rasi",
    "rofi-full.rasi",
    "swaync.css",
    "niri.kdl",
)
VALID_BAR_EDGES = ("top", "bottom")
VALID_BAR_STYLES = ("floating", "dock", "sharp", "island", "crt", "cyber-glass")
VALID_ROFI_STYLES = ("showcase", "startmenu", "raycast", "spotlight", "crt", "cyber-hud")
ANIM_PRESETS = (
    ("smooth-spring", "Плавная пружина (macOS + шейдеры)"),
    ("bouncy-hypr", "Упругий баунс (Hyprland)"),
    ("cyber-crt", "Кибер-лучи (CRT ТВ-эффект)"),
    ("snappy", "Быстрый снап (минимум задержки)"),
    ("off", "Без анимаций"),
)

DEFAULT_STATE = {
    "theme": "monochrome",
    "layout": "floating-islands",
    "custom_accent": "",
    "ui_font": "Noto Sans",
    "ui_font_size": 13,
    "mono_font": "JetBrainsMono Nerd Font",
    "mono_font_size": 11,
    "bar_opacity": 0.62,
    "popup_opacity": 0.70,
    "term_opacity": 0.40,
    "gaps": 16,
    "radius": 10,
    "blur_passes": 3,
    "active_border": False,
    "border_bg_tint": False,
    "anim_preset": "smooth-spring",
    "anim_speed": 1.0,
    "apply_theme_wallpaper": True,
    "apply_layout_defaults": True,
    "bar_show_launcher": True,
    "bar_hover_workspaces": False,
    "bar_hover_brightness": False,
    "bar_hover_volume": False,
    "launcher_mode": "hud",
    "launcher_rofi_preset": "type-7/style-1.rasi",
    "launcher_custom_file": "",
}


def sync_bar_prefs_live(st: dict) -> None:
    """Мгновенно применяет настройки видимости и hover-режима виджетов панели Eww."""
    if not shutil.which("eww"):
        return
    vals = [
        f"bar_show_launcher={'true' if st.get('bar_show_launcher', True) else 'false'}",
        f"bar_hover_workspaces={'true' if st.get('bar_hover_workspaces', False) else 'false'}",
        f"bar_hover_brightness={'true' if st.get('bar_hover_brightness', False) else 'false'}",
        f"bar_hover_volume={'true' if st.get('bar_hover_volume', False) else 'false'}",
    ]
    try:
        subprocess.run(["eww", "update", *vals], capture_output=True, timeout=2.0)
    except (OSError, subprocess.SubprocessError):
        pass


HEX_RE = re.compile(r"^#?(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def is_valid_hex(h: str) -> bool:
    return isinstance(h, str) and bool(HEX_RE.match(h.strip()))


def normalize_hex(h: str, fallback: str = "#101012") -> str:
    if not is_valid_hex(h):
        return fallback
    s = h.strip().lstrip("#").lower()
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    return f"#{s}"


def hex_to_rgb(h: str) -> tuple[int, int, int]:
    s = normalize_hex(h).lstrip("#")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0,min(255,r)):02x}{max(0,min(255,g)):02x}{max(0,min(255,b)):02x}"


def rgba_css(h: str, alpha: float) -> str:
    r, g, b = hex_to_rgb(h)
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


def hex_alpha(h: str, alpha: float) -> str:
    r, g, b = hex_to_rgb(h)
    a = max(0, min(255, round(alpha * 255)))
    return f"#{r:02x}{g:02x}{b:02x}{a:02x}"


def luminance(h: str) -> float:
    r, g, b = hex_to_rgb(h)
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


def contrast_fg_for(accent_hex: str) -> str:
    return "#101012" if luminance(accent_hex) > 0.52 else "#f5f5f7"


def atomic_write(path: Path, content: str) -> bool:
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == content:
                return False
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return True


def load_state() -> dict:
    st = dict(DEFAULT_STATE)
    if STATE_PATH.exists():
        try:
            st.update(json.loads(STATE_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    return st


def save_state(st: dict) -> None:
    atomic_write(STATE_PATH, json.dumps(st, ensure_ascii=False, indent=2) + "\n")


def load_all_themes() -> dict[str, dict]:
    out: dict[str, dict] = {}
    THEMES_DIR.mkdir(parents=True, exist_ok=True)
    for p in sorted(THEMES_DIR.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if "id" in data:
                data["_file"] = str(p)
                out[data["id"]] = data
        except Exception:
            continue
    return out


def load_all_layouts() -> dict[str, dict]:
    out: dict[str, dict] = {}
    LAYOUTS_DIR.mkdir(parents=True, exist_ok=True)
    for p in sorted(LAYOUTS_DIR.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if "id" in data:
                data["_file"] = str(p)
                out[data["id"]] = data
        except Exception:
            continue
    if not out:
        out["floating-islands"] = {
            "id": "floating-islands",
            "name": "Парящие таблетки",
            "bar_edge": "top",
            "bar_height": 42,
            "rofi_style": "showcase",
        }
    return out


def build_ansi_from_colors(bg_alt: str, fg: str, accent: str) -> list[str]:
    r, g, b = [c / 255.0 for c in hex_to_rgb(accent)]
    dom_h, _, _ = colorsys.rgb_to_hsv(r, g, b)

    def hsv_hex(hh: float, ss: float, vv: float) -> str:
        rr, gg, bb = colorsys.hsv_to_rgb(hh % 1.0, max(0.0, min(1.0, ss)), max(0.0, min(1.0, vv)))
        return rgb_to_hex(round(rr * 255), round(gg * 255), round(bb * 255))

    return [
        bg_alt,
        hsv_hex(0.98, 0.62, 0.92),
        hsv_hex(0.34, 0.52, 0.86),
        hsv_hex(0.12, 0.58, 0.92),
        accent,
        hsv_hex((dom_h + 0.18) % 1.0, 0.52, 0.90),
        hsv_hex((dom_h - 0.14) % 1.0, 0.50, 0.88),
        fg,
        hsv_hex(dom_h, 0.18, 0.44),
        hsv_hex(0.98, 0.55, 0.97),
        hsv_hex(0.34, 0.48, 0.93),
        hsv_hex(0.12, 0.52, 0.96),
        hsv_hex(dom_h, 0.45, 0.97),
        hsv_hex((dom_h + 0.18) % 1.0, 0.45, 0.95),
        hsv_hex((dom_h - 0.14) % 1.0, 0.44, 0.94),
        "#ffffff",
    ]


CYR_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
})


def slugify(text: str) -> str:
    trans = text.strip().lower().translate(CYR_TRANSLIT)
    s = re.sub(r"[^a-z0-9_-]+", "-", trans).strip("-")
    if not s:
        s = f"custom-{int(time.time() * 100) % 100000}"
    return s[:40]


def _unique_theme_id(base_slug: str) -> str:
    existing = load_all_themes()
    cand = base_slug if base_slug.startswith("user-") else f"user-{base_slug}"
    if cand not in existing:
        return cand
    i = 2
    while f"{cand}-{i}" in existing:
        i += 1
    return f"{cand}-{i}"


def create_custom_theme(
    name: str,
    subtitle: str,
    bg: str,
    bg_alt: str,
    fg: str,
    accent: str,
    warn: str = "#ff7b7b",
    defaults: dict | None = None,
) -> dict:
    bg_c = normalize_hex(bg, "#101012")
    bg_alt_c = normalize_hex(bg_alt, "#202124")
    fg_c = normalize_hex(fg, "#e6e6e6")
    accent_c = normalize_hex(accent, "#88c0d0")
    warn_c = normalize_hex(warn, "#ff7b7b")

    tid = _unique_theme_id(slugify(name))
    theme = {
        "id": tid,
        "name": name.strip() or "Custom Theme",
        "subtitle": subtitle.strip() or "Пользовательская тема",
        "custom": True,
        "bg": bg_c,
        "bg_alt": bg_alt_c,
        "fg": fg_c,
        "accent": accent_c,
        "accent_fg": contrast_fg_for(accent_c),
        "warn": warn_c,
        "ansi": build_ansi_from_colors(bg_alt_c, fg_c, accent_c),
    }
    if defaults:
        theme["defaults"] = defaults
    out_path = THEMES_DIR / f"50-{tid}.json"
    atomic_write(out_path, json.dumps(theme, ensure_ascii=False, indent=2) + "\n")
    return theme


def import_theme_json(src_path: Path) -> tuple[dict | None, str]:
    try:
        data = json.loads(src_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, f"Некорректный JSON темы: {exc}"
    if not isinstance(data, dict):
        return None, "JSON темы должен быть объектом"
    for req in ("bg", "fg", "accent"):
        if req not in data or not is_valid_hex(data[req]):
            return None, f"Некорректный или отсутствующий цвет «{req}» (нужен #RRGGBB)"

    bg_c = normalize_hex(data["bg"])
    bg_alt_c = normalize_hex(data.get("bg_alt", bg_c), bg_c)
    fg_c = normalize_hex(data["fg"])
    accent_c = normalize_hex(data["accent"])
    warn_c = normalize_hex(data.get("warn", "#ff7b7b"), "#ff7b7b")

    tid = _unique_theme_id(slugify(str(data.get("id") or data.get("name") or src_path.stem)))
    ansi_raw = data.get("ansi")
    if isinstance(ansi_raw, list) and len(ansi_raw) == 16 and all(is_valid_hex(x) for x in ansi_raw):
        ansi = [normalize_hex(x) for x in ansi_raw]
    else:
        ansi = build_ansi_from_colors(bg_alt_c, fg_c, accent_c)

    theme = {
        "id": tid,
        "name": str(data.get("name") or src_path.stem).strip() or "Imported Theme",
        "subtitle": str(data.get("subtitle") or "Импортированная тема").strip(),
        "custom": True,
        "bg": bg_c,
        "bg_alt": bg_alt_c,
        "fg": fg_c,
        "accent": accent_c,
        "accent_fg": contrast_fg_for(accent_c),
        "warn": warn_c,
        "ansi": ansi,
    }
    if isinstance(data.get("defaults"), dict):
        allowed_defs = ("gaps", "radius", "blur_passes", "active_border")
        defs = {k: v for k, v in data["defaults"].items() if k in allowed_defs}
        if defs:
            theme["defaults"] = defs
    if isinstance(data.get("wallpaper"), str) and data["wallpaper"].strip():
        theme["wallpaper"] = data["wallpaper"].strip()

    out_path = THEMES_DIR / f"50-{tid}.json"
    atomic_write(out_path, json.dumps(theme, ensure_ascii=False, indent=2) + "\n")
    return theme, f"Тема «{theme['name']}» импортирована"


def delete_custom_theme(theme_id: str) -> bool:
    themes = load_all_themes()
    th = themes.get(theme_id)
    if not th:
        return False
    if not (th.get("custom") or theme_id.startswith("user-") or theme_id == "wallpaper"):
        return False
    fpath = th.get("_file")
    if fpath and Path(fpath).exists():
        try:
            Path(fpath).unlink()
        except OSError:
            return False
    ov = OVERRIDES_DIR / theme_id
    if ov.is_dir():
        shutil.rmtree(ov, ignore_errors=True)
    return True


def ensure_override_scaffold(theme_id: str) -> Path:
    ov = OVERRIDES_DIR / theme_id
    ov.mkdir(parents=True, exist_ok=True)
    starters = {
        "eww.scss": "// Дополнительные SCSS-правила Eww только для этой темы.\n// Подключаются автоматически поверх базовых стилей.\n",
        "niri.kdl": "// Дополнительные правила Niri (KDL) только для этой темы.\n// Например: animations {}, shadow {}, layout {} и т.д.\n",
        "swaync.css": "/* Дополнительные CSS-правила уведомлений SwayNC для этой темы. */\n",
        "rofi.rasi": "/* Дополнительные правила Rofi для этой темы. */\n",
        "kitty.conf": "# Дополнительные параметры терминала Kitty для этой темы.\n",
        "README.txt": (
            f"Папка пользовательских конфигов для темы «{theme_id}».\n\n"
            "Любые правила, добавленные в файлы ниже, автоматически применяются при выборе этой темы:\n"
            "  - eww.scss     -> дописывается в конфиг стилей панели Eww\n"
            "  - niri.kdl     -> дописывается в конфиг композитора Niri\n"
            "  - swaync.css   -> дописывается в стили уведомлений SwayNC\n"
            "  - rofi.rasi    -> дописывается в тему лаунчера Rofi\n"
            "  - kitty.conf   -> дописывается в конфиг терминала Kitty\n"
            "  - wallpaper.jpg / wallpaper.png -> автоматически ставится на рабочий стол при выборе темы\n"
        ),
    }
    for fname, text in starters.items():
        fp = ov / fname
        if not fp.exists():
            fp.write_text(text, encoding="utf-8")
    return ov


def _has_active_code(content: str) -> bool:
    no_blocks = re.sub(r"/\*.*?\*/", "", content, flags=re.S)
    for ln in no_blocks.splitlines():
        s = ln.strip()
        if s and not s.startswith(("//", "#", ";;")):
            return True
    return False


def read_override(theme_id: str, filename: str) -> str:
    fp = OVERRIDES_DIR / theme_id / filename
    if fp.is_file():
        try:
            content = fp.read_text(encoding="utf-8").strip()
            if _has_active_code(content):
                return "\n" + content + "\n"
        except OSError:
            pass
    return ""


def _paren_balanced(txt: str) -> bool:
    op = cl = 0
    in_str = None
    in_comment = False
    esc = False
    for ch in txt:
        if in_comment:
            if ch == "\n":
                in_comment = False
            continue
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == in_str:
                in_str = None
            continue
        if ch == ";":
            in_comment = True
        elif ch in ('"', "'", "`"):
            in_str = ch
        elif ch == "(":
            op += 1
        elif ch == ")":
            cl += 1
            if cl > op:
                return False
    return op == cl and op > 0


def resolve_bar_style(lay: dict) -> str:
    st = str(lay.get("bar_style", "")).strip().lower()
    if st in VALID_BAR_STYLES:
        return st
    lid = str(lay.get("id", ""))
    if lid == "bottom-dock":
        return "dock"
    if lid == "cyber-sharp":
        return "sharp"
    if lid == "zen-island":
        return "island"
    if lid == "ascii-crt":
        return "crt"
    if lid == "cyber-glass-ascii":
        return "cyber-glass"
    return "floating"


def is_sharp_layout(lay: dict) -> bool:
    if "sharp_corners" in lay:
        return bool(lay["sharp_corners"])
    return resolve_bar_style(lay) in ("sharp", "crt")


def auto_layout_badge(bar_edge: str, bar_style: str, sharp: bool) -> str:
    edge_lbl = "НИЗ" if bar_edge == "bottom" else "ВЕРХ"
    style_map = {
        "floating": "СТЕКЛО",
        "dock": "ДОК",
        "sharp": "0PX SHARP",
        "island": "ОСТРОВА",
        "crt": "ASCII CRT",
        "cyber-glass": "CYBER HUD",
    }
    st_lbl = "0PX SHARP" if sharp and bar_style not in ("sharp", "crt") else style_map.get(bar_style, "КАСТОМ")
    return f"{edge_lbl} · {st_lbl}"


def ensure_layout_override_scaffold(layout_id: str) -> Path:
    ov = LAYOUT_OVERRIDES_DIR / layout_id
    ov.mkdir(parents=True, exist_ok=True)
    starters = {
        "eww.scss": "// Дополнительные SCSS-правила панели и попапов Eww для этого макета.\n// Подключаются поверх стандартных правил макета.\n",
        "windows.yuck": ";; Необязательно: полная замена геометрии окон Eww (defwindow bar, calendar, ...).\n;; Оставьте файл из комментариев, чтобы использовать автогенерацию по параметрам макета.\n",
        "rofi.rasi": "/* Дополнительные правила Rofi, дописываемые поверх стиля лаунчера этого макета. */\n",
        "rofi-full.rasi": "/* Необязательно: полная замена launcher-active.rasi для этого макета.\n   Рекомендуется оставить @import \"~/.config/rofi/theme-colors.rasi\", чтобы цвета брались из темы. */\n",
        "swaync.css": "/* Дополнительные CSS-правила уведомлений SwayNC для этого макета. */\n",
        "niri.kdl": "// Дополнительные правила композитора Niri (KDL) для этого макета.\n",
        "README.txt": (
            f"Папка файлов-оверрайдов для макета «{layout_id}».\n\n"
            "Любые раскомментированные правила ниже автоматически подключаются при выборе этого макета:\n"
            "  - eww.scss       -> дописывается в ~/.config/eww/layout.scss\n"
            "  - windows.yuck   -> полностью заменяет ~/.config/eww/windows.yuck\n"
            "  - rofi.rasi      -> дописывается в ~/.config/rofi/Themes/launcher-active.rasi\n"
            "  - rofi-full.rasi -> полностью заменяет ~/.config/rofi/Themes/launcher-active.rasi\n"
            "  - swaync.css     -> дописывается в ~/.config/swaync/theme.css\n"
            "  - niri.kdl       -> дописывается в ~/.config/niri/theme.kdl\n\n"
            "При экспорте макета в .zip/.json все заполненные файлы автоматически попадут в пакет.\n"
        ),
    }
    for fname, text in starters.items():
        fp = ov / fname
        if not fp.exists():
            fp.write_text(text, encoding="utf-8")
    return ov


def read_layout_override(layout_id: str, filename: str) -> str:
    fp = LAYOUT_OVERRIDES_DIR / layout_id / filename
    if fp.is_file():
        try:
            content = fp.read_text(encoding="utf-8").strip()
            if _has_active_code(content):
                return "\n" + content + "\n"
        except OSError:
            pass
    return ""


def _unique_layout_id(base_slug: str) -> str:
    existing = load_all_layouts()
    cand = base_slug if base_slug.startswith("user-") else f"user-{base_slug}"
    if cand not in existing:
        return cand
    i = 2
    while f"{cand}-{i}" in existing:
        i += 1
    return f"{cand}-{i}"


def create_custom_layout(
    name: str,
    subtitle: str,
    badge: str = "",
    bar_edge: str = "top",
    bar_height: int = 42,
    bar_style: str = "floating",
    rofi_style: str = "showcase",
    sharp_corners: bool = False,
    defaults: dict | None = None,
) -> dict:
    clean_name = name.strip() or "Custom Layout"
    edge = bar_edge if bar_edge in VALID_BAR_EDGES else "top"
    style = bar_style if bar_style in VALID_BAR_STYLES else "floating"
    rofi = rofi_style if rofi_style in VALID_ROFI_STYLES else "showcase"
    height = max(24, min(96, int(bar_height)))
    sharp = bool(sharp_corners or style == "sharp")

    lid = _unique_layout_id(slugify(clean_name))
    layout = {
        "id": lid,
        "name": clean_name,
        "subtitle": subtitle.strip() or "Пользовательский макет рабочего стола",
        "badge": badge.strip().upper() or auto_layout_badge(edge, style, sharp),
        "custom": True,
        "bar_edge": edge,
        "bar_height": height,
        "bar_style": style,
        "sharp_corners": sharp,
        "rofi_style": rofi,
    }
    if defaults:
        layout["defaults"] = defaults

    out_path = LAYOUTS_DIR / f"50-{lid}.json"
    atomic_write(out_path, json.dumps(layout, ensure_ascii=False, indent=2) + "\n")
    return layout


def import_layout_file(src_path: Path) -> tuple[dict | None, str]:
    """Импортирует сторонний макет из .json или .zip пакета."""
    if not src_path.is_file():
        return None, "Файл не найден"

    extracted_files: dict[str, str] = {}
    data = None

    if src_path.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(src_path, "r") as zf:
                infos = [i for i in zf.infolist() if not i.is_dir()]
                manifest_info = None
                for info in infos:
                    bname = Path(info.filename).name
                    if bname == "layout.json":
                        manifest_info = info
                        break
                if manifest_info is None:
                    for info in infos:
                        if Path(info.filename).suffix.lower() == ".json":
                            manifest_info = info
                            break
                if manifest_info is None:
                    return None, "В архиве не найден layout.json"
                if manifest_info.file_size > 1_000_000:
                    return None, "Слишком большой файл манифеста JSON"
                data = json.loads(zf.read(manifest_info).decode("utf-8"))

                for info in infos:
                    bname = Path(info.filename).name
                    if bname in ALLOWED_LAYOUT_FILES:
                        if info.file_size > 2_000_000:
                            return None, f"Файл {bname} превышает лимит 2 МБ"
                        extracted_files[bname] = zf.read(info).decode("utf-8", errors="replace")
        except zipfile.BadZipFile:
            return None, "Некорректный ZIP-архив"
        except Exception as exc:
            return None, f"Ошибка чтения архива: {exc}"
    else:
        try:
            data = json.loads(src_path.read_text(encoding="utf-8"))
        except Exception as exc:
            return None, f"Некорректный JSON: {exc}"

    if not isinstance(data, dict):
        return None, "JSON макета должен быть объектом"

    # Поддержка встроенного словаря "files" внутри одиночного .json
    inline_files = data.pop("files", None)
    if isinstance(inline_files, dict):
        for fname, content in inline_files.items():
            if fname in ALLOWED_LAYOUT_FILES and isinstance(content, str):
                extracted_files.setdefault(fname, content)

    if "windows.yuck" in extracted_files:
        yuck_txt = extracted_files["windows.yuck"].strip()
        if _has_active_code(yuck_txt) and not _paren_balanced(yuck_txt):
            return None, "В windows.yuck нарушен баланс скобок — импорт отменён"

    edge = str(data.get("bar_edge", "top")).strip().lower()
    if edge not in VALID_BAR_EDGES:
        edge = "top"
    style = resolve_bar_style(data)
    rofi = str(data.get("rofi_style", "showcase")).strip().lower()
    if rofi not in VALID_ROFI_STYLES:
        rofi = "showcase"
    try:
        height = max(24, min(96, int(data.get("bar_height", 42))))
    except Exception:
        height = 42
    sharp = bool(data.get("sharp_corners", style == "sharp"))

    raw_id = str(data.get("id") or data.get("name") or src_path.stem)
    lid = _unique_layout_id(slugify(raw_id))

    layout = {
        "id": lid,
        "name": str(data.get("name") or src_path.stem).strip() or "Imported Layout",
        "subtitle": str(data.get("subtitle") or "Импортированный сторонний макет").strip(),
        "badge": str(data.get("badge") or auto_layout_badge(edge, style, sharp)).strip().upper(),
        "custom": True,
        "bar_edge": edge,
        "bar_height": height,
        "bar_style": style,
        "sharp_corners": sharp,
        "rofi_style": rofi,
    }
    if isinstance(data.get("defaults"), dict):
        allowed_defs = ("bar_opacity", "popup_opacity", "term_opacity", "gaps", "radius", "blur_passes", "active_border")
        defs = {k: v for k, v in data["defaults"].items() if k in allowed_defs}
        if defs:
            layout["defaults"] = defs

    out_path = LAYOUTS_DIR / f"50-{lid}.json"
    atomic_write(out_path, json.dumps(layout, ensure_ascii=False, indent=2) + "\n")

    if extracted_files:
        ov_dir = LAYOUT_OVERRIDES_DIR / lid
        ov_dir.mkdir(parents=True, exist_ok=True)
        for fname, content in extracted_files.items():
            atomic_write(ov_dir / fname, content)

    extra_note = f" (+{len(extracted_files)} конфиг.)" if extracted_files else ""
    return layout, f"Макет «{layout['name']}» загружен{extra_note}"


def export_layout_bundle(layout_id: str, dst_path: Path) -> tuple[bool, str]:
    """Экспортирует макет с его оверрайдами в .zip или одиночный .json."""
    layouts = load_all_layouts()
    lay = layouts.get(layout_id)
    if not lay:
        return False, "Макет не найден"

    manifest = {k: v for k, v in lay.items() if not k.startswith("_")}
    manifest["bar_style"] = resolve_bar_style(lay)
    manifest["sharp_corners"] = is_sharp_layout(lay)

    extra_files: dict[str, str] = {}
    for fname in ALLOWED_LAYOUT_FILES:
        txt = read_layout_override(layout_id, fname)
        if txt.strip():
            extra_files[fname] = txt.strip() + "\n"

    try:
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        if dst_path.suffix.lower() == ".json":
            if extra_files:
                manifest["files"] = extra_files
            atomic_write(dst_path, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        else:
            if dst_path.suffix.lower() != ".zip":
                dst_path = dst_path.with_suffix(".zip")
            with zipfile.ZipFile(dst_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("layout.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
                for fname, content in extra_files.items():
                    zf.writestr(fname, content)
        return True, f"Экспортировано в {dst_path.name}"
    except Exception as exc:
        return False, f"Ошибка экспорта: {exc}"


def delete_custom_layout(layout_id: str) -> bool:
    layouts = load_all_layouts()
    lay = layouts.get(layout_id)
    if not lay:
        return False
    if not (lay.get("custom") or layout_id.startswith("user-")):
        return False
    fpath = lay.get("_file")
    if fpath and Path(fpath).exists():
        try:
            Path(fpath).unlink()
        except OSError:
            return False
    ov = LAYOUT_OVERRIDES_DIR / layout_id
    if ov.is_dir():
        shutil.rmtree(ov, ignore_errors=True)
    return True


def current_wallpaper_path() -> Path | None:
    hub_wp = CFG / "theme-hub" / "wallpaper.json"
    if hub_wp.is_file():
        try:
            d = json.loads(hub_wp.read_text(encoding="utf-8"))
            raw = str(d.get("current", "")).strip()
            if raw:
                p = Path(os.path.expanduser(raw))
                if p.is_file():
                    return p
        except Exception:
            pass
    wp_cfg = CFG / "waypaper" / "config.ini"
    if wp_cfg.exists():
        cp = configparser.ConfigParser()
        try:
            cp.read(wp_cfg, encoding="utf-8")
            raw = cp.get("Settings", "wallpaper", fallback="").strip()
            if raw:
                p = Path(os.path.expanduser(raw))
                if p.exists():
                    return p
        except Exception:
            pass
    wp_dir = HOME / "Wallpapers"
    if wp_dir.exists():
        for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
            files = sorted(wp_dir.glob(ext))
            if files:
                return files[0]
    return None


def generate_wallpaper_theme() -> dict | None:
    wp = current_wallpaper_path()
    if not wp:
        return None
    img_path = wp
    if wp.suffix.lower() in (".mp4", ".webm", ".mkv", ".mov", ".m4v", ".avi"):
        tmp_frame = HOME / ".cache" / "theme-hub" / "wp-video-frame.jpg"
        tmp_frame.parent.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-ss", "00:00:00.5", "-i", str(wp), "-frames:v", "1", str(tmp_frame)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6.0, check=True,
            )
            if tmp_frame.is_file():
                img_path = tmp_frame
        except Exception:
            return None
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf

        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(img_path), 64, 64, False)
        n_ch = pb.get_n_channels()
        stride = pb.get_rowstride()
        w, h = pb.get_width(), pb.get_height()
        buf = pb.get_pixels()

        bins = [[0.0, 0.0, 0.0, 0] for _ in range(18)]
        for y in range(h):
            row_off = y * stride
            for x in range(w):
                idx = row_off + x * n_ch
                r, g, b = buf[idx] / 255.0, buf[idx + 1] / 255.0, buf[idx + 2] / 255.0
                hv, sv, vv = colorsys.rgb_to_hsv(r, g, b)
                if vv < 0.12 or sv < 0.10:
                    continue
                b_idx = min(17, int(hv * 18))
                weight = (sv ** 1.3) * (0.4 + 0.6 * vv)
                bins[b_idx][0] += hv * weight
                bins[b_idx][1] += sv * weight
                bins[b_idx][2] += vv * weight
                bins[b_idx][3] += weight

        best = max(bins, key=lambda item: item[3])
        if best[3] > 0:
            dom_h = (best[0] / best[3]) % 1.0
            dom_s = best[1] / best[3]
        else:
            dom_h, dom_s = 0.62, 0.25

        def hsv_hex(hh: float, ss: float, vv: float) -> str:
            rr, gg, bb = colorsys.hsv_to_rgb(hh % 1.0, max(0.0, min(1.0, ss)), max(0.0, min(1.0, vv)))
            return rgb_to_hex(round(rr * 255), round(gg * 255), round(bb * 255))

        bg = hsv_hex(dom_h, min(0.32, dom_s * 0.55), 0.11)
        bg_alt = hsv_hex(dom_h, min(0.30, dom_s * 0.50), 0.18)
        fg = hsv_hex(dom_h, 0.07, 0.94)
        accent = hsv_hex(dom_h, max(0.42, min(0.70, dom_s * 1.05)), 0.93)

        theme = {
            "id": "wallpaper",
            "name": "Авто из обоев",
            "subtitle": f"Палитра на основе {wp.name}",
            "custom": True,
            "bg": bg,
            "bg_alt": bg_alt,
            "fg": fg,
            "accent": accent,
            "accent_fg": contrast_fg_for(accent),
            "warn": "#ff7b7b",
            "ansi": build_ansi_from_colors(bg_alt, fg, accent),
        }
        atomic_write(THEMES_DIR / "99-wallpaper.json", json.dumps(theme, ensure_ascii=False, indent=2) + "\n")
        return theme
    except Exception as e:
        print(f"wallpaper extract error: {e}", file=sys.stderr)
        return None


def _resolve_eww_monitor_token() -> str:
    """Возвращает токен :monitor для windows.yuck (`\"HDMI-A-1\"` или `0`)."""
    sys_state = CFG / "theme-hub" / "system-state.json"
    primary = ""
    try:
        if sys_state.is_file():
            d = json.loads(sys_state.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                val = str(d.get("primary_output") or "").strip()
                if val and re.fullmatch(r"[A-Za-z0-9._-]+", val):
                    primary = val
    except Exception:
        pass
    if not primary:
        return "0"
    try:
        r = subprocess.run(["niri", "msg", "-j", "outputs"], capture_output=True, text=True, timeout=2.0)
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            info = data.get(primary) if isinstance(data, dict) else None
            if isinstance(info, dict) and isinstance(info.get("logical"), dict):
                model = str(info.get("model") or "").strip()
                if model and "\n" not in model and "\r" not in model:
                    return json.dumps(model, ensure_ascii=False)
                return json.dumps(primary, ensure_ascii=False)
    except Exception:
        pass
    return "0"


def build_eww_windows_yuck(lay: dict) -> str:
    edge = lay.get("bar_edge", "top")
    bar_h = int(lay.get("bar_height", 42))
    bar_style = resolve_bar_style(lay)
    is_ascii = bar_style in ("crt", "cyber-glass")
    is_win_taskbar = bar_style == "dock"
    is_bottom = edge == "bottom"

    bar_widget_expr = "(taskbar_widget)" if is_win_taskbar else "(bar_widget)"
    bar_anchor = "bottom center" if is_bottom else "top center"
    pop_edge = "bottom" if is_bottom else "top"
    pop_rev_dir = "slideup" if is_bottom else "slidedown"
    pop_valign = "end" if is_bottom else "start"
    # В wlr-layer-shell окна с :exclusive false уже смещены композитором на величину
    # exclusive-зоны панели (bar_h), поэтому :y "0px" прижимает попап прямо к краю панели —
    # анимация выезжает и заезжает прямо из самой панели Eww, а не из воздуха.
    pop_y = "0px"
    osd_y = "24px" if is_bottom else "64px"
    osd_w = "306px" if is_ascii else "272px"
    bd_anchor = "bottom center" if is_bottom else "top center"
    bd_y = "0px"
    bd_h = "100%"

    # В виндовс-таскбаре питание в левом углу, часы в правом углу, остальной трей справа
    cal_x = "8px" if is_win_taskbar else "0px"
    cal_anchor = f"{pop_edge} right" if is_win_taskbar else f"{pop_edge} center"
    power_x = "8px" if is_win_taskbar else "10px"
    power_anchor = f"{pop_edge} left" if is_win_taskbar else f"{pop_edge} right"
    media_x = "230px" if is_win_taskbar else "490px"
    bat_x = "170px" if is_win_taskbar else "190px"
    bright_x = "560px" if is_win_taskbar else "128px"
    bright_anchor = f"{pop_edge} right" if is_win_taskbar else f"{pop_edge} left"
    vol_x = "410px" if is_win_taskbar else "305px"
    vol_anchor = f"{pop_edge} right" if is_win_taskbar else f"{pop_edge} left"

    osd_meter = """        (scale
          :class "slim-scale osd-scale"
          :hexpand true
          :valign "center"
          :min {osd_kind == "brightness" ? 1 : 0}
          :max 101
          :round-digits 0
          :timeout "2s"
          :active {osd_kind != "mic"}
          :value {osd_val == "" ? "0" : osd_val}
          :onchange "~/.config/eww/scripts/osd.sh set ${osd_kind} {}")"""

    mon_tok = _resolve_eww_monitor_token()
    return f""";; Сгенерировано Theme Hub — геометрия окон Eww (макет: {lay.get('id')})

(defwindow bar
  :monitor {mon_tok}
  :geometry (geometry
    :x "0%"
    :y "0px"
    :width "100%"
    :height "{bar_h}px"
    :anchor "{bar_anchor}")
  :stacking "fg"
  :exclusive true
  :focusable false
  {bar_widget_expr})

(defwindow popup-backdrop
  :monitor {mon_tok}
  :geometry (geometry
    :x "0px"
    :y "{bd_y}"
    :width "100%"
    :height "{bd_h}"
    :anchor "{bd_anchor}")
  :stacking "fg"
  :exclusive false
  :focusable false
  (eventbox
    :class "popup-backdrop"
    :onclick "~/.config/eww/scripts/popup-ctl.sh close-all"))

(defwindow calendar
  :monitor {mon_tok}
  :geometry (geometry
    :x "{cal_x}"
    :y "{pop_y}"
    :width "330px"
    :height "330px"
    :anchor "{cal_anchor}")
  :stacking "overlay"
  :focusable false
  (revealer
    :transition "{pop_rev_dir}"
    :valign "{pop_valign}"
    :reveal popup_rev
    :duration "170ms"
    (calendar_widget)))

(defwindow media-popup
  :monitor {mon_tok}
  :geometry (geometry
    :x "{media_x}"
    :y "{pop_y}"
    :width "380px"
    :height "330px"
    :anchor "{pop_edge} left")
  :stacking "overlay"
  :focusable false
  (revealer
    :transition "{pop_rev_dir}"
    :valign "{pop_valign}"
    :reveal popup_rev
    :duration "170ms"
    (media_popup_widget)))

(defwindow battery-popup
  :monitor {mon_tok}
  :geometry (geometry
    :x "{bat_x}"
    :y "{pop_y}"
    :width "350px"
    :height "380px"
    :anchor "{pop_edge} right")
  :stacking "overlay"
  :focusable false
  (revealer
    :transition "{pop_rev_dir}"
    :valign "{pop_valign}"
    :reveal popup_rev
    :duration "170ms"
    (battery_popup_widget)))

(defwindow power-popup
  :monitor {mon_tok}
  :geometry (geometry
    :x "{power_x}"
    :y "{pop_y}"
    :width "275px"
    :height "392px"
    :anchor "{power_anchor}")
  :stacking "overlay"
  :focusable true
  (revealer
    :transition "{pop_rev_dir}"
    :valign "{pop_valign}"
    :reveal popup_rev
    :duration "170ms"
    (power_popup_widget)))

(defwindow osd-popup
  :monitor {mon_tok}
  :geometry (geometry
    :x "0px"
    :y "{osd_y}"
    :width "{osd_w}"
    :height "54px"
    :anchor "bottom center")
  :stacking "overlay"
  :exclusive false
  :focusable false
  (revealer
    :transition "slideup"
    :valign "end"
    :reveal osd_rev
    :duration "165ms"
    (eventbox
      :timeout "2s"
      :onhover "~/.config/eww/scripts/osd.sh hover-in"
      :onhoverlost "~/.config/eww/scripts/osd.sh hover-out"
      :onscroll "~/.config/eww/scripts/osd.sh scroll ${{osd_kind}} {{}}"
      (box
        :class {{osd_muted == "true" ? "osd-pill is-muted" : "osd-pill"}}
        :orientation "h"
        :space-evenly false
        :spacing 10
        :valign "center"
        (button
          :class "osd-icon-btn"
          :timeout "2s"
          :onclick "~/.config/eww/scripts/osd.sh toggle ${{osd_kind}}"
          (image
            :class "ico"
            :path osd_icon
            :image-width 18
            :image-height 18))
{osd_meter}
        (label
          :class "osd-text"
          :text osd_text)))))

(defwindow brightness-input
  :monitor {mon_tok}
  :geometry (geometry
    :x "{bright_x}"
    :y "{pop_y}"
    :width "232px"
    :height "122px"
    :anchor "{bright_anchor}")
  :stacking "overlay"
  :exclusive false
  :focusable true
  (revealer
    :transition "{pop_rev_dir}"
    :valign "{pop_valign}"
    :reveal popup_rev
    :duration "165ms"
    (value_popup_widget
      :kind "brightness"
      :title "Яркость"
      :icon "{HOME}/.config/eww/icons/brightness.svg"
      :level brightness_level
      :input_val brightness_input
      :p1 15 :p2 35 :p3 60 :p4 80 :p5 100)))

(defwindow volume-input
  :monitor {mon_tok}
  :geometry (geometry
    :x "{vol_x}"
    :y "{pop_y}"
    :width "232px"
    :height "122px"
    :anchor "{vol_anchor}")
  :stacking "overlay"
  :exclusive false
  :focusable true
  (revealer
    :transition "{pop_rev_dir}"
    :valign "{pop_valign}"
    :reveal popup_rev
    :duration "165ms"
    (value_popup_widget
      :kind "volume"
      :title "Громкость"
      :icon {{volume_muted == "muted" ? "{HOME}/.config/eww/icons/audio-muted.svg" : "{HOME}/.config/eww/icons/audio.svg"}}
      :level volume_level
      :input_val volume_input
      :p1 0 :p2 25 :p3 50 :p4 75 :p5 100)))
"""


def build_layout_eww_scss(lay: dict, radius: int) -> str:
    bar_style = resolve_bar_style(lay)
    is_bottom = str(lay.get("bar_edge", "top")).lower() == "bottom"
    sharp = is_sharp_layout(lay)

    parts: list[str] = []

    if bar_style == "dock":
        edge_border = "border-top" if is_bottom else "border-bottom"
        parts.append(f"""// --- Стиль панели: Нижний таскбар (Windows-стиль, сплошной непрозрачный) ---
.bar.win-taskbar {{
  background-color: $bg-solid;
  {edge_border}: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 0px;
  margin: 0;
  padding: 0 6px;
}}
.bar.win-taskbar .pill,
.bar.win-taskbar button.pill {{
  background-color: transparent;
  border: 1px solid transparent;
  border-radius: 5px;
  min-height: 34px;
  padding: 0 7px;
  box-shadow: none;
}}
.bar.win-taskbar .level-pill {{
  padding: 0 6px;
}}
.bar.win-taskbar button.pill:hover {{
  background-color: rgba(255, 255, 255, 0.09);
  border-color: rgba(255, 255, 255, 0.10);
}}
.bar.win-taskbar button.power-pill {{
  min-width: 36px;
  padding: 0 9px;
}}
.bar.win-taskbar button.power-pill:hover {{
  background-color: rgba(255, 100, 100, 0.24);
  border-color: rgba(255, 123, 123, 0.35);
}}
.win-start-btn {{
  min-width: 38px;
  min-height: 34px;
  padding: 0 10px;
  border-radius: 5px;
  border: 1px solid transparent;
  background-color: transparent;
  transition: background-color 140ms ease, border-color 140ms ease;
}}
.win-start-btn:hover {{
  background-color: rgba(255, 255, 255, 0.10);
  border-color: rgba(255, 255, 255, 0.12);
}}
.win-start-icon {{
  font-size: 16px;
  font-weight: 700;
  color: $accent;
}}
.win-sep {{
  min-width: 1px;
  min-height: 20px;
  margin: 0 3px;
  background-color: rgba(255, 255, 255, 0.12);
}}
.bar.win-taskbar button.ws-btn {{
  min-width: 28px;
  min-height: 32px;
  border-radius: 4px;
  background-color: transparent;
}}
.bar.win-taskbar button.ws-btn.occupied {{
  background-color: rgba(255, 255, 255, 0.05);
  box-shadow: inset 0 -2px 0 rgba(255, 255, 255, 0.28);
}}
.bar.win-taskbar button.ws-btn.active {{
  min-width: 36px;
  background-color: rgba(255, 255, 255, 0.11);
  box-shadow: inset 0 -3px 0 $accent;
}}
.bar.win-taskbar button.ws-btn.active label {{
  color: $fg;
  font-weight: 700;
}}
.bar.win-taskbar .battery-pill.battery-charging {{
  animation: none;
  border-color: transparent;
}}
.bar.win-taskbar .slim-scale {{
  min-width: 58px;
}}
.win-clock-btn {{
  min-width: 72px;
  min-height: 34px;
  padding: 2px 10px;
  border-radius: 5px;
  border: 1px solid transparent;
  background-color: transparent;
  transition: background-color 140ms ease, border-color 140ms ease;
}}
.win-clock-btn:hover {{
  background-color: rgba(255, 255, 255, 0.09);
  border-color: rgba(255, 255, 255, 0.10);
}}
.win-clock-time {{
  font-size: 12px;
  font-weight: 700;
  color: $fg;
}}
.win-clock-date {{
  font-size: 10px;
  color: $fg-dim;
}}
.popup,
.value-popup,
.osd-pill {{
  background-color: $bg-solid;
  border: 1px solid rgba(255, 255, 255, 0.16);
  box-shadow: none;
}}
.osd-pill {{
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
}}
""")
    elif bar_style == "sharp":
        edge_border = "border-top" if is_bottom else "border-bottom"
        parts.append(f"""// --- Стиль панели: Острый минимализм (Sharp) ---
.bar {{
  background-color: $glass;
  {edge_border}: 2px solid $accent;
  padding: 2px 10px;
  margin: 0;
}}
.bar .pill,
.bar button.pill {{
  background-color: rgba(255, 255, 255, 0.03);
  border: 1px solid $line;
  border-radius: 0px;
  min-height: 26px;
}}
.bar button.pill:hover {{
  background-color: $hover;
}}
""")
    elif bar_style == "island":
        pad = "2px 16px 6px 16px" if is_bottom else "6px 16px 2px 16px"
        parts.append(f"""// --- Стиль панели: Капсулы Dynamic Island ---
.bar {{
  background: transparent;
  padding: {pad};
}}
.bar-left,
.bar-right {{
  background-color: $glass;
  border: 1px solid $line;
  border-radius: 999px;
  padding: 3px 8px;
}}
.bar-left .pill,
.bar-left button.pill,
.bar-right .pill,
.bar-right button.pill {{
  background-color: transparent;
  border-color: transparent;
  border-radius: 999px;
  min-height: 28px;
}}
.bar-left button.pill:hover,
.bar-right button.pill:hover {{
  background-color: $hover;
}}
.bar button.clock-button {{
  background-color: $glass-pop;
  border: 1px solid $accent;
  border-radius: 999px;
  padding: 2px 18px;
}}
.bar button.clock-button:hover {{
  background-color: $hover;
}}
button.ws-btn {{
  border-radius: 999px;
  min-width: 22px;
}}
button.ws-btn.active {{
  min-width: 36px;
}}
""")
    elif bar_style == "crt":
        edge_border = "border-top" if is_bottom else "border-bottom"
        parts.append(f"""// --- Стиль панели: ЭЛТ-терминал (ASCII CRT) ---
* {{
  font-family: $mono-font, "JetBrainsMono Nerd Font", monospace;
}}
.bar {{
  background-color: $glass;
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.22) 2px,
    rgba(0, 0, 0, 0.22) 3px
  );
  {edge_border}: 2px solid $accent;
  padding: 2px 10px;
  margin: 0;
}}
.bar .pill,
.bar button.pill {{
  background-color: rgba(8, 10, 14, 0.45);
  border: 1px solid $line;
  border-radius: 0px;
  min-height: 27px;
  box-shadow: inset 0 0 8px rgba(0, 0, 0, 0.25);
}}
.bar button.pill:hover {{
  background-color: $hover;
  border-color: $accent;
}}
.bar button.clock-button {{
  border: 1px solid $accent;
  background-color: rgba(8, 10, 14, 0.65);
  padding: 0 12px;
  text-shadow: 0 0 8px $accent;
}}
.clock,
.date {{
  letter-spacing: 0.6px;
}}
button.ws-btn {{
  border-radius: 0px;
  border: 1px solid transparent;
  min-width: 28px;
  padding: 0 5px;
}}
button.ws-btn.occupied {{
  border-color: $line;
}}
button.ws-btn.active {{
  min-width: 38px;
  border-color: $accent;
  box-shadow: 0 0 8px rgba(0, 0, 0, 0.35);
}}
.layout-label,
.battery-profile,
.media-eq,
.osd-ascii {{
  font-family: $mono-font, "JetBrainsMono Nerd Font", monospace;
  color: $accent;
  text-shadow: 0 0 6px $accent;
}}
.media-eq {{
  font-size: 12px;
  letter-spacing: 1px;
  padding: 0 3px;
}}
.stats-text {{
  font-size: 12px;
  letter-spacing: 0.3px;
}}
.osd-ascii {{
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 1px;
}}
.bat-ascii-bar {{
  font-family: $mono-font, "JetBrainsMono Nerd Font", monospace;
  color: $accent;
  font-weight: 700;
  letter-spacing: 1px;
}}
.popup,
.value-popup,
.osd-pill {{
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.20) 2px,
    rgba(0, 0, 0, 0.20) 3px
  );
  border: 2px solid $accent;
  box-shadow: none;
}}
.osd-pill {{
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.62);
}}
// Ретро-ползунки в стиле LED/ASCII сегментов + квадратный курсор
.slim-scale {{
  min-height: 18px;
}}
.slim-scale trough {{
  min-height: 10px;
  border-radius: 0px;
  border: 1px solid $line;
  background-color: rgba(0, 0, 0, 0.55);
  background-image: repeating-linear-gradient(
    90deg,
    rgba(255, 255, 255, 0.12) 0px,
    rgba(255, 255, 255, 0.12) 4px,
    transparent 4px,
    transparent 6px
  );
}}
.slim-scale:hover trough {{
  min-height: 10px;
  border-color: $accent;
  background-color: rgba(0, 0, 0, 0.72);
}}
.slim-scale highlight {{
  border-radius: 0px;
  background-color: transparent;
  background-image: repeating-linear-gradient(
    90deg,
    $accent 0px,
    $accent 4px,
    transparent 4px,
    transparent 6px
  );
}}
.slim-scale slider {{
  min-width: 6px;
  min-height: 14px;
  margin: -3px 0;
  border-radius: 0px;
  background-color: $fg;
  border: 1px solid $accent;
  box-shadow: 0 0 6px $accent;
}}
.slim-scale:hover slider {{
  min-width: 6px;
  min-height: 16px;
  background-color: $accent;
  border-color: $fg;
  box-shadow: 0 0 10px $accent;
}}
.stream-vol-bar trough {{
  min-height: 6px;
  border-radius: 0px;
  border: 1px solid $line;
  background-color: rgba(0, 0, 0, 0.45);
}}
.stream-vol-bar progress {{
  min-height: 6px;
  border-radius: 0px;
  background-color: transparent;
  background-image: repeating-linear-gradient(
    90deg,
    $accent 0px,
    $accent 4px,
    transparent 4px,
    transparent 6px
  );
}}
.media-scroll scrollbar trough,
.media-scroll scrollbar slider,
.cal-day,
button.cal-nav,
button.cal-close,
button.cal-title,
button.cal-today,
button.level-num-btn,
.battery-profile,
.media-count,
button.media-select-btn,
button.stream-pick-btn,
button.stream-mute-btn,
button.shutdown-pill {{
  border-radius: 0px;
}}
.media-pop-title,
.value-title,
.cal-title-text,
.pop-section {{
  color: $accent;
  letter-spacing: 0.7px;
  text-shadow: 0 0 6px $accent;
}}
button.pill-btn:hover,
button.cal-nav:hover,
button.cal-close:hover,
button.level-num-btn:hover,
button.media-select-btn:hover {{
  border: 1px solid $accent;
}}
.cal-day.today {{
  border: 1px solid $accent;
  box-shadow: 0 0 8px $accent;
}}
""")
    elif bar_style == "cyber-glass":
        pad = "4px 12px 6px 12px" if is_bottom else "6px 12px 4px 12px"
        r = max(6, radius)
        parts.append(f"""// --- Стиль панели: Кибер-стекло (ASCII Cyber HUD) ---
.bar {{
  background: transparent;
  padding: {pad};
}}
.bar .pill,
.bar button.pill {{
  background-color: $glass;
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.12) 2px,
    rgba(0, 0, 0, 0.12) 3px
  );
  border: 1px solid $line;
  border-bottom: 2px solid rgba(255, 255, 255, 0.16);
  border-radius: {r}px;
  min-height: 29px;
}}
.bar button.pill:hover {{
  background-color: $hover;
  border-bottom-color: $accent;
}}
.bar button.clock-button {{
  border-color: rgba(255, 255, 255, 0.16);
  border-bottom: 2px solid $accent;
  padding: 0 14px;
}}
.clock,
.date,
.stats-text,
.layout-label,
.battery-profile,
.media-eq,
.osd-ascii,
.bat-ascii-bar {{
  font-family: $mono-font, "JetBrainsMono Nerd Font", monospace;
}}
.clock {{
  letter-spacing: 0.6px;
}}
.stats-text {{
  font-size: 12px;
}}
.layout-label,
.media-eq,
.osd-ascii,
.bat-ascii-bar {{
  color: $accent;
}}
.media-eq {{
  font-size: 12px;
  letter-spacing: 1px;
  padding: 0 3px;
}}
.osd-ascii {{
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 1px;
}}
button.ws-btn {{
  border-radius: {max(4, r - 3)}px;
  min-width: 26px;
  padding: 0 5px;
  font-family: $mono-font, "JetBrainsMono Nerd Font", monospace;
}}
button.ws-btn.active {{
  min-width: 38px;
}}
.popup,
.value-popup,
.osd-pill {{
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.13) 2px,
    rgba(0, 0, 0, 0.13) 3px
  );
  border: 1px solid $line;
  border-top: 2px solid $accent;
  box-shadow: none;
}}
.osd-pill {{
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.45);
}}
// Сегментированные кибер-ползунки с вертикальным неоновым курсором
.slim-scale {{
  min-height: 18px;
}}
.slim-scale trough {{
  min-height: 8px;
  border-radius: 2px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background-color: rgba(0, 0, 0, 0.42);
  background-image: repeating-linear-gradient(
    90deg,
    rgba(255, 255, 255, 0.09) 0px,
    rgba(255, 255, 255, 0.09) 5px,
    transparent 5px,
    transparent 7px
  );
}}
.slim-scale:hover trough {{
  min-height: 8px;
  border-color: $accent;
}}
.slim-scale highlight {{
  border-radius: 1px;
  background-color: transparent;
  background-image: repeating-linear-gradient(
    90deg,
    $accent 0px,
    $accent 5px,
    transparent 5px,
    transparent 7px
  );
}}
.slim-scale slider {{
  min-width: 5px;
  min-height: 14px;
  margin: -3px 0;
  border-radius: 1px;
  background-color: $fg;
  box-shadow: 0 0 7px $accent;
}}
.slim-scale:hover slider {{
  min-width: 5px;
  min-height: 16px;
  background-color: $accent;
  box-shadow: 0 0 10px $accent;
}}
.stream-vol-bar trough {{
  min-height: 5px;
  border-radius: 2px;
  background-color: rgba(0, 0, 0, 0.40);
}}
.stream-vol-bar progress {{
  min-height: 5px;
  border-radius: 2px;
  background-color: transparent;
  background-image: repeating-linear-gradient(
    90deg,
    $accent 0px,
    $accent 5px,
    transparent 5px,
    transparent 7px
  );
}}
.level-num,
.battery-text,
.pop-v,
.cal-day,
.media-pop-title {{
  font-family: $mono-font, "JetBrainsMono Nerd Font", monospace;
}}
.media-pop-title,
.pop-section {{
  color: $accent;
}}
""")
    else:
        pad = "4px 10px 6px 10px" if is_bottom else "6px 10px 4px 10px"
        parts.append(f"""// --- Стиль панели: Парящие таблетки (Floating) ---
.bar {{
  padding: {pad};
}}
.bar button.pill:hover {{
  background-color: $hover;
}}
""")

    if sharp:
        parts.append("""// --- Острые углы 0px (Sharp) ---
.bar .pill,
.bar button.pill,
button.ws-btn,
button.pill-btn,
button.pop-row-btn,
button.pop-seg-btn,
button.value-chip,
button.media-auto-btn,
.popup,
.value-popup,
.value-field-box,
.value-badge,
.osd-pill,
.pop-card,
.stream-card,
tooltip {
  border-radius: 0px;
}
.popup,
.value-popup,
.osd-pill {
  border: 2px solid $accent;
}
""")

    return "\n".join(parts)


def apply_eww(st: dict, th: dict, lay: dict) -> tuple[bool, bool]:
    """Возвращает (css_changed, windows_yuck_changed)."""
    tid = th["id"]
    lay_id = lay["id"]
    sharp = is_sharp_layout(lay)
    fg = th["fg"]
    bg = th["bg"]
    bg_alt = th["bg_alt"]
    accent = st["custom_accent"] if st.get("custom_accent") else th["accent"]
    accent_fg = contrast_fg_for(accent)
    warn = th.get("warn", "#ff7b7b")
    bar_op = float(st["bar_opacity"])
    pop_op = float(st["popup_opacity"])
    radius = 0 if sharp else int(st["radius"])
    pop_radius = 0 if sharp else max(0, radius + 4)
    ui_font = st["ui_font"]
    ui_size = int(st["ui_font_size"])
    mono_font = st.get("mono_font", "JetBrainsMono Nerd Font")
    bar_style = resolve_bar_style(lay)
    ascii_mode = bar_style if bar_style in ("crt", "cyber-glass") else "off"

    # Сохраняем режим телеметрии для sys-stats.sh, bar-tick.sh, eq-watch.sh
    ascii_flag = HOME / ".cache" / "eww" / "ascii-mode"
    atomic_write(ascii_flag, ascii_mode + "\n")

    win_path = CFG / "eww" / "windows.yuck"
    custom_yuck = read_layout_override(lay_id, "windows.yuck").strip()
    if custom_yuck and _paren_balanced(custom_yuck):
        new_win_yuck = f";; Пользовательская геометрия окон макета: {lay_id}\n" + custom_yuck + "\n"
    else:
        new_win_yuck = build_eww_windows_yuck(lay)
    win_will_change = (not win_path.exists()) or (win_path.read_text(encoding="utf-8") != new_win_yuck)

    # Важно: если меняется геометрия окон (.yuck), останавливаем eww ДО записи файла,
    # чтобы встроенный вотчер не вызвал ReloadConfigAndCss поверх живого systray.
    # Флаг switching.lock не даёт watchdog в watch.sh поднять eww посреди записи.
    switch_flag = HOME / ".cache" / "eww" / "switching.lock"
    if win_will_change:
        switch_flag.parent.mkdir(parents=True, exist_ok=True)
        switch_flag.write_text(str(os.getpid()), encoding="utf-8")
        for pid in _pids_by_comm("eww"):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        for _ in range(20):
            if not _pids_by_comm("eww"):
                break
            time.sleep(0.03)
        atomic_write(win_path, new_win_yuck)

    scss_vars = f"""// Сгенерировано Theme Hub (переменные палитры)
$fg:          {fg};
$fg-dim:      {rgba_css(fg, 0.58)};
$fg-faint:    {rgba_css(fg, 0.28)};
$accent:      {accent};
$accent-fg:   {accent_fg};
$bg-solid:    {bg};
$bg-alt:      {bg_alt};
$glass:       {rgba_css(bg, bar_op)};
$glass-pop:   {rgba_css(bg, pop_op)};
$line:        {rgba_css(fg, 0.11)};
$hover:       {rgba_css(fg, 0.14)};
$warn:        {warn};
$ui-font:     "{ui_font}";
$mono-font:   "{mono_font}";
$ui-size:     {ui_size}px;
$pill-radius: {radius}px;
$pop-radius:  {pop_radius}px;
"""
    layout_scss = (
        "// Сгенерировано Theme Hub (правила макета и пользовательские оверрайды)\n"
        + build_layout_eww_scss(lay, radius)
        + read_layout_override(lay_id, "eww.scss")
        + read_override(tid, "eww.scss")
    )

    css_changed = atomic_write(CFG / "eww" / "theme.scss", scss_vars)
    if atomic_write(CFG / "eww" / "layout.scss", layout_scss):
        css_changed = True

    icons_dst = CFG / "eww" / "icons"
    use_ascii_icons = (bar_style in ("crt", "cyber-glass")) and TPL_ICONS_ASCII_DIR.is_dir()
    tpl_dir = TPL_ICONS_ASCII_DIR if use_ascii_icons else TPL_ICONS_DIR
    icon_pack = "ascii" if use_ascii_icons else "std"
    if tpl_dir.exists():
        stamp_path = HOME / ".cache" / "eww" / "icons.stamp"
        tpls = list(tpl_dir.glob("*.svg"))
        want_stamp = f"{icon_pack}|{fg}|{bg}|{warn}|{accent}|{len(tpls)}"
        cur_stamp = ""
        if stamp_path.is_file():
            try:
                cur_stamp = stamp_path.read_text(encoding="utf-8").strip()
            except OSError:
                pass
        cur_pack = cur_stamp.split("|", 1)[0] if cur_stamp else ""
        pack_changed = cur_pack != icon_pack
        need_icons = (cur_stamp != want_stamp) or not icons_dst.is_dir() or not all((icons_dst / p.name).exists() for p in tpls)
        if need_icons:
            icons_dst.mkdir(parents=True, exist_ok=True)
            col_map = {"#e6e6e6": fg, "#101012": bg, "#ff7b7b": warn, "#00ff88": accent}
            svg_re = re.compile(r"#(?:e6e6e6|101012|ff7b7b|00ff88)", re.IGNORECASE)
            for src in tpls:
                svg = src.read_text(encoding="utf-8")
                svg = svg_re.sub(lambda m: col_map[m.group(0).lower()], svg)
                if atomic_write(icons_dst / src.name, svg):
                    css_changed = True
            atomic_write(stamp_path, want_stamp + "\n")
            if pack_changed:
                if not win_will_change:
                    switch_flag.parent.mkdir(parents=True, exist_ok=True)
                    switch_flag.write_text(str(os.getpid()), encoding="utf-8")
                    for pid in _pids_by_comm("eww"):
                        try:
                            os.kill(pid, signal.SIGTERM)
                        except OSError:
                            pass
                    for _ in range(20):
                        if not _pids_by_comm("eww"):
                            break
                        time.sleep(0.03)
                win_will_change = True

    return css_changed, win_will_change


def build_niri_animations_kdl(preset: str, speed: float = 1.0) -> str:
    slowdown = max(0.4, min(2.5, round(1.0 / max(0.4, float(speed)), 2)))

    if preset == "off":
        return "animations {\n    off\n}"

    if preset == "snappy":
        return f"""animations {{
    slowdown {slowdown}
    workspace-switch {{
        spring damping-ratio=1.0 stiffness=1250 epsilon=0.0001
    }}
    horizontal-view-movement {{
        spring damping-ratio=1.0 stiffness=1200 epsilon=0.0001
    }}
    window-movement {{
        spring damping-ratio=1.0 stiffness=1150 epsilon=0.0001
    }}
    window-resize {{
        spring damping-ratio=1.0 stiffness=1150 epsilon=0.0001
    }}
    overview-open-close {{
        spring damping-ratio=1.0 stiffness=1150 epsilon=0.0001
    }}
    window-open {{
        duration-ms 135
        curve "ease-out-expo"
    }}
    window-close {{
        duration-ms 115
        curve "ease-out-quad"
    }}
}}"""

    if preset == "bouncy-hypr":
        return f"""animations {{
    slowdown {slowdown}
    workspace-switch {{
        spring damping-ratio=0.70 stiffness=760 epsilon=0.0001
    }}
    horizontal-view-movement {{
        spring damping-ratio=0.74 stiffness=780 epsilon=0.0001
    }}
    window-movement {{
        spring damping-ratio=0.72 stiffness=740 epsilon=0.0001
    }}
    window-resize {{
        spring damping-ratio=0.78 stiffness=800 epsilon=0.0001
    }}
    overview-open-close {{
        spring damping-ratio=0.74 stiffness=780 epsilon=0.0001
    }}
    window-open {{
        spring damping-ratio=0.68 stiffness=720 epsilon=0.0001
        custom-shader r"
            vec4 open_color(vec3 coords_geo, vec3 size_geo) {{
                float p = niri_progress;
                float cp = niri_clamped_progress;
                float scale = mix(0.84, 1.0, p);
                vec2 c = (coords_geo.xy - vec2(0.5)) / max(0.05, scale) + vec2(0.5);
                c.y += (1.0 - p) * (24.0 / max(1.0, size_geo.y));
                if (c.x < 0.0 || c.x > 1.0 || c.y < 0.0 || c.y > 1.0) {{
                    return vec4(0.0);
                }}
                vec3 tex = niri_geo_to_tex * vec3(c, 1.0);
                return texture2D(niri_tex, tex.st) * smoothstep(0.0, 0.55, cp);
            }}
        "
    }}
    window-close {{
        duration-ms 185
        curve "ease-out-cubic"
        custom-shader r"
            vec4 close_color(vec3 coords_geo, vec3 size_geo) {{
                float p = niri_clamped_progress;
                float scale = mix(1.0, 0.88, p * p);
                vec2 c = (coords_geo.xy - vec2(0.5)) / max(0.05, scale) + vec2(0.5);
                c.y -= (p * p) * (18.0 / max(1.0, size_geo.y));
                if (c.x < 0.0 || c.x > 1.0 || c.y < 0.0 || c.y > 1.0) {{
                    return vec4(0.0);
                }}
                vec3 tex = niri_geo_to_tex * vec3(c, 1.0);
                return texture2D(niri_tex, tex.st) * (1.0 - p);
            }}
        "
    }}
}}"""

    if preset == "cyber-crt":
        return f"""animations {{
    slowdown {slowdown}
    workspace-switch {{
        spring damping-ratio=0.92 stiffness=980 epsilon=0.0001
    }}
    horizontal-view-movement {{
        spring damping-ratio=0.94 stiffness=980 epsilon=0.0001
    }}
    window-movement {{
        spring damping-ratio=0.92 stiffness=950 epsilon=0.0001
    }}
    window-resize {{
        spring damping-ratio=0.94 stiffness=980 epsilon=0.0001
    }}
    overview-open-close {{
        spring damping-ratio=0.90 stiffness=920 epsilon=0.0001
    }}
    window-open {{
        duration-ms 220
        curve "ease-out-expo"
        custom-shader r"
            vec4 open_color(vec3 coords_geo, vec3 size_geo) {{
                float p = niri_clamped_progress;
                float sx = smoothstep(0.0, 0.45, p);
                float sy = smoothstep(0.20, 1.0, p);
                vec2 c = vec2(
                    (coords_geo.x - 0.5) / max(0.008, sx) + 0.5,
                    (coords_geo.y - 0.5) / max(0.006, sy) + 0.5
                );
                if (c.x < 0.0 || c.x > 1.0 || c.y < 0.0 || c.y > 1.0) {{
                    return vec4(0.0);
                }}
                vec3 tex = niri_geo_to_tex * vec3(c, 1.0);
                vec4 col = texture2D(niri_tex, tex.st);
                float flash = (1.0 - sy) * 0.55;
                return vec4(col.rgb + vec3(flash * col.a), col.a) * smoothstep(0.0, 0.2, p);
            }}
        "
    }}
    window-close {{
        duration-ms 210
        curve "ease-out-quad"
        custom-shader r"
            vec4 close_color(vec3 coords_geo, vec3 size_geo) {{
                float p = niri_clamped_progress;
                float sy = 1.0 - smoothstep(0.0, 0.62, p);
                float sx = 1.0 - smoothstep(0.52, 1.0, p);
                vec2 c = vec2(
                    (coords_geo.x - 0.5) / max(0.008, sx) + 0.5,
                    (coords_geo.y - 0.5) / max(0.005, sy) + 0.5
                );
                if (c.x < 0.0 || c.x > 1.0 || c.y < 0.0 || c.y > 1.0) {{
                    return vec4(0.0);
                }}
                vec3 tex = niri_geo_to_tex * vec3(c, 1.0);
                vec4 col = texture2D(niri_tex, tex.st);
                float beam = smoothstep(0.25, 0.65, p) * 0.65;
                return vec4(col.rgb + vec3(beam * col.a), col.a) * (1.0 - smoothstep(0.82, 1.0, p));
            }}
        "
    }}
}}"""

    # smooth-spring (по умолчанию: упругая физика macOS + мягкое всплытие окон)
    return f"""animations {{
    slowdown {slowdown}
    workspace-switch {{
        spring damping-ratio=0.88 stiffness=820 epsilon=0.0001
    }}
    horizontal-view-movement {{
        spring damping-ratio=0.90 stiffness=840 epsilon=0.0001
    }}
    window-movement {{
        spring damping-ratio=0.88 stiffness=800 epsilon=0.0001
    }}
    window-resize {{
        spring damping-ratio=0.90 stiffness=850 epsilon=0.0001
    }}
    overview-open-close {{
        spring damping-ratio=0.88 stiffness=820 epsilon=0.0001
    }}
    window-open {{
        duration-ms 210
        curve "ease-out-expo"
        custom-shader r"
            vec4 open_color(vec3 coords_geo, vec3 size_geo) {{
                float p = niri_clamped_progress;
                float scale = mix(0.92, 1.0, p);
                vec2 c = (coords_geo.xy - vec2(0.5)) / scale + vec2(0.5);
                c.y += (1.0 - p) * (20.0 / max(1.0, size_geo.y));
                if (c.x < 0.0 || c.x > 1.0 || c.y < 0.0 || c.y > 1.0) {{
                    return vec4(0.0);
                }}
                vec3 tex = niri_geo_to_tex * vec3(c, 1.0);
                return texture2D(niri_tex, tex.st) * smoothstep(0.0, 0.65, p);
            }}
        "
    }}
    window-close {{
        duration-ms 175
        curve "ease-out-cubic"
        custom-shader r"
            vec4 close_color(vec3 coords_geo, vec3 size_geo) {{
                float p = niri_clamped_progress;
                float scale = mix(1.0, 0.93, p);
                vec2 c = (coords_geo.xy - vec2(0.5)) / scale + vec2(0.5);
                c.y -= p * (14.0 / max(1.0, size_geo.y));
                if (c.x < 0.0 || c.x > 1.0 || c.y < 0.0 || c.y > 1.0) {{
                    return vec4(0.0);
                }}
                vec3 tex = niri_geo_to_tex * vec3(c, 1.0);
                return texture2D(niri_tex, tex.st) * (1.0 - p);
            }}
        "
    }}
}}"""


def _detect_hybrid_drm_devices() -> tuple[str, str]:
    """
    На гибридных ноутбуках (iGPU + NVIDIA dGPU) возвращает (igpu_dev, ignore_nv_dev)
    для блока debug { render-drm-device ...; ignore-drm-device ...; } в niri/theme.kdl.
    Использует стабильные пути /dev/dri/by-path/pci-<bdf>-card (если есть), чтобы
    нумерация card0/card1 после перезагрузки не сбивала выбор GPU.
    ignore-drm-device добавляется только если к NVIDIA сейчас не подключён внешний монитор.
    """
    igpu_dev = ""
    nv_dev = ""
    nv_has_connected = False
    for card_dir in sorted(Path("/sys/class/drm").glob("card[0-9]*")):
        if "-" in card_dir.name:
            continue
        dev_dir = card_dir / "device"
        try:
            vendor = (dev_dir / "vendor").read_text(encoding="utf-8", errors="ignore").strip().lower()
            cls = (dev_dir / "class").read_text(encoding="utf-8", errors="ignore").strip().lower()
        except OSError:
            continue
        if not cls.startswith("0x03"):
            continue
        bdf = dev_dir.resolve().name
        by_path = Path(f"/dev/dri/by-path/pci-{bdf}-card")
        cand = str(by_path) if by_path.exists() else str(Path("/dev/dri") / card_dir.name)
        if not Path(cand).exists():
            continue
        if vendor == "0x10de" and not nv_dev:
            nv_dev = cand
            for st_file in Path("/sys/class/drm").glob(f"{card_dir.name}-*/status"):
                try:
                    if st_file.read_text(encoding="utf-8", errors="ignore").strip() == "connected":
                        nv_has_connected = True
                        break
                except OSError:
                    pass
        elif vendor in ("0x1002", "0x8086") and not igpu_dev:
            igpu_dev = cand
    if igpu_dev and nv_dev:
        return igpu_dev, ("" if nv_has_connected else nv_dev)
    return "", ""


def apply_niri(st: dict, th: dict, lay: dict) -> bool:
    tid = th["id"]
    lay_id = lay["id"]
    accent = st["custom_accent"] if st.get("custom_accent") else th["accent"]
    gaps = int(st["gaps"])
    radius = 0 if is_sharp_layout(lay) else int(st["radius"])
    blur_passes = int(st["blur_passes"])
    border_on = bool(st.get("active_border", False))
    border_state = "on" if border_on else "off"
    border_bg_tint = "true" if bool(st.get("border_bg_tint", False)) else "false"
    anim_preset = str(st.get("anim_preset", "smooth-spring"))
    anim_speed = float(st.get("anim_speed", 1.0))

    if blur_passes <= 0:
        blur_block = "blur {\n    off\n}"
    else:
        blur_block = f"""blur {{
    passes {blur_passes}
    offset 8
    noise 0.025
    saturation 0.85
}}"""

    anim_block = build_niri_animations_kdl(anim_preset, anim_speed)

    igpu_drm, nv_ignore_drm = _detect_hybrid_drm_devices()
    drm_lines = []
    if igpu_drm:
        drm_lines.append(f'    render-drm-device "{igpu_drm}"')
    if nv_ignore_drm:
        drm_lines.append(f'    ignore-drm-device "{nv_ignore_drm}"')
    drm_block = ("debug {\n" + "\n".join(drm_lines) + "\n}\n\n") if drm_lines else ""

    kdl = (
        f"""// Сгенерировано Theme Hub
{drm_block}layout {{
    gaps {gaps}
    border {{
        {border_state}
        width 2
        active-color "{accent}"
        inactive-color "{hex_alpha(th['fg'], 0.14)}"
        urgent-color "{th.get('warn', '#ff7b7b')}"
    }}
}}

{blur_block}

{anim_block}

overview {{
    backdrop-color "{th['bg']}"
}}

window-rule {{
    geometry-corner-radius {radius}
    clip-to-geometry true
    draw-border-with-background {border_bg_tint}
}}
"""
        + read_layout_override(lay_id, "niri.kdl")
        + read_override(tid, "niri.kdl")
    )

    return atomic_write(CFG / "niri" / "theme.kdl", kdl)


def apply_swaync(st: dict, th: dict, lay: dict) -> bool:
    tid = th["id"]
    lay_id = lay["id"]
    bar_style = resolve_bar_style(lay)
    sharp = is_sharp_layout(lay)
    r, g, b = hex_to_rgb(th["bg"])
    ar, ag, ab = hex_to_rgb(th["bg_alt"])
    accent = st["custom_accent"] if st.get("custom_accent") else th["accent"]
    pop_op = float(st["popup_opacity"])
    radius = 0 if sharp else max(0, int(st["radius"]) + 2)
    border_col = accent if sharp else rgba_css(th["fg"], 0.15)
    ui_font = st["mono_font"] if bar_style == "crt" else st["ui_font"]

    ascii_extra = ""
    if bar_style == "crt":
        ascii_extra = f"""
.control-center,
.notification-row .notification-background .notification {{
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.18) 2px,
    rgba(0, 0, 0, 0.18) 3px
  );
  border: 2px solid {accent};
  border-radius: 0px;
}}
"""
    elif bar_style == "cyber-glass":
        ascii_extra = f"""
.control-center,
.notification-row .notification-background .notification {{
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.12) 2px,
    rgba(0, 0, 0, 0.12) 3px
  );
  border-left: 3px solid {accent};
}}
"""

    css = f"""/* Сгенерировано Theme Hub */
:root {{
  --cc-bg: {rgba_css(th['bg'], pop_op)};
  --noti-border-color: {border_col};
  --noti-bg: {r}, {g}, {b};
  --noti-bg-alpha: {min(0.95, pop_op):.2f};
  --noti-bg-darker: rgb({max(0, r-10)}, {max(0, g-10)}, {max(0, b-10)});
  --noti-bg-hover: rgb({ar}, {ag}, {ab});
  --noti-bg-focus: {rgba_css(th['bg_alt'], 0.75)};
  --noti-close-bg: {rgba_css(th['fg'], 0.10)};
  --noti-close-bg-hover: {rgba_css(th['fg'], 0.18)};
  --text-color: {th['fg']};
  --text-color-disabled: {rgba_css(th['fg'], 0.45)};
  --bg-selected: {accent};
  --border-radius: {radius}px;
}}

@define-color cc-bg {rgba_css(th['bg'], pop_op)};
@define-color noti-border-color {border_col};
@define-color noti-bg {rgba_css(th['bg'], min(0.92, pop_op))};
@define-color noti-bg-opaque {th['bg']};
@define-color noti-bg-darker {th['bg']};
@define-color noti-bg-hover {th['bg_alt']};
@define-color noti-bg-hover-opaque {th['bg_alt']};
@define-color text-color {th['fg']};
@define-color bg-selected {accent};

* {{
  font-family: "{ui_font}", "Noto Sans CJK JP", "Noto Color Emoji", sans-serif;
}}

.notification-row .notification-background .notification {{
  transition: background-color 180ms cubic-bezier(0.22, 1, 0.36, 1),
              border-color 180ms cubic-bezier(0.22, 1, 0.36, 1),
              box-shadow 180ms cubic-bezier(0.22, 1, 0.36, 1);
}}

.notification-row .notification-background .notification:hover {{
  border-color: {rgba_css(accent, 0.45)};
}}

.notification-row .notification-background .notification .notification-default-action,
.notification-row .notification-background .notification .notification-action > button,
.close-button,
.widget-title > button,
.widget-buttons-grid flowboxchild > button {{
  transition: background-color 160ms cubic-bezier(0.22, 1, 0.36, 1),
              color 150ms ease,
              border-color 160ms ease;
}}
""" + ascii_extra + read_layout_override(lay_id, "swaync.css") + read_override(tid, "swaync.css")

    return atomic_write(CFG / "swaync" / "theme.css", css)


def _detect_rofi_icon_theme() -> str:
    if (HOME / ".local/share/icons/PapirusFast/index.theme").is_file():
        return "PapirusFast"
    for cand in ("Papirus-Dark", "Papirus", "breeze-dark", "Adwaita"):
        if Path(f"/usr/share/icons/{cand}/index.theme").is_file() or (HOME / f".local/share/icons/{cand}/index.theme").is_file():
            return cand
    return "Adwaita"


def build_rofi_launcher_theme(style_kind: str, radius: int) -> str:
    rofi_icons = _detect_rofi_icon_theme()
    common_cfg = f"""configuration {{
    modi:                       "top:~/.config/rofi/scripts/top-apps.py,drun,run,filebrowser,window";
    show-icons:                 true;
    icon-theme:                 "{rofi_icons}";
    display-top:                "TOP";
    display-drun:               "APPS";
    display-run:                "RUN";
    display-filebrowser:        "FILES";
    display-window:             "WIN";
    drun-display-format:        "{{name}}";
    drun-use-desktop-cache:     true;
    drun-reload-desktop-cache:  true;
    window-format:              "{{w}} · {{c}}";
}}

@import "~/.config/rofi/theme-colors.rasi"
"""

    if style_kind == "startmenu":
        r = max(10, radius + 2)
        return common_cfg + f"""
window {{
    transparency:     "real";
    location:         south;
    anchor:           south;
    y-offset:         -58px;
    width:            740px;
    border:           1px;
    border-color:     @line;
    border-radius:    {r}px;
    background-color: @bg-glass;
}}
mainbox {{
    spacing:          14px;
    padding:          18px 20px;
    background-color: transparent;
    children:         [ "inputbar", "mode-switcher", "listview" ];
}}
inputbar {{
    spacing:          10px;
    padding:          10px 14px;
    border-radius:    {max(6, r - 4)}px;
    background-color: @bg-alt-glass;
    text-color:       @foreground;
    children:         [ "textbox-prompt-colon", "entry" ];
}}
textbox-prompt-colon {{
    expand:           false;
    str:              "";
    background-color: transparent;
    text-color:       @selected;
}}
entry {{
    background-color: transparent;
    text-color:       @foreground;
    placeholder:      "Поиск приложений…";
    placeholder-color:@dim;
}}
mode-switcher {{
    spacing:          8px;
    background-color: transparent;
}}
button {{
    padding:          7px 10px;
    border-radius:    {max(6, r - 6)}px;
    background-color: @bg-alt-glass;
    text-color:       @foreground;
    cursor:           pointer;
}}
button selected {{
    background-color: @selected;
    text-color:       @selected-fg;
}}
listview {{
    columns:          5;
    lines:            3;
    fixed-height:     true;
    fixed-columns:    true;
    spacing:          8px;
    scrollbar:        false;
    background-color: transparent;
}}
element {{
    padding:          10px 6px;
    spacing:          6px;
    border-radius:    {max(6, r - 4)}px;
    orientation:      vertical;
    background-color: transparent;
    text-color:       @foreground;
    cursor:           pointer;
}}
element normal.normal,
element alternate.normal {{
    background-color: transparent;
    text-color:       @foreground;
}}
element normal.active,
element alternate.active {{
    background-color: transparent;
    text-color:       @active;
}}
element selected.normal {{
    background-color: @selected;
    text-color:       @selected-fg;
}}
element-icon {{
    size:             44px;
    background-color: transparent;
    horizontal-align: 0.5;
}}
element-text {{
    background-color: transparent;
    text-color:       inherit;
    horizontal-align: 0.5;
}}
"""

    if style_kind == "raycast":
        return common_cfg + """
window {
    transparency:     "real";
    location:         center;
    anchor:           center;
    width:            580px;
    border:           2px;
    border-color:     @selected;
    border-radius:    0px;
    background-color: @bg-glass;
}
mainbox {
    spacing:          0px;
    padding:          0px;
    background-color: transparent;
    children:         [ "inputbar", "mode-switcher", "listview" ];
}
inputbar {
    spacing:          12px;
    padding:          14px 16px;
    border:           0px 0px 1px 0px;
    border-color:     @line;
    background-color: @bg-alt-glass;
    text-color:       @foreground;
    children:         [ "textbox-prompt-colon", "entry" ];
}
textbox-prompt-colon {
    expand:           false;
    str:              ">_";
    background-color: transparent;
    text-color:       @selected;
}
entry {
    background-color: transparent;
    text-color:       @foreground;
    placeholder:      "Команда или приложение…";
    placeholder-color:@dim;
}
mode-switcher {
    spacing:          0px;
    border:           0px 0px 1px 0px;
    border-color:     @line;
    background-color: transparent;
}
button {
    padding:          7px 10px;
    border-radius:    0px;
    background-color: transparent;
    text-color:       @dim;
    cursor:           pointer;
}
button selected {
    background-color: @selected;
    text-color:       @selected-fg;
}
listview {
    columns:          1;
    lines:            9;
    fixed-height:     true;
    spacing:          2px;
    padding:          8px;
    scrollbar:        false;
    background-color: transparent;
}
element {
    padding:          8px 12px;
    spacing:          12px;
    border-radius:    0px;
    orientation:      horizontal;
    background-color: transparent;
    text-color:       @foreground;
    cursor:           pointer;
}
element normal.normal,
element alternate.normal {
    background-color: transparent;
    text-color:       @foreground;
}
element normal.active,
element alternate.active {
    background-color: transparent;
    text-color:       @active;
}
element selected.normal {
    background-color: @selected;
    text-color:       @selected-fg;
}
element-icon {
    size:             26px;
    background-color: transparent;
}
element-text {
    background-color: transparent;
    text-color:       inherit;
    vertical-align:   0.5;
}
"""

    if style_kind == "crt":
        return common_cfg + """
* {
    font:             "JetBrainsMono Nerd Font 11";
}
window {
    transparency:     "real";
    location:         center;
    anchor:           center;
    width:            620px;
    border:           2px;
    border-color:     @selected;
    border-radius:    0px;
    background-color: @bg-glass;
}
mainbox {
    spacing:          0px;
    padding:          0px;
    background-color: transparent;
    children:         [ "inputbar", "mode-switcher", "listview" ];
}
inputbar {
    spacing:          10px;
    padding:          14px 16px;
    border:           0px 0px 2px 0px;
    border-color:     @selected;
    background-color: @bg-alt-glass;
    text-color:       @foreground;
    children:         [ "textbox-prompt-colon", "entry" ];
}
textbox-prompt-colon {
    expand:           false;
    str:              "▸ RUN ▸";
    background-color: transparent;
    text-color:       @selected;
}
entry {
    background-color: transparent;
    text-color:       @foreground;
    placeholder:      "введите команду или приложение_";
    placeholder-color:@dim;
}
mode-switcher {
    spacing:          0px;
    border:           0px 0px 1px 0px;
    border-color:     @line;
    background-color: transparent;
}
button {
    padding:          7px 8px;
    border-radius:    0px;
    background-color: transparent;
    text-color:       @dim;
    cursor:           pointer;
}
button selected {
    background-color: @selected;
    text-color:       @selected-fg;
}
listview {
    columns:          1;
    lines:            9;
    fixed-height:     true;
    spacing:          2px;
    padding:          8px;
    scrollbar:        false;
    background-color: transparent;
}
element {
    padding:          8px 12px;
    spacing:          12px;
    border-radius:    0px;
    orientation:      horizontal;
    background-color: transparent;
    text-color:       @foreground;
    cursor:           pointer;
}
element normal.normal,
element alternate.normal {
    background-color: transparent;
    text-color:       @foreground;
}
element normal.active,
element alternate.active {
    background-color: transparent;
    text-color:       @active;
}
element selected.normal {
    background-color: @selected;
    text-color:       @selected-fg;
}
element-icon {
    size:             24px;
    background-color: transparent;
}
element-text {
    background-color: transparent;
    text-color:       inherit;
    vertical-align:   0.5;
}
"""

    if style_kind == "cyber-hud":
        r = max(6, radius)
        return common_cfg + f"""
window {{
    transparency:     "real";
    location:         center;
    anchor:           center;
    width:            700px;
    border:           1px;
    border-color:     @selected;
    border-radius:    {r}px;
    background-color: @bg-glass;
}}
mainbox {{
    spacing:          12px;
    padding:          16px 18px;
    background-color: transparent;
    children:         [ "inputbar", "mode-switcher", "listview" ];
}}
inputbar {{
    spacing:          10px;
    padding:          11px 14px;
    border:           0px 0px 2px 0px;
    border-color:     @selected;
    border-radius:    {max(4, r - 2)}px;
    background-color: @bg-alt-glass;
    text-color:       @foreground;
    children:         [ "textbox-prompt-colon", "entry" ];
}}
textbox-prompt-colon {{
    expand:           false;
    font:             "JetBrainsMono Nerd Font Bold 11";
    str:              "▸ HUD ▸";
    background-color: transparent;
    text-color:       @selected;
}}
entry {{
    background-color: transparent;
    text-color:       @foreground;
    placeholder:      "Поиск приложений и команд…";
    placeholder-color:@dim;
}}
mode-switcher {{
    spacing:          6px;
    background-color: transparent;
}}
button {{
    font:             "JetBrainsMono Nerd Font 10";
    padding:          6px 10px;
    border:           1px;
    border-color:     @line;
    border-radius:    {max(4, r - 3)}px;
    background-color: @bg-alt-glass;
    text-color:       @dim;
    cursor:           pointer;
}}
button selected {{
    border-color:     @selected;
    background-color: @selected;
    text-color:       @selected-fg;
}}
listview {{
    columns:          2;
    lines:            6;
    fixed-height:     true;
    fixed-columns:    true;
    spacing:          6px;
    scrollbar:        false;
    background-color: transparent;
}}
element {{
    padding:          9px 10px;
    spacing:          10px;
    border-radius:    {max(4, r - 2)}px;
    orientation:      horizontal;
    background-color: transparent;
    text-color:       @foreground;
    cursor:           pointer;
}}
element normal.normal,
element alternate.normal {{
    background-color: transparent;
    text-color:       @foreground;
}}
element normal.active,
element alternate.active {{
    background-color: transparent;
    text-color:       @active;
}}
element selected.normal {{
    background-color: @selected;
    text-color:       @selected-fg;
}}
element-icon {{
    size:             28px;
    background-color: transparent;
}}
element-text {{
    background-color: transparent;
    text-color:       inherit;
    vertical-align:   0.5;
}}
"""

    if style_kind == "spotlight":
        return common_cfg + """
window {
    transparency:     "real";
    location:         center;
    anchor:           center;
    width:            680px;
    border:           1px;
    border-color:     @selected;
    border-radius:    24px;
    background-color: @bg-glass;
}
mainbox {
    spacing:          14px;
    padding:          20px 22px;
    background-color: transparent;
    children:         [ "inputbar", "listview", "mode-switcher" ];
}
inputbar {
    spacing:          12px;
    padding:          12px 18px;
    border-radius:    999px;
    background-color: @bg-alt-glass;
    text-color:       @foreground;
    children:         [ "textbox-prompt-colon", "entry" ];
}
textbox-prompt-colon {
    expand:           false;
    str:              "";
    background-color: transparent;
    text-color:       @selected;
}
entry {
    background-color: transparent;
    text-color:       @foreground;
    placeholder:      "Spotlight поиск…";
    placeholder-color:@dim;
}
mode-switcher {
    spacing:          10px;
    background-color: transparent;
}
button {
    padding:          8px 12px;
    border-radius:    999px;
    background-color: @bg-alt-glass;
    text-color:       @foreground;
    cursor:           pointer;
}
button selected {
    background-color: @selected;
    text-color:       @selected-fg;
}
listview {
    columns:          2;
    lines:            5;
    fixed-height:     true;
    fixed-columns:    true;
    spacing:          8px;
    scrollbar:        false;
    background-color: transparent;
}
element {
    padding:          10px 14px;
    spacing:          12px;
    border-radius:    999px;
    orientation:      horizontal;
    background-color: transparent;
    text-color:       @foreground;
    cursor:           pointer;
}
element normal.normal,
element alternate.normal {
    background-color: transparent;
    text-color:       @foreground;
}
element normal.active,
element alternate.active {
    background-color: transparent;
    text-color:       @active;
}
element selected.normal {
    background-color: @selected;
    text-color:       @selected-fg;
}
element-icon {
    size:             34px;
    background-color: transparent;
}
element-text {
    background-color: transparent;
    text-color:       inherit;
    vertical-align:   0.5;
}
"""

    # showcase (широкая витрина с баннером 6x3, как базовый style-6)
    r = max(12, radius + 4)
    return common_cfg + f"""
window {{
    transparency:     "real";
    location:         center;
    anchor:           center;
    width:            1000px;
    border-radius:    {r}px;
    background-color: @background;
    background-image: url("~/.config/rofi/images/anime-rofi.jpg");
}}
mainbox {{
    spacing:          0px;
    background-color: transparent;
    orientation:      vertical;
    children:         [ "inputbar", "listbox" ];
}}
listbox {{
    spacing:          20px;
    padding:          20px;
    background-color: transparent;
    orientation:      vertical;
    children:         [ "message", "listview" ];
}}
inputbar {{
    spacing:          10px;
    padding:          100px 60px;
    background-color: transparent;
    text-color:       @foreground;
    orientation:      horizontal;
    children:         [ "textbox-prompt-colon", "entry", "dummy", "mode-switcher" ];
}}
textbox-prompt-colon {{
    expand:           false;
    str:              "";
    padding:          12px 15px;
    border-radius:    100%;
    background-color: @bg-alt-glass;
    text-color:       inherit;
}}
entry {{
    expand:           false;
    width:            280px;
    padding:          12px 16px;
    border-radius:    100%;
    background-color: @bg-alt-glass;
    text-color:       inherit;
    cursor:           text;
    placeholder:      "Search";
    placeholder-color:inherit;
}}
dummy {{
    expand:           true;
    background-color: transparent;
}}
mode-switcher {{
    spacing:          8px;
    background-color: transparent;
}}
button {{
    width:            72px;
    padding:          12px 8px;
    border-radius:    100%;
    background-color: @bg-alt-glass;
    text-color:       inherit;
    cursor:           pointer;
}}
button selected {{
    background-color: @selected;
    text-color:       @selected-fg;
}}
listview {{
    columns:          6;
    lines:            3;
    cycle:            true;
    dynamic:          true;
    scrollbar:        false;
    layout:           vertical;
    fixed-height:     true;
    fixed-columns:    true;
    spacing:          10px;
    background-color: transparent;
    text-color:       @foreground;
}}
element {{
    spacing:          10px;
    padding:          10px;
    border-radius:    {r}px;
    background-color: transparent;
    text-color:       @foreground;
    cursor:           pointer;
    orientation:      vertical;
}}
element normal.normal,
element alternate.normal {{
    background-color: transparent;
    text-color:       @foreground;
}}
element normal.active,
element alternate.active {{
    background-color: transparent;
    text-color:       @active;
}}
element selected.normal {{
    background-color: @selected;
    text-color:       @selected-fg;
}}
element-icon {{
    background-color: transparent;
    size:             64px;
    horizontal-align: 0.5;
}}
element-text {{
    background-color: transparent;
    text-color:       inherit;
    vertical-align:   0.5;
    horizontal-align: 0.5;
}}
message {{
    background-color: transparent;
}}
textbox {{
    padding:          15px;
    border-radius:    {r}px;
    background-color: @bg-alt-glass;
    text-color:       @foreground;
}}
"""


def apply_rofi(st: dict, th: dict, lay: dict) -> None:
    tid = th["id"]
    lay_id = lay["id"]
    sharp = is_sharp_layout(lay)
    accent = st["custom_accent"] if st.get("custom_accent") else th["accent"]
    accent_fg = contrast_fg_for(accent)
    pop_op = float(st["popup_opacity"])
    radius = 0 if sharp else max(0, int(st["radius"]) + 4)
    bar_style = resolve_bar_style(lay)
    ui_font = st["mono_font"] if bar_style == "crt" else st["ui_font"]
    ui_size = int(st["ui_font_size"]) + 1
    ov_rasi = read_override(tid, "rofi.rasi")
    lay_rasi = read_layout_override(lay_id, "rofi.rasi")
    lay_full_rasi = read_layout_override(lay_id, "rofi-full.rasi")

    glass_rasi = f"""/* Сгенерировано Theme Hub — тема Rofi dmenu */
* {{
    bg:        {hex_alpha(th['bg'], pop_op)};
    fg:        {th['fg']};
    dim:       {hex_alpha(th['fg'], 0.55)};
    sel:       {hex_alpha(accent, 0.22)};
    sel-fg:    {accent};
    line:      {hex_alpha(th['fg'], 0.14)};
    font:      "{ui_font} {ui_size}";
}}

window {{
    background-color: @bg;
    border: {"2px" if sharp else "1px"};
    border-color: {"@sel-fg" if sharp else "@line"};
    border-radius: {radius}px;
    width: 560px;
}}

mainbox {{
    padding: 12px;
    background-color: transparent;
}}

inputbar {{
    padding: 10px 12px;
    border-radius: {0 if radius == 0 else max(4, radius - 4)}px;
    background-color: transparent;
    text-color: @fg;
    children: [prompt, entry];
}}

prompt {{ text-color: @dim; padding: 0 10px 0 0; background-color: transparent; }}
entry  {{ text-color: @fg; background-color: transparent; }}

listview {{
    margin: 10px 0 0 0;
    scrollbar: false;
    background-color: transparent;
}}

element {{
    padding: 9px 12px;
    border-radius: {0 if radius == 0 else max(4, radius - 4)}px;
    background-color: transparent;
    text-color: @fg;
}}

element normal.normal,
element alternate.normal {{
    background-color: transparent;
    text-color: @fg;
}}

element selected.normal {{
    background-color: @sel;
    text-color: @sel-fg;
}}

element-text {{
    background-color: transparent;
    text-color: inherit;
}}
""" + ov_rasi
    atomic_write(CFG / "rofi" / "Themes" / "glass.rasi", glass_rasi)

    launcher_colors = f"""/* Сгенерировано Theme Hub — палитра лаунчера */
* {{
    font:           "{ui_font} {max(10, ui_size - 2)}";
    background:     {th['bg']};
    bg-glass:       {hex_alpha(th['bg'], pop_op)};
    bg-alt-glass:   {hex_alpha(th['bg_alt'], min(0.85, pop_op + 0.08))};
    background-alt: {th['bg_alt']};
    foreground:     {th['fg']};
    dim:            {hex_alpha(th['fg'], 0.55)};
    line:           {hex_alpha(th['fg'], 0.14)};
    selected:       {accent};
    selected-fg:    {accent_fg};
    active:         {accent};
    urgent:         {th.get('warn', '#ff7b7b')};
}}
""" + ov_rasi
    atomic_write(CFG / "rofi" / "theme-colors.rasi", launcher_colors)

    if lay_full_rasi.strip():
        launcher_rasi = lay_full_rasi.strip() + "\n" + lay_rasi + ov_rasi
    else:
        style_kind = lay.get("rofi_style", "showcase")
        launcher_rasi = build_rofi_launcher_theme(style_kind, 0 if sharp else int(st["radius"])) + lay_rasi
    atomic_write(CFG / "rofi" / "Themes" / "launcher-active.rasi", launcher_rasi)


def apply_kitty(st: dict, th: dict) -> bool:
    tid = th["id"]
    accent = st["custom_accent"] if st.get("custom_accent") else th["accent"]
    accent_fg = contrast_fg_for(accent)
    mono_font = st["mono_font"]
    mono_size = int(st["mono_font_size"])
    term_op = float(st["term_opacity"])
    ansi = th.get("ansi") or []

    lines = [
        "# Сгенерировано Theme Hub",
        f"font_family {mono_font}",
        f"font_size {mono_size}.0",
        f"background {th['bg']}",
        f"foreground {th['fg']}",
        f"cursor {accent}",
        f"selection_background {accent}",
        f"selection_foreground {accent_fg}",
        f"background_opacity {term_op:.2f}",
    ]
    outline_shader = CFG / "kitty" / "shaders" / "text-outline.slang"
    if term_op < 0.95:
        lines.append("text_composition_strategy 1.5 20")
        if outline_shader.is_file() and shutil.which("slangc"):
            lines.append("custom_shaders text-outline")
        else:
            lines.append("custom_shaders")
    else:
        lines.append("text_composition_strategy platform")
        lines.append("custom_shaders")
    for idx, col in enumerate(ansi[:16]):
        lines.append(f"color{idx} {col}")

    content = "\n".join(lines) + "\n" + read_override(tid, "kitty.conf")
    return atomic_write(CFG / "kitty" / "theme.conf", content)


def apply_hyprlock(st: dict, th: dict) -> None:
    accent = st["custom_accent"] if st.get("custom_accent") else th["accent"]
    warn = th.get("warn", "#ff7b7b")
    r_bg, g_bg, b_bg = hex_to_rgb(th["bg"])
    r_fg, g_fg, b_fg = hex_to_rgb(th["fg"])
    r_ac, g_ac, b_ac = hex_to_rgb(accent)
    r_wn, g_wn, b_wn = hex_to_rgb(warn)
    ui_font = st["ui_font"]
    radius = max(0, int(st["radius"]) + 2)
    blur_p = max(1, int(st["blur_passes"]))
    fg_strip = th["fg"].lstrip("#")
    wn_strip = warn.lstrip("#")

    conf = f"""# Сгенерировано Theme Hub — экран блокировки Hyprlock

general {{
    hide_cursor = true
    ignore_empty_input = true
    fail_timeout = 1500
}}

background {{
    monitor =
    path = screenshot
    color = rgba({r_bg}, {g_bg}, {b_bg}, 1.0)
    blur_passes = {blur_p}
    blur_size = 7
    noise = 0.015
    contrast = 0.90
    brightness = 0.65
    vibrancy = 0.12
}}

label {{
    monitor =
    text = $TIME
    color = rgba({r_fg}, {g_fg}, {b_fg}, 0.95)
    font_size = 86
    font_family = {ui_font} Bold
    position = 0, 145
    halign = center
    valign = center
    shadow_passes = 2
    shadow_size = 6
    shadow_color = rgba(0, 0, 0, 0.45)
}}

label {{
    monitor =
    text = cmd[update:60000] LC_TIME=ru_RU.UTF-8 date "+%A, %d %B"
    color = rgba({r_fg}, {g_fg}, {b_fg}, 0.68)
    font_size = 18
    font_family = {ui_font}
    position = 0, 62
    halign = center
    valign = center
}}

input-field {{
    monitor =
    size = 270, 44
    outline_thickness = 2
    dots_size = 0.24
    dots_spacing = 0.30
    dots_center = true
    outer_color = rgba({r_ac}, {g_ac}, {b_ac}, 0.55)
    inner_color = rgba({r_bg}, {g_bg}, {b_bg}, 0.78)
    font_color = rgba({r_fg}, {g_fg}, {b_fg}, 0.95)
    fade_on_empty = false
    rounding = {radius}
    placeholder_text = <span foreground="##{fg_strip}80">Пароль…</span>
    check_color = rgba({r_ac}, {g_ac}, {b_ac}, 0.85)
    fail_color = rgba({r_wn}, {g_wn}, {b_wn}, 0.90)
    fail_text = <span foreground="##{wn_strip}">Неверный пароль ($ATTEMPTS)</span>
    position = 0, -24
    halign = center
    valign = center
}}

label {{
    monitor =
    text = $LAYOUT
    color = rgba({r_fg}, {g_fg}, {b_fg}, 0.50)
    font_size = 12
    font_family = {ui_font}
    position = 0, -68
    halign = center
    valign = center
}}

label {{
    monitor =
    text = cmd[update:30000] cat /sys/class/power_supply/BAT*/capacity 2>/dev/null | head -n1 | awk '{{printf "Батарея %s%%", $1}}'
    color = rgba({r_fg}, {g_fg}, {b_fg}, 0.45)
    font_size = 12
    font_family = {ui_font}
    position = 0, 24
    halign = center
    valign = bottom
}}
"""
    atomic_write(CFG / "hypr" / "hyprlock.conf", conf)


def apply_optional_theme_wallpaper(st: dict, th: dict) -> None:
    if not st.get("apply_theme_wallpaper", True):
        return
    tid = th["id"]
    candidates = []
    if th.get("wallpaper"):
        candidates.append(Path(os.path.expanduser(str(th["wallpaper"]))))
    ov_dir = OVERRIDES_DIR / tid
    if ov_dir.is_dir():
        for ext in ("jpg", "jpeg", "png", "webp"):
            candidates.append(ov_dir / f"wallpaper.{ext}")
    for wp in candidates:
        if wp.is_file():
            if shutil.which("awww"):
                if not _pids_by_comm("awww-daemon") and shutil.which("awww-daemon"):
                    subprocess.Popen(
                        ["awww-daemon"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        close_fds=True,
                        start_new_session=True,
                    )
                    time.sleep(0.25)
                subprocess.Popen(
                    [
                        "awww", "img", str(wp),
                        "--transition-type", "center",
                        "--transition-fps", "120",
                        "--transition-duration", "1.1",
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    start_new_session=True,
                )
            elif shutil.which("waypaper"):
                subprocess.Popen(
                    ["waypaper", "--wallpaper", str(wp)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    start_new_session=True,
                )
            break


def _pids_by_comm(target: str) -> list[int]:
    """Быстрый поиск PID по /proc/<pid>/comm без порождения pgrep."""
    uid = os.getuid()
    pids: list[int] = []
    try:
        entries = os.scandir("/proc")
    except OSError:
        return pids
    with entries:
        for ent in entries:
            if not ent.name.isdigit():
                continue
            try:
                if ent.stat().st_uid != uid:
                    continue
                with open(f"/proc/{ent.name}/comm", "r", encoding="utf-8") as f:
                    if f.read().strip() == target:
                        pids.append(int(ent.name))
            except OSError:
                continue
    return pids


def reload_daemons(eww_css_ch: bool, eww_win_ch: bool, niri_changed: bool, swaync_changed: bool, kitty_changed: bool) -> None:
    if niri_changed:
        sock_path = os.environ.get("NIRI_SOCKET")
        if not sock_path:
            socks = sorted(glob.glob(f"/run/user/{os.getuid()}/niri*.sock"))
            sock_path = socks[0] if socks else None
        if sock_path:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(0.3)
                    s.connect(sock_path)
                    s.sendall(b'{"Action":{"LoadConfigFile":{}}}\n')
                    s.shutdown(socket.SHUT_WR)
                    s.recv(4096)
            except Exception:
                pass

    eww_alive = bool(_pids_by_comm("eww"))
    if not eww_alive or eww_win_ch:
        start_sh = CFG / "eww" / "start.sh"
        if start_sh.exists():
            subprocess.Popen(
                [str(start_sh)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
    elif eww_css_ch:
        eww_scss = CFG / "eww" / "eww.scss"
        if eww_scss.exists():
            try:
                os.utime(eww_scss, None)
            except OSError:
                pass
        # Мгновенно синхронизируем ascii_mode, дату и спарклайны при смене макета без перезапуска
        _am = "off"
        _af = HOME / ".cache" / "eww" / "ascii-mode"
        if _af.is_file():
            try:
                _am = _af.read_text(encoding="utf-8").strip() or "off"
            except OSError:
                pass
        subprocess.Popen(
            [
                "bash", "-c",
                f'eww update "ascii_mode={_am}" "date_text=$("$HOME/.config/eww/scripts/bar-tick.sh")" "sys_stats=$("$HOME/.config/eww/scripts/sys-stats.sh")" >/dev/null 2>&1 || true; python3 "$HOME/.config/eww/scripts/bar-fit.py" >/dev/null 2>&1 || true',
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )

    switch_flag = HOME / ".cache" / "eww" / "switching.lock"
    if switch_flag.exists():
        try:
            switch_flag.unlink()
        except OSError:
            pass

    if swaync_changed:
        subprocess.Popen(
            ["swaync-client", "--reload-css"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )

    if kitty_changed:
        for pid in _pids_by_comm("kitty"):
            try:
                os.kill(pid, signal.SIGUSR1)
            except OSError:
                pass


def sync_ascii_lock_theme(st: dict, th: dict) -> None:
    """Обновляет lock.conf (палитра темы) для нативного ascii-lock и экрана входа greetd."""
    try:
        lock_dir = str(Path.home() / ".config" / "ascii-lock")
        if lock_dir not in sys.path:
            sys.path.insert(0, lock_dir)
        import converter as _ac
        _ac.write_runtime_conf()
        sys_dir = Path("/var/cache/ascii-lock")
        if sys_dir.is_dir() and os.access(sys_dir, os.W_OK):
            _ac.sync_greeter_cache()
    except Exception:
        pass


def apply_all(
    st: dict | None = None,
    switch_wallpaper: bool = False,
    themes: dict | None = None,
    layouts: dict | None = None,
) -> bool:
    if st is None:
        st = load_state()
    if themes is None:
        themes = load_all_themes()
    if layouts is None:
        layouts = load_all_layouts()

    th = themes.get(st.get("theme", "monochrome")) or next(iter(themes.values()), None)
    lay = layouts.get(st.get("layout", "floating-islands")) or next(iter(layouts.values()), None)
    if not th or not lay:
        return False

    eww_css_ch, eww_win_ch = apply_eww(st, th, lay)
    niri_ch = bool(apply_niri(st, th, lay))
    swaync_ch = bool(apply_swaync(st, th, lay))
    apply_rofi(st, th, lay)
    kitty_ch = bool(apply_kitty(st, th))
    apply_hyprlock(st, th)
    sync_ascii_lock_theme(st, th)
    if switch_wallpaper:
        apply_optional_theme_wallpaper(st, th)
    reload_daemons(eww_css_ch, eww_win_ch, niri_ch, swaync_ch, kitty_ch)
    return True


def main() -> int:
    args = sys.argv[1:]
    st = load_state()
    switched = False

    if "--import-layout" in args:
        idx = args.index("--import-layout")
        if idx + 1 >= len(args):
            print("Укажите путь к .json или .zip файлу макета", file=sys.stderr)
            return 1
        lay, msg = import_layout_file(Path(os.path.expanduser(args[idx + 1])))
        if not lay:
            print(msg, file=sys.stderr)
            return 1
        st["layout"] = lay["id"]
        if st.get("apply_layout_defaults", True) and isinstance(lay.get("defaults"), dict):
            for k in ("gaps", "radius", "blur_passes", "active_border"):
                if k in lay["defaults"]:
                    st[k] = lay["defaults"][k]
        save_state(st)
        print(msg)
    elif "--export-layout" in args:
        idx = args.index("--export-layout")
        if idx + 2 >= len(args):
            print("Использование: --export-layout <id> <output.zip|output.json>", file=sys.stderr)
            return 1
        ok, msg = export_layout_bundle(args[idx + 1], Path(os.path.expanduser(args[idx + 2])))
        print(msg, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1
    elif "--from-wallpaper" in args:
        th = generate_wallpaper_theme()
        if not th:
            print("Не удалось прочитать текущие обои", file=sys.stderr)
            return 1
        st["theme"] = "wallpaper"
        st["custom_accent"] = ""
        save_state(st)
    elif "--theme" in args:
        idx = args.index("--theme")
        if idx + 1 < len(args):
            st["theme"] = args[idx + 1]
            st["custom_accent"] = ""
            save_state(st)
            switched = True
    elif "--layout" in args:
        idx = args.index("--layout")
        if idx + 1 < len(args):
            lid = args[idx + 1]
            layouts = load_all_layouts()
            if lid in layouts:
                st["layout"] = lid
                if st.get("apply_layout_defaults", True) and isinstance(layouts[lid].get("defaults"), dict):
                    for k in ("gaps", "radius", "blur_passes", "active_border"):
                        if k in layouts[lid]["defaults"]:
                            st[k] = layouts[lid]["defaults"][k]
                save_state(st)
    elif "--reset" in args:
        st = dict(DEFAULT_STATE)
        save_state(st)

    apply_all(st, switch_wallpaper=switched)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
