#!/usr/bin/env bash
# Фоновый наблюдатель: реагирует на события PipeWire, backlight (udev) и niri,
# мгновенно обновляя переменные eww без постоянных опросов.
set -u
export LC_ALL=C

CFG="$HOME/.config/eww"
CACHE_DIR="$HOME/.cache/eww"

now_ms() {
  local rt="${EPOCHREALTIME/[.,]/}"
  REPLY="${rt:0:${#rt}-3}"
}

is_dragging() {
  local f="$CACHE_DIR/${1}-drag.ts" ts
  [[ -r "$f" ]] || return 1
  ts="$(<"$f")"
  [[ "$ts" =~ ^[0-9]+$ ]] || return 1
  now_ms
  (( REPLY > 0 && REPLY - ts < 500 ))
}

update_sink() {
  local out level muted
  out="$(LC_ALL=C wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null)" || return
  [[ -n "$out" ]] || return
  if grep -q '\[MUTED\]' <<<"$out"; then muted="muted"; else muted="unmuted"; fi
  if is_dragging volume; then
    eww update "volume_muted=$muted" >/dev/null 2>&1 || true
    return
  fi
  level="$(LC_ALL=C awk '/Volume:/ {v=int($2*100+0.5); if(v<0)v=0; if(v>100)v=100; print v; exit}' <<<"$out")"
  [[ -n "$level" ]] || return
  eww update "volume_level=$level" "volume_muted=$muted" >/dev/null 2>&1 || true
}

update_source() {
  local out muted
  out="$(wpctl get-volume @DEFAULT_AUDIO_SOURCE@ 2>/dev/null)" || return
  [[ -n "$out" ]] || return
  if grep -q '\[MUTED\]' <<<"$out"; then muted="muted"; else muted="unmuted"; fi
  eww update "mic_muted=$muted" >/dev/null 2>&1 || true
}

update_mic_in_use() {
  local active="false"
  # Игнорируем служебные peak-мониторы (например, pavucontrol)
  if pactl list source-outputs 2>/dev/null \
     | awk '
       /^Source Output #/ { if (in_blk && !peak && !corked) found=1; in_blk=1; peak=0; corked=0 }
       /Corked: yes/ { corked=1 }
       /media\.name = "Peak detect"/ { peak=1 }
       /application\.id = "org\.PulseAudio\.pavucontrol"/ { peak=1 }
       END { if (in_blk && !peak && !corked) found=1; exit (found ? 0 : 1) }
     '; then
    active="true"
  fi
  eww update "mic_in_use=$active" >/dev/null 2>&1 || true
}

update_brightness() {
  is_dragging brightness && return
  local val
  val="$("$CFG/scripts/brightness.sh" 2>/dev/null)"
  [[ "$val" =~ ^[0-9]+$ ]] || return
  eww update "brightness_level=$val" >/dev/null 2>&1 || true
}

update_layout() {
  local short
  short="$("$CFG/scripts/keyboard-layout.sh" 2>/dev/null)"
  [[ -n "$short" ]] || return
  eww update "keyboard_layout=$short" >/dev/null 2>&1 || true
}

update_streams() {
  now_ms
  if (( REPLY == 0 || REPLY - last_stream_ts >= 350 )); then
    last_stream_ts="$REPLY"
    "$CFG/scripts/audio-streams.py" sync >/dev/null 2>&1 || true
  fi
}

audio_loop() {
  local last_stream_ts=0
  update_sink
  update_source
  update_mic_in_use
  while true; do
    pactl subscribe 2>/dev/null | while IFS= read -r line; do
      case "$line" in
        *"on sink-input #"*)    update_streams ;;
        *"on source-output #"*) update_mic_in_use ;;
        *"on sink #"*)          update_sink ;;
        *"on source #"*)        update_source ;;
      esac
    done
    sleep 2
  done
}

backlight_loop() {
  update_brightness
  while true; do
    if command -v udevadm >/dev/null 2>&1; then
      udevadm monitor --udev --subsystem-match=backlight 2>/dev/null |
      while IFS= read -r line; do
        case "$line" in
          *backlight*) update_brightness ;;
        esac
      done
    fi
    sleep 3
  done
}

# Самовосстановление: если процесс eww вдруг упал (например баг libdbusmenu в трее),
# автоматически поднимаем панель заново и синхронизируем значения.
watchdog_loop() {
  local eww_pid=""
  local ns="${NIRI_SOCKET:-}"
  if [[ -z "$ns" ]]; then
    ns="$(ls -t "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"/niri.*.sock 2>/dev/null | head -n1 || true)"
  fi
  while true; do
    sleep 3
    [[ -n "$ns" && ! -S "$ns" ]] && exit 0
    [[ -f "$CACHE_DIR/switching.lock" ]] && continue
    if [[ -n "$eww_pid" && -r "/proc/$eww_pid/comm" && "$(<"/proc/$eww_pid/comm")" == "eww" ]]; then
      continue
    fi
    eww_pid="$(pgrep -xo eww 2>/dev/null || true)"
    [[ -n "$eww_pid" ]] && continue
    # Повторная проверка через 0.6с, чтобы не мешать плановому перезапуску панели
    sleep 0.6
    [[ -n "$ns" && ! -S "$ns" ]] && exit 0
    [[ -f "$CACHE_DIR/switching.lock" ]] && continue
    eww_pid="$(pgrep -xo eww 2>/dev/null || true)"
    [[ -n "$eww_pid" ]] && continue
    "$CFG/start.sh" >/dev/null 2>&1 || true
    sleep 0.5
    eww_pid="$(pgrep -xo eww 2>/dev/null || true)"
    update_sink
    update_source
    update_mic_in_use
    update_brightness
    "$CFG/scripts/audio-streams.py" sync >/dev/null 2>&1 || true
  done
}

trap 'kill 0 2>/dev/null || true' EXIT INT TERM

audio_loop &
backlight_loop &
watchdog_loop &
wait
