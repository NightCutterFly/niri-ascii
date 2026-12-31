#!/usr/bin/env bash
# ==============================================================================
# Niri + Eww + Native C ASCII Lock/Greetd + Control Center — Arch Installer
# ==============================================================================
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="$HOME/.config-backup-$(date '+%Y%m%d-%H%M%S')-$$"
KEEP_TMP=""
BACKUP_CREATED=0
ROLLED_BACK=0
MODIFIED_CONFIG_DIRS=()
MODIFIED_USER_FILES=()
MODIFIED_USER_FILES_EXISTED=()

track_user_file() {
  local rel="$1"
  local existing
  for existing in "${MODIFIED_USER_FILES[@]}"; do
    [[ "$existing" == "$rel" ]] && return 0
  done
  local abs="$HOME/$rel"
  if [[ -e "$abs" || -L "$abs" ]]; then
    mkdir -p "$BACKUP_DIR/files/$(dirname "$rel")"
    cp -a "$abs" "$BACKUP_DIR/files/$rel"
    MODIFIED_USER_FILES+=("$rel")
    MODIFIED_USER_FILES_EXISTED+=(1)
  else
    MODIFIED_USER_FILES+=("$rel")
    MODIFIED_USER_FILES_EXISTED+=(0)
  fi
}

rollback_installed_configs() {
  local reason="${1:-unknown error}"
  (( ROLLED_BACK == 1 )) && return 0
  ROLLED_BACK=1
  echo "" >&2
  echo "ERROR: $reason" >&2
  if (( BACKUP_CREATED == 0 )) || { [[ "${#MODIFIED_CONFIG_DIRS[@]}" -eq 0 ]] && [[ "${#MODIFIED_USER_FILES[@]}" -eq 0 ]]; }; then
    echo "No user configs or files were modified." >&2
    return 0
  fi
  echo "Rolling back modified ~/.config directories and tracked user files..." >&2
  local d restored=() removed=()
  for d in "${MODIFIED_CONFIG_DIRS[@]}"; do
    if [[ -e "$BACKUP_DIR/$d" || -L "$BACKUP_DIR/$d" ]]; then
      rm -rf "$HOME/.config/$d"
      cp -a "$BACKUP_DIR/$d" "$HOME/.config/$d"
      restored+=("$HOME/.config/$d")
    else
      rm -rf "$HOME/.config/$d"
      removed+=("$HOME/.config/$d")
    fi
  done
  local i rel abs existed touched_desktop=0
  for i in "${!MODIFIED_USER_FILES[@]}"; do
    rel="${MODIFIED_USER_FILES[$i]}"
    existed="${MODIFIED_USER_FILES_EXISTED[$i]}"
    abs="$HOME/$rel"
    [[ "$rel" == .local/share/applications/* ]] && touched_desktop=1
    if [[ "$existed" == "1" ]]; then
      if [[ -e "$BACKUP_DIR/files/$rel" || -L "$BACKUP_DIR/files/$rel" ]]; then
        mkdir -p "$(dirname "$abs")"
        rm -f "$abs"
        cp -a "$BACKUP_DIR/files/$rel" "$abs"
        restored+=("$abs")
      fi
    else
      rm -f "$abs"
      removed+=("$abs")
    fi
  done
  if (( touched_desktop == 1 )) && command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
  fi
  if [[ "${#restored[@]}" -gt 0 ]]; then
    echo "Restored from $BACKUP_DIR: ${restored[*]}" >&2
  fi
  if [[ "${#removed[@]}" -gt 0 ]]; then
    echo "Removed newly created installer files/directories (no prior version existed): ${removed[*]}" >&2
  fi
  echo "Note: rollback covers managed ~/.config dirs and installer-managed files in ~/.local/{bin,lib,share/applications} and ~/.config/wireplumber/; it does NOT remove system packages, revert 'input' group membership, or delete user media/cache folders." >&2
}

# shellcheck disable=SC2329  # invoked indirectly via trap
cleanup_install() {
  local rc=$?
  if [[ -n "${KEEP_TMP:-}" && -d "$KEEP_TMP" ]]; then
    rm -rf "$KEEP_TMP"
  fi
  if [[ "$rc" -ne 0 && "$BACKUP_CREATED" -eq 1 && "$ROLLED_BACK" -eq 0 ]]; then
    rollback_installed_configs "Installation interrupted or failed (exit code $rc)"
  fi
}
trap cleanup_install EXIT

PACMAN_REQUIRED=(
  niri xwayland-satellite
  rofi swaync kitty
  awww jq bc socat libnotify
  python python-gobject python-cairo python-pillow python-numpy gtk4 libadwaita
  gcc pkgconf wayland wayland-protocols libxkbcommon pam
)

PACMAN_OPTIONAL=(
  base-devel git gtk3 gtk-layer-shell libdbusmenu-gtk3 mpvpaper eww
  greetd btop gtk4-layer-shell wl-mirror
  wlsunset hypridle hyprlock
  brightnessctl playerctl pamixer wireplumber pipewire-pulse pavucontrol
  wl-clipboard cliphist satty wf-recorder slurp grim
  ffmpeg shader-slang pango ttf-jetbrains-mono-nerd noto-fonts noto-fonts-cjk noto-fonts-emoji
  polkit-gnome networkmanager bluez-utils
  pciutils power-profiles-daemon upower papirus-icon-theme
  xdg-desktop-portal-gtk xdg-desktop-portal-gnome
)

PACMAN_PACKAGES=("${PACMAN_REQUIRED[@]}" "${PACMAN_OPTIONAL[@]}")

AUR_OPTIONAL=(mpvpaper)

echo "==> [1/6] Checking official Arch Linux packages (pacman)..."
if command -v pacman >/dev/null 2>&1; then
  read -rp "Install official packages via pacman? [Y/n] " ans
  if [[ "${ans:-Y}" =~ ^[Yy]$ ]]; then
    avail=()
    skipped=()
    for p in "${PACMAN_PACKAGES[@]}"; do
      if pacman -Si "$p" >/dev/null 2>&1; then
        avail+=("$p")
      else
        skipped+=("$p")
      fi
    done
    if [[ "${#skipped[@]}" -gt 0 ]]; then
      echo "Note: skipped unavailable repo packages: ${skipped[*]}"
    fi
    if [[ "${#avail[@]}" -gt 0 ]]; then
      sudo pacman -S --needed "${avail[@]}" || echo "Warning: some pacman packages failed to install; continuing..."
    fi
  fi
else
  echo "Warning: pacman not found. Install dependencies manually for your distro."
fi

echo "==> [2/6] Checking AUR packages (eww & mpvpaper) & input group (for shake-to-find cursor)..."
AUR_HELPER=""
for h in paru yay pikaur; do
  if command -v "$h" >/dev/null 2>&1; then
    AUR_HELPER="$h"
    break
  fi
done

install_aur_pkg() {
  local pkg="$1"
  case "$AUR_HELPER" in
    yay)    yay -S --needed --noconfirm --answerdiff None --answerclean None "$pkg" ;;
    paru)   paru -S --needed --noconfirm --skipreview "$pkg" ;;
    pikaur) pikaur -S --needed --noconfirm "$pkg" ;;
    *)      return 1 ;;
  esac
}

install_aur_from_git() {
  local pkg="$1"
  local tmp_aur=""
  command -v git >/dev/null 2>&1 && command -v makepkg >/dev/null 2>&1 || return 1
  tmp_aur="$(mktemp -d)" || return 1
  if git clone --depth=1 "https://aur.archlinux.org/${pkg}.git" "$tmp_aur/$pkg"; then
    (cd "$tmp_aur/$pkg" && makepkg -si --needed --noconfirm)
    local rc=$?
    rm -rf "$tmp_aur"
    return "$rc"
  fi
  rm -rf "$tmp_aur"
  return 1
}

if command -v pacman >/dev/null 2>&1 && { ! command -v eww >/dev/null 2>&1 || ! command -v mpvpaper >/dev/null 2>&1; }; then
  # Auto-bootstrap an AUR helper if none is installed yet
  if [[ -z "$AUR_HELPER" ]]; then
    if pacman -Si paru >/dev/null 2>&1; then
      read -rp "Install AUR helper 'paru' via pacman (needed for eww)? [Y/n] " h_ans
      if [[ "${h_ans:-Y}" =~ ^[Yy]$ ]]; then
        sudo pacman -S --needed --noconfirm paru && AUR_HELPER="paru" || true
      fi
    elif pacman -Si yay >/dev/null 2>&1; then
      read -rp "Install AUR helper 'yay' via pacman (needed for eww)? [Y/n] " h_ans
      if [[ "${h_ans:-Y}" =~ ^[Yy]$ ]]; then
        sudo pacman -S --needed --noconfirm yay && AUR_HELPER="yay" || true
      fi
    elif [[ $EUID -ne 0 ]]; then
      read -rp "No AUR helper found. Build and install 'yay-bin' from AUR (needed for eww)? [Y/n] " h_ans
      if [[ "${h_ans:-Y}" =~ ^[Yy]$ ]]; then
        sudo pacman -S --needed --noconfirm base-devel git || true
        if install_aur_from_git yay-bin; then
          AUR_HELPER="yay"
        fi
      fi
    fi
  fi

  read -rp "Install missing panel/video packages (eww + optional mpvpaper) via AUR${AUR_HELPER:+ ($AUR_HELPER)}? [Y/n] " aur_ans
  if [[ "${aur_ans:-Y}" =~ ^[Yy]$ ]]; then
    if ! command -v eww >/dev/null 2>&1; then
      # Avoid interactive cargo provider prompt (rust vs rustup) during eww build
      if ! command -v cargo >/dev/null 2>&1 && pacman -Si rust >/dev/null 2>&1; then
        sudo pacman -S --needed --noconfirm rust || true
      fi
      if [[ -n "$AUR_HELPER" ]]; then
        install_aur_pkg eww \
          || install_aur_pkg eww-git \
          || { [[ $EUID -ne 0 ]] && install_aur_from_git eww; } \
          || echo "Warning: failed to install 'eww' (needed for top/bottom bar)."
      elif [[ $EUID -ne 0 ]]; then
        install_aur_from_git eww \
          || echo "Warning: failed to install 'eww' from AUR (needed for top/bottom bar)."
      else
        echo "Warning: cannot build AUR package 'eww' as root. Run ./install.sh as a normal user with sudo."
      fi
    fi
    if ! command -v mpvpaper >/dev/null 2>&1; then
      if pacman -Si mpvpaper >/dev/null 2>&1; then
        sudo pacman -S --needed --noconfirm mpvpaper \
          || echo "Note: optional 'mpvpaper' skipped (static/GIF/WebP wallpapers still work via awww)."
      elif [[ -n "$AUR_HELPER" ]]; then
        install_aur_pkg mpvpaper \
          || echo "Note: optional 'mpvpaper' skipped (static/GIF/WebP wallpapers still work via awww)."
      elif [[ $EUID -ne 0 ]]; then
        install_aur_from_git mpvpaper \
          || echo "Note: optional 'mpvpaper' skipped (static/GIF/WebP wallpapers still work via awww)."
      fi
    fi
  fi
elif [[ -z "$AUR_HELPER" ]] && ! command -v eww >/dev/null 2>&1; then
  echo "Warning: no AUR helper (yay/paru) found, and 'eww' is not installed."
  echo "         Install eww from AUR for the panel:       yay -S eww"
  echo "         (Optional live video wallpapers:            yay -S mpvpaper)"
fi

echo "==> Preflight: verifying required dependencies before modifying ~/.config..."
MISSING_CMDS=()
MISSING_PKGS=()
MISSING_AUR=()

for cmd in niri xwayland-satellite eww rofi swaync kitty awww jq bc socat notify-send python3 gcc pkg-config; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    MISSING_CMDS+=("$cmd")
    case "$cmd" in
      eww) MISSING_AUR+=("eww") ;;
      python3) MISSING_PKGS+=("python") ;;
      notify-send) MISSING_PKGS+=("libnotify") ;;
      pkg-config) MISSING_PKGS+=("pkgconf") ;;
      *) MISSING_PKGS+=("$cmd") ;;
    esac
  fi
done

if command -v python3 >/dev/null 2>&1; then
  if ! python3 -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1'); from gi.repository import Gtk, Adw" >/dev/null 2>&1; then
    MISSING_CMDS+=("python3-gi(Gtk4/Adw1)")
    MISSING_PKGS+=("python-gobject" "gtk4" "libadwaita")
  fi
  if ! python3 -c "import cairo" >/dev/null 2>&1; then
    MISSING_CMDS+=("python3-cairo")
    MISSING_PKGS+=("python-cairo")
  fi
  if ! python3 -c "import PIL" >/dev/null 2>&1; then
    MISSING_CMDS+=("python3-pillow")
    MISSING_PKGS+=("python-pillow")
  fi
  if ! python3 -c "import numpy" >/dev/null 2>&1; then
    MISSING_CMDS+=("python3-numpy")
    MISSING_PKGS+=("python-numpy")
  fi
fi

if command -v pkg-config >/dev/null 2>&1; then
  for pc in wayland-client wayland-protocols xkbcommon; do
    if ! pkg-config --exists "$pc" >/dev/null 2>&1; then
      MISSING_CMDS+=("pkg:$pc")
      case "$pc" in
        wayland-client) MISSING_PKGS+=("wayland") ;;
        wayland-protocols) MISSING_PKGS+=("wayland-protocols") ;;
        xkbcommon) MISSING_PKGS+=("libxkbcommon") ;;
      esac
    fi
  done
fi

if [[ ! -f "${NIRI_ASCII_PAM_HEADER:-/usr/include/security/pam_appl.h}" ]]; then
  MISSING_CMDS+=("pam(pam_appl.h)")
  MISSING_PKGS+=("pam")
fi

if [[ "${#MISSING_CMDS[@]}" -gt 0 ]]; then
  echo "" >&2
  echo "ERROR: Required Niri ASCII dependencies are missing: ${MISSING_CMDS[*]}" >&2
  echo "Installation aborted BEFORE backing up or modifying ~/.config." >&2
  echo "" >&2
  echo "Install the missing components and re-run ./install.sh:" >&2
  if [[ "${#MISSING_PKGS[@]}" -gt 0 ]]; then
    echo "  Official (pacman): sudo pacman -S --needed ${MISSING_PKGS[*]}" >&2
  fi
  if [[ "${#MISSING_AUR[@]}" -gt 0 ]]; then
    if [[ -n "$AUR_HELPER" ]]; then
      echo "  AUR ($AUR_HELPER): $AUR_HELPER -S --needed ${MISSING_AUR[*]}" >&2
    else
      echo "  AUR (install yay or paru first): yay -S --needed ${MISSING_AUR[*]}" >&2
    fi
  fi
  echo "  Optional video wallpapers (not required): yay -S --needed ${AUR_OPTIONAL[*]}" >&2
  exit 1
fi

INPUT_GROUP_ADDED=0
_groups=" $(id -nG "$USER" 2>/dev/null || true) "
if [[ "$_groups" != *" input "* ]]; then
  read -rp "Add $USER to 'input' group (for shake-to-find cursor & gamepad monitor)? [y/N] " inp_ans
  if [[ "${inp_ans:-N}" =~ ^[Yy]$ ]]; then
    if sudo usermod -aG input "$USER" 2>/dev/null; then
      INPUT_GROUP_ADDED=1
    fi
  fi
fi

echo "==> [3/6] Creating user directories, backing up configs to $BACKUP_DIR & installing dotfiles..."
mkdir -p \
  "$BACKUP_DIR" \
  "$HOME/.config" \
  "$HOME/.local/share/applications" \
  "$HOME/.cache/ascii-lock" \
  "$HOME/.cache/eww" \
  "$HOME/.cache/theme-hub/wp-thumbs" \
  "$HOME/Wallpapers" \
  "$HOME/Pictures/Screenshots" \
  "$HOME/Videos/ASCII" \
  "$HOME/Videos/Screencasts"
BACKUP_CREATED=1

# Если у пользователя русские XDG-папки (~/Изображения, ~/Видео), создадим подпапки и там
[[ -d "$HOME/Изображения" ]] && mkdir -p "$HOME/Изображения/Screenshots"
[[ -d "$HOME/Видео" ]] && mkdir -p "$HOME/Видео/ASCII" "$HOME/Видео/Screencasts"
for d in niri eww rofi swaync kitty theme-hub ascii-lock hypr; do
  if [[ -e "$HOME/.config/$d" || -L "$HOME/.config/$d" ]]; then
    cp -a "$HOME/.config/$d" "$BACKUP_DIR/"
  fi
done

for d in niri eww rofi swaync kitty theme-hub ascii-lock hypr; do
  if [[ -d "$REPO_DIR/config/$d" ]]; then
    # Личные настройки (тема, обои, GPU, VPN, брандмауэр...) переживают обновление
    KEEP_TMP=""
    if [[ "$d" == "theme-hub" && -d "$HOME/.config/theme-hub" ]]; then
      KEEP_TMP="$(mktemp -d)"
      for f in state.json system-state.json firewall-state.json wallpaper.json gamepad-calib.json gpu-state.json gpu-hw.json vpn-state.json welcome.json capture-state.json; do
        [[ -f "$HOME/.config/theme-hub/$f" ]] && cp -a "$HOME/.config/theme-hub/$f" "$KEEP_TMP/" || true
      done
      if [[ -f "$HOME/.config/theme-hub/themes/99-wallpaper.json" ]]; then
        mkdir -p "$KEEP_TMP/themes"
        cp -a "$HOME/.config/theme-hub/themes/99-wallpaper.json" "$KEEP_TMP/themes/" || true
      fi
    elif [[ "$d" == "rofi" && -d "$HOME/.config/rofi" ]]; then
      KEEP_TMP="$(mktemp -d)"
      for f in top-apps.json hud-launcher.json launcher-mode.json; do
        [[ -f "$HOME/.config/rofi/$f" ]] && cp -a "$HOME/.config/rofi/$f" "$KEEP_TMP/" || true
      done
      if [[ -d "$HOME/.config/rofi/custom" ]]; then
        cp -a "$HOME/.config/rofi/custom" "$KEEP_TMP/custom" || true
      fi
    fi
    MODIFIED_CONFIG_DIRS+=("$d")
    rm -rf "$HOME/.config/$d"
    cp -a "$REPO_DIR/config/$d" "$HOME/.config/$d"
    if [[ -n "$KEEP_TMP" ]]; then
      cp -a "$KEEP_TMP"/. "$HOME/.config/$d/" 2>/dev/null || true
      rm -rf "$KEEP_TMP"
      KEEP_TMP=""
    fi
  fi
done

# Replace template __USER_HOME__ placeholder with actual $HOME
find "$HOME/.config/niri" "$HOME/.config/eww" "$HOME/.config/rofi" \
     "$HOME/.config/swaync" "$HOME/.config/kitty" "$HOME/.config/theme-hub" \
     "$HOME/.config/ascii-lock" "$HOME/.config/hypr" \
     -type f \( -name "*.kdl" -o -name "*.yuck" -o -name "*.scss" -o -name "*.rasi" -o -name "*.css" -o -name "*.py" -o -name "*.sh" -o -name "*.json" -o -name "*.conf" \) \
     -exec sed -i "s|__USER_HOME__|$HOME|g" {} +

chmod +x "$HOME/.config/eww/start.sh" "$HOME/.config/eww/scripts/"* \
         "$HOME/.config/theme-hub/apply.py" "$HOME/.config/theme-hub/app.py" \
         "$HOME/.config/theme-hub/welcome.py" "$HOME/.config/theme-hub/gpu_detect.py" \
         "$HOME/.config/theme-hub/display-failsafe.py" "$HOME/.config/theme-hub/ps-button-steam.py" \
         "$HOME/.config/theme-hub/gpu-policy-helper.sh" \
         "$HOME/.config/theme-hub/gpu-power-state.sh" \
         "$HOME/.config/theme-hub/launch.sh" "$HOME/.config/theme-hub/wallpaper-ctl.sh" \
         "$HOME/.config/theme-hub/install-gpu-policy.sh" \
         "$HOME/.config/theme-hub/install-vpn-helper.sh" \
         "$HOME/.config/theme-hub/xray-sub-update.py" \
         "$HOME/.config/theme-hub/fix-dualshock.sh" \
         "$HOME/.config/theme-hub/ds4-xbox360.py" \
         "$HOME/.config/theme-hub/gpu-switch-daemon.py" \
         "$HOME/.config/theme-hub/niri-ascii-helper.py" \
         "$HOME/.config/ascii-lock/build.sh" "$HOME/.config/ascii-lock/lock.sh" \
         "$HOME/.config/ascii-lock/converter.py" "$HOME/.config/ascii-lock/install-login.sh" \
         "$HOME/.config/niri/"*.sh "$HOME/.config/niri/"*.py \
         "$HOME/.config/rofi/scripts/"*.py \
         "$HOME/.config/rofi/launchers/type-7/launcher.sh" 2>/dev/null || true

for bin_name in gpu-run xbox360-run vpn-run niri-debug-report; do
  if [[ -f "$REPO_DIR/$bin_name" ]]; then
    mkdir -p "$HOME/.local/bin"
    track_user_file ".local/bin/$bin_name"
    install -m 755 "$REPO_DIR/$bin_name" "$HOME/.local/bin/$bin_name"
  fi
done

if [[ -f "$REPO_DIR/config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf" ]]; then
  mkdir -p "$HOME/.config/wireplumber/wireplumber.conf.d"
  track_user_file ".config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf"
  install -m 644 "$REPO_DIR/config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf" \
    "$HOME/.config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf"
fi

if [[ -f "$REPO_DIR/theme-hub.desktop" ]]; then
  track_user_file ".local/share/applications/theme-hub.desktop"
  sed "s|__USER_HOME__|$HOME|g" "$REPO_DIR/theme-hub.desktop" > "$HOME/.local/share/applications/theme-hub.desktop"
fi
if [[ -f "$REPO_DIR/niri-welcome.desktop" ]]; then
  track_user_file ".local/share/applications/niri-welcome.desktop"
  sed "s|__USER_HOME__|$HOME|g" "$REPO_DIR/niri-welcome.desktop" > "$HOME/.local/share/applications/niri-welcome.desktop"
fi
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true

if [[ -f "$REPO_DIR/telegram-prefer-webkit41.c" ]] && command -v gcc >/dev/null 2>&1; then
  mkdir -p "$HOME/.local/lib"
  track_user_file ".local/lib/telegram-prefer-webkit41.so"
  gcc -shared -fPIC -O2 "$REPO_DIR/telegram-prefer-webkit41.c" -o "$HOME/.local/lib/telegram-prefer-webkit41.so" -ldl 2>/dev/null || true
fi

echo "==> [4/6] Compiling native C ASCII-Lock engine & procedural animations..."
if [[ -x "$HOME/.config/ascii-lock/build.sh" ]]; then
  if command -v gcc >/dev/null 2>&1; then
    "$HOME/.config/ascii-lock/build.sh" || echo "Warning: ascii-lock build failed (check gcc/wayland-protocols/libxkbcommon)."
    python3 "$HOME/.config/ascii-lock/converter.py" --build-all || true
  else
    echo "Warning: gcc missing; skipping native ascii-lock compilation."
  fi
fi

echo "==> [5/6] Applying default theme & validating Niri configuration..."
if ! python3 "$HOME/.config/theme-hub/apply.py"; then
  rollback_installed_configs "Theme Hub apply.py failed during installation"
  exit 1
fi

if command -v niri >/dev/null 2>&1; then
  val_out="$(niri validate 2>&1 || true)"
  if ! niri validate >/dev/null 2>&1; then
    if grep -qiE 'blur|background-effect' <<< "$val_out"; then
      echo "Note: detected Niri without blur/background-effect support; enabling compatibility mode..."
      python3 - <<'PY'
import re
from pathlib import Path

for name in ("config.kdl", "theme.kdl"):
    p = Path.home() / ".config" / "niri" / name
    if not p.is_file():
        continue
    txt = p.read_text(encoding="utf-8")
    txt = re.sub(r"(?m)^[ \t]*(?:blur|background-effect)\s*\{[^}]*\}\s*\n?", "", txt)
    p.write_text(txt, encoding="utf-8")
PY
    fi
    if ! niri validate >/dev/null 2>&1; then
      echo "ERROR: 'niri validate' failed even after compatibility fallback:" >&2
      niri validate >&2 || true
      rollback_installed_configs "Niri configuration failed validation"
      exit 1
    else
      echo "Niri config validated (compatibility mode)."
    fi
  else
    echo "Niri config validated: OK."
  fi
fi

echo "==> [6/6] Reloading active desktop session..."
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
  fi
  if [[ -x "$HOME/.config/niri/swaync-ctl.sh" ]]; then
    "$HOME/.config/niri/swaync-ctl.sh" restart >/dev/null 2>&1 || true
  fi
  pkill -USR1 kitty 2>/dev/null || true
  pkill -f "[n]iri/cursor-shake.py" 2>/dev/null || true
  sleep 0.2
  setsid -f python3 "$HOME/.config/niri/cursor-shake.py" >/dev/null 2>&1 </dev/null
  if command -v wl-paste >/dev/null 2>&1 && command -v cliphist >/dev/null 2>&1; then
    pgrep -f "wl-paste --type text --watch cliphist store" >/dev/null 2>&1 || setsid -f wl-paste --type text --watch cliphist store </dev/null >/dev/null 2>&1
    pgrep -f "wl-paste --type image --watch cliphist store" >/dev/null 2>&1 || setsid -f wl-paste --type image --watch cliphist store </dev/null >/dev/null 2>&1
  fi
  pkill -f "[t]heme-hub/app.py" 2>/dev/null || true
  setsid -f python3 "$HOME/.config/theme-hub/app.py" --daemon >/dev/null 2>&1 </dev/null
  "$HOME/.config/theme-hub/wallpaper-ctl.sh" restore >/dev/null 2>&1 || true
  setsid -f python3 "$HOME/.config/theme-hub/welcome.py" --autostart >/dev/null 2>&1 </dev/null
  if command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet wireplumber.service 2>/dev/null; then
    systemctl --user restart wireplumber.service >/dev/null 2>&1 || true
  fi
fi

# Install fixed privileged helpers (/usr/local/libexec/niri-ascii/*, root:root 0755)
SYS_HELPERS_SCRIPT="$REPO_DIR/install-system-helpers.sh"
if [[ "${NIRI_INSTALL_SKIP_PRIV_HELPER:-0}" != "1" && -f "$SYS_HELPERS_SCRIPT" ]]; then
  if [[ $EUID -eq 0 ]]; then
    "$SYS_HELPERS_SCRIPT"
  elif ! "$SYS_HELPERS_SCRIPT" --check 2>/dev/null; then
    if [[ -t 0 && -t 1 ]] && command -v sudo >/dev/null 2>&1; then
      echo "==> Installing system privileged helpers (requires sudo)..."
      sudo "$SYS_HELPERS_SCRIPT" \
        || echo "Warning: failed to install system helpers. Run manually: sudo $SYS_HELPERS_SCRIPT"
    else
      echo "Note: install system privileged helpers manually for Theme Hub root actions:"
      echo "      sudo $SYS_HELPERS_SCRIPT"
    fi
  fi
fi

echo "Note: Greetd login integration is experimental and optional (not installed automatically by install.sh; active-session ASCII Lock is enabled)."
echo "      Optional manual setup with rollback: Theme Hub -> Lock & Login or 'sudo ~/.config/ascii-lock/install-login.sh'."

echo ""
echo "================= Installation Summary ================="
check_bin() {
  local name="$1" hint="$2"
  if command -v "$name" >/dev/null 2>&1; then
    printf "  [OK]      %-16s\n" "$name"
  else
    printf "  [MISSING] %-16s -> %s\n" "$name" "$hint"
  fi
}
check_bin niri       "sudo pacman -S niri"
check_bin eww        "yay -S eww  (AUR, required for panel)"
check_bin rofi       "sudo pacman -S rofi"
check_bin swaync     "sudo pacman -S swaync"
check_bin kitty      "sudo pacman -S kitty"
check_bin awww       "sudo pacman -S awww"
check_bin mpvpaper   "yay -S mpvpaper  (optional, for MP4/WebM video wallpapers)"
if [[ -x "$HOME/.config/ascii-lock/ascii-lock" ]]; then
  printf "  [OK]      %-16s\n" "ascii-lock"
else
  printf "  [MISSING] %-16s -> ~/.config/ascii-lock/build.sh\n" "ascii-lock"
fi
if systemctl is-enabled greetd.service >/dev/null 2>&1; then
  printf "  [INFO]    %-16s (existing greetd.service detected; untouched by install.sh)\n" "greetd login"
else
  printf "  [INFO]    %-16s (experimental/optional; manual setup via install-login.sh)\n" "greetd login"
fi
_groups=" $(id -nG "$USER" 2>/dev/null || true) "
if [[ "$_groups" == *" input "* ]]; then
  if [[ "$INPUT_GROUP_ADDED" -eq 1 ]]; then
    printf "  [NOTE]    %-16s added to 'input' group — reboot/re-login for cursor enlargement!\n" "cursor-shake"
  else
    printf "  [OK]      %-16s (group 'input' active)\n" "cursor-shake"
  fi
else
  printf "  [SKIP]    %-16s (not in 'input' group — optional: sudo usermod -aG input %s)\n" "cursor-shake" "$USER"
fi
echo "========================================================"
echo "Done! Reboot (recommended if added to 'input' group) and press Mod+Alt+T for Control Center."
