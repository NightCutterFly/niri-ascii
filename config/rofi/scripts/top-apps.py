#!/usr/bin/env python3
"""
Кастомная вкладка «TOP» для Rofi:
- автоматически показывает самые популярные приложения по реальному использованию
  (синхронизировано с ~/.cache/rofi3.druncache);
- позволяет вручную закреплять свои приложения наверху и скрывать ненужные
  прямо внутри Rofi через плитку «Настроить» (~/.config/rofi/top-apps.json);
- позволяет добавить любое приложение по пути (ввод пути или выбор файла через окно)
  прямо через плитку «Найти приложение», создавая ~/.local/share/applications/*.desktop.
"""

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

HOME = Path.home()
CFG_PATH = HOME / ".config" / "rofi" / "top-apps.json"
DRUN_CACHE = HOME / ".cache" / "rofi3.druncache"
INDEX_CACHE = HOME / ".cache" / "rofi-top-apps.index.json"
USER_APPS_DIR = HOME / ".local" / "share" / "applications"
MAX_APP_SLOTS = 16  # 16 приложений + «Найти приложение» + «Настроить» = ровно 18 (сетка 6x3)

DESKTOP_DIRS = [
    USER_APPS_DIR,
    HOME / ".local/share/flatpak/exports/share/applications",
    Path("/var/lib/flatpak/exports/share/applications"),
    Path("/usr/local/share/applications"),
    Path("/usr/share/applications"),
    Path("/var/lib/snapd/desktop/applications"),
]

AUTO_IGNORE = {
    "rofi.desktop",
    "rofi-theme-selector.desktop",
}


