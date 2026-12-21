#!/usr/bin/env bash
# Интерактивный стеклянный OSD громкости/яркости поверх фуллскрина (Eww).
# Клавиши: osd.sh vol-up|vol-down|vol-mute|mic-mute|bright-up|bright-down
# Мышь в OSD: osd.sh set <kind> <val> | scroll <kind> up|down | toggle <kind> | hover-in | hover-out
set -u
export LC_ALL=C

CFG="$HOME/.config/eww"
ICO="$CFG/icons"
TOKEN_FILE="$HOME/.cache/eww/osd.token"
HOVER_FILE="$HOME/.cache/eww/osd.hover"
TIMER_PID_FILE="$HOME/.cache/eww/osd.timer.pid"
HIDE_DELAY="2.8"
HOVER_OUT_DELAY="1.5"
mkdir -p "$HOME/.cache/eww"

get_vol() {
  local raw pct muted
  raw="$(LC_ALL=C wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null || echo 'Volume: 0.00')"
  pct="$(awk '{printf "%d", $2 * 100 + 0.5}' <<< "$raw")"
  [[ "$raw" == *"[MUTED]"* ]] && muted="muted" || muted="unmuted"
  printf '%s %s\n' "$pct" "$muted"
}

get_mic_muted() {
  local raw
  raw="$(LC_ALL=C wpctl get-volume @DEFAULT_AUDIO_SOURCE@ 2>/dev/null || true)"
  [[ "$raw" == *"[MUTED]"* ]] && echo "muted" || echo "unmuted"
}

get_bright() {
  "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backlight-ctl.sh" get 2>/dev/null || echo 0
}

