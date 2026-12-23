#!/usr/bin/env bash
# ==============================================================================
# Niri ASCII Desktop — Safe In-Place Updater
# Updates scripts, Theme Hub, Eww, Rofi, Niri helpers & layouts WITHOUT
# reinstalling packages or touching personal settings (theme, wallpapers,
# monitor layout, VPN/Xray config, GPU/gamepad state, Rofi pinned apps).
#
# Usage:
#   cd ~/niri-ascii-dotfiles && ./update.sh --no-pull   # apply checked-out release tag
#   cd ~/niri-ascii-dotfiles && ./update.sh             # pull current branch (e.g. main) & apply
# ==============================================================================
set -euo pipefail

REPO_URL="https://github.com/NightCutterFly/niri-ascii.git"
NO_PULL=0
for arg in "$@"; do
  [[ "$arg" == "--no-pull" ]] && NO_PULL=1
done

sync_repo_tree() {
  local dir="$1"
  if [[ -n "$(git -C "$dir" status --porcelain 2>/dev/null || true)" ]]; then
    echo "ERROR: Local uncommitted changes detected in $dir." >&2
    echo "Refusing to pull or switch versions to avoid losing local changes." >&2
    echo "Commit/stash your changes, or run './update.sh --no-pull' to apply the current tree as-is." >&2
    exit 1
  fi

  local branch
  branch="$(git -C "$dir" symbolic-ref --short -q HEAD 2>/dev/null || true)"
  if [[ -z "$branch" ]]; then
    local tag
    tag="$(git -C "$dir" describe --tags --exact-match 2>/dev/null || true)"
    if [[ -n "$tag" ]]; then
      echo "==> Pinned at release tag '$tag' (detached HEAD) — skipping git pull (will not switch to main)."
    else
      echo "==> Detached HEAD detected — skipping git pull (will not switch to main)."
    fi
    echo "    To switch releases: git fetch --tags && git checkout --detach <tag> && ./update.sh --no-pull"
    return 0
  fi

  echo "==> Pulling latest changes on branch '$branch'..."
  git -C "$dir" pull --ff-only || {
    echo "Note: git pull --ff-only skipped (diverged or offline). Continuing with local files..."
  }
}

# Determine repo directory
REPO_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  CAND="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  [[ -d "$CAND/config/theme-hub" ]] && REPO_DIR="$CAND"
fi

if [[ -z "$REPO_DIR" ]]; then
  REPO_DIR="$HOME/niri-ascii-dotfiles"
  if [[ -d "$REPO_DIR/.git" ]]; then
    if [[ "$NO_PULL" -eq 0 ]] && command -v git >/dev/null 2>&1; then
      sync_repo_tree "$REPO_DIR"
    fi
  else
    command -v git >/dev/null 2>&1 || { echo "Error: git is required." >&2; exit 1; }
    echo "==> Cloning repository to $REPO_DIR..."
    git clone --depth=1 "$REPO_URL" "$REPO_DIR"
  fi
elif [[ "$NO_PULL" -eq 0 && -d "$REPO_DIR/.git" ]] && command -v git >/dev/null 2>&1; then
  sync_repo_tree "$REPO_DIR"
fi

if [[ ! -d "$REPO_DIR/config/theme-hub" ]]; then
  echo "Error: invalid repository layout in $REPO_DIR" >&2
  exit 1
fi

BAK_DIR="$HOME/.cache/niri-ascii-update-bak/$(date '+%Y%m%d-%H%M%S')"
mkdir -p "$BAK_DIR"

echo "============================================================"
echo "  Niri ASCII Desktop — Safe Update (personal settings kept)"
echo "============================================================"

# Personal state files that must NEVER be overwritten on update
PRESERVE_THEME_HUB=(
  state.json system-state.json firewall-state.json wallpaper.json
  gamepad-calib.json gpu-state.json gpu-hw.json vpn-state.json
  welcome.json capture-state.json
)

mkdir -p \
  "$HOME/.config/theme-hub/themes" \
  "$HOME/.config/theme-hub/layouts" \
  "$HOME/.config/eww/scripts" \
  "$HOME/.config/eww/icons" \
  "$HOME/.config/niri" \
  "$HOME/.config/rofi/scripts" \
  "$HOME/.config/rofi/launchers/type-7" \
  "$HOME/.config/ascii-lock" \
  "$HOME/.config/hypr" \
  "$HOME/.local/bin" \
  "$HOME/.local/lib" \
  "$HOME/.local/share/applications"

