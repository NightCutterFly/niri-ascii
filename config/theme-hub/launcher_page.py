#!/usr/bin/env python3
"""
Вкладка «Лаунчер» (Оформление -> Лаунчер) в Центре настроек (Theme Hub).

Позволяет выбирать между:
  - HUD Launcher (GTK4 + Libadwaita + gtk4-layer-shell);
  - Rofi с темой активного макета Theme Hub (launcher-active.rasi);
  - любым встроенным пресетом Rofi (type-1..7 / style-*.rasi);
  - пользовательскими конфигами .rasi или исполняемыми скриптами (.sh / .py),
    загружаемыми в ~/.config/rofi/custom/.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess

HOME = Path.home()
CFG = HOME / ".config"
ROFI_DIR = CFG / "rofi"
LAUNCHER_MODE_PATH = ROFI_DIR / "launcher-mode.json"
ROFI_LAUNCHERS_DIR = ROFI_DIR / "launchers"
ROFI_CUSTOM_DIR = ROFI_DIR / "custom"
STATE_PATH = CFG / "theme-hub" / "state.json"
LAUNCHER_DISPATCHER = ROFI_LAUNCHERS_DIR / "type-7" / "launcher.sh"
HUD_LAUNCHER_SCRIPT = ROFI_DIR / "scripts" / "hud-launcher.py"

VALID_MODES = ("hud", "rofi-theme", "rofi-preset", "custom-rasi", "custom-script")
ALLOWED_CUSTOM_EXTS = (".rasi", ".sh", ".py")


def _nat_key(text: str) -> list:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def list_rofi_presets(launchers_dir: Path | None = None) -> dict[str, list[str]]:
    """Возвращает {type_dir: [style-1.rasi, style-2.rasi, ...]} в естественном порядке."""
    base = launchers_dir if launchers_dir is not None else ROFI_LAUNCHERS_DIR
    result: dict[str, list[str]] = {}
    if not base.is_dir():
        return result
    for sub in sorted(base.iterdir(), key=lambda p: _nat_key(p.name)):
        if not sub.is_dir() or not sub.name.startswith("type-"):
            continue
        styles = sorted(
            (p.name for p in sub.iterdir() if p.is_file() and p.suffix == ".rasi"),
            key=_nat_key,
        )
        if styles:
            result[sub.name] = styles
    return result


def list_custom_launchers(custom_dir: Path | None = None) -> list[dict]:
    """Возвращает список загруженных пользователем файлов (.rasi, .sh, .py)."""
    base = custom_dir if custom_dir is not None else ROFI_CUSTOM_DIR
    items: list[dict] = []
    if not base.is_dir():
        return items
    for p in sorted(base.iterdir(), key=lambda x: _nat_key(x.name)):
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext not in ALLOWED_CUSTOM_EXTS:
            continue
        kind = "custom-rasi" if ext == ".rasi" else "custom-script"
        items.append({"name": p.name, "kind": kind, "path": str(p)})
    return items


def _rasi_braces_balanced(text: str) -> bool:
    """Проверяет баланс фигурных скобок в .rasi, игнорируя /* */ и // комментарии и строки."""
    depth = 0
    i = 0
    n = len(text)
    in_str = ""
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = ""
            i += 1
            continue
        if ch == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                return False
            i = end + 2
            continue
        if ch == "/" and nxt == "/":
            end = text.find("\n", i + 2)
            if end == -1:
                break
            i = end + 1
            continue
        if ch in ('"', "'"):
            in_str = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0 and not in_str


def _sanitize_custom_filename(raw_name: str) -> str:
    base = Path(raw_name).name
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(base).stem).strip("-.")
    ext = Path(base).suffix.lower()
    if not stem:
        stem = "custom-launcher"
    return f"{stem}{ext}"


def import_custom_launcher(src: Path, custom_dir: Path | None = None) -> tuple[bool, str, dict | None]:
    """Копирует пользовательский .rasi/.sh/.py в ~/.config/rofi/custom/ с валидацией."""
    if not src.is_file():
        return False, "Файл не найден", None
    ext = src.suffix.lower()
    if ext not in ALLOWED_CUSTOM_EXTS:
        return False, "Поддерживаются только файлы .rasi, .sh и .py", None
    if ext == ".rasi":
        try:
            content = src.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return False, f"Не удалось прочитать .rasi: {exc}", None
        if not _rasi_braces_balanced(content):
            return False, "В файле .rasi нарушен баланс фигурных скобок или комментариев", None

    base = custom_dir if custom_dir is not None else ROFI_CUSTOM_DIR
    base.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_custom_filename(src.name)
    dst = base / safe_name
    if dst.exists() and dst.resolve() != src.resolve():
        stem = Path(safe_name).stem
        idx = 2
        while (base / f"{stem}-{idx}{ext}").exists():
            idx += 1
        safe_name = f"{stem}-{idx}{ext}"
        dst = base / safe_name

    try:
        shutil.copy2(src, dst)
        os.chmod(dst, 0o644 if ext == ".rasi" else 0o755)
    except OSError as exc:
        return False, f"Ошибка копирования: {exc}", None

    kind = "custom-rasi" if ext == ".rasi" else "custom-script"
    return True, "OK", {"name": safe_name, "kind": kind, "path": str(dst)}


