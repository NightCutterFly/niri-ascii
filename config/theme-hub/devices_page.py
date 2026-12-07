#!/usr/bin/env python3
"""
«Диспетчер устройств» (Device Manager) в стиле Windows для Центра настроек (Theme Hub):
  - Иерархия по категориям (Видеоадаптеры, Процессоры, Сеть, Звук, Диски, USB, Радио/BT, Камеры, Ввод, Питание, PCI)
  - Живой поиск по имени, драйверу, VID:PID, адресу шины + фильтр проблемных/отключённых устройств
  - Карточка «Свойства устройства» (драйвер ядра, модули, путь sysfs, состояние питания D0/D3cold, копирование)
  - Управление: вкл/выкл USB-устройств (sysfs authorized), блокировка/разблокировка радиомодулей (rfkill),
    обновление шины (udevadm trigger)
"""

from __future__ import annotations

import glob
import json
import os
from pathlib import Path
import re
import shutil
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

import i18n
import system_pages as sp


def _read_txt(path: str | Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _pkexec(cmd_str: str) -> tuple[bool, str]:
    return sp.run_privileged_script(cmd_str, timeout=30.0)


def _parse_lspci_all() -> list[dict]:
    rc, out, _ = sp.run_cmd(["lspci", "-Dnnk"], timeout=4.0)
    if rc != 0 or not out:
        return []
    devs: list[dict] = []
    cur: dict | None = None
    for raw in out.splitlines():
        if not raw.startswith("\t") and not raw.startswith(" "):
            m = re.match(r"^([0-9a-fA-F:.]+)\s+([^:]+):\s+(.+)$", raw)
            if not m:
                continue
            addr, cls_raw, name_raw = m.groups()
            id_m = re.search(r"\[([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\]", name_raw)
            hw_id = id_m.group(1) if id_m else ""
            clean_name = re.sub(r"\s*\[[0-9a-fA-F]{4}:[0-9a-fA-F]{4}\]", "", name_raw).strip()
            clean_cls = re.sub(r"\s*\[[0-9a-fA-F]{4}\]", "", cls_raw).strip()
            sys_p = f"/sys/bus/pci/devices/{addr}"
            pwr = _read_txt(f"{sys_p}/power_state")
            cur = {
                "addr": addr,
                "class": clean_cls,
                "name": clean_name,
                "hw_id": hw_id,
                "driver": "",
                "modules": "",
                "subsystem": "",
                "sysfs": sys_p if os.path.exists(sys_p) else "",
                "power_state": pwr,
            }
            devs.append(cur)
        elif cur is not None:
            s = raw.strip()
            if s.startswith("Kernel driver in use:"):
                cur["driver"] = s.split(":", 1)[1].strip()
            elif s.startswith("Kernel modules:"):
                cur["modules"] = s.split(":", 1)[1].strip()
            elif s.startswith("Subsystem:"):
                cur["subsystem"] = s.split(":", 1)[1].strip()
    return devs


def _collect_all_devices() -> list[tuple[str, str, list[dict]]]:
    """Собирает все устройства по категориям: [(cat_title, icon_name, [device_dicts])]."""
    pci = _parse_lspci_all()
    gpus: list[dict] = []
    net_devs: list[dict] = []
    audio_devs: list[dict] = []
    pci_other: list[dict] = []

    for d in pci:
        cl = d["class"].lower()
        is_bridge = any(k in cl for k in ("bridge", "iommu", "host", "ram memory", "signal processing", "encryption"))
        warn = (not d["driver"]) and (not is_bridge)
        pwr_s = f" · Питание: {d['power_state']}" if d["power_state"] else ""
        drv_s = d["driver"] or "без драйвера"
        item = {
            "name": d["name"],
            "subtitle": i18n.tr(f"Драйвер: {drv_s} · PCI {d['addr']} · [{d['hw_id']}]{pwr_s}"),
            "driver": d["driver"] or "—",
            "modules": d["modules"] or "—",
            "addr": f"PCI {d['addr']}",
            "hw_id": d["hw_id"] or "—",
            "sysfs": d["sysfs"] or "—",
            "power": d["power_state"] or "—",
            "status": "Внимание: драйвер не загружен" if warn else "Работает нормально",
            "problem": warn,
            "kind": "pci",
            "extra": d["subsystem"],
        }
        if any(k in cl for k in ("vga", "3d controller", "display controller")):
            # Определим /dev/dri/cardX если есть
            drm_cards = glob.glob(f"/sys/bus/pci/devices/{d['addr']}/drm/card*")
            if drm_cards:
                item["extra"] = f"DRM: /dev/dri/{os.path.basename(drm_cards[0])}"
            gpus.append(item)
        elif any(k in cl for k in ("network", "ethernet", "wireless", "wi-fi")):
            net_devs.append(item)
        elif any(k in cl for k in ("audio", "multimedia")):
            audio_devs.append(item)
        else:
            pci_other.append(item)

    # Процессоры
    cpus: list[dict] = []
    cpu_model = "CPU"
    cpu_threads = os.cpu_count() or 1
    try:
        for ln in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.startswith("model name"):
                cpu_model = ln.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    s_drv = _read_txt("/sys/devices/system/cpu/cpu0/cpufreq/scaling_driver") or "—"
    s_gov = _read_txt("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor") or "—"
    cpus.append({
        "name": f"{cpu_model} ({cpu_threads} потоков)",
        "subtitle": f"Драйвер частот: {s_drv} · Профиль: {s_gov}",
        "driver": s_drv,
        "modules": "—",
        "addr": "CPU0..N",
        "hw_id": "—",
        "sysfs": "/sys/devices/system/cpu",
        "power": s_gov,
        "status": "Работает нормально",
        "problem": False,
        "kind": "cpu",
        "extra": f"Логических ядер: {cpu_threads}",
    })

    # Диски (lsblk)
    disks: list[dict] = []
    rc_b, out_b, _ = sp.run_cmd(["lsblk", "-d", "-J", "-o", "NAME,MODEL,SIZE,TRAN,TYPE,ROTA"], timeout=3.0)
    if rc_b == 0 and out_b:
        try:
            for b in json.loads(out_b).get("blockdevices", []):
                if b.get("type") != "disk" or str(b.get("name", "")).startswith("zram"):
                    continue
                nm = b.get("name", "")
                model = (b.get("model") or nm).strip()
                size = b.get("size") or "?"
                tran = (b.get("tran") or "block").upper()
                kind_s = "HDD" if b.get("rota") else "SSD/NVMe"
                disks.append({
                    "name": f"{model} ({size})",
                    "subtitle": f"/dev/{nm} · {tran} · {kind_s}",
                    "driver": tran.lower(),
                    "modules": "—",
                    "addr": f"/dev/{nm}",
                    "hw_id": "—",
                    "sysfs": f"/sys/block/{nm}",
                    "power": "Активен",
                    "status": "Работает нормально",
                    "problem": False,
                    "kind": "disk",
                    "extra": f"Тип: {kind_s}, объём: {size}",
                })
        except Exception:
            pass

    # USB-устройства из sysfs
    usb_devs: list[dict] = []
    for udir in sorted(glob.glob("/sys/bus/usb/devices/*")):
        bn = os.path.basename(udir)
        if ":" in bn or not os.path.isfile(f"{udir}/idVendor"):
            continue
        vid = _read_txt(f"{udir}/idVendor")
        pid = _read_txt(f"{udir}/idProduct")
        prod = _read_txt(f"{udir}/product")
        mfg = _read_txt(f"{udir}/manufacturer")
        speed = _read_txt(f"{udir}/speed")
        auth = _read_txt(f"{udir}/authorized")
        if prod and mfg and mfg.lower() not in prod.lower():
            title = f"{mfg} {prod}"
        else:
            title = prod or mfg or f"USB Device {vid}:{pid}"
        # Драйвер интерфейса
        if_drvs = []
        for ifd in glob.glob(f"{udir}/{bn}:*/driver"):
            if_drvs.append(os.path.basename(os.path.realpath(ifd)))
        drv = ", ".join(sorted(set(if_drvs))) or "usb"
        is_off = (auth == "0")
        is_hub = bn.startswith("usb") or "root hub" in title.lower()
        usb_devs.append({
            "name": title,
            "subtitle": f"USB {bn} · [{vid}:{pid}] · {speed or '?'} Мбит/с · Драйвер: {drv}" + (" · [ОТКЛЮЧЕНО]" if is_off else ""),
            "driver": drv,
            "modules": "—",
            "addr": f"USB {bn}",
            "hw_id": f"{vid}:{pid}",
            "sysfs": udir,
            "power": "Отключено" if is_off else "Включено",
            "status": "Отключено пользователем" if is_off else "Работает нормально",
            "problem": is_off,
            "kind": "usb",
            "usb_id": bn,
            "usb_authorized": not is_off,
            "can_toggle": not is_hub,
            "extra": f"Скорость шины: {speed} Мбит/с" if speed else "",
        })

    # Радиомодули (Bluetooth / Wi-Fi rfkill)
    radios: list[dict] = []
    rc_r, out_r, _ = sp.run_cmd(["rfkill", "-J"], timeout=2.0)
    if rc_r == 0 and out_r:
        try:
            for rf in json.loads(out_r).get("rfkilldevices", []):
                rid = rf.get("id")
                rtype = str(rf.get("type", "radio"))
                rdev = str(rf.get("device", ""))
                soft = str(rf.get("soft", "unblocked")) == "blocked"
                hard = str(rf.get("hard", "unblocked")) == "blocked"
                blocked = soft or hard
                st_txt = "Аппаратно заблокирован" if hard else ("Отключён (Soft block)" if soft else "Включён")
                radios.append({
                    "name": f"{rtype.upper()} ({rdev})",
                    "subtitle": f"rfkill #{rid} · {st_txt}",
                    "driver": rtype,
                    "modules": "—",
                    "addr": f"rfkill:{rid}",
                    "hw_id": rdev,
                    "sysfs": f"/sys/class/rfkill/rfkill{rid}",
                    "power": st_txt,
                    "status": st_txt,
                    "problem": blocked,
                    "kind": "rfkill",
                    "rfkill_id": str(rid),
                    "rfkill_blocked": soft,
                    "extra": f"Soft: {'blocked' if soft else 'ok'}, Hard: {'blocked' if hard else 'ok'}",
                })
        except Exception:
            pass

    # Камеры (video4linux)
    cams: list[dict] = []
    seen_cams: set[str] = set()
    for vdir in sorted(glob.glob("/sys/class/video4linux/video*")):
        vname = _read_txt(f"{vdir}/name") or os.path.basename(vdir)
        dev_node = f"/dev/{os.path.basename(vdir)}"
        if vname in seen_cams:
            continue
        seen_cams.add(vname)
        cams.append({
            "name": vname,
            "subtitle": f"{dev_node} · Video4Linux2",
            "driver": "uvcvideo",
            "modules": "—",
            "addr": dev_node,
            "hw_id": "—",
            "sysfs": vdir,
            "power": "Готова",
            "status": "Работает нормально",
            "problem": False,
            "kind": "cam",
            "extra": dev_node,
        })

    # Устройства ввода
    inputs: list[dict] = []
    seen_inp: set[str] = set()
    for ev in sorted(glob.glob("/sys/class/input/event*")):
        name = _read_txt(f"{ev}/device/name")
        if not name or name in seen_inp:
            continue
        seen_inp.add(name)
        vid = _read_txt(f"{ev}/device/id/vendor")
        pid = _read_txt(f"{ev}/device/id/product")
        bus = _read_txt(f"{ev}/device/id/bustype")
        bus_lbl = {"0003": "USB", "0005": "Bluetooth", "0011": "PS/2", "0018": "I2C", "0019": "Platform"}.get(bus, bus or "HID")
        inputs.append({
            "name": name,
            "subtitle": f"/dev/input/{os.path.basename(ev)} · {bus_lbl} · [{vid}:{pid}]",
            "driver": bus_lbl,
            "modules": "—",
            "addr": f"/dev/input/{os.path.basename(ev)}",
            "hw_id": f"{vid}:{pid}",
            "sysfs": ev,
            "power": "Активно",
            "status": "Работает нормально",
            "problem": False,
            "kind": "input",
            "extra": f"Шина: {bus_lbl}",
        })

    # Батарея и питание
    power_devs: list[dict] = []
    for pdir in sorted(glob.glob("/sys/class/power_supply/*")):
        bn = os.path.basename(pdir)
        ptype = _read_txt(f"{pdir}/type") or "Power"
        st = _read_txt(f"{pdir}/status")
        cap = _read_txt(f"{pdir}/capacity")
        online = _read_txt(f"{pdir}/online")
        health = ""
        try:
            ef = int(_read_txt(f"{pdir}/energy_full") or _read_txt(f"{pdir}/charge_full") or 0)
            ed = int(_read_txt(f"{pdir}/energy_full_design") or _read_txt(f"{pdir}/charge_full_design") or 0)
            if ef > 0 and ed > 0:
                health = f" · Здоровье: {min(100, round(ef * 100 / ed))}%"
        except ValueError:
            pass
        if ptype == "Battery":
            sub = f"Заряд: {cap or '?'}% · {st or '?'}{health}"
        else:
            sub = f"{ptype} · {'Подключено' if online == '1' else 'Отключено'}"
        power_devs.append({
            "name": f"{bn} ({ptype})",
            "subtitle": sub,
            "driver": "acpi",
            "modules": "—",
            "addr": bn,
            "hw_id": "—",
            "sysfs": pdir,
            "power": st or ("AC Online" if online == "1" else "Offline"),
            "status": "Работает нормально",
            "problem": False,
            "kind": "power",
            "extra": sub,
        })

    return [
        ("Видеоадаптеры (GPU)", "video-display-symbolic", gpus),
        ("Процессоры", "computer-symbolic", cpus),
        ("Сетевые адаптеры", "network-wireless-symbolic", net_devs),
        ("Звуковые устройства", "audio-card-symbolic", audio_devs),
        ("Диски и накопители", "drive-harddisk-symbolic", disks),
        ("USB-устройства и хабы", "drive-removable-media-symbolic", usb_devs),
        ("Bluetooth и радиомодули", "bluetooth-active-symbolic", radios),
        ("Камеры и видеозахват", "camera-web-symbolic", cams),
        ("Устройства ввода", "input-mouse-symbolic", inputs),
        ("Батарея и питание", "battery-good-symbolic", power_devs),
        ("Системные устройства и мосты PCI", "applications-system-symbolic", pci_other),
    ]


def _show_device_properties(win, dev: dict, on_refresh):
    dlg = Adw.Window(transient_for=win, modal=True)
    dlg.set_title(i18n.tr("Свойства устройства"))
    dlg.set_default_size(520, 420)

    tb = Adw.ToolbarView()
    hb = Adw.HeaderBar()
    hb.set_title_widget(Adw.WindowTitle(title=dev["name"][:46], subtitle=dev["addr"]))
    tb.add_top_bar(hb)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    box.set_margin_top(16)
    box.set_margin_bottom(16)
    box.set_margin_start(16)
    box.set_margin_end(16)

    grp = Adw.PreferencesGroup(title=i18n.tr("Сведения об оборудовании"))
    rows_data = [
        ("Устройство", dev["name"]),
        ("Статус", dev["status"]),
        ("Драйвер ядра", dev["driver"]),
        ("Доступные модули", dev["modules"]),
        ("Адрес / порт", dev["addr"]),
        ("Идентификатор (VID:PID)", dev["hw_id"]),
        ("Состояние питания", dev["power"]),
        ("Путь sysfs", dev["sysfs"]),
    ]
    if dev.get("extra"):
        rows_data.append(("Дополнительно", str(dev["extra"])))

    for k, v in rows_data:
        r = Adw.ActionRow(title=i18n.tr(k), subtitle=str(v))
        r.set_use_markup(False)
        grp.add(r)

    scroll = Gtk.ScrolledWindow(vexpand=True)
    scroll.set_child(grp)
    box.append(scroll)

    btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)

    copy_btn = Gtk.Button(label=i18n.tr("Скопировать свойства"))
    def _copy(*_):
        txt = "\n".join(f"{k}: {v}" for k, v in rows_data)
        Gdk.Display.get_default().get_clipboard().set(txt)
        win.show_toast("Свойства устройства скопированы")
    copy_btn.connect("clicked", _copy)
    btn_bar.append(copy_btn)

    if dev.get("kind") == "usb" and dev.get("can_toggle"):
        en = bool(dev.get("usb_authorized", True))
        tog_btn = Gtk.Button(label=i18n.tr("Отключить USB" if en else "Включить USB"))
        tog_btn.add_css_class("destructive-action" if en else "suggested-action")
        def _tog_usb(*_):
            val = "0" if en else "1"
            uid = dev["usb_id"]
            def _w():
                ok, err = _pkexec(f"echo {val} > /sys/bus/usb/devices/{uid}/authorized")
                GLib.idle_add(lambda: (
                    win.show_toast("Состояние USB изменено" if ok else f"Ошибка: {err[:60]}"),
                    dlg.close(),
                    on_refresh(),
                    False,
                )[3])
            threading.Thread(target=_w, daemon=True).start()
        tog_btn.connect("clicked", _tog_usb)
        btn_bar.append(tog_btn)

    elif dev.get("kind") == "rfkill":
        blocked = bool(dev.get("rfkill_blocked", False))
        rf_btn = Gtk.Button(label=i18n.tr("Включить модуль" if blocked else "Отключить модуль"))
        rf_btn.add_css_class("suggested-action" if blocked else "destructive-action")
        def _tog_rf(*_):
            act = "unblock" if blocked else "block"
            rc, _, err = sp.run_cmd(["rfkill", act, dev["rfkill_id"]], timeout=3.0)
            win.show_toast("Состояние радиомодуля изменено" if rc == 0 else f"Ошибка: {err[:60]}")
            dlg.close()
            on_refresh()
        rf_btn.connect("clicked", _tog_rf)
        btn_bar.append(rf_btn)

    close_btn = Gtk.Button(label=i18n.tr("Закрыть"))
    close_btn.connect("clicked", lambda *_: dlg.close())
    btn_bar.append(close_btn)

    box.append(btn_bar)
    tb.set_content(box)
    dlg.set_content(tb)
    dlg.present()