echo "==> [1/4] Updating Theme Hub, Eww, Niri, Rofi & helper scripts..."

# 1. Theme Hub (code + built-in themes/layouts; keep all personal *.json state)
for f in "$REPO_DIR/config/theme-hub/"*; do
  [[ -f "$f" ]] || continue
  bn="$(basename "$f")"
  skip=0
  for keep in "${PRESERVE_THEME_HUB[@]}"; do
    [[ "$bn" == "$keep" ]] && { skip=1; break; }
  done
  (( skip == 1 )) && [[ -f "$HOME/.config/theme-hub/$bn" ]] && continue
  cp -a "$f" "$HOME/.config/theme-hub/$bn"
done
for sub in themes layouts; do
  if [[ -d "$REPO_DIR/config/theme-hub/$sub" ]]; then
    for f in "$REPO_DIR/config/theme-hub/$sub/"*.json; do
      [[ -f "$f" ]] || continue
      bn="$(basename "$f")"
      # Do not overwrite user's auto-generated wallpaper palette
      [[ "$sub" == "themes" && "$bn" == "99-wallpaper.json" && -f "$HOME/.config/theme-hub/themes/$bn" ]] && continue
      cp -a "$f" "$HOME/.config/theme-hub/$sub/$bn"
    done
  fi
done

# 2. Eww (panel + scripts + icons, rewriting __USER_HOME__ -> $HOME; backup previous files first)
mkdir -p "$BAK_DIR/eww/scripts"
for f in eww.yuck eww.scss start.sh; do
  [[ -f "$HOME/.config/eww/$f" ]] && cp -a "$HOME/.config/eww/$f" "$BAK_DIR/eww/$f"
  if [[ -f "$REPO_DIR/config/eww/$f" ]]; then
    sed "s|__USER_HOME__|$HOME|g" "$REPO_DIR/config/eww/$f" > "$HOME/.config/eww/$f"
  fi
done
if [[ -d "$REPO_DIR/config/eww/scripts" ]]; then
  for f in "$REPO_DIR/config/eww/scripts/"*; do
    [[ -f "$f" ]] || continue
    bn="$(basename "$f")"
    [[ -f "$HOME/.config/eww/scripts/$bn" ]] && cp -a "$HOME/.config/eww/scripts/$bn" "$BAK_DIR/eww/scripts/$bn"
    sed "s|__USER_HOME__|$HOME|g" "$f" > "$HOME/.config/eww/scripts/$bn"
  done
fi
if [[ -d "$REPO_DIR/config/eww/icons" ]]; then
  cp -a "$REPO_DIR/config/eww/icons/." "$HOME/.config/eww/icons/"
fi

# 3. Niri (keep settings.kdl with user's monitors/Hz/scale; backup config.kdl before updating)
if [[ -f "$HOME/.config/niri/config.kdl" ]]; then
  cp -a "$HOME/.config/niri/config.kdl" "$BAK_DIR/config.kdl"
fi
for f in "$REPO_DIR/config/niri/"*; do
  [[ -f "$f" ]] || continue
  bn="$(basename "$f")"
  # Keep user's monitor/theme/cursor overrides
  [[ "$bn" == "settings.kdl" || "$bn" == "theme.kdl" || "$bn" == "cursor-size.kdl" ]] && [[ -f "$HOME/.config/niri/$bn" ]] && continue
  sed "s|__USER_HOME__|$HOME|g" "$f" > "$HOME/.config/niri/$bn"
done

# 4. Rofi scripts (keep rofi/top-apps.json; backup previous scripts & launcher.sh)
if [[ -d "$REPO_DIR/config/rofi/scripts" ]]; then
  if [[ -d "$HOME/.config/rofi/scripts" ]]; then
    mkdir -p "$BAK_DIR/rofi/scripts"
    cp -a "$HOME/.config/rofi/scripts/." "$BAK_DIR/rofi/scripts/" 2>/dev/null || true
  fi
  cp -a "$REPO_DIR/config/rofi/scripts/." "$HOME/.config/rofi/scripts/"
fi
if [[ -f "$REPO_DIR/config/rofi/launchers/type-7/launcher.sh" ]]; then
  if [[ -f "$HOME/.config/rofi/launchers/type-7/launcher.sh" ]]; then
    mkdir -p "$BAK_DIR/rofi"
    cp -a "$HOME/.config/rofi/launchers/type-7/launcher.sh" "$BAK_DIR/rofi/launcher.sh"
  fi
  cp -a "$REPO_DIR/config/rofi/launchers/type-7/launcher.sh" "$HOME/.config/rofi/launchers/type-7/launcher.sh"
