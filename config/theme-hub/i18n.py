#!/usr/bin/env python3
"""
Система локализации (i18n) для Центра настроек (Theme Hub) и окружения рабочего стола
(Eww, SwayNC, системная локаль Linux).
Поддерживаемые языки интерфейса из коробки: Русский (ru), English (en).
Для добавления нового языка на GitHub достаточно добавить словарь в TRANSLATIONS.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

HOME = Path.home()
CFG = HOME / ".config"
STATE_PATH = CFG / "theme-hub" / "state.json"
LANG_CACHE = HOME / ".cache" / "eww" / "lang"
SWAYNC_CFG = CFG / "swaync" / "config.json"

SUPPORTED_UI_LANGS = [
    ("ru", "Русский (Russian)"),
    ("en", "English (Английский)"),
]

# Точный словарь переводов RU -> EN для всего интерфейса Центра настроек
EN_EXACT: dict[str, str] = {
    # Секции и навигация
    "Настройки": "Settings",
    "ОФОРМЛЕНИЕ": "APPEARANCE",
    "СИСТЕМА": "SYSTEM",
    "Темы": "Themes",
    "Макеты": "Layouts",
    "Шрифты": "Fonts",
    "Стекло и окна": "Glass & Windows",
    "Экран входа": "Lock & Login",
    "Дисплей": "Displays",
    "Питание и сон": "Power & Sleep",
    "Язык и время": "Language & Time",
    "Время и дата": "Date & Time",
    "Уведомления": "Notifications",
    "Горячие клавиши": "Keyboard Shortcuts",
    "Ввод и устройства": "Input & Devices",
    "Приложения и память": "Apps & Storage",
    "Приложения по умолчанию": "Default Apps",
    "Снимки и запись": "Screenshots & Recording",
    "Брандмауэр и сеть": "Firewall & Security",
    "Автозапуск и система": "Autostart & System",
    # Заголовки окон в разных макетах
    "Оформление системы · Theme Hub": "System Settings · Theme Hub",
    "Центр настроек · Theme Hub": "Control Center · Theme Hub",
    "[ THEME_HUB // ЭЛТ-ТЕРМИНАЛ ]": "[ THEME_HUB // CRT-TERMINAL ]",
    "╡ THEME HUB ▪ КИБЕР-СТЕКЛО ╞": "╡ THEME HUB ▪ CYBER-GLASS ╞",
    # Общие кнопки
    "Отмена": "Cancel",
    "Сохранить": "Save",
    "Создать": "Create",
    "+ Создать": "+ Create",
    "+ Добавить": "+ Add",
    "+ Добавить…": "+ Add…",
    "Применить": "Apply",
    "Сбросить": "Reset",
    "Удалить": "Uninstall",
    "Открыть": "Open",
    "Открыть папку": "Open Folder",
    "Импорт…": "Import…",
    "Экспорт…": "Export…",
    "Импорт JSON…": "Import JSON…",
    "Сгенерировать": "Generate",
    "Из темы": "From Theme",
    "Запустить": "Start",
    "Отменить": "Cancel",
    "Установить": "Set",
    "Обновить": "Refresh",
    "Оставить": "Keep Changes",
    "Откатить": "Revert Now",
    # Вкладка Темы
    "Цветовые пресеты": "Color Presets",
    "Синхронно обновляет Eww, Niri, SwayNC, Rofi, Kitty и экран блокировки": "Synchronizes colors across Eww, Niri, SwayNC, Rofi, Kitty, and Lock Screen",
    "Пользовательские темы и конфиги": "Custom Themes & Overrides",
    "Создание пресетов, импорт JSON и подключение собственных правил SCSS/KDL/CSS/Rasi": "Create presets, import JSON, and attach custom SCSS/KDL/CSS/Rasi rules",
    "Создать или импортировать тему": "Create or Import Theme",
    "Сохранить новый пресет в каталог тем или загрузить готовый .json": "Save a new preset to the catalog or load a .json file",
    "Конфиги-оверрайды активной темы": "Active Theme Override Files",
    "Автоподбор и акцент": "Wallpaper Palette & Accent",
    "Подобрать палитру под текущие обои": "Extract Palette from Current Wallpaper",
    "Извлекает основные оттенки активных обоев из Waypaper": "Generates a matching color theme from your active wallpaper",
    "Переопределить цвет акцента": "Override Accent Color",
    "Активный рабочий стол, ползунки, рамка фокуса и выделения": "Active workspace, sliders, focus ring, and highlights",
    "Сброс настроек оформления": "Reset Appearance Settings",
    "Возвращает стандартную тему, макет, шрифты, прозрачность и отступы": "Restores default theme, layout, fonts, opacity, and gaps",
    # Вкладка Макеты
    "Компоновка рабочего стола": "Desktop Layout",
    "Кардинально меняет расположение и форму панели Eww, стиль лаунчера Rofi и геометрию окон, сочетаясь с любой цветовой темой": "Transforms Eww bar geometry, Rofi launcher style, and window corners while matching any color theme",
    "Пользовательские и сторонние макеты": "Custom & Community Layouts",
    "Создать, загрузить или экспортировать макет": "Create, Import, or Export Layout",
    "Файлы-оверрайды активного макета": "Active Layout Override Files",
    "Параметры переключения макета": "Layout Switching Options",
    "Подстраивать геометрию под макет": "Apply Recommended Geometry per Layout",
    "Каталог всех макетов": "Layouts Directory",
    # Вкладка Шрифты
    "Интерфейс (Eww, SwayNC, Rofi, Hyprlock)": "Interface (Eww, SwayNC, Rofi, Lock Screen)",
    "Шрифт интерфейса": "UI Font Family",
    "Размер шрифта панели": "Bar & Menu Font Size",
    "Терминал (Kitty)": "Terminal (Kitty)",
    "Моноширинный шрифт": "Monospace Font Family",
    "Размер шрифта терминала": "Terminal Font Size",
    # Вкладка Стекло и окна
    "Прозрачность и размытие": "Opacity & Blur",
    "Непрозрачность панели": "Bar Opacity",
    "Непрозрачность меню и уведомлений": "Popups & Notifications Opacity",
    "Непрозрачность терминала Kitty": "Kitty Terminal Opacity",
    "Сила размытия (Blur в Niri)": "Background Blur Passes (Niri)",
    "Геометрия окон Niri": "Niri Window Geometry",
    "Отступы между окнами (Gaps)": "Window Gaps",
    "Скругление углов": "Corner Radius",
    "Цветная рамка активного окна": "Active Window Accent Border",
    "Анимации и физика движения": "Animations & Motion Physics",
    "Стиль анимаций": "Animation Preset",
    "Скорость анимаций": "Animation Speed",
    # Вкладка Экран входа
    "Режим и эффекты ASCII-экрана": "ASCII Lock & Login Effects",
    "Случайная анимация (Рандом)": "Randomize Animation",
    "Цветовая схема символов": "Character Color Mode",
    "ЭЛТ-сканлайны": "CRT Scanlines",
    "Проверить все этапы анимации прямо сейчас": "Preview Full Lock/Shatter Sequence",
    "▶ Предпросмотр": "▶ Preview",
    "Библиотека ASCII-анимаций": "ASCII Animation Library",
    "Пополнение видео и системный экран входа": "Add Videos & System Login (greetd)",
    "Добавить видео или GIF в библиотеку": "Add Video or GIF to Library",
    # Системные вкладки
    "Схема расположения мониторов": "Monitor Arrangement (Drag to Position)",
    "Перетаскивайте экраны мышью для настройки взаимного расположения (как в wdisplays)": "Drag displays with mouse to arrange layout (edges snap automatically)",
    "Параметры выбранного дисплея": "Selected Display Settings",
    "Активный дисплей": "Target Display",
    "Включить этот дисплей": "Enable Display Output",
    "Разрешение экрана": "Resolution",
    "Частота обновления (Гц)": "Refresh Rate (Hz)",
    "Пользовательский режим (Ш×В@Гц)": "Custom Mode (WxH@Hz)",
    "Масштаб интерфейса": "UI Scale",
    "Точный масштаб (дробный)": "Exact Fractional Scale",
    "Ориентация и отражение": "Rotation & Flip",
    "Позиция по X (логическая)": "Logical X Position",
    "Позиция по Y (логическая)": "Logical Y Position",
    "Адаптивная синхронизация (VRR / FreeSync)": "Variable Refresh Rate (VRR / FreeSync)",
    "Применить настройки дисплея": "Apply Display Configuration",
    "Яркость и ночной свет": "Brightness & Night Light",
    "Яркость подсветки": "Backlight Brightness",
    "Ночной свет (wlsunset)": "Night Light (wlsunset)",
    # Язык и время
    "Язык интерфейса и системы": "Interface & System Language",
    "Язык оболочки (Центр настроек, Eww, SwayNC)": "Desktop Shell Language (Settings, Eww, SwayNC)",
    "Переключает язык меню настроек, панели Eww и уведомлений мгновенно": "Switches Settings, Eww bar, and Notifications language immediately",
    "Системная локаль Linux (LANG)": "System Linux Locale (LANG)",
    "Применяется ко всем программам после перезахода в сессию (localectl)": "Applies to all applications on next session login (localectl)",
    "Текущее системное время": "Current System Time",
    "Синхронизация и часовой пояс": "Time Sync & Timezone",
    "Автосинхронизация времени по сети (NTP)": "Automatic Network Time (NTP)",
    "Часовой пояс": "Timezone",
    "Аппаратные часы (RTC) в локальном времени": "Hardware Clock (RTC) in Local Time",
    "Язык ввода и раскладка (Niri)": "Keyboard Layout & Switching (Niri)",
    "Переключение раскладки EN / RU": "Switch Keyboard Layout Shortcut",
    "Включать NumLock при старте": "Enable NumLock on Startup",
    # Питание
    "Режим производительности и батарея": "Performance Profile & Battery",
    "Состояние батареи и питания": "Battery & Power Telemetry",
    "Профиль питания": "Power Profile",
    "Лимит заряда батареи (ASUS)": "Battery Charge Limit (ASUS)",
    "Подсветка клавиатуры (ASUS)": "Keyboard Backlight (ASUS)",
    "Автоблокировка и сон (Hypridle)": "Idle & Sleep Timers (Hypridle)",
    "Приглушать экран": "Dim Screen After",
    "Блокировать экран": "Lock Screen After",
    "Выключать дисплей": "Turn Off Display After",
    "Сон от батареи": "Suspend on Battery After",
    "Применить расписание бездействия": "Apply Idle Timers",
    "Таймер выключения компьютера": "Shutdown Timer",
    "Текущий таймер": "Active Timer",
    "Быстрый запуск таймера": "Quick Timer Presets",
    "Своё время (минуты)": "Custom Duration (minutes)",
    # Уведомления
    "Управление уведомлениями (SwayNC)": "Notification Center (SwayNC)",
    "Режим «Не беспокоить» (DND)": "Do Not Disturb (DND)",
    "Проверка и очистка": "Test & Clear",
    "Тестовое уведомление": "Send Test Notification",
    "Очистить все": "Clear All",
    "Расположение и размеры": "Position & Dimensions",
    "Длительность показа и поведение": "Timeouts & Behavior",
    # Хоткеи
    "Хоткеи Niri": "Niri Keyboard Shortcuts",
    "Поиск по клавише, названию или команде…": "Search by key, title, or command…",
    # Ввод
    "Тачпад": "Touchpad",
    "Мышь и фокус окон": "Mouse & Window Focus",
    "Звук (PipeWire)": "Audio (PipeWire)",
    "Сеть и Bluetooth": "Network & Bluetooth",
    # Приложения и память
    "Дисковое пространство и очистка": "Disk Usage & Cleanup",
    "Установленные пакеты": "Installed Packages",
    "Кэш пакетов Pacman": "Pacman Package Cache",
    "Осиротевшие зависимости": "Orphaned Dependencies",
    "Корзина пользователя": "User Trash",
    "Очистить": "Clean",
    "Очистить кэш пакетов": "Clean Package Cache",
    "Удалить сирот": "Remove Orphans",
    "Очистить корзину": "Empty Trash",
    "Установленные приложения и пакеты": "Installed Applications & Packages",
    "Поиск приложения или пакета…": "Search installed app or package…",
    # Приложения по умолчанию и снимки
    "Стандартные программы (xdg-mime)": "Default Applications (xdg-mime)",
    "Веб-браузер": "Web Browser",
    "Файловый менеджер": "File Manager",
    "Видеоплеер": "Video Player",
    "Аудиоплеер": "Audio Player",
    "Просмотр изображений": "Image Viewer",
    "Документы PDF": "PDF Viewer",
    "Текстовый редактор": "Text Editor",
    "Снимки экрана (Niri и Satty)": "Screenshots (Niri & Satty)",
    "Сохранять скриншоты на диск": "Save Screenshots to Disk",
    "Папка сохранения скриншотов": "Screenshots Folder",
    "Запись видео с экрана (Screencast)": "Screen Recording (Screencast)",
    "Папка сохранения видеозаписей": "Screencasts Folder",
    "Частота кадров записи (FPS)": "Recording Frame Rate (FPS)",
    "Запись аудиодорожки": "Audio Recording Source",
    "Управление записью": "Recording Control",
    "Собрать готовый GitHub-репозиторий": "Build Portable GitHub Repository",
    "Собрать": "Build",
    # Фаервол
    "Межсетевой экран (nftables) и Portmaster": "System Firewall (nftables) & Portmaster",
    "Служба Portmaster": "Portmaster Application Firewall",
    "Системный брандмауэр (nftables)": "System Packet Filter (nftables)",
    "Включить защиту входящих подключений": "Block Unsolicited Incoming Connections",
    "Разрешённые входящие сервисы и порты": "Allowed Incoming Services & Ports",
    "Применить правила брандмауэра": "Apply Firewall Rules",
    "Открытые сетевые порты сейчас (ss)": "Currently Listening Network Ports (ss)",
    # Диспетчер устройств
    "Диспетчер устройств": "Device Manager",
    "Диспетчер устройств Linux": "Linux Device Manager",
    "Все устройства ПК, драйверы ядра, состояние питания и управление шинами": "All PC hardware, kernel drivers, power state & bus management",
    "Сводка оборудования": "Hardware Summary",
    "Только проблемные или отключённые": "Issues or Disabled Only",
    "Показывает устройства без загруженного драйвера или выключенные вручную": "Shows devices without a loaded driver or manually disabled",
    "Категории оборудования": "Hardware Categories",
    "Обновить шину": "Rescan Bus",
    "Свойства": "Properties",
    "Свойства устройства": "Device Properties",
    "Сведения об оборудовании": "Hardware Information",
    "Скопировать свойства": "Copy Properties",
    "Видеоадаптеры (GPU)": "Display Adapters (GPU)",
    "Процессоры": "Processors",
    "Сетевые адаптеры": "Network Adapters",
    "Звуковые устройства": "Sound & Audio Devices",
    "Диски и накопители": "Disk Drives & Storage",
    "USB-устройства и хабы": "USB Devices & Hubs",
    "Bluetooth и радиомодули": "Bluetooth & Radio Modules",
    "Камеры и видеозахват": "Cameras & Video Capture",
    "Устройства ввода": "Human Interface Devices",
    "Батарея и питание": "Battery & Power",
    "Системные устройства и мосты PCI": "System Devices & PCI Bridges",
    # Геймпады
    "Геймпады": "Gamepads",
    "Подключённые геймпады (USB / Bluetooth)": "Connected Gamepads (USB / Bluetooth)",
    "Нативный мониторинг, калибровка осей, мёртвая зона, вибрация и подсветка": "Native live tester, axis calibration, deadzone, vibration & LED lightbar",
    "Активный контроллер": "Active Controller",
    "Статус устройства": "Device Status",
    "Живой тестер стиков, триггеров и кнопок": "Live Sticks, Triggers & Buttons Tester",
    "Шевелите стиками, нажимайте триггеры и кнопки — отображается в реальном времени": "Move sticks, pull triggers & press buttons — updates in real time",
    "Калибровка осей и мёртвая зона": "Axis Calibration & Deadzone",
    "Мёртвая зона стиков (%)": "Stick Deadzone (%)",
    "Убирает дрифт стиков в центре (применяется на уровне ядра evdev)": "Eliminates center stick drift (applied at Linux evdev kernel level)",
    "Мастер калибровки стиков и триггеров": "Stick & Trigger Calibration Wizard",
    "Начать калибровку": "Start Calibration",
    "Сохранить калибровку": "Save Calibration",
    "Сбросить калибровку контроллера": "Reset Controller Calibration",
    "Возвращает заводские границы осей для текущего геймпада": "Restores factory axis bounds for the selected controller",
    "Вибрация и подсветка": "Vibration & Lightbar LED",
    "Проверка виброотдачи (Force Feedback)": "Vibration Test (Force Feedback)",
    "Посылает импульс на оба вибромотора геймпада": "Sends a rumble pulse to both vibration motors",
    "Тест вибрации": "Test Rumble",
    "Цвет подсветки (DualSense / DualShock 4)": "Lightbar Color (DualSense / DualShock 4)",
    "Доступно для контроллеров с RGB-индикатором": "Available for controllers with RGB lightbar",
    "Исправить подключение DualShock 4 (Bluetooth) и права LED": "Fix DualShock 4 Bluetooth Reconnect & LED Permissions",
    "Отключит ClassicBondedOnly в BlueZ (подключение с 1-го раза) и разрешит смену цвета панели без root": "Sets ClassicBondedOnly=false in BlueZ (connects on 1st try) & enables passwordless LED color control",
    "Исправить": "Fix Now",
    "Выбрать произвольный RGB-цвет панели": "Pick custom lightbar RGB color",
    # Обои
    "Обои": "Wallpapers",
    "Управление обоями (awww)": "Wallpaper Manager (awww)",
    "Работает без waypaper: мгновенное переключение, переходы и автовосстановление при входе": "Works without waypaper: instant switching, transitions & auto-restore on login",
    "Папка с обоями": "Wallpaper Folder",
    "Выбрать папку…": "Choose Folder…",
    "Установить отдельный файл": "Set Single Image File",
    "Выбрать файл…": "Choose File…",
    "Случайные обои": "Random Wallpaper",
    "Выбирает случайное изображение из текущей папки": "Picks a random image from the current folder",
    "Случайные": "Random",
    "Параметры отображения и перехода": "Display & Transition Options",
    "Применять к монитору": "Target Monitor",
    "Анимация смены обоев": "Transition Animation",
    "Длительность перехода (сек)": "Transition Duration (sec)",
    "Режим масштабирования": "Resize Mode",
    "Подстраивать цвета темы под обои": "Auto-match Theme Colors to Wallpaper",
    "Автоматически извлекает палитру и применяет её ко всему рабочему столу": "Automatically extracts palette and applies it across the desktop",
    "Галерея обоев": "Wallpaper Gallery",
    "Пересканировать": "Rescan",
    # Видеокарта (dGPU)
    "Видеокарта (dGPU)": "Graphics (dGPU)",
    "Состояние дискретной видеокарты (NVIDIA)": "Discrete GPU Status (NVIDIA)",
    "Реальное энергопотребление, температура, TDP и процессы, удерживающие карту": "Live power draw, temperature, TDP limit, and processes holding the GPU",
    "Процессы на dGPU": "Processes Using dGPU",
    "Освободить": "Release",
    "Перезапускает mpvpaper и swaync на встройке, чтобы отпустить dGPU": "Restarts mpvpaper and swaync on iGPU to release dGPU",
    "Управление питанием dGPU (загрузка / выгрузка)": "dGPU Power Control (Load / Unload)",
    "Активировать поддержку политики и TDP в системном таймере": "Enable Policy & TDP Support in System Timer",
    "Обновит /usr/local/bin/gpu-power-state.sh, чтобы 30-секундный таймер не сбрасывал выгрузку и TDP": "Updates /usr/local/bin/gpu-power-state.sh so the 30s timer preserves unload and TDP settings",
    "Применить патч": "Apply Patch",
    "Политика работы dGPU": "dGPU Power Policy",
    "Загрузить дискретную видеокарту": "Load Discrete GPU",
    "Возвращает NVIDIA на шину PCI и загружает драйвер": "Rescans PCI bus and loads NVIDIA driver",
    "Загрузить dGPU": "Load dGPU",
    "Выгрузить дискретную видеокарту (0 Вт)": "Unload Discrete GPU (0 W)",
    "Снимает NVIDIA с шины PCI — тишина и минимальный нагрев даже от сети": "Removes NVIDIA from PCI bus — silent operation even on AC power",
    "Выгрузить (0 Вт)": "Unload (0 W)",
    "Ограничение TDP (лимит мощности dGPU)": "TDP Power Limit (dGPU)",
    "Снижение лимита мощности резко уменьшает шум вентиляторов и температуру": "Lowering power limit significantly reduces fan noise and temperatures",
    "Лимит мощности TDP (Вт)": "TDP Power Limit (W)",
    "Применить TDP": "Apply TDP",
    "Тихий (55 Вт)": "Quiet (55 W)",
    "Баланс (80 Вт)": "Balanced (80 W)",
    "Стандарт (115 Вт)": "Standard (115 W)",
    "Макс (130 Вт)": "Max (130 W)",
    "Приоритет GPU для игр и приложений": "GPU Priority for Games & Apps",
    "Если dGPU загружена — приоритет на неё; если выгружена — автоматический запуск на встройке": "Uses dGPU when loaded; automatically falls back to iGPU when unloaded",
    "Глобальный режим gpu-run": "Global gpu-run Mode",
    "Параметр запуска для Steam / PortProton": "Launch Option for Steam / PortProton",
    "Копировать": "Copy",
    "Поиск игры или программы для назначения GPU…": "Search game or app to assign GPU…",
    # VPN / VPS (Xray)
    "VPN / VPS (Xray)": "VPN / VPS (Xray)",
    "Состояние VPN / VPS (Xray)": "VPN / VPS Status (Xray)",
    "Активный сервер, реальная проверка туннеля и управление службой xray.service": "Active server, live HTTPS tunnel health check & xray.service controls",
    "Проверить связь": "Test Connection",
    "Исправить системный автообновлятор Xray": "Fix System Xray Auto-Updater",
    "Заменит /usr/local/bin/xray-sub-update.py: отсеет фейковые узлы и включит проверку HTTPS 204": "Updates /usr/local/bin/xray-sub-update.py: filters bogus nodes & enables HTTPS 204 probe",
    "Установить фикс": "Install Fix",
    "Перезапустить": "Restart",
    "Остановить": "Stop",
    "Запустить": "Start",
    "Активный VPS-сервер": "Active VPS Server",
    "Откатить (.bak)": "Rollback (.bak)",
    "Последняя синхронизация": "Last Sync",
    "Системный прокси и локальные порты": "System Proxy & Local Ports",
    "Включает прокси для браузеров/GTK-приложений и показывает порты Xray": "Toggles proxy for browsers/GTK apps and shows local Xray ports",
    "Системный прокси (GNOME / Chromium / Firefox)": "System Proxy (GNOME / Chromium / Firefox)",
    "Направляет системный трафик приложений через локальный Xray (127.0.0.1:10809 / 10808)": "Routes desktop app traffic through local Xray (127.0.0.1:10809 / 10808)",
    "Локальные порты Xray": "Local Xray Ports",
    "Копировать env": "Copy env",
    "Свой VPS (импорт vless://) и обход блокировок": "Custom VPS (Import vless://) & DPI Bypass",
    "Вставьте ключ VLESS Reality/TLS вашего сервера — перед заменой туннель проверится автоматически": "Paste your server's vless:// Reality/TLS URI — tunnel is verified before replacing config",
    "Ключ подключения vless://…": "Connection URI vless://…",
    "Применить": "Apply",
    "Фрагментация TLS ClientHello (finalmask 10–20)": "TLS ClientHello Fragmentation (finalmask 10–20)",
    "Помогает обходить DPI при установлении Reality/TLS соединения": "Helps bypass DPI during Reality/TLS handshake",
    "Автоподстройка конфигурации VPS и подписка": "VPS Config Auto-Adaptation & Subscription",
    "Отслеживает изменения параметров вашего VPS и подстраивает конфиг без поломки рабочего туннеля": "Tracks VPS parameter changes and adapts config without breaking a working tunnel",
    "Режим работы с конфигурацией VPS": "VPS Config Sync Mode",
    "Автопроверка изменений по таймеру (каждые 4 ч)": "Auto-Check Changes on Timer (every 4h)",
    "Служба xray-sub-update.timer проверяет подписку и подстраивает изменившийся VPS": "xray-sub-update.timer checks subscription and adapts updated VPS configs",
    "Автопереключение при падении текущего узла": "Auto-Failover When Current Node Drops",
    "Только на узел, прошедший реальную проверку HTTPS 204": "Switches only to a node verified via live HTTPS 204 check",
    "URL подписки (оставьте пустым, чтобы не менять)": "Subscription URL (leave empty to keep unchanged)",
    "Фильтр локации / имени (например NL, DE)": "Location / Name Filter (e.g. NL, DE)",
    "Применить политику и проверить сейчас": "Save Policy & Sync Now",
    "Сохраняет параметры синхронизации и проверяет обновления VPS": "Saves sync policy and checks for VPS updates",
    "Сохранить политику": "Save Policy",
    "Подстроить сейчас": "Sync & Adapt Now",
    "Узлы из подписки (проверенные кэшем)": "Cached Subscription Nodes",
    "Выберите конкретный сервер подписки вручную или закрепите основной VPS": "Manually select a subscription server or pin your primary VPS",
    "Выбрать": "Select",
    "Перевод всех процессов (встройка ↔ dGPU) и уведомления": "Migrate All Processes (iGPU ↔ dGPU) & Notifications",
    "Принудительно переносит запущенные приложения между GPU и предлагает перевод на встройку при отключении зарядки": "Force-migrates running apps between GPUs and prompts to switch to iGPU on battery",
    "Принудительный приоритет для всех приложений": "Force Priority for All Applications",
    "Перевести все процессы на встройку (iGPU)": "Move All Processes to iGPU",
    "Перезапускает приложения с dGPU на встройке, освобождая dGPU для выгрузки (0 Вт)": "Restarts dGPU-holding apps on iGPU so dGPU can be unloaded to 0 W",
    "Всё на iGPU": "All to iGPU",
    "Перевести тяжёлые приложения на dGPU (NVIDIA)": "Move Heavy Apps to dGPU (NVIDIA)",
    "Перезапускает браузер, Steam, Telegram, Spotify и др. на дискретной видеокарте": "Restarts browser, Steam, Telegram, Spotify, etc. on discrete GPU",
    "Тяжёлые на dGPU": "Heavy to dGPU",
    "Уведомлять при отключении зарядки о процессах на dGPU": "Notify on Battery When Apps Hold dGPU",
    "Показывает уведомление с кнопкой «Перезапустить на встройке» для выгрузки dGPU в 0 Вт": "Shows an interactive notification to restart holding apps on iGPU (0 W)",
    "Предлагать перевод на dGPU при подключении к сети": "Offer Moving to dGPU on AC Power",
    "Если при подключении зарядки тяжёлые приложения работают на встройке": "Prompts when heavy apps are still running on iGPU after plugging in AC",
    "Настроить все игры и тяжёлые приложения в режим «Авто»": "Configure All Games & Heavy Apps to Auto Mode",
    "Обернёт Steam, PortProton, игры, Firefox, Telegram, Spotify, Vesktop в gpu-run (сохранит LD_AUDIT / прокси)": "Wraps Steam, PortProton, games, Firefox, Telegram, Spotify, Vesktop with gpu-run (preserves LD_AUDIT / proxy)",
    "Настроить всё": "Configure All",
    # Автозапуск и О системе
    "Сводка о системе и резервная копия": "System Summary & Config Backup",
    "Экспорт всех конфигов оформления (.zip)": "Backup / Export Dotfiles (.zip)",
    "Упаковывает niri, eww, rofi, swaync, kitty, theme-hub и ascii-lock в один архив": "Packs niri, eww, rofi, swaync, kitty, theme-hub, and ascii-lock into a portable archive",
    "Экспортировать .zip…": "Export .zip…",
    "Автозапуск программ (Niri)": "Startup Applications (Niri)",
    "Системные и пользовательские службы": "Background Services",
}

EN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^Назначенные комбинации \((\d+)\)$"), r"Assigned Shortcuts (\1)"),
    (re.compile(r"^Найдено пакетов: (\d+) · (.+)$"), r"Packages shown: \1 · \2"),
    (re.compile(r"^Открытые порты \((\d+)\)$"), r"Listening Ports (\1)"),
    (re.compile(r"^Автозапуск при входе \((\d+)\)$"), r"Startup Commands (\1)"),
]


def get_ui_lang() -> str:
    try:
        if LANG_CACHE.is_file():
            v = LANG_CACHE.read_text(encoding="utf-8").strip()
            if v in ("ru", "en"):
                return v
        if STATE_PATH.is_file():
            d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            v = d.get("lang", "ru")
            if v in ("ru", "en"):
                return v
    except Exception:
        pass
    return "ru"


def tr(text: str, lang: str | None = None) -> str:
    if not text:
        return text
    lg = lang or get_ui_lang()
    if lg == "ru":
        return text
    if text in EN_EXACT:
        return EN_EXACT[text]
    for pat, repl in EN_PATTERNS:
        m = pat.match(text)
        if m:
            return pat.sub(repl, text)
    return text


def translate_widget_tree(widget: Gtk.Widget, lang: str) -> None:
    """Рекурсивно переводит живое дерево GTK4/Adwaita виджетов RU <-> EN на лету."""
    if widget is None:
        return

    # Сохраняем исходные русские строки при первом обходе
    orig: dict[str, str] | None = getattr(widget, "_orig_i18n", None)
    if orig is None:
        orig = {}
        if isinstance(widget, Adw.PreferencesPage):
            orig["title"] = widget.get_title() or ""
        if isinstance(widget, Adw.PreferencesGroup):
            orig["title"] = widget.get_title() or ""
            orig["desc"] = widget.get_description() or ""
        if isinstance(widget, Adw.PreferencesRow):
            orig["title"] = widget.get_title() or ""
        if isinstance(widget, Adw.ActionRow):
            orig["sub"] = widget.get_subtitle() or ""
        if isinstance(widget, Adw.WindowTitle):
            orig["title"] = widget.get_title() or ""
            orig["sub"] = widget.get_subtitle() or ""
        if isinstance(widget, Gtk.Label):
            orig["label"] = widget.get_label() or ""
        if isinstance(widget, Gtk.Button):
            orig["btn_lbl"] = widget.get_label() or ""
        if isinstance(widget, Gtk.SearchEntry):
            orig["ph"] = widget.get_placeholder_text() or ""
        tp = widget.get_tooltip_text()
        if tp:
            orig["tip"] = tp
        widget._orig_i18n = orig

    # Применяем перевод (с учётом Pango markup в Adw заголовках, где '&' нужно экранировать)
    def _esc(s: str) -> str:
        return s.replace("&amp;", "&").replace("&", "&amp;") if "&" in s else s

    if isinstance(widget, Adw.PreferencesRow):
        widget.set_use_markup(False)

    if "title" in orig and orig["title"]:
        t_val = tr(orig["title"], lang)
        if isinstance(widget, Adw.PreferencesGroup):
            t_val = _esc(t_val)
        widget.set_title(t_val)
    if "desc" in orig and orig["desc"] and isinstance(widget, Adw.PreferencesGroup):
        widget.set_description(_esc(tr(orig["desc"], lang)))
    if "sub" in orig and orig["sub"]:
        if isinstance(widget, (Adw.ActionRow, Adw.WindowTitle)):
            widget.set_subtitle(tr(orig["sub"], lang))
    if "label" in orig and orig["label"] and isinstance(widget, Gtk.Label):
        # Не трогаем динамические часы, числовые индикаторы и внутренние метки Adw-строк
        if not widget.has_css_class("big-clock-lbl") and not widget.has_css_class("numeric") and not widget.get_use_markup():
            widget.set_label(tr(orig["label"], lang))
    if "btn_lbl" in orig and orig["btn_lbl"] and isinstance(widget, Gtk.Button):
        widget.set_label(tr(orig["btn_lbl"], lang))
    if "ph" in orig and orig["ph"] and isinstance(widget, Gtk.SearchEntry):
        widget.set_placeholder_text(tr(orig["ph"], lang))
    if "tip" in orig and orig["tip"]:
        widget.set_tooltip_text(tr(orig["tip"], lang))

    # Обходим дочерние элементы (включая внутренние списки Adw)
    child = widget.get_first_child()
    while child is not None:
        translate_widget_tree(child, lang)
        child = child.get_next_sibling()


def sync_desktop_lang(lang: str) -> None:
    """Синхронизирует выбранный язык (ru/en) с Eww и SwayNC."""
    lang = "en" if lang == "en" else "ru"
    LANG_CACHE.parent.mkdir(parents=True, exist_ok=True)
    LANG_CACHE.write_text(lang + "\n", encoding="utf-8")

    # Сохраняем в state.json
    try:
        if STATE_PATH.is_file():
            d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            d["lang"] = lang
            tmp = STATE_PATH.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, STATE_PATH)
    except Exception:
        pass

    # Обновляем Eww (ui_lang + дата)
    try:
        bar_tick = CFG / "eww" / "scripts" / "bar-tick.sh"
        dt = ""
        if bar_tick.is_file():
            r = subprocess.run([str(bar_tick)], capture_output=True, text=True, timeout=1.5)
            dt = (r.stdout or "").strip()
        cmd = ["eww", "update", f"ui_lang={lang}"]
        if dt:
            cmd.append(f"date_text={dt}")
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass

    # Обновляем подписи в SwayNC
    try:
        if SWAYNC_CFG.is_file():
            sc = json.loads(SWAYNC_CFG.read_text(encoding="utf-8"))
            wc = sc.setdefault("widget-config", {})
            if lang == "en":
                sc["text-empty"] = "No Notifications"
                wc.setdefault("title", {})["text"] = "Notifications"
                wc["title"]["button-text"] = "Clear All"
                wc.setdefault("dnd", {})["text"] = "Do Not Disturb"
                wc.setdefault("inhibitors", {})["text"] = "Inhibitors"
                wc["inhibitors"]["button-text"] = "Clear All"
            else:
                sc["text-empty"] = "Нет уведомлений"
                wc.setdefault("title", {})["text"] = "Уведомления"
                wc["title"]["button-text"] = "Очистить"
                wc.setdefault("dnd", {})["text"] = "Не беспокоить"
                wc.setdefault("inhibitors", {})["text"] = "Блокировки сна"
                wc["inhibitors"]["button-text"] = "Очистить"
            tmp = SWAYNC_CFG.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(sc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, SWAYNC_CFG)
            subprocess.Popen(["swaync-client", "-R"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def list_installed_locales() -> tuple[list[str], str]:
    cur = os.environ.get("LANG", "ru_RU.UTF-8")
    try:
        r = subprocess.run(["localectl", "status"], capture_output=True, text=True, timeout=2.0)
        for ln in (r.stdout or "").splitlines():
            if "LANG=" in ln:
                cur = ln.split("LANG=", 1)[1].split()[0].strip()
                break
    except Exception:
        pass

    locs: list[str] = []
    try:
        r = subprocess.run(["locale", "-a"], capture_output=True, text=True, timeout=2.0)
        for ln in (r.stdout or "").splitlines():
            s = ln.strip()
            if "utf8" in s.lower() or "utf-8" in s.lower():
                norm = re.sub(r"\.utf8$", ".UTF-8", s, flags=re.IGNORECASE)
                if norm != "C.UTF-8" and norm not in locs:
                    locs.append(norm)
    except Exception:
        pass
    if cur and cur not in locs:
        locs.insert(0, cur)
    return locs or ["ru_RU.UTF-8", "en_US.UTF-8"], cur


def set_system_locale(locale_name: str) -> tuple[bool, str]:
    cmd = ["localectl", "set-locale", f"LANG={locale_name}"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=4.0)
    if r.returncode == 0:
        return True, "OK"
    if shutil.which("pkexec"):
        r2 = subprocess.run(["pkexec"] + cmd, capture_output=True, text=True, timeout=30.0)
        return r2.returncode == 0, (r2.stderr or r2.stdout or "").strip()
    return False, (r.stderr or r.stdout or "").strip()
