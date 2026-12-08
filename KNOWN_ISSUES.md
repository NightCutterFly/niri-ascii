# Known Issues & Limitations

- **Arch Linux / CachyOS Target:** `install.sh` and the 1-click app installer in `welcome.py` rely on `pacman` (and `paru`/`yay` for AUR packages such as `eww` and optional `mpvpaper`). Other distributions require manual dependency installation.
- **`blur` / `background-effect` in Niri:** Standard Niri releases without blur/background-effect support will fail validation on `blur { ... }` blocks. `install.sh` and `update.sh` automatically strip these blocks as a compatibility fallback when `niri validate` reports a blur error.
- **`input` Group Requirement:** `cursor-shake.py` and the live gamepad tester in Theme Hub require read access to `/dev/input/event*` (membership in the `input` group) and a re-login/reboot after being added.
- **Optional Video Wallpapers:** MP4/WebM/MKV live wallpapers require `mpvpaper` (AUR). Without it, static and GIF/WebP wallpapers still work via `awww`.
- **`niri-debug-report` Redaction:** The script performs best-effort redaction of URLs, IPv4/IPv6 addresses, hostnames, usernames, UUIDs, and common secret fields, but full anonymization is not guaranteed. Always review the generated `.txt` file before posting it publicly.
- **Update Backups:** `update.sh` preserves Theme Hub state files, `niri/settings.kdl`, `rofi/top-apps.json`, `ascii-lock/config.json`, and `/etc/xray/*`, while backing up overwritten `config.kdl`, `theme.kdl`, Eww files, and Rofi scripts/launcher to `~/.cache/niri-ascii-update-bak/`.
