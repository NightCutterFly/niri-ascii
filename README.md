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
1. **Floating Islands** — clean floating pills with a 6×3 showcase app launcher.
2. **Bottom Taskbar (Windows)** — full-width bottom bar with a Start button (`⊞`), workspaces, tray, and clock — great for Windows newcomers.
3. **Cyber Tiling** — zero-radius architectural HUD + Raycast-style launcher.
4. **Dynamic Island Capsules** — 3 minimal capsule islands + Spotlight-style launcher.
5. **CRT Terminal (ASCII)** — `0px` sharp corners, CRT scanlines, phosphor glow, pixel icons, LED sliders, live CPU/GPU sparklines, and a 5-bar media equalizer.
6. **Cyber-Glass (ASCII)** — translucent scanline glass pills, neon bottom accents, Cyber-HUD Rofi.

### GTK4 / Libadwaita Control Center (`Mod + Alt + T`)
Resident D-Bus daemon (`~15 ms` instant open) with **English / Russian** UI switching:
- **Appearance:** Built-in & custom color themes, wallpaper palette extractor, live wallpapers (`awww` for static/GIF/WebP + `mpvpaper` for MP4/WebM/MKV), fonts, opacity/blur/animations, window border & background tint toggle, and ASCII lockscreen video library.
- **Displays & Audio:** Drag-and-drop multi-monitor editor (resolution, refresh rate, scale, rotation, VRR, 15s auto-revert), PipeWire/WirePlumber volume & per-app audio mixer.
- **Hardware & Power:** Dynamic GPU detection (NVIDIA/AMD/Intel via PCI/lspci — no hardcoded GPU models; automatically disables dGPU daemons on iGPU-only PCs), live `dGPU` / `iGPU` wattage & utilization telemetry, battery charge limits (ASUS & standard sysfs), and Hypridle sleep timers.
- **Gaming & Peripherals:** Native DualShock 4 / DualSense / Xbox monitor, stick calibration, deadzone & RGB LED control, persistent Xbox 360 emulation, and short-tap PS button launcher for fullscreen Steam Big Picture.
- **Networking & System:** Xray VLESS/Reality VPN & subscription manager, `nftables` firewall, interactive Niri hotkey capturer, default MIME apps, screenshot/screencast tools, diagnostic bug-report collector (`niri-debug-report`), and config backup (`.zip`).

### Beginner-Friendly Welcome & Quick-Start App (`Mod + F1`)
Opens automatically on first login (can be toggled off or reopened anytime via `Super + F1`, the `?` button in Settings, or right-clicking the settings icon on the panel):
- **1-click layout toggle** between *Floating Panels (Niri)* and *Windows-style Bottom Taskbar*.
- **30-second Niri tiling guide** and visual keycap hotkey cheatsheet.
- **Linux Gaming quick-start** (Steam Play / Proton, Lutris, ProtonDB, hybrid GPU tips).
- **1-click essential apps installer** (`Steam`, `Lutris`, `Telegram`, `Discord`, `Firefox`, `VLC`, `OBS Studio`, `qBittorrent`, `LibreOffice`).

### Native C ASCII Lockscreen (`ascii-lock`)
- Written in pure C (`wayland-client`, `ext-session-lock-v1`, `wlr-layer-shell`, `wlr-screencopy`, OpenMP).
- `~5 ms` cold start, live screen crystallization into ASCII, custom video/procedural loop, and 240 FPS particle shatter on unlock (`Mod + Alt + L`).
- **Experimental / Optional Login Manager (`greetd`):** By default, only active-session screen locking (`Mod + Alt + L`) is enabled — `install.sh` never installs or replaces your system Display Manager. Users may opt in manually via *Theme Hub → Lock & Login* (confirmation dialog) or `sudo ~/.config/ascii-lock/install-login.sh` (interactive `[y/N]` prompt). Before modifying system files, `install-login.sh` saves a one-time snapshot and backups (`/etc/greetd/*`, polkit rule, `/usr/local/bin/*`) to `/var/lib/ascii-lock/restore/`, attempts automatic rollback on install error, and supports `--restore` / `--restore-dm <unit|none>` (changes apply after reboot). **Caveat:** experimental feature — verified in isolated mock tests only, not guaranteed across all live Display Manager setups.

