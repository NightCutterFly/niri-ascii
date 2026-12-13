#!/usr/bin/env bash
# ==============================================================================
# swaync-ctl.sh — Единая точка управления жизненным циклом SwayNC через systemd --user.
#
# Использование:
#   swaync-ctl.sh ensure-dropin  # обновить systemd drop-in для iGPU (на гибридных ПК)
#   swaync-ctl.sh start          # убедиться в drop-in, убрать дубликаты и запустить swaync.service
#   swaync-ctl.sh restart        # обновить drop-in, убрать дубликаты и перезапустить swaync.service
#   swaync-ctl.sh stop           # корректно остановить swaync.service и лишние экземпляры
#   swaync-ctl.sh status         # показать статус swaync.service
# ==============================================================================
set -euo pipefail

SYSROOT="${SWAYNC_CTL_SYSROOT:-}"
DROPIN_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/swaync.service.d"
DROPIN_FILE="$DROPIN_DIR/10-igpu.conf"

detect_hybrid_igpu() {
  local has_nv=0 igpu_id="" d v cls dev
  for d in "$SYSROOT"/sys/bus/pci/devices/*; do
    [[ -r "$d/vendor" && -r "$d/class" && -r "$d/device" ]] || continue
    cls="$(<"$d/class")"
    [[ "$cls" == 0x03* ]] || continue
    v="$(<"$d/vendor")"
    if [[ "$v" == "0x10de" ]]; then
      has_nv=1
    elif [[ ( "$v" == "0x1002" || "$v" == "0x8086" ) && -z "$igpu_id" ]]; then
      dev="$(<"$d/device")"
      igpu_id="${v#0x}:${dev#0x}"
    fi
  done
  if (( has_nv == 1 )) && [[ -n "$igpu_id" ]]; then
    printf '%s\n' "$igpu_id"
    return 0
  fi
  return 1
}

find_first_file() {
  local p
  for p in "$@"; do
    [[ -f "$p" ]] && { printf '%s\n' "$p"; return 0; }
  done
  return 1
}

ensure_dropin() {
  local igpu_id="" changed=0
  igpu_id="$(detect_hybrid_igpu || true)"

  if [[ -z "$igpu_id" ]]; then
    if [[ -f "$DROPIN_FILE" ]]; then
      rm -f "$DROPIN_FILE"
      changed=1
    fi
    return "$changed"
  fi

  local mesa_egl="" igpu_icd=""
  mesa_egl="$(find_first_file "$SYSROOT"/usr/share/glvnd/egl_vendor.d/*mesa*.json || true)"
  if [[ "$igpu_id" == 1002:* ]]; then
    igpu_icd="$(find_first_file "$SYSROOT"/usr/share/vulkan/icd.d/radeon_icd*.json || true)"
  elif [[ "$igpu_id" == 8086:* ]]; then
    igpu_icd="$(find_first_file "$SYSROOT"/usr/share/vulkan/icd.d/intel_icd*.json || true)"
  fi
  # Убираем префикс SYSROOT из путей внутри systemd drop-in
  [[ -n "$SYSROOT" && -n "$mesa_egl" ]] && mesa_egl="${mesa_egl#"$SYSROOT"}"
  [[ -n "$SYSROOT" && -n "$igpu_icd" ]] && igpu_icd="${igpu_icd#"$SYSROOT"}"

  local content="[Service]
# Закрепляем SwayNC на iGPU (аппаратное ускорение GL/Vulkan на встройке, без захвата NVIDIA dGPU)
UnsetEnvironment=__NV_PRIME_RENDER_OFFLOAD __NV_PRIME_RENDER_OFFLOAD_PROVIDER __GLX_VENDOR_LIBRARY_NAME __VK_LAYER_NV_optimus
Environment=DRI_PRIME=0
Environment=GSK_RENDERER=gl
Environment=MESA_VK_DEVICE_SELECT=${igpu_id}!"
  if [[ -n "$mesa_egl" ]]; then
    content="${content}
Environment=__EGL_VENDOR_LIBRARY_FILENAMES=${mesa_egl}"
  fi
  if [[ -n "$igpu_icd" ]]; then
    content="${content}
Environment=VK_DRIVER_FILES=${igpu_icd}
Environment=VK_ICD_FILENAMES=${igpu_icd}"
  fi

  mkdir -p "$DROPIN_DIR"
  if [[ ! -f "$DROPIN_FILE" ]] || [[ "$(cat "$DROPIN_FILE" 2>/dev/null || true)" != "$content" ]]; then
    local tmp
    tmp="$(mktemp "$DROPIN_DIR/.10-igpu.XXXXXX")"
    printf '%s\n' "$content" > "$tmp"
    chmod 0644 "$tmp"
    mv -f "$tmp" "$DROPIN_FILE"
    changed=1
  fi
  return "$changed"
}

kill_unmanaged_swaync() {
  local main_pid="${1:-0}" pid
  command -v pgrep >/dev/null 2>&1 || return 0
  for pid in $(pgrep -x swaync 2>/dev/null || true); do
    if [[ "$pid" != "$main_pid" ]]; then
      kill "$pid" 2>/dev/null || true
    fi
  done
}

get_service_main_pid() {
  local mp
  mp="$(systemctl --user show -p MainPID --value swaync.service 2>/dev/null || echo 0)"
  [[ "$mp" =~ ^[0-9]+$ ]] && echo "$mp" || echo 0
}

ACTION="${1:-start}"

case "$ACTION" in
  ensure-dropin)
    ensure_dropin || {
      command -v systemctl >/dev/null 2>&1 && systemctl --user daemon-reload >/dev/null 2>&1 || true
    }
    ;;
  start)
    dropin_changed=0
    ensure_dropin || dropin_changed=1
    if command -v systemctl >/dev/null 2>&1; then
      (( dropin_changed == 1 )) && systemctl --user daemon-reload >/dev/null 2>&1 || true
      main_pid="$(get_service_main_pid)"
      kill_unmanaged_swaync "$main_pid"
      if (( dropin_changed == 1 )) && systemctl --user is-active --quiet swaync.service 2>/dev/null; then
        systemctl --user restart swaync.service
      elif ! systemctl --user is-active --quiet swaync.service 2>/dev/null; then
        systemctl --user start swaync.service
      fi
    fi
    ;;
  restart)
    dropin_changed=0
    ensure_dropin || dropin_changed=1
    if command -v systemctl >/dev/null 2>&1; then
      (( dropin_changed == 1 )) && systemctl --user daemon-reload >/dev/null 2>&1 || true
      main_pid="$(get_service_main_pid)"
      kill_unmanaged_swaync "$main_pid"
      systemctl --user restart swaync.service
    fi
    ;;
  stop)
    if command -v systemctl >/dev/null 2>&1; then
      systemctl --user stop swaync.service >/dev/null 2>&1 || true
    fi
    kill_unmanaged_swaync 0
    ;;
  status)
    if command -v systemctl >/dev/null 2>&1; then
      systemctl --user status swaync.service --no-pager
    fi
    ;;
  *)
    echo "Usage: $0 <ensure-dropin|start|restart|stop|status>" >&2
    exit 2
    ;;
esac
