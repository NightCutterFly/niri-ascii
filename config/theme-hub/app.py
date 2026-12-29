#!/usr/bin/env python3
"""
Theme Hub — графическое приложение настройки оформления системы (GTK4 + Libadwaita).
Управляет цветовыми темами, кардинальными макетами интерфейса, пользовательскими
пресетами и конфигами-оверрайдами, палитрой из обоев, шрифтами, стеклом и окнами.
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

# Держим сам Центр настроек (GTK4) строго на встройке, чтобы он никогда не мешал выгрузке dGPU в 0 Вт
os.environ.setdefault("DRI_PRIME", "0")
os.environ.setdefault("GSK_RENDERER", "gl")
if Path("/usr/share/glvnd/egl_vendor.d/50_mesa.json").is_file():
    os.environ["__EGL_VENDOR_LIBRARY_FILENAMES"] = "/usr/share/glvnd/egl_vendor.d/50_mesa.json"
for _icd in ("/usr/share/vulkan/icd.d/radeon_icd.json", "/usr/share/vulkan/icd.d/intel_icd.json"):
    if Path(_icd).is_file():
        os.environ["VK_DRIVER_FILES"] = _icd
        os.environ["VK_ICD_FILENAMES"] = _icd
        break

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

HUB_DIR = Path(__file__).resolve().parent
ASCII_LOCK_DIR = Path.home() / ".config" / "ascii-lock"
for _p in (str(HUB_DIR), str(ASCII_LOCK_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import apply as engine  # noqa: E402
import devices_page  # noqa: E402
import extra_pages  # noqa: E402
import gamepad_page  # noqa: E402
import gpu_page  # noqa: E402
import i18n  # noqa: E402
import launcher_page  # noqa: E402
import system_pages as sys_pages  # noqa: E402
import vpn_page  # noqa: E402

ascii_cfg = None


def _ensure_ascii_cfg():
    """Ленивый импорт converter.py, чтобы не тормозить холодный старт окна."""
    global ascii_cfg
    if ascii_cfg is None:
        try:
            import converter as _conv  # noqa: E402
            ascii_cfg = _conv
        except Exception:
            ascii_cfg = False
    return ascii_cfg if ascii_cfg is not False else None


def _mix_hex(hex_a: str, hex_b: str, t: float) -> str:
    ra, ga, ba = engine.hex_to_rgb(hex_a)
    rb, gb, bb = engine.hex_to_rgb(hex_b)
    r = max(0, min(255, round(ra + (rb - ra) * t)))
    g = max(0, min(255, round(ga + (gb - ga) * t)))
    b = max(0, min(255, round(ba + (bb - ba) * t)))
    return f"#{r:02x}{g:02x}{b:02x}"


def _window_title_for_style(bar_style: str) -> str:
    return {
        "crt": "[ THEME_HUB // ЭЛТ-ТЕРМИНАЛ ]",
        "cyber-glass": "╡ THEME HUB ▪ КИБЕР-СТЕКЛО ╞",
        "sharp": "THEME HUB // SHARP HUD",
        "island": "Theme Hub · Zen",
        "dock": "Theme Hub · Dock",
    }.get(bar_style, "Оформление системы · Theme Hub")


def build_hub_dynamic_css(st: dict, th: dict, lay: dict) -> str:
    """Генерирует GTK4/Libadwaita CSS окна Theme Hub под активную тему и макет."""
    bar_style = engine.resolve_bar_style(lay)
    sharp = engine.is_sharp_layout(lay)
    bg = th.get("bg", "#101012")
    bg_alt = th.get("bg_alt", "#1b1c20")
    fg = th.get("fg", "#e6e6e6")
    accent = st.get("custom_accent") or th.get("accent", "#88c0d0")
    accent_fg = engine.contrast_fg_for(accent)
    warn = th.get("warn", "#ff7b7b")
    ui_font = st.get("ui_font", "Noto Sans")
    mono_font = st.get("mono_font", "JetBrainsMono Nerd Font")
    rad = 0 if sharp else int(st.get("radius", 10))

    bg_deep = _mix_hex(bg, "#000000", 0.25)
    card_bg = _mix_hex(bg, bg_alt, 0.72)
    hdr_bg = _mix_hex(bg, bg_alt, 0.42)
    pop_bg = _mix_hex(bg, bg_alt, 0.85)
    line_col = engine.rgba_css(fg, 0.12)
    line_hi = engine.rgba_css(fg, 0.22)
    acc_soft = engine.rgba_css(accent, 0.14)
    acc_med = engine.rgba_css(accent, 0.34)
    acc_glow = engine.rgba_css(accent, 0.50)
    fg_dim = engine.rgba_css(fg, 0.64)

    base = f"""
@define-color window_bg_color {bg};
@define-color window_fg_color {fg};
@define-color view_bg_color {bg_deep};
@define-color view_fg_color {fg};
@define-color headerbar_bg_color {hdr_bg};
@define-color headerbar_fg_color {fg};
@define-color headerbar_border_color {line_col};
@define-color card_bg_color {card_bg};
@define-color card_fg_color {fg};
@define-color popover_bg_color {pop_bg};
@define-color popover_fg_color {fg};
@define-color dialog_bg_color {pop_bg};
@define-color dialog_fg_color {fg};
@define-color accent_color {accent};
@define-color accent_bg_color {accent};
@define-color accent_fg_color {accent_fg};
@define-color destructive_color {warn};
@define-color destructive_bg_color {warn};

window.hub-window {{
  background-color: @window_bg_color;
  color: @window_fg_color;
  font-family: "{ui_font}", "Noto Sans CJK JP", "Noto Color Emoji", sans-serif;
}}
.theme-card,
.layout-card {{
  padding: 12px 14px;
  border-radius: {max(8, rad + 2)}px;
  border: 1px solid {line_col};
  background-color: {engine.rgba_css(bg_alt, 0.58)};
  transition: all 140ms ease;
}}
.theme-card:hover,
.layout-card:hover {{
  background-color: {engine.rgba_css(bg_alt, 0.90)};
  border-color: {line_hi};
}}
.theme-card.active,
.layout-card.active {{
  border: 2px solid {accent};
  background-color: {acc_soft};
}}
.theme-title {{
  font-weight: 700;
  font-size: 14px;
  color: {fg};
}}
.theme-sub {{
  font-size: 12px;
  color: {fg_dim};
}}
.layout-badge {{
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.5px;
  padding: 3px 8px;
  border-radius: 999px;
  background-color: {engine.rgba_css(fg, 0.10)};
  border: 1px solid {line_col};
  color: {fg};
}}
.layout-card.active .layout-badge {{
  background-color: {accent};
  color: {accent_fg};
  border-color: transparent;
}}
.swatch {{
  min-width: 16px;
  min-height: 16px;
  border-radius: 999px;
  border: 1px solid {engine.rgba_css(fg, 0.30)};
}}
.ascii-thumb {{
  border-radius: {0 if sharp else 8}px;
  border: 1px solid {line_col};
  background-color: #07080b;
}}
.sidebar-section {{
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 1.0px;
  color: {fg_dim};
  padding: 10px 12px 4px 12px;
}}
window.hub-window list.navigation-sidebar {{
  background-color: {bg_deep};
  padding: 6px;
}}
window.hub-window list.navigation-sidebar > row {{
  border-radius: {0 if sharp else max(6, rad - 2)}px;
  margin: 2px 0;
  padding: 2px 6px;
}}
window.hub-window list.navigation-sidebar > row:selected {{
  background-color: {acc_soft};
  color: {accent};
  border-left: 3px solid {accent};
}}
.keycap-badge {{
  font-family: "{mono_font}", "JetBrainsMono Nerd Font", monospace;
  font-size: 11px;
  font-weight: 700;
  padding: 3px 8px;
  border-radius: {0 if sharp else 6}px;
  background-color: {engine.rgba_css(fg, 0.08)};
  border: 1px solid {line_hi};
  color: {accent};
}}
.big-clock-lbl {{
  font-family: "{mono_font}", "JetBrainsMono Nerd Font", monospace;
  font-size: 34px;
  font-weight: 700;
  letter-spacing: 1.5px;
  color: {accent};
}}
"""

    if bar_style == "crt":
        # Уникальный дизайн 1: ЭЛТ-терминал (BIOS / Фосфорный ретро-консоль)
        return base + f"""
window.hub-window,
window.hub-window * {{
  font-family: "{mono_font}", "JetBrainsMono Nerd Font", monospace;
}}
window.hub-window {{
  background-color: {bg_deep};
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.22) 2px,
    rgba(0, 0, 0, 0.22) 3px
  );
}}
window.hub-window headerbar {{
  background-color: {bg_deep};
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.25) 2px,
    rgba(0, 0, 0, 0.25) 3px
  );
  border-bottom: 2px solid {accent};
  box-shadow: 0 2px 14px {acc_med};
}}
window.hub-window viewswitcher button {{
  border-radius: 0px;
  border: 1px solid transparent;
  padding: 4px 10px;
}}
window.hub-window viewswitcher button:hover {{
  border-color: {acc_med};
  background-color: {acc_soft};
}}
window.hub-window viewswitcher button:checked {{
  border: 1px solid {accent};
  background-color: {acc_soft};
  color: {accent};
  text-shadow: 0 0 6px {acc_glow};
  box-shadow: inset 0 -2px 0 {accent};
}}
window.hub-window preferencesgroup > box > box > label.heading {{
  color: {accent};
  letter-spacing: 0.9px;
  text-shadow: 0 0 6px {acc_med};
}}
window.hub-window list.boxed-list,
window.hub-window list.boxed-list > row {{
  border-radius: 0px;
}}
window.hub-window list.boxed-list {{
  background-color: {engine.rgba_css(bg_alt, 0.65)};
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.16) 2px,
    rgba(0, 0, 0, 0.16) 3px
  );
  border: 1px solid {line_hi};
  border-left: 3px solid {accent};
  box-shadow: none;
}}
window.hub-window .theme-card,
window.hub-window .layout-card {{
  border-radius: 0px;
  background-color: {engine.rgba_css(bg_alt, 0.58)};
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.18) 2px,
    rgba(0, 0, 0, 0.18) 3px
  );
  border: 1px solid {line_col};
}}
window.hub-window .theme-card:hover,
window.hub-window .layout-card:hover {{
  border-color: {accent};
}}
window.hub-window .theme-card.active,
window.hub-window .layout-card.active {{
  border: 1px solid {accent};
  border-left: 5px solid {accent};
  background-color: {acc_soft};
  box-shadow: 0 0 12px {acc_med};
}}
window.hub-window .layout-badge,
window.hub-window .swatch,
window.hub-window .ascii-thumb,
window.hub-window button,
window.hub-window entry,
window.hub-window dropdown > button,
window.hub-window popover > contents {{
  border-radius: 0px;
}}
window.hub-window button:not(.flat):not(.suggested-action):not(.destructive-action) {{
  border: 1px solid {line_hi};
  background-color: {engine.rgba_css(bg_deep, 0.85)};
}}
window.hub-window button:not(.flat):not(.suggested-action):not(.destructive-action):hover {{
  border-color: {accent};
  color: {accent};
  background-color: {acc_soft};
}}
window.hub-window button.suggested-action {{
  border: 1px solid {accent};
  box-shadow: 0 0 10px {acc_med};
}}
/* Ретро-ползунки в Theme Hub (сегментированная ASCII-шкала + квадратный курсор) */
window.hub-window scale trough {{
  min-height: 12px;
  border-radius: 0px;
  border: 1px solid {line_hi};
  background-color: rgba(0, 0, 0, 0.65);
  background-image: repeating-linear-gradient(
    90deg,
    rgba(255, 255, 255, 0.12) 0px,
    rgba(255, 255, 255, 0.12) 5px,
    transparent 5px,
    transparent 8px
  );
}}
window.hub-window scale:hover trough {{
  border-color: {accent};
}}
window.hub-window scale highlight {{
  border-radius: 0px;
  background-color: transparent;
  background-image: repeating-linear-gradient(
    90deg,
    {accent} 0px,
    {accent} 5px,
    transparent 5px,
    transparent 8px
  );
}}
window.hub-window scale slider {{
  min-width: 8px;
  min-height: 18px;
  margin: -4px 0;
  border-radius: 0px;
  background-color: {fg};
  border: 1px solid {accent};
  box-shadow: 0 0 8px {acc_glow};
}}
window.hub-window scale:hover slider {{
  background-color: {accent};
  border-color: {fg};
}}
/* Квадратные терминальные переключатели */
window.hub-window switch {{
  border-radius: 0px;
  border: 1px solid {line_hi};
  background-color: rgba(0, 0, 0, 0.55);
}}
window.hub-window switch:checked {{
  border-color: {accent};
  background-color: {accent};
  box-shadow: 0 0 8px {acc_med};
}}
window.hub-window switch slider {{
  border-radius: 0px;
  min-width: 18px;
  min-height: 18px;
}}
window.hub-window label.numeric {{
  color: {accent};
  font-weight: 700;
  text-shadow: 0 0 5px {acc_med};
}}
"""

    if bar_style == "cyber-glass":
        # Уникальный дизайн 2: Кибер-стекло (Полупрозрачный HUD + сканлайны + неон снизу)
        return base + f"""
