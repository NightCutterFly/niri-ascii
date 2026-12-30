#!/usr/bin/env python3
"""
Лёгкий Wayland-лаунчер на GTK4 + Libadwaita + gtk4-layer-shell.
Возможности:
- независимые вид (сетка / список) и сортировка для каждой вкладки;
- встроенные вкладки: TOP / Все / Скрытые + создание, переименование и удаление своих вкладок;
- папки с выбором иконки внутри TOP и любых своих вкладок;
- режим правки: drag & drop (приложения и папки), +, ×, ↺, добавление файла;
- надёжный выход по Esc из режима правки, из папки и из лаунчера;
- цвета из ~/.config/rofi/theme-colors.rasi;
- общие данные с Rofi: ~/.config/rofi/top-apps.json и ~/.cache/rofi3.druncache;
- состояние UI, свои вкладки и папки: ~/.config/rofi/hud-launcher.json;
- повторный запуск закрывает уже открытое окно (toggle).
"""

import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import socket
import sys
import uuid

_RUNTIME_FALLBACK = str(Path.home() / ".cache")
SOCK_PATH = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or _RUNTIME_FALLBACK, "rofi-hud-launcher.sock")


def _try_ipc_fastpath(argv: list[str]) -> bool:
    if "--daemon" in argv or not os.path.exists(SOCK_PATH):
        return False
    cmd = b"quit\n" if "--quit" in argv else b"toggle\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            s.connect(SOCK_PATH)
            s.sendall(cmd)
            try:
                s.recv(64)
            except OSError:
                pass
        return True
    except OSError:
        return False


if __name__ == "__main__" and _try_ipc_fastpath(sys.argv[1:]):
    raise SystemExit(0)

# Preload gtk4-layer-shell before libwayland-client (loaded via GTK4 / GI)
import ctypes
try:
    ctypes.CDLL("libgtk4-layer-shell.so")
except OSError:
    pass

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell
    HAS_LAYER_SHELL = True
except Exception:
    HAS_LAYER_SHELL = False

HOME = Path.home()
SCRIPTS_DIR = Path(__file__).resolve().parent
TOP_APPS_PATH = SCRIPTS_DIR / "top-apps.py"
THEME_COLORS_PATH = HOME / ".config" / "rofi" / "theme-colors.rasi"
UI_STATE_PATH = HOME / ".config" / "rofi" / "hud-launcher.json"
PID_FILE = Path(os.environ.get("XDG_RUNTIME_DIR") or _RUNTIME_FALLBACK) / "rofi-hud-launcher.pid"

FOLDER_ICONS = [
    "folder",
    "folder-games",
    "folder-development",
    "folder-music",
    "folder-pictures",
    "folder-videos",
    "folder-documents",
    "folder-download",
    "applications-internet",
    "applications-office",
    "applications-system",
    "starred",
]

SORT_KEYS = ["manual", "freq", "az", "za"]
SORT_LABELS = ["Вручную", "По частоте", "А → Я", "Я → А"]

DEFAULT_TAB_SETTINGS = {
    "top": {"view": "list", "sort": "manual"},
    "all": {"view": "grid", "sort": "az"},
    "hidden": {"view": "list", "sort": "az"},
}