def delete_custom_launcher(name: str, custom_dir: Path | None = None) -> bool:
    """Безопасно удаляет пользовательский файл строго внутри custom_dir."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return False
    base = (custom_dir if custom_dir is not None else ROFI_CUSTOM_DIR).resolve()
    target = (base / name).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return False
    if not target.is_file():
        return False
    try:
        target.unlink()
        return True
    except OSError:
        return False


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_launcher_config(mode_path: Path | None = None) -> dict:
    p = mode_path if mode_path is not None else LAUNCHER_MODE_PATH
    cfg = {"mode": "hud", "preset": "type-7/style-1.rasi", "custom_file": ""}
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                if d.get("mode") in VALID_MODES:
                    cfg["mode"] = d["mode"]
                if isinstance(d.get("preset"), str) and d["preset"].strip():
                    cfg["preset"] = d["preset"].strip()
                if isinstance(d.get("custom_file"), str):
                    cfg["custom_file"] = d["custom_file"].strip()
        except Exception:
            pass
    return cfg


def save_launcher_config(
    mode: str,
    preset: str = "",
    custom_file: str = "",
    mode_path: Path | None = None,
    state_path: Path | None = None,
) -> dict:
    clean_mode = mode if mode in VALID_MODES else "hud"
    clean_preset = str(preset or "type-7/style-1.rasi").strip()
    if ".." in clean_preset or clean_preset.startswith("/"):
        clean_preset = "type-7/style-1.rasi"
    clean_custom = Path(str(custom_file or "")).name if custom_file else ""
    cfg = {"mode": clean_mode, "preset": clean_preset, "custom_file": clean_custom}
    _atomic_write_json(mode_path if mode_path is not None else LAUNCHER_MODE_PATH, cfg)

    sp = state_path if state_path is not None else STATE_PATH
    if sp.is_file():
        try:
            st = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(st, dict):
                st["launcher_mode"] = clean_mode
                st["launcher_rofi_preset"] = clean_preset
                st["launcher_custom_file"] = clean_custom
                _atomic_write_json(sp, st)
        except Exception:
            pass
    return cfg


def manage_hud_daemon(active_mode: str) -> None:
    """Запускает демон HUD Launcher при выборе mode='hud' или останавливает его для экономии RAM."""
    if not HUD_LAUNCHER_SCRIPT.is_file():
        return
    try:
        if active_mode == "hud":
            subprocess.Popen(
                [str(HUD_LAUNCHER_SCRIPT), "--daemon"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
        else:
            subprocess.Popen(
                [str(HUD_LAUNCHER_SCRIPT), "--quit"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
    except OSError:
        pass


def build_launcher_page(win):
    """Строит страницу «Лаунчер» (GTK4 + Libadwaita)."""
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gio, Gtk
    import system_pages as sys_pages

    page = Adw.PreferencesPage(title="Лаунчер", icon_name="system-search-symbolic")
    cur_cfg = load_launcher_config()
    updating = [False]

    # 1. Режим лаунчера
    mode_group = Adw.PreferencesGroup(
        title="Активный лаунчер",
        description="Определяет, что открывается по Mod+D и кнопке поиска (лупа) в панели Eww",
    )
    page.add(mode_group)

    mode_options = [
        ("hud", "HUD Launcher (GTK4 · вкладки и папки)"),
        ("rofi-theme", "Rofi — тема активного макета Theme Hub"),
        ("rofi-preset", "Rofi — встроенный пресет (type-1..7)"),
        ("custom", "Пользовательский конфиг / скрипт"),
    ]
    mode_row = Adw.ComboRow(title="Режим лаунчера")
    mode_row.set_model(Gtk.StringList.new([lbl for _, lbl in mode_options]))

    cur_ui_mode = "custom" if cur_cfg["mode"] in ("custom-rasi", "custom-script") else cur_cfg["mode"]
    mode_row.set_selected(next((i for i, (k, _) in enumerate(mode_options) if k == cur_ui_mode), 0))
    mode_group.add(mode_row)

    test_row = Adw.ActionRow(
        title="Проверить лаунчер",
        subtitle="Открывает выбранный лаунчер прямо сейчас для предпросмотра",
    )
    test_btn = Gtk.Button(label="Открыть сейчас", valign=Gtk.Align.CENTER)
    test_btn.add_css_class("suggested-action")
    test_btn.connect("clicked", lambda *_: sys_pages.spawn_bg([str(LAUNCHER_DISPATCHER)]))
    test_row.add_suffix(test_btn)
    mode_group.add(test_row)

    # 2. Встроенные пресеты Rofi
    presets = list_rofi_presets()
    type_names = list(presets.keys()) or ["type-7"]

    preset_group = Adw.PreferencesGroup(
        title="Встроенные пресеты Rofi",
        description="Выберите готовую раскладку и стиль из коллекции config/rofi/launchers",
    )
    page.add(preset_group)

    type_row = Adw.ComboRow(title="Тип раскладки")
    type_row.set_model(Gtk.StringList.new(type_names))
    style_row = Adw.ComboRow(title="Стиль оформления")

    cur_preset_type, cur_preset_style = "type-7", "style-1.rasi"
    if "/" in cur_cfg["preset"]:
        p_t, p_s = cur_cfg["preset"].split("/", 1)
        if p_t in presets:
            cur_preset_type = p_t
            if p_s in presets[p_t]:
                cur_preset_style = p_s

    def _fill_styles(type_name: str, select_style: str = ""):
        styles = presets.get(type_name, ["style-1.rasi"])
        style_row.set_model(Gtk.StringList.new([s.replace(".rasi", "") for s in styles]))
        idx = styles.index(select_style) if select_style in styles else 0
        style_row.set_selected(idx)

    updating[0] = True
    t_idx = type_names.index(cur_preset_type) if cur_preset_type in type_names else 0
    type_row.set_selected(t_idx)
    _fill_styles(type_names[t_idx], cur_preset_style)
    updating[0] = False

    def _on_type_changed(*_):
        if updating[0]:
            return
        idx = type_row.get_selected()
        if 0 <= idx < len(type_names):
            _fill_styles(type_names[idx])

    type_row.connect("notify::selected", _on_type_changed)
    preset_group.add(type_row)
    preset_group.add(style_row)

    apply_preset_row = Adw.ActionRow(
        title="Активировать выбранный пресет",
        subtitle="Переключит режим на «Rofi — встроенный пресет»",
    )
    apply_preset_btn = Gtk.Button(label="Применить пресет", valign=Gtk.Align.CENTER)
    apply_preset_btn.add_css_class("suggested-action")
    apply_preset_row.add_suffix(apply_preset_btn)
    preset_group.add(apply_preset_row)

    # 3. Пользовательские конфиги
    custom_group = Adw.PreferencesGroup(
        title="Свои конфиги Rofi и сторонние лаунчеры",
        description="Загрузите собственный файл .rasi или исполняемый скрипт (.sh / .py) в ~/.config/rofi/custom",
    )
    page.add(custom_group)

    upload_row = Adw.ActionRow(
        title="Загрузить свой лаунчер",
        subtitle="Поддерживаются .rasi (темы Rofi), .sh и .py (сторонние скрипты)",
    )
    upload_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
    add_btn = Gtk.Button(label="+ Загрузить")
    add_btn.add_css_class("suggested-action")
    open_dir_btn = Gtk.Button(label="Открыть папку")
    open_dir_btn.connect("clicked", lambda *_: sys_pages.open_directory(ROFI_CUSTOM_DIR))
    upload_btns.append(add_btn)
    upload_btns.append(open_dir_btn)
    upload_row.add_suffix(upload_btns)
    custom_group.add(upload_row)

    custom_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    custom_list_box.set_margin_top(6)
    custom_group.add(custom_list_box)

    def _sync_sensitivity():
        idx = mode_row.get_selected()
        sel_key = mode_options[idx][0] if 0 <= idx < len(mode_options) else "hud"
        preset_group.set_sensitive(bool(presets))
        apply_preset_btn.set_label("Активен" if sel_key == "rofi-preset" else "Применить пресет")

    def _activate_config(mode: str, preset: str = "", custom_file: str = "", toast_msg: str = ""):
        nonlocal cur_cfg
        cur_cfg = save_launcher_config(
            mode=mode,
            preset=preset or cur_cfg["preset"],
            custom_file=custom_file if mode in ("custom-rasi", "custom-script") else cur_cfg["custom_file"],
        )
        win.state["launcher_mode"] = cur_cfg["mode"]
        win.state["launcher_rofi_preset"] = cur_cfg["preset"]
        win.state["launcher_custom_file"] = cur_cfg["custom_file"]
        manage_hud_daemon(cur_cfg["mode"])
        updating[0] = True
        ui_m = "custom" if cur_cfg["mode"] in ("custom-rasi", "custom-script") else cur_cfg["mode"]
        mode_row.set_selected(next((i for i, (k, _) in enumerate(mode_options) if k == ui_m), 0))
        updating[0] = False
        _sync_sensitivity()
        _refresh_custom_list()
        if toast_msg:
            win.show_toast(toast_msg)

    def _on_apply_preset(*_):
        t_i = type_row.get_selected()
        s_i = style_row.get_selected()
        if not (0 <= t_i < len(type_names)):
            return
        tn = type_names[t_i]
        styles = presets.get(tn, [])
        if not (0 <= s_i < len(styles)):
            return
        preset_rel = f"{tn}/{styles[s_i]}"
        _activate_config("rofi-preset", preset=preset_rel, toast_msg=f"Пресет Rofi: {preset_rel}")

    apply_preset_btn.connect("clicked", _on_apply_preset)

    def _on_mode_changed(*_):
        if updating[0]:
            return
        idx = mode_row.get_selected()
        if not (0 <= idx < len(mode_options)):
            return
        key = mode_options[idx][0]
        if key == "hud":
            _activate_config("hud", toast_msg="Активный лаунчер: HUD Launcher")
        elif key == "rofi-theme":
            _activate_config("rofi-theme", toast_msg="Активный лаунчер: Rofi (тема макета)")
        elif key == "rofi-preset":
            _on_apply_preset()
        elif key == "custom":
            customs = list_custom_launchers()
            if not customs:
                win.show_toast("Сначала загрузите файл .rasi, .sh или .py ниже")
                updating[0] = True
                prev_ui = "custom" if cur_cfg["mode"] in ("custom-rasi", "custom-script") else cur_cfg["mode"]
                mode_row.set_selected(next((i for i, (k, _) in enumerate(mode_options) if k == prev_ui), 0))
                updating[0] = False
                return
            pick = next((it for it in customs if it["name"] == cur_cfg["custom_file"]), customs[0])
            _activate_config(pick["kind"], custom_file=pick["name"], toast_msg=f"Свой лаунчер: {pick['name']}")

    mode_row.connect("notify::selected", _on_mode_changed)

    def _refresh_custom_list():
        while child := custom_list_box.get_first_child():
            custom_list_box.remove(child)
        customs = list_custom_launchers()
        if not customs:
            empty = Gtk.Label(
                label="Пользовательских лаунчеров пока нет — нажмите «+ Загрузить».",
                xalign=0.0,
            )
            empty.add_css_class("dim-label")
            custom_list_box.append(empty)
            return
        for item in customs:
            is_active = (
                cur_cfg["mode"] in ("custom-rasi", "custom-script")
                and cur_cfg["custom_file"] == item["name"]
            )
            row = Adw.ActionRow(
                title=item["name"],
                subtitle="Тема Rofi (.rasi)" if item["kind"] == "custom-rasi" else "Исполняемый скрипт",
            )
            btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
            use_btn = Gtk.Button(label="Активен" if is_active else "Выбрать")
            if is_active:
                use_btn.add_css_class("suggested-action")
                use_btn.set_sensitive(False)
            use_btn.connect(
                "clicked",
                lambda _b, it=item: _activate_config(
                    it["kind"],
                    custom_file=it["name"],
                    toast_msg=f"Свой лаунчер: {it['name']}",
                ),
            )
            del_btn = Gtk.Button(icon_name="user-trash-symbolic")
            del_btn.add_css_class("destructive-action")
            del_btn.set_tooltip_text("Удалить")

            def _on_delete(_b, nm=item["name"]):
                if delete_custom_launcher(nm):
                    if cur_cfg["custom_file"] == nm and cur_cfg["mode"] in ("custom-rasi", "custom-script"):
                        _activate_config("hud", custom_file="", toast_msg=f"Удалён «{nm}» — возврат на HUD Launcher")
                    else:
                        _refresh_custom_list()
                        win.show_toast(f"Удалён «{nm}»")

            del_btn.connect("clicked", _on_delete)
            btns.append(use_btn)
            btns.append(del_btn)
            row.add_suffix(btns)
            custom_list_box.append(row)

    def _on_upload_clicked(*_):
        dlg = Gtk.FileDialog(title="Выберите файл лаунчера (.rasi / .sh / .py)")
        flt = Gtk.FileFilter()
        flt.set_name("Rofi / Scripts (*.rasi, *.sh, *.py)")
        for pat in ("*.rasi", "*.sh", "*.py"):
            flt.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dlg.set_filters(filters)

        def _on_chosen(d, res):
            try:
                gfile = d.open_finish(res)
            except Exception:
                return
            if not gfile or not gfile.get_path():
                return
            ok, msg, imported = import_custom_launcher(Path(gfile.get_path()))
            if not ok or imported is None:
                win.show_toast(msg)
                return
            _activate_config(
                imported["kind"],
                custom_file=imported["name"],
                toast_msg=f"Загружен и выбран: {imported['name']}",
            )

        dlg.open(win, None, _on_chosen)

    add_btn.connect("clicked", _on_upload_clicked)
    _sync_sensitivity()
    _refresh_custom_list()
    return page
