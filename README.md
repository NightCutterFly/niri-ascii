# Niri ASCII Desktop

<p align="center">
  <strong>A complete, fast Wayland desktop environment built on Niri, Eww, Rofi, SwayNC, Kitty, a native C ASCII lockscreen, and a full GTK4/Libadwaita Control Center.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Distro-Arch%20%2F%20CachyOS-1793D1?style=flat-square&logo=archlinux&logoColor=white" alt="Arch / CachyOS" />
  <img src="https://img.shields.io/badge/WM-Niri%20Wayland-7aa2f7?style=flat-square" alt="Niri Wayland" />
  <img src="https://img.shields.io/badge/UI-GTK4%20%2F%20Libadwaita-4a86cf?style=flat-square&logo=gnome&logoColor=white" alt="GTK4 / Libadwaita" />
  <img src="https://img.shields.io/badge/Panel-Eww-a6e3a1?style=flat-square" alt="Eww" />
  <img src="https://img.shields.io/badge/Lockscreen-Native%20C%20%2F%20OpenMP-f38ba8?style=flat-square&logo=c&logoColor=white" alt="Native C" />
</p>

Built to feel like a cohesive, zero-terminal desktop out of the box — even if you are coming straight from Windows and have never used a tiling window manager before. Tested daily on both hybrid NVIDIA/AMD and iGPU-only Arch/CachyOS laptops.

---

## Screenshots

| Desktop (Cyber-Glass ASCII + Eww) | Control Center — Layouts |
| :---: | :---: |
| ![Desktop](screenshots/desktop.jpg) | ![Layouts](screenshots/layouts.jpg) |

| Multi-Monitor Studio | Language & Time (EN / RU) |
| :---: | :---: |
| ![Displays](screenshots/displays.jpg) | ![Language & Time](screenshots/language-time.jpg) |

| Live Gamepad Monitor & Calibration | Native C ASCII Lockscreen |
| :---: | :---: |
| ![Gamepads](screenshots/gamepads.jpg) | ![ASCII Lockscreen](screenshots/lockscreen.jpg) |

---

## Features

### 6 One-Click Desktop Layouts
Switch the entire desktop geometry, Eww panel layout, and Rofi launcher style in one click from **Theme Hub → Layouts** — every layout pairs with any color theme:
1. **CRT Terminal (ASCII)** — `0px` sharp corners, CRT scanlines, phosphor glow, pixel icons, LED sliders, live CPU/GPU sparklines, and a 5-bar media equalizer.
2. **Cyber-Glass (ASCII)** — translucent scanline glass pills, neon bottom accents, Cyber-HUD Rofi.
3. **Windows Taskbar (Bottom Dock)** — full-width bottom bar with a Start button (`⊞`), workspaces, tray, and clock — great for Windows newcomers.
4. **Floating Islands** — clean floating pills with a 6×3 showcase app launcher.
5. **Sharp Cyberpunk** — zero-radius architectural HUD + Raycast-style launcher.
6. **Zen Dynamic Island** — 3 minimal capsule islands + Spotlight-style launcher.

### GTK4 / Libadwaita Control Center (`Mod + Alt + T`)
Resident D-Bus daemon (`~15 ms` instant open) with **English / Russian** UI switching:
- **Appearance:** Built-in & custom color themes, wallpaper palette extractor, live wallpapers (`awww` for static/GIF/WebP + `mpvpaper` for MP4/WebM/MKV), fonts, opacity/blur/animations, window border & background tint toggle, and ASCII lockscreen video library.
- **Displays & Audio:** Drag-and-drop multi-monitor editor (resolution, refresh rate, scale, rotation, VRR, 15s auto-revert), PipeWire/WirePlumber volume & per-app audio mixer.
- **Hardware & Power:** Dynamic GPU detection (NVIDIA/AMD/Intel via PCI/lspci — no hardcoded GPU models; automatically disables dGPU daemons on iGPU-only PCs), live `dGPU` / `iGPU` wattage & utilization telemetry, battery charge limits (ASUS & standard sysfs), and Hypridle sleep timers.
- **Gaming & Peripherals:** Native DualShock 4 / DualSense / Xbox monitor, stick calibration, deadzone & RGB LED control, persistent Xbox 360 emulation, and short-tap PS button launcher for fullscreen Steam Big Picture.
- **Networking & System:** Xray VLESS/Reality VPN & subscription manager, `nftables` firewall, interactive Niri hotkey capturer, default MIME apps, screenshot/screencast tools, config backup (`.zip`), and clean GitHub repo exporter.

### Beginner-Friendly Welcome & Quick-Start App (`Mod + F1`)
Opens automatically on first login (can be toggled off or reopened anytime via `Super + F1`, the `?` button in Settings, or right-clicking the settings icon on the panel):
- **1-click layout toggle** between *Floating Panels (Niri)* and *Windows-style Bottom Taskbar*.
- **30-second Niri tiling guide** and visual keycap hotkey cheatsheet.
- **Linux Gaming quick-start** (Steam Play / Proton, Lutris, ProtonDB, hybrid GPU tips).
- **1-click essential apps installer** (`Steam`, `Lutris`, `Telegram`, `Discord`, `Firefox`, `VLC`, `OBS Studio`, `qBittorrent`, `LibreOffice`).

### Native C ASCII Lockscreen & Greetd Login (`ascii-lock`)
- Written in pure C (`wayland-client`, `ext-session-lock-v1`, `wlr-layer-shell`, `wlr-screencopy`, OpenMP).
- `~5 ms` cold start, live screen crystallization into ASCII, custom video/procedural loop, and 240 FPS particle shatter on unlock.