def _load_top_apps():
    spec = importlib.util.spec_from_file_location("rofi_top_apps", TOP_APPS_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


top_apps = _load_top_apps()


def _load_ui_state() -> dict:
    state = {
        "tab": "top",
        "tab_order": ["top", "all", "hidden"],
        "tabs": {k: dict(v) for k, v in DEFAULT_TAB_SETTINGS.items()},
        "custom_tabs": [],
        "top_items": None,
    }
    if UI_STATE_PATH.is_file():
        try:
            data = json.loads(UI_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data.get("custom_tabs"), list):
                cleaned_tabs = []
                for ct in data["custom_tabs"]:
                    if isinstance(ct, dict) and ct.get("id") and ct.get("name"):
                        items = ct.get("items") if isinstance(ct.get("items"), list) else []
                        cleaned_tabs.append({
                            "id": str(ct["id"]),
                            "name": str(ct["name"]),
                            "items": items,
                        })
                state["custom_tabs"] = cleaned_tabs
            if isinstance(data.get("top_items"), list):
                state["top_items"] = data["top_items"]
            if isinstance(data.get("tabs"), dict):
                for key, t in data["tabs"].items():
                    if not isinstance(t, dict):
                        continue
                    v = t.get("view") if t.get("view") in ("grid", "list") else "grid"
                    s = t.get("sort") if t.get("sort") in SORT_KEYS else "manual"
                    state["tabs"][str(key)] = {"view": v, "sort": s}
            else:
                legacy_view = data.get("view")
                legacy_sort = data.get("sort")
                if legacy_view in ("grid", "list"):
                    state["tabs"]["top"]["view"] = legacy_view
                if legacy_sort in SORT_KEYS:
                    state["tabs"]["top"]["sort"] = legacy_sort
            valid_tab_ids = {"top", "all", "hidden"} | {t["id"] for t in state["custom_tabs"]}
            if isinstance(data.get("tab_order"), list):
                ordered = []
                for tid in data["tab_order"]:
                    s = str(tid)
                    if s in valid_tab_ids and s not in ordered:
                        ordered.append(s)
                for tid in ["top", "all", "hidden"] + [t["id"] for t in state["custom_tabs"]]:
                    if tid not in ordered:
                        ordered.append(tid)
                state["tab_order"] = ordered
            else:
                state["tab_order"] = ["top", "all", "hidden"] + [t["id"] for t in state["custom_tabs"]]
            if data.get("tab") in valid_tab_ids:
                state["tab"] = data["tab"]
        except Exception:
            pass
    return state


def _save_ui_state(state: dict) -> None:
    try:
        UI_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = UI_STATE_PATH.with_name(f".{UI_STATE_PATH.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, UI_STATE_PATH)
    except OSError:
        pass


def _hex_to_css(val: str) -> str:
    val = val.strip()
    m = re.fullmatch(r"#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?", val)
    if not m:
        return val
    rgb = m.group(1)
    r, g, b = int(rgb[0:2], 16), int(rgb[2:4], 16), int(rgb[4:6], 16)
    if m.group(2):
        a = int(m.group(2), 16) / 255.0
        return f"rgba({r}, {g}, {b}, {a:.3f})"
    return f"rgb({r}, {g}, {b})"


def _read_theme_colors() -> dict[str, str]:
    defaults = {
        "background": "#1c1a1c",
        "bg-glass": "#1c1a1cc2",
        "bg-alt-glass": "#2d2a2ed6",
        "foreground": "#ecdff0",
        "dim": "#ecdff08c",
        "line": "#ecdff024",
        "selected": "#d78aed",
        "selected-fg": "#101012",
        "urgent": "#ff7b7b",
    }
    if THEME_COLORS_PATH.is_file():
        try:
            text = THEME_COLORS_PATH.read_text(encoding="utf-8", errors="replace")
            for k in list(defaults.keys()):
                m = re.search(rf"^\s*{re.escape(k)}\s*:\s*([^;]+);", text, re.MULTILINE)
                if m:
                    defaults[k] = m.group(1).strip()
        except OSError:
            pass
    return {k: _hex_to_css(v) for k, v in defaults.items()}


def _build_css() -> str:
    c = _read_theme_colors()
    return f"""
window, window.background {{
    background: transparent;
    border: none;
    border-radius: 0;
    box-shadow: none;
    outline: none;
}}
scrolledwindow, viewport, list, list > row, flowbox, flowboxchild {{
    background: transparent;
}}
scrollbar trough {{
    background: transparent;
}}
scrollbar slider {{
    min-width: 5px;
    min-height: 24px;
    border-radius: 999px;
    background-color: {c["line"]};
}}
.hud-shell {{
    background-color: {c["bg-glass"]};
    background-clip: padding-box;
    border: 1px solid {c["line"]};
    border-radius: 16px;
    padding: 14px 16px;
    color: {c["foreground"]};
}}
.hud-content-frame {{
    background-color: {c["bg-alt-glass"]};
    background-clip: padding-box;
    border: 1px solid {c["line"]};
    border-radius: 12px;
    padding: 6px;
}}
.hud-search {{
    background-color: {c["bg-alt-glass"]};
    color: {c["foreground"]};
    border: 1px solid {c["line"]};
    border-bottom: 2px solid {c["selected"]};
    border-radius: 8px;
    padding: 4px 10px;
    font-size: 14px;
}}
.hud-search:focus-within {{
    border-color: {c["selected"]};
}}
.hud-pill {{
    background-color: {c["bg-alt-glass"]};
    color: {c["dim"]};
    border: 1px solid {c["line"]};
    border-radius: 7px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}}
.hud-pill:checked {{
    background-color: {c["selected"]};
    color: {c["selected-fg"]};
    border-color: {c["selected"]};
}}
.hud-pill:hover {{
    color: {c["foreground"]};
}}
.hud-icon-btn {{
    background-color: {c["bg-alt-glass"]};
    color: {c["foreground"]};
    border: 1px solid {c["line"]};
    border-radius: 7px;
    min-width: 30px;
    min-height: 28px;
    padding: 2px 6px;
}}
.hud-icon-btn:checked {{
    background-color: {c["selected"]};
    color: {c["selected-fg"]};
    border-color: {c["selected"]};
}}
.hud-sort {{
    background-color: {c["bg-alt-glass"]};
    color: {c["foreground"]};
    border: 1px solid {c["line"]};
    border-radius: 7px;
    font-size: 12px;
}}
.hud-grid-tile {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 10px 6px 8px 6px;
    color: {c["foreground"]};
}}
.hud-grid-tile:hover {{
    background-color: {c["line"]};
}}
.hud-grid-tile:focus,
.hud-grid-tile.hud-selected {{
    background-color: {c["selected"]};
    color: {c["selected-fg"]};
}}
.hud-grid-tile.folder-tile {{
    background-color: {c["bg-alt-glass"]};
    border-color: {c["line"]};
}}
.hud-grid-caption {{
    font-size: 11px;
    font-weight: 500;
}}
.hud-folder-count {{
    font-size: 10px;
    opacity: 0.7;
}}
list > row {{
    padding: 1px 0;
}}
.hud-list-row {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 7px 10px;
    color: {c["foreground"]};
    transition: background-color 140ms ease, color 140ms ease;
}}
.hud-list-row:hover {{
    background-color: {c["line"]};
}}
.hud-list-row:focus,
.hud-list-row.hud-selected {{
    background-color: {c["selected"]};
    color: {c["selected-fg"]};
}}
.hud-list-row.hud-selected .hud-pos-badge {{
    color: {c["selected-fg"]};
    opacity: 0.8;
}}
.hud-drop-active {{
    border: 1px solid {c["selected"]};
    border-radius: 10px;
    box-shadow: inset 0 0 0 1px {c["selected"]};
}}
.hud-mini-action {{
    background-color: {c["bg-alt-glass"]};
    color: {c["foreground"]};
    border: 1px solid {c["line"]};
    border-radius: 6px;
    min-width: 24px;
    min-height: 24px;
    padding: 0 4px;
}}
.hud-mini-action.danger:hover {{
    background-color: {c["urgent"]};
    color: {c["selected-fg"]};
}}
.hud-pos-badge {{
    font-size: 10px;
    font-weight: 700;
    opacity: 0.65;
    min-width: 18px;
}}
.hud-row-marker {{
    font-family: monospace;
    font-size: 12px;
    font-weight: 700;
    min-width: 14px;
    opacity: 0.45;
}}
.hud-list-row.hud-selected .hud-row-marker {{
    color: {c["selected-fg"]};
    opacity: 1.0;
}}
.hud-drag-grip {{
    font-family: monospace;
    font-size: 13px;
    min-width: 14px;
    opacity: 0.55;
}}
.hud-kbd-badge {{
    font-family: monospace;
    font-size: 10px;
    font-weight: 600;
    padding: 2px 6px;
    border-radius: 5px;
    background-color: {c["bg-alt-glass"]};
    border: 1px solid {c["line"]};
    color: {c["dim"]};
}}
.hud-list-row.hud-selected .hud-kbd-badge {{
    background-color: rgba(0, 0, 0, 0.22);
    border-color: rgba(0, 0, 0, 0.25);
    color: {c["selected-fg"]};
}}
.hud-enter-badge {{
    font-family: monospace;
    font-size: 11px;
    font-weight: 700;
    padding: 1px 6px;
    border-radius: 5px;
    background-color: rgba(0, 0, 0, 0.22);
    color: {c["selected-fg"]};
}}
.hud-footer-note {{
    font-size: 11px;
    color: {c["dim"]};
}}
.hud-empty {{
    font-size: 13px;
    color: {c["dim"]};
    padding: 36px 12px;
}}
.hud-folder-bar {{
    padding: 2px 0;
}}
.hud-folder-title {{
    font-size: 13px;
    font-weight: 700;
}}
.hud-dialog-box {{
    background-color: {c["background"]};
    color: {c["foreground"]};
    padding: 16px;
}}
"""


def _make_app_icon(icon_str: str, size: int = 44) -> Gtk.Image:
    if icon_str and (icon_str.startswith("/") or icon_str.startswith("~")):
        p = Path(icon_str).expanduser()
        if p.is_file():
            img = Gtk.Image.new_from_file(str(p))
            img.set_pixel_size(size)
            return img
    img = Gtk.Image.new_from_icon_name(icon_str or "application-x-executable")
    img.set_pixel_size(size)
    return img


def _check_toggle_running() -> bool:
    if not PID_FILE.is_file():
        return False
    try:
        pid = int(PID_FILE.read_text(encoding="utf-8").strip())
        if pid > 0 and pid != os.getpid():
            os.kill(pid, signal.SIGTERM)
            PID_FILE.unlink(missing_ok=True)
            return True
    except (ValueError, ProcessLookupError, PermissionError, OSError):
        PID_FILE.unlink(missing_ok=True)
    return False


def _write_pid() -> None:
    try:
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass


def _cleanup_pid() -> None:
    try:
        if PID_FILE.is_file() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def compute_autoscroll_velocity(y: float, height: float, edge_px: float = 54.0, max_step: float = 14.0) -> float:
    """Возвращает шаг прокрутки (px/тик) при перетаскивании у верхнего/нижнего края списка."""
    if height <= 0 or edge_px <= 0:
        return 0.0
    if y < edge_px:
        ratio = (edge_px - max(0.0, y)) / edge_px
        return -max(2.0, max_step * ratio)
    if y > height - edge_px:
        ratio = (min(height, y) - (height - edge_px)) / edge_px
        return max(2.0, max_step * ratio)
    return 0.0


def _raw_entry_key(entry) -> str:
    if isinstance(entry, dict) and entry.get("type") == "folder":
        return f"folder:{entry['id']}"
    return f"app:{entry}" if isinstance(entry, str) else f"app:{entry.get('id', '')}"


def move_item_relative(raw_list: list, key: str, delta: int, valid_app_ids: set[str]) -> bool:
    """
    Меняет элемент с ключом `key` местами с соседним *видимым* элементом в `raw_list`,
    пропуская удалённые/невалидные .desktop ID, чтобы ↑/↓ никогда не «залипали».
    """
    if delta == 0:
        return False
    visible_indices = [
        i for i, x in enumerate(raw_list)
        if (isinstance(x, dict) and x.get("type") == "folder")
        or (isinstance(x, str) and x in valid_app_ids)
    ]
    visible_keys = [_raw_entry_key(raw_list[i]) for i in visible_indices]
    if key not in visible_keys:
        return False
    pos = visible_keys.index(key)
    target_pos = pos + delta
    if not (0 <= target_pos < len(visible_indices)):
        return False
    i1 = visible_indices[pos]
    i2 = visible_indices[target_pos]
    raw_list[i1], raw_list[i2] = raw_list[i2], raw_list[i1]
    return True


def unhide_app_in_state(did: str, file_name: str, cfg: dict, ui: dict) -> None:
    """Снимает флаг скрытия с приложения и возвращает его в кастомный top_items, если его там нет."""
    cfg["hidden"] = [x for x in cfg.get("hidden", []) if x not in (did, file_name)]
    top_items = ui.get("top_items")
    if isinstance(top_items, list):
        present = False
        for entry in top_items:
            if isinstance(entry, str) and entry in (did, file_name):
                present = True
                break
            if isinstance(entry, dict) and entry.get("type") == "folder":
                if any(isinstance(sub, str) and sub in (did, file_name) for sub in entry.get("items", [])):
                    present = True
                    break
        if not present:
            top_items.append(did)


class HudLauncherWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, daemon_mode: bool = False):
        super().__init__(application=app, title="HUD Launcher")
        self.daemon_mode = daemon_mode
        self.set_default_size(780, 540)
        self.set_resizable(False)
        self.connect("close-request", self._on_close_request)

        if HAS_LAYER_SHELL and Gtk4LayerShell.is_supported():
            try:
                Gtk4LayerShell.init_for_window(self)
                Gtk4LayerShell.set_namespace(self, "hud-launcher")
                Gtk4LayerShell.set_layer(self, Gtk4LayerShell.Layer.OVERLAY)
                Gtk4LayerShell.set_keyboard_mode(self, Gtk4LayerShell.KeyboardMode.EXCLUSIVE)
            except Exception:
                pass

        self.apps = top_apps.scan_desktop_apps()
        self.cfg = top_apps.load_config()
        self.counts = top_apps.load_drun_counts()
        self.all_sorted = top_apps.unique_sorted_apps(self.apps)
        self._apps_sig = self._desktop_dirs_signature()
        self._apps_checked_at = __import__("time").monotonic()
        self.ui = _load_ui_state()
        self.edit_mode = False
        self._syncing_controls = False
        self._active_folder_id: str | None = None
        self._drag_src_key: str | None = None
        self._drag_kind: str | None = None
        self._visible_entries: list[dict] = []
        self._item_buttons: list[Gtk.Button] = []
        self._row_markers: list[Gtk.Label] = []
        self._enter_badges: list[Gtk.Label] = []
        self._key_widgets: dict[str, Gtk.Widget] = {}
        self._scroll_tick_id = 0
        self._autoscroll_id = 0
        self._autoscroll_vel = 0.0
        self._selected_idx = 0
        self._first_item_btn: Gtk.Button | None = None
        self._tab_buttons: dict[str, Gtk.ToggleButton] = {}

        # Перехватываем Escape на фазе CAPTURE, чтобы работало из любого виджета
        key_ctl = Gtk.EventControllerKey()
        key_ctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_ctl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctl)

        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        shell.add_css_class("hud-shell")
        shell.set_size_request(780, 520)
        self.toast_overlay.set_child(shell)

        # ---- Поиск ----
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.add_css_class("hud-search")
        self.search_entry.set_placeholder_text("Поиск приложений…")
        self.search_entry.connect("search-changed", self._on_search_changed)
        self.search_entry.connect("activate", self._on_search_activate)
        shell.append(self.search_entry)

        # ---- Панель вкладок + управление ----
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        shell.append(bar)

        tab_scroll = Gtk.ScrolledWindow()
        tab_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        tab_scroll.set_hexpand(True)
        bar.append(tab_scroll)

        self.tabs_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        tab_scroll.set_child(self.tabs_box)

        # Сортировка (для текущей вкладки)
        cur_tcfg = self._tab_cfg()
        sort_model = Gtk.StringList.new(SORT_LABELS)
        self.sort_dd = Gtk.DropDown(model=sort_model)
        self.sort_dd.add_css_class("hud-sort")
        self.sort_dd.set_tooltip_text("Сортировка для текущей вкладки")
        self.sort_dd.set_selected(SORT_KEYS.index(cur_tcfg["sort"]))
        self.sort_dd.connect("notify::selected", self._on_sort_changed)
        bar.append(self.sort_dd)

        # Переключатель сетка / список (для текущей вкладки)
        view_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.view_grid_btn = Gtk.ToggleButton()
        self.view_grid_btn.set_icon_name("view-grid-symbolic")
        self.view_grid_btn.add_css_class("hud-icon-btn")
        self.view_grid_btn.set_tooltip_text("Сетка для текущей вкладки")
        self.view_grid_btn.set_active(cur_tcfg["view"] == "grid")

        self.view_list_btn = Gtk.ToggleButton()
        self.view_list_btn.set_icon_name("view-list-symbolic")
        self.view_list_btn.add_css_class("hud-icon-btn")
        self.view_list_btn.set_tooltip_text("Список для текущей вкладки")
        self.view_list_btn.set_group(self.view_grid_btn)
        self.view_list_btn.set_active(cur_tcfg["view"] == "list")

        self.view_grid_btn.connect("toggled", self._on_view_toggled, "grid")
        self.view_list_btn.connect("toggled", self._on_view_toggled, "list")
        view_box.append(self.view_grid_btn)
        view_box.append(self.view_list_btn)
        bar.append(view_box)

        # Режим правки
        self.edit_btn = Gtk.ToggleButton()
        self.edit_btn.set_icon_name("document-edit-symbolic")
        self.edit_btn.add_css_class("hud-icon-btn")
        self.edit_btn.set_tooltip_text("Режим правки (вкладки, папки, drag & drop)")
        self.edit_btn.connect("toggled", self._on_edit_toggled)
        bar.append(self.edit_btn)

        # ---- Строка открытой папки (скрыта в корне вкладки) ----
        self.folder_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.folder_bar.add_css_class("hud-folder-bar")
        self.folder_back_btn = Gtk.Button(label="← Назад")
        self.folder_back_btn.add_css_class("hud-pill")
        self.folder_back_btn.connect("clicked", self._on_close_folder)
        self.folder_bar.append(self.folder_back_btn)

        self.folder_icon_holder = Gtk.Box()
        self.folder_bar.append(self.folder_icon_holder)

        self.folder_title_lbl = Gtk.Label(xalign=0)
        self.folder_title_lbl.add_css_class("hud-folder-title")
        self.folder_title_lbl.set_hexpand(True)
        self.folder_bar.append(self.folder_title_lbl)

        self.folder_edit_btn = Gtk.Button(label="Изм. папку")
        self.folder_edit_btn.add_css_class("hud-pill")
        self.folder_edit_btn.connect("clicked", self._on_edit_active_folder)
        self.folder_bar.append(self.folder_edit_btn)

        self.folder_bar.set_visible(False)
        shell.append(self.folder_bar)

        # ---- Контент ----
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.add_css_class("hud-content-frame")
        self.scroll.set_overflow(Gtk.Overflow.HIDDEN)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_vexpand(True)
        dnd_motion = Gtk.DropControllerMotion()
        dnd_motion.connect("motion", self._on_scroll_drag_motion)
        dnd_motion.connect("leave", lambda _c: self._stop_autoscroll())
        self.scroll.add_controller(dnd_motion)
        shell.append(self.scroll)

        # ---- Нижняя панель ----
        self.footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.footer_lbl = Gtk.Label(xalign=0)
        self.footer_lbl.add_css_class("hud-footer-note")
        self.footer_lbl.set_hexpand(True)
        self.footer_lbl.set_ellipsize(3)
        self.footer.append(self.footer_lbl)

        self.new_folder_btn = Gtk.Button(label="+ Папка")
        self.new_folder_btn.add_css_class("hud-pill")
        self.new_folder_btn.connect("clicked", self._on_create_folder)
        self.footer.append(self.new_folder_btn)

        self.add_app_btn = Gtk.Button(label="+ Приложение")
        self.add_app_btn.add_css_class("hud-pill")
        self.add_app_btn.connect("clicked", self._on_pick_add_app)
        self.footer.append(self.add_app_btn)

        self.add_file_btn = Gtk.Button(label="Файл…")
        self.add_file_btn.add_css_class("hud-pill")
        self.add_file_btn.connect("clicked", self._on_add_file)
        self.footer.append(self.add_file_btn)

        self.rename_tab_btn = Gtk.Button(label="Изм. вкладку")
        self.rename_tab_btn.add_css_class("hud-pill")
        self.rename_tab_btn.connect("clicked", self._on_rename_custom_tab)
        self.footer.append(self.rename_tab_btn)

        self.del_tab_btn = Gtk.Button(label="Удалить вкладку")
        self.del_tab_btn.add_css_class("hud-pill")
        self.del_tab_btn.connect("clicked", self._on_delete_custom_tab)
        self.footer.append(self.del_tab_btn)

        self.reset_order_btn = Gtk.Button(label="Сбросить")
        self.reset_order_btn.add_css_class("hud-pill")
        self.reset_order_btn.set_tooltip_text("Сбросить порядок и папки TOP")
        self.reset_order_btn.connect("clicked", self._on_reset_order)
        self.footer.append(self.reset_order_btn)

        self.restore_all_btn = Gtk.Button(label="Вернуть все")
        self.restore_all_btn.add_css_class("hud-pill")
        self.restore_all_btn.connect("clicked", self._on_restore_all_hidden)
        self.footer.append(self.restore_all_btn)

        shell.append(self.footer)

        self._rebuild_tabs()
        self._render()
        if not self.daemon_mode:
            GLib.idle_add(self._focus_search)

    def _focus_search(self) -> bool:
        if self.get_visible():
            self.search_entry.grab_focus()
        return False

    def _on_close_request(self, _win) -> bool:
        if self.daemon_mode:
            self.hide_launcher()
            return True
        return False

    def hide_launcher(self) -> None:
        self._stop_autoscroll()
        if self.edit_mode:
            self.edit_btn.set_active(False)
        self._active_folder_id = None
        if self.search_entry.get_text():
            self.search_entry.set_text("")
        self.set_visible(False)

    def hide_or_quit(self) -> None:
        if self.daemon_mode:
            self.hide_launcher()
        else:
            self.get_application().quit()

    def _desktop_dirs_signature(self) -> tuple[int, ...]:
        sig: list[int] = []
        paths = list(getattr(top_apps, "DESKTOP_DIRS", ())) + [
            getattr(top_apps, "CFG_PATH", None),
            getattr(top_apps, "DRUN_CACHE", None),
        ]
        for p in paths:
            if not p:
                continue
            try:
                sig.append(os.stat(p).st_mtime_ns)
            except OSError:
                sig.append(0)
        return tuple(sig)

    def prepare_show(self) -> None:
        now = __import__("time").monotonic()
        sig = self._desktop_dirs_signature()
        changed = False
        if sig != self._apps_sig or (now - self._apps_checked_at) >= 60.0:
            self._apps_sig = sig
            self._apps_checked_at = now
            new_apps = top_apps.scan_desktop_apps()
            new_counts = top_apps.load_drun_counts()
            changed = (new_apps != self.apps) or (new_counts != self.counts)
            if changed:
                self.apps = new_apps
                self.counts = new_counts
                self.all_sorted = top_apps.unique_sorted_apps(self.apps)
        if changed or self._active_folder_id is not None or self.search_entry.get_text():
            self._active_folder_id = None
            if self.search_entry.get_text():
                self.search_entry.set_text("")
            self._render()
        self.present()
        GLib.idle_add(self._focus_search)

    # ---- Вспомогательные методы состояния ----
    def _tab_cfg(self, tab_id: str | None = None) -> dict:
        tid = tab_id or self.ui["tab"]
        if tid not in self.ui["tabs"]:
            self.ui["tabs"][tid] = {"view": "grid", "sort": "manual"}
        return self.ui["tabs"][tid]

    def _get_custom_tab(self, tab_id: str | None = None) -> dict | None:
        tid = tab_id or self.ui["tab"]
        return next((t for t in self.ui["custom_tabs"] if t["id"] == tid), None)

    def _is_custom_tab(self, tab_id: str | None = None) -> bool:
        return self._get_custom_tab(tab_id) is not None

    def _ensure_top_items(self) -> list:
        if self.ui["top_items"] is None:
            self.ui["top_items"] = [a["id"] for a in top_apps.build_top_list(self.apps, self.cfg, self.counts)]
        return self.ui["top_items"]

    def _current_container_list(self) -> list | None:
        tab = self.ui["tab"]
        if tab == "top":
            root_list = self._ensure_top_items()
        else:
            ct = self._get_custom_tab(tab)
            if not ct:
                return None
            root_list = ct["items"]
        if self._active_folder_id:
            folder = next(
                (x for x in root_list if isinstance(x, dict) and x.get("type") == "folder" and x.get("id") == self._active_folder_id),
                None,
            )
            return folder["items"] if folder is not None else None
        return root_list

    def _get_active_folder(self) -> dict | None:
        if not self._active_folder_id:
            return None
        tab = self.ui["tab"]
        root_list = self._ensure_top_items() if tab == "top" else (self._get_custom_tab(tab) or {}).get("items", [])
        return next(
            (x for x in root_list if isinstance(x, dict) and x.get("type") == "folder" and x.get("id") == self._active_folder_id),
            None,
        )

    def _sync_top_pinned_from_items(self) -> None:
        if self.ui["top_items"] is None:
            return
        flat: list[str] = []
        seen: set[str] = set()
        for entry in self.ui["top_items"]:
            if isinstance(entry, str) and entry in self.apps and entry not in seen:
                seen.add(entry)
                flat.append(entry)
        self.cfg["pinned"] = flat
        top_apps.save_config(self.cfg)

    def _entry_key(self, entry) -> str:
        if isinstance(entry, dict) and entry.get("type") == "folder":
            return f"folder:{entry['id']}"
        return f"app:{entry['id']}" if isinstance(entry, dict) else f"app:{entry}"

    def _save_all(self) -> None:
        _save_ui_state(self.ui)
        if self.ui["tab"] == "top" and self.ui["top_items"] is not None:
            self._sync_top_pinned_from_items()

    def _toast(self, msg: str) -> None:
        t = Adw.Toast(title=msg)
        t.set_timeout(2)
        self.toast_overlay.add_toast(t)

    # ---- Вкладки ----
    def _ensure_tab_order(self) -> list[str]:
        valid = ["top", "all", "hidden"] + [t["id"] for t in self.ui["custom_tabs"]]
        valid_set = set(valid)
        order = [tid for tid in self.ui.get("tab_order", []) if tid in valid_set]
        seen = set(order)
        for tid in valid:
            if tid not in seen:
                order.append(tid)
                seen.add(tid)
        self.ui["tab_order"] = order
        return order

    def _rebuild_tabs(self) -> None:
        self._syncing_controls = True
        try:
            while (child := self.tabs_box.get_first_child()) is not None:
                self.tabs_box.remove(child)
            self._tab_buttons.clear()

            hidden_count = len(top_apps._hidden_apps_list(self.apps, self.cfg))
            labels = {
                "top": "TOP",
                "all": "Все",
                "hidden": f"Скрытые ({hidden_count})" if hidden_count else "Скрытые",
            }
            for ct in self.ui["custom_tabs"]:
                labels[ct["id"]] = ct["name"]

            tab_order = self._ensure_tab_order()
            first_btn = None
            for tid in tab_order:
                label = labels.get(tid)
                if not label:
                    continue
                btn = Gtk.ToggleButton(label=label)
                btn.add_css_class("hud-pill")
                btn.set_tooltip_text("Перетащите, чтобы поменять вкладки местами")
                if first_btn is None:
                    first_btn = btn
                else:
                    btn.set_group(first_btn)
                btn.set_active(self.ui["tab"] == tid)
                btn.connect("toggled", self._on_tab_toggled, tid)

                # Drag & drop для перестановки вкладок
                drag = Gtk.DragSource()
                drag.set_actions(Gdk.DragAction.MOVE)
                drag.connect("prepare", self._on_tab_drag_prepare, tid)
                drag.connect("drag-end", self._on_drag_end)
                btn.add_controller(drag)

                drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
                drop.connect("motion", self._on_drop_motion, btn, "tab")
                drop.connect("leave", self._on_drop_leave, btn)
                drop.connect("drop", self._on_tab_drop, tid, btn)
                btn.add_controller(drop)

                self.tabs_box.append(btn)
                self._tab_buttons[tid] = btn

            # Кнопка создания своей вкладки
            add_tab_btn = Gtk.Button.new_from_icon_name("list-add-symbolic")
            add_tab_btn.add_css_class("hud-icon-btn")
            add_tab_btn.set_tooltip_text("Создать новую вкладку")
            add_tab_btn.connect("clicked", self._on_create_custom_tab)
            self.tabs_box.append(add_tab_btn)
        finally:
            self._syncing_controls = False

    def _on_tab_drag_prepare(self, _src, _x, _y, tid: str):
        self._drag_kind = "tab"
        return Gdk.ContentProvider.new_for_value(f"tab:{tid}")

    def _on_tab_drop(self, _target, value, _x, _y, dst_tid: str, widget: Gtk.Widget):
        widget.remove_css_class("hud-drop-active")
        raw = str(value) if value else ""
        if not raw.startswith("tab:"):
            return False
        src_tid = raw.split(":", 1)[1]
        if not src_tid or src_tid == dst_tid:
            return False
        order = self._ensure_tab_order()
        if src_tid not in order or dst_tid not in order:
            return False
        src_idx = order.index(src_tid)
        dst_idx = order.index(dst_tid)
        order.pop(src_idx)
        order.insert(dst_idx, src_tid)
        self.ui["tab_order"] = order
        _save_ui_state(self.ui)
        self._rebuild_tabs()
        return True

    def _sync_controls(self) -> None:
        self._syncing_controls = True
        try:
            tcfg = self._tab_cfg()
            self.view_grid_btn.set_active(tcfg["view"] == "grid")
            self.view_list_btn.set_active(tcfg["view"] == "list")
            self.sort_dd.set_selected(SORT_KEYS.index(tcfg["sort"]))
        finally:
            self._syncing_controls = False

    def _switch_tab_to(self, tid: str) -> None:
        if tid == self.ui["tab"]:
            return
        self.ui["tab"] = tid
        self._active_folder_id = None
        self._selected_idx = 0
        _save_ui_state(self.ui)
        btn = self._tab_buttons.get(tid)
        if btn:
            self._syncing_controls = True
            try:
                btn.set_active(True)
            finally:
                self._syncing_controls = False
        self._sync_controls()
        self._render()
        if not self.edit_mode:
            GLib.idle_add(self._focus_search)

    def _set_selected(self, idx: int, scroll: bool = True) -> None:
        n = len(self._item_buttons)
        if n == 0:
            self._selected_idx = 0
            return
        idx = idx % n
        if 0 <= self._selected_idx < n:
            self._item_buttons[self._selected_idx].remove_css_class("hud-selected")
            if self._selected_idx < len(self._row_markers):
                self._row_markers[self._selected_idx].set_label("·")
            if self._selected_idx < len(self._enter_badges):
                self._enter_badges[self._selected_idx].set_visible(False)
        self._selected_idx = idx
        btn = self._item_buttons[self._selected_idx]
        btn.add_css_class("hud-selected")
        if self._selected_idx < len(self._row_markers):
            self._row_markers[self._selected_idx].set_label("▸")
        if self._selected_idx < len(self._enter_badges):
            self._enter_badges[self._selected_idx].set_visible(True)
        if scroll:
            self._scroll_to_widget(btn)

    def _scroll_to_widget(self, widget: Gtk.Widget) -> None:
        def _do():
            content = self.scroll.get_child()
            if content is None:
                return False
            res = widget.compute_bounds(content)
            if res and res[0]:
                bounds = res[1]
                adj = self.scroll.get_vadjustment()
                top = bounds.get_y()
                bottom = top + bounds.get_height()
                view_top = adj.get_value()
                view_bottom = view_top + adj.get_page_size()
                if top < view_top:
                    adj.set_value(max(0.0, top - 6))
                elif bottom > view_bottom:
                    adj.set_value(min(max(0.0, adj.get_upper() - adj.get_page_size()), bottom - adj.get_page_size() + 6))
            return False

        GLib.idle_add(_do)

    def _move_selection(self, delta: int) -> bool:
        if not self._item_buttons:
            return False
        self._set_selected(self._selected_idx + delta)
        return True

    def _activate_selected(self) -> bool:
        if not self._visible_entries:
            return False
        idx = self._selected_idx if 0 <= self._selected_idx < len(self._visible_entries) else 0
        entry = self._visible_entries[idx]
        if entry.get("_kind") == "folder":
            self._open_folder(entry["id"])
        else:
            self._launch(entry)
        return True

    def _focus_first_item(self) -> bool:
        if self._item_buttons:
            self._set_selected(0)
            return True
        return False

    def _cycle_tab(self, step: int) -> None:
        order = self._ensure_tab_order()
        if not order:
            return
        cur = self.ui["tab"]
        idx = order.index(cur) if cur in order else 0
        self._switch_tab_to(order[(idx + step) % len(order)])

    # ---- Обработчики ----
    def _on_key_pressed(self, _ctl, keyval, _keycode, state) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)

        # Ctrl+Tab / Ctrl+Shift+Tab, Ctrl+PageDown/Up, Alt+←/→ → переключение вкладок
        # (обычный Tab/Shift+Tab свободен для перехода к иконкам и кнопкам!)
        if ctrl and keyval == Gdk.KEY_Tab:
            self._cycle_tab(-1 if shift else 1)
            return True
        if ctrl and keyval == Gdk.KEY_ISO_Left_Tab:
            self._cycle_tab(-1)
            return True
        if (ctrl and keyval == Gdk.KEY_Page_Down) or (alt and keyval == Gdk.KEY_Right):
            self._cycle_tab(1)
            return True
        if (ctrl and keyval == Gdk.KEY_Page_Up) or (alt and keyval == Gdk.KEY_Left):
            self._cycle_tab(-1)
            return True

        # Alt+1..9 → прямой переход к вкладке по номеру (в текущем порядке)
        if alt and Gdk.KEY_1 <= keyval <= Gdk.KEY_9:
            idx = keyval - Gdk.KEY_1
            order = self._ensure_tab_order()
            if 0 <= idx < len(order):
                self._switch_tab_to(order[idx])
                return True

        # Ctrl+1..9 → быстрый запуск/открытие элемента 1..9 из текущего списка
        if ctrl and not alt and not self.edit_mode and Gdk.KEY_1 <= keyval <= Gdk.KEY_9:
            idx = keyval - Gdk.KEY_1
            if 0 <= idx < len(self._visible_entries):
                entry = self._visible_entries[idx]
                if entry.get("_kind") == "folder":
                    self._open_folder(entry["id"])
                else:
                    self._launch(entry)
                return True

        # Навигация по иконкам/строкам в стиле Rofi (фокус остаётся в поиске!)
        if not self.edit_mode and not ctrl and not alt:
            is_grid = self._tab_cfg()["view"] == "grid"
            if keyval == Gdk.KEY_Down:
                return self._move_selection(5 if is_grid else 1)
            if keyval == Gdk.KEY_Up:
                return self._move_selection(-5 if is_grid else -1)
            if keyval == Gdk.KEY_Right and is_grid and not self.search_entry.get_text():
                return self._move_selection(1)
            if keyval == Gdk.KEY_Left and is_grid and not self.search_entry.get_text():
                return self._move_selection(-1)
            if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                return self._activate_selected()

        if keyval == Gdk.KEY_Escape:
            if self._active_folder_id:
                self._active_folder_id = None
                self._render()
                GLib.idle_add(self._focus_search)
                return True
            if self.edit_mode:
                self.edit_btn.set_active(False)
                GLib.idle_add(self._focus_search)
                return True
            self.hide_or_quit()
            return True
        return False

    def _on_tab_toggled(self, btn: Gtk.ToggleButton, tab: str) -> None:
        if self._syncing_controls:
            return
        if btn.get_active():
            self.ui["tab"] = tab
            self._active_folder_id = None
            self._selected_idx = 0
            _save_ui_state(self.ui)
            self._sync_controls()
            self._render()

    def _on_view_toggled(self, btn: Gtk.ToggleButton, view: str) -> None:
        if self._syncing_controls:
            return
        if btn.get_active():
            self._tab_cfg()["view"] = view
            _save_ui_state(self.ui)
            self._render()

    def _on_sort_changed(self, dd: Gtk.DropDown, _pspec) -> None:
        if self._syncing_controls:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(SORT_KEYS):
            self._tab_cfg()["sort"] = SORT_KEYS[idx]
            _save_ui_state(self.ui)
            self._render()

    def _on_edit_toggled(self, btn: Gtk.ToggleButton) -> None:
        self.edit_mode = btn.get_active()
        self._render(preserve_scroll=True)
        if not self.edit_mode:
            GLib.idle_add(self._focus_search)

    def _on_search_changed(self, _entry) -> None:
        self._selected_idx = 0
        self._render()

    def _on_search_activate(self, _entry) -> None:
        if self.edit_mode:
            return
        self._activate_selected()

    def _open_folder(self, folder_id: str) -> None:
        self._active_folder_id = folder_id
        self._selected_idx = 0
        if self.search_entry.get_text():
            self.search_entry.set_text("")
        else:
            self._render()

    def _on_close_folder(self, _btn) -> None:
        self._active_folder_id = None
        self._render()
        GLib.idle_add(self._focus_search)

    def _get_freq(self, entry: dict) -> int:
        if entry.get("_kind") == "folder":
            return 0
        return max(self.counts.get(entry["id"], 0), self.counts.get(entry["file_name"], 0))

    # ---- Построение списка элементов ----
    def _resolve_raw_items(self, raw_list: list) -> list[dict]:
        out: list[dict] = []
        seen_paths: set[str] = set()
        for raw in raw_list:
            if isinstance(raw, dict) and raw.get("type") == "folder":
                f_copy = dict(raw)
                f_copy["_kind"] = "folder"
                out.append(f_copy)
            elif isinstance(raw, str):
                app = self.apps.get(raw)
                if app and app["path"] not in seen_paths:
                    seen_paths.add(app["path"])
                    a_copy = dict(app)
                    a_copy["_kind"] = "app"
                    out.append(a_copy)
        return out

    def _compute_entries(self) -> list[dict]:
        tab = self.ui["tab"]
        sort_key = self._tab_cfg()["sort"]
        query = self.search_entry.get_text().strip().lower()

        if self._active_folder_id:
            folder = self._get_active_folder()
            items = self._resolve_raw_items(folder["items"]) if folder else []
        elif tab == "top":
            if self.ui["top_items"] is not None:
                items = self._resolve_raw_items(self.ui["top_items"])
            else:
                items = [dict(a, _kind="app") for a in top_apps.build_top_list(self.apps, self.cfg, self.counts)]
        elif tab == "hidden":
            items = [dict(a, _kind="app") for a in top_apps._hidden_apps_list(self.apps, self.cfg)]
        elif self._is_custom_tab(tab):
            ct = self._get_custom_tab(tab)
            items = self._resolve_raw_items(ct["items"]) if ct else []
        else:
            items = [dict(a, _kind="app") for a in self.all_sorted if a["file_name"] not in top_apps.AUTO_IGNORE]

        if query:
            items = [
                e for e in items
                if query in e["name"].lower() or (e.get("_kind") == "app" and query in e["id"].lower())
            ]

        if sort_key == "freq":
            items.sort(key=lambda a: (0 if a["_kind"] == "folder" else 1, -self._get_freq(a), a["name"].lower()))
        elif sort_key == "az":
            items.sort(key=lambda a: (0 if a["_kind"] == "folder" else 1, a["name"].lower()))
        elif sort_key == "za":
            items.sort(key=lambda a: (0 if a["_kind"] == "folder" else 1, a["name"].lower()), reverse=False)
            folders = [x for x in items if x["_kind"] == "folder"]
            apps_only = [x for x in items if x["_kind"] != "folder"]
            folders.sort(key=lambda a: a["name"].lower(), reverse=True)
            apps_only.sort(key=lambda a: a["name"].lower(), reverse=True)
            items = folders + apps_only

        return items

    def _can_edit_container(self) -> bool:
        return self.ui["tab"] == "top" or self._is_custom_tab()

    def _can_drag(self) -> bool:
        return (
            self.edit_mode
            and self._can_edit_container()
            and self._tab_cfg()["sort"] == "manual"
            and not self.search_entry.get_text().strip()
        )

    def _render(self, preserve_scroll: bool = False, keep_visible_key: str | None = None) -> None:
        saved_v = self.scroll.get_vadjustment().get_value() if preserve_scroll else 0.0
        hidden_count = len(top_apps._hidden_apps_list(self.apps, self.cfg))
        if "hidden" in self._tab_buttons:
            self._tab_buttons["hidden"].set_label(f"Скрытые ({hidden_count})" if hidden_count else "Скрытые")

        folder = self._get_active_folder()
        if self._active_folder_id and not folder:
            self._active_folder_id = None

        self.folder_bar.set_visible(folder is not None)
        if folder:
            while (c := self.folder_icon_holder.get_first_child()) is not None:
                self.folder_icon_holder.remove(c)
            self.folder_icon_holder.append(_make_app_icon(folder.get("icon", "folder"), 22))
            self.folder_title_lbl.set_label(folder["name"])
            self.folder_edit_btn.set_visible(self.edit_mode)

        entries = self._compute_entries()
        self._visible_entries = entries

        is_custom = self._is_custom_tab()
        in_editable = self._can_edit_container()
        self.new_folder_btn.set_visible(self.edit_mode and in_editable and not folder)
        self.add_app_btn.set_visible(self.edit_mode and in_editable)
        self.add_file_btn.set_visible(self.edit_mode and in_editable)
        self.rename_tab_btn.set_visible(self.edit_mode and is_custom and not folder)
        self.del_tab_btn.set_visible(self.edit_mode and is_custom and not folder)
        self.reset_order_btn.set_visible(
            self.edit_mode and self.ui["tab"] == "top" and not folder and (bool(self.cfg.get("pinned")) or self.ui["top_items"] is not None)
        )
        self.restore_all_btn.set_visible(self.ui["tab"] == "hidden" and hidden_count > 0)

        if self._can_drag():
            self.footer_lbl.set_label("Правка: перетаскивайте мышью • Esc — выйти из правки")
        elif self.edit_mode and in_editable and self._tab_cfg()["sort"] != "manual":
            self.footer_lbl.set_label("Для перетаскивания выберите сортировку «Вручную» • Esc — выйти")
        elif self.edit_mode:
            self.footer_lbl.set_label("Режим правки • Esc — выйти из правки")
        show_restore = (self.ui["tab"] == "hidden" and hidden_count > 0)
        if self.edit_mode:
            self.footer_lbl.set_visible(True)
        else:
            self.footer_lbl.set_visible(False)
            self.footer_lbl.set_label("")
        self.footer.set_visible(self.edit_mode or show_restore)

        if not entries:
            self._first_item_btn = None
            msg = "Папка пуста — нажмите «Правка» → «+ Приложение»" if folder else (
                "Вкладка пуста — нажмите «Правка» → «+ Приложение» или «+ Папка»" if is_custom else "Ничего не найдено"
            )
            lbl = Gtk.Label(label=msg)
            lbl.add_css_class("hud-empty")
            self.scroll.set_child(lbl)
            return

        self._key_widgets = {}
        if self._tab_cfg()["view"] == "grid":
            self._render_grid(entries)
        else:
            self._render_list(entries)

        if preserve_scroll:
            self._restore_scroll(saved_v, keep_visible_key)

    def _restore_scroll(self, saved_v: float, keep_visible_key: str | None = None) -> None:
        if self._scroll_tick_id:
            try:
                self.scroll.remove_tick_callback(self._scroll_tick_id)
            except Exception:
                pass
            self._scroll_tick_id = 0

        ticks_left = [2]

        def _on_tick(_widget, _clock):
            adj = self.scroll.get_vadjustment()
            max_v = max(0.0, adj.get_upper() - adj.get_page_size())
            target_v = min(max(0.0, saved_v), max_v)
            if keep_visible_key and keep_visible_key in self._key_widgets:
                content = self.scroll.get_child()
                w = self._key_widgets[keep_visible_key]
                if content is not None:
                    res = w.compute_bounds(content)
                    if res and res[0] and res[1].get_height() > 0:
                        b = res[1]
                        top = b.get_y()
                        bottom = top + b.get_height()
                        page = adj.get_page_size()
                        if top < target_v:
                            target_v = max(0.0, top - 6)
                        elif bottom > target_v + page:
                            target_v = min(max_v, bottom - page + 6)
            adj.set_value(target_v)
            ticks_left[0] -= 1
            if ticks_left[0] <= 0:
                self._scroll_tick_id = 0
                return False
            return True

        self._scroll_tick_id = self.scroll.add_tick_callback(_on_tick)

    def _attach_dnd(self, widget: Gtk.Widget, key: str, icon_name: str) -> None:
        if not self._can_drag():
            return
        drag = Gtk.DragSource()
        drag.set_actions(Gdk.DragAction.MOVE)
        drag.connect("prepare", self._on_drag_prepare, key)
        drag.connect("drag-begin", self._on_drag_begin, icon_name)
        drag.connect("drag-end", self._on_drag_end)
        widget.add_controller(drag)

        drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        drop.connect("motion", self._on_drop_motion, widget, "item")
        drop.connect("leave", self._on_drop_leave, widget)
        drop.connect("drop", self._on_drop, key, widget)
        widget.add_controller(drop)

    def _render_grid(self, entries: list[dict]) -> None:
        existing = self.scroll.get_child()
        # Gtk.ScrolledWindow может оборачивать child в Gtk.Viewport
        if isinstance(existing, Gtk.Viewport):
            existing = existing.get_child()
        if isinstance(existing, Gtk.FlowBox):
            flow = existing
            while (c := flow.get_first_child()) is not None:
                flow.remove(c)
            is_new = False
        else:
            flow = Gtk.FlowBox()
            flow.set_selection_mode(Gtk.SelectionMode.NONE)
            flow.set_homogeneous(True)
            flow.set_min_children_per_line(5)
            flow.set_max_children_per_line(5)
            flow.set_column_spacing(8)
            flow.set_row_spacing(8)
            flow.set_valign(Gtk.Align.START)
            is_new = True

        top_paths = {a["path"] for a in top_apps.build_top_list(self.apps, self.cfg, self.counts)}
        self._first_item_btn = None
        self._item_buttons = []
        self._row_markers = []
        self._enter_badges = []

        for entry in entries:
            is_folder = entry["_kind"] == "folder"
            overlay = Gtk.Overlay()

            btn = Gtk.Button()
            btn.add_css_class("hud-grid-tile")
            if is_folder:
                btn.add_css_class("folder-tile")
            btn.set_has_frame(False)
            btn.connect("clicked", self._on_entry_clicked, entry)
            if self._first_item_btn is None:
                self._first_item_btn = btn
            self._item_buttons.append(btn)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            vbox.set_halign(Gtk.Align.CENTER)
            vbox.set_valign(Gtk.Align.CENTER)
            icon_name = entry.get("icon", "folder" if is_folder else "application-x-executable")
            vbox.append(_make_app_icon(icon_name, 46))

            cap = Gtk.Label(label=entry["name"], xalign=0.5)
            cap.add_css_class("hud-grid-caption")
            cap.set_max_width_chars(14)
            cap.set_ellipsize(3)
            cap.set_lines(2)
            cap.set_wrap(True)
            cap.set_justify(Gtk.Justification.CENTER)
            vbox.append(cap)

            if is_folder:
                cnt_lbl = Gtk.Label(label=f"{len(entry.get('items', []))} эл.", xalign=0.5)
                cnt_lbl.add_css_class("hud-folder-count")
                vbox.append(cnt_lbl)

            btn.set_child(vbox)
            overlay.set_child(btn)

            if self.edit_mode:
                act_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
                act_box.set_halign(Gtk.Align.END)
                act_box.set_valign(Gtk.Align.START)
                if is_folder:
                    eb = Gtk.Button.new_from_icon_name("document-edit-symbolic")
                    eb.add_css_class("hud-mini-action")
                    eb.set_tooltip_text("Изменить папку")
                    eb.connect("clicked", self._on_edit_folder_clicked, entry["id"])
                    act_box.append(eb)
                ab = self._make_entry_action_btn(entry, top_paths)
                if ab:
                    act_box.append(ab)
                overlay.add_overlay(act_box)

            key = self._entry_key(entry)
            self._key_widgets[key] = overlay
            self._attach_dnd(overlay, key, icon_name)
            flow.insert(overlay, -1)

        if is_new:
            self.scroll.set_child(flow)
        if not self.edit_mode and self._item_buttons:
            self._set_selected(min(self._selected_idx, len(self._item_buttons) - 1), scroll=False)

    def _render_list(self, entries: list[dict]) -> None:
        existing = self.scroll.get_child()
        if isinstance(existing, Gtk.Viewport):
            existing = existing.get_child()
        if isinstance(existing, Gtk.ListBox):
            listbox = existing
            while (c := listbox.get_first_child()) is not None:
                listbox.remove(c)
            is_new = False
        else:
            listbox = Gtk.ListBox()
            listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            is_new = True
        top_paths = {a["path"] for a in top_apps.build_top_list(self.apps, self.cfg, self.counts)}
        self._first_item_btn = None
        self._item_buttons = []
        self._row_markers = []
        self._enter_badges = []

        for idx, entry in enumerate(entries, start=1):
            is_folder = entry["_kind"] == "folder"
            icon_name = entry.get("icon", "folder" if is_folder else "application-x-executable")

            row = Gtk.ListBoxRow()
            row.set_activatable(False)
            row.set_selectable(False)

            btn = Gtk.Button()
            btn.add_css_class("hud-list-row")
            btn.set_has_frame(False)
            btn.connect("clicked", self._on_entry_clicked, entry)
            if self._first_item_btn is None:
                self._first_item_btn = btn
            self._item_buttons.append(btn)

            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            if self.edit_mode and self._can_drag():
                grip = Gtk.Label(label="⋮⋮", xalign=0.5)
                grip.add_css_class("hud-drag-grip")
                hbox.append(grip)
            elif not self.edit_mode:
                marker = Gtk.Label(label="·", xalign=0.5)
                marker.add_css_class("hud-row-marker")
                hbox.append(marker)
                self._row_markers.append(marker)

            hbox.append(_make_app_icon(icon_name, 28))

            name_lbl = Gtk.Label(label=entry["name"], xalign=0)
            name_lbl.set_hexpand(True)
            name_lbl.set_ellipsize(3)
            hbox.append(name_lbl)

            if not self.edit_mode:
                ent = Gtk.Label(label="↵", xalign=1)
                ent.add_css_class("hud-enter-badge")
                ent.set_visible(False)
                hbox.append(ent)
                self._enter_badges.append(ent)
                if 1 <= idx <= 9:
                    kbd = Gtk.Label(label=f"Ctrl+{idx}", xalign=1)
                    kbd.add_css_class("hud-kbd-badge")
                    hbox.append(kbd)

            if is_folder:
                fl = Gtk.Label(label=f"📁 {len(entry.get('items', []))}", xalign=1)
                fl.add_css_class("hud-folder-count")
                hbox.append(fl)
            else:
                freq = self._get_freq(entry)
                if self._tab_cfg()["sort"] == "freq" and freq > 0:
                    fl = Gtk.Label(label=f"{freq}×", xalign=1)
                    fl.add_css_class("hud-pos-badge")
                    hbox.append(fl)

            btn.set_child(hbox)
            outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            btn.set_hexpand(True)
            outer.append(btn)

            key = self._entry_key(entry)
            row._up_btn = None
            row._dn_btn = None
            row._entry_key = key

            if self.edit_mode:
                if is_folder:
                    eb = Gtk.Button.new_from_icon_name("document-edit-symbolic")
                    eb.add_css_class("hud-mini-action")
                    eb.set_tooltip_text("Изменить папку")
                    eb.connect("clicked", self._on_edit_folder_clicked, entry["id"])
                    outer.append(eb)
                if self._can_drag():
                    up_btn = Gtk.Button.new_from_icon_name("go-up-symbolic")
                    up_btn.add_css_class("hud-mini-action")
                    up_btn.set_sensitive(idx > 1)
                    up_btn.connect("clicked", self._on_move_rel, key, -1)
                    outer.append(up_btn)
                    row._up_btn = up_btn

                    dn_btn = Gtk.Button.new_from_icon_name("go-down-symbolic")
                    dn_btn.add_css_class("hud-mini-action")
                    dn_btn.set_sensitive(idx < len(entries))
                    dn_btn.connect("clicked", self._on_move_rel, key, 1)
                    outer.append(dn_btn)
                    row._dn_btn = dn_btn

                ab = self._make_entry_action_btn(entry, top_paths)
                if ab:
                    outer.append(ab)

            self._key_widgets[key] = row
            self._attach_dnd(outer, key, icon_name)
            row.set_child(outer)
            listbox.append(row)

        if is_new:
            self.scroll.set_child(listbox)
        if not self.edit_mode and self._item_buttons:
            self._set_selected(min(self._selected_idx, len(self._item_buttons) - 1), scroll=False)

    def _make_entry_action_btn(self, entry: dict, top_paths: set[str]) -> Gtk.Button | None:
        is_folder = entry["_kind"] == "folder"
        tab = self.ui["tab"]
        if is_folder:
            b = Gtk.Button.new_from_icon_name("window-close-symbolic")
            b.add_css_class("hud-mini-action")
            b.add_css_class("danger")
            b.set_tooltip_text("Удалить папку")
            b.connect("clicked", self._on_delete_folder, entry["id"])
            return b
        if self._active_folder_id:
            b = Gtk.Button.new_from_icon_name("window-close-symbolic")
            b.add_css_class("hud-mini-action")
            b.add_css_class("danger")
            b.set_tooltip_text("Убрать из папки")
            b.connect("clicked", self._on_remove_from_container, entry["id"])
            return b
        if tab == "top":
            b = Gtk.Button.new_from_icon_name("window-close-symbolic")
            b.add_css_class("hud-mini-action")
            b.add_css_class("danger")
            b.set_tooltip_text("Убрать из TOP")
            b.connect("clicked", self._on_remove_top_app, entry["id"])
            return b
        if self._is_custom_tab(tab):
            b = Gtk.Button.new_from_icon_name("window-close-symbolic")
            b.add_css_class("hud-mini-action")
            b.add_css_class("danger")
            b.set_tooltip_text("Убрать из вкладки")
            b.connect("clicked", self._on_remove_from_container, entry["id"])
            return b
        if tab == "hidden":
            b = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
            b.add_css_class("hud-mini-action")
            b.set_tooltip_text("Вернуть в TOP")
            b.connect("clicked", self._on_unhide_app, entry["id"])
            return b
        # all
        if entry["path"] in top_paths:
            b = Gtk.Button.new_from_icon_name("window-close-symbolic")
            b.add_css_class("hud-mini-action")
            b.add_css_class("danger")
            b.set_tooltip_text("Убрать из TOP")
            b.connect("clicked", self._on_remove_top_app, entry["id"])
            return b
        b = Gtk.Button.new_from_icon_name("list-add-symbolic")
        b.add_css_class("hud-mini-action")
        b.set_tooltip_text("Добавить в TOP")
        b.connect("clicked", self._on_add_app_to_top, entry["id"])
        return b

    def _on_entry_clicked(self, _btn, entry: dict) -> None:
        if entry["_kind"] == "folder":
            self._open_folder(entry["id"])
            return
        if self.edit_mode:
            return
        self._launch(entry)

    def _launch(self, app: dict) -> None:
        top_apps.launch_app(app)
        self.hide_or_quit()

    # ---- Drag-and-drop ----
    def _on_drag_prepare(self, _src, _x, _y, key: str):
        self._drag_src_key = key
        self._drag_kind = "item"
        return Gdk.ContentProvider.new_for_value(key)

    def _on_drag_begin(self, src, _drag, icon_name: str):
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        if icon_name and theme.has_icon(icon_name):
            paint = theme.lookup_icon(icon_name, None, 40, 1, Gtk.TextDirection.NONE, Gtk.IconLookupFlags.FORCE_REGULAR)
            src.set_icon(paint, 20, 20)

    def _stop_autoscroll(self) -> None:
        self._autoscroll_vel = 0.0
        if self._autoscroll_id:
            try:
                GLib.source_remove(self._autoscroll_id)
            except Exception:
                pass
            self._autoscroll_id = 0

    def _autoscroll_tick(self) -> bool:
        if self._drag_kind != "item" or self._autoscroll_vel == 0.0:
            self._autoscroll_id = 0
            return False
        adj = self.scroll.get_vadjustment()
        max_v = max(0.0, adj.get_upper() - adj.get_page_size())
        new_v = min(max(0.0, adj.get_value() + self._autoscroll_vel), max_v)
        adj.set_value(new_v)
        return True

    def _on_scroll_drag_motion(self, _ctl, _x: float, y: float) -> None:
        if self._drag_kind != "item":
            self._stop_autoscroll()
            return
        vel = compute_autoscroll_velocity(y, float(self.scroll.get_height()))
        if abs(vel) >= 1.0:
            self._autoscroll_vel = vel
            if not self._autoscroll_id:
                self._autoscroll_id = GLib.timeout_add(16, self._autoscroll_tick)
        else:
            self._stop_autoscroll()

    def _on_drag_end(self, _src, _drag, _delete):
        self._stop_autoscroll()
        self._drag_src_key = None
        self._drag_kind = None

    def _on_drop_motion(self, _target, _x, _y, widget: Gtk.Widget, expect_kind: str = "item"):
        if self._drag_kind is not None and self._drag_kind != expect_kind:
            return Gdk.DragAction(0)
        widget.add_css_class("hud-drop-active")
        return Gdk.DragAction.MOVE

    def _on_drop_leave(self, _target, widget: Gtk.Widget):
        widget.remove_css_class("hud-drop-active")

    def _reorder_list_row_inplace(self, src_key: str, target_visible_idx: int) -> bool:
        """Переставляет Gtk.ListBoxRow на месте без пересоздания списка — ноль лага и прыжков скролла."""
        listbox = self.scroll.get_child()
        if isinstance(listbox, Gtk.Viewport):
            listbox = listbox.get_child()
        if not isinstance(listbox, Gtk.ListBox):
            return False
        row = self._key_widgets.get(src_key)
        if not isinstance(row, Gtk.ListBoxRow) or row.get_parent() is not listbox:
            return False
        listbox.remove(row)
        listbox.insert(row, target_visible_idx)
        n = 0
        rows = []
        while (r := listbox.get_row_at_index(n)) is not None:
            rows.append(r)
            n += 1
        for i, r in enumerate(rows):
            up_b = getattr(r, "_up_btn", None)
            dn_b = getattr(r, "_dn_btn", None)
            if up_b is not None:
                up_b.set_sensitive(i > 0)
            if dn_b is not None:
                dn_b.set_sensitive(i < n - 1)
        self._visible_entries = self._compute_entries()
        self._scroll_to_widget(row)
        return True

    def _on_drop(self, _target, value, _x, _y, dst_key: str, widget: Gtk.Widget):
        self._stop_autoscroll()
        widget.remove_css_class("hud-drop-active")
        src_key = str(value) if value else self._drag_src_key
        if not src_key or src_key.startswith("tab:") or src_key == dst_key:
            return False
        raw_list = self._current_container_list()
        if raw_list is None:
            return False
        keys = [self._entry_key(x) for x in raw_list]
        if src_key not in keys or dst_key not in keys:
            return False
        src_idx = keys.index(src_key)
        dst_idx = keys.index(dst_key)
        item = raw_list.pop(src_idx)
        raw_list.insert(dst_idx, item)
        self._save_all()
        if self._tab_cfg()["view"] == "list":
            vis_entries = self._compute_entries()
            vis_keys = [self._entry_key(e) for e in vis_entries]
            if src_key in vis_keys and self._reorder_list_row_inplace(src_key, vis_keys.index(src_key)):
                return True
        self._render(preserve_scroll=True, keep_visible_key=src_key)
        return True

    def _on_move_rel(self, _btn, key: str, delta: int) -> None:
        raw_list = self._current_container_list()
        if raw_list is None:
            return
        if move_item_relative(raw_list, key, delta, set(self.apps.keys())):
            self._save_all()
            if self._tab_cfg()["view"] == "list":
                vis_entries = self._compute_entries()
                vis_keys = [self._entry_key(e) for e in vis_entries]
                if key in vis_keys and self._reorder_list_row_inplace(key, vis_keys.index(key)):
                    return
            self._render(preserve_scroll=True, keep_visible_key=key)

    # ---- Операции с приложениями ----
    def _on_add_app_to_top(self, _btn, did: str) -> None:
        app = self.apps.get(did)
        if not app:
            return
        raw_list = self._ensure_top_items()
        if did not in [x for x in raw_list if isinstance(x, str)]:
            raw_list.append(did)
        self.cfg["hidden"] = [x for x in self.cfg.get("hidden", []) if x not in (did, app["file_name"])]
        self._save_all()
        self._toast(f"Добавлено в TOP: {app['name']}")
        self._render(preserve_scroll=True)

    def _on_remove_top_app(self, _btn, did: str) -> None:
        app = self.apps.get(did)
        if not app:
            return
        if self.ui["top_items"] is not None:
            self.ui["top_items"] = [
                x for x in self.ui["top_items"]
                if not (isinstance(x, str) and x in (did, app["file_name"]))
            ]
        self.cfg["pinned"] = [x for x in self.cfg.get("pinned", []) if x not in (did, app["file_name"])]
        if did not in self.cfg["hidden"]:
            self.cfg["hidden"].append(did)
        if app["file_name"] not in self.cfg["hidden"]:
            self.cfg["hidden"].append(app["file_name"])
        top_apps.save_config(self.cfg)
        _save_ui_state(self.ui)
        self._toast(f"Скрыто: {app['name']}")
        self._render(preserve_scroll=True)

    def _on_remove_from_container(self, _btn, did: str) -> None:
        raw_list = self._current_container_list()
        if raw_list is None:
            return
        app = self.apps.get(did)
        names = {did} | ({app["file_name"]} if app else set())
        raw_list[:] = [x for x in raw_list if not (isinstance(x, str) and x in names)]
        self._save_all()
        if app:
            self._toast(f"Убрано: {app['name']}")
        self._render(preserve_scroll=True)

    def _on_unhide_app(self, _btn, did: str) -> None:
        app = self.apps.get(did)
        if not app:
            return
        unhide_app_in_state(did, app["file_name"], self.cfg, self.ui)
        self._save_all()
        top_apps.save_config(self.cfg)
        self._toast(f"Возвращено: {app['name']}")
        self._render(preserve_scroll=True)

    def _on_restore_all_hidden(self, _btn) -> None:
        self.cfg["hidden"] = []
        top_apps.save_config(self.cfg)
        self._toast("Все скрытые приложения возвращены")
        self._render()

    def _on_reset_order(self, _btn) -> None:
        self.ui["top_items"] = None
        self.cfg["pinned"] = []
        top_apps.save_config(self.cfg)
        _save_ui_state(self.ui)
        self._toast("TOP сброшен на автосортировку")
        self._render()

    # ---- Диалоги вкладок, папок и добавления ----
    def _make_modal(self, title: str, width: int = 400, height: int = -1) -> tuple[Gtk.Window, Gtk.Box]:
        win = Gtk.Window(title=title, transient_for=self, modal=True)
        win.set_default_size(width, height)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class("hud-dialog-box")
        win.set_child(box)

        k = Gtk.EventControllerKey()
        k.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        k.connect("key-pressed", lambda _c, kv, _kc, _s: (win.close() or True) if kv == Gdk.KEY_Escape else False)
        win.add_controller(k)
        return win, box

    def _on_create_custom_tab(self, _btn) -> None:
        win, box = self._make_modal("Новая вкладка", 360)
        entry = Gtk.Entry()
        entry.set_placeholder_text("Например: Игры, Учёба, Работа…")
        box.append(Gtk.Label(label="Название вкладки:", xalign=0))
        box.append(entry)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cancel_b = Gtk.Button(label="Отмена")
        cancel_b.connect("clicked", lambda _b: win.close())
        ok_b = Gtk.Button(label="Создать")
        ok_b.add_css_class("suggested-action")

        def _commit(*_a):
            name = entry.get_text().strip()
            if not name:
                return
            tid = _new_id("tab")
            self.ui["custom_tabs"].append({"id": tid, "name": name, "items": []})
            self.ui["tabs"][tid] = {"view": "grid", "sort": "manual"}
            order = self._ensure_tab_order()
            if tid not in order:
                order.append(tid)
            self.ui["tab"] = tid
            self._active_folder_id = None
            _save_ui_state(self.ui)
            self._rebuild_tabs()
            self._sync_controls()
            self._render()
            win.close()

        ok_b.connect("clicked", _commit)
        entry.connect("activate", _commit)
        btns.append(cancel_b)
        btns.append(ok_b)
        box.append(btns)
        win.present()
        entry.grab_focus()

    def _on_rename_custom_tab(self, _btn) -> None:
        ct = self._get_custom_tab()
        if not ct:
            return
        win, box = self._make_modal("Переименовать вкладку", 360)
        entry = Gtk.Entry()
        entry.set_text(ct["name"])
        box.append(Gtk.Label(label="Новое название:", xalign=0))
        box.append(entry)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cancel_b = Gtk.Button(label="Отмена")
        cancel_b.connect("clicked", lambda _b: win.close())
        ok_b = Gtk.Button(label="Сохранить")
        ok_b.add_css_class("suggested-action")

        def _commit(*_a):
            name = entry.get_text().strip()
            if not name:
                return
            ct["name"] = name
            _save_ui_state(self.ui)
            self._rebuild_tabs()
            self._render()
            win.close()

        ok_b.connect("clicked", _commit)
        entry.connect("activate", _commit)
        btns.append(cancel_b)
        btns.append(ok_b)
        box.append(btns)
        win.present()
        entry.grab_focus()

    def _on_delete_custom_tab(self, _btn) -> None:
        ct = self._get_custom_tab()
        if not ct:
            return
        tid = ct["id"]
        self.ui["custom_tabs"] = [t for t in self.ui["custom_tabs"] if t["id"] != tid]
        self.ui["tabs"].pop(tid, None)
        if isinstance(self.ui.get("tab_order"), list):
            self.ui["tab_order"] = [x for x in self.ui["tab_order"] if x != tid]
        self.ui["tab"] = "top"
        self._active_folder_id = None
        _save_ui_state(self.ui)
        self._rebuild_tabs()
        self._sync_controls()
        self._render()
        self._toast(f"Вкладка «{ct['name']}» удалена")

    def _open_folder_dialog(self, folder: dict | None = None) -> None:
        is_edit = folder is not None
        win, box = self._make_modal("Изменить папку" if is_edit else "Новая папка", 440)

        name_entry = Gtk.Entry()
        name_entry.set_placeholder_text("Например: Игры, Связь, Код…")
        if is_edit:
            name_entry.set_text(folder["name"])
        box.append(Gtk.Label(label="Название папки:", xalign=0))
        box.append(name_entry)

        icon_entry = Gtk.Entry()
        icon_entry.set_placeholder_text("Имя системной иконки")
        icon_entry.set_text(folder.get("icon", "folder") if is_edit else "folder")
        box.append(Gtk.Label(label="Иконка (выберите или введите имя):", xalign=0))
        box.append(icon_entry)

        grid = Gtk.FlowBox()
        grid.set_selection_mode(Gtk.SelectionMode.NONE)
        grid.set_max_children_per_line(6)
        grid.set_column_spacing(6)
        grid.set_row_spacing(6)
        for ic in FOLDER_ICONS:
            ib = Gtk.Button()
            ib.set_child(_make_app_icon(ic, 28))
            ib.set_tooltip_text(ic)
            ib.connect("clicked", lambda _b, name=ic: icon_entry.set_text(name))
            grid.insert(ib, -1)
        box.append(grid)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cancel_b = Gtk.Button(label="Отмена")
        cancel_b.connect("clicked", lambda _b: win.close())
        ok_b = Gtk.Button(label="Сохранить" if is_edit else "Создать")
        ok_b.add_css_class("suggested-action")

        def _commit(*_a):
            name = name_entry.get_text().strip()
            icon = icon_entry.get_text().strip() or "folder"
            if not name:
                return
            if is_edit:
                folder["name"] = name
                folder["icon"] = icon
            else:
                raw_list = self._current_container_list()
                if raw_list is not None:
                    raw_list.insert(0, {
                        "type": "folder",
                        "id": _new_id("fld"),
                        "name": name,
                        "icon": icon,
                        "items": [],
                    })
            self._save_all()
            self._render(preserve_scroll=True)
            win.close()

        ok_b.connect("clicked", _commit)
        name_entry.connect("activate", _commit)
        btns.append(cancel_b)
        btns.append(ok_b)
        box.append(btns)
        win.present()
        name_entry.grab_focus()

    def _on_create_folder(self, _btn) -> None:
        self._open_folder_dialog(None)

    def _on_edit_folder_clicked(self, _btn, folder_id: str) -> None:
        raw_list = self._current_container_list()
        if raw_list is None:
            return
        folder = next((x for x in raw_list if isinstance(x, dict) and x.get("id") == folder_id), None)
        if folder:
            self._open_folder_dialog(folder)

    def _on_edit_active_folder(self, _btn) -> None:
        folder = self._get_active_folder()
        if folder:
            self._open_folder_dialog(folder)

    def _on_delete_folder(self, _btn, folder_id: str) -> None:
        raw_list = self._current_container_list()
        if raw_list is None:
            return
        raw_list[:] = [x for x in raw_list if not (isinstance(x, dict) and x.get("id") == folder_id)]
        if self._active_folder_id == folder_id:
            self._active_folder_id = None
        self._save_all()
        self._render(preserve_scroll=True)
        self._toast("Папка удалена")

    def _on_pick_add_app(self, _btn) -> None:
        target_list = self._current_container_list()
        if target_list is None:
            return
        win, box = self._make_modal("Добавить приложение", 440, 480)
        se = Gtk.SearchEntry()
        se.set_placeholder_text("Поиск приложения…")
        box.append(se)

        sc = Gtk.ScrolledWindow()
        sc.set_vexpand(True)
        lb = Gtk.ListBox()
        lb.set_selection_mode(Gtk.SelectionMode.NONE)
        sc.set_child(lb)
        box.append(sc)

        def _populate():
            while (c := lb.get_first_child()) is not None:
                lb.remove(c)
            q = se.get_text().strip().lower()
            existing = {x for x in target_list if isinstance(x, str)}
            for a in self.all_sorted:
                if a["file_name"] in top_apps.AUTO_IGNORE or a["id"] in existing:
                    continue
                if q and q not in a["name"].lower() and q not in a["id"].lower():
                    continue
                row = Gtk.ListBoxRow()
                hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                hb.set_margin_top(4)
                hb.set_margin_bottom(4)
                hb.set_margin_start(6)
                hb.set_margin_end(6)
                hb.append(_make_app_icon(a["icon"], 24))
                lbl = Gtk.Label(label=a["name"], xalign=0)
                lbl.set_hexpand(True)
                lbl.set_ellipsize(3)
                hb.append(lbl)
                ab = Gtk.Button.new_from_icon_name("list-add-symbolic")
                ab.add_css_class("hud-mini-action")

                def _add(_b, row_w=row, did=a["id"], name=a["name"], fname=a["file_name"]):
                    if did not in target_list:
                        target_list.append(did)
                    if self.ui["tab"] == "top" and not self._active_folder_id:
                        self.cfg["hidden"] = [x for x in self.cfg.get("hidden", []) if x not in (did, fname)]
                    self._save_all()
                    self._render(preserve_scroll=True)
                    # Удаляем только эту строку, чтобы позиция прокрутки не сбрасывалась
                    adj = sc.get_vadjustment()
                    saved_pos = adj.get_value()
                    lb.remove(row_w)
                    GLib.idle_add(lambda v=saved_pos: adj.set_value(min(v, max(0.0, adj.get_upper() - adj.get_page_size()))) or False)
                    self._toast(f"Добавлено: {name}")

                ab.connect("clicked", _add)
                hb.append(ab)
                row.set_child(hb)
                lb.append(row)

        se.connect("search-changed", lambda _e: _populate())
        _populate()

        close_b = Gtk.Button(label="Готово", halign=Gtk.Align.END)
        close_b.connect("clicked", lambda _b: win.close())
        box.append(close_b)
        win.present()
        se.grab_focus()

    def _on_add_file(self, _btn) -> None:
        dlg = Gtk.FileDialog(title="Выберите приложение (бинарник, AppImage или .desktop)")

        def _done(d, res):
            try:
                f = d.open_finish(res)
                if not f or not f.get_path():
                    return
                ok, did, msg = top_apps.register_custom_app_path(f.get_path())
                self._toast(msg)
                if ok and did:
                    self.apps = top_apps.scan_desktop_apps()
                    self.all_sorted = top_apps.unique_sorted_apps(self.apps)
                    raw_list = self._current_container_list()
                    if raw_list is not None and did not in raw_list:
                        raw_list.insert(0, did)
                    self._save_all()
                    self._render()
            except Exception:
                pass

        dlg.open(self, None, _done)


