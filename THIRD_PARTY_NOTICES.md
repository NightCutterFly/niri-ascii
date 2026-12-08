# Third-Party Notices

This project includes or adapts files from the following third-party open-source projects. Original copyright notices and license terms are preserved in the respective files.

## 1. adi1090x / rofi
- **Source:** https://github.com/adi1090x/rofi
- **Author:** Aditya Shakya (`@adi1090x`)
- **License:** GNU General Public License v3.0 (GPL-3.0)
- **Scope:** Base Rofi launcher styles, applets, powermenu, scripts, colors, and images (`config/rofi/launchers/`, `config/rofi/applets/`, `config/rofi/powermenu/`, `config/rofi/scripts/`, `config/rofi/colors/`, `config/rofi/config.rasi`).
- **Notes:** `config/rofi/colors/tokyonight.rasi` was contributed by Levi Lacoss (`@fishyfishfish55`, `adi1090x/rofi` PR #99) and is distributed under the repository's GPL-3.0 license.

## 2. Wayland Protocol Bindings (`config/ascii-lock/`)
Generated C client headers and protocol code via `wayland-scanner` from official Wayland/wlr protocol specifications:
- **`viewporter-client.h`, `viewporter-protocol.c`** — Copyright © 2013–2016 Collabora, Ltd. (MIT / Expat License)
- **`ext-session-lock-client.h`, `ext-session-lock-protocol.c`** — Copyright 2021 Isaac Freund (MIT / Expat License)
- **`wlr-layer-shell`, `wlr-screencopy` protocol headers** — wlroots / Wayland protocol contributors (MIT / Expat License)