def build_devices_page(win) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title="Диспетчер устройств", icon_name="applications-system-symbolic")
    all_cats: list[tuple[str, str, list[dict]]] = []

    # 1. Панель управления и поиск
    top_group = Adw.PreferencesGroup(
        title="Диспетчер устройств Linux",
        description="Оборудование, драйверы и управление питанием",
    )
    hdr_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
    udev_btn = Gtk.Button(label="Обновить шину")
    udev_btn.set_tooltip_text("Пересканировать оборудование через udevadm trigger")
    rescan_btn = Gtk.Button(label="Обновить")
    rescan_btn.add_css_class("suggested-action")
    hdr_btns.append(udev_btn)
    hdr_btns.append(rescan_btn)
    top_group.set_header_suffix(hdr_btns)
    page.add(top_group)

    summary_row = Adw.ActionRow(title="Сводка оборудования", subtitle="Сканирование устройств…")
    summary_row.set_use_markup(False)
    top_group.add(summary_row)

    search_entry = Gtk.SearchEntry(placeholder_text="Поиск по названию, драйверу, VID:PID или PCI/USB адресу…")
    top_group.add(search_entry)

    prob_switch = Adw.SwitchRow(
        title="Только проблемные или отключённые",
        subtitle="Устройства без драйвера или отключённые вручную",
    )
    top_group.add(prob_switch)

    # 2. Дерево категорий
    tree_group = Adw.PreferencesGroup(title="Категории оборудования")
    page.add(tree_group)
    tree_widgets: list[Gtk.Widget] = []

    def _clear_tree():
        for w in tree_widgets:
            tree_group.remove(w)
        tree_widgets.clear()

    def _render_tree(*_):
        _clear_tree()
        q = search_entry.get_text().strip().lower()
        only_prob = bool(prob_switch.get_active())

        total_devs = sum(len(ds) for _, _, ds in all_cats)
        total_probs = sum(sum(1 for d in ds if d.get("problem")) for _, _, ds in all_cats)
        summary_row.set_subtitle(i18n.tr(
            f"Всего устройств: {total_devs} · Категорий: {sum(1 for _, _, ds in all_cats if ds)} · "
            f"Требуют внимания / отключены: {total_probs}"
        ))

        shown_cats = 0
        for cat_title, icon_nm, devs in all_cats:
            filtered = []
            for d in devs:
                if only_prob and not d.get("problem"):
                    continue
                if q:
                    blob = f"{d['name']} {d['subtitle']} {d['driver']} {d['hw_id']} {d['addr']} {cat_title}".lower()
                    if q not in blob:
                        continue
                filtered.append(d)
            if not filtered:
                continue

            shown_cats += 1
            exp = Adw.ExpanderRow(
                title=f"{i18n.tr(cat_title)} ({len(filtered)})",
                icon_name=icon_nm,
            )
            exp.set_use_markup(False)
            # При поиске или для ключевых категорий (GPU, Сеть, Диски) разворачиваем сразу
            if q or only_prob or cat_title in ("Видеоадаптеры (GPU)", "Сетевые адаптеры", "Диски и накопители"):
                exp.set_expanded(True)

            for dev in filtered:
                r = Adw.ActionRow(title=dev["name"], subtitle=dev["subtitle"])
                r.set_use_markup(False)
                if dev.get("problem"):
                    warn_ico = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
                    warn_ico.set_tooltip_text(dev["status"])
                    r.add_prefix(warn_ico)
                prop_btn = Gtk.Button(label=i18n.tr("Свойства"), valign=Gtk.Align.CENTER)
                prop_btn.add_css_class("flat")
                prop_btn.connect("clicked", lambda _b, d=dev: _show_device_properties(win, d, _scan_async))
                r.add_suffix(prop_btn)
                exp.add_row(r)

            tree_group.add(exp)
            tree_widgets.append(exp)

        if shown_cats == 0:
            empty_r = Adw.ActionRow(
                title=i18n.tr("Устройства не найдены"),
                subtitle=i18n.tr("Измените поисковый запрос или отключите фильтр проблемных устройств"),
            )
            tree_group.add(empty_r)
            tree_widgets.append(empty_r)

    def _scan_async(*_):
        summary_row.set_subtitle("Сканирование оборудования…")
        def _w():
            cats = _collect_all_devices()
            def _done():
                all_cats.clear()
                all_cats.extend(cats)
                _render_tree()
                return False
            GLib.idle_add(_done)
        threading.Thread(target=_w, daemon=True).start()

    def _on_udev_trigger(*_):
        def _w():
            ok, err = _pkexec("udevadm trigger --action=change")
            GLib.idle_add(lambda: (
                win.show_toast("Шина устройств пересканирована (udev)" if ok else f"Ошибка: {err[:60]}"),
                _scan_async(),
                False,
            )[2])
        threading.Thread(target=_w, daemon=True).start()

    rescan_btn.connect("clicked", _scan_async)
    udev_btn.connect("clicked", _on_udev_trigger)
    search_entry.connect("search-changed", _render_tree)
    prob_switch.connect("notify::active", _render_tree)

    _scan_async()
    return page