window.hub-window {{
  background-color: {bg};
}}
window.hub-window headerbar {{
  background-color: {engine.rgba_css(bg_alt, 0.72)};
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.14) 2px,
    rgba(0, 0, 0, 0.14) 3px
  );
  border-bottom: 2px solid {accent};
}}
window.hub-window viewswitcher button {{
  border-radius: 6px;
  font-family: "{mono_font}", "JetBrainsMono Nerd Font", monospace;
}}
window.hub-window viewswitcher button:checked {{
  background-color: {acc_soft};
  color: {accent};
  box-shadow: inset 0 -2px 0 {accent};
}}
window.hub-window preferencesgroup > box > box > label.heading,
window.hub-window .layout-badge,
window.hub-window label.numeric {{
  font-family: "{mono_font}", "JetBrainsMono Nerd Font", monospace;
  color: {accent};
}}
window.hub-window list.boxed-list {{
  border-radius: 8px;
  background-color: {engine.rgba_css(bg_alt, 0.62)};
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.10) 2px,
    rgba(0, 0, 0, 0.10) 3px
  );
  border: 1px solid {line_col};
  border-top: 2px solid {acc_med};
}}
window.hub-window .theme-card,
window.hub-window .layout-card {{
  border-radius: 8px;
  background-image: repeating-linear-gradient(
    180deg,
    rgba(0, 0, 0, 0.00) 0px,
    rgba(0, 0, 0, 0.00) 2px,
    rgba(0, 0, 0, 0.11) 2px,
    rgba(0, 0, 0, 0.11) 3px
  );
  border: 1px solid {line_col};
  border-bottom: 2px solid {line_hi};
}}
window.hub-window .theme-card:hover,
window.hub-window .layout-card:hover {{
  border-bottom-color: {accent};
}}
window.hub-window .theme-card.active,
window.hub-window .layout-card.active {{
  border: 1px solid {acc_med};
  border-bottom: 3px solid {accent};
  box-shadow: 0 6px 18px {engine.rgba_css(accent, 0.16)};
}}
window.hub-window scale trough {{
  min-height: 10px;
  border-radius: 2px;
  border: 1px solid {line_col};
  background-color: rgba(0, 0, 0, 0.45);
  background-image: repeating-linear-gradient(
    90deg,
    rgba(255, 255, 255, 0.09) 0px,
    rgba(255, 255, 255, 0.09) 5px,
    transparent 5px,
    transparent 7px
  );
}}
window.hub-window scale highlight {{
  border-radius: 1px;
  background-color: transparent;
  background-image: repeating-linear-gradient(
    90deg,
    {accent} 0px,
    {accent} 5px,
    transparent 5px,
    transparent 7px
  );
}}
window.hub-window scale slider {{
  min-width: 6px;
  min-height: 18px;
  margin: -4px 0;
  border-radius: 2px;
  background-color: {fg};
  box-shadow: 0 0 8px {acc_glow};
}}
window.hub-window switch {{
  border-radius: 4px;
}}
window.hub-window switch slider {{
  border-radius: 3px;
}}
"""

    if bar_style == "sharp":
        # Уникальный дизайн 3: Острый киберпанк (Необрутализм, 0px, жёсткая графика)
        return base + f"""
window.hub-window headerbar {{
  background-color: {bg_deep};
  border-bottom: 2px solid {accent};
}}
window.hub-window viewswitcher button,
window.hub-window list.boxed-list,
window.hub-window list.boxed-list > row,
window.hub-window .theme-card,
window.hub-window .layout-card,
window.hub-window .layout-badge,
window.hub-window .swatch,
window.hub-window .ascii-thumb,
window.hub-window button,
window.hub-window entry,
window.hub-window switch,
window.hub-window switch slider,
window.hub-window scale trough,
window.hub-window scale highlight,
window.hub-window scale slider {{
  border-radius: 0px;
}}
window.hub-window viewswitcher button:checked {{
  background-color: {accent};
  color: {accent_fg};
}}
window.hub-window list.boxed-list {{
  border: 1px solid {line_hi};
  border-left: 3px solid {accent};
  box-shadow: none;
}}
window.hub-window .theme-card.active,
window.hub-window .layout-card.active {{
  border: 2px solid {accent};
  border-left: 5px solid {accent};
}}
window.hub-window scale trough {{
  min-height: 6px;
  background-color: {engine.rgba_css(fg, 0.14)};
}}
window.hub-window scale slider {{
  min-width: 10px;
  min-height: 16px;
  margin: -5px 0;
  background-color: {fg};
  border: 2px solid {accent};
}}
"""

    if bar_style == "island":
        # Уникальный дизайн 4: Дзен-остров (Мягкие капсулы 999px, воздух, без жёстких рамок)
        return base + f"""
window.hub-window {{
  background-color: {bg_deep};
}}
window.hub-window headerbar {{
  background-color: transparent;
  border-bottom: none;
  box-shadow: none;
}}
window.hub-window viewswitcher {{
  background-color: {engine.rgba_css(bg_alt, 0.72)};
  border-radius: 999px;
  padding: 3px;
  border: 1px solid {line_col};
}}
window.hub-window viewswitcher button {{
  border-radius: 999px;
  padding: 4px 12px;
}}
window.hub-window viewswitcher button:checked {{
  background-color: {accent};
  color: {accent_fg};
}}
window.hub-window list.boxed-list {{
  border-radius: 20px;
  background-color: {engine.rgba_css(bg_alt, 0.65)};
  border: none;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.28);
}}
window.hub-window .theme-card,
window.hub-window .layout-card {{
  border-radius: 20px;
  border: 1px solid transparent;
  background-color: {engine.rgba_css(bg_alt, 0.68)};
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.22);
}}
window.hub-window .theme-card.active,
window.hub-window .layout-card.active {{
  border: 2px solid {accent};
  box-shadow: 0 0 18px {engine.rgba_css(accent, 0.22)};
}}
window.hub-window button:not(.flat) {{
  border-radius: 999px;
  padding-left: 14px;
  padding-right: 14px;
}}
window.hub-window scale trough {{
  min-height: 4px;
  border-radius: 999px;
}}
window.hub-window scale slider {{
  border-radius: 999px;
  box-shadow: 0 2px 8px {acc_med};
}}
"""

    if bar_style == "dock":
        # Уникальный дизайн 5: Нижний док (Слоистая студийная панель, глянцевый кант сверху)
        return base + f"""
window.hub-window headerbar {{
  background-color: {bg_alt};
  border-bottom: 1px solid {line_hi};
  box-shadow: inset 0 1px 0 {engine.rgba_css(fg, 0.10)}, 0 4px 14px rgba(0, 0, 0, 0.25);
}}
window.hub-window viewswitcher button {{
  border-radius: 10px;
}}
window.hub-window viewswitcher button:checked {{
  background-color: {engine.rgba_css(fg, 0.11)};
  border: 1px solid {acc_med};
  box-shadow: inset 0 1px 0 {engine.rgba_css(fg, 0.14)};
}}
window.hub-window list.boxed-list {{
  border-radius: 12px;
  border: 1px solid {line_col};
  box-shadow: inset 0 1px 0 {engine.rgba_css(fg, 0.08)}, 0 6px 18px rgba(0, 0, 0, 0.26);
}}
window.hub-window .theme-card,
window.hub-window .layout-card {{
  border-radius: 12px;
  box-shadow: inset 0 1px 0 {engine.rgba_css(fg, 0.08)};
}}
window.hub-window .theme-card.active,
window.hub-window .layout-card.active {{
  border: 2px solid {accent};
  box-shadow: inset 0 1px 0 {acc_med}, 0 4px 14px rgba(0, 0, 0, 0.30);
}}
"""

    # Дизайн 6 по умолчанию: Парящие островки (Floating)
    return base + f"""
