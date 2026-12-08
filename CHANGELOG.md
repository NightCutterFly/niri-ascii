# Changelog

All notable changes to **Niri ASCII Desktop** are documented in this file.

## [1.0.0] - 2026-12-08

### Added
- **Desktop Layouts & Themes:** 6 desktop layouts (`Floating Islands`, `Bottom Taskbar (Windows)`, `Cyber Tiling`, `Dynamic Island Capsules`, `CRT Terminal (ASCII)`, `Cyber-Glass (ASCII)`) and built-in color themes in `config/theme-hub/`.
- **GTK4 / Libadwaita Control Center (`Theme Hub`):** Resident D-Bus daemon (`config/theme-hub/app.py`) with bilingual **English / Russian** UI (`i18n.py`), display arrangement editor, power/battery/Hypridle controls, dynamic GPU page, gamepad tester & calibration, Xray VPN/VPS manager, `nftables` firewall, and backup/repo exporter (`repo_builder.py`).
- **Welcome & Quick-Start App (`welcome.py`):** Beginner-friendly guide (`Mod + F1`) with layout switcher, keybinding cheatsheet, gaming setup tips, and 1-click package installer.
- **Native C ASCII Lockscreen (`config/ascii-lock/`):** Wayland session lockscreen & Greetd login engine (`ascii_lock.c`, `ascii_core.c`) with procedural/video ASCII playback and particle shatter.
- **Eww Bar & Safeguards:** Dynamic bar auto-fit (`bar-fit.py`), crash watchdog (`eww-watchdog.sh`), display failsafe (`display-failsafe.py`), and `dGPU` / `iGPU` telemetry (`sys-stats.sh`, `battery-popup.py`).
- **Install, Update & Diagnostics:** Automated `install.sh`, safe in-place `update.sh` with backups, `niri-debug-report` diagnostic collector, `LICENSE` (`GPL-3.0-or-later`), and `THIRD_PARTY_NOTICES.md`.

### Security & Fixes
- Removed `ASCII_LOCK_TEST_UNLOCK` and `ASCII_LOCK_TEST_END` environment bypasses from `ascii_lock.c`.
- Added strict `ACTION` (`wake|sleep|auto`) and `MODE` (`auto|force-on|force-off`) validation in `gpu-policy-helper.sh`.
- Enforced `0600` permissions and IPv4/IPv6/URL/secret/hostname/username redaction in `niri-debug-report`.
- Required explicit `[y/N]` confirmation in `install.sh` for replacing the login manager with Greetd and adding the user to the `input` group.