kill_prev_timer() {
  if [[ -r "$TIMER_PID_FILE" ]]; then
    local old_pid
    old_pid="$(<"$TIMER_PID_FILE")"
    [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -- "-$old_pid" "$old_pid" >/dev/null 2>&1 || true
    rm -f "$TIMER_PID_FILE"
  fi
}

schedule_hide() {
  local delay="${1:-$HIDE_DELAY}"
  local tok="${EPOCHREALTIME/[.,]/}-$$"
  printf '%s\n' "$tok" > "$TOKEN_FILE"
  kill_prev_timer

  setsid -f bash -c '
    printf "%s\n" "$$" > "$5"
    sleep "$1"
    [[ -f "$4" ]] && exit 0
    if [[ "$(cat "$2" 2>/dev/null || true)" == "$3" ]]; then
      eww update osd_rev=false >/dev/null 2>&1 || true
      sleep 0.17
      [[ -f "$4" ]] && exit 0
      if [[ "$(cat "$2" 2>/dev/null || true)" == "$3" ]]; then
        eww close osd-popup >/dev/null 2>&1 || true
        rm -f "$5"
      fi
    fi
  ' _ "$delay" "$TOKEN_FILE" "$tok" "$HOVER_FILE" "$TIMER_PID_FILE" </dev/null >/dev/null 2>&1
}

make_ascii_bar() {
  local val="${1//[^0-9]/}" muted="$2" lang="ru"
  [[ -r "$HOME/.cache/eww/lang" ]] && read -r lang < "$HOME/.cache/eww/lang" 2>/dev/null || true
  [[ -z "$val" ]] && val=0
  if [[ "$muted" == "true" ]]; then
    if [[ "$lang" == "en" ]]; then printf '[── MUTE ──]'; else printf '[── ВЫКЛ ──]'; fi
    return
  fi
  (( val < 0 )) && val=0
  (( val > 100 )) && val=100
  local filled=$(( (val + 5) / 10 ))
  (( filled > 10 )) && filled=10
  local bar="[" i
  for (( i = 0; i < 10; i++ )); do
    if (( i < filled )); then bar+="█"; else bar+="░"; fi
  done
  printf '%s]' "$bar"
}

show_osd() {
  local kind="$1" icon="$2" val="$3" text="$4" muted="$5"
  local ascii_bar
  ascii_bar="$(make_ascii_bar "$val" "$muted")"
  local is_open=0
  if eww active-windows 2>/dev/null | grep -qx "osd-popup: osd-popup"; then
    is_open=1
  else
    rm -f "$HOVER_FILE"
  fi

  if (( is_open == 0 )); then
    eww update \
      "osd_rev=false" \
      "osd_kind=$kind" \
      "osd_icon=$icon" \
      "osd_val=$val" \
      "osd_text=$text" \
      "osd_ascii=$ascii_bar" \
      "osd_muted=$muted" >/dev/null 2>&1 || return 0
    eww open osd-popup >/dev/null 2>&1 || true
    eww update "osd_rev=true" >/dev/null 2>&1 || true
  else
    eww update \
      "osd_rev=true" \
      "osd_kind=$kind" \
      "osd_icon=$icon" \
      "osd_val=$val" \
      "osd_text=$text" \
      "osd_ascii=$ascii_bar" \
      "osd_muted=$muted" >/dev/null 2>&1 || return 0
  fi

  [[ -f "$HOVER_FILE" ]] || schedule_hide "$HIDE_DELAY"
}

show_vol_state() {
  local pct muted
  read -r pct muted < <(get_vol)
  eww update "volume_level=$pct" "volume_muted=$muted" >/dev/null 2>&1 || true
  if [[ "$muted" == "muted" ]]; then
    show_osd "volume" "$ICO/audio-muted.svg" "$pct" "Выкл" "true"
  else
    show_osd "volume" "$ICO/audio.svg" "$pct" "${pct}%" "false"
  fi
}

show_bright_state() {
  local b
  b="$(get_bright)"
  eww update "brightness_level=$b" >/dev/null 2>&1 || true
  show_osd "brightness" "$ICO/brightness.svg" "$b" "${b}%" "false"
}

show_mic_state() {
  local mm
  mm="$(get_mic_muted)"
  eww update "mic_muted=$mm" >/dev/null 2>&1 || true
  if [[ "$mm" == "muted" ]]; then
    show_osd "mic" "$ICO/mic-muted.svg" "0" "Выкл" "true"
  else
    show_osd "mic" "$ICO/mic.svg" "100" "Вкл" "false"
  fi
}

case "${1:-}" in
  vol-up)
    wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.1+ -l 1.0 >/dev/null 2>&1 || true
    show_vol_state
    ;;
  vol-down)
    wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.1- >/dev/null 2>&1 || true
    show_vol_state
    ;;
  vol-mute)
    wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle >/dev/null 2>&1 || true
    show_vol_state
    ;;
  mic-mute)
    wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle >/dev/null 2>&1 || true
    show_mic_state
    ;;
  bright-up)
    "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backlight-ctl.sh" set +10% >/dev/null 2>&1 || true
    show_bright_state
    ;;
  bright-down)
    "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backlight-ctl.sh" set 10%- >/dev/null 2>&1 || true
    show_bright_state
    ;;
  set)
    kind="${2:-}"
    raw="${3:-}"
    val="${raw%%[.,]*}"
    [[ "$val" =~ ^[0-9]+$ ]] || exit 0
    val=$((10#$val))
    (( val > 100 )) && val=100
    if [[ "$kind" == "volume" ]]; then
      date +%s%3N > "$HOME/.cache/eww/volume-drag.ts" 2>/dev/null || true
      wpctl set-volume @DEFAULT_AUDIO_SINK@ "${val}%" -l 1.0 >/dev/null 2>&1 || true
      # Если крутим ползунок руками на >0 при муте — снимаем мут для удобства
      if (( val > 0 )); then
        wpctl set-mute @DEFAULT_AUDIO_SINK@ 0 >/dev/null 2>&1 || true
        ascii_bar="$(make_ascii_bar "$val" "false")"
        eww update "volume_level=$val" "volume_muted=unmuted" \
          "osd_icon=$ICO/audio.svg" "osd_val=$val" "osd_text=${val}%" "osd_ascii=$ascii_bar" "osd_muted=false" >/dev/null 2>&1 || true
      else
        read -r _ cur_muted < <(get_vol)
        if [[ "$cur_muted" == "muted" ]]; then
          ascii_bar="$(make_ascii_bar "$val" "true")"
          eww update "volume_level=$val" "volume_muted=muted" \
            "osd_icon=$ICO/audio-muted.svg" "osd_val=$val" "osd_text=Выкл" "osd_ascii=$ascii_bar" "osd_muted=true" >/dev/null 2>&1 || true
        else
          ascii_bar="$(make_ascii_bar "$val" "false")"
          eww update "volume_level=$val" "volume_muted=unmuted" \
            "osd_icon=$ICO/audio.svg" "osd_val=$val" "osd_text=${val}%" "osd_ascii=$ascii_bar" "osd_muted=false" >/dev/null 2>&1 || true
        fi
      fi
      [[ -f "$HOVER_FILE" ]] || schedule_hide "$HIDE_DELAY"
    elif [[ "$kind" == "brightness" ]]; then
      (( val < 1 )) && val=1
      date +%s%3N > "$HOME/.cache/eww/brightness-drag.ts" 2>/dev/null || true
      "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backlight-ctl.sh" set "${val}%" >/dev/null 2>&1 || true
      ascii_bar="$(make_ascii_bar "$val" "false")"
      eww update "brightness_level=$val" \
        "osd_icon=$ICO/brightness.svg" "osd_val=$val" "osd_text=${val}%" "osd_ascii=$ascii_bar" "osd_muted=false" >/dev/null 2>&1 || true
      [[ -f "$HOVER_FILE" ]] || schedule_hide "$HIDE_DELAY"
    fi
    ;;
  scroll)
    kind="${2:-}"
    dir="${3:-}"
    if [[ "$kind" == "volume" ]]; then
      if [[ "$dir" == "up" ]]; then
        wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.05+ -l 1.0 >/dev/null 2>&1 || true
      else
        wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.05- >/dev/null 2>&1 || true
      fi
      show_vol_state
    elif [[ "$kind" == "brightness" ]]; then
      if [[ "$dir" == "up" ]]; then
        "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backlight-ctl.sh" set +5% >/dev/null 2>&1 || true
      else
        "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backlight-ctl.sh" set 5%- >/dev/null 2>&1 || true
      fi
      show_bright_state
    fi
    ;;
  toggle)
    kind="${2:-}"
    case "$kind" in
      volume)
        wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle >/dev/null 2>&1 || true
        show_vol_state
        ;;
      mic)
        wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle >/dev/null 2>&1 || true
        show_mic_state
        ;;
    esac
    ;;
  hover-in)
    : > "$HOVER_FILE"
    printf '%s\n' "hover-${EPOCHREALTIME/[.,]/}" > "$TOKEN_FILE"
    kill_prev_timer
    ;;
  hover-out)
    rm -f "$HOVER_FILE"
    schedule_hide "$HOVER_OUT_DELAY"
    ;;
  *)
    exit 1
    ;;
esac
