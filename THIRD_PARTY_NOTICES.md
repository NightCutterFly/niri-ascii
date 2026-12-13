# Third-Party Notices

This repository (`Niri ASCII Desktop`) is licensed under **GNU GPL-3.0-only** (see [LICENSE](LICENSE)). It includes or adapts files from the following third-party open-source projects. Original copyright notices and license terms are preserved in the respective files.

## 1. adi1090x / rofi
- **Source:** https://github.com/adi1090x/rofi
- **Author:** Aditya Shakya (`@adi1090x`)
- **License:** GNU General Public License v3.0 (GPL-3.0)
- **Modifications:** Adapted launcher styles, colors, and scripts for Niri ASCII dynamic theming (`config/rofi/launchers/`, `config/rofi/applets/`, `config/rofi/powermenu/`, `config/rofi/scripts/`, `config/rofi/colors/`, `config/rofi/config.rasi`).
- **Source Redistribution:** Redistributed in source form under GPL-3.0-compatible terms; original attribution headers retained.
- **Additional Notes:**
  - `config/rofi/colors/tokyonight.rasi` was contributed by Levi Lacoss (`@fishyfishfish55`, `adi1090x/rofi` PR #99) and is distributed under the upstream repository's GPL-3.0 license.
  - **Manual verification recommended for bundled Rofi images:** `config/rofi/images/` (`a.png`–`j.jpg`, `flowers-*.png`, `gradient.png`, `paper.png`, `user.jpeg`, `anime.jpg`, `anime-rofi.jpg`) contains stock images from `adi1090x/rofi` and/or custom banner artwork whose individual upstream image licenses are not documented per-file. Maintainer should verify or replace `anime.jpg` / `anime-rofi.jpg` / `user.jpeg` if strict media provenance is required.

## 2. Wayland & wlroots Protocol Specifications and Generated Bindings (`config/ascii-lock/`)
Generated C client headers and protocol code via `wayland-scanner` from official Wayland/wlroots XML protocol specifications (all MIT / Expat licensed, compatible with GPL-3.0-only):
- **`viewporter-client.h`, `viewporter-protocol.c`** — Copyright © 2013–2016 Collabora, Ltd. (MIT / Expat License)
- **`ext-session-lock-client.h`, `ext-session-lock-protocol.c`** — Copyright 2021 Isaac Freund (MIT / Expat License)
- **`wlr-layer-shell-unstable-v1.xml`, `wlr-layer-shell-client.h`, `wlr-layer-shell-protocol.c`** — Copyright © 2017 Drew DeVault (MIT / Expat License)
- **`wlr-screencopy-unstable-v1.xml`, `wlr-screencopy-client.h`, `wlr-screencopy-protocol.c`** — Copyright © 2018 Simon Ser (MIT / Expat License)

## 3. Original Niri ASCII Components (No Third-Party Bundled Fonts or Wallpapers)
- **Bundled fonts:** None (fonts such as `ttf-jetbrains-mono-nerd` and `noto-fonts` are installed as system packages via `pacman`, not redistributed in this repository).
- **Bundled wallpapers:** None.
- **SVG icons (`config/eww/icons/`, `config/theme-hub/icon-templates/`, `config/theme-hub/icon-templates-ascii/`):** Minimal geometric/pixel-grid SVGs authored for Niri ASCII.
- **Native C utilities (`config/ascii-lock/ascii_core.c`, `config/ascii-lock/ascii_lock.c`, `config/ascii-lock/atlas_data.h`, `telegram-prefer-webkit41.c`):** Original Niri ASCII source code (note: `atlas_data.h` is generated at build time by `gen_atlas_header.py` from system monospace glyphs).
