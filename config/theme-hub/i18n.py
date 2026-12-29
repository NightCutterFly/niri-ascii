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
SUPPRESS_SIGNALS = False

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
    "Основной дисплей": "Primary Display",
    "Панель Eww, уведомления SwayNC, фокус Niri и XWayland": "Eww bar, SwayNC notifications, Niri startup focus & XWayland",
    "Основной дисплей: авто": "Primary display: auto",
    "Режим отображения (как Win+P)": "Display Projection Mode (Win+P)",
    "Быстрое переключение между экраном ноутбука и внешним монитором": "Quickly switch between laptop screen and external monitor",
    "Только экран ПК": "PC Screen Only",
    "Расширить": "Extend",
    "Только внешний": "Second Screen Only",
    "Дублировать": "Duplicate",
    "Виджеты и поведение панели Eww": "Eww Bar Widgets & Behavior",
    "Отдельное управление кнопкой поиска и раскрытием виджетов при наведении (помогает экономить место при большом масштабе)": "Toggle search button and hover-to-expand widgets independently (saves space at higher display scaling)",
    "Кнопка поиска (лупа) в панели": "Search Button (Magnifier) in Bar",
    "Показывать иконку быстрого запуска лаунчера рядом с рабочими столами": "Show quick launcher icon next to workspaces",
    "Всплывающие рабочие столы": "Hover-Expand Workspaces",
    "Показывать только номер экрана и раскрывать все рабочие столы при наведении": "Show screen number only and expand all workspaces on hover",
    "Всплывающий ползунок яркости": "Hover-Expand Brightness Slider",
    "Сворачивать до иконки и раскрывать ползунок при наведении": "Collapse to icon and reveal slider on hover",
    "Всплывающий ползунок звука": "Hover-Expand Volume Slider",
    "Лаунчер": "Launcher",
    "Активный лаунчер": "Active Launcher",
    "Определяет, что открывается по Mod+D и кнопке поиска (лупа) в панели Eww": "Controls what opens on Mod+D and the Eww bar search button",
    "Режим лаунчера": "Launcher Mode",
    "Проверить лаунчер": "Test Launcher",
    "Открывает выбранный лаунчер прямо сейчас для предпросмотра": "Opens the active launcher immediately for preview",
    "Открыть сейчас": "Open Now",
    "Встроенные пресеты Rofi": "Built-in Rofi Presets",
    "Выберите готовую раскладку и стиль из коллекции config/rofi/launchers": "Pick a layout and style from config/rofi/launchers",
    "Тип раскладки": "Layout Type",
    "Стиль оформления": "Visual Style",
    "Активировать выбранный пресет": "Activate Selected Preset",
    "Переключит режим на «Rofi — встроенный пресет»": "Switches mode to built-in Rofi preset",
    "Применить пресет": "Apply Preset",
    "Свои конфиги Rofi и сторонние лаунчеры": "Custom Rofi Configs & Launchers",
    "Загрузите собственный файл .rasi или исполняемый скрипт (.sh / .py) в ~/.config/rofi/custom": "Upload your own .rasi theme or executable script (.sh / .py) to ~/.config/rofi/custom",
    "Загрузить свой лаунчер": "Upload Custom Launcher",
    "Поддерживаются .rasi (темы Rofi), .sh и .py (сторонние скрипты)": "Supports .rasi (Rofi themes), .sh and .py (custom scripts)",
    "+ Загрузить": "+ Upload",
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
    "Собрать пакет": "Build Repo",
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
    # Боковая панель (обновлённые)
    "Видеокарта": "Graphics (GPU)",
    # Макеты (layouts/*.json)
    "Парящие таблетки": "Floating Islands",
    "Раздельные стеклянные модули сверху · Широкая витрина приложений 6×3": "Separate glass modules on top · Wide 6×3 app showcase",
    "ВЕРХ · СТЕКЛО": "TOP · GLASS",
    "Нижний таскбар (Windows)": "Bottom Taskbar (Windows)",
    "Сплошная непрозрачная панель задач внизу · Питание и «Пуск» слева, часы и трей справа": "Solid bottom taskbar · Power & Start on the left, clock & tray on the right",
    "НИЗ · WINDOWS": "BOTTOM · WINDOWS",
    "Кибер-тайлинг": "Cyber Tiling",
    "Сплошная полоса от края до края · Острые углы 0px с рамкой · Быстрый список Raycast": "Full-width top bar · Sharp 0px bordered corners · Raycast-style launcher",
    "ВЕРХ · 0PX SHARP": "TOP · 0PX SHARP",
    "Капсулы Dynamic Island": "Dynamic Island Capsules",
    "Три сгруппированных круглых острова · Мягкие углы 18px · Лаунчер в стиле Spotlight": "Three grouped rounded islands · Soft 18px corners · Spotlight launcher",
    "ВЕРХ · ОСТРОВА": "TOP · ISLANDS",
    "ЭЛТ-терминал (ASCII)": "CRT Terminal (ASCII)",
    "Терминальные рамки и сканлайны в стиле ASCII-локскрина · Живые спарклайны CPU/GPU, эквалайзер и ЭЛТ-Rofi": "Terminal borders & CRT scanlines · Live CPU/GPU sparklines, equalizer & CRT Rofi",
    "ВЕРХ · ASCII CRT": "TOP · ASCII CRT",
    "Кибер-стекло (ASCII)": "Cyber-Glass (ASCII)",
    "Парящее стекло со сканлайнами и ASCII-акцентами · Живые спарклайны CPU/GPU, эквалайзер и HUD-Rofi": "Floating glass with scanlines & ASCII accents · Live sparklines, equalizer & HUD Rofi",
    "ВЕРХ · CYBER HUD": "TOP · CYBER HUD",
    # Темы (themes/*.json)
    "Нейтральное тёмное стекло без цветовых акцентов": "Neutral dark glass with no color tint",
    "Тёплый индиго и пастельная лаванда": "Warm indigo and pastel lavender",
    "Ночной киберпанк с холодным неоном": "Night cyberpunk with cool neon",
    "Мягкий бархатный закат и пыльная роза": "Soft velvet sunset and dusty rose",
    "Холодная скандинавская сталь и лёд": "Cool Nordic steel and ice",
    "Тёплый ламповый графит и янтарь": "Warm graphite and amber glow",
    "Авто из обоев": "Auto from Wallpaper",
    # app.py (диалоги, окна, макеты, стекло, экран входа)
    "Описание": "Description",
    "Название темы": "Theme Name",
    "Краткое описание": "Short Description",
    "Палитра цветов": "Color Palette",
    "Дополнительно": "Advanced",
    "Привязать текущую геометрию окон": "Attach current window geometry",
    "Сохранить в тему текущие отступы, скругление, размытие и рамку": "Save current gaps, radius, blur, and border into the theme",
    "Название макета": "Layout Name",
    "Метка (необязательно)": "Badge (optional)",
    "Панель Eww": "Eww Panel",
    "Расположение панели": "Panel Position",
    "Стиль панели": "Panel Style",
    "Лаунчер и углы": "Launcher & Corners",
    "Стиль лаунчера Rofi": "Rofi Launcher Style",
    "Острые углы 0px (кибер-стиль)": "Sharp 0px corners (cyber style)",
    "Убирает скругление окон, попапов и уведомлений, добавляет акцентные рамки": "Removes corner rounding and adds accent borders",
    "Сохранить в макет текущие отступы, скругление, размытие и рамку": "Save current gaps, radius, blur, and border into the layout",
    "Файлы eww.scss, niri.kdl, swaync.css, rofi.rasi, kitty.conf и wallpaper.*": "Custom eww.scss, niri.kdl, swaync.css, rofi.rasi, kitty.conf, and wallpaper.*",
    "Конструктор макетов, загрузка сторонних пакетов (.zip / .json), экспорт и ручные конфиги": "Layout builder, third-party packages (.zip / .json), export, and overrides",
    "Поддерживаются одиночные .json и полные пакеты .zip с eww.scss, windows.yuck, rofi.rasi": "Supports .json presets and .zip bundles with eww.scss, windows.yuck, rofi.rasi",
    "Собственные eww.scss, windows.yuck, rofi.rasi, rofi-full.rasi, swaync.css и niri.kdl": "Custom eww.scss, windows.yuck, rofi.rasi, rofi-full.rasi, swaync.css, and niri.kdl",
    "Автоматически выставлять рекомендованные отступы, углы и размытие (прозрачность сохраняется)": "Automatically apply recommended gaps, corners, and blur (keeps opacity)",
    "JSON-описания макетов в ~/.config/theme-hub/layouts": "Layout JSON definitions in ~/.config/theme-hub/layouts",
    "Импорт макета (.zip или .json)": "Import Layout (.zip or .json)",
    "Экспорт активного макета": "Export Active Layout",
    "Импорт JSON-файла темы": "Import Theme JSON",
    "Кириллица, CJK и цветные эмодзи остаются в автоматическом fallback": "Cyrillic, CJK, and color emoji remain in automatic fallback",
    "Подсвечивает текущее окно тонкой рамкой цвета акцента темы": "Highlights the focused window with a thin accent border",
    "Подсветка фона активного окна": "Active Window Background Tint",
    "Заливать полупрозрачные окна (Kitty и др.) цветом рамки": "Tint transparent windows (Kitty, etc.) with the border color",
    "Пружины столов и колонок Niri, GLSL-шейдеры открытия и закрытия окон": "Niri springs and GLSL open/close window shaders",
    "Анимация блокировки (Super+Alt+L) и входа в Niri": "Lockscreen (Super+Alt+L) and Niri login animation",
    "Меняет ролик при каждом входе без повторов": "Picks a new video on each login without repeats",
    "Тонкие горизонтальные линии люминофора поверх ASCII-сетки": "Subtle horizontal scanlines over the ASCII grid",
    "Живой просмотр поверх экрана (Enter / Esc — выход)": "Live fullscreen preview (Enter / Esc to exit)",
    "Папка ~/Видео/ASCII · клик закрепляет, ▶ — предпросмотр": "Folder ~/Videos/ASCII · click to pin, ▶ to preview",
    "Папка хранения ASCII-видео": "ASCII Video Directory",
    "Копирует файл в выбранную папку и собирает бесшовный цикл в кэш": "Copies file into folder and builds a seamless loop cache",
    "Экран входа при включении ПК (greetd · экспериментально)": "Boot login screen (greetd · experimental)",
    "Проверка статуса greetd…": "Checking greetd status…",
    "Вход…": "Login…",
    "Включить вход…": "Enable Login…",
    "Обновить вход": "Update Login",
    "Восстановить DM": "Restore DM",
    "Активен (экспериментально) · при входе анимация рассыпается поверх Niri · доступен откат «Восстановить DM»": "Active (experimental) · animation dissolves into Niri on login · rollback via 'Restore DM'",
    "Экспериментально · блокировка сессии работает сразу; замена Display Manager выполняется вручную с откатом (--restore)": "Experimental · session lock works immediately; Display Manager replacement is manual with rollback (--restore)",
    "Выберите папку для ASCII-видео": "Select ASCII Video Folder",
    "Выберите видео, GIF или изображение для ASCII-анимации": "Select video, GIF, or image for ASCII animation",
    # system_pages.py
    "Монитор и частота обновления": "Display & Refresh Rate",
    "Меняется сразу и сохраняется после перезагрузки": "Applies immediately and persists across reboots",
    "Разрешение и частота (Гц)": "Resolution & Refresh Rate (Hz)",
    "Ориентация экрана": "Screen Orientation",
    "Адаптивная частота (VRR / FreeSync)": "Adaptive Sync (VRR / FreeSync)",
    "Синхронизирует частоту матрицы с FPS в играх": "Syncs display refresh rate with game FPS",
    "Смягчает синий спектр вечером · хоткей Mod+Alt+N": "Reduces blue light in the evening · Mod+Alt+N",
    "Загрузка телеметрии…": "Loading telemetry…",
    "Бережёт аккумулятор при постоянной работе от сети": "Extends battery lifespan when plugged in",
    "Разовый полный заряд до 100%": "One-Shot Full Charge to 100%",
    "Один раз зарядит до 100% перед поездкой": "Charges to 100% once before a trip",
    "Включить": "Enable",
    "0 — отключить шаг": "0 disables this step",
    "Сохраняет настройки и перезапускает hypridle": "Saves settings and restarts hypridle",
    "Проверка…": "Checking…",
    "Меняет язык настроек, панели Eww и уведомлений": "Switches language for Settings, Eww panel, and notifications",
    "Для всех приложений (нужен перезаход в сессию)": "Applies to all apps (requires re-login)",
    "Синхронизация времени и часовой пояс": "Time sync and timezone",
    "Автоматически поддерживает точное время через интернет": "Keeps clock synced via NTP",
    "Ручная дата и время (ГГГГ-ММ-ДД ЧЧ:ММ:СС)": "Manual Date & Time (YYYY-MM-DD HH:MM:SS)",
    "Если в dual-boot с Windows сбивается время": "Enable if Windows dual-boot shifts the clock",
    "Применяется мгновенно без перезапуска сессии": "Applies immediately without restarting session",
    "Скрывает всплывающие уведомления (остаются в центре)": "Hides popups while keeping them in the notification center",
    "Показывает пример всплывающей карточки SwayNC": "Shows a sample SwayNC notification",
    "Отправить": "Send",
    "Очистить историю уведомлений": "Clear Notification History",
    "Удаляет все накопленные карточки из бокового центра": "Clears all stored notifications",
    "Комбинация и действие": "Shortcut & Action",
    "Комбинация клавиш (Niri KDL)": "Key Combination (Niri KDL)",
    "Захватить…": "Capture…",
    "Описание (необязательно)": "Description (optional)",
    "Действие Niri или команда": "Niri Action or Command",
    "Подсказка": "Hint",
    "Поиск и переназначение клавиш Niri": "Search and rebind Niri shortcuts",
    "Профиль ускорения тачпада": "Touchpad Acceleration Profile",
    "Естественная прокрутка колёсика мыши": "Natural Mouse Wheel Scroll",
    "Профиль ускорения мыши": "Mouse Acceleration Profile",
    "Фокус следует за курсором мыши": "Focus Follows Mouse",
    "Активирует окно при наведении курсора без клика": "Focuses windows on hover without clicking",
    "Выключить звук (Mute)": "Mute Output",
    "Устройство вывода": "Output Device",
    "Выключить микрофон (Mute)": "Mute Microphone",
    "Расширенный микшер звука": "Advanced Audio Mixer",
    "Тонкая настройка потоков в Pavucontrol": "Per-app stream controls in Pavucontrol",
    "Сети…": "Networks…",
    "Устройства…": "Devices…",
    # extra_pages.py
    "Перетаскивайте мониторы для настройки расположения": "Drag displays to arrange their positions",
    "Применить расположение": "Apply Arrangement",
    "С авто-возвратом через 15 сек при отключении": "Auto-reverts in 15s when disabled",
    "Авто": "Auto",
    "Применяет с 15-секундной проверкой и сохраняет": "Applies with a 15-second confirmation timer",
    "Снижает нагрузку на глаза вечером · Mod+Alt+N": "Reduces eye strain at night · Mod+Alt+N",
    "Системный раздел (/)": "Root Partition (/)",
    "Подсчёт занятого места…": "Calculating disk usage…",
    "/var/cache/pacman/pkg · подсчёт…": "/var/cache/pacman/pkg · calculating…",
    "Неиспользуемые пакеты · подсчёт…": "Orphan packages · calculating…",
    "~/.local/share/Trash · подсчёт…": "~/.local/share/Trash · calculating…",
    "Показать ещё (+100)": "Show More (+100)",
    "Пакет и его ненужные зависимости будут удалены из системы.": "The package and unused dependencies will be removed.",
    "Активен · контролирует соединения приложений": "Active · monitors application connections",
    "Фильтр входящих портов (nftables)": "Inbound port filter (nftables)",
    "Дополнительные порты (например: 25565/tcp, 7777/udp)": "Extra ports (e.g. 25565/tcp, 7777/udp)",
    "Сохраняет правила и обновляет nftables": "Saves rules and reloads nftables",
    "Архив всех конфигов рабочего стола": "Archive of all desktop configs",
    "Сохранить бэкап конфигов (.zip)": "Save Config Backup (.zip)",
    "Собрать отчёт об ошибке": "Collect Bug Report",
    "Ядро, lspci, мониторы и логи в один .txt (без VPN и паролей)": "Kernel, lspci, displays, and logs in one .txt (no VPN/passwords)",
    "Собрать отчёт": "Collect Report",
    "Чистые конфиги, install.sh и README в ~/niri-ascii-dotfiles": "Clean configs, install.sh, and README in ~/niri-ascii-dotfiles",
    "Программы для ссылок, папок, медиа и файлов": "Default apps for links, folders, media, and files",
    "Mod+P область · Ctrl+Print экран · Alt+Print окно": "Mod+P region · Ctrl+Print screen · Alt+Print window",
    "При отключении снимки копируются только в буфер обмена": "When off, screenshots copy to clipboard only",
    "Выбрать…": "Browse…",
    "Установить рекордер экрана (wf-recorder + slurp)": "Install Screen Recorder (wf-recorder + slurp)",
    "Лёгкая аппаратная запись экрана Wayland в MP4": "Lightweight hardware Wayland screen recording to MP4",
    "Идёт запись экрана…": "Recording screen…",
    "■ Остановить": "■ Stop",
    "Управление обоями (awww / mpvpaper)": "Wallpapers (awww / mpvpaper)",
    "Картинки, GIF/WebP и видео-обои (MP4/WebM/MKV)": "Static images, GIF/WebP, and live video wallpapers",
    "Подбирает цвета темы под текущие обои": "Generates theme colors from the current wallpaper",
    "В выбранной папке нет обоев (.jpg, .png, .webp, .gif, .mp4, .webm)": "No wallpapers found in the selected folder",
    "Выберите папку с обоями": "Select Wallpaper Folder",
    "Выберите изображение или видео для обоев": "Select Wallpaper Image or Video",
    # gpu_page.py
    "Видеокарта (только встроенная графика)": "Graphics (Integrated GPU Only)",
    "Дискретная видеокарта не найдена — службы dGPU отключены": "No discrete GPU found — dGPU services disabled",
    "Активна встроенная графика": "Integrated graphics active",
    "Проверка шины PCI (диагностика)": "PCI Bus Check (Diagnostics)",
    "Пересканировать шину, если дискретка пропала после сбоя": "Rescan PCI bus if discrete GPU disappeared",
    "Пересканировать PCI": "Rescan PCI",
    "Потребление, температура, TDP и активные процессы": "Power draw, temperature, TDP, and active processes",
    "Определение видеокарты…": "Detecting GPU…",
    "Считывание nvidia-smi…": "Reading nvidia-smi…",
    "Активировать политику TDP и защиту NVIDIA от краша после сна": "Enable TDP policy & NVIDIA sleep protection",
    "Обновляет скрипты и корректный выход dGPU из сна": "Updates scripts and fixes dGPU suspend/resume",
    "Снижает шум вентиляторов и нагрев": "Reduces fan noise and heat",
    "Перенос приложений между видеокартами": "Move apps between GPUs",
    "Перезапускает браузер, Steam, Spotify и др. на dGPU": "Restarts browser, Steam, Spotify, etc. on dGPU",
    "Уведомление с переводом на встройку для 0 Вт": "Prompt to switch apps to iGPU for 0 W sleep",
    "Если тяжёлые приложения остались на встройке": "When heavy apps remain on iGPU",
    "Приоритет dGPU, когда активна; иначе встройка": "Prefer dGPU when active, otherwise iGPU",
    "Автовыбор GPU для Steam, игр, браузера и мессенджеров": "Auto GPU selection for Steam, games, browser, and messengers",
    # vpn_page.py
    "Активный сервер, проверка туннеля и служба Xray": "Active server, tunnel check, and Xray service",
    "Установит Xray, скрипт синхронизации и таймер": "Installs Xray, sync script, and timer",
    "Xray VPN — определение…": "Xray VPN — detecting…",
    "Проверка состояния и туннеля…": "Checking status and tunnel…",
    "Прокси для браузеров и локальные порты Xray": "Browser proxy and local Xray ports",
    "Весь трафик приложений через Xray (10809 / 10808)": "Routes system app traffic through Xray (10809 / 10808)",
    "Импорт ключа vless:// с проверкой соединения": "Import vless:// URI with tunnel verification",
    "Обход DPI при подключении (Reality / TLS)": "Helps bypass DPI on Reality / TLS handshake",
    "Автообновление конфига из подписки": "Auto-sync config from subscription",
    "Периодическая проверка подписки по таймеру": "Checks subscription periodically via timer",
    "Сохраняет настройки и проверяет подписку": "Saves settings and checks subscription",
    "Ручной выбор сервера из подписки": "Manually pick a server from subscription",
    "Кэш узлов подписки пуст": "Subscription node cache is empty",
    "Нажмите «Подстроить сейчас» для загрузки списка": "Click 'Sync Now' to fetch server list",
    # gamepad_page.py
    "Стики, калибровка, вибрация и подсветка": "Sticks, calibration, vibration, and LED",
    "Контроллеры не обнаружены": "No controllers detected",
    "Фикс подключения по Bluetooth и прав на подсветку": "Fixes Bluetooth pairing and LED permissions",
    "Отображение стиков, триггеров и кнопок в реальном времени": "Live stick, trigger, and button monitor",
    "Прокрутите стики, выжмите L2/R2 и нажмите «Сохранить»": "Rotate sticks, press L2/R2, then click Save",
    "Эмуляция Xbox 360 (для NFS Unbound / EA / Frostbite)": "Xbox 360 Emulation (NFS Unbound / EA / Frostbite)",
    "Эмулирует геймпад Xbox 360 для игр без поддержки Sony": "Emulates an Xbox 360 controller for games without Sony support",
    "Постоянный виртуальный геймпад Xbox 360": "Persistent Virtual Xbox 360 Controller",
    "Работает как Xbox 360 во всех играх (Bluetooth + вибрация)": "Works as Xbox 360 in all games (Bluetooth + rumble)",
    "Автозапуск только для одной игры (Steam → Параметры запуска)": "Per-game launch (Steam → Launch Options)",
    # devices_page.py
    "Оборудование, драйверы и управление питанием": "Hardware, kernel drivers, and power management",
    "Сканирование устройств…": "Scanning devices…",
    "Устройства без драйвера или отключённые вручную": "Devices without a driver or disabled manually",
    "Сканирование оборудования…": "Scanning hardware…",
    # Слайдеры (позиционные подписи)
    "100% — стандарт, больше — быстрее, меньше — плавнее (%)": "100% default, higher is faster, lower is smoother (%)",
    "Базовый размер текста в Eww и Rofi (px)": "Base font size for Eww and Rofi (px)",
    "Количество проходов размытия (0 — выключить blur)": "Blur passes (0 disables blur)",
    "Плотность стекла панели Eww (%)": "Eww panel glass opacity (%)",
    "Плотность фона терминала (%)": "Terminal background opacity (%)",
    "Попапы Eww, SwayNC и Rofi (%)": "Eww, SwayNC, and Rofi popups (%)",
    "Применяется на лету к открытым окнам Kitty (pt)": "Applies live to open Kitty windows (pt)",
    "Расстояние между окнами и краями экрана (px)": "Gap between windows and screen edges (px)",
    "Углы окон Niri, элементов панели и уведомлений (px)": "Corner radius for Niri windows, bar, and notifications (px)",
    "Подсветка матрицы (%)": "Display backlight (%)",
    "Плавная регулировка подсветки матрицы (%)": "Smooth display backlight control (%)",
    "0 = не скрывать автоматически (сек)": "0 = never auto-hide (sec)",
    "Автосон при работе без зарядки (мин)": "Auto-suspend on battery (min)",
    "Боковая панель SwayNC (px)": "SwayNC sidebar width (px)",
    "Время показа до автоскрытия (сек)": "Auto-hide timeout (sec)",
    "Время показа фоновых уведомлений (сек)": "Low-priority timeout (sec)",
    "Громкость вывода": "Output Volume",
    "Запуск ASCII-экрана блокировки (мин)": "Launch ASCII lockscreen (min)",
    "Критические уведомления": "Critical Notifications",
    "Низкий приоритет": "Low Priority",
    "Обычные уведомления": "Normal Notifications",
    "Основной уровень звука (%)": "Master volume level (%)",
    "От -1.0 (медленно) до +1.0 (быстро)": "From -1.0 (slow) to +1.0 (fast)",
    "Отключение питания матрицы (мин)": "Display power-off delay (min)",
    "Скорость указателя мыши": "Mouse Pointer Speed",
    "Скорость указателя тачпада": "Touchpad Pointer Speed",
    "Снижает яркость до 15% при простое (мин)": "Dim brightness to 15% on idle (min)",
    "Ширина всплывающих карточек (px)": "Notification popup width (px)",
    "Ширина уведомлений": "Notification Width",
    "Ширина центра уведомлений": "Notification Center Width",
    # Элементы выпадающих списков (ComboRow)
    "Выкл": "Off",
    "Низкая": "Low",
    "Средняя": "Medium",
    "Высокая": "High",
    "Включён (тёплый 4000K)": "On (Warm 4000K)",
    "Авто по закату (21:00–07:00)": "Auto at sunset (21:00–07:00)",
    "Экономия (тихий режим, максимум автономности)": "Power Saver (quiet, max battery)",
    "Баланс (универсальный)": "Balanced (everyday)",
    "Производительность (максимум CPU/GPU)": "Performance (max CPU/GPU)",
    "Авто по питанию (сеть → dGPU, батарея → 0 Вт)": "Auto by power (AC → dGPU, battery → 0 W)",
    "Всегда включена (даже от батареи)": "Always on (even on battery)",
    "Всегда выгружена (0 Вт, полная тишина даже от сети)": "Always unloaded (0 W, silent even on AC)",
    "Авто: если dGPU загружена → на неё, иначе → встройка": "Auto: dGPU when loaded, otherwise iGPU",
    "Авто (по состоянию dGPU и правилам приложений)": "Auto (by dGPU state and per-app rules)",
    "Авто (dGPU если активна)": "Auto (dGPU if active)",
    "Принудительно ВСЕ на встройку (iGPU)": "Force ALL apps to iGPU",
    "Принудительно ВСЕ на дискретку (dGPU)": "Force ALL apps to dGPU",
    "Всегда встройка (iGPU, тишина и экономия)": "Always iGPU (quiet & power-saving)",
    "Всегда дискретная видеокарта (dGPU)": "Always discrete GPU (dGPU)",
    "По умолчанию (как в системе)": "System default",
    "Встройка (iGPU)": "Integrated (iGPU)",
    "Дискретная (dGPU)": "Discrete (dGPU)",
    "Умная подстройка (обновлять при смене параметров VPS, резерв только на живой узел)": "Smart sync (update VPS changes, failover only to healthy node)",
    "Строго текущий сервер (подстраивать только его адрес/ключи)": "Strict current server (sync only its address/keys)",
    "Ручной VPS (не менять конфиг по подписке)": "Manual VPS (do not overwrite from subscription)",
    "Адаптивное (с ускорением)": "Adaptive (accelerated)",
    "Прямое (без ускорения)": "Flat (no acceleration)",
    "Обычная (0°)": "Normal (0°)",
    "0° — Обычная": "0° — Normal",
    "Поворот 90°": "Rotate 90°",
    "90° против часовой": "90° counter-clockwise",
    "Перевёрнутая (180°)": "Inverted (180°)",
    "180° — Перевёрнутая": "180° — Inverted",
    "Поворот 270°": "Rotate 270°",
    "270° по часовой": "270° clockwise",
    "Отразить по горизонтали": "Flip Horizontal",
    "Отразить по вертикали": "Flip Vertical",
    "Отразить + 90°": "Flip + 90°",
    "Отразить + 270°": "Flip + 270°",
    "Выключена": "Disabled",
    "По запросу (в играх / полноэкранных)": "On demand (games / fullscreen)",
    "Всегда включена": "Always enabled",
    "Сверху": "Top",
    "Снизу": "Bottom",
    "Слева": "Left",
    "Справа": "Right",
    "По центру": "Center",
    "Сверху экрана": "Top of screen",
    "Снизу экрана": "Bottom of screen",
    "Парящие таблетки (отдельные модули)": "Floating pills (separate modules)",
    "Сплошной док (единая плавающая панель)": "Solid dock (unified bar)",
    "Острый минимализм (полоса во всю ширину)": "Sharp minimalism (full-width bar)",
    "Капсулы Dynamic Island (три острова)": "Dynamic Island capsules (3 islands)",
    "ЭЛТ-терминал (ASCII-рамки, сканлайны, телеметрия)": "CRT Terminal (ASCII borders, scanlines, telemetry)",
    "Кибер-стекло (парящие модули + сканлайны и телеметрия)": "Cyber-Glass (floating modules + scanlines & telemetry)",
    "Витрина 6×3 с баннером": "6×3 Showcase with banner",
    "Меню «Пуск» снизу (5×3)": "Bottom Start Menu (5×3)",
    "Raycast — быстрый список (1 колонка)": "Raycast — quick list (1 column)",
    "Spotlight — округлый поиск (2 колонки)": "Spotlight — rounded search (2 columns)",
    "ЭЛТ-терминал (0px рамка + моноширинный список)": "CRT Terminal (0px border + monospace list)",
    "Кибер-HUD (полупрозрачное стекло, 2 колонки)": "Cyber-HUD (translucent glass, 2 columns)",
    "Оригинальные цвета видео": "Original video colors",
    "Смешанные с активной темой": "Blended with active theme",
    "Полностью в палитре темы": "Full theme palette",
    "Заполнить экран (crop)": "Fill screen (crop)",
    "Вместить целиком (fit)": "Fit entire image (fit)",
    "Оригинальный размер (no)": "Original size (no)",
    "Плавное затухание (fade)": "Smooth fade (fade)",
    "Волна из точки (grow)": "Grow from point (grow)",
    "К центру (outer)": "Shrink to center (outer)",
    "Шторка (wipe)": "Wipe (wipe)",
    "Волна (wave)": "Wave (wave)",
    "Случайный переход (any)": "Random transition (any)",
    "Мгновенно (none)": "Instant (none)",
    "Без звука": "No audio",
    "Системный звук (динамики)": "System audio (speakers)",
    "Микрофон": "Microphone",
    "Все мониторы": "All displays",
    "Super (Win) + Пробел": "Super (Win) + Space",
    "15 мин": "15 min",
    "30 мин": "30 min",
    "1 час": "1 hour",
    "2 часа": "2 hours",
    "3 часа": "3 hours",
    # Статусы и динамические строки
    "Геймпады не найдены": "No gamepads found",
    "Снята с шины PCI · система работает полностью на встройке": "Removed from PCI bus · running fully on iGPU",
    "Таймер выключения не запущен": "Shutdown timer is not running",
    "Активен · при входе в систему анимация рассыпается поверх рабочего стола Niri": "Active · shatters into desktop on login",
    "Блокировка активна сразу · нажмите «Включить вход», чтобы заменить стартовый экран SDDM": "Lock active · click 'Enable Login' to replace SDDM",
    "Новая тема": "New Theme",
    "Новый макет": "New Layout",
    "Новый хоткей": "New Shortcut",
    "Редактировать хоткей": "Edit Shortcut",
    "Нажмите клавиши…": "Press keys…",
    "● Записать экран": "● Record Screen",
    "Запись сохранена": "Recording saved",
    "Подтверждение параметров экрана": "Confirm Display Settings",
    "HTTPS-туннель проверен · трафик проходит": "HTTPS tunnel verified · traffic is flowing",
    "Xray запущен, но туннель не отвечает": "Xray is running, but tunnel is not responding",
    "Xray остановлен": "Xray is stopped",
    "Служба xray.service не активна": "xray.service is inactive",
    "Конфигурация не найдена": "Configuration not found",
    "/etc/xray/config.json отсутствует": "/etc/xray/config.json not found",
    # Input & Devices (Touchpad)
    "Касание вместо клика (Tap to click)": "Tap to Click",
    "Лёгкое касание тачпада работает как ЛКМ": "Light tap on touchpad acts as left-click",
    "Естественная прокрутка": "Natural Scrolling",
    "Контент движется в сторону пальцев": "Content moves in the direction of fingers",
    "Отключать тачпад при наборе текста": "Disable Touchpad While Typing",
    "Защита от случайных касаний ладонью (DWT)": "Prevents accidental palm touches (DWT)",
    # Gamepads
    "Контроллеры не обнаружены · подключите по USB или в разделе «Ввод и устройства → Bluetooth»": "No controllers detected · connect via USB or Input & Devices → Bluetooth",
    "Подключите геймпад по USB или Bluetooth и нажмите «Обновить»": "Connect a gamepad via USB or Bluetooth and click Refresh",
    # Device Manager
    "Поиск по названию, драйверу, VID:PID или PCI/USB адресу…": "Search by name, driver, VID:PID, or PCI/USB address…",
    # Default Apps
    "Ссылки http / https и HTML-страницы": "http / https links and HTML pages",
    "Открытие папок и каталогов": "Opening folders and directories",
    "Файлы MP4, MKV, WebM, AVI": "MP4, MKV, WebM, AVI video files",
    "Музыка MP3, FLAC, OGG, WAV": "MP3, FLAC, OGG, WAV audio files",
    "Картинки PNG, JPEG, WebP, GIF": "PNG, JPEG, WebP, GIF images",
    "Чтение книг и PDF-документов": "Reading books and PDF documents",
    "Текстовые файлы и конфиги": "Text files and configuration files",
    # Screenshots & Recording
    "Область": "Region",
    "Весь экран": "Full Screen",
    "Окно": "Window",
    "Редактор Satty": "Satty Editor",
    "Готов к записи": "Ready to record",
    # Firewall & Security
    "SSH-сервер (22/tcp)": "SSH Server (22/tcp)",
    "Удалённый доступ по SSH": "Remote SSH access",
    "Передача файлов в локальной сети": "Local network file sharing",
    "Синхронизация со смартфоном": "Smartphone integration & sync",
    "Веб и разработка (80, 443, 3000, 5173, 8000, 8080)": "Web & Dev (80, 443, 3000, 5173, 8000, 8080)",
    "Локальные серверы и веб-приложения": "Local web servers and dev apps",
    "Samba / Общие папки (445/tcp)": "Samba / Shared Folders (445/tcp)",
    "Доступ к сетевым папкам Windows/SMB": "Windows/SMB network folder access",
    # Apps & Storage (DropDown)
    "Программы (явные)": "Apps (explicit)",
    "Все пакеты": "All packages",
    "По размеру ↓": "By size ↓",
    "По имени А–Я": "By name A–Z",
    # VPN
}

