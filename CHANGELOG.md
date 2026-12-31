# Changelog

All notable changes to **Niri ASCII Desktop** are documented in this file.

## [0.1.0-alpha.3] - 2026-12-31

### Added
- **Primary Display Selection (`system_pages.py`, `bar-fit.py`, `display-failsafe.py`):** Explicit `primary_output` across Niri (`focus-at-startup`), Eww (`:monitor` matched via Wayland `GdkMonitor::model`), SwayNC preferred output, `xrandr --primary`, and hotplug fallback.
- **GTK4 HUD Launcher & Theme Hub Launcher Tab (`hud-launcher.py`, `launcher_page.py`, `launcher.sh`):** Integrated GTK4 + Libadwaita + `gtk4-layer-shell` app launcher with custom tabs, folders, ASCII row markers, `Ctrl+1..9` hotkeys, O(1) in-place row reorder, DnD edge autoscroll, `0600` IPC socket, and launcher mode selector in *Theme Hub → Оформление → Лаунчер*.
- **Eww Hover-Expand Widgets & Display Projection Modes (`eww.yuck`, `niri-workspaces.py`, `bar-fit.py`, `extra_pages.py`):** Grouped multi-monitor hover-expand workspaces, isolated mic hover from volume slider, `tight` bar scaling mode with daemon restart on scale change (`2.0x`), search button, and Win+P display projection modes (with honest `wl-mirror` check for Duplicate).
- **ASCII Screensaver Upgrades (`ascii_lock.c`, `ascii_screensaver.h`):** Idle `--screensaver` mode with 15 procedural C animations, hybrid lockscreen promotion, numeric clock/battery HUD, and Theme Hub / Hypridle configuration.

### Security & Hardening
- **Isolated Privileged Helpers (`niri-ascii-helper.py`, `install-system-helpers.sh`):** Replaced temporary root shell scripts with a fixed validated helper installed under `/usr/local/libexec/niri-ascii/` (`root:root 0755`); prohibited root execution/copying from `~/.config`.
- **Dedicated PAM Service (`config/ascii-lock/ascii-lock.pam`):** Switched `ascii-lock` to `/etc/pam.d/ascii-lock` with `pam_acct_mgmt` and safe `hyprlock` fallback; removed legacy Python `config/ascii-lock/lock.py`.
- **Xray & Firewall Hardening (`xray-sub-update.py`, `vpn_page.py`, `niri-ascii-helper.py`):** Restricted Xray configs/backups to `0640 root:xray`, enforced HTTPS-only subscriptions with HTTP downgrade redirect blocking and size cap, and moved firewall rules to an isolated `table inet niri_ascii_fw` without `flush ruleset` or `forward drop`.
- **udev & `/tmp` Hygiene (`71-sony-controller-leds.rules`, `wallpaper-ctl.sh`, `eww.yuck`, `screenshot-edit.sh`):** Replaced world-writable `0666` gamepad LED permissions with `uaccess`/`input` `0660`, moved Eww logs, Satty temp screenshots, and wallpaper error temp files to `$XDG_RUNTIME_DIR`.
- **i18n Duplicate Key Fix (`i18n.py`, `tests/test_i18n_keys.py`):** Split duplicate translation key and added AST/CI duplicate-key checks.

