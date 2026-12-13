#!/usr/bin/env bash
# Запуск новых фоновых демонов (cliphist, hypridle, wlsunset) без перезагрузки.
set -u

if command -v cliphist >/dev/null 2>&1; then
  pgrep -f "wl-paste --type text --watch cliphist store" >/dev/null 2>&1 \
    || setsid -f wl-paste --type text --watch cliphist store </dev/null >/dev/null 2>&1
  pgrep -f "wl-paste --type image --watch cliphist store" >/dev/null 2>&1 \
    || setsid -f wl-paste --type image --watch cliphist store </dev/null >/dev/null 2>&1
fi

if command -v hypridle >/dev/null 2>&1; then
  pgrep -x hypridle >/dev/null 2>&1 \
    || setsid -f hypridle </dev/null >/dev/null 2>&1
fi

if command -v wlsunset >/dev/null 2>&1; then
  "$HOME/.config/eww/scripts/night-light.sh" boot >/dev/null 2>&1 || true
fi

if [[ -x "$HOME/.config/niri/sticky-windows.py" ]]; then
  pgrep -f "sticky-windows.py daemon" >/dev/null 2>&1 \
    || setsid -f python3 "$HOME/.config/niri/sticky-windows.py" daemon </dev/null >/dev/null 2>&1
fi

# На гибридной графике (iGPU + NVIDIA) закрепляем systemd-юнит swaync.service на iGPU через drop-in,
# чтобы SwayNC никогда не держал dGPU и не конфликтовал с systemd --user.
if command -v swaync >/dev/null 2>&1; then
  _has_nv=0
  for _v in /sys/bus/pci/devices/*/vendor; do
    [[ -r "$_v" && "$(<"$_v")" == "0x10de" ]] && { _has_nv=1; break; }
  done
  if (( _has_nv == 1 )); then
    _mesa_egl=""
    for _p in /usr/share/glvnd/egl_vendor.d/*mesa*.json; do
      [[ -f "$_p" ]] && { _mesa_egl="$_p"; break; }
    done
    _dropin_dir="$HOME/.config/systemd/user/swaync.service.d"
    _dropin="$_dropin_dir/10-igpu.conf"
    mkdir -p "$_dropin_dir"
    _want_cfg="[Service]
Environment=GSK_RENDERER=gl
Environment=VK_DRIVER_FILES=/dev/null
Environment=VK_ICD_FILENAMES=/dev/null"
    [[ -n "$_mesa_egl" ]] && _want_cfg="${_want_cfg}
Environment=__EGL_VENDOR_LIBRARY_FILENAMES=${_mesa_egl}"
    if [[ ! -f "$_dropin" ]] || [[ "$(cat "$_dropin" 2>/dev/null || true)" != "$_want_cfg" ]]; then
      printf '%s\n' "$_want_cfg" > "$_dropin"
      if command -v systemctl >/dev/null 2>&1; then
        systemctl --user daemon-reload >/dev/null 2>&1 || true
        systemctl --user restart swaync.service >/dev/null 2>&1 || true
      fi
    fi
  fi
fi
