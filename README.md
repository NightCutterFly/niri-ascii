# Niri + Eww + Native C ASCII Lock + Full GTK4 Control Center

A complete, ultra-fast Wayland desktop environment built on **Niri**, **Eww**, **Rofi**, **SwayNC**, **Kitty**, a **native C/OpenMP ASCII Lock & Greetd Login Engine** (`~5 ms` cold start, `240 FPS` particle shatter), and a **16-page GTK4/Libadwaita System Control Center** (`~15 ms` instant D-Bus open, bilingual **English / Русский**).

---

## Highlights (English)

- **6 Distinct Desktop Layouts** (one-click switch in Control Center):
  1. **CRT Terminal (ASCII)** — sharp `0px` corners, CRT scanlines, phosphor glow, pixel-art icons, segmented LED sliders, live CPU/GPU sparklines & 5-bar media equalizer.
  2. **Cyber-Glass (ASCII)** — translucent scanline glass pills, neon bottom accents, Cyber-HUD Rofi.
  3. **Windows Taskbar (Bottom Dock)** — solid full-width bottom bar, Start menu & Power on the left, system tray & two-line clock on the right.
  4. **Floating Islands** — airy floating pills + 6×3 Showcase launcher.
  5. **Sharp Cyberpunk** — zero-radius architectural HUD + Raycast launcher.
  6. **Zen Dynamic Island** — 3 minimal capsule islands + Spotlight launcher.
- **Native C ASCII Lock & Greetd Login (`ascii-lock`)**:
  - Written in pure C (`wayland-client`, `ext-session-lock-v1`, `wlr-layer-shell`, `wlr-screencopy`, OpenMP).
  - Live desktop crystallization into ASCII -> custom video/procedural loop -> 240Hz physics shatter on unlock.
- **Full System Control Center (`Mod + Alt + T`)**:
  - **Appearance**: Color themes, wallpaper palette extractor, custom layouts, fonts, opacity/blur/animations, ASCII video library.
  - **System**: `wdisplays`-style drag-and-drop multi-monitor studio (split resolution & Hz, 8 transforms, VRR, 15s auto-revert), Power/ASUS/Hypridle, Bilingual Language (`EN`/`RU`) & Time/NTP, SwayNC Notifications, Interactive Niri Hotkey Capturer, Input/Audio/Network, Installed Apps & Disk Cleaner, `nftables`/Portmaster Firewall, Default MIME Apps, Screenshots & Screen Recorder, Autostart & Services.

### Quick Install (Arch Linux)
```bash
git clone https://github.com/NightCutterFly/niri-ascii.git ~/niri-ascii-dotfiles
cd ~/niri-ascii-dotfiles
chmod +x install.sh
./install.sh
```
> **Note:** `eww` (panel) and `waypaper` (optional wallpaper GUI) are AUR packages. `install.sh` automatically uses `paru`/`yay`/`pikaur` if available.

---

## Описание (Русский)

Готовое окружение рабочего стола на **Niri + Eww + Rofi + SwayNC + Kitty** с нативным C-движком блокировки/входа **ASCII-Lock** и полноценным **Центром настроек на GTK4/Libadwaita** (мгновенное открытие за `~15 мс`, переключение языка **Русский / English** в 1 клик, полная замена терминала для повседневной настройки системы).

### Основные хоткеи
| Комбинация | Действие |
|---|---|
| `Mod + Alt + T` | Открыть Центр настроек (Theme Hub) |
| `Mod + D` | Лаунчер приложений Rofi |
| `Mod + T` | Терминал Kitty |
| `Mod + N` | Центр уведомлений SwayNC |
| `Super + Alt + L` | Блокировка экрана ASCII-Lock |
| `Mod + P` / `Mod + Alt + P` | Скриншот / Скриншот с редактором Satty |