EN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^Переключение раскладки: (.+)$"), r"Layout switch: \1"),
    (re.compile(r"^Палитра на основе (.+)$"), r"Palette from \1"),
    (re.compile(r"^Состояние дискретной видеокарты \((.+)\)$"), r"Discrete GPU Status (\1)"),
    (re.compile(r"^Возвращает (.+) на шину PCI и загружает драйвер$"), r"Re-attaches \1 to PCI bus and loads driver"),
    (re.compile(r"^Снимает (.+) с шины PCI — тишина и минимальный нагрев даже от сети$"), r"Removes \1 from PCI bus — silent & cool even on AC"),
    (re.compile(r"^(\d+) м$"), r"\1 m"),
    (re.compile(r"^Назначенные комбинации \((\d+)\)$"), r"Assigned Shortcuts (\1)"),
    (re.compile(r"^Найдено пакетов: (\d+) · (.+)$"), r"Packages shown: \1 · \2"),
    (re.compile(r"^Открытые порты \((\d+)\)$"), r"Listening Ports (\1)"),
    (re.compile(r"^Автозапуск при входе \((\d+)\)$"), r"Startup Commands (\1)"),
]


_RU_FROM_EN: dict[str, str] = {}
for _ru, _en in EN_EXACT.items():
    if _en and _en != _ru:
        _RU_FROM_EN.setdefault(_en, _ru)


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
        # Обратный перевод: если строка уже была захвачена английской — вернём русский оригинал
        hit = _RU_FROM_EN.get(text)
        if hit is not None:
            return hit
        out = text
        for en_d, ru_d in (
            ("Monday", "Понедельник"), ("Tuesday", "Вторник"), ("Wednesday", "Среда"),
            ("Thursday", "Четверг"), ("Friday", "Пятница"), ("Saturday", "Суббота"), ("Sunday", "Воскресенье"),
        ):
            if out.startswith(en_d + ","):
                out = ru_d + out[len(en_d):]
                break
        return out
    if text in EN_EXACT:
        return EN_EXACT[text]
    for pat, repl in EN_PATTERNS:
        m = pat.match(text)
        if m:
            return pat.sub(repl, text)
    # Фолбэк для живых телеметрийных строк (батарея, nvidia-smi и т.п.)
    if any("А" <= ch <= "я" or ch in "Ёё" for ch in text):
        out = text
        for src, dst in (
            ("[АКТИВНА]", "[ACTIVE]"),
            ("[АКТИВЕН", "[ACTIVE"),
            ("[СПИТ]", "[SLEEPING]"),
            ("[ВЫГРУЖЕНА]", "[UNLOADED]"),
            ("[ОТКЛЮЧЕНО]", "[DISABLED]"),
            ("Xray работает", "Xray running"),
            ("Подписка:", "Subscription:"),
            ("Ручной режим: активен", "Manual mode: active"),
            ("Вывод звука:", "Audio output:"),
            ("Файловый менеджер:", "File manager:"),
            ("Видеоплеер:", "Video player:"),
            ("Аудиоплеер:", "Audio player:"),
            ("Веб-браузер:", "Web browser:"),
            ("Просмотр картинок:", "Image viewer:"),
            ("Просмотр PDF:", "PDF viewer:"),
            ("Текстовый редактор:", "Text editor:"),
            ("Всего устройств:", "Total devices:"),
            ("Категорий:", "Categories:"),
            ("Требуют внимания / отключены:", "Need attention / disabled:"),
            ("Драйвер:", "Driver:"),
            ("Питание:", "Power:"),
            ("Всего в системе:", "Installed total:"),
            (" пакетов", " packages"),
            ("суммарный вес", "total size"),
            ("Неиспользуемых пакетов:", "Orphan packages:"),
            ("Занято ", "Used "),
            (" из ", " of "),
            ("свободно ", "free "),
            ("Мощность:", "Power:"),
            ("Загрузка:", "Load:"),
            ("Полный заряд", "Full"),
            ("Заряд идёт", "Charging"),
            ("Заряд не идёт", "Not charging"),
            ("Разряд", "Discharging"),
            ("Здоровье ", "Health "),
            ("Лимит зарядки:", "Charge limit:"),
            ("Лимит ", "Limit "),
            ("Системная локаль:", "System locale:"),
            ("перезайдите в сессию", "re-login required"),
            ("Профиль питания:", "Power profile:"),
            ("Понедельник", "Monday"),
            ("Вторник", "Tuesday"),
            ("Среда", "Wednesday"),
            ("Четверг", "Thursday"),
            ("Пятница", "Friday"),
            ("Суббота", "Saturday"),
            ("Воскресенье", "Sunday"),
            ("понедельник", "Monday"),
            ("вторник", "Tuesday"),
            ("среда", "Wednesday"),
            ("четверг", "Thursday"),
            ("пятница", "Friday"),
            ("суббота", "Saturday"),
            ("воскресенье", "Sunday"),
            ("от сети", "AC"),
            ("батарея", "battery"),
            ("Батарея:", "Battery:"),
            (" Гц", " Hz"),
            ("выгружена", "unloaded"),
            ("спит", "sleeping"),
            (" Мбит/с", " Mbps"),
            (" мс]", " ms]"),
            (" мс", " ms"),
            (" Вт", " W"),
            (" МБ", " MB"),
            (" ГБ", " GB"),
            (" КБ", " KB"),
        ):
            if src in out:
                out = out.replace(src, dst)
        return out
    return text


