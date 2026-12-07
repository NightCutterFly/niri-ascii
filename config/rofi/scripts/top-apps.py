#!/usr/bin/env python3
"""
Кастомная вкладка «TOP» для Rofi:
- автоматически показывает самые популярные приложения по реальному использованию
  (синхронизировано с ~/.cache/rofi3.druncache);
- позволяет вручную закреплять свои приложения наверху и скрывать ненужные
  прямо внутри Rofi через плитку «Настроить» (~/.config/rofi/top-apps.json).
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
MAX_APP_SLOTS = 17  # 17 приложений + 1 плитка «Настроить» = ровно 18 (сетка 6x3)

DESKTOP_DIRS = [
    HOME / ".local/share/applications",
    HOME / ".local/share/flatpak/exports/share/applications",
    Path("/var/lib/flatpak/exports/share/applications"),
    Path("/usr/local/share/applications"),
    Path("/usr/share/applications"),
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
    sys.stdout.write("\0prompt\x1fTOP\n\0no-custom\x1ftrue\n")
    top = build_top_list(apps, cfg, counts)
    for app in top:
        title = f"★ {app['name']}" if app.get("pinned") else app["name"]
        print_row(title, app["icon"], f"launch:{app['id']}")
    print_row("Настроить", "preferences-system", "menu:manage")


def render_manage(cfg: dict) -> None:
    sys.stdout.write("\0prompt\x1fНастройка TOP\n\0no-custom\x1ftrue\n")
    print_row("+ Закрепить приложение", "list-add", "menu:add")
    print_row("↑ Поднять в начало", "go-top", "menu:top")
    print_row("− Убрать из вкладки", "list-remove", "menu:remove")
    if cfg.get("hidden"):
        print_row("↺ Вернуть скрытые", "edit-undo", "menu:reset-hidden")
    print_row("← Назад", "go-previous", "menu:back")


def unique_sorted_apps(apps: dict[str, dict]) -> list[dict]:
    by_path: dict[str, dict] = {}
    for a in apps.values():
        by_path.setdefault(a["path"], a)
    return sorted(by_path.values(), key=lambda x: x["name"].lower())


def render_add_list(apps: dict[str, dict], cfg: dict) -> None:
    sys.stdout.write("\0prompt\x1fЗакрепить\n\0no-custom\x1ftrue\n")
    print_row("← Назад", "go-previous", "menu:manage")
    pinned_set = set(cfg.get("pinned", []))
    for app in unique_sorted_apps(apps):
        if app["id"] in pinned_set or app["file_name"] in pinned_set:
            continue
        if app["file_name"] in AUTO_IGNORE:
            continue
        print_row(app["name"], app["icon"], f"pin:{app['id']}")


def render_pick_from_top(apps: dict[str, dict], cfg: dict, counts: dict[str, int], prefix: str, prompt: str) -> None:
    sys.stdout.write(f"\0prompt\x1f{prompt}\n\0no-custom\x1ftrue\n")
    print_row("← Назад", "go-previous", "menu:manage")
    for app in build_top_list(apps, cfg, counts):
        print_row(app["name"], app["icon"], f"{prefix}:{app['id']}")


def main() -> int:
    retv = int(os.environ.get("ROFI_RETV", "0"))
    info = os.environ.get("ROFI_INFO", "")

    apps = scan_desktop_apps()
    cfg = load_config()
    counts = load_drun_counts()

    if retv == 0 or not info:
        render_main(apps, cfg, counts)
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
            for key in {did, app["file_name"]}:
                if key not in cfg["hidden"]:
                    cfg["hidden"].append(key)
            save_config(cfg)
        render_main(apps, cfg, counts)
        return 0

    render_main(apps, cfg, counts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