fi

# 5. SwayNC (always keep focus-source.py up to date; install config.json/style.css if missing), Hypridle & Kitty
mkdir -p "$HOME/.config/swaync"
if [[ -f "$REPO_DIR/config/swaync/config.json" && ! -f "$HOME/.config/swaync/config.json" ]]; then
  cp -a "$REPO_DIR/config/swaync/config.json" "$HOME/.config/swaync/config.json"
fi
if [[ -f "$REPO_DIR/config/swaync/style.css" && ! -f "$HOME/.config/swaync/style.css" ]]; then
  cp -a "$REPO_DIR/config/swaync/style.css" "$HOME/.config/swaync/style.css"
fi
if [[ -f "$REPO_DIR/config/swaync/focus-source.py" ]]; then
  install -m 755 "$REPO_DIR/config/swaync/focus-source.py" "$HOME/.config/swaync/focus-source.py"
fi
if [[ -f "$REPO_DIR/config/hypr/hypridle.conf" && ! -f "$HOME/.config/hypr/hypridle.conf" ]]; then
  mkdir -p "$HOME/.config/hypr"
  cp -a "$REPO_DIR/config/hypr/hypridle.conf" "$HOME/.config/hypr/hypridle.conf"
fi
if [[ -d "$REPO_DIR/config/kitty" ]]; then
  mkdir -p "$HOME/.config/kitty"
  for kf in "$REPO_DIR/config/kitty/"*; do
    [[ -f "$kf" ]] || continue
    kbn="$(basename "$kf")"
    [[ -f "$HOME/.config/kitty/$kbn" ]] || cp -a "$kf" "$HOME/.config/kitty/$kbn"
  done
fi

# 6. ASCII-Lock sources (keep user's ascii-lock/config.json; rebuild C binary based on persistent build hash)
for f in "$REPO_DIR/config/ascii-lock/"*; do
  [[ -f "$f" ]] || continue
  bn="$(basename "$f")"
  [[ "$bn" == "config.json" && -f "$HOME/.config/ascii-lock/config.json" ]] && continue
  cp -a "$f" "$HOME/.config/ascii-lock/$bn"
done

# 7. Local bin, desktop entries & Telegram Wayland WebKit shim
for b in gpu-run xbox360-run vpn-run niri-debug-report; do
  [[ -f "$REPO_DIR/$b" ]] && install -m 755 "$REPO_DIR/$b" "$HOME/.local/bin/$b"
done
for d in theme-hub.desktop niri-welcome.desktop; do
  if [[ -f "$REPO_DIR/$d" ]]; then
    sed "s|__USER_HOME__|$HOME|g" "$REPO_DIR/$d" > "$HOME/.local/share/applications/$d"
  fi
done
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true

if [[ -f "$REPO_DIR/telegram-prefer-webkit41.c" && ! -f "$HOME/.local/lib/telegram-prefer-webkit41.so" ]] && command -v gcc >/dev/null 2>&1; then
  gcc -shared -fPIC -O2 "$REPO_DIR/telegram-prefer-webkit41.c" -o "$HOME/.local/lib/telegram-prefer-webkit41.so" -ldl 2>/dev/null || true
fi

# Ensure executable permissions
chmod +x "$HOME/.config/eww/start.sh" "$HOME/.config/eww/scripts/"* \
         "$HOME/.config/theme-hub/"*.sh \
         "$HOME/.config/theme-hub/apply.py" "$HOME/.config/theme-hub/app.py" \
         "$HOME/.config/theme-hub/welcome.py" "$HOME/.config/theme-hub/gpu_detect.py" \
         "$HOME/.config/theme-hub/display-failsafe.py" "$HOME/.config/theme-hub/ps-button-steam.py" \
         "$HOME/.config/theme-hub/xray-sub-update.py" "$HOME/.config/theme-hub/ds4-xbox360.py" \
         "$HOME/.config/theme-hub/gpu-switch-daemon.py" \
         "$HOME/.config/theme-hub/niri-ascii-helper.py" \
         "$HOME/.config/ascii-lock/"*.sh "$HOME/.config/ascii-lock/converter.py" \
         "$HOME/.config/niri/"*.sh "$HOME/.config/niri/"*.py \
         "$HOME/.config/rofi/scripts/"*.py \
         "$HOME/.config/rofi/launchers/type-7/launcher.sh" 2>/dev/null || true