window.hub-window headerbar {{
  background-color: {bg};
  border-bottom: 1px solid {line_col};
}}
window.hub-window list.boxed-list {{
  border-radius: {max(10, rad + 2)}px;
  border: 1px solid {line_col};
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.24);
}}
window.hub-window .theme-card,
window.hub-window .layout-card {{
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.22);
}}
window.hub-window .theme-card.active,
window.hub-window .layout-card.active {{
  box-shadow: 0 6px 18px {engine.rgba_css(accent, 0.18)};
}}
"""


def get_installed_fonts() -> tuple[list[str], list[str]]:
    try:
        out = subprocess.check_output(["fc-list", ":", "family"], text=True, timeout=3)
        all_fams = sorted({line.split(",")[0].strip() for line in out.splitlines() if line.strip()})
    except Exception:
        all_fams = []

    preferred_ui = [
        "Noto Sans",
        "Adwaita Sans",
        "Open Sans",
        "Ubuntu",
        "DejaVu Sans",
        "JetBrainsMono Nerd Font",
    ]
    preferred_mono = [
        "JetBrainsMono Nerd Font",
        "JetBrainsMono Nerd Font Mono",
        "Hack",
        "Adwaita Mono",
        "DejaVu Sans Mono",
    ]

    ui_list = [f for f in preferred_ui if f in all_fams]
    for f in all_fams:
        if f not in ui_list and not any(x in f for x in ("Emoji", "Math", "Naskh", "Kufi", "Symbols", "Music")):
            ui_list.append(f)

    mono_list = [f for f in preferred_mono if f in all_fams]
    for f in all_fams:
        if f not in mono_list and ("Mono" in f or "Code" in f or "Hack" in f or "Term" in f):
            mono_list.append(f)

    return ui_list or preferred_ui, mono_list or preferred_mono


def rgba_from_hex(hex_col: str) -> Gdk.RGBA:
    c = Gdk.RGBA()
    if not c.parse(hex_col):
        c.parse("#e6e6e6")
    return c


def hex_from_rgba(c: Gdk.RGBA) -> str:
    return f"#{round(c.red*255):02x}{round(c.green*255):02x}{round(c.blue*255):02x}"


_SWATCH_PROVIDER: Gtk.CssProvider | None = None
_SWATCH_COLORS: dict[str, str] = {}


def make_swatch(hex_col: str) -> Gtk.Box:
    global _SWATCH_PROVIDER
    clean = "".join(c for c in hex_col.lower() if c in "0123456789abcdef") or "e6e6e6"
    cls = f"sw-{clean}"
    if cls not in _SWATCH_COLORS:
        _SWATCH_COLORS[cls] = hex_col
        if _SWATCH_PROVIDER is None:
            _SWATCH_PROVIDER = Gtk.CssProvider()
            disp = Gdk.Display.get_default()
            if disp is not None:
                Gtk.StyleContext.add_provider_for_display(
                    disp, _SWATCH_PROVIDER, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2
                )
        css = "\n".join(f".swatch.{k} {{ background-color: {v}; }}" for k, v in _SWATCH_COLORS.items())
        _SWATCH_PROVIDER.load_from_string(css)
    dot = Gtk.Box()
    dot.add_css_class("swatch")
    dot.add_css_class(cls)
    return dot


class CreateThemeWindow(Adw.Window):
    """Окно создания собственной темы на базе текущих цветов."""

    def __init__(self, parent: "ThemeHubWindow", base_theme: dict, cur_state: dict):
        super().__init__(transient_for=parent, modal=True)
        self.parent_win = parent
        self.cur_state = cur_state
        self.set_title("Новая тема")
        self.set_default_size(440, 480)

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
        info_group = Adw.PreferencesGroup(title="Описание")
        page.add(info_group)

        self.name_row = Adw.EntryRow(title="Название темы")
        self.name_row.set_text("Custom Theme")
        info_group.add(self.name_row)

        self.sub_row = Adw.EntryRow(title="Краткое описание")
        self.sub_row.set_text("Пользовательская палитра")
        info_group.add(self.sub_row)

        col_group = Adw.PreferencesGroup(title="Палитра цветов")
        page.add(col_group)

        self.color_btns: dict[str, Gtk.ColorDialogButton] = {}
        fields = [
            ("bg", "Основной фон", base_theme.get("bg", "#101012")),
            ("bg_alt", "Вторичный фон", base_theme.get("bg_alt", "#202124")),
            ("fg", "Основной текст и иконки", base_theme.get("fg", "#e6e6e6")),
            ("accent", "Цвет акцента", cur_state.get("custom_accent") or base_theme.get("accent", "#88c0d0")),
            ("warn", "Предупреждения / опасные кнопки", base_theme.get("warn", "#ff7b7b")),
        ]
        for key, label, default_hex in fields:
            row = Adw.ActionRow(title=label)
            dlg = Gtk.ColorDialog(with_alpha=False)
            btn = Gtk.ColorDialogButton(dialog=dlg, valign=Gtk.Align.CENTER)
            btn.set_rgba(rgba_from_hex(default_hex))
            self.color_btns[key] = btn
            row.add_suffix(btn)
            col_group.add(row)

        opt_group = Adw.PreferencesGroup(title="Дополнительно")
        page.add(opt_group)
        self.save_geom_switch = Adw.SwitchRow(
            title="Привязать текущую геометрию окон",
            subtitle="Сохранить в тему текущие отступы, скругление, размытие и рамку",
        )
        self.save_geom_switch.set_active(False)
        opt_group.add(self.save_geom_switch)

        toolbar.set_content(page)
        self.set_content(toolbar)

    def _on_save(self, _btn):
        defaults = None
        if self.save_geom_switch.get_active():
            defaults = {
                "gaps": self.cur_state["gaps"],
                "radius": self.cur_state["radius"],
                "blur_passes": self.cur_state["blur_passes"],
                "active_border": self.cur_state["active_border"],
            }
        th = engine.create_custom_theme(
            name=self.name_row.get_text(),
            subtitle=self.sub_row.get_text(),
            bg=hex_from_rgba(self.color_btns["bg"].get_rgba()),
            bg_alt=hex_from_rgba(self.color_btns["bg_alt"].get_rgba()),
            fg=hex_from_rgba(self.color_btns["fg"].get_rgba()),
            accent=hex_from_rgba(self.color_btns["accent"].get_rgba()),
            warn=hex_from_rgba(self.color_btns["warn"].get_rgba()),
            defaults=defaults,
        )
        self.parent_win.activate_theme(th["id"], reload_catalog=True)
        self.parent_win.show_toast(f"Тема «{th['name']}» создана")
        self.close()


class CreateLayoutWindow(Adw.Window):
    """Окно создания собственного макета рабочего стола."""

    BAR_EDGES = [("top", "Сверху экрана"), ("bottom", "Снизу экрана")]
    BAR_STYLES = [
        ("floating", "Парящие таблетки (отдельные модули)"),
        ("dock", "Сплошной док (единая плавающая панель)"),
        ("sharp", "Острый минимализм (полоса во всю ширину)"),
        ("island", "Капсулы Dynamic Island (три острова)"),
        ("crt", "ЭЛТ-терминал (ASCII-рамки, сканлайны, телеметрия)"),
        ("cyber-glass", "Кибер-стекло (парящие модули + сканлайны и телеметрия)"),
    ]
    ROFI_STYLES = [
        ("showcase", "Витрина 6×3 с баннером"),
        ("startmenu", "Меню «Пуск» снизу (5×3)"),
        ("raycast", "Raycast — быстрый список (1 колонка)"),
        ("spotlight", "Spotlight — округлый поиск (2 колонки)"),
        ("crt", "ЭЛТ-терминал (0px рамка + моноширинный список)"),
        ("cyber-hud", "Кибер-HUD (полупрозрачное стекло, 2 колонки)"),
    ]

    def __init__(self, parent: "ThemeHubWindow", base_layout: dict, cur_state: dict):
        super().__init__(transient_for=parent, modal=True)
        self.parent_win = parent
        self.cur_state = cur_state
        self.set_title("Новый макет")
        self.set_default_size(480, 600)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        cancel_btn = Gtk.Button(label="Отмена")
        cancel_btn.connect("clicked", lambda *_: self.close())
        header.pack_start(cancel_btn)

        save_btn = Gtk.Button(label="Создать")
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", self._on_save)
        header.pack_end(save_btn)

        page = Adw.PreferencesPage()

        info_group = Adw.PreferencesGroup(title="Описание")
        page.add(info_group)

        self.name_row = Adw.EntryRow(title="Название макета")
        self.name_row.set_text("Custom Layout")
        info_group.add(self.name_row)

        self.sub_row = Adw.EntryRow(title="Краткое описание")
        self.sub_row.set_text("Пользовательская компоновка панели и лаунчера")
        info_group.add(self.sub_row)

        self.badge_row = Adw.EntryRow(title="Метка (необязательно)")
        self.badge_row.set_text("")
        info_group.add(self.badge_row)

        bar_group = Adw.PreferencesGroup(title="Панель Eww")
        page.add(bar_group)

        self.edge_row = Adw.ComboRow(title="Расположение панели")
        self.edge_row.set_model(Gtk.StringList.new([lbl for _, lbl in self.BAR_EDGES]))
        cur_edge = str(base_layout.get("bar_edge", "top"))
        self.edge_row.set_selected(next((i for i, (k, _) in enumerate(self.BAR_EDGES) if k == cur_edge), 0))
        bar_group.add(self.edge_row)

        self.style_row = Adw.ComboRow(title="Стиль панели")
        self.style_row.set_model(Gtk.StringList.new([lbl for _, lbl in self.BAR_STYLES]))
        cur_style = engine.resolve_bar_style(base_layout)
        self.style_row.set_selected(next((i for i, (k, _) in enumerate(self.BAR_STYLES) if k == cur_style), 0))
        bar_group.add(self.style_row)

        self.height_row = Adw.SpinRow.new_with_range(28, 64, 2)
        self.height_row.set_title("Высота панели (px)")
        self.height_row.set_value(int(base_layout.get("bar_height", 42)))
        bar_group.add(self.height_row)

        launcher_group = Adw.PreferencesGroup(title="Лаунчер и углы")
        page.add(launcher_group)

        self.rofi_row = Adw.ComboRow(title="Стиль лаунчера Rofi")
        self.rofi_row.set_model(Gtk.StringList.new([lbl for _, lbl in self.ROFI_STYLES]))
        cur_rofi = str(base_layout.get("rofi_style", "showcase"))
        self.rofi_row.set_selected(next((i for i, (k, _) in enumerate(self.ROFI_STYLES) if k == cur_rofi), 0))
        launcher_group.add(self.rofi_row)

        self.sharp_switch = Adw.SwitchRow(
            title="Острые углы 0px (кибер-стиль)",
            subtitle="Убирает скругление окон, попапов и уведомлений, добавляет акцентные рамки",
        )
        self.sharp_switch.set_active(engine.is_sharp_layout(base_layout))
        launcher_group.add(self.sharp_switch)

        opt_group = Adw.PreferencesGroup(title="Дополнительно")
        page.add(opt_group)
        self.save_geom_switch = Adw.SwitchRow(
            title="Привязать текущую геометрию окон",
            subtitle="Сохранить в макет текущие отступы, скругление, размытие и рамку",
        )
        self.save_geom_switch.set_active(True)
        opt_group.add(self.save_geom_switch)

        toolbar.set_content(page)
        self.set_content(toolbar)

    def _on_save(self, _btn):
        edge = self.BAR_EDGES[self.edge_row.get_selected()][0]
        style = self.BAR_STYLES[self.style_row.get_selected()][0]
        rofi = self.ROFI_STYLES[self.rofi_row.get_selected()][0]
        sharp = self.sharp_switch.get_active() or (style == "sharp")
        height = int(round(self.height_row.get_value()))

        defaults = None
        if self.save_geom_switch.get_active():
            defaults = {
                "gaps": self.cur_state["gaps"],
                "radius": 0 if sharp else self.cur_state["radius"],
                "blur_passes": self.cur_state["blur_passes"],
                "active_border": self.cur_state["active_border"],
            }

        lay = engine.create_custom_layout(
            name=self.name_row.get_text(),
            subtitle=self.sub_row.get_text(),
            badge=self.badge_row.get_text(),
            bar_edge=edge,
            bar_height=height,
            bar_style=style,
            rofi_style=rofi,
            sharp_corners=sharp,
            defaults=defaults,
        )
        self.parent_win.activate_layout(lay["id"], reload_catalog=True)
        self.parent_win.show_toast(f"Макет «{lay['name']}» создан")
        self.close()


class ThemeHubWindow(Adw.ApplicationWindow):
    NAV_GROUPS = [
        ("ОФОРМЛЕНИЕ", [
            ("themes", "Темы", "applications-graphics-symbolic"),
            ("wallpapers", "Обои", "preferences-desktop-wallpaper-symbolic"),
            ("layouts", "Макеты", "view-grid-symbolic"),
            ("launcher", "Лаунчер", "system-search-symbolic"),
            ("fonts", "Шрифты", "preferences-desktop-font-symbolic"),
            ("appearance", "Стекло и окна", "preferences-system-windows-symbolic"),
            ("lock", "Экран входа", "system-lock-screen-symbolic"),
        ]),
        ("СИСТЕМА", [
            ("display", "Дисплей", "video-display-symbolic"),
            ("power", "Питание и сон", "battery-good-symbolic"),
            ("gpu", "Видеокарта", "video-display-symbolic"),
            ("time", "Язык и время", "preferences-system-time-symbolic"),
            ("notifications", "Уведомления", "preferences-system-notifications-symbolic"),
            ("hotkeys", "Горячие клавиши", "preferences-desktop-keyboard-shortcuts-symbolic"),
            ("input", "Ввод и устройства", "input-mouse-symbolic"),
            ("gamepad", "Геймпады", "input-gaming-symbolic"),
            ("devices", "Диспетчер устройств", "applications-system-symbolic"),
            ("defaults", "Приложения по умолчанию", "preferences-desktop-default-applications-symbolic"),
            ("capture", "Снимки и запись", "applets-screenshooter-symbolic"),
            ("apps", "Приложения и память", "system-software-install-symbolic"),
            ("vpn", "VPN / VPS (Xray)", "network-vpn-symbolic"),
            ("firewall", "Брандмауэр и сеть", "security-high-symbolic"),
            ("about", "Автозапуск и система", "computer-symbolic"),
        ]),
    ]

    def __init__(self, app: "ThemeHubApp"):
        super().__init__(application=app)
        self.app_ref = app
        self.add_css_class("hub-window")
        self.set_title("Центр настроек · Theme Hub")
        self.set_default_size(1040, 720)

        self.state = engine.load_state()
        self._state_mtime = self._read_state_mtime()
        self._themes = engine.load_all_themes()
        self._layouts = engine.load_all_layouts()
        self._updating_ui = False
        self._debounce_id = 0
        self._allow_quit = False
        self._lock_loaded = False
        self._lock_page: Adw.PreferencesPage | None = None
        self.current_page_id = "themes"
        self._pages: dict[str, Gtk.Widget] = {}
        self._nav_rows: dict[str, Gtk.ListBoxRow] = {}
        self._nav_titles: dict[str, str] = {}
        self.card_boxes: dict[str, Gtk.Box] = {}
        self.layout_cards: dict[str, Gtk.Box] = {}
        self.ascii_cards: dict[str, Gtk.Box] = {}

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)
        self.connect("close-request", self._on_close_request)

        # Корневой каркас: ToastOverlay -> NavigationSplitView (боковая панель + контент)
        self.toast_overlay = Adw.ToastOverlay()
        self.split_view = Adw.NavigationSplitView()
        self.split_view.set_min_sidebar_width(215)
        self.split_view.set_max_sidebar_width(250)
        self.toast_overlay.set_child(self.split_view)
        self.set_content(self.toast_overlay)

        # Левая боковая панель
        sb_toolbar = Adw.ToolbarView()
        sb_header = Adw.HeaderBar(show_end_title_buttons=False)
        sb_title = Adw.WindowTitle(title="Настройки", subtitle="Niri · Eww")
        sb_header.set_title_widget(sb_title)
        help_btn = Gtk.Button(icon_name="help-about-symbolic")
        help_btn.set_tooltip_text("Гид для новичков и шпаргалка (Super+F1)")
        help_btn.connect(
            "clicked",
            lambda _b: subprocess.Popen(
                ["python3", str(HUB_DIR / "welcome.py")],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            ),
        )
        sb_header.pack_start(help_btn)
        sb_toolbar.add_top_bar(sb_header)

        self.nav_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.nav_list.add_css_class("navigation-sidebar")
        self.nav_list.connect("row-selected", self._on_nav_row_selected)

        for grp_name, items in self.NAV_GROUPS:
            hdr_row = Gtk.ListBoxRow(selectable=False, activatable=False)
            hdr_lbl = Gtk.Label(label=grp_name, xalign=0.0)
            hdr_lbl.add_css_class("sidebar-section")
            hdr_row.set_child(hdr_lbl)
            self.nav_list.append(hdr_row)

            for pid, label, icon_name in items:
                row = Gtk.ListBoxRow()
                row._page_id = pid
                hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                hbox.set_margin_top(6)
                hbox.set_margin_bottom(6)
                hbox.set_margin_start(6)
                hbox.set_margin_end(6)
                ico = Gtk.Image.new_from_icon_name(icon_name)
                lbl = Gtk.Label(label=label, xalign=0.0, hexpand=True)
                hbox.append(ico)
                hbox.append(lbl)
                row.set_child(hbox)
                self.nav_list.append(row)
                self._nav_rows[pid] = row
                self._nav_titles[pid] = label

        sb_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        sb_scroll.set_child(self.nav_list)
        sb_toolbar.set_content(sb_scroll)
        self.split_view.set_sidebar(Adw.NavigationPage(child=sb_toolbar, title="Настройки"))

        # Правая область контента
        content_toolbar = Adw.ToolbarView()
        content_header = Adw.HeaderBar()
        self.content_title = Adw.WindowTitle(title="Темы")
        content_header.set_title_widget(self.content_title)
        content_toolbar.add_top_bar(content_header)

        self.page_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120)
        content_toolbar.set_content(self.page_stack)
        self.split_view.set_content(Adw.NavigationPage(child=content_toolbar, title="Темы"))

        # Быстрый стартовый список шрифтов без блокировки на fc-list (полный подгрузим в фоне)
        cur_ui = self.state.get("ui_font", "Noto Sans")
        cur_mono = self.state.get("mono_font", "JetBrainsMono Nerd Font")
        self.ui_fonts = [cur_ui]
        self.mono_fonts = [cur_mono]

        self._build_themes_page()
        self._build_layouts_page()
        self._build_fonts_page()
        self._build_appearance_page()
        self._build_lock_page_shell()

        self.nav_list.select_row(self._nav_rows["themes"])
        self._apply_window_theme()
        cur_lang = i18n.get_ui_lang()
        if cur_lang != "ru":
            i18n.translate_widget_tree(self, cur_lang)

        # Фоновая догрузка тяжёлых данных (fc-list и вкладка экрана входа) после первого кадра
        threading.Thread(target=self._load_fonts_bg, daemon=True).start()
        GLib.timeout_add(450, self._idle_preload_lock_page)

    def set_ui_language(self, lang: str):
        lang = "en" if lang == "en" else "ru"
        self.state["lang"] = lang
        i18n.sync_desktop_lang(lang)
        i18n.translate_widget_tree(self, lang)
        self.content_title.set_title(i18n.tr(self._nav_titles.get(self.current_page_id, "Настройки"), lang))
        th = self._themes.get(self.state.get("theme", "monochrome")) or next(iter(self._themes.values()), {})
        lay = self._layouts.get(self.state.get("layout", "floating-islands")) or next(iter(self._layouts.values()), {})
        self.set_title(i18n.tr(_window_title_for_style(engine.resolve_bar_style(lay)), lang))
        self.show_toast("Interface language switched to English" if lang == "en" else "Язык интерфейса переключён на русский")

    @staticmethod
    def _widen_clamps(widget: Gtk.Widget):
        """Расширяет внутренний Adw.Clamp на страницах настроек с 600px до 760px, чтобы длинные строки не сжимались."""
        if isinstance(widget, Adw.Clamp):
            widget.set_maximum_size(760)
            widget.set_tightening_threshold(560)
        ch = widget.get_first_child()
        while ch is not None:
            ThemeHubWindow._widen_clamps(ch)
            ch = ch.get_next_sibling()

    def _register_page(self, page_id: str, widget: Gtk.Widget):
        self._widen_clamps(widget)
        self._pages[page_id] = widget
        self.page_stack.add_named(widget, page_id)
        lg = i18n.get_ui_lang()
        if lg != "ru":
            i18n.translate_widget_tree(widget, lg)

    def _ensure_system_page(self, page_id: str):
        if page_id in self._pages:
            return
        builders = {
            "wallpapers": extra_pages.build_wallpapers_page,
            "launcher": launcher_page.build_launcher_page,
            "display": extra_pages.build_wdisplays_page,
            "power": sys_pages.build_power_page,
            "gpu": gpu_page.build_gpu_page,
            "time": sys_pages.build_time_page,
            "notifications": sys_pages.build_notifications_page,
            "hotkeys": sys_pages.build_hotkeys_page,
            "input": sys_pages.build_input_devices_page,
            "gamepad": gamepad_page.build_gamepad_page,
            "devices": devices_page.build_devices_page,
            "defaults": extra_pages.build_default_apps_page,
            "capture": extra_pages.build_capture_page,
            "apps": extra_pages.build_apps_page,
            "vpn": vpn_page.build_vpn_page,
            "firewall": extra_pages.build_firewall_page,
            "about": extra_pages.build_about_startup_page,
        }
        fn = builders.get(page_id)
        if fn is not None:
            self._register_page(page_id, fn(self))

    def _on_nav_row_selected(self, _lb, row):
        if row is None or not hasattr(row, "_page_id"):
            return
        pid = row._page_id
        self.current_page_id = pid
        if pid == "lock":
            self._ensure_lock_page_loaded()
            if self._lock_page is not None and i18n.get_ui_lang() != "ru":
                i18n.translate_widget_tree(self._lock_page, i18n.get_ui_lang())
        else:
            self._ensure_system_page(pid)
        if pid in self._pages:
            self.page_stack.set_visible_child_name(pid)
        self.content_title.set_title(i18n.tr(self._nav_titles.get(pid, "Настройки")))

    @staticmethod
    def _read_state_mtime() -> int:
        try:
            return engine.STATE_PATH.stat().st_mtime_ns
        except OSError:
            return 0

    def _apply_window_theme(self):
        th = self._themes.get(self.state.get("theme", "monochrome")) or next(iter(self._themes.values()), {})
        lay = self._layouts.get(self.state.get("layout", "floating-islands")) or next(iter(self._layouts.values()), {})
        bar_style = engine.resolve_bar_style(lay)
        self.set_title(_window_title_for_style(bar_style))
        css = build_hub_dynamic_css(self.state, th, lay)
        self.app_ref.set_dynamic_css(css)

    def sync_external_state(self):
        """Если state.json обновили извне (CLI / скрипт), синхронизируем UI за ~1 мс."""
        mt = self._read_state_mtime()
        if mt == self._state_mtime:
            return
        self._state_mtime = mt
        self.state = engine.load_state()
        self._themes = engine.load_all_themes()
        self._layouts = engine.load_all_layouts()
        self._updating_ui = True
        self._highlight_active_theme()
        self._highlight_active_layout()
        self.layout_defs_switch.set_active(bool(self.state.get("apply_layout_defaults", True)))
        self._sync_color_button()
        if self.state.get("ui_font") in self.ui_fonts:
            self.ui_font_row.set_selected(self.ui_fonts.index(self.state["ui_font"]))
        if self.state.get("mono_font") in self.mono_fonts:
            self.mono_font_row.set_selected(self.mono_fonts.index(self.state["mono_font"]))
        self.ui_size_scale.set_value(int(self.state.get("ui_font_size", 13)))
        self.mono_size_scale.set_value(int(self.state.get("mono_font_size", 11)))
        self._sync_appearance_controls()
        self._updating_ui = False
        self._apply_window_theme()

    def _load_fonts_bg(self):
        ui_list, mono_list = get_installed_fonts()
        GLib.idle_add(self._apply_loaded_fonts, ui_list, mono_list)

    def _apply_loaded_fonts(self, ui_list: list[str], mono_list: list[str]) -> bool:
        self._updating_ui = True
        self.ui_fonts = ui_list
        self.mono_fonts = mono_list
        self.ui_font_row.set_model(Gtk.StringList.new(self.ui_fonts))
        if self.state.get("ui_font") in self.ui_fonts:
            self.ui_font_row.set_selected(self.ui_fonts.index(self.state["ui_font"]))
        self.mono_font_row.set_model(Gtk.StringList.new(self.mono_fonts))
        if self.state.get("mono_font") in self.mono_fonts:
            self.mono_font_row.set_selected(self.mono_fonts.index(self.state["mono_font"]))
        self._updating_ui = False
        return False

    def _on_visible_page_changed(self, _win, _pspec):
        if self._lock_page is not None and self.get_visible_page() is self._lock_page:
            self._ensure_lock_page_loaded()

    def _idle_preload_lock_page(self) -> bool:
        if not self._lock_loaded:
            self._ensure_lock_page_loaded()
        return False

    def _on_close_request(self, _win):
        if self._debounce_id:
            GLib.source_remove(self._debounce_id)
            self._debounce_id = 0
            self._do_apply()
        if self._allow_quit:
            return False
        # Скрываем окно в фоне, чтобы следующий запуск был мгновенным (~15 мс)
        self.set_visible(False)
        return True

    def _on_key_pressed(self, _ctrl, keyval, _keycode, _state):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _schedule_apply(self, immediate: bool = False, switch_wallpaper: bool = False):
        if self._updating_ui:
            return
        self._apply_window_theme()
        if self._debounce_id:
            GLib.source_remove(self._debounce_id)
            self._debounce_id = 0
        if immediate:
            self._do_apply(switch_wallpaper=switch_wallpaper)
        else:
            self._debounce_id = GLib.timeout_add(160, self._do_apply)

    def _do_apply(self, switch_wallpaper: bool = False):
        self._debounce_id = 0
        engine.save_state(self.state)
        self._state_mtime = self._read_state_mtime()
        engine.apply_all(
            self.state,
            switch_wallpaper=switch_wallpaper,
            themes=self._themes,
            layouts=self._layouts,
        )
        return False

    # ---------------- СТРАНИЦА 1: ТЕМЫ ----------------
    def _build_themes_page(self):
        page = Adw.PreferencesPage(title="Темы", icon_name="applications-graphics-symbolic")
        self._register_page("themes", page)

        self.presets_group = Adw.PreferencesGroup(
            title="Цветовые пресеты",
            description="Синхронно обновляет Eww, Niri, SwayNC, Rofi, Kitty и экран блокировки",
        )
        page.add(self.presets_group)

        self.flow = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            max_children_per_line=2,
            min_children_per_line=2,
            column_spacing=10,
            row_spacing=10,
            homogeneous=True,
        )
        self.presets_group.add(self.flow)
        self._populate_theme_cards()

        # Блок пользовательских тем и своих конфигов
        custom_group = Adw.PreferencesGroup(
            title="Пользовательские темы и конфиги",
            description="Создание пресетов, импорт JSON и подключение собственных правил SCSS/KDL/CSS/Rasi",
        )
        page.add(custom_group)

        create_row = Adw.ActionRow(
            title="Создать или импортировать тему",
            subtitle="Сохранить новый пресет в каталог тем или загрузить готовый .json",
        )
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        new_btn = Gtk.Button(label="+ Создать")
        new_btn.add_css_class("suggested-action")
        new_btn.connect("clicked", self._on_open_create_dialog)
        imp_btn = Gtk.Button(label="Импорт JSON…")
        imp_btn.connect("clicked", self._on_import_json)
        btn_box.append(new_btn)
        btn_box.append(imp_btn)
        create_row.add_suffix(btn_box)
        custom_group.add(create_row)

        ov_row = Adw.ActionRow(
            title="Конфиги-оверрайды активной темы",
            subtitle="Файлы eww.scss, niri.kdl, swaync.css, rofi.rasi, kitty.conf и wallpaper.*",
        )
        ov_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        open_ov_btn = Gtk.Button(label="Открыть папку")
        open_ov_btn.connect("clicked", self._on_open_overrides)
        reload_ov_btn = Gtk.Button(label="Применить")
        reload_ov_btn.connect("clicked", lambda *_: self._schedule_apply(immediate=True, switch_wallpaper=True))
        ov_box.append(open_ov_btn)
        ov_box.append(reload_ov_btn)
        ov_row.add_suffix(ov_box)
        custom_group.add(ov_row)

        # Группа обоев и кастомного акцента
        extra_group = Adw.PreferencesGroup(title="Автоподбор и акцент")
        page.add(extra_group)

        wp_row = Adw.ActionRow(
            title="Подобрать палитру под текущие обои",
            subtitle="Извлекает основные оттенки активных обоев из Waypaper",
        )
        wp_btn = Gtk.Button(label="Сгенерировать", valign=Gtk.Align.CENTER)
        wp_btn.connect("clicked", self._on_from_wallpaper)
        wp_row.add_suffix(wp_btn)
        wp_row.set_activatable_widget(wp_btn)
        extra_group.add(wp_row)

        accent_row = Adw.ActionRow(
            title="Переопределить цвет акцента",
            subtitle="Активный рабочий стол, ползунки, рамка фокуса и выделения",
        )
        color_dialog = Gtk.ColorDialog(with_alpha=False)
        self.color_btn = Gtk.ColorDialogButton(dialog=color_dialog, valign=Gtk.Align.CENTER)
        self._sync_color_button()
        self.color_btn.connect("notify::rgba", self._on_custom_accent_changed)

        clear_accent_btn = Gtk.Button(label="Из темы", valign=Gtk.Align.CENTER)
        clear_accent_btn.connect("clicked", self._on_clear_accent)

        accent_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        accent_box.append(self.color_btn)
        accent_box.append(clear_accent_btn)
        accent_row.add_suffix(accent_box)
        extra_group.add(accent_row)

        # Сброс к стандартным параметрам
        reset_group = Adw.PreferencesGroup()
        page.add(reset_group)
        reset_row = Adw.ActionRow(
            title="Сброс настроек оформления",
            subtitle="Возвращает стандартную тему, макет, шрифты, прозрачность и отступы",
        )
        reset_btn = Gtk.Button(label="Сбросить", valign=Gtk.Align.CENTER)
        reset_btn.add_css_class("destructive-action")
        reset_btn.connect("clicked", self._on_reset_all)
        reset_row.add_suffix(reset_btn)
        reset_group.add(reset_row)

    def _populate_theme_cards(self, reload_catalog: bool = False):
        if reload_catalog:
            self._themes = engine.load_all_themes()
        while child := self.flow.get_first_child():
            self.flow.remove(child)
        self.card_boxes.clear()

        themes = self._themes
        cur_id = self.state.get("theme", "monochrome")

        for tid, th in themes.items():
            card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            card.add_css_class("theme-card")
            if tid == cur_id:
                card.add_css_class("active")

            pick_btn = Gtk.Button(hexpand=True)
            pick_btn.add_css_class("flat")

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

            title = Gtk.Label(label=th.get("name", tid), xalign=0, hexpand=True)
            title.add_css_class("theme-title")
            top.append(title)

            swatches = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, valign=Gtk.Align.CENTER)
            for key in ("bg", "bg_alt", "accent", "fg"):
                if key in th:
                    swatches.append(make_swatch(th[key]))
            top.append(swatches)

            sub = Gtk.Label(label=th.get("subtitle", ""), xalign=0, wrap=True)
            sub.add_css_class("theme-sub")

            vbox.append(top)
            vbox.append(sub)
            pick_btn.set_child(vbox)
            pick_btn.connect("clicked", lambda _b, t=tid: self.activate_theme(t))
            card.append(pick_btn)

            if th.get("custom") or tid.startswith("user-") or tid == "wallpaper":
                del_btn = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
                del_btn.add_css_class("flat")
                del_btn.set_tooltip_text("Удалить тему")
                del_btn.connect("clicked", self._on_delete_theme, tid)
                card.append(del_btn)

            self.card_boxes[tid] = card
            self.flow.append(card)

    def _highlight_active_theme(self):
        cur_id = self.state.get("theme", "monochrome")
        for tid, card in self.card_boxes.items():
            if tid == cur_id:
                card.add_css_class("active")
            else:
                card.remove_css_class("active")

    def activate_theme(self, tid: str, reload_catalog: bool = False):
        if reload_catalog or tid not in self._themes:
            self._themes = engine.load_all_themes()
        th = self._themes.get(tid)
        if not th:
            return
        self.state["theme"] = tid
        self.state["custom_accent"] = ""

        # Если тема содержит собственные параметры геометрии — применяем их (прозрачность сохраняется)
        defs = th.get("defaults")
        if isinstance(defs, dict):
            self._updating_ui = True
            for k in ("gaps", "radius", "blur_passes", "active_border"):
                if k in defs:
                    self.state[k] = defs[k]
            self._sync_appearance_controls()
            self._updating_ui = False

        if reload_catalog or tid not in self.card_boxes:
            self._populate_theme_cards()
        else:
            self._highlight_active_theme()
        self._sync_color_button()
        self._schedule_apply(immediate=True, switch_wallpaper=True)

    def show_toast(self, message: str):
        if getattr(i18n, "SUPPRESS_SIGNALS", False):
            return
        self.toast_overlay.add_toast(Adw.Toast(title=i18n.tr(message)))

    # ---------------- СТРАНИЦА 2: МАКЕТЫ ----------------
    def _build_layouts_page(self):
        page = Adw.PreferencesPage(title="Макеты", icon_name="view-grid-symbolic")
        self._register_page("layouts", page)

        lay_group = Adw.PreferencesGroup(
            title="Компоновка рабочего стола",
            description="Кардинально меняет расположение и форму панели Eww, стиль лаунчера Rofi и геометрию окон, сочетаясь с любой цветовой темой",
        )
        page.add(lay_group)

        self.layout_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        lay_group.add(self.layout_box)
        self._populate_layout_cards()

        bar_group = Adw.PreferencesGroup(
            title="Виджеты и поведение панели Eww",
            description="Отдельное управление кнопкой поиска и раскрытием виджетов при наведении (помогает экономить место при большом масштабе)",
        )
        page.add(bar_group)

        bar_toggles = [
            (
                "bar_show_launcher",
                "Кнопка поиска (лупа) в панели",
                "Показывать иконку быстрого запуска лаунчера рядом с рабочими столами",
                True,
            ),
            (
                "bar_hover_workspaces",
                "Всплывающие рабочие столы",
                "Показывать только номер экрана и раскрывать все рабочие столы при наведении",
                False,
            ),
            (
                "bar_hover_brightness",
                "Всплывающий ползунок яркости",
                "Сворачивать до иконки и раскрывать ползунок при наведении",
                False,
            ),
            (
                "bar_hover_volume",
                "Всплывающий ползунок звука",
                "Сворачивать до иконки и раскрывать ползунок при наведении",
                False,
            ),
        ]
        for key, title, subtitle, default_val in bar_toggles:
            sw = Adw.SwitchRow(title=title, subtitle=subtitle)
            sw.set_active(bool(self.state.get(key, default_val)))

            def _on_bar_toggle(row, _pspec, k=key):
                if self._updating_ui:
                    return
                self.state[k] = bool(row.get_active())
                engine.save_state(self.state)
                engine.sync_bar_prefs_live(self.state)
                self.show_toast("Настройки панели обновлены")

            sw.connect("notify::active", _on_bar_toggle)
            bar_group.add(sw)

        custom_lay_group = Adw.PreferencesGroup(
            title="Пользовательские и сторонние макеты",
            description="Конструктор макетов, загрузка сторонних пакетов (.zip / .json), экспорт и ручные конфиги",
        )
        page.add(custom_lay_group)

        create_lay_row = Adw.ActionRow(
            title="Создать, загрузить или экспортировать макет",
            subtitle="Поддерживаются одиночные .json и полные пакеты .zip с eww.scss, windows.yuck, rofi.rasi",
        )
        lay_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        new_lay_btn = Gtk.Button(label="+ Создать")
        new_lay_btn.add_css_class("suggested-action")
        new_lay_btn.connect("clicked", self._on_open_create_layout_dialog)
        imp_lay_btn = Gtk.Button(label="Импорт…")
        imp_lay_btn.connect("clicked", self._on_import_layout)
        exp_lay_btn = Gtk.Button(label="Экспорт…")
        exp_lay_btn.connect("clicked", self._on_export_layout)
        lay_btns.append(new_lay_btn)
        lay_btns.append(imp_lay_btn)
        lay_btns.append(exp_lay_btn)
        create_lay_row.add_suffix(lay_btns)
        custom_lay_group.add(create_lay_row)

        ov_lay_row = Adw.ActionRow(
            title="Файлы-оверрайды активного макета",
            subtitle="Собственные eww.scss, windows.yuck, rofi.rasi, rofi-full.rasi, swaync.css и niri.kdl",
        )
        ov_lay_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        open_lay_ov_btn = Gtk.Button(label="Открыть папку")
        open_lay_ov_btn.connect("clicked", self._on_open_layout_overrides)
        apply_lay_ov_btn = Gtk.Button(label="Применить")
        apply_lay_ov_btn.connect("clicked", self._on_reapply_layout_overrides)
        ov_lay_btns.append(open_lay_ov_btn)
        ov_lay_btns.append(apply_lay_ov_btn)
        ov_lay_row.add_suffix(ov_lay_btns)
        custom_lay_group.add(ov_lay_row)

        opts_group = Adw.PreferencesGroup(title="Параметры переключения макета")
        page.add(opts_group)

        self.layout_defs_switch = Adw.SwitchRow(
            title="Подстраивать геометрию под макет",
            subtitle="Автоматически выставлять рекомендованные отступы, углы и размытие (прозрачность сохраняется)",
        )
        self.layout_defs_switch.set_active(bool(self.state.get("apply_layout_defaults", True)))
        self.layout_defs_switch.connect("notify::active", self._on_layout_defs_toggled)
        opts_group.add(self.layout_defs_switch)

        dir_row = Adw.ActionRow(
            title="Каталог всех макетов",
            subtitle="JSON-описания макетов в ~/.config/theme-hub/layouts",
        )
        open_lay_btn = Gtk.Button(label="Открыть папку", valign=Gtk.Align.CENTER)
        open_lay_btn.connect("clicked", self._on_open_layouts_dir)
        dir_row.add_suffix(open_lay_btn)
        opts_group.add(dir_row)

    def _populate_layout_cards(self, reload_catalog: bool = False):
        if reload_catalog:
            self._layouts = engine.load_all_layouts()
        while child := self.layout_box.get_first_child():
            self.layout_box.remove(child)
        self.layout_cards.clear()

        layouts = self._layouts
        cur_lay = self.state.get("layout", "floating-islands")

        for lid, lay in layouts.items():
            card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            card.add_css_class("layout-card")
            if lid == cur_lay:
                card.add_css_class("active")

            pick_btn = Gtk.Button(hexpand=True)
            pick_btn.add_css_class("flat")

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

            title = Gtk.Label(label=lay.get("name", lid), xalign=0, hexpand=True)
            title.add_css_class("theme-title")
            top.append(title)

            badge_text = lay.get("badge", "")
            if badge_text:
                badge = Gtk.Label(label=badge_text, valign=Gtk.Align.CENTER)
                badge.add_css_class("layout-badge")
                top.append(badge)

            sub = Gtk.Label(label=lay.get("subtitle", ""), xalign=0, wrap=True)
            sub.add_css_class("theme-sub")

            vbox.append(top)
            vbox.append(sub)
            pick_btn.set_child(vbox)
            pick_btn.connect("clicked", lambda _b, l_id=lid: self.activate_layout(l_id))
            card.append(pick_btn)

            if lay.get("custom") or lid.startswith("user-"):
                del_btn = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
                del_btn.add_css_class("flat")
                del_btn.set_tooltip_text("Удалить макет")
                del_btn.connect("clicked", self._on_delete_layout, lid)
                card.append(del_btn)

            self.layout_cards[lid] = card
            self.layout_box.append(card)

    def _highlight_active_layout(self):
        cur_lay = self.state.get("layout", "floating-islands")
        for lid, card in self.layout_cards.items():
            if lid == cur_lay:
                card.add_css_class("active")
            else:
                card.remove_css_class("active")

    def activate_layout(self, lid: str, reload_catalog: bool = False):
        if reload_catalog or lid not in self._layouts:
            self._layouts = engine.load_all_layouts()
        lay = self._layouts.get(lid)
        if not lay:
            return
        self.state["layout"] = lid

        if self.state.get("apply_layout_defaults", True):
            defs = lay.get("defaults")
            if isinstance(defs, dict):
                self._updating_ui = True
                for k in ("gaps", "radius", "blur_passes", "active_border"):
                    if k in defs:
                        self.state[k] = defs[k]
                self._sync_appearance_controls()
                self._updating_ui = False

        if reload_catalog or lid not in self.layout_cards:
            self._populate_layout_cards()
        else:
            self._highlight_active_layout()
        self._schedule_apply(immediate=True)

    def _on_open_create_layout_dialog(self, _btn):
        base = self._layouts.get(self.state.get("layout", "floating-islands"), {})
        dlg = CreateLayoutWindow(self, base, self.state)
        dlg.present()

    def _on_import_layout(self, _btn):
        fd = Gtk.FileDialog(title="Импорт макета (.zip или .json)")
        flt = Gtk.FileFilter()
        flt.set_name("Пакеты и JSON макетов (*.zip, *.json)")
        flt.add_pattern("*.zip")
        flt.add_pattern("*.json")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        fd.set_filters(filters)
        fd.open(self, None, self._on_import_layout_done)

    def _on_import_layout_done(self, fd: Gtk.FileDialog, res):
        try:
            gfile = fd.open_finish(res)
        except Exception:
            return
        if not gfile:
            return
        path = gfile.get_path()
        if not path:
            return
        lay, msg = engine.import_layout_file(Path(path))
        if lay:
            self.activate_layout(lay["id"], reload_catalog=True)
        self.show_toast(msg)

    def _on_export_layout(self, _btn):
        lid = self.state.get("layout", "floating-islands")
        fd = Gtk.FileDialog(title="Экспорт активного макета")
        fd.set_initial_name(f"{lid}.zip")
        flt = Gtk.FileFilter()
        flt.set_name("Пакет макета (*.zip, *.json)")
        flt.add_pattern("*.zip")
        flt.add_pattern("*.json")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        fd.set_filters(filters)
        fd.save(self, None, self._on_export_layout_done)

    def _on_export_layout_done(self, fd: Gtk.FileDialog, res):
        try:
            gfile = fd.save_finish(res)
        except Exception:
            return
        if not gfile:
            return
        path = gfile.get_path()
        if not path:
            return
        lid = self.state.get("layout", "floating-islands")
        _ok, msg = engine.export_layout_bundle(lid, Path(path))
        self.show_toast(msg)

    def _on_open_layout_overrides(self, _btn):
        lid = self.state.get("layout", "floating-islands")
        ov_dir = engine.ensure_layout_override_scaffold(lid)
        sys_pages.open_directory(ov_dir)

    def _on_reapply_layout_overrides(self, _btn):
        self._schedule_apply(immediate=True)
        self.show_toast("Конфиги макета применены")

    def _on_delete_layout(self, _btn, lid: str):
        if engine.delete_custom_layout(lid):
            if self.state.get("layout") == lid:
                self.state["layout"] = "floating-islands"
            self._populate_layout_cards(reload_catalog=True)
            self._schedule_apply(immediate=True)
            self.show_toast("Макет удалён")

    def _on_layout_defs_toggled(self, row, _pspec):
        if self._updating_ui:
            return
        self.state["apply_layout_defaults"] = row.get_active()
        engine.save_state(self.state)

    def _on_open_layouts_dir(self, _btn):
        engine.LAYOUTS_DIR.mkdir(parents=True, exist_ok=True)
        sys_pages.open_directory(engine.LAYOUTS_DIR)

    def _on_delete_theme(self, _btn, tid: str):
        if engine.delete_custom_theme(tid):
            if self.state.get("theme") == tid:
                self.state["theme"] = "monochrome"
            self._populate_theme_cards(reload_catalog=True)
            self._sync_color_button()
            self._schedule_apply(immediate=True)

    def _on_open_create_dialog(self, _btn):
        base = self._themes.get(self.state.get("theme", "monochrome"), {})
        dlg = CreateThemeWindow(self, base, self.state)
        dlg.present()

    def _on_import_json(self, _btn):
        fd = Gtk.FileDialog(title="Импорт JSON-файла темы")
        flt = Gtk.FileFilter()
        flt.set_name("JSON темы (*.json)")
        flt.add_pattern("*.json")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        fd.set_filters(filters)
        fd.open(self, None, self._on_import_done)

    def _on_import_done(self, fd: Gtk.FileDialog, res):
        try:
            gfile = fd.open_finish(res)
        except Exception:
            return
        if not gfile:
            return
        path = gfile.get_path()
        if not path:
            return
        th, msg = engine.import_theme_json(Path(path))
        if th:
            self.activate_theme(th["id"], reload_catalog=True)
        self.show_toast(msg)

    def _on_open_overrides(self, _btn):
        tid = self.state.get("theme", "monochrome")
        ov_dir = engine.ensure_override_scaffold(tid)
        sys_pages.open_directory(ov_dir)

    def _sync_color_button(self):
        th = self._themes.get(self.state.get("theme", "monochrome"), {})
        hex_c = self.state.get("custom_accent") or th.get("accent", "#e6e6e6")
        self._updating_ui = True
        self.color_btn.set_rgba(rgba_from_hex(hex_c))
        self._updating_ui = False

    def _on_from_wallpaper(self, _btn):
        th = engine.generate_wallpaper_theme()
        if th:
            self.activate_theme("wallpaper", reload_catalog=True)

    def _on_custom_accent_changed(self, btn, _pspec):
        if self._updating_ui:
            return
        self.state["custom_accent"] = hex_from_rgba(btn.get_rgba())
        self._schedule_apply(immediate=False)

    def _on_clear_accent(self, _btn):
        self.state["custom_accent"] = ""
        self._sync_color_button()
        self._schedule_apply(immediate=True)

    # ---------------- СТРАНИЦА 3: ШРИФТЫ ----------------
    def _build_fonts_page(self):
        page = Adw.PreferencesPage(title="Шрифты", icon_name="preferences-desktop-font-symbolic")
        self._register_page("fonts", page)

        ui_group = Adw.PreferencesGroup(
            title="Интерфейс (Eww, SwayNC, Rofi, Hyprlock)",
            description="Кириллица, CJK и цветные эмодзи остаются в автоматическом fallback",
        )
        page.add(ui_group)

        self.ui_font_row = Adw.ComboRow(title="Шрифт интерфейса")
        ui_model = Gtk.StringList.new(self.ui_fonts)
        self.ui_font_row.set_model(ui_model)
        if self.state["ui_font"] in self.ui_fonts:
            self.ui_font_row.set_selected(self.ui_fonts.index(self.state["ui_font"]))
        self.ui_font_row.connect("notify::selected", self._on_ui_font_changed)
        ui_group.add(self.ui_font_row)

        self.ui_size_scale = self._add_slider_row(
            ui_group,
            "Размер шрифта панели",
            "Базовый размер текста в Eww и Rofi (px)",
            11, 16, 1, int(self.state["ui_font_size"]),
            lambda v: self._set_state_val("ui_font_size", int(round(v))),
        )

        mono_group = Adw.PreferencesGroup(title="Терминал (Kitty)")
        page.add(mono_group)

        self.mono_font_row = Adw.ComboRow(title="Моноширинный шрифт")
        mono_model = Gtk.StringList.new(self.mono_fonts)
        self.mono_font_row.set_model(mono_model)
        if self.state["mono_font"] in self.mono_fonts:
            self.mono_font_row.set_selected(self.mono_fonts.index(self.state["mono_font"]))
        self.mono_font_row.connect("notify::selected", self._on_mono_font_changed)
        mono_group.add(self.mono_font_row)

        self.mono_size_scale = self._add_slider_row(
            mono_group,
            "Размер шрифта терминала",
            "Применяется на лету к открытым окнам Kitty (pt)",
            9, 18, 1, int(self.state["mono_font_size"]),
            lambda v: self._set_state_val("mono_font_size", int(round(v))),
        )

    def _on_ui_font_changed(self, row, _pspec):
        if self._updating_ui:
            return
        idx = row.get_selected()
        if 0 <= idx < len(self.ui_fonts):
            self.state["ui_font"] = self.ui_fonts[idx]
            self._schedule_apply(immediate=True)

    def _on_mono_font_changed(self, row, _pspec):
        if self._updating_ui:
            return
        idx = row.get_selected()
        if 0 <= idx < len(self.mono_fonts):
            self.state["mono_font"] = self.mono_fonts[idx]
            self._schedule_apply(immediate=True)

    # ---------------- СТРАНИЦА 4: СТЕКЛО И ОКНА ----------------
    def _build_appearance_page(self):
        page = Adw.PreferencesPage(title="Стекло и окна", icon_name="preferences-system-windows-symbolic")
        self._register_page("appearance", page)

        glass_group = Adw.PreferencesGroup(title="Прозрачность и размытие")
        page.add(glass_group)

        self.bar_op_scale = self._add_slider_row(
            glass_group,
            "Непрозрачность панели",
            "Плотность стекла панели Eww (%)",
            25, 100, 1, round(float(self.state["bar_opacity"]) * 100),
            lambda v: self._set_state_val("bar_opacity", round(v / 100.0, 2)),
        )

        self.pop_op_scale = self._add_slider_row(
            glass_group,
            "Непрозрачность меню и уведомлений",
            "Попапы Eww, SwayNC и Rofi (%)",
            25, 100, 1, round(float(self.state["popup_opacity"]) * 100),
            lambda v: self._set_state_val("popup_opacity", round(v / 100.0, 2)),
        )

        self.term_op_scale = self._add_slider_row(
            glass_group,
            "Непрозрачность терминала Kitty",
            "Плотность фона терминала (%)",
            15, 100, 1, round(float(self.state["term_opacity"]) * 100),
            lambda v: self._set_state_val("term_opacity", round(v / 100.0, 2)),
        )

        self.blur_scale = self._add_slider_row(
            glass_group,
            "Сила размытия (Blur в Niri)",
            "Количество проходов размытия (0 — выключить blur)",
            0, 5, 1, int(self.state["blur_passes"]),
            lambda v: self._set_state_val("blur_passes", int(round(v))),
        )

        wm_group = Adw.PreferencesGroup(title="Геометрия окон Niri")
        page.add(wm_group)

        self.gaps_scale = self._add_slider_row(
            wm_group,
            "Отступы между окнами (Gaps)",
            "Расстояние между окнами и краями экрана (px)",
            0, 32, 2, int(self.state["gaps"]),
            lambda v: self._set_state_val("gaps", int(round(v))),
        )

        self.radius_scale = self._add_slider_row(
            wm_group,
            "Скругление углов",
            "Углы окон Niri, элементов панели и уведомлений (px)",
            0, 22, 1, int(self.state["radius"]),
            lambda v: self._set_state_val("radius", int(round(v))),
        )

        self.border_switch = Adw.SwitchRow(
            title="Цветная рамка активного окна",
            subtitle="Подсвечивает текущее окно тонкой рамкой цвета акцента темы",
        )
        self.border_switch.set_active(bool(self.state.get("active_border", False)))
        self.border_switch.connect("notify::active", self._on_border_toggled)
        wm_group.add(self.border_switch)

        self.border_bg_switch = Adw.SwitchRow(
            title="Подсветка фона активного окна",
            subtitle="Заливать полупрозрачные окна (Kitty и др.) цветом рамки",
        )
        self.border_bg_switch.set_active(bool(self.state.get("border_bg_tint", False)))
        self.border_bg_switch.connect("notify::active", self._on_border_bg_toggled)
        wm_group.add(self.border_bg_switch)

        anim_group = Adw.PreferencesGroup(
            title="Анимации и физика движения",
            description="Пружины столов и колонок Niri, GLSL-шейдеры открытия и закрытия окон",
        )
        page.add(anim_group)

        self._anim_ids = [k for k, _ in engine.ANIM_PRESETS]
        anim_labels = [lbl for _, lbl in engine.ANIM_PRESETS]
        self.anim_preset_row = Adw.ComboRow(title="Стиль анимаций")
        self.anim_preset_row.set_model(Gtk.StringList.new(anim_labels))
        cur_anim = str(self.state.get("anim_preset", "smooth-spring"))
        if cur_anim in self._anim_ids:
            self.anim_preset_row.set_selected(self._anim_ids.index(cur_anim))
        self.anim_preset_row.connect("notify::selected", self._on_anim_preset_changed)
        anim_group.add(self.anim_preset_row)

        self.anim_speed_scale = self._add_slider_row(
            anim_group,
            "Скорость анимаций",
            "100% — стандарт, больше — быстрее, меньше — плавнее (%)",
            50, 180, 10, round(float(self.state.get("anim_speed", 1.0)) * 100),
            lambda v: self._set_state_val("anim_speed", round(v / 100.0, 2)),
        )

    def _on_anim_preset_changed(self, row, _pspec):
        if self._updating_ui:
            return
        idx = row.get_selected()
        if 0 <= idx < len(self._anim_ids):
            self.state["anim_preset"] = self._anim_ids[idx]
            self._schedule_apply(immediate=True)

    def _sync_appearance_controls(self):
        self.bar_op_scale.set_value(round(float(self.state["bar_opacity"]) * 100))
        self.pop_op_scale.set_value(round(float(self.state["popup_opacity"]) * 100))
        self.term_op_scale.set_value(round(float(self.state["term_opacity"]) * 100))
        self.blur_scale.set_value(int(self.state["blur_passes"]))
        self.gaps_scale.set_value(int(self.state["gaps"]))
        self.radius_scale.set_value(int(self.state["radius"]))
        self.border_switch.set_active(bool(self.state.get("active_border", False)))
        self.border_bg_switch.set_active(bool(self.state.get("border_bg_tint", False)))
        cur_anim = str(self.state.get("anim_preset", "smooth-spring"))
        if cur_anim in self._anim_ids:
            self.anim_preset_row.set_selected(self._anim_ids.index(cur_anim))
        self.anim_speed_scale.set_value(round(float(self.state.get("anim_speed", 1.0)) * 100))

    def _add_slider_row(self, group, title, subtitle, mn, mx, step, val, on_change) -> Gtk.Scale:
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, mn, mx, step)
        scale.set_size_request(190, -1)
        scale.set_draw_value(False)
        scale.set_value(val)

        val_lbl = Gtk.Label(label=str(int(val)), width_chars=4, xalign=1.0)
        val_lbl.add_css_class("numeric")

        def _changed(sc):
            v = sc.get_value()
            val_lbl.set_label(str(int(round(v))))
            if not self._updating_ui:
                on_change(v)

        scale.connect("value-changed", _changed)
        box.append(scale)
        box.append(val_lbl)
        row.add_suffix(box)
        group.add(row)
        return scale

    def _set_state_val(self, key: str, val):
        self.state[key] = val
        self._schedule_apply(immediate=False)

    def _on_border_toggled(self, row, _pspec):
        if self._updating_ui:
            return
        self.state["active_border"] = row.get_active()
        self._schedule_apply(immediate=True)

    def _on_border_bg_toggled(self, row, _pspec):
        if self._updating_ui:
            return
        self.state["border_bg_tint"] = row.get_active()
        self._schedule_apply(immediate=True)

    def _on_reset_all(self, _btn):
        self._updating_ui = True
        self.state = dict(engine.DEFAULT_STATE)
        self._highlight_active_theme()
        self._highlight_active_layout()
        self.layout_defs_switch.set_active(bool(self.state.get("apply_layout_defaults", True)))
        self._sync_color_button()
        if self.state["ui_font"] in self.ui_fonts:
            self.ui_font_row.set_selected(self.ui_fonts.index(self.state["ui_font"]))
        if self.state["mono_font"] in self.mono_fonts:
            self.mono_font_row.set_selected(self.mono_fonts.index(self.state["mono_font"]))
        self.ui_size_scale.set_value(self.state["ui_font_size"])
        self.mono_size_scale.set_value(self.state["mono_font_size"])
        self._sync_appearance_controls()
        self._updating_ui = False
        self._schedule_apply(immediate=True)

    # ---------------- СТРАНИЦА 5: ЭКРАН ВХОДА (ASCII) ----------------
    ASCII_COLOR_MODES = [
        ("original", "Оригинальные цвета видео"),
        ("blend", "Смешанные с активной темой"),
        ("theme", "Полностью в палитре темы"),
    ]

    def _build_lock_page_shell(self):
        if not (ASCII_LOCK_DIR / "converter.py").is_file():
            return
        self._lock_page = Adw.PreferencesPage(title="Экран входа", icon_name="system-lock-screen-symbolic")
        self._register_page("lock", self._lock_page)

    def _ensure_lock_page_loaded(self):
        if self._lock_loaded or self._lock_page is None:
            return
        self._lock_loaded = True
        cfg_mod = _ensure_ascii_cfg()
        if cfg_mod is None:
            return
        self._ascii_state = cfg_mod.load_config()
        page = self._lock_page

        mode_group = Adw.PreferencesGroup(
            title="Режим и эффекты ASCII-экрана",
            description="Анимация блокировки (Super+Alt+L) и входа в Niri",
        )
        page.add(mode_group)

        self.ascii_random_switch = Adw.SwitchRow(
            title="Случайная анимация (Рандом)",
            subtitle="Меняет ролик при каждом входе без повторов",
        )
        self.ascii_random_switch.set_active(bool(self._ascii_state.get("random", True)))
        self.ascii_random_switch.connect("notify::active", self._on_ascii_random_toggled)
        mode_group.add(self.ascii_random_switch)

        self.ascii_color_row = Adw.ComboRow(title="Цветовая схема символов")
        self.ascii_color_row.set_model(Gtk.StringList.new([lbl for _, lbl in self.ASCII_COLOR_MODES]))
        cur_cm = str(self._ascii_state.get("color_mode", "original"))
        cm_idx = next((i for i, (k, _) in enumerate(self.ASCII_COLOR_MODES) if k == cur_cm), 0)
        self.ascii_color_row.set_selected(cm_idx)
        self.ascii_color_row.connect("notify::selected", self._on_ascii_color_changed)
        mode_group.add(self.ascii_color_row)

        self.ascii_scan_switch = Adw.SwitchRow(
            title="ЭЛТ-сканлайны",
            subtitle="Тонкие горизонтальные линии люминофора поверх ASCII-сетки",
        )
        self.ascii_scan_switch.set_active(bool(self._ascii_state.get("scanlines", True)))
        self.ascii_scan_switch.connect("notify::active", self._on_ascii_scanlines_toggled)
        mode_group.add(self.ascii_scan_switch)

        demo_row = Adw.ActionRow(
            title="Проверить все этапы анимации прямо сейчас",
            subtitle="Живой просмотр поверх экрана (Enter / Esc — выход)",
        )
        demo_btn = Gtk.Button(label="▶ Предпросмотр", valign=Gtk.Align.CENTER)
        demo_btn.add_css_class("suggested-action")
        demo_btn.connect("clicked", lambda *_: self._launch_ascii_demo(None))
        demo_row.add_suffix(demo_btn)
        mode_group.add(demo_row)

        # Группа «Режим ожидания (ASCII Screensaver)» — выход без пароля, плавный переход в lockscreen
        ss_group = Adw.PreferencesGroup(
            title="Режим ожидания (ASCII Screensaver)",
            description="Выход любой клавишей или кликом мыши (без пароля) · плавный переход Screensaver → Lockscreen → Screen Off · хоткей Mod+Alt+S",
        )
        page.add(ss_group)

        ss_modes = [
            ("hybrid", "Гибрид: заставка (процедурная) → видео ASCII Lock при блокировке"),
            ("proc", "Только процедурные анимации (15 эффектов в реальном времени)"),
            ("lock", "Как на экране блокировки (Mod+Alt+L), но без ввода пароля"),
        ]
        ss_anims = [
            ("fireworks", "🎆 Салют (Fireworks)"),
            ("matrix", "💚 Матрица (Matrix Rain)"),
            ("starfield", "🌌 Звёздный варп (Starfield)"),
            ("blackhole", "🕳️ Чёрная дыра (Black Hole)"),
            ("galaxy", "🪐 Спиральная галактика (Spiral Galaxy)"),
            ("aurora", "🌠 Северное сияние (Aurora Borealis)"),
            ("ascii-fire", "🔥 Огонь (ASCII Fire)"),
            ("ascii-donut", "🍩 3D-бублик (Spinning Donut)"),
            ("cube3d", "🧊 3D-куб (Rotating Cube)"),
            ("tunnel", "🌀 Гипертуннель (Cyber Tunnel)"),
            ("crt-waves", "🌊 Неоновые волны (CRT Plasma)"),
            ("metaballs", "🫧 Метасферы (Neon Metaballs)"),
            ("rain", "🌧️ Ночной дождь (Neon Rain & Ripples)"),
            ("dna", "🧬 Спираль ДНК (DNA Double Helix)"),
            ("boids", "🐦 Неоновая стая (Flocking Boids)"),
            ("random", "🎲 Случайная при каждом запуске"),
        ]

        ss_mode_row = Adw.ComboRow(title="Источник анимации ожидания")
        ss_mode_row.set_model(Gtk.StringList.new([lbl for _, lbl in ss_modes]))
        cur_ssm = str(self._ascii_state.get("screensaver_mode", "proc"))
        ss_mode_row.set_selected(next((i for i, (k, _) in enumerate(ss_modes) if k == cur_ssm), 0))
        ss_group.add(ss_mode_row)

        ss_anim_row = Adw.ComboRow(title="Процедурная анимация")
        ss_anim_row.set_model(Gtk.StringList.new([lbl for _, lbl in ss_anims]))
        cur_ssa = str(self._ascii_state.get("screensaver_anim", "fireworks"))
        ss_anim_row.set_selected(next((i for i, (k, _) in enumerate(ss_anims) if k == cur_ssa), 0))
        ss_anim_row.set_sensitive(cur_ssm in ("proc", "hybrid"))
        ss_group.add(ss_anim_row)

        ss_clock_sw = Adw.SwitchRow(
            title="Показывать часы и дату",
            subtitle="Минималистичная плашка с временем, датой и зарядом батареи поверх заставки",
        )
        ss_clock_sw.set_active(bool(self._ascii_state.get("screensaver_clock", True)))
        ss_group.add(ss_clock_sw)

        def _save_ss_cfg():
            ascii_cfg.save_config(self._ascii_state)
            ascii_cfg.write_runtime_conf(self._ascii_state)

        def _on_ss_mode_changed(row, _pspec):
            key = ss_modes[row.get_selected()][0]
            self._ascii_state["screensaver_mode"] = key
            ss_anim_row.set_sensitive(key in ("proc", "hybrid"))
            _save_ss_cfg()

        def _on_ss_anim_changed(row, _pspec):
            key = ss_anims[row.get_selected()][0]
            self._ascii_state["screensaver_anim"] = key
            _save_ss_cfg()

        def _on_ss_clock_toggled(row, _pspec):
            self._ascii_state["screensaver_clock"] = bool(row.get_active())
            _save_ss_cfg()

        ss_mode_row.connect("notify::selected", _on_ss_mode_changed)
        ss_anim_row.connect("notify::selected", _on_ss_anim_changed)
        ss_clock_sw.connect("notify::active", _on_ss_clock_toggled)

        idle_vals_ss = sys_pages._parse_hypridle_timeouts()
        ss_spin = Adw.SpinRow.new_with_range(0, 30, 1)
        ss_spin.set_title("Автозапуск через (мин)")
        ss_spin.set_subtitle("0 — выкл · ставьте меньше таймера блокировки для перехода Screensaver → Lockscreen → Screen Off")
        ss_spin.set_value(idle_vals_ss.get("screensaver", 0))
        ss_apply_t_btn = Gtk.Button(label="OK", valign=Gtk.Align.CENTER)
        ss_apply_t_btn.set_tooltip_text("Сохранить таймер и перезапустить hypridle")

        def _on_apply_ss_timeout(_b):
            cur_idle = sys_pages._parse_hypridle_timeouts()
            mins = int(round(ss_spin.get_value()))
            sys_pages._write_hypridle(cur_idle["dim"], cur_idle["lock"], cur_idle["dpms"], cur_idle["suspend"], mins)
            self.show_toast(
                f"Режим ожидания через {mins} мин (hypridle обновлён)"
                if mins > 0 else "Автозапуск режима ожидания отключён"
            )

        ss_apply_t_btn.connect("clicked", _on_apply_ss_timeout)
        ss_spin.add_suffix(ss_apply_t_btn)
        ss_group.add(ss_spin)

        ss_run_row = Adw.ActionRow(
            title="Запустить режим ожидания прямо сейчас",
            subtitle="Выход любой клавишей или кликом мыши (рассыпание в частицы)",
        )
        ss_run_btn = Gtk.Button(label="▶ Запустить заставку", valign=Gtk.Align.CENTER)
        ss_run_btn.add_css_class("suggested-action")
        ss_run_btn.connect("clicked", lambda *_: sys_pages.spawn_bg([str(ASCII_LOCK_DIR / "lock.sh"), "--screensaver"]))
        ss_run_row.add_suffix(ss_run_btn)
        ss_group.add(ss_run_row)

        lib_group = Adw.PreferencesGroup(
            title="Библиотека ASCII-анимаций",
            description="Папка ~/Видео/ASCII · клик закрепляет, ▶ — предпросмотр",
        )
        page.add(lib_group)

        self.ascii_flow = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            max_children_per_line=2,
            min_children_per_line=2,
            column_spacing=10,
            row_spacing=10,
            homogeneous=True,
        )
        lib_group.add(self.ascii_flow)
        self._populate_ascii_cards()

        manage_group = Adw.PreferencesGroup(
            title="Пополнение видео и системный экран входа",
        )
        page.add(manage_group)

        cur_vdir = str(self._ascii_state.get("video_dir", str(ascii_cfg.default_video_dir())))
        self.ascii_vdir_row = Adw.ActionRow(
            title="Папка хранения ASCII-видео",
            subtitle=cur_vdir,
        )
        self.ascii_vdir_row.set_use_markup(False)
        pick_avdir_btn = Gtk.Button(label="Выбрать папку…", valign=Gtk.Align.CENTER)
        pick_avdir_btn.connect("clicked", self._on_pick_ascii_video_dir)
        self.ascii_vdir_row.add_suffix(pick_avdir_btn)
        manage_group.add(self.ascii_vdir_row)

        add_row = Adw.ActionRow(
            title="Добавить видео или GIF в библиотеку",
            subtitle="Копирует файл в выбранную папку и собирает бесшовный цикл в кэш",
        )
        add_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        add_vid_btn = Gtk.Button(label="+ Добавить…")
        add_vid_btn.add_css_class("suggested-action")
        add_vid_btn.connect("clicked", self._on_add_ascii_video)
        open_vdir_btn = Gtk.Button(label="Открыть папку")
        open_vdir_btn.connect("clicked", self._on_open_ascii_video_dir)
        rescan_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        rescan_btn.set_tooltip_text("Пересканировать папку ~/Видео/ASCII")
        rescan_btn.connect("clicked", self._on_rescan_ascii_videos)
        add_box.append(add_vid_btn)
        add_box.append(open_vdir_btn)
        add_box.append(rescan_btn)
        add_row.add_suffix(add_box)
        manage_group.add(add_row)

        self.greetd_row = Adw.ActionRow(
            title="Экран входа при включении ПК (greetd · экспериментально)",
            subtitle="Проверка статуса greetd…",
        )
        self._greetd_restore_btn = Gtk.Button(label="Восстановить DM", valign=Gtk.Align.CENTER)
        self._greetd_restore_btn.set_visible(False)
        self._greetd_restore_btn.connect("clicked", self._on_restore_greetd_clicked)
        self.greetd_row.add_suffix(self._greetd_restore_btn)
        self._greetd_btn = Gtk.Button(label="Вход…", valign=Gtk.Align.CENTER)
        self._greetd_btn.connect("clicked", self._on_install_greetd_clicked)
        self.greetd_row.add_suffix(self._greetd_btn)
        manage_group.add(self.greetd_row)

        def _check_greetd():
            active = self._is_greetd_enabled()
            GLib.idle_add(self._apply_greetd_status, active)

        threading.Thread(target=_check_greetd, daemon=True).start()

    def _apply_greetd_status(self, greetd_active: bool) -> bool:
        self.greetd_row.set_subtitle(
            "Активен (экспериментально) · при входе анимация рассыпается поверх Niri · доступен откат «Восстановить DM»"
            if greetd_active
            else "Экспериментально · блокировка сессии работает сразу; замена Display Manager выполняется вручную с откатом (--restore)"
        )
        self._greetd_btn.set_label("Обновить вход" if greetd_active else "Включить вход…")
        self._greetd_btn.set_sensitive(True)
        self._greetd_restore_btn.set_visible(greetd_active)
        return False

    def _is_greetd_enabled(self) -> bool:
        try:
            r = subprocess.run(
                ["systemctl", "is-enabled", "greetd.service"],
                capture_output=True, text=True, timeout=2,
            )
            return r.returncode == 0 and "enabled" in r.stdout
        except Exception:
            return False

    def _populate_ascii_cards(self):
        if ascii_cfg is None:
            return
        while child := self.ascii_flow.get_first_child():
            self.ascii_flow.remove(child)
        self.ascii_cards.clear()

        catalog = ascii_cfg.list_catalog(self._ascii_state)
        is_rand = bool(self._ascii_state.get("random", True))
        sel_id = str(self._ascii_state.get("selected", ""))

        for it in catalog:
            iid = it["id"]
            card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            card.add_css_class("theme-card")
            if not is_rand and iid == sel_id:
                card.add_css_class("active")

            pick_btn = Gtk.Button(hexpand=True)
            pick_btn.add_css_class("flat")

            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            thumb_p = Path(it["thumb"])
            if thumb_p.is_file():
                pic = Gtk.Picture.new_for_filename(str(thumb_p))
                pic.set_size_request(104, 58)
                pic.set_content_fit(Gtk.ContentFit.COVER)
                pic.add_css_class("ascii-thumb")
                hbox.append(pic)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER, hexpand=True)
            title = Gtk.Label(label=it["title"], xalign=0, wrap=True)
            title.add_css_class("theme-title")
            kind_lbl = "Видео · ~/Видео/ASCII" if it["kind"] == "video" else "Процедурная сцена"
            sub = Gtk.Label(label=kind_lbl, xalign=0)
            sub.add_css_class("theme-sub")
            vbox.append(title)
            vbox.append(sub)
            hbox.append(vbox)

            pick_btn.set_child(hbox)
            pick_btn.connect("clicked", lambda _b, item_id=iid, item_title=it["title"]: self._on_pick_ascii_item(item_id, item_title))
            card.append(pick_btn)

            play_btn = Gtk.Button(icon_name="media-playback-start-symbolic", valign=Gtk.Align.CENTER)
            play_btn.add_css_class("flat")
            play_btn.set_tooltip_text("Предпросмотр этой анимации")
            play_btn.connect("clicked", lambda _b, item_id=iid: self._launch_ascii_demo(item_id))
            card.append(play_btn)

            self.ascii_cards[iid] = card
            self.ascii_flow.append(card)

    def _highlight_ascii_cards(self):
        is_rand = bool(self._ascii_state.get("random", True))
        sel_id = str(self._ascii_state.get("selected", ""))
        for iid, card in self.ascii_cards.items():
            if not is_rand and iid == sel_id:
                card.add_css_class("active")
            else:
                card.remove_css_class("active")

    def _on_pick_ascii_item(self, item_id: str, item_title: str):
        self._ascii_state["selected"] = item_id
        self._ascii_state["random"] = False
        self._updating_ui = True
        self.ascii_random_switch.set_active(False)
        self._updating_ui = False
        ascii_cfg.save_config(self._ascii_state)
        self._highlight_ascii_cards()
        self.show_toast(f"Закреплена анимация: «{item_title}»")

    def _on_ascii_random_toggled(self, row, _pspec):
        if self._updating_ui or ascii_cfg is None:
            return
        self._ascii_state["random"] = bool(row.get_active())
        ascii_cfg.save_config(self._ascii_state)
        self._highlight_ascii_cards()
        if row.get_active():
            self.show_toast("Включён случайный выбор ASCII-анимации")

    def _on_ascii_color_changed(self, row, _pspec):
        if self._updating_ui or ascii_cfg is None:
            return
        idx = row.get_selected()
        if 0 <= idx < len(self.ASCII_COLOR_MODES):
            self._ascii_state["color_mode"] = self.ASCII_COLOR_MODES[idx][0]
            ascii_cfg.save_config(self._ascii_state)

    def _on_ascii_scanlines_toggled(self, row, _pspec):
        if self._updating_ui or ascii_cfg is None:
            return
        self._ascii_state["scanlines"] = bool(row.get_active())
        ascii_cfg.save_config(self._ascii_state)

    def _spawn_ascii_demo_now(self, anim_id: str | None) -> bool:
        subprocess.run(["pkill", "-f", "ascii-lock.*--demo"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        native = ASCII_LOCK_DIR / "ascii-lock"
        if not (native.is_file() and os.access(native, os.X_OK)):
            self.show_toast("Бинарник ascii-lock не собран — запустите ~/.config/ascii-lock/build.sh")
            return False
        base = [str(native), "--demo"]
        if anim_id:
            base.extend(["--anim", anim_id])
        cmd = ["timeout", "-k", "2", "10", *base] if shutil.which("timeout") else base
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
        return False

    def _launch_ascii_demo(self, anim_id: str | None):
        if anim_id and ascii_cfg is not None:
            cat = ascii_cfg.list_catalog(self._ascii_state)
            item = next((it for it in cat if it["id"] == anim_id), None)
            if item and not item["cached"]:
                self.show_toast(f"Конвертация «{item['title']}» в ASCII…")
                def _prep():
                    try:
                        ascii_cfg.ensure_item_cached(item)
                        ascii_cfg.write_runtime_conf(self._ascii_state)
                        ascii_cfg.sync_greeter_cache(self._ascii_state)
                        GLib.idle_add(lambda: (self._populate_ascii_cards(), self._spawn_ascii_demo_now(anim_id), False)[2])
                    except Exception as exc:
                        GLib.idle_add(lambda e=str(exc): (self.show_toast(f"Ошибка конвертации: {e}"), False)[1])
                threading.Thread(target=_prep, daemon=True).start()
                return
            ascii_cfg.write_runtime_conf(self._ascii_state)
        self._spawn_ascii_demo_now(anim_id)

    def _on_pick_ascii_video_dir(self, _btn):
        dlg = Gtk.FileDialog(title="Выберите папку для ASCII-видео")
        def _done(d, res):
            try:
                f = d.select_folder_finish(res)
                if f and f.get_path():
                    new_dir = f.get_path()
                    self._ascii_state["video_dir"] = new_dir
                    ascii_cfg.save_config(self._ascii_state)
                    self.ascii_vdir_row.set_subtitle(new_dir)
                    self._populate_ascii_cards()
                    self.show_toast(f"Папка ASCII-видео: {new_dir}")
            except Exception:
                pass
        dlg.select_folder(self, None, _done)

    def _on_open_ascii_video_dir(self, _btn):
        vdir = Path(self._ascii_state.get("video_dir", str(ascii_cfg.default_video_dir()))).expanduser()
        sys_pages.open_directory(vdir)

    def _on_add_ascii_video(self, _btn):
        fd = Gtk.FileDialog(title="Выберите видео, GIF или изображение для ASCII-анимации")
        flt = Gtk.FileFilter()
        flt.set_name("Видео и GIF (*.mp4, *.webm, *.gif, *.mkv, *.mov, *.png, *.jpg)")
        for pat in ("*.mp4", "*.webm", "*.gif", "*.mkv", "*.mov", "*.png", "*.jpg", "*.jpeg", "*.webp"):
            flt.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        fd.set_filters(filters)
        fd.open(self, None, self._on_add_ascii_video_done)

    def _on_add_ascii_video_done(self, fd: Gtk.FileDialog, res):
        try:
            gfile = fd.open_finish(res)
        except Exception:
            return
        if not gfile or not gfile.get_path():
            return
        src = Path(gfile.get_path())
        self.show_toast(f"Конвертация «{src.name}» в ASCII…")

        def _worker():
            try:
                it = ascii_cfg.import_user_video(src)
                GLib.idle_add(self._on_video_converted, it, None)
            except Exception as exc:
                GLib.idle_add(self._on_video_converted, None, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_video_converted(self, item: dict | None, err: str | None) -> bool:
        if err or not item:
            self.show_toast(f"Ошибка конвертации: {err}")
            return False
        self._ascii_state = ascii_cfg.load_config()
        self._populate_ascii_cards()
        self.show_toast(f"Добавлена анимация «{item['title']}»")
        return False

    def _on_rescan_ascii_videos(self, _btn):
        self.show_toast("Обновление кэша анимаций…")

        def _worker():
            cat = ascii_cfg.list_catalog(self._ascii_state)
            for it in cat:
                if not it["cached"]:
                    try:
                        ascii_cfg.ensure_item_cached(it)
                    except Exception:
                        pass
            ascii_cfg.write_runtime_conf(self._ascii_state)
            ascii_cfg.sync_greeter_cache(self._ascii_state)
            GLib.idle_add(self._on_rescan_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_rescan_done(self) -> bool:
        self._populate_ascii_cards()
        self.show_toast("Библиотека ASCII-анимаций обновлена")
        return False

    def _launch_greetd_terminal(self, title: str, shell_cmd: str):
        argv = sys_pages.build_terminal_cmd(title, shell_cmd)
        if not argv:
            self.show_toast("Не найден поддерживаемый терминал (kitty/alacritty/foot/ghostty/wezterm/konsole)")
            return
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )

    def _on_install_greetd_clicked(self, _btn):
        script = ASCII_LOCK_DIR / "install-login.sh"
        dlg = Adw.AlertDialog(
            heading="Экспериментальная установка ASCII Greetd",
            body=(
                "Эта операция заменит текущий системный Display Manager (SDDM/GDM/LightDM/Ly) "
                "на greetd.service и запишет конфиги в /etc/greetd и /usr/local/bin.\n\n"
                "Перед изменением скрипт сохранит снимок текущего Display Manager и файлов "
                "в /var/lib/ascii-lock/restore/ для безопасного отката (--restore). "
                "Изменения вступят в силу после перезагрузки.\n\n"
                "Открыть терминал для установки с подтверждением?"
            ),
        )
        dlg.add_response("cancel", "Отмена")
        dlg.add_response("proceed", "Открыть установку…")
        dlg.set_response_appearance("proceed", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def _on_resp(_d, resp):
            if resp == "proceed":
                self._launch_greetd_terminal(
                    "Установка ASCII-экрана входа (экспериментально)",
                    f"sudo '{script}'; echo ''; read -rp 'Нажмите Enter для закрытия окна...' _",
                )

        dlg.connect("response", _on_resp)
        dlg.present(self)

    def _on_restore_greetd_clicked(self, _btn):
        script = ASCII_LOCK_DIR / "install-login.sh"
        dlg = Adw.AlertDialog(
            heading="Восстановление исходного Display Manager",
            body=(
                "Скрипт отключит greetd.service и вернёт прежний Display Manager и резервные "
                "копии файлов из /var/lib/ascii-lock/restore/.\n\n"
                "Изменения вступят в силу после перезагрузки. Продолжить?"
            ),
        )
        dlg.add_response("cancel", "Отмена")
        dlg.add_response("restore", "Восстановить DM")
        dlg.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def _on_resp(_d, resp):
            if resp == "restore":
                self._launch_greetd_terminal(
                    "Восстановление исходного Display Manager",
                    f"sudo '{script}' --restore; echo ''; read -rp 'Нажмите Enter для закрытия окна...' _",
                )

        dlg.connect("response", _on_resp)
        dlg.present(self)


class ThemeHubApp(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id="org.desktop.ThemeHub",
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        self.win: ThemeHubWindow | None = None
        self._css_provider: Gtk.CssProvider | None = None
        self._held = False

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        self._css_provider = Gtk.CssProvider()
        disp = Gdk.Display.get_default()
        if disp is not None:
            Gtk.StyleContext.add_provider_for_display(
                disp,
                self._css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1,
            )
        # Держим резидентный процесс в памяти, чтобы повторное открытие занимало ~15 мс
        if not self._held:
            self.hold()
            self._held = True

    def set_dynamic_css(self, css: str):
        if self._css_provider is not None:
            self._css_provider.load_from_string(css)

    def _ensure_window(self) -> ThemeHubWindow:
        if self.win is None:
            self.win = ThemeHubWindow(self)
        return self.win

    def do_activate(self):
        win = self._ensure_window()
        win.sync_external_state()
        win.present()

    def do_command_line(self, command_line):
        args = command_line.get_arguments()[1:]
        if "--quit" in args:
            if self.win is not None:
                self.win._allow_quit = True
                self.win.close()
            if self._held:
                self._held = False
                self.release()
            self.quit()
            return 0
        if "--daemon" in args:
            # Тихий прогрев окна в фоне без показа на экране
            self._ensure_window()
            return 0
        if "--page" in args:
            idx = args.index("--page")
            if idx + 1 < len(args):
                target_pid = args[idx + 1]
                win = self._ensure_window()
                if target_pid in win._nav_rows:
                    win.nav_list.select_row(win._nav_rows[target_pid])
        self.activate()
        return 0


if __name__ == "__main__":
    app = ThemeHubApp()
    raise SystemExit(app.run(sys.argv))
