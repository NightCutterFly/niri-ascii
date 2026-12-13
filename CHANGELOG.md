# Changelog

All notable changes to **Niri ASCII Desktop** are documented in this file.

## [0.1.0-alpha.1] - Unreleased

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