### Performance & Fixes
- **Event-Driven Background Daemons:** Consolidated duplicate Eww watchdogs (`watch.sh` now purely event-driven, `eww-watchdog.sh` caches `eww_pid` with `sleep 6`), replaced `ls -t` socket lookups with pure-Bash `stat` loops, added D-Bus `arg0namespace` filtering in `mpris-watch.sh`, eliminated subshell forks in `sys-stats.sh` and `watch.sh`, cached output order in `niri-workspaces.py`, added topology signature caching in `display-failsafe.py`, and switched `gpu-switch-daemon.py` from 2s polling to `udevadm monitor`.
- **HUD Launcher & Display Scale Fixes:** Fixed `ctypes.CDLL("libgtk4-layer-shell.so")` preload corner gap, replaced `__import__("time")` with top-level `import time`, flushed `Adw.SpinRow` before applying display scale, defaulted display controls to `primary_output`, and restored bar volume/mic/brightness immediately on Eww crash recovery.
- **Installer & Updater Preservation (`install.sh`, `update.sh`):** Added `gtk4-layer-shell` and `wl-mirror` to `PACMAN_OPTIONAL`; preserved `gpu-hw.json`, `capture-state.json`, `rofi/{top-apps,hud-launcher,launcher-mode}.json`, and `rofi/custom/` across reinstalls; synced `icon-templates` and `icon-templates-ascii` SVGs in `update.sh`; removed redundant `eww reload` after `start.sh`.
- **Headless CI Test Fixes (`.github/workflows/ci.yml`, `tests/`):** Fixed GTK4/Adw typelib probing in 6 test files so all 19 Python suites pass both with no `gi` module and with `gi` lacking Gtk 4.0 typelibs; added `test_primary_display.py`, `test_bar_and_launcher.py`, `test_hud_launcher.py`, and 7 audited shell scripts to CI.
- **One-Command GitHub Bootstrap & Auto `eww`/`mpvpaper` Install (`bootstrap.sh`, `install.sh`, `README.md`):** Added standalone `bootstrap.sh` (`bash <(curl -fsSL .../bootstrap.sh)`), added `base-devel`, `git`, `gtk3`, `gtk-layer-shell`, `libdbusmenu-gtk3`, `mpvpaper`, and `eww` to `PACMAN_OPTIONAL`, auto-bootstrapped `paru`/`yay` (or `yay-bin`) when missing, pre-installed `rust` to avoid interactive `cargo` prompts, and added `eww-git` / direct AUR build fallbacks.
- **Lenovo + NVIDIA Laptop Compatibility (`install-gpu-policy.sh`, `gpu-run`, `wallpaper-ctl.sh`, `backlight_ctl.py`, `battery_ctl.py`, `niri-ascii-helper.py`, `system_pages.py`, `battery-popup.py`, `ascii_lock.c`, `install-login.sh`):** Installed universal `gpu-power-apply.{service,timer}` and `99-gpu-power.rules` (`ATTR{type}=="Mains"` for `AC`/`ADP0`/`ACAD`); matched Intel/AMD Vulkan ICDs by vendor ID; prioritized enabled DRM backlight connectors and passed exact raw targets to `brightnessctl`; added Lenovo `ideapad_acpi` `conservation_mode` support across Theme Hub, Eww battery popup, and `niri-ascii-helper lenovo-conservation`; switched `ascii_lock.c` battery discovery to `type == "Battery"` / `scope != "Device"`; added `systemd-sysusers` safeguard in `install-login.sh` before `usermod greeter`.

## [0.1.0-alpha.2] - 2026-12-14

### Added
- **Rofi Custom App Picker (`config/rofi/scripts/top-apps.py`):** Added "Найти приложение" tile directly in Rofi (`TOP` & manage menu) supporting manual path entry and graphical file picker (creating `~/.local/share/applications/niri-custom-*.desktop` and pinning automatically).
- **Theme Hub VPN App List (`config/theme-hub/vpn_page.py`):** Full recursive `.desktop` scanning across user, system, Flatpak, and Snap directories, live Refresh button, "+ По пути…" custom app adder, and "Показать все" toggle.

### Security & Fixes
- **GPU Backend Detection & Installation (`gpu_page.py`, `install-gpu-policy.sh`, `gpu-policy-helper.sh`):** Explicit 4-state backend status (`not_installed`, `needs_setup`, `ready`, `check_failed`), manual installation/setup action from Theme Hub, removal of silent `|| true` / `exit 0` masking, and post-action verification against actual GPU state to prevent false success reports (`tests/test_gpu_backend_install.py`, 9/9 OK).
- **Production GPU Lifecycle & Service Restoration (`gpu-power-state.sh`):** Added PCI audio function (`0x04*`) occupancy check before dGPU sleep, automatic PCI rescan + driver reload recovery on PCI remove failure, and exact restoration of only previously active GPU services on failed sleep (`tests/test_gpu_power_state_mock.sh`, 14/14 PASS).
- **Bounded Installer Rollback (`install.sh`):** Extended rollback to track and restore/clean installer-managed files outside `~/.config` (`~/.local/{bin,lib,share/applications}`, `~/.config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf`) while documenting explicit rollback boundaries.
- **Release Documentation Alignment:** Synchronized `README.md`, `KNOWN_ISSUES.md`, `RELEASE_NOTES.md`, and `RELEASE_READINESS.md` with actual release status, CI runs, and Greetd caveats.

