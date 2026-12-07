#!/usr/bin/env python3
"""
Гид и быстрый старт Niri (GTK4 + Libadwaita).
Открывается автоматически при первом входе (пока включён показ при старте),
либо в любой момент по Super+F1 / из меню приложений / из Центра настроек.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

HOME = Path.home()
HUB_DIR = Path(__file__).resolve().parent
WELCOME_STATE_PATH = HUB_DIR / "welcome.json"


def load_welcome_state() -> dict:
    if WELCOME_STATE_PATH.is_file():
        try:
            d = json.loads(WELCOME_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return {"show_on_startup": bool(d.get("show_on_startup", True))}
        except Exception:
            pass
    return {"show_on_startup": True}


def save_welcome_state(data: dict) -> None:
    try:
        WELCOME_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = WELCOME_STATE_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, WELCOME_STATE_PATH)
    except OSError:
        pass


# Быстрый выход до импорта GTK4 (~3 мс), если вызван из автозапуска и показ отключён
if "--autostart" in sys.argv and not load_welcome_state().get("show_on_startup", True):
    raise SystemExit(0)

# Держим окно строго на встройке, чтобы не мешать выгрузке dGPU в 0 Вт
os.environ.setdefault("DRI_PRIME", "0")
os.environ.setdefault("GSK_RENDERER", "gl")
if Path("/usr/share/glvnd/egl_vendor.d/50_mesa.json").is_file():
    os.environ["__EGL_VENDOR_LIBRARY_FILENAMES"] = "/usr/share/glvnd/egl_vendor.d/50_mesa.json"
for _icd in ("/usr/share/vulkan/icd.d/radeon_icd.json", "/usr/share/vulkan/icd.d/intel_icd.json"):
    if Path(_icd).is_file():
        os.environ["VK_DRIVER_FILES"] = _icd
        os.environ["VK_ICD_FILENAMES"] = _icd
        break

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))
import apply as engine  # noqa: E402


HOTKEY_GROUPS: list[tuple[str, list[tuple[list[str], str, str]]]] = [
    (
        "Запуск и меню",
        [
            (["Super", "D"], "Меню приложений", "Поиск и запуск установленных программ"),
            (["Super", "T"], "Терминал", "Открыть терминал Kitty"),
            (["Super", "E"], "Файлы", "Открыть файловый менеджер"),
            (["Super", "Alt", "T"], "Настройки", "Темы, макеты, экран, звук, геймпады и система"),
            (["Super", "F1"], "Гид и шпаргалка", "Открыть это окно в любой момент"),
        ],
    ),
    (
        "Окна и рабочие столы",
        [
            (["Super", "Q"], "Закрыть окно", "Принудительно убить зависшее: Super + Shift + Q"),
            (["Super", "← / →"], "Соседнее окно", "Также работает Super + Shift + Колесо мыши"),
            (["Super", "Ctrl", "← / →"], "Передвинуть окно", "Поменять местами окна в ленте"),
            (["Super", "R"], "Ширина окна", "Переключает 33% → 50% → 67% экрана"),
            (["Super", "F"], "Развернуть окно", "Полный экран без рамок и панели: Super + Shift + F"),
            (["Super", "V"], "Плавающее окно", "Открепить окно, чтобы двигать мышью как в Windows"),
            (["Super", "O"], "Обзор окон", "Показать все открытые окна и рабочие столы"),
            (["Super", "1…9"], "Рабочий стол", "Листать столы мышью: Super + Колесо"),
        ],
    ),
    (
        "Система и скриншоты",
        [
            (["Alt", "Shift"], "Смена раскладки", "Или клик мышью по индикатору RU / EN на панели"),
            (["Super", "P"], "Скриншот области", "С редактором и стрелками: Super + Alt + P"),
            (["Super", "Alt", "V"], "Буфер обмена", "История скопированного текста и картинок"),
            (["Super", "N"], "Уведомления", "Открыть центр уведомлений и режим «Не беспокоить»"),
            (["Super", "Alt", "L"], "Блокировка экрана", "Заблокировать сессию (ASCII-Lock)"),
        ],
    ),
]

ESSENTIAL_APPS: list[dict] = [
    {
        "pkg": "steam",
        "bins": ["steam"],
        "title": "Steam",
        "subtitle": "Запуск игр Windows через встроенный Proton",
        "icon": "input-gaming-symbolic",
    },
    {
        "pkg": "lutris",
        "bins": ["lutris"],
        "title": "Lutris",
        "subtitle": "Epic Games, GOG, EA App и сторонние игры",
        "icon": "applications-games-symbolic",
    },
    {
        "pkg": "telegram-desktop",
        "bins": ["Telegram", "telegram-desktop"],
        "title": "Telegram",
        "subtitle": "Мессенджер",
        "icon": "mail-send-symbolic",
    },
    {
        "pkg": "discord",
        "bins": ["discord", "vesktop"],
        "title": "Discord",
        "subtitle": "Голосовой и текстовый чат (также определяет Vesktop)",
        "icon": "audio-input-microphone-symbolic",
    },
    {
        "pkg": "firefox",
        "bins": ["firefox"],
        "title": "Firefox",
        "subtitle": "Браузер",
        "icon": "web-browser-symbolic",
    },
    {
        "pkg": "vlc",
        "bins": ["vlc"],
        "title": "VLC",
        "subtitle": "Видеоплеер для любых форматов",
        "icon": "multimedia-video-player-symbolic",
    },
    {
        "pkg": "obs-studio",
        "bins": ["obs"],
        "title": "OBS Studio",
        "subtitle": "Запись экрана и стриминг",
        "icon": "camera-video-symbolic",
    },
    {
        "pkg": "qbittorrent",
        "bins": ["qbittorrent"],
        "title": "qBittorrent",
        "subtitle": "Торрент-клиент без рекламы",
        "icon": "folder-download-symbolic",
    },
    {
        "pkg": "libreoffice-fresh",
        "bins": ["libreoffice", "soffice"],
        "title": "LibreOffice",
        "subtitle": "Документы, таблицы и презентации (Word / Excel)",
        "icon": "x-office-document-symbolic",
    },
]


def _is_app_installed(item: dict) -> bool:
    for b in item.get("bins", []):
        if shutil.which(b):
            return True
    rc = subprocess.run(
        ["pacman", "-Qi", item["pkg"]],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode
    return rc == 0


def _build_css() -> str:
    st = engine.load_state()
    themes = engine.load_all_themes()
    th = themes.get(st.get("theme", "tokyo-night")) or next(iter(themes.values()), {})
    bg = th.get("bg", "#111217")
    bg_alt = th.get("bg_alt", "#1b1d26")
    fg = th.get("fg", "#e6e8ee")
    muted = th.get("muted", "#9499ad")
    accent = th.get("accent", "#7aa2f7")
    urgent = th.get("urgent", "#f7768e")

    return f"""
    @define-color accent_bg_color {accent};
    @define-color accent_color {accent};
    @define-color window_bg_color {bg};
    @define-color window_fg_color {fg};
    @define-color view_bg_color {bg};
    @define-color headerbar_bg_color {bg_alt};
    @define-color card_bg_color {bg_alt};

    window.welcome-window {{
        background-color: {bg};
        color: {fg};
    }}
    .hero-box {{
        background: alpha({accent}, 0.10);
        border: 1px solid alpha({accent}, 0.28);
        border-radius: 12px;
        padding: 16px 20px;
    }}
    .hero-title {{
        font-size: 18px;
        font-weight: 800;
        color: {fg};
    }}
    .hero-sub {{
        font-size: 13px;
        color: {muted};
    }}
    .mode-card {{
        background-color: {bg_alt};
        border: 1px solid alpha({fg}, 0.10);
        border-radius: 12px;
        padding: 14px 16px;
        transition: all 140ms ease;
    }}
    .mode-card:hover {{
        border-color: alpha({accent}, 0.55);
    }}
    .mode-card.active {{
        border: 2px solid {accent};
        background-color: alpha({accent}, 0.12);
    }}
    .mode-title {{
        font-size: 14px;
        font-weight: 700;
        color: {fg};
    }}
    .mode-sub {{
        font-size: 12px;
        color: {muted};
    }}
    .keycap {{
        background-color: alpha({fg}, 0.10);
        border: 1px solid alpha({fg}, 0.22);
        border-bottom-width: 2px;
        border-radius: 6px;
        padding: 3px 8px;
        font-family: monospace;
        font-size: 12px;
        font-weight: 700;
        color: {fg};
    }}
    .key-plus {{
        color: {muted};
        font-size: 11px;
        font-weight: 600;
    }}
    .badge-installed {{
        background-color: alpha({accent}, 0.16);
        color: {accent};
        border-radius: 6px;
        padding: 3px 9px;
        font-size: 12px;
        font-weight: 700;
    }}
    .welcome-footer {{
        background-color: {bg_alt};
        border-top: 1px solid alpha({fg}, 0.08);
        padding: 10px 18px;
    }}
    .danger-note {{
        color: {urgent};
    }}
    """


class WelcomeWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app)
        self.add_css_class("welcome-window")
        self.set_title("Гид и быстрый старт · Niri")
        self.set_default_size(820, 650)

        self._wstate = load_welcome_state()
        self._last_tiling_layout = self._detect_initial_tiling_layout()
        self._mode_cards: dict[str, Gtk.Button] = {}
        self._app_checks: dict[str, tuple[Gtk.CheckButton | None, Adw.ActionRow, Gtk.Box]] = {}
        self._installing = False

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        self.toast_overlay = Adw.ToastOverlay()
        toolbar = Adw.ToolbarView()
        self.toast_overlay.set_child(toolbar)
        self.set_content(self.toast_overlay)

        header = Adw.HeaderBar()
        self.stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)
        toolbar.add_top_bar(header)

        self._build_start_tab()
        self._build_keys_tab()
        self._build_games_tab()
        self._build_apps_tab()

        toolbar.set_content(self.stack)
        toolbar.add_bottom_bar(self._build_footer())

    def _detect_initial_tiling_layout(self) -> str:
        cur = engine.load_state().get("layout", "floating-islands")
        return cur if cur != "bottom-dock" else "floating-islands"

    def _on_key_pressed(self, _ctrl, keyval, _keycode, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def show_toast(self, text: str) -> None:
        self.toast_overlay.add_toast(Adw.Toast(title=text))

    def _open_hub(self, page_id: str | None = None) -> None:
        cmd = [str(HUB_DIR / "launch.sh")]
        if page_id:
            cmd.extend(["--page", page_id])
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    # ---------------- ВКЛАДКА 1: СТАРТ ----------------
    def _build_start_tab(self) -> None:
        page = Adw.PreferencesPage()

        hero_grp = Adw.PreferencesGroup()
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        hero.add_css_class("hero-box")
        t_lbl = Gtk.Label(label="Добро пожаловать в Niri", xalign=0.0)
        t_lbl.add_css_class("hero-title")
        s_lbl = Gtk.Label(
            label="Всё управление строится вокруг клавиши Super (Win) и мыши. Никакой обязательной возни с терминалом.",
            xalign=0.0,
            wrap=True,
        )
        s_lbl.add_css_class("hero-sub")
        hero.append(t_lbl)
        hero.append(s_lbl)
        hero_grp.add(hero)
        page.add(hero_grp)

        style_grp = Adw.PreferencesGroup(
            title="Выберите привычный вид панели",
            description="Переключается мгновенно · ещё 6 вариантов есть в Настройках → Макеты",
        )
        cards_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
        cards_row.append(
            self._make_mode_card(
                "tiling",
                "Парящие панели (Niri)",
                "Верхняя панель и максимум места для окон",
            )
        )
        cards_row.append(
            self._make_mode_card(
                "windows",
                "Нижний таскбар (как в Windows)",
                "Кнопка Пуск ⊞ слева, трей и часы внизу",
            )
        )
        style_grp.add(cards_row)
        page.add(style_grp)
        self._sync_mode_cards()

        how_grp = Adw.PreferencesGroup(
            title="Как устроен тайлинг Niri за 30 секунд",
        )
        concepts = [
            (
                "preferences-system-windows-symbolic",
                "Окна встают лентой по горизонтали",
                "Новые окна не закрывают старые, а аккуратно добавляются справа",
            ),
            (
                "input-mouse-symbolic",
                "Лента легко крутится мышью и клавишами",
                "Super + ← / → или Super + Shift + Колесо мыши плавно листает окна",
            ),
            (
                "window-new-symbolic",
                "Любое окно можно сделать обычным плавающим",
                "Super + V открепляет окно, чтобы двигать его мышью как в Windows",
            ),
            (
                "help-about-symbolic",
                "Шпаргалка всегда под рукой",
                "Super + F1, кнопка «?» в Настройках или «Гид Niri» в меню программ",
            ),
        ]
        for icon_name, title, sub in concepts:
            row = Adw.ActionRow(title=title, subtitle=sub)
            row.add_prefix(Gtk.Image.new_from_icon_name(icon_name))
            how_grp.add(row)
        page.add(how_grp)

        quick_grp = Adw.PreferencesGroup(title="Быстрая настройка под себя")
        qbox = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            max_children_per_line=4,
            min_children_per_line=2,
            column_spacing=8,
            row_spacing=8,
        )
        for label, pid in (
            ("Темы и цвета", "themes"),
            ("Живые обои", "wallpapers"),
            ("Монитор и Гц", "display"),
            ("Все макеты", "layouts"),
        ):
            btn = Gtk.Button(label=label)
            btn.connect("clicked", lambda _b, p=pid: self._open_hub(p))
            qbox.append(btn)
        quick_grp.add(qbox)
        page.add(quick_grp)

        self.stack.add_titled_with_icon(page, "start", "Старт", "go-home-symbolic")

    def _make_mode_card(self, key: str, title: str, subtitle: str) -> Gtk.Button:
        btn = Gtk.Button()
        btn.add_css_class("mode-card")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        tl = Gtk.Label(label=title, xalign=0.0, wrap=True)
        tl.add_css_class("mode-title")
        sl = Gtk.Label(label=subtitle, xalign=0.0, wrap=True)
        sl.add_css_class("mode-sub")
        box.append(tl)
        box.append(sl)
        btn.set_child(box)
        btn.connect("clicked", self._on_mode_clicked, key)
        self._mode_cards[key] = btn
        return btn

    def _sync_mode_cards(self) -> None:
        cur = engine.load_state().get("layout", "floating-islands")
        is_win = cur == "bottom-dock"
        for k, btn in self._mode_cards.items():
            if (k == "windows" and is_win) or (k == "tiling" and not is_win):
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")

    def _on_mode_clicked(self, _btn: Gtk.Button, key: str) -> None:
        st = engine.load_state()
        layouts = engine.load_all_layouts()
        cur = st.get("layout", "floating-islands")
        if cur != "bottom-dock":
            self._last_tiling_layout = cur

        target = "bottom-dock" if key == "windows" else self._last_tiling_layout
        lay = layouts.get(target)
        if not lay:
            return
        st["layout"] = target
        if st.get("apply_layout_defaults", True) and isinstance(lay.get("defaults"), dict):
            for k in ("gaps", "radius", "blur_passes", "active_border"):
                if k in lay["defaults"]:
                    st[k] = lay["defaults"][k]
        engine.save_state(st)
        self._sync_mode_cards()

        def _bg():
            engine.apply_all(st, themes=engine.load_all_themes(), layouts=layouts)

        threading.Thread(target=_bg, daemon=True).start()
        self.show_toast(
            "Включён нижний таскбар (Windows)" if key == "windows" else "Включены парящие панели Niri"
        )

    # ---------------- ВКЛАДКА 2: КЛАВИШИ ----------------
    def _build_keys_tab(self) -> None:
        page = Adw.PreferencesPage()

        for grp_title, items in HOTKEY_GROUPS:
            grp = Adw.PreferencesGroup(title=grp_title)
            for keys, title, sub in items:
                row = Adw.ActionRow(title=title, subtitle=sub)
                kbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5, valign=Gtk.Align.CENTER)
                for idx, k in enumerate(keys):
                    if idx > 0:
                        plus = Gtk.Label(label="+")
                        plus.add_css_class("key-plus")
                        kbox.append(plus)
                    kl = Gtk.Label(label=k)
                    kl.add_css_class("keycap")
                    kbox.append(kl)
                row.add_suffix(kbox)
                grp.add(row)
            page.add(grp)

        edit_grp = Adw.PreferencesGroup()
        edit_row = Adw.ActionRow(
            title="Хотите поменять клавиши под себя?",
            subtitle="Любую комбинацию можно переназначить в пару кликов",
        )
        ebtn = Gtk.Button(label="Переназначить клавиши", valign=Gtk.Align.CENTER)
        ebtn.connect("clicked", lambda _b: self._open_hub("hotkeys"))
        edit_row.add_suffix(ebtn)
        edit_grp.add(edit_row)
        page.add(edit_grp)

        self.stack.add_titled_with_icon(
            page, "keys", "Клавиши", "preferences-desktop-keyboard-shortcuts-symbolic"
        )

    # ---------------- ВКЛАДКА 3: ИГРЫ ----------------
    def _build_games_tab(self) -> None:
        page = Adw.PreferencesPage()

        steam_grp = Adw.PreferencesGroup(
            title="Как запускать игры с Windows",
            description="Большинство игр запускаются через Proton без ручной настройки",
        )

        r_steam = Adw.ActionRow(
            title="1. Включите Proton в Steam",
            subtitle="Steam → Настройки → Совместимость → включить Steam Play для всех продуктов (Proton Experimental)",
        )
        r_steam.add_prefix(Gtk.Image.new_from_icon_name("input-gaming-symbolic"))
        s_btn = Gtk.Button(label="Открыть Steam", valign=Gtk.Align.CENTER)
        s_btn.connect("clicked", self._on_launch_steam)
        r_steam.add_suffix(s_btn)
        steam_grp.add(r_steam)

        r_epic = Adw.ActionRow(
            title="2. Игры из Epic Games, GOG и сторонних лаунчеров",
            subtitle="Ставьте Lutris (во вкладке «Программы») или Heroic Games Launcher",
        )
        r_epic.add_prefix(Gtk.Image.new_from_icon_name("applications-games-symbolic"))
        steam_grp.add(r_epic)

        r_eac = Adw.ActionRow(
            title="3. Совместимость и античиты (EAC / BattlEye)",
            subtitle="Статус любой игры за секунду проверяется на protondb.com и areweanticheatyet.com",
        )
        r_eac.add_prefix(Gtk.Image.new_from_icon_name("security-high-symbolic"))
        p_btn = Gtk.Button(label="ProtonDB", valign=Gtk.Align.CENTER)
        p_btn.connect(
            "clicked",
            lambda _b: subprocess.Popen(["xdg-open", "https://www.protondb.com"], start_new_session=True),
        )
        r_eac.add_suffix(p_btn)
        steam_grp.add(r_eac)
        page.add(steam_grp)

        hw_grp = Adw.PreferencesGroup(title="Геймпады и видеокарта")

        r_pad = Adw.ActionRow(
            title="DualShock 4, DualSense и Xbox",
            subtitle="Короткое нажатие кнопки PS открывает Steam Big Picture · для игр без поддержки Sony есть эмуляция Xbox 360",
        )
        r_pad.add_prefix(Gtk.Image.new_from_icon_name("input-gaming-symbolic"))
        pad_btn = Gtk.Button(label="Геймпады", valign=Gtk.Align.CENTER)
        pad_btn.connect("clicked", lambda _b: self._open_hub("gamepad"))
        r_pad.add_suffix(pad_btn)
        hw_grp.add(r_pad)

        r_gpu = Adw.ActionRow(
            title="Гибридные ноутбуки (встройка + дискретная GPU)",
            subtitle="От розетки игры автоматически идут на дискретной карте; от батареи лок DXVK_FRAME_RATE=60 %command% бережёт заряд",
        )
        r_gpu.add_prefix(Gtk.Image.new_from_icon_name("video-display-symbolic"))
        gpu_btn = Gtk.Button(label="Видеокарта", valign=Gtk.Align.CENTER)
        gpu_btn.connect("clicked", lambda _b: self._open_hub("gpu"))
        r_gpu.add_suffix(gpu_btn)
        hw_grp.add(r_gpu)

        page.add(hw_grp)
        self.stack.add_titled_with_icon(page, "games", "Игры", "input-gaming-symbolic")

    def _on_launch_steam(self, _btn: Gtk.Button) -> None:
        if not shutil.which("steam"):
            self.stack.set_visible_child_name("apps")
            self.show_toast("Steam ещё не установлен — отметьте его и нажмите «Установить»")
            return
        cmd = ["gpu-run", "steam"] if shutil.which("gpu-run") else ["steam"]
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.show_toast("Запускаю Steam…")

    # ---------------- ВКЛАДКА 4: ПРОГРАММЫ ----------------
    def _build_apps_tab(self) -> None:
        page = Adw.PreferencesPage()

        self._apps_grp = Adw.PreferencesGroup(
            title="Базовые программы в 1 клик",
            description="Отметьте нужные программы и нажмите «Установить выбранные» (без ручного ввода команд)",
        )

        for item in ESSENTIAL_APPS:
            pkg = item["pkg"]
            row = Adw.ActionRow(title=item["title"], subtitle=item["subtitle"])
            row.add_prefix(Gtk.Image.new_from_icon_name(item["icon"]))
            suffix_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
            row.add_suffix(suffix_box)
            self._app_checks[pkg] = (None, row, suffix_box)
            self._apps_grp.add(row)

        page.add(self._apps_grp)

        act_grp = Adw.PreferencesGroup()
        act_row = Adw.ActionRow(
            title="Установка из официальных репозиториев",
            subtitle="Откроется окно загрузки pacman — введите пароль администратора один раз",
        )
        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, valign=Gtk.Align.CENTER)
        sel_btn = Gtk.Button(label="Отметить все недостающие")
        sel_btn.connect("clicked", self._on_select_all_missing)
        self._install_btn = Gtk.Button(label="Установить выбранные")
        self._install_btn.add_css_class("suggested-action")
        self._install_btn.connect("clicked", self._on_install_selected)
        btns.append(sel_btn)
        btns.append(self._install_btn)
        act_row.add_suffix(btns)
        act_grp.add(act_row)
        page.add(act_grp)

        self._refresh_apps_status()
        self.stack.add_titled_with_icon(page, "apps", "Программы", "system-software-install-symbolic")

    def _refresh_apps_status(self) -> None:
        for item in ESSENTIAL_APPS:
            pkg = item["pkg"]
            _, row, suffix_box = self._app_checks[pkg]
            while child := suffix_box.get_first_child():
                suffix_box.remove(child)

            if _is_app_installed(item):
                badge = Gtk.Label(label="✓ Установлено")
                badge.add_css_class("badge-installed")
                suffix_box.append(badge)
                row.set_activatable(False)
                self._app_checks[pkg] = (None, row, suffix_box)
            else:
                chk = Gtk.CheckButton(valign=Gtk.Align.CENTER)
                suffix_box.append(chk)
                row.set_activatable_widget(chk)
                self._app_checks[pkg] = (chk, row, suffix_box)

    def _on_select_all_missing(self, _btn: Gtk.Button) -> None:
        count = 0
        for chk, _, _ in self._app_checks.values():
            if chk is not None:
                chk.set_active(True)
                count += 1
        if count == 0:
            self.show_toast("Все программы из списка уже установлены")

    def _on_install_selected(self, _btn: Gtk.Button) -> None:
        if self._installing:
            return
        pkgs = [pkg for pkg, (chk, _, _) in self._app_checks.items() if chk is not None and chk.get_active()]
        if not pkgs:
            self.show_toast("Отметьте хотя бы одну программу для установки")
            return

        if not shutil.which("pacman"):
            self.show_toast("Пакетный менеджер pacman не найден")
            return

        term = next((t for t in ("kitty", "foot", "alacritty") if shutil.which(t)), None)
        if not term:
            self.show_toast("Не найден терминал для показа прогресса установки")
            return

        self._installing = True
        self._install_btn.set_sensitive(False)
        pkg_str = " ".join(pkgs)
        sh_cmd = (
            f"echo '==> Установка: {pkg_str}'; echo ''; "
            f"sudo pacman -S --needed {pkg_str}; "
            "echo ''; read -rp 'Готово! Нажмите Enter для закрытия окна...' _"
        )
        if term == "kitty":
            argv = ["kitty", "--title", "Установка программ", "bash", "-lc", sh_cmd]
        else:
            argv = [term, "-e", "bash", "-lc", sh_cmd]

        def _wait_worker():
            try:
                proc = subprocess.Popen(argv, start_new_session=True)
                proc.wait()
            finally:
                GLib.idle_add(self._on_install_finished)

        threading.Thread(target=_wait_worker, daemon=True).start()

    def _on_install_finished(self) -> bool:
        self._installing = False
        self._install_btn.set_sensitive(True)
        self._refresh_apps_status()
        self.show_toast("Статус программ обновлён")
        return False

    # ---------------- НИЖНЯЯ ПАНЕЛЬ ----------------
    def _build_footer(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        bar.add_css_class("welcome-footer")

        self._autostart_chk = Gtk.CheckButton(label="Показывать при входе в систему")
        self._autostart_chk.set_active(bool(self._wstate.get("show_on_startup", True)))
        self._autostart_chk.connect("toggled", self._on_autostart_toggled)
        bar.append(self._autostart_chk)

        spacer = Gtk.Box(hexpand=True)
        bar.append(spacer)

        hub_btn = Gtk.Button(label="Открыть Настройки")
        hub_btn.connect("clicked", lambda _b: self._open_hub())
        bar.append(hub_btn)

        close_btn = Gtk.Button(label="Готово")
        close_btn.add_css_class("suggested-action")
        close_btn.connect("clicked", lambda _b: self.close())
        bar.append(close_btn)
        return bar

    def _on_autostart_toggled(self, chk: Gtk.CheckButton) -> None:
        self._wstate["show_on_startup"] = bool(chk.get_active())
        save_welcome_state(self._wstate)


class WelcomeApp(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id="org.desktop.NiriWelcome",
            flags=Gio.ApplicationFlags.NON_UNIQUE,
        )
        self.win: WelcomeWindow | None = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        provider = Gtk.CssProvider()
        provider.load_from_string(_build_css())
        disp = Gdk.Display.get_default()
        if disp is not None:
            Gtk.StyleContext.add_provider_for_display(
                disp,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1,
            )

    def do_activate(self):
        if self.win is None:
            self.win = WelcomeWindow(self)
        self.win.present()


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--autostart"]
    app = WelcomeApp()
    raise SystemExit(app.run(argv))
