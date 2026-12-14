# Niri ASCII Desktop `v0.1.0-alpha.2` (Alpha Pre-Release)

> **Alpha Disclaimer:** Alpha pre-release (`v0.1.0-alpha.2`, `2026-12-14`). Configuration schemas, layouts, installer/updater flows, and helper scripts may change before `1.0`. Always back up important files before installing.

## What is Niri ASCII Desktop?
**Niri ASCII Desktop** is a Wayland desktop environment configuration and tooling suite built around **Niri**, **Eww**, **Rofi**, **SwayNC**, **Kitty**, a native C ASCII session lockscreen (`ascii-lock`), and a bilingual (English / Russian) **GTK4 / Libadwaita Control Center (Theme Hub)**.

## Highlights
- **6 One-Click Desktop Layouts** (switchable in *Theme Hub → Layouts*):
  1. `Floating Islands`
  2. `Bottom Taskbar (Windows)`
  3. `Cyber Tiling`
  4. `Dynamic Island Capsules`
  5. `CRT Terminal (ASCII)`
  6. `Cyber-Glass (ASCII)`
- **Theme Hub Control Center (`Mod + Alt + T`):** Built-in & custom themes, wallpaper palette extraction, display arrangement editor, PipeWire/WirePlumber audio mixer, dynamic GPU page, battery/Hypridle controls, gamepad monitor & calibration, Xray VPN/VPS manager, `nftables` firewall, and config backup (`.zip`).
- **Welcome & Quick-Start App (`Mod + F1`):** Beginner-friendly Niri guide, keybinding cheatsheet, layout switcher, gaming tips, and 1-click app installer.
- **Native C ASCII Lockscreen (`Mod + Alt + L`):** Active-session Wayland lockscreen (`ext-session-lock-v1`, `wlr-screencopy`, OpenMP) with live ASCII crystallization, procedural/video loops, and particle shatter on unlock.
- **Custom Utilities:** `gpu-run`, `xbox360-run`, `niri-debug-report` (with `0600` permissions and best-effort secret/IP/URL redaction), `eww-watchdog.sh`, `bar-fit.py`, and `display-failsafe.py`.

## Supported Distributions & Key Dependencies
- **Target Distros:** Arch Linux / CachyOS with `pacman` and an AUR helper (`paru`, `yay`, or `pikaur`).
- **Required Components:** `niri`, `xwayland-satellite`, `eww` (AUR), `rofi`, `swaync`, `kitty`, `awww`, `jq`, `bc`, `socat`, `libnotify`, `python` (`python-gobject`, `python-cairo`, `python-pillow`, `python-numpy`), `gtk4`, `libadwaita`, `gcc`, `pkgconf`, `wayland`, `wayland-protocols`, `libxkbcommon`, `pam`.
- **Optional Components:** `mpvpaper` (AUR, for MP4/WebM/MKV video wallpapers), `hypridle`, `btop`, `satty`, `wf-recorder`, `ttf-jetbrains-mono-nerd`.

## Installation
```bash
git clone --branch v0.1.0-alpha.2 https://github.com/NightCutterFly/niri-ascii.git ~/niri-ascii-dotfiles && cd ~/niri-ascii-dotfiles && chmod +x install.sh && ./install.sh
```
`install.sh` runs a dependency preflight check **before** touching `~/.config`, backs up existing managed configs and tracked user files to `~/.config-backup-<timestamp>-<pid>`, preserves personal Theme Hub JSON state files (including `themes/99-wallpaper.json`), and rolls back managed `~/.config/*` dirs plus tracked files in `~/.local/{bin,lib,share/applications}` and `~/.config/wireplumber/` on failure.

## Updating & Recovery
- **Upgrade from `v0.1.0-alpha.1`:** `TAG=v0.1.0-alpha.2 && cd ~/niri-ascii-dotfiles && git fetch --tags && git checkout --detach "$TAG" && ./update.sh --no-pull`
- **Roll back to `v0.1.0-alpha.1`:** `TAG=v0.1.0-alpha.1 && cd ~/niri-ascii-dotfiles && git checkout --detach "$TAG" && ./update.sh --no-pull`
- **Manual config restore:** `cp -a ~/.config-backup-<timestamp>-<pid>/. ~/.config/`
- **Greetd Display Manager rollback (if manually enabled):** `sudo ~/.config/ascii-lock/install-login.sh --restore` (or explicit `sudo ~/.config/ascii-lock/install-login.sh --restore-dm <sddm.service|gdm.service|lightdm.service|ly.service|none>`); applies after reboot.
- *Note:* Rolling back restores dotfiles/configs/scripts only; it does **not** downgrade system packages or GPU drivers.

## Experimental Features & Known Limitations
- **Experimental / Optional Greetd Display Manager Integration:**
  - **Enabled by default:** Active-session ASCII Lock (`Mod + Alt + L`) only. `install.sh` does **not** install, enable, or modify `greetd.service` or your existing Display Manager.
  - **Manual opt-in:** Available manually via *Theme Hub → Lock & Login* (confirmation dialog, default action Cancel) or `sudo ~/.config/ascii-lock/install-login.sh` (interactive `[y/N]` prompt).
  - **Backup & rollback:** Creates a one-time state snapshot and file backup in `/var/lib/ascii-lock/restore/` (`manifest.env` + `files/`), attempts automatic rollback on mid-install errors, and provides `--restore` / `--restore-dm <unit|none>` (changes take effect after reboot).
  - **Support caveat:** Verified only in isolated mock tests (`tests/test_install_login_restore.sh`, 7/7 PASS); real-hardware reboot across arbitrary Display Manager setups is not guaranteed.
- **Hybrid GPU power management** (`NVIDIA`/`AMD`/`Intel`) depends on vendor drivers, kernel PCI power control, and laptop firmware; untested hardware combinations are not guaranteed.
- See [KNOWN_ISSUES.md](KNOWN_ISSUES.md) and [RELEASE_READINESS.md](RELEASE_READINESS.md) for the full list of limitations and test coverage.

## Reporting Bugs
Use the GitHub Bug Report form (`.github/ISSUE_TEMPLATE/bug_report.yml`) and optionally attach output from `niri-debug-report` after **manually reviewing** the generated file for any remaining private data.
