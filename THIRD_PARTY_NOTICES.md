# Third-Party Notices

This repository (`Niri ASCII Desktop`) is licensed under **GNU GPL-3.0-only** (see [LICENSE](LICENSE)). It includes or adapts files from the following third-party open-source projects. Original copyright notices and license terms are preserved in the respective files.

---

## 1. adi1090x / rofi (Themes, Styles, Scripts)
- **Source:** https://github.com/adi1090x/rofi
- **Author:** Aditya Shakya (`@adi1090x`)
- **License:** GNU General Public License v3.0 (GPL-3.0)
- **Scope:** `config/rofi/launchers/`, `config/rofi/applets/`, `config/rofi/powermenu/`, `config/rofi/scripts/`, `config/rofi/colors/`, `config/rofi/config.rasi`.
- **Redistribution & Attribution:** Redistributed in source form under GPL-3.0-compatible terms; original attribution headers retained.
- **Additional Contributor Note:**
  - `config/rofi/colors/tokyonight.rasi` was contributed by Levi Lacoss (`@fishyfishfish55`, `adi1090x/rofi` PR #99) and is distributed under the upstream repository's GPL-3.0 license.

---

## 2. Raster Images in `config/rofi/images/` (Audit & Provenance Status)

| Files | Origin | Author | License | Attribution / Redistribution Status |
| :--- | :--- | :--- | :--- | :--- |
| `a.png`, `b.png`, `c.png`, `d.png`, `e.jpg`, `f.png`, `g.png`, `h.jpg`, `i.jpg`, `j.jpg`, `flowers-1.png`, `flowers-2.png`, `flowers-3.png`, `gradient.png`, `paper.png`, `user.jpeg` | Bundled in `adi1090x/rofi` (`files/images/`) | Not individually documented upstream | Repository-level GPL-3.0; **per-file artwork licenses unverified** | **Verification / replacement recommended:** upstream `adi1090x/rofi` does not document per-image authors or source licenses. Replace with original/CC0 assets or verify provenance before broad redistribution. |
| `anime-rofi.jpg` | Original procedural dark geometric grid banner generated for Niri ASCII | NightCutterFly (Niri ASCII) | GNU GPL-3.0-only | Self-authored replacement (unverified `anime.jpg` and unreferenced `*.pnm` files were removed). |

---

## 3. Wayland & wlroots Protocol Specifications and Generated Bindings (`config/ascii-lock/`)
Generated C client headers and protocol code via `wayland-scanner` from official Wayland/wlroots XML protocol specifications (all MIT / Expat licensed, compatible with GPL-3.0-only; copyright notices preserved in file headers):
- **`viewporter-client.h`, `viewporter-protocol.c`** — Copyright © 2013–2016 Collabora, Ltd. (MIT / Expat License)
- **`ext-session-lock-client.h`, `ext-session-lock-protocol.c`** — Copyright 2021 Isaac Freund (MIT / Expat License)
- **`wlr-layer-shell-unstable-v1.xml`, `wlr-layer-shell-client.h`, `wlr-layer-shell-protocol.c`** — Copyright © 2017 Drew DeVault (MIT / Expat License)
- **`wlr-screencopy-unstable-v1.xml`, `wlr-screencopy-client.h`, `wlr-screencopy-protocol.c`** — Copyright © 2018 Simon Ser (MIT / Expat License)

---

## 4. Original Niri ASCII Components (No Third-Party Bundled Fonts or Wallpapers)
- **Bundled fonts:** None (fonts such as `ttf-jetbrains-mono-nerd` and `noto-fonts` are installed as system packages via `pacman`, not redistributed in this repository).
- **Bundled wallpapers:** None.
- **Documentation screenshots (`screenshots/*.jpg`):** Captured by the Niri ASCII maintainer (`NightCutterFly`) for `README.md`.
- **SVG icons (`config/eww/icons/`, `config/theme-hub/icon-templates/`, `config/theme-hub/icon-templates-ascii/`):** Minimal geometric/pixel-grid SVGs authored for Niri ASCII.
- **Native C utilities (`config/ascii-lock/ascii_core.c`, `config/ascii-lock/ascii_lock.c`, `config/ascii-lock/atlas_data.h`, `telegram-prefer-webkit41.c`):** Original Niri ASCII source code (note: `atlas_data.h` is generated at build time by `gen_atlas_header.py` from system monospace glyphs).