def _capture_orig(widget: Gtk.Widget) -> None:
    """
    Фиксирует исходные строки ВСЕГО поддерева до любого перевода. Иначе внутренние Gtk.Label
    у Adw-строк запоминали уже английский текст (после set_title родителя), и при возврате на
    русский язык перезаписывали его обратно английским.
    """
    if widget is None:
        return
    if getattr(widget, "_orig_i18n", None) is None:
        orig: dict[str, str] = {}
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
    child = widget.get_first_child()
    while child is not None:
        _capture_orig(child)
        child = child.get_next_sibling()


def translate_widget_tree(widget: Gtk.Widget, lang: str, _top: bool = True) -> None:
    """Рекурсивно переводит живое дерево GTK4/Adwaita виджетов RU <-> EN на лету."""
    if widget is None:
        return

    if _top:
        _capture_orig(widget)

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

    # Переводим пункты выпадающих списков Adw.ComboRow и Gtk.DropDown через expression без ложных сигналов!
    if isinstance(widget, (Adw.ComboRow, Gtk.DropDown)):
        model = widget.get_model()
        if isinstance(model, Gtk.StringList) and getattr(widget, "_i18n_expr_lang", None) != lang:
            if lang == "ru" and getattr(widget, "_i18n_expr_lang", None) is None:
                widget._i18n_expr_lang = "ru"
            else:
                global SUPPRESS_SIGNALS
                prev_sup = SUPPRESS_SIGNALS
                SUPPRESS_SIGNALS = True
                try:
                    _lg = lang
                    expr = Gtk.ClosureExpression.new(
                        str,
                        lambda item, _l=_lg: tr(item.get_string(), _l) if item is not None else "",
                        None,
                    )
                    widget.set_expression(expr)
                    widget._i18n_expr_lang = lang
                except Exception:
                    pass
                finally:
                    SUPPRESS_SIGNALS = prev_sup

    # Обходим дочерние элементы (включая внутренние списки Adw)
    child = widget.get_first_child()
    while child is not None:
        translate_widget_tree(child, lang, _top=False)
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
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120.0)
        if r.returncode == 0:
            return True, "OK"
        err = (r.stderr or r.stdout or "").strip()
        if "dismissed" in err.lower() or "cancel" in err.lower() or "not authorized" in err.lower():
            return False, err or "Authorization cancelled"
    except subprocess.TimeoutExpired:
        return False, "Timeout waiting for password"
    except Exception as exc:
        err = str(exc)

    if shutil.which("pkexec"):
        try:
            r2 = subprocess.run(["pkexec"] + cmd, capture_output=True, text=True, timeout=120.0)
            return r2.returncode == 0, (r2.stderr or r2.stdout or "").strip()
        except subprocess.TimeoutExpired:
            return False, "Timeout waiting for password"
        except Exception as exc:
            return False, str(exc)
    return False, err