ascii_lock_sources_hash() {
  local dir="$1"
  local files=()
  local f
  for f in "$dir"/*.c "$dir"/*.h "$dir"/*.xml "$dir/build.sh" "$dir/gen_atlas_header.py"; do
    [[ -f "$f" ]] && files+=("$f")
  done
  if [[ "${#files[@]}" -eq 0 ]]; then
    echo ""
    return 0
  fi
  LC_ALL=C printf '%s\n' "${files[@]}" | LC_ALL=C sort -u | while IFS= read -r p; do
    sha256sum "$p"
  done | sha256sum | awk '{print $1}'
}

echo "==> [2/4] Rebuilding native ASCII-Lock if needed..."
ASCII_DIR="$HOME/.config/ascii-lock"
ASCII_STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/niri-ascii"
ASCII_MARKER="$ASCII_STATE_DIR/ascii-lock-build.sha256"
CUR_ASCII_HASH="$(ascii_lock_sources_hash "$ASCII_DIR")"
BUILT_ASCII_HASH="$(cat "$ASCII_MARKER" 2>/dev/null || true)"
if [[ -x "$ASCII_DIR/build.sh" ]] && command -v gcc >/dev/null 2>&1; then
  if [[ "$CUR_ASCII_HASH" != "$BUILT_ASCII_HASH" || ! -s "$ASCII_DIR/ascii-lock" || ! -x "$ASCII_DIR/ascii-lock" || ! -s "$ASCII_DIR/ascii_core.so" || ! -x "$ASCII_DIR/ascii_core.so" ]]; then
    if "$ASCII_DIR/build.sh"; then
      if [[ -s "$ASCII_DIR/ascii-lock" && -x "$ASCII_DIR/ascii-lock" && -s "$ASCII_DIR/ascii_core.so" && -x "$ASCII_DIR/ascii_core.so" ]]; then
        mkdir -p "$ASCII_STATE_DIR"
        _tmp_marker="$(mktemp "$ASCII_STATE_DIR/.ascii-lock-build.XXXXXX")"
        printf '%s\n' "$CUR_ASCII_HASH" > "$_tmp_marker"
        mv -f "$_tmp_marker" "$ASCII_MARKER"
      else
        echo "Warning: ascii-lock binaries missing or not executable after build; marker not updated." >&2
      fi
    else
      echo "Warning: ascii-lock rebuild failed; keeping existing binaries and will retry on next update." >&2
    fi
  fi
fi

echo "==> [3/4] Re-applying your theme & validating Niri config..."
if [[ -f "$HOME/.config/niri/theme.kdl" && ! -f "$BAK_DIR/theme.kdl" ]]; then
  cp -a "$HOME/.config/niri/theme.kdl" "$BAK_DIR/theme.kdl"
fi
python3 "$HOME/.config/theme-hub/apply.py" || true

if command -v niri >/dev/null 2>&1; then
  val_out="$(niri validate 2>&1 || true)"
  if ! niri validate >/dev/null 2>&1; then
    if grep -qiE 'blur|background-effect' <<< "$val_out"; then
      mkdir -p "$BAK_DIR/niri-pre-compat"
      [[ -f "$HOME/.config/niri/config.kdl" ]] && cp -a "$HOME/.config/niri/config.kdl" "$BAK_DIR/niri-pre-compat/config.kdl"
      [[ -f "$HOME/.config/niri/theme.kdl" ]] && cp -a "$HOME/.config/niri/theme.kdl" "$BAK_DIR/niri-pre-compat/theme.kdl"
      python3 - <<'PY'
import re
from pathlib import Path
for name in ("config.kdl", "theme.kdl"):
    p = Path.home() / ".config" / "niri" / name
    if p.is_file():
        txt = re.sub(r"(?m)^[ \t]*(?:blur|background-effect)\s*\{[^}]*\}\s*\n?", "", p.read_text(encoding="utf-8"))
        p.write_text(txt, encoding="utf-8")
PY
    fi
    if ! niri validate >/dev/null 2>&1; then
      echo "WARNING: updated Niri config failed validation — restoring previous config.kdl & theme.kdl!"
      [[ -f "$BAK_DIR/config.kdl" ]] && cp -a "$BAK_DIR/config.kdl" "$HOME/.config/niri/config.kdl"
      [[ -f "$BAK_DIR/theme.kdl" ]] && cp -a "$BAK_DIR/theme.kdl" "$HOME/.config/niri/theme.kdl"
    fi
  fi
fi

  if [[ -f "$REPO_DIR/config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf" ]]; then
    mkdir -p "$HOME/.config/wireplumber/wireplumber.conf.d"
    install -m 644 "$REPO_DIR/config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf" \
      "$HOME/.config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf"
  fi

  echo "==> [4/4] Reloading active Wayland session..."
if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
  if [[ -z "${NIRI_SOCKET:-}" || ! -S "${NIRI_SOCKET:-}" ]]; then
    _ns=""
    _ns_mtime=0
    for _cand in "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"/niri.*.sock; do
      [[ -S "$_cand" ]] || continue
      _m="$(stat -c '%Y' "$_cand" 2>/dev/null || echo 0)"
      if (( _m >= _ns_mtime )); then
        _ns_mtime="$_m"
        _ns="$_cand"
      fi
    done
    [[ -n "$_ns" ]] && export NIRI_SOCKET="$_ns"
  fi
  if command -v niri >/dev/null 2>&1 && [[ -n "${NIRI_SOCKET:-}" ]]; then
    niri msg action load-config-file >/dev/null 2>&1 || true
  fi
  if command -v eww >/dev/null 2>&1; then
    "$HOME/.config/eww/start.sh" >/dev/null 2>&1 || true
    eww reload >/dev/null 2>&1 || true
  fi
  if command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet wireplumber.service 2>/dev/null; then
    systemctl --user restart wireplumber.service >/dev/null 2>&1 || true
  fi
  if [[ -x "$HOME/.config/niri/start-extras.sh" ]]; then
    "$HOME/.config/niri/start-extras.sh" >/dev/null 2>&1 || true
  fi
  # Restart Theme Hub daemon cleanly so updated UI appears immediately
  systemctl --user stop theme-hub-daemon.service 2>/dev/null || true
  for p in $(pgrep -x python3 2>/dev/null || true); do
    _cmd="$(tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null || true)"
    if [[ "$_cmd" == *"theme-hub/app.py"* ]]; then
      kill "$p" 2>/dev/null || true
    fi
  done
  sleep 0.3
  if command -v systemd-run >/dev/null 2>&1; then
    systemd-run --user --unit=theme-hub-daemon --collect /usr/bin/python3 "$HOME/.config/theme-hub/app.py" --daemon >/dev/null 2>&1 || true
  else
    setsid -f python3 "$HOME/.config/theme-hub/app.py" --daemon >/dev/null 2>&1 </dev/null
  fi
fi

# Install/update fixed privileged helper (/usr/local/libexec/niri-ascii/niri-ascii-helper, root:root 0755)
PRIV_HELPER_SRC="$REPO_DIR/config/theme-hub/niri-ascii-helper.py"
PRIV_HELPER_DST="/usr/local/libexec/niri-ascii/niri-ascii-helper"
if [[ "${NIRI_INSTALL_SKIP_PRIV_HELPER:-0}" != "1" && -f "$PRIV_HELPER_SRC" ]]; then
  if [[ $EUID -eq 0 ]]; then
    install -D -m 0755 -o root -g root "$PRIV_HELPER_SRC" "$PRIV_HELPER_DST"
  elif [[ -t 0 && -t 1 ]] && command -v sudo >/dev/null 2>&1; then
    if [[ ! -f "$PRIV_HELPER_DST" ]] || ! cmp -s "$PRIV_HELPER_SRC" "$PRIV_HELPER_DST"; then
      echo "==> Updating privileged helper at $PRIV_HELPER_DST (requires sudo)..."
      sudo install -D -m 0755 -o root -g root "$PRIV_HELPER_SRC" "$PRIV_HELPER_DST" \
        || echo "Warning: failed to update $PRIV_HELPER_DST. Run manually: sudo install -D -m 0755 -o root -g root ~/.config/theme-hub/niri-ascii-helper.py $PRIV_HELPER_DST"
    fi
  else
    echo "Note: update privileged helper manually for Theme Hub root actions:"
    echo "      sudo install -D -m 0755 -o root -g root ~/.config/theme-hub/niri-ascii-helper.py $PRIV_HELPER_DST"
  fi
fi

echo ""
echo "============================================================"
echo "  Update complete!"
echo "  Preserved: Theme Hub state, niri/settings.kdl, VPN/Xray,"
echo "             rofi/top-apps.json, ascii-lock/config.json."
echo "  Backup of previous config.kdl & Eww files:"
echo "    $BAK_DIR"
echo "============================================================"