class HudLauncherApp(Adw.Application):
    def __init__(self, daemon_mode: bool = False):
        super().__init__(
            application_id="dev.rofi.hud_launcher",
            flags=Gio.ApplicationFlags.NON_UNIQUE,
        )
        self.daemon_mode = daemon_mode
        self.win: HudLauncherWindow | None = None
        self._css_provider: Gtk.CssProvider | None = None
        self._css_mtime = 0
        self._ipc_sock: socket.socket | None = None
        self._ipc_watch_id = 0

    def _reload_css_if_needed(self) -> None:
        if self._css_provider is None:
            return
        try:
            mt = THEME_COLORS_PATH.stat().st_mtime_ns
        except OSError:
            mt = 0
        if mt != self._css_mtime or self._css_mtime == 0:
            self._css_mtime = mt or -1
            self._css_provider.load_from_data(_build_css().encode("utf-8"))

    def _shutdown_daemon(self, *_args) -> bool:
        if self._ipc_watch_id:
            GLib.source_remove(self._ipc_watch_id)
            self._ipc_watch_id = 0
        if self._ipc_sock is not None:
            try:
                self._ipc_sock.close()
            except OSError:
                pass
            self._ipc_sock = None
        try:
            if os.path.exists(SOCK_PATH):
                os.unlink(SOCK_PATH)
        except OSError:
            pass
        if self.daemon_mode:
            self.release()
        self.quit()
        return False

    def _on_ipc_accept(self, _fd, _cond) -> bool:
        if self._ipc_sock is None:
            return False
        try:
            conn, _ = self._ipc_sock.accept()
        except OSError:
            return True
        try:
            conn.settimeout(0.2)
            raw = conn.recv(64).decode("utf-8", errors="ignore").strip().lower()
            try:
                conn.sendall(b"ok\n")
            except OSError:
                pass
        except OSError:
            raw = ""
        finally:
            try:
                conn.close()
            except OSError:
                pass

        if raw == "quit":
            self._shutdown_daemon()
            return False

        if self.win is None:
            self.win = HudLauncherWindow(self, daemon_mode=True)
        if self.win.get_visible():
            self.win.hide_launcher()
        else:
            self._reload_css_if_needed()
            self.win.prepare_show()
        return True

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.PREFER_DARK)
        self._css_provider = Gtk.CssProvider()
        self._reload_css_if_needed()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self._css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )
        if self.daemon_mode:
            self.hold()
            try:
                if os.path.exists(SOCK_PATH):
                    os.unlink(SOCK_PATH)
            except OSError:
                pass
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(SOCK_PATH)
            os.chmod(SOCK_PATH, 0o600)
            srv.listen(8)
            srv.setblocking(False)
            self._ipc_sock = srv
            self._ipc_watch_id = GLib.io_add_watch(
                srv.fileno(), GLib.IOCondition.IN, self._on_ipc_accept
            )
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._shutdown_daemon)
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._shutdown_daemon)
            self.win = HudLauncherWindow(self, daemon_mode=True)

    def do_activate(self):
        if self.daemon_mode:
            return
        win = self.props.active_window
        if not win:
            win = HudLauncherWindow(self, daemon_mode=False)
        win.present()


def main() -> int:
    argv = sys.argv[1:]
    daemon_mode = "--daemon" in argv
    if "--quit" in argv:
        return 0
    if daemon_mode:
        lock_path = os.path.join(
            os.environ.get("XDG_RUNTIME_DIR") or _RUNTIME_FALLBACK,
            "rofi-hud-launcher-daemon.lock",
        )
        lock_fd = open(lock_path, "w", encoding="utf-8")
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_fd.close()
            return 0
        try:
            app = HudLauncherApp(daemon_mode=True)
            return app.run([sys.argv[0]])
        finally:
            try:
                if os.path.exists(SOCK_PATH):
                    os.unlink(SOCK_PATH)
            except OSError:
                pass
            lock_fd.close()

    if _check_toggle_running():
        return 0
    _write_pid()
    try:
        app = HudLauncherApp(daemon_mode=False)
        return app.run([sys.argv[0]])
    finally:
        _cleanup_pid()


if __name__ == "__main__":
    raise SystemExit(main())
