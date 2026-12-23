#!/usr/bin/env python3
"""
Раздел «VPN / VPS (Xray)» Центра настроек (Theme Hub):
  - Живой статус xray.service, проверка реального HTTPS-туннеля (204) и задержка
  - Патч системного автообновлятора /usr/local/bin/xray-sub-update.py (защита от фейковых узлов)
  - Системный прокси для приложений (org.gnome.system.proxy) и копирование env-переменных
  - Импорт своего VPS по ссылке vless:// с проверкой перед заменой + фрагментация TLS ClientHello
  - Режимы автоподстройки конфигурации VPS (adapt / pinned / manual), подписка и список узлов
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

import i18n
import system_pages as sp

HOME = Path.home()
CFG = HOME / ".config"
LOCAL_UPDATER = CFG / "theme-hub" / "xray-sub-update.py"
SYS_UPDATER = Path("/usr/local/bin/xray-sub-update.py")
LIBEXEC_UPDATER = Path("/usr/local/libexec/niri-ascii/xray-sub-update.py")
FIX_SCRIPT = Path("/usr/local/libexec/niri-ascii/install-vpn-helper.sh")
VPN_RUN = HOME / ".local" / "bin" / "vpn-run"
VPN_STATE_PATH = CFG / "theme-hub" / "vpn-state.json"
USER_APPS_DIR = HOME / ".local" / "share" / "applications"
SYS_APPS_DIR = Path("/usr/share/applications")

SYNC_MODES = [
    ("adapt", "Умная подстройка (обновлять при смене параметров VPS, резерв только на живой узел)"),
    ("pinned", "Строго текущий сервер (подстраивать только его адрес/ключи)"),
    ("manual", "Ручной VPS (не менять конфиг по подписке)"),
]


def _updater_bin() -> str:
    """Всегда предпочитает root-owned системные копии (локальная ~/.config — только последний read-only фолбэк)."""
    if SYS_UPDATER.is_file():
        return str(SYS_UPDATER)
    if LIBEXEC_UPDATER.is_file():
        return str(LIBEXEC_UPDATER)
    return str(LOCAL_UPDATER)


def _needs_system_updater_fix() -> bool:
    if not FIX_SCRIPT.is_file():
        return False
    if not SYS_UPDATER.is_file():
        return True
    try:
        sys_txt = SYS_UPDATER.read_text(encoding="utf-8", errors="ignore")
        if LIBEXEC_UPDATER.is_file():
            ref_txt = LIBEXEC_UPDATER.read_text(encoding="utf-8", errors="ignore")
            if sys_txt != ref_txt:
                return True
        return ("probe_node_via_xray" not in sys_txt) or ("Текущий VPS работает стабильно" not in sys_txt)
    except OSError:
        return True


def _fetch_status() -> dict:
    cmd_py = _updater_bin()
    rc, out, _ = sp.run_cmd(["python3", cmd_py, "check"], timeout=6.0)
    if rc == 0 and out:
        try:
            d = json.loads(out)
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {
        "service_active": False,
        "timer_active": False,
        "has_backup": False,
        "http_port": 10809,
        "socks_port": 10808,
        "healthy": False,
        "latency_ms": None,
        "current_outbound": None,
        "status_meta": {},
        "cached_nodes": [],
    }


def _get_gnome_proxy_enabled() -> bool:
    if not shutil.which("gsettings"):
        return False
    rc, out, _ = sp.run_cmd(["gsettings", "get", "org.gnome.system.proxy", "mode"], timeout=1.5)
    return rc == 0 and "manual" in out


def _set_gnome_proxy_enabled(enable: bool, http_port: int, socks_port: int) -> bool:
    if shutil.which("gsettings"):
        if enable:
            cmds = [
                ["gsettings", "set", "org.gnome.system.proxy", "mode", "manual"],
                ["gsettings", "set", "org.gnome.system.proxy", "use-same-proxy", "false"],
                ["gsettings", "set", "org.gnome.system.proxy.http", "host", "127.0.0.1"],
                ["gsettings", "set", "org.gnome.system.proxy.http", "port", str(http_port)],
                ["gsettings", "set", "org.gnome.system.proxy.https", "host", "127.0.0.1"],
                ["gsettings", "set", "org.gnome.system.proxy.https", "port", str(http_port)],
                ["gsettings", "set", "org.gnome.system.proxy.socks", "host", "127.0.0.1"],
                ["gsettings", "set", "org.gnome.system.proxy.socks", "port", str(socks_port)],
                [
                    "gsettings", "set", "org.gnome.system.proxy", "ignore-hosts",
                    "['localhost', '127.0.0.0/8', '::1', '192.168.0.0/16', '10.0.0.0/8']",
                ],
            ]
        else:
            cmds = [["gsettings", "set", "org.gnome.system.proxy", "mode", "none"]]
        for c in cmds:
            sp.run_cmd(c, timeout=2.0)

    # Дублируем прокси в user systemd environment, чтобы новые окна в Niri (Chromium/Electron/CLI)
    # подхватывали прокси даже без GNOME Shell.
    if shutil.which("systemctl"):
        if enable:
            http_url = f"http://127.0.0.1:{http_port}"
            socks_url = f"socks5h://127.0.0.1:{socks_port}"
            no_proxy = "localhost,127.0.0.1,::1,192.168.0.0/16,10.0.0.0/8"
            sp.run_cmd(
                [
                    "systemctl", "--user", "set-environment",
                    f"HTTP_PROXY={http_url}", f"HTTPS_PROXY={http_url}", f"ALL_PROXY={socks_url}",
                    f"http_proxy={http_url}", f"https_proxy={http_url}", f"all_proxy={socks_url}",
                    f"NO_PROXY={no_proxy}", f"no_proxy={no_proxy}",
                ],
                timeout=2.0,
            )
        else:
            sp.run_cmd(
                [
                    "systemctl", "--user", "unset-environment",
                    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                    "http_proxy", "https_proxy", "all_proxy",
                    "NO_PROXY", "no_proxy",
                ],
                timeout=2.0,
            )
    return True


def _load_vpn_state() -> dict:
    try:
        if VPN_STATE_PATH.is_file():
            d = json.loads(VPN_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {"proxied_apps": []}


def _save_vpn_state(st: dict) -> None:
    try:
        VPN_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        VPN_STATE_PATH.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


DESKTOP_APP_DIRS = [
    USER_APPS_DIR,
    HOME / ".local/share/flatpak/exports/share/applications",
    Path("/var/lib/flatpak/exports/share/applications"),
    Path("/usr/local/share/applications"),
    SYS_APPS_DIR,
    Path("/var/lib/snapd/desktop/applications"),
]


def _list_desktop_apps() -> list[tuple[str, str, str, Path]]:
    """Возвращает [(desktop_id, display_name, exec_str, path)] всех установленных GUI-приложений."""
    seen: dict[str, tuple[str, str, Path]] = {}
    for base in DESKTOP_APP_DIRS:
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.desktop")):
            try:
                rel_id = str(p.relative_to(base)).replace("/", "-")
            except ValueError:
                rel_id = p.name
            if rel_id in seen:
                continue
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            in_entry = False
            name = ""
            name_ru = ""
            nodisplay = False
            exec_str = ""
            dtype = ""
            for raw in txt.splitlines():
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
                elif k in ("NoDisplay", "Hidden") and v.lower() == "true":
                    nodisplay = True
                elif k == "Name" and not name:
                    name = v
                elif k in ("Name[ru]", "Name[ru_RU]") and not name_ru:
                    name_ru = v
                elif k == "Exec" and not exec_str:
                    exec_str = v
            if dtype != "Application" or nodisplay or not exec_str or not (name or name_ru):
                continue
            display = name or name_ru
            seen[rel_id] = (display, exec_str, p)
    items = [(did, nm, ex, path) for did, (nm, ex, path) in seen.items()]
    items.sort(key=lambda x: x[1].lower())
    return items


def _desktop_has_vpn_run(desktop_id: str, src_path: Path | None = None) -> bool:
    candidates = [USER_APPS_DIR / desktop_id]
    if src_path is not None and src_path not in candidates:
        candidates.append(src_path)
    for up in candidates:
        if not up.is_file():
            continue
        try:
            for line in up.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("Exec=") and "vpn-run" in line:
                    return True
        except OSError:
            pass
    return False


def _set_app_vpn_proxy(desktop_id: str, enable: bool, src_path: Path | None = None) -> bool:
    """Оборачивает или очищает Exec= в ~/.local/share/applications/<desktop_id> через vpn-run."""
    user_dst = USER_APPS_DIR / desktop_id
    src = user_dst if user_dst.is_file() else (src_path if (src_path and src_path.is_file()) else (SYS_APPS_DIR / desktop_id))
    if not src.is_file():
        return False
    try:
        lines = src.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return False

    vpn_prefix = f"{VPN_RUN} -- "
    new_lines: list[str] = []
    for line in lines:
        if line.startswith("Exec="):
            val = line[5:].strip()
            # Сначала снимаем старую обёртку vpn-run, если есть
            for pref in (vpn_prefix, f"{VPN_RUN} ", "vpn-run -- ", "vpn-run "):
                if val.startswith(pref):
                    val = val[len(pref):].strip()
                    break
            if enable:
                val = f"{vpn_prefix}{val}"
            new_lines.append(f"Exec={val}")
        else:
            new_lines.append(line)

    USER_APPS_DIR.mkdir(parents=True, exist_ok=True)
    new_txt = "\n".join(new_lines) + "\n"
    if not enable and src_path is not None and src_path.resolve() != user_dst.resolve() and src_path.is_file():
        try:
            orig_txt = src_path.read_text(encoding="utf-8", errors="ignore")
            if new_txt.strip() == orig_txt.strip():
                user_dst.unlink(missing_ok=True)
                return True
        except OSError:
            pass
    try:
        user_dst.write_text(new_txt, encoding="utf-8")
        if shutil.which("update-desktop-database"):
            subprocess.run(["update-desktop-database", str(USER_APPS_DIR)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def build_vpn_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="VPN / VPS (Xray)", icon_name="network-vpn-symbolic")
    updating_ui = [False]
    last_ports = [10809, 10808]
    node_widgets: list[Gtk.Widget] = []

    # 1. Состояние VPN / VPS (Xray)
    stat_group = Adw.PreferencesGroup(
        title="Состояние VPN / VPS (Xray)",
        description="Активный сервер, проверка туннеля и служба Xray",
    )
    check_btn = Gtk.Button(label="Проверить связь")
    stat_group.set_header_suffix(check_btn)
    page.add(stat_group)

    if _needs_system_updater_fix() or not shutil.which("xray"):
        fix_title = (
            "Установить Xray и синхронизатор VPN"
            if not shutil.which("xray")
            else "Исправить системный автообновлятор Xray"
        )
        fix_row = Adw.ActionRow(
            title=fix_title,
            subtitle="Установит Xray, скрипт синхронизации и таймер",
        )
        fix_btn = Gtk.Button(label="Установить", valign=Gtk.Align.CENTER)
        fix_btn.add_css_class("suggested-action")
        fix_row.add_suffix(fix_btn)
        stat_group.add(fix_row)
    else:
        fix_row = None
        fix_btn = None

    svc_row = Adw.ActionRow(title="Xray VPN — определение…", subtitle="Проверка состояния и туннеля…")
    svc_row.set_use_markup(False)
    restart_btn = Gtk.Button(label="Перезапустить", valign=Gtk.Align.CENTER)
    restart_btn.add_css_class("suggested-action")
    toggle_btn = Gtk.Button(label="Остановить", valign=Gtk.Align.CENTER)
    svc_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
    svc_btns.append(restart_btn)
    svc_btns.append(toggle_btn)
    svc_row.add_suffix(svc_btns)
    stat_group.add(svc_row)

    node_row = Adw.ActionRow(title="Активный VPS-сервер", subtitle="—")
    node_row.set_use_markup(False)
    rollback_btn = Gtk.Button(label="Откатить (.bak)", valign=Gtk.Align.CENTER)
    node_row.add_suffix(rollback_btn)
    stat_group.add(node_row)

    sync_info_row = Adw.ActionRow(title="Последняя синхронизация", subtitle="—")
    sync_info_row.set_use_markup(False)
    stat_group.add(sync_info_row)

    # 2. Системный прокси и порты
    proxy_group = Adw.PreferencesGroup(
        title="Системный прокси и локальные порты",
        description="Прокси для браузеров и локальные порты Xray",
    )
    page.add(proxy_group)

    sys_proxy_sw = Adw.SwitchRow(
        title="Системный прокси (GNOME / Chromium / Firefox)",
        subtitle="Весь трафик приложений через Xray (10809 / 10808)",
    )
    updating_ui[0] = True
    sys_proxy_sw.set_active(_get_gnome_proxy_enabled())
    updating_ui[0] = False
    proxy_group.add(sys_proxy_sw)

    ports_row = Adw.ActionRow(
        title="Локальные порты Xray",
        subtitle="HTTP 127.0.0.1:10809 · SOCKS5 127.0.0.1:10808",
    )
    ports_row.set_use_markup(False)
    copy_env_btn = Gtk.Button(label="Копировать env", valign=Gtk.Align.CENTER)
    ports_row.add_suffix(copy_env_btn)
    proxy_group.add(ports_row)

    # 2b. Выборочное проксирование приложений (per-app VPN)
    apps_group = Adw.PreferencesGroup(
        title="Проксируемые приложения (выборочный VPN)",
        description="Включает запуск выбранных приложений через vpn-run (Xray), даже если системный прокси выключен",
    )
    apps_hdr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    add_custom_app_btn = Gtk.Button(label="+ По пути…")
    add_custom_app_btn.set_tooltip_text("Добавить бинарник / AppImage / .desktop в список приложений и Rofi")
    refresh_apps_btn = Gtk.Button(icon_name="view-refresh-symbolic")
    refresh_apps_btn.set_tooltip_text("Пересканировать установленные приложения")
    apps_hdr_box.append(add_custom_app_btn)
    apps_hdr_box.append(refresh_apps_btn)
    apps_group.set_header_suffix(apps_hdr_box)
    page.add(apps_group)

    app_search = Gtk.SearchEntry(placeholder_text="Поиск приложения (Firefox, Discord, Antigravity, Telegram…)")
    app_search.set_margin_bottom(6)
    apps_group.add(app_search)

    app_rows: list[Gtk.Widget] = []
    all_apps = [_list_desktop_apps()]
    show_all_apps = [False]
    vpn_state = _load_vpn_state()

    def _render_vpn_apps(*_):
        for w in app_rows:
            apps_group.remove(w)
        app_rows.clear()
        q = app_search.get_text().strip().lower()
        matched = [
            (did, nm, path, _desktop_has_vpn_run(did, path))
            for did, nm, ex, path in all_apps[0]
            if not q or q in nm.lower() or q in did.lower() or q in ex.lower()
        ]
        matched.sort(key=lambda x: (0 if x[3] else 1, x[1].lower()))
        limit = len(matched) if show_all_apps[0] else (60 if q else 20)
        for did, nm, path, active in matched[:limit]:
            row = Adw.SwitchRow(title=nm, subtitle=did)
            row.set_use_markup(False)
            row.set_active(active)

            def _on_app_toggle(r, _pspec, _did=did, _nm=nm, _path=path):
                en = bool(r.get_active())
                if _set_app_vpn_proxy(_did, en, _path):
                    cur = set(vpn_state.get("proxied_apps") or [])
                    if en:
                        cur.add(_did)
                    else:
                        cur.discard(_did)
                    vpn_state["proxied_apps"] = sorted(cur)
                    _save_vpn_state(vpn_state)
                    win.show_toast(
                        f"{_nm}: {'будет запускаться через VPN' if en else 'возвращён обычный запуск'}"
                    )
                else:
                    win.show_toast(f"Не удалось обновить ярлык {_did}")

            row.connect("notify::active", _on_app_toggle)
            apps_group.add(row)
            app_rows.append(row)

        if not q and len(matched) > 20:
            more_row = Adw.ActionRow(
                title=f"Свернуть список (показаны все {len(matched)})"
                if show_all_apps[0]
                else f"Показать все приложения ({len(matched)})",
            )
            more_btn = Gtk.Button(
                label="Свернуть" if show_all_apps[0] else f"Показать все ({len(matched)})",
                valign=Gtk.Align.CENTER,
            )

            def _toggle_show_all(_b):
                show_all_apps[0] = not show_all_apps[0]
                _render_vpn_apps()

            more_btn.connect("clicked", _toggle_show_all)
            more_row.add_suffix(more_btn)
            apps_group.add(more_row)
            app_rows.append(more_row)

    def _on_refresh_apps(_b=None):
        all_apps[0] = _list_desktop_apps()
        _render_vpn_apps()
        if _b is not None:
            win.show_toast(f"Список приложений обновлён ({len(all_apps[0])})")

    def _on_add_custom_app(_b):
        dlg = Gtk.FileDialog(title="Выберите приложение (бинарник, AppImage или .desktop)")

        def _done(d, res):
            try:
                f = d.open_finish(res)
                if not f or not f.get_path():
                    return
                chosen = f.get_path()
                rofi_mod_dir = str(HOME / ".config" / "rofi" / "scripts")
                if rofi_mod_dir not in sys.path:
                    sys.path.insert(0, rofi_mod_dir)
                import importlib.util
                spec = importlib.util.spec_from_file_location("rofi_top_apps", HOME / ".config" / "rofi" / "scripts" / "top-apps.py")
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                ok, did, msg = mod.register_custom_app_path(chosen)
                win.show_toast(msg)
                if ok:
                    all_apps[0] = _list_desktop_apps()
                    app_search.set_text(Path(chosen).stem)
                    _render_vpn_apps()
            except Exception as exc:
                win.show_toast(f"Ошибка добавления приложения: {exc}")

        dlg.open(win, None, _done)

    refresh_apps_btn.connect("clicked", _on_refresh_apps)
    add_custom_app_btn.connect("clicked", _on_add_custom_app)
    app_search.connect("search-changed", _render_vpn_apps)
    _render_vpn_apps()

    # 3. Свой VPS (vless://) и обход блокировок
    vps_group = Adw.PreferencesGroup(
        title="Свой VPS (импорт vless://) и обход блокировок",
        description="Импорт ключа vless:// с проверкой соединения",
    )
    page.add(vps_group)

    vless_entry = Adw.EntryRow(title="Ключ подключения vless://…")
    apply_vless_btn = Gtk.Button(label="Применить", valign=Gtk.Align.CENTER)
    apply_vless_btn.add_css_class("suggested-action")
    vless_entry.add_suffix(apply_vless_btn)
    vps_group.add(vless_entry)

    frag_sw = Adw.SwitchRow(
        title="Фрагментация TLS ClientHello (finalmask 10–20)",
        subtitle="Обход DPI при подключении (Reality / TLS)",
    )
    vps_group.add(frag_sw)

    probe_sw = Adw.SwitchRow(
        title="Проверять туннель (HTTPS 204) перед применением",
        subtitle="Выключите, если провайдер/прокси блокирует тестовые URL",
    )
    probe_sw.set_active(True)
    vps_group.add(probe_sw)

    # 4. Автоподстройка конфигурации VPS и подписка
    sub_group = Adw.PreferencesGroup(
        title="Автоподстройка конфигурации VPS и подписка",
        description="Автообновление конфига из подписки",
    )
    page.add(sub_group)

    mode_row = Adw.ComboRow(title="Режим работы с конфигурацией VPS")
    mode_row.set_model(Gtk.StringList.new([lbl for _, lbl in SYNC_MODES]))
    sub_group.add(mode_row)

    timer_sw = Adw.SwitchRow(
        title="Автопроверка изменений по таймеру (каждые 4 ч)",
        subtitle="Периодическая проверка подписки по таймеру",
    )
    sub_group.add(timer_sw)

    failover_sw = Adw.SwitchRow(
        title="Автопереключение при падении текущего узла",
        subtitle="Только на узел, прошедший реальную проверку HTTPS 204",
    )
    sub_group.add(failover_sw)

    sub_url_row = Adw.PasswordEntryRow(title="URL подписки (оставьте пустым, чтобы не менять)") if hasattr(Adw, "PasswordEntryRow") else Adw.EntryRow(title="URL подписки (оставьте пустым, чтобы не менять)")
    sub_group.add(sub_url_row)

    filter_row = Adw.EntryRow(title="Фильтр локации / имени (например NL, DE)")
    sub_group.add(filter_row)

    sub_actions_row = Adw.ActionRow(
        title="Применить политику и проверить сейчас",
        subtitle="Сохраняет настройки и проверяет подписку",
    )
    save_pol_btn = Gtk.Button(label="Сохранить политику", valign=Gtk.Align.CENTER)
    sync_now_btn = Gtk.Button(label="Подстроить сейчас", valign=Gtk.Align.CENTER)
    sync_now_btn.add_css_class("suggested-action")
    sub_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
    sub_btn_box.append(save_pol_btn)
    sub_btn_box.append(sync_now_btn)
    sub_actions_row.add_suffix(sub_btn_box)
    sub_group.add(sub_actions_row)

    # 5. Узлы из подписки
    nodes_group = Adw.PreferencesGroup(
        title="Узлы из подписки (проверенные кэшем)",
        description="Ручной выбор сервера из подписки",
    )
    page.add(nodes_group)

    def _refresh_status(*_):
        def _w():
            st = _fetch_status()
            proxy_on = _get_gnome_proxy_enabled()

            def _ui():
                updating_ui[0] = True
                try:
                    svc_on = bool(st.get("service_active"))
                    tmr_on = bool(st.get("timer_active"))
                    healthy = bool(st.get("healthy"))
                    lat = st.get("latency_ms")
                    hp = int(st.get("http_port") or 10809)
                    sp_port = int(st.get("socks_port") or 10808)
                    last_ports[0], last_ports[1] = hp, sp_port

                    if svc_on and healthy:
                        lat_s = f" · {lat:.0f} мс" if isinstance(lat, (int, float)) else ""
                        svc_row.set_title(i18n.tr(f"Xray работает [АКТИВЕН{lat_s}]"))
                        svc_row.set_subtitle(i18n.tr("HTTPS-туннель проверен · трафик проходит"))
                    elif svc_on:
                        svc_row.set_title("Xray запущен, но туннель не отвечает")
                        svc_row.set_subtitle("Нет ответа через локальный прокси — нажмите «Подстроить сейчас» или проверьте VPS")
                    else:
                        svc_row.set_title("Xray остановлен")
                        svc_row.set_subtitle("Служба xray.service не активна")

                    toggle_btn._svc_running = bool(svc_on)
                    toggle_btn.set_label(i18n.tr("Остановить" if svc_on else "Запустить"))
                    rollback_btn.set_sensitive(bool(st.get("has_backup")))
                    ports_row.set_subtitle(f"HTTP 127.0.0.1:{hp} · SOCKS5 127.0.0.1:{sp_port}")
                    sys_proxy_sw.set_active(proxy_on)

                    ob = st.get("current_outbound") or {}
                    cur_addr = ob.get("address") or ""
                    if cur_addr:
                        frag_s = "Fragment" if ob.get("fragment") else "без fragment"
                        sni_s = f" · SNI {ob['sni']}" if ob.get("sni") else ""
                        node_row.set_title(f"{cur_addr}:{ob.get('port', 443)}")
                        node_row.set_subtitle(f"{(ob.get('security') or 'none').upper()} · {ob.get('network', 'tcp')} · {frag_s}{sni_s} · {ob.get('uuid_short', '')}")
                    else:
                        node_row.set_title("Конфигурация не найдена")
                        node_row.set_subtitle("/etc/xray/config.json отсутствует")

                    meta = st.get("status_meta") or {}
                    last_res = meta.get("last_result") or ("Автосинхронизация ещё не запускалась" if not meta else "OK")
                    ts = meta.get("last_sync_ts")
                    ts_s = time.strftime("%d.%m %H:%M", time.localtime(ts)) + " · " if isinstance(ts, (int, float)) and ts > 0 else ""
                    sub_h = f"Подписка: {meta['sub_host']} · " if meta.get("sub_host") else ""
                    sync_info_row.set_subtitle(i18n.tr(f"{ts_s}{sub_h}{last_res}"))

                    sm = meta.get("sync_mode") or "adapt"
                    mode_row.set_selected(next((i for i, (k, _) in enumerate(SYNC_MODES) if k == sm), 0))
                    timer_sw.set_active(tmr_on)
                    failover_sw.set_active(bool(meta.get("auto_failover", True)))
                    frag_sw.set_active(bool(ob.get("fragment", meta.get("keep_fragment", True))))
                    nf = meta.get("node_filter") or ""
                    if not filter_row.has_focus():
                        filter_row.set_text(nf)

                    # Перерисовываем узлы из кэша подписки
                    for w in node_widgets:
                        nodes_group.remove(w)
                    node_widgets.clear()
                    nodes = st.get("cached_nodes") or []
                    if not nodes:
                        empty_r = Adw.ActionRow(
                            title="Кэш узлов подписки пуст",
                            subtitle="Нажмите «Подстроить сейчас» для загрузки списка",
                        )
                        nodes_group.add(empty_r)
                        node_widgets.append(empty_r)
                    else:
                        for n in nodes:
                            idx = int(n.get("index", 0))
                            is_cur = (n.get("address") == cur_addr and int(n.get("port") or 0) == int(ob.get("port") or 0))
                            title = n.get("canonical_key") or n.get("name") or f"{n.get('address')}:{n.get('port')}"
                            if is_cur:
                                title = f"{title}  [АКТИВЕН]"
                            nr = Adw.ActionRow(
                                title=title,
                                subtitle=f"{n.get('address')}:{n.get('port')} · {(n.get('security') or '').upper()} · SNI {n.get('sni') or '—'}",
                            )
                            nr.set_use_markup(False)
                            sel_b = Gtk.Button(label="Выбрать", valign=Gtk.Align.CENTER)
                            sel_b.set_sensitive(not is_cur)
                            sel_b.connect("clicked", lambda _b, ni=idx: _run_priv(
                                f"{shlex.quote(_updater_bin())} select-node {ni}",
                                "Переключаю сервер Xray…",
                                "Узел подписки активирован",
                            ))
                            nr.add_suffix(sel_b)
                            nodes_group.add(nr)
                            node_widgets.append(nr)
                finally:
                    updating_ui[0] = False
                return False

            GLib.idle_add(_ui)

        threading.Thread(target=_w, daemon=True).start()

    def _run_priv(helper_args: list[str], start_toast: str, ok_toast: str, on_ok=None, timeout: float = 45.0):
        win.show_toast(start_toast)

        def _w():
            ok, msg = sp.run_privileged_helper(helper_args, timeout=timeout)

            def _after():
                if ok:
                    win.show_toast(ok_toast)
                    if on_ok:
                        on_ok()
                else:
                    lines = [ln.strip() for ln in (msg or "").splitlines() if ln.strip()]
                    short_err = lines[-1] if lines else "отменено"
                    win.show_toast(f"Ошибка: {short_err[:110]}")
                _refresh_status()
                return False

            GLib.idle_add(_after)

        threading.Thread(target=_w, daemon=True).start()

    if fix_btn is not None and fix_row is not None:
        fix_btn.connect("clicked", lambda *_: _run_priv(
            ["vpn-install-helper"],
            "Устанавливаю фикс автообновлятора Xray…",
            "Автообновлятор Xray исправлен и синхронизирован",
            on_ok=lambda: fix_row.set_visible(False),
            timeout=60.0,
        ))

    check_btn.connect("clicked", lambda *_: (win.show_toast("Проверяю туннель Xray…"), _refresh_status()))
    restart_btn.connect("clicked", lambda *_: _run_priv(
        ["service", "restart", "xray.service"],
        "Перезапускаю xray.service…",
        "Служба Xray перезапущена",
    ))
    toggle_btn.connect("clicked", lambda b: _run_priv(
        ["service", "stop" if getattr(b, "_svc_running", False) else "start", "xray.service"],
        "Переключаю xray.service…",
        "Состояние Xray обновлено",
    ))
    rollback_btn.connect("clicked", lambda *_: _run_priv(
        ["vpn-rollback"],
        "Откатываю к config.json.bak…",
        "Выполнен откат к резервной копии",
    ))

    def _on_proxy_toggle(row, _pspec):
        if updating_ui[0]:
            return
        on = bool(row.get_active())
        _set_gnome_proxy_enabled(on, last_ports[0], last_ports[1])
        win.show_toast("Системный прокси включён" if on else "Системный прокси отключён")

    sys_proxy_sw.connect("notify::active", _on_proxy_toggle)

    copy_env_btn.connect("clicked", lambda *_: (
        Gdk.Display.get_default().get_clipboard().set(
            f"HTTP_PROXY=http://127.0.0.1:{last_ports[0]} HTTPS_PROXY=http://127.0.0.1:{last_ports[0]} ALL_PROXY=socks5h://127.0.0.1:{last_ports[1]}"
        ),
        win.show_toast("Переменные прокси скопированы в буфер"),
    ))

    def _on_apply_vless(*_):
        uri = vless_entry.get_text().strip()
        if not uri.startswith("vless://"):
            win.show_toast("Вставьте корректную ссылку, начинающуюся с vless://")
            return
        had_cfg = Path("/etc/xray/config.json").is_file()
        helper_args = ["vpn-apply-uri", uri]
        if FIX_SCRIPT.is_file() and _needs_system_updater_fix():
            helper_args.append("--install-helper")
        if not probe_sw.get_active():
            helper_args.append("--skip-probe")

        def _after_apply():
            vless_entry.set_text("")
            if not had_cfg and not _get_gnome_proxy_enabled():
                _set_gnome_proxy_enabled(True, last_ports[0], last_ports[1])
                win.show_toast("VPS активирован и системный прокси включён")

        _run_priv(
            helper_args,
            "Проверяю и применяю новый VPS…",
            "Новый VPS проверен и активирован",
            on_ok=_after_apply,
            timeout=60.0,
        )

    apply_vless_btn.connect("clicked", _on_apply_vless)

    def _build_save_args() -> list[str] | None:
        sm = SYNC_MODES[mode_row.get_selected()][0]
        af = "1" if failover_sw.get_active() else "0"
        kf = "1" if frag_sw.get_active() else "0"
        tmr = "enable" if timer_sw.get_active() else "disable"
        nf = filter_row.get_text().strip()
        su = sub_url_row.get_text().strip()
        parts = [
            "--sync-mode", sm,
            "--auto-failover", af,
            "--keep-fragment", kf,
            "--node-filter", nf,
            "--timer", tmr,
        ]
        if su:
            if su.startswith("http://"):
                win.show_toast("Небезопасная подписка http:// запрещена — укажите https://")
                return None
            if not su.startswith("https://"):
                win.show_toast("URL подписки должен начинаться с https://")
                return None
            parts.extend(["--sub-url", su])
        return parts

    def _on_save_pol(*_):
        args = _build_save_args()
        if args is None:
            return
        _run_priv(
            ["vpn-save-settings", *args],
            "Сохраняю политику VPN / VPS…",
            "Политика VPN / VPS сохранена",
            on_ok=lambda: sub_url_row.set_text(""),
        )

    def _on_sync_now(*_):
        args = _build_save_args()
        if args is None:
            return
        _run_priv(
            ["vpn-sync", *args],
            "Проверяю подписку и подстраиваю VPS…",
            "Проверка и синхронизация завершены",
            on_ok=lambda: sub_url_row.set_text(""),
            timeout=60.0,
        )

    save_pol_btn.connect("clicked", _on_save_pol)
    sync_now_btn.connect("clicked", _on_sync_now)

    page.connect("map", lambda *_: _refresh_status())
    _refresh_status()
    return page