### Self-Healing Desktop Safeguards
- **Display Failsafe (`display-failsafe.py`):** automatically re-enables the built-in display if all connected outputs end up disabled.
- **Eww Watchdog & Auto-Fit (`eww-watchdog.sh`, `bar-fit.py`):** automatically recovers the panel on crash and adapts bar density to screen scale (100%–150%) to prevent overflow.
- **GPU-Safe UI:** GTK4 Control Center and Welcome app are pinned to the iGPU so they never block dGPU sleep (`0 W`).

---

## Quick Install (Arch Linux / CachyOS)

> **Recommended base:** [CachyOS](https://cachyos.org/) or Arch Linux with `pacman` and an AUR helper (`paru` or `yay`).

```bash
git clone https://github.com/NightCutterFly/niri-ascii.git ~/niri-ascii-dotfiles
cd ~/niri-ascii-dotfiles
chmod +x install.sh
./install.sh
```

What `install.sh` does:
1. Installs required official packages via `pacman` (`niri`, `rofi`, `swaync`, `kitty`, `awww`, `hypridle`, `gtk4`, `libadwaita`, `polkit-gnome`, `pciutils`, `power-profiles-daemon`, `papirus-icon-theme`, fonts, etc.).
2. Installs `eww` (and optional `mpvpaper` for video wallpapers) via `paru`/`yay` if available.
3. Backs up your existing `~/.config/*` directories to `~/.config-backup-<timestamp>`.
4. Installs all configs with portable `$HOME` paths, compiles `ascii-lock` and the Telegram Wayland WebKit shim, and validates the Niri config.
5. Optionally enables the ASCII Greetd login screen and reloads the live session.

After installation, **reboot** (or log out and select the **Niri** session).

---

## Updating

Update scripts, Theme Hub, Eww bar, layouts, and fixes **without reinstalling packages or resetting your personal settings** (your theme, wallpapers, monitor layout `niri/settings.kdl`, VPN/Xray config, GPU/gamepad settings, and pinned Rofi apps are preserved):

```bash
cd ~/niri-ascii-dotfiles && ./update.sh
```

Or run the one-liner from anywhere:

```bash
curl -fsSL https://raw.githubusercontent.com/NightCutterFly/niri-ascii/main/update.sh | bash
```

---

## Essential Keybindings

> `Mod` = `Super` (Windows key)

| Shortcut | Action |
|---|---|
| `Mod + D` | Application launcher (Rofi) |
| `Mod + T` | Terminal (Kitty) |
| `Mod + E` | File manager |
| `Mod + Alt + T` | System Control Center (Theme Hub) |
| `Mod + F1` | Welcome & Quick-Start guide |
| `Mod + Q` | Close window (`Mod + Shift + Q` force-kill) |
| `Mod + ← / →` | Focus left / right column (`Mod + Shift + Scroll`) |
| `Mod + Ctrl + ← / →` | Move column left / right |
| `Mod + R` | Cycle column width (`33%` → `50%` → `67%`) |
| `Mod + F` / `Mod + Shift + F` | Maximize column / Fullscreen window |
| `Mod + V` | Toggle floating window |
| `Mod + O` | Toggle window & workspace overview |
| `Mod + 1…9` | Switch workspace (`Mod + Scroll`) |
| `Alt + Shift` | Switch keyboard layout (`EN` / `RU`) |
| `Mod + P` / `Mod + Alt + P` | Screenshot region / Screenshot + Satty editor |
| `Mod + Alt + V` | Clipboard history (`cliphist`) |
| `Mod + N` | Notification center (`SwayNC`) |
| `Mod + Alt + L` | Lock screen (`ascii-lock`) |

---

## Repository Layout

```text
├── config/
│   ├── ascii-lock/   # Native C Wayland ASCII lockscreen & procedural converter
│   ├── eww/          # Eww bar, popups, watchdog, bar-fit, power & GPU telemetry
│   ├── hypr/         # Hypridle idle/lock/battery-suspend config
│   ├── kitty/        # Kitty terminal theme & config
│   ├── niri/         # Niri WM config, window rules, cursor-shake & helper scripts
│   ├── rofi/         # Rofi launcher themes & TOP-apps frequency script
│   ├── swaync/       # SwayNC notification center config & dynamic theme
│   └── theme-hub/    # GTK4/Libadwaita Control Center + Welcome app
├── gpu-run           # Smart dGPU/iGPU app launcher wrapper
├── xbox360-run       # Per-game Xbox 360 controller wrapper
├── install.sh        # Automated Arch/CachyOS installer with backup & validation
├── update.sh         # Safe in-place updater (preserves all personal settings)
├── LICENSE           # GNU General Public License v3.0
├── THIRD_PARTY_NOTICES.md
└── README.md
```

---

## Copyright

Copyright © 2026 NightCutterFly.

Unless otherwise stated, original Niri ASCII code and configurations are licensed under GNU GPL-3.0-only.

Third-party components retain their respective copyrights and licenses.

---

## License

This repository is distributed under the **GNU General Public License v3.0** — see [LICENSE](LICENSE) for the full text.
Third-party attributions and licenses (including `adi1090x/rofi` and Wayland protocol headers) are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

## Notes
- *Built with AI assistance, daily-driven and tested on Arch Linux / CachyOS.*
