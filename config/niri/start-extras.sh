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

# На гибридной графике (iGPU + NVIDIA) гарантируем, что SwayNC работает на iGPU и не держит dGPU
if [[ -x "$HOME/.local/bin/gpu-run" ]] && command -v swaync >/dev/null 2>&1; then
  _has_nv=0
  for _v in /sys/bus/pci/devices/*/vendor; do
    [[ -r "$_v" && "$(<"$_v")" == "0x10de" ]] && { _has_nv=1; break; }
  done
  if (( _has_nv == 1 )); then
    _spid="$(pgrep -x swaync 2>/dev/null | head -n1 || true)"
    if [[ -z "$_spid" ]] || ! tr '\0' '\n' < "/proc/$_spid/environ" 2>/dev/null | grep -q '^__EGL_VENDOR_LIBRARY_FILENAMES='; then
      pkill -x swaync 2>/dev/null || true
      setsid -f "$HOME/.local/bin/gpu-run" --mode igpu swaync </dev/null >/dev/null 2>&1
    fi
  fi
fi