def load_config() -> dict:
    cfg = {"pinned": [], "hidden": []}
    if CFG_PATH.exists():
        try:
            data = json.loads(CFG_PATH.read_text(encoding="utf-8"))
            if isinstance(data.get("pinned"), list):
                cfg["pinned"] = [str(x) for x in data["pinned"]]
            if isinstance(data.get("hidden"), list):
                cfg["hidden"] = [str(x) for x in data["hidden"]]
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CFG_PATH.with_name(f".{CFG_PATH.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, CFG_PATH)


def _notify(title: str, body: str) -> None:
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(
                ["notify-send", title, body],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
        except OSError:
            pass


def _invalidate_index_cache() -> None:
    try:
        INDEX_CACHE.unlink(missing_ok=True)
    except OSError:
        pass


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "-", name.strip().lower()).strip("-._")
    return s or "app"


def register_custom_app_path(raw_path: str) -> tuple[bool, str, str]:
    """
    Регистрирует бинарник, скрипт, AppImage или .desktop-файл в ~/.local/share/applications/.
    Возвращает (ok, desktop_id, message).
    """
    cleaned = raw_path.strip().strip('"').strip("'")
    if not cleaned:
        return False, "", "Путь не указан"

    p = Path(os.path.expanduser(cleaned))
    if not p.exists():
        resolved = shutil.which(cleaned)
        if resolved:
            p = Path(resolved)
        else:
            return False, "", f"Файл не найден: {cleaned}"

    if p.is_dir():
        return False, "", f"Указана папка, а не исполняемый файл: {p}"

    USER_APPS_DIR.mkdir(parents=True, exist_ok=True)

    # Если указан готовый .desktop — копируем его в пользовательские приложения
    if p.suffix.lower() == ".desktop":
        dst = USER_APPS_DIR / p.name
        try:
            if p.resolve() != dst.resolve():
                shutil.copy2(p, dst)
        except OSError as exc:
            return False, "", f"Ошибка копирования .desktop: {exc}"
        did = dst.name
        _invalidate_index_cache()
        if shutil.which("update-desktop-database"):
            subprocess.run(["update-desktop-database", str(USER_APPS_DIR)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, did, f"Добавлено в Rofi: {p.stem}"

    # Для пользовательских AppImage/скриптов в $HOME убеждаемся, что выставлен +x
    try:
        if not os.access(p, os.X_OK) and str(p.resolve()).startswith(str(HOME.resolve())):
            os.chmod(p, p.stat().st_mode | 0o111)
    except OSError:
        pass

    stem = p.name
    for suf in (".AppImage", ".appimage", ".sh", ".bin", ".run"):
        if stem.endswith(suf) and len(stem) > len(suf):
            stem = stem[: -len(suf)]
            break
    pretty_name = stem.replace("-", " ").replace("_", " ").strip() or p.name
    if pretty_name.islower():
        pretty_name = pretty_name.title()

    slug = _slugify(stem)
    desktop_id = f"niri-custom-{slug}.desktop"
    dst = USER_APPS_DIR / desktop_id

    resolved = str(p.resolve())
    # FreeDesktop Desktop Entry Spec Exec= quoting (double quotes, not shlex single quotes)
    esc = (
        resolved.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
        .replace("%", "%%")
    )
    exec_quoted = f'"{esc}"' if any(c in resolved for c in ' \t\n"\'\\><~|&;$*?#()`') else esc
    desktop_txt = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={pretty_name}\n"
        f"Exec={exec_quoted}\n"
        "Icon=application-x-executable\n"
        "Terminal=false\n"
        "Categories=Utility;\n"
    )
    try:
        dst.write_text(desktop_txt, encoding="utf-8")
    except OSError as exc:
        return False, "", f"Не удалось создать ярлык: {exc}"

    _invalidate_index_cache()
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(USER_APPS_DIR)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return True, desktop_id, f"Добавлено в Rofi: {pretty_name}"


def _spawn_gtk_file_picker() -> None:
    """Открывает графический диалог выбора файла и добавляет выбранное приложение в Rofi."""
    script_path = Path(__file__).resolve()
    subprocess.Popen(
        [sys.executable, str(script_path), "--browse-add"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
    )


def _run_browse_add_dialog() -> int:
    chosen = ""
    # 1. Пробуем нативный GTK4 FileDialog (гарантированно есть вместе с Theme Hub)
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        result = [""]

        def _on_activate(app):
            win = Gtk.ApplicationWindow(application=app)
            win.set_default_size(1, 1)
            win.set_decorated(False)
            win.set_opacity(0.0)
            win.present()

            dlg = Gtk.FileDialog(title="Выберите приложение (бинарник, AppImage или .desktop)")

            def _done(d, res):
                try:
                    f = d.open_finish(res)
                    if f and f.get_path():
                        result[0] = f.get_path()
                except Exception:
                    pass
                app.quit()

            dlg.open(win, None, _done)

        app = Gtk.Application(application_id=None)
        app.connect("activate", _on_activate)
        app.run([])
        chosen = result[0]
    except Exception:
        # 2. Запасной вариант через zenity / kdialog
        for cmd in (
            ["zenity", "--file-selection", "--title=Выберите приложение"],
            ["kdialog", "--getopenfilename", str(HOME)],
        ):
            if shutil.which(cmd[0]):
                r = subprocess.run(cmd, capture_output=True, text=True)
                if r.returncode == 0 and r.stdout.strip():
                    chosen = r.stdout.strip()
                break

    if not chosen:
        return 0

    ok, did, msg = register_custom_app_path(chosen)
    if ok and did:
        cfg = load_config()
        if did not in cfg["pinned"]:
            cfg["pinned"].insert(0, did)
        cfg["hidden"] = [x for x in cfg["hidden"] if x != did]
        save_config(cfg)
        _notify("Rofi — приложение добавлено", msg)
    else:
        _notify("Rofi — ошибка добавления", msg)
    return 0


def _desktop_dirs_fingerprint() -> list[list]:
    fp: list[list] = []
    for base in DESKTOP_DIRS:
        try:
            st = base.stat()
        except OSError:
            continue
        fp.append([str(base), st.st_mtime_ns])
        try:
            with os.scandir(base) as it:
                for ent in it:
                    if ent.is_dir(follow_symlinks=True):
                        try:
                            fp.append([ent.path, ent.stat().st_mtime_ns])
                        except OSError:
                            pass
        except OSError:
            pass
    fp.sort()
    return fp


def scan_desktop_apps() -> dict[str, dict]:
    fp = _desktop_dirs_fingerprint()
    if INDEX_CACHE.is_file():
        try:
            cached = json.loads(INDEX_CACHE.read_text(encoding="utf-8"))
            if cached.get("fp") == fp and isinstance(cached.get("apps"), dict):
                return cached["apps"]
        except Exception:
            pass

    apps: dict[str, dict] = {}
    for base in DESKTOP_DIRS:
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.desktop")):
            try:
                rel_id = str(p.relative_to(base)).replace("/", "-")
            except ValueError:
                rel_id = p.name
            if rel_id in apps:
                continue
            info = parse_desktop_file(p, rel_id)
            if info:
                apps[rel_id] = info
                if p.name not in apps:
                    apps[p.name] = info

    try:
        INDEX_CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = INDEX_CACHE.with_name(f".{INDEX_CACHE.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps({"fp": fp, "apps": apps}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, INDEX_CACHE)
    except OSError:
        pass
    return apps


def parse_desktop_file(path: Path, desktop_id: str) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    in_entry = False
    name = ""
    name_ru = ""
    icon = "application-x-executable"
    exec_cmd = ""
    terminal = False
    nodisplay = False
    hidden = False
    dtype = ""

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            if line == "[Desktop Entry]":
                in_entry = True
                continue
            if in_entry:
                break
            continue
        if not in_entry or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        if k == "Type":
            dtype = v
        elif k == "Name":
            name = v
        elif k in ("Name[ru]", "Name[ru_RU]"):
            name_ru = v
        elif k == "Icon" and v:
            icon = v
        elif k == "Exec":
            exec_cmd = v
        elif k == "Terminal":
            terminal = v.lower() == "true"
        elif k == "NoDisplay":
            nodisplay = v.lower() == "true"
        elif k == "Hidden":
            hidden = v.lower() == "true"

    if dtype != "Application" or nodisplay or hidden or not (name_ru or name) or not exec_cmd:
        return None

    return {
        "id": desktop_id,
        "file_name": path.name,
        "path": str(path),
        "name": name or name_ru,
        "display_name": name,
        "icon": icon,
        "exec": exec_cmd,
        "terminal": terminal,
    }


def load_drun_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    if not DRUN_CACHE.exists():
        return counts
    try:
        for line in DRUN_CACHE.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.strip().split(" ", 1)
            if len(parts) == 2 and parts[0].isdigit():
                counts[parts[1].strip()] = int(parts[0])
    except OSError:
        pass
    return counts


def bump_drun_count(desktop_id: str) -> None:
    counts = load_drun_counts()
    counts[desktop_id] = counts.get(desktop_id, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    DRUN_CACHE.parent.mkdir(parents=True, exist_ok=True)
    content = "".join(f"{cnt} {did}\n" for did, cnt in ordered)
    tmp = DRUN_CACHE.with_name(f".rofi3.druncache.tmp.{os.getpid()}")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, DRUN_CACHE)
    except OSError:
        pass


def build_top_list(apps: dict[str, dict], cfg: dict, counts: dict[str, int]) -> list[dict]:
    result: list[dict] = []
    seen_paths: set[str] = set()
    hidden_set = set(cfg.get("hidden", []))

    # 1. Закреплённые вручную — всегда первыми в указанном порядке
    for did in cfg.get("pinned", []):
        app = apps.get(did)
        if app and app["path"] not in seen_paths:
            seen_paths.add(app["path"])
            item = dict(app, pinned=True)
            result.append(item)
            if len(result) >= MAX_APP_SLOTS:
                return result

    # 2. Автоматический топ по частоте запусков
    for did, _cnt in sorted(counts.items(), key=lambda kv: -kv[1]):
        if did in hidden_set or did in AUTO_IGNORE:
            continue
        app = apps.get(did)
        if not app or app["file_name"] in hidden_set or app["file_name"] in AUTO_IGNORE:
            continue
        if app["path"] in seen_paths:
            continue
        seen_paths.add(app["path"])
        item = dict(app, pinned=False)
        result.append(item)
        if len(result) >= MAX_APP_SLOTS:
            break

    return result


def launch_app(app: dict) -> None:
    bump_drun_count(app["id"])
    # 1. Предпочитаем gio launch по точному пути .desktop (не ломается на Flatpak и подкаталогах)
    if shutil.which("gio") and app.get("path"):
        try:
            res = subprocess.run(
                ["gio", "launch", app["path"]],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                timeout=3,
            )
            if res.returncode == 0:
                return
        except Exception:
            pass

    # 2. Запасной запуск через gtk-launch (проверяем код возврата, чтобы сработал fallback)
    if shutil.which("gtk-launch"):
        try:
            res = subprocess.run(
                ["gtk-launch", app["id"]],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                timeout=3,
            )
            if res.returncode == 0:
                return
        except Exception:
            pass

    # 3. Запасной запуск напрямую по Exec=
    cleaned = re.sub(r"%[fFuUdDnNickvm]", "", app["exec"]).replace("%%", "%").strip()
    try:
        args = shlex.split(cleaned)
    except ValueError:
        args = cleaned.split()
    if not args:
        return
    if app.get("terminal"):
        args = ["kitty", "-e"] + args
    try:
        subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
    except OSError:
        pass


def print_row(label: str, icon: str, info: str) -> None:
    sys.stdout.write(f"{label}\0icon\x1f{icon}\x1finfo\x1f{info}\n")


def render_main(apps: dict[str, dict], cfg: dict, counts: dict[str, int]) -> None:
    sys.stdout.write("\0prompt\x1fTOP\n\0message\x1f\n\0no-custom\x1ftrue\n")
    top = build_top_list(apps, cfg, counts)
    for app in top:
        title = f"★ {app['name']}" if app.get("pinned") else app["name"]
        print_row(title, app["icon"], f"launch:{app['id']}")
    print_row("Найти приложение", "system-search", "menu:add-custom")
    print_row("Настроить", "preferences-system", "menu:manage")


def render_manage(cfg: dict) -> None:
    sys.stdout.write("\0prompt\x1fНастройка TOP\n\0message\x1f\n\0no-custom\x1ftrue\n")
    print_row("+ Найти приложение по пути", "system-search", "menu:add-custom")
    print_row("+ Закрепить приложение", "list-add", "menu:add")
    print_row("↑ Поднять в начало", "go-top", "menu:top")
    print_row("− Убрать из вкладки", "list-remove", "menu:remove")
    if cfg.get("hidden"):
        print_row("↺ Вернуть скрытые", "edit-undo", "menu:reset-hidden")
    print_row("← Назад", "go-previous", "menu:back")


def render_add_custom(msg: str = "") -> None:
    hint = msg or "Введите путь к бинарнику/AppImage и нажмите Enter, либо выберите файл через окно"
    sys.stdout.write(f"\0prompt\x1fПуть к приложению\n\0message\x1f{hint}\n\0no-custom\x1ffalse\n")
    print_row("Выбрать файл через окно…", "folder-open", "custom:browse")
    print_row("← Назад", "go-previous", "menu:back")


def unique_sorted_apps(apps: dict[str, dict]) -> list[dict]:
    by_path: dict[str, dict] = {}
    for a in apps.values():
        by_path.setdefault(a["path"], a)
    return sorted(by_path.values(), key=lambda x: x["name"].lower())


def render_add_list(apps: dict[str, dict], cfg: dict) -> None:
    sys.stdout.write("\0prompt\x1fЗакрепить\n\0message\x1f\n\0no-custom\x1ftrue\n")
    print_row("← Назад", "go-previous", "menu:manage")
    pinned_set = set(cfg.get("pinned", []))
    for app in unique_sorted_apps(apps):
        if app["id"] in pinned_set or app["file_name"] in pinned_set:
            continue
        if app["file_name"] in AUTO_IGNORE:
            continue
        print_row(app["name"], app["icon"], f"pin:{app['id']}")


def render_pick_from_top(apps: dict[str, dict], cfg: dict, counts: dict[str, int], prefix: str, prompt: str) -> None:
    sys.stdout.write(f"\0prompt\x1f{prompt}\n\0message\x1f\n\0no-custom\x1ftrue\n")
    print_row("← Назад", "go-previous", "menu:manage")
    for app in build_top_list(apps, cfg, counts):
        print_row(app["name"], app["icon"], f"{prefix}:{app['id']}")


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--browse-add":
        return _run_browse_add_dialog()

    retv = int(os.environ.get("ROFI_RETV", "0"))
    info = os.environ.get("ROFI_INFO", "")

    apps = scan_desktop_apps()
    cfg = load_config()
    counts = load_drun_counts()

    # Пользователь ввёл свой путь в режиме «Найти приложение» (ROFI_RETV == 2)
    if retv == 2 and len(sys.argv) >= 2:
        raw_input = sys.argv[1].strip()
        ok, did, msg = register_custom_app_path(raw_input)
        if ok and did:
            if did not in cfg["pinned"]:
                cfg["pinned"].insert(0, did)
            cfg["hidden"] = [x for x in cfg["hidden"] if x != did]
            save_config(cfg)
            _notify("Rofi — приложение добавлено", msg)
            apps = scan_desktop_apps()
            render_main(apps, cfg, counts)
            return 0
        render_add_custom(f"Ошибка: {msg}")
        return 0

    if retv == 0 or not info:
        render_main(apps, cfg, counts)
        return 0

    if info == "menu:add-custom":
        render_add_custom()
        return 0

    if info == "custom:browse":
        _spawn_gtk_file_picker()
        return 0

    if info.startswith("launch:"):
        did = info.split(":", 1)[1]
        app = apps.get(did)
        if app:
            launch_app(app)
        return 0

    if info == "menu:manage":
        render_manage(cfg)
        return 0

    if info == "menu:back":
        render_main(apps, cfg, counts)
        return 0

    if info == "menu:add":
        render_add_list(apps, cfg)
        return 0

    if info == "menu:top":
        render_pick_from_top(apps, cfg, counts, "totop", "В начало")
        return 0

    if info == "menu:remove":
        render_pick_from_top(apps, cfg, counts, "remove", "Убрать")
        return 0

    if info == "menu:reset-hidden":
        cfg["hidden"] = []
        save_config(cfg)
        render_main(apps, cfg, counts)
        return 0

    if info.startswith("pin:"):
        did = info.split(":", 1)[1]
        app = apps.get(did)
        if app:
            if did not in cfg["pinned"]:
                cfg["pinned"].append(did)
            cfg["hidden"] = [x for x in cfg["hidden"] if x not in (did, app["file_name"])]
            save_config(cfg)
        render_main(apps, cfg, counts)
        return 0

    if info.startswith("totop:"):
        did = info.split(":", 1)[1]
        app = apps.get(did)
        if app:
            cfg["pinned"] = [did] + [x for x in cfg["pinned"] if x not in (did, app["file_name"])]
            cfg["hidden"] = [x for x in cfg["hidden"] if x not in (did, app["file_name"])]
            save_config(cfg)
        render_main(apps, cfg, counts)
        return 0

    if info.startswith("remove:"):
        did = info.split(":", 1)[1]
        app = apps.get(did)
        if app:
            cfg["pinned"] = [x for x in cfg["pinned"] if x not in (did, app["file_name"])]
            if did not in cfg["hidden"]:
                cfg["hidden"].append(did)
            if app["file_name"] not in cfg["hidden"]:
                cfg["hidden"].append(app["file_name"])
            save_config(cfg)
        render_main(apps, cfg, counts)
        return 0

    render_main(apps, cfg, counts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