### Self-Healing Desktop Safeguards
- **Display Failsafe (`display-failsafe.py`):** automatically re-enables the built-in display if all connected outputs end up disabled.
- **Eww Watchdog & Auto-Fit (`eww-watchdog.sh`, `bar-fit.py`):** automatically recovers the panel on crash and adapts bar density to screen scale (100%–150%) to prevent overflow.
- **GPU-Safe UI:** GTK4 Control Center and Welcome app are pinned to the iGPU so they never block dGPU sleep (`0 W`).

---

## Quick Install (Arch Linux / CachyOS)

> **Recommended base:** [CachyOS](https://cachyos.org/) or Arch Linux with `pacman` (if `yay`/`paru` is missing, `install.sh` offers to install it automatically to fetch `eww` and `mpvpaper`).

### One-command install from GitHub

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/NightCutterFly/niri-ascii/main/bootstrap.sh)
```

### Or clone a specific release tag manually

```bash
git clone --branch v0.1.0-alpha.2 https://github.com/NightCutterFly/niri-ascii.git ~/niri-ascii-dotfiles && cd ~/niri-ascii-dotfiles && chmod +x install.sh && ./install.sh
```

What `install.sh` does:
1. Optionally installs required and optional official packages via `pacman` (`niri`, `xwayland-satellite`, `rofi`, `swaync`, `kitty`, `awww`, `gtk4`, `libadwaita`, `gcc`, `wayland-protocols`, `libxkbcommon`, `gtk4-layer-shell`, `wl-mirror`, and `mpvpaper` when available in repo).
2. Automatically checks/bootstraps an AUR helper (`paru`/`yay`) if missing, pre-installs `rust` to avoid interactive `cargo` prompts, and installs `eww` (with `eww-git` / direct AUR fallback) and optional `mpvpaper`.
3. Runs a **dependency preflight check** — if any required command, Python module, or C build library is missing, the installer aborts **before** creating backups or modifying `~/.config`.
4. Backs up your existing managed `~/.config/*` directories to a unique `~/.config-backup-<timestamp>-<id>` directory and preserves personal Theme Hub JSON state files (including `themes/99-wallpaper.json`).
5. Installs all configs with portable `$HOME` paths, compiles `ascii-lock` and the optional Telegram Wayland WebKit shim, validates the Niri config, and reloads the live session (`install.sh` never replaces your system Display Manager automatically; experimental Greetd setup is opt-in via `install-login.sh`). If `apply.py`, `niri validate`, or an earlier file step fails, `install.sh` automatically rolls back managed `~/.config/*` directories and tracked installer files in `~/.local/{bin,lib,share/applications}` and `~/.config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf` (restoring prior files or removing newly created ones). **Rollback boundaries:** system packages installed via `pacman`/AUR, `input` group membership, and empty user media/cache folders are **not** automatically reverted.

After installation, **reboot** (or log out and select the **Niri** session).

---

## Updating & Rollback

Update scripts, Theme Hub, Eww bar, layouts, and fixes **without reinstalling packages or resetting your personal settings** (your theme, wallpapers, monitor layout `niri/settings.kdl`, VPN/Xray config, GPU/gamepad settings, and pinned Rofi apps are preserved).

### Upgrade to a new release tag

```bash
TAG=v0.1.0-alpha.2 && cd ~/niri-ascii-dotfiles && git fetch --tags && git checkout --detach "$TAG" && ./update.sh --no-pull
```

### Roll back to a previous release tag

```bash
TAG=v0.1.0-alpha.1 && cd ~/niri-ascii-dotfiles && git checkout --detach "$TAG" && ./update.sh --no-pull
```

> **Note:** Rolling back restores Niri ASCII dotfiles, scripts, and configs only. It does **not** downgrade or remove system packages (`pacman`/AUR) or GPU/system drivers.

### Developers tracking `main`

If your local repository is checked out on `main` with a clean working tree, running `./update.sh` fast-forwards `main` (`git pull --ff-only`) before applying updates. If you are on a detached release tag, `./update.sh` will **not** switch you to `main`.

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
├── LICENSE           # GNU GPL-3.0-only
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

This repository is distributed under **GNU GPL-3.0-only** — see [LICENSE](LICENSE) for the full text.
Third-party attributions and licenses (including `adi1090x/rofi` and Wayland protocol headers) are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

## Notes
- *Built with AI assistance, daily-driven and tested on Arch Linux / CachyOS.*