## [0.1.0-alpha.1] - 2026-12-13

### Added
- **Desktop Layouts & Themes:** 6 desktop layouts (`Floating Islands`, `Bottom Taskbar (Windows)`, `Cyber Tiling`, `Dynamic Island Capsules`, `CRT Terminal (ASCII)`, `Cyber-Glass (ASCII)`) and built-in color themes in `config/theme-hub/`.
- **GTK4 / Libadwaita Control Center (`Theme Hub`):** Resident D-Bus daemon (`config/theme-hub/app.py`) with bilingual **English / Russian** UI (`i18n.py`), display arrangement editor, power/battery/Hypridle controls, dynamic GPU page, gamepad tester & calibration, Xray VPN/VPS manager, and `nftables` firewall.
- **Welcome & Quick-Start App (`welcome.py`):** Beginner-friendly guide (`Mod + F1`) with layout switcher, keybinding cheatsheet, gaming setup tips, and 1-click package installer.
- **Native C ASCII Lockscreen (`config/ascii-lock/`):** Wayland session lockscreen (`ascii_lock.c`, `ascii_core.c`) with procedural/video ASCII playback and particle shatter (`Mod + Alt + L`).
- **Eww Bar & Safeguards:** Dynamic bar auto-fit (`bar-fit.py`), crash watchdog (`eww-watchdog.sh`), display failsafe (`display-failsafe.py`), and `dGPU` / `iGPU` telemetry (`sys-stats.sh`, `battery-popup.py`).
- **Install, Update, Diagnostics & CI:** Release-pinned `install.sh` with dependency preflight and backups, safe in-place `update.sh` with persistent ASCII Lock build marker (`~/.local/state/niri-ascii/ascii-lock-build.sha256`), `niri-debug-report` diagnostic collector, GitHub Actions CI (`.github/workflows/ci.yml`), `LICENSE` (`GPL-3.0-only`), and `THIRD_PARTY_NOTICES.md`.

### Security & Fixes
- Made experimental Greetd Display Manager integration strictly manual/opt-in (never run automatically by `install.sh`), with explicit confirmation in `install-login.sh` and *Theme Hub → Lock & Login*, one-time state manifest & file backup in `/var/lib/ascii-lock/restore/`, automatic rollback on mid-install failure, and `--restore` / `--restore-dm` recovery.
- Fixed negative pointer arithmetic in `draw_particle_band()` (`config/ascii-lock/ascii_core.c`) and added ASan/UBSan clipping tests.
- Made `config/ascii-lock/build.sh` compile into a temporary directory with `trap` cleanup and atomic replacement only after verifying both binaries.
- Added strict `install.sh` dependency preflight before modifying `~/.config`, and preserved `~/.config/theme-hub/themes/99-wallpaper.json` across reinstalls.
- Fixed `update.sh` to back up `theme.kdl` before running `apply.py`, prevent automatic switching from detached release tags to `main`, and refuse pulling over uncommitted changes.
- Removed `ASCII_LOCK_TEST_UNLOCK` and `ASCII_LOCK_TEST_END` environment bypasses from `ascii_lock.c`.
- Added strict `ACTION` (`wake|sleep|auto`) and `MODE` (`auto|force-on|force-off`) validation in `gpu-policy-helper.sh`.
- Enforced `0600` permissions and IPv4/IPv6/URL/UUID/Bearer/secret/hostname/username redaction in `niri-debug-report` with automated tests.
- Required explicit `[y/N]` confirmation in `install.sh` for adding the user to the `input` group.
- Added transactional `~/.config` rollback in `install.sh` on `apply.py` or `niri validate` failure, preserving unrelated user directories.
- Added WirePlumber USB audio software mixer rule (`config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf`) to prevent volume cutoff below ~50% on USB headsets/DACs.
- Fixed folder opening in Theme Hub (`open_directory()` / `config/niri/open-file-manager.sh`) so opening folders launches a GUI file manager instead of a terminal when `xdg-mime` points to a terminal/editor.
- Added dynamic `/sys/class/power_supply/*` battery discovery (`BAT0`/`BAT1`/etc.), portable `/sys/class/backlight/*` controller, unified PCI/DRM GPU handle detection (`gpu_handles.py`), and explicit GPU power FSM (`gpu_power_fsm.py`).
