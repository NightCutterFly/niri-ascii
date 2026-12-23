#!/usr/bin/env bash
# Умный ночной свет экрана (wlsunset):
#   - Когда солнце полностью зашло (высота < -0.83° в Минске), но ещё раньше 21:00,
#     один раз за вечер предлагает включить тёплый свет интерактивным уведомлением.
#   - В 21:00 автоматически включает тёплый свет (4000K, плавный переход 20 мин),
#     а в 07:00 автоматически выключает (6500K).
#   - Ручное выключение/включение действует только до следующего цикла
#     (выкл -> до ближайших 21:00; вкл -> до ближайших 07:00), а не навсегда.
#
# Использование:
#   night-light.sh boot    — запуск при входе в сессию
#   night-light.sh toggle  — переключить вручную до следующего цикла (ЛКМ / Mod+Alt+N)
#   night-light.sh on      — включить вручную до 07:00 (кнопка из уведомления)
#   night-light.sh auto    — сбросить временное переопределение и вернуться к расписанию (ПКМ)
#   night-light.sh status  — сверить расписание/закат и вернуть on|auto|off для Eww
set -u
export LC_ALL=C

CACHE_DIR="$HOME/.cache/eww"
STATE_FILE="$CACHE_DIR/night-light.env"
PROMPT_LOCK="$CACHE_DIR/night-light-prompt.lock"
mkdir -p "$CACHE_DIR"

# Координаты для расчёта полного заката (по умолчанию Минск; можно задать NIGHT_LIGHT_LAT / NIGHT_LIGHT_LON)
LAT="${NIGHT_LIGHT_LAT:-53.9}"
LON="${NIGHT_LIGHT_LON:-27.5}"
AUTO_ON_TIME="21:00"
AUTO_OFF_TIME="07:00"
AUTO_ON_HHMM=2100
AUTO_OFF_HHMM=700
TRANSITION_SEC="1200"
WARM_TEMP="4000"
DAY_TEMP="6500"

# Состояние из STATE_FILE
OVR_MODE=""        # "" | "on" | "off"
OVR_UNTIL="0"      # unix timestamp истечения временного режима
PROMPTED_DATE=""   # YYYY-MM-DD, чтобы предлагать не чаще раза в день

load_state() {
  OVR_MODE=""
  OVR_UNTIL="0"
  PROMPTED_DATE=""
  [[ -r "$STATE_FILE" ]] || return 0
  local k v
  while IFS='=' read -r k v; do
    case "$k" in
      OVR_MODE)      OVR_MODE="$v" ;;
      OVR_UNTIL)     [[ "$v" =~ ^[0-9]+$ ]] && OVR_UNTIL="$v" ;;
      PROMPTED_DATE) PROMPTED_DATE="$v" ;;
    esac
  done < "$STATE_FILE"
}

save_state() {
  local tmp="$STATE_FILE.tmp.$$"
  printf 'OVR_MODE=%s\nOVR_UNTIL=%s\nPROMPTED_DATE=%s\n' \
    "$OVR_MODE" "$OVR_UNTIL" "$PROMPTED_DATE" > "$tmp"
  mv -f "$tmp" "$STATE_FILE"
}

# Текущий режим запущенного wlsunset: "none" | "sched" | "force"
wlsunset_kind() {
  local pid cmd
  pid="$(pgrep -xo wlsunset 2>/dev/null || true)"
  if [[ -z "$pid" || ! -r "/proc/$pid/cmdline" ]]; then
    echo "none"
    return
  fi
  cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
  if [[ "$cmd" == *" -S $AUTO_OFF_TIME -s $AUTO_ON_TIME "* ]]; then
    echo "sched"
  else
    echo "force"
  fi
}

stop_wlsunset() {
  pkill -x wlsunset >/dev/null 2>&1 || true
  for _ in $(seq 1 15); do
    pgrep -x wlsunset >/dev/null 2>&1 || break
    sleep 0.03
  done
}

wait_started() {
  for _ in $(seq 1 15); do
    pgrep -x wlsunset >/dev/null 2>&1 && return 0
    sleep 0.02
  done
  return 0
}

ensure_wlsunset_sched() {
  command -v wlsunset >/dev/null 2>&1 || return 1
  [[ "$(wlsunset_kind)" == "sched" ]] && return 0
  stop_wlsunset
  setsid -f wlsunset \
    -S "$AUTO_OFF_TIME" -s "$AUTO_ON_TIME" -d "$TRANSITION_SEC" \
    -t "$WARM_TEMP" -T "$DAY_TEMP" </dev/null >/dev/null 2>&1
  wait_started
}

ensure_wlsunset_force() {
  command -v wlsunset >/dev/null 2>&1 || return 1
  [[ "$(wlsunset_kind)" == "force" ]] && return 0
  stop_wlsunset
  setsid -f wlsunset -t "$WARM_TEMP" -T "$((WARM_TEMP + 1))" </dev/null >/dev/null 2>&1
  wait_started
}

# Возвращает 0, если солнце полностью ушло за горизонт (высота < -0.83°).
is_sun_fully_set() {
  local doy utc_h utc_m utc_s
  read -r doy utc_h utc_m utc_s < <(date -u '+%j %H %M %S')
  awk -v lat_deg="$LAT" -v lon="$LON" \
    -v doy="$((10#$doy))" -v hh="$((10#$utc_h))" -v mm="$((10#$utc_m))" -v ss="$((10#$utc_s))" '
    BEGIN {
      pi = atan2(0, -1)
      lat = lat_deg * pi / 180.0
      utc_h = hh + mm / 60.0 + ss / 3600.0
      gamma = 2.0 * pi / 365.0 * (doy - 1 + (utc_h - 12.0) / 24.0)
      eqtime = 229.18 * (0.000075 + 0.001868 * cos(gamma) - 0.032077 * sin(gamma) - 0.014615 * cos(2 * gamma) - 0.040849 * sin(2 * gamma))
      decl = 0.006918 - 0.399912 * cos(gamma) + 0.070257 * sin(gamma) - 0.006758 * cos(2 * gamma) + 0.000907 * sin(2 * gamma) - 0.002697 * cos(3 * gamma) + 0.00148 * sin(3 * gamma)
      tst = (utc_h * 60.0 + eqtime + 4.0 * lon) % 1440.0
      if (tst < 0) tst += 1440.0
      ha = (tst / 4.0 - 180.0) * pi / 180.0
      cos_z = sin(lat) * sin(decl) + cos(lat) * cos(decl) * cos(ha)
      if (cos_z > 1.0) cos_z = 1.0
      if (cos_z < -1.0) cos_z = -1.0
      zenith = atan2(sqrt(1.0 - cos_z * cos_z), cos_z) * 180.0 / pi
      elev_deg = 90.0 - zenith
      exit (elev_deg < -0.83 ? 0 : 1)
    }'
}

in_auto_night_window() {
  local hhmm=$((10#$(date '+%H%M')))
  (( hhmm >= AUTO_ON_HHMM || hhmm < AUTO_OFF_HHMM ))
}

# Ближайший будущий timestamp для заданного времени HH:MM (сегодня или завтра).
next_occurrence_ts() {
  local target_hm="$1"
  local now today_ts
  now="$(date '+%s')"
  today_ts="$(date -d "today $target_hm" '+%s' 2>/dev/null || echo 0)"
  if (( today_ts > now + 30 )); then
    echo "$today_ts"
  else
    date -d "tomorrow $target_hm" '+%s' 2>/dev/null || echo $((now + 43200))
  fi
}

send_sunset_prompt() {
  command -v notify-send >/dev/null 2>&1 || return 0
  # Запускаем в фоне, чтобы опрос Eww не ждал ответа пользователя
  setsid -f bash -c '
    exec 9>"$1"
    flock -n 9 || exit 0
    act="$(notify-send -u normal -t 30000 -r 9412 \
      -A "enable=Включить сейчас" \
      -A "later=Позже (в '"$AUTO_ON_TIME"')" \
      "Солнце зашло · Ночной свет" \
      "Включить тёплый экран ('"${WARM_TEMP}"'K)? В '"$AUTO_ON_TIME"' включится автоматически." 2>/dev/null || true)"
    if [[ "$act" == "enable" ]]; then
      "$2" on
    fi
  ' _ "$PROMPT_LOCK" "$HOME/.config/eww/scripts/night-light.sh" </dev/null >/dev/null 2>&1
}

# Сверка расписания, истечения временных режимов, запуск wlsunset и уведомление на закате.
# Печатает итоговый статус для Eww: on | auto | off.
reconcile() {
  local allow_prompt="${1:-1}"
  local now today hhmm
  now="$(date '+%s')"
  today="$(date '+%Y-%m-%d')"
  hhmm=$((10#$(date '+%H%M')))

  load_state

  # Автоматически сбрасываем временный режим, когда наступил следующий цикл
  if [[ -n "$OVR_MODE" ]] && (( OVR_UNTIL > 0 && now >= OVR_UNTIL )); then
    OVR_MODE=""
    OVR_UNTIL="0"
    save_state
  fi

  if ! command -v wlsunset >/dev/null 2>&1; then
    echo "off"
    return
  fi

  if [[ "$OVR_MODE" == "on" ]]; then
    ensure_wlsunset_force >/dev/null 2>&1 || true
    echo "on"
    return
  fi

  if [[ "$OVR_MODE" == "off" ]]; then
    [[ "$(wlsunset_kind)" != "none" ]] && stop_wlsunset
    echo "off"
    return
  fi

  # Стандартный авторежим: 21:00 -> 07:00
  ensure_wlsunset_sched >/dev/null 2>&1 || true

  if in_auto_night_window; then
    echo "on"
    return
  fi

  # Днём / ранним вечером (14:00..20:59): если солнце уже полностью зашло — один раз предлагаем включить
  if (( allow_prompt == 1 && hhmm >= 1400 && hhmm < AUTO_ON_HHMM )) && [[ "$PROMPTED_DATE" != "$today" ]]; then
    if is_sun_fully_set; then
      PROMPTED_DATE="$today"
      save_state
      send_sunset_prompt
    fi
  fi

  echo "auto"
}

sync_eww() {
  local st="$1"
  eww update "night_light=$st" >/dev/null 2>&1 || true
}

case "${1:-status}" in
  boot)
    st="$(reconcile 0)"
    sync_eww "$st"
    ;;
  on)
    if ! command -v wlsunset >/dev/null 2>&1; then
      notify-send -t 3000 "Ночной свет" "Установи wlsunset: sudo pacman -S wlsunset" 2>/dev/null || true
      exit 1
    fi
    load_state
    OVR_MODE="on"
    OVR_UNTIL="$(next_occurrence_ts "$AUTO_OFF_TIME")"
    PROMPTED_DATE="$(date '+%Y-%m-%d')"
    save_state
    ensure_wlsunset_force
    sync_eww "on"
    notify-send -t 1800 -r 9412 "Ночной свет" "Включён (${WARM_TEMP}K) · выключится в ${AUTO_OFF_TIME}" 2>/dev/null || true
    ;;
  off)
    load_state
    OVR_MODE="off"
    OVR_UNTIL="$(next_occurrence_ts "$AUTO_ON_TIME")"
    save_state
    stop_wlsunset
    sync_eww "off"
    ;;
  toggle)
    if ! command -v wlsunset >/dev/null 2>&1; then
      notify-send -t 3000 "Ночной свет" "Установи wlsunset: sudo pacman -S wlsunset" 2>/dev/null || true
      exit 1
    fi
    cur="$(reconcile 0)"
    load_state
    if [[ "$cur" == "on" ]]; then
      # Выключаем только до ближайшего авто-включения в 21:00
      OVR_MODE="off"
      OVR_UNTIL="$(next_occurrence_ts "$AUTO_ON_TIME")"
      PROMPTED_DATE="$(date '+%Y-%m-%d')"
      save_state
      stop_wlsunset
      sync_eww "off"
      until_lbl="$(date -d "@$OVR_UNTIL" '+%d.%m в %H:%M' 2>/dev/null || echo "$AUTO_ON_TIME")"
      notify-send -t 2000 -r 9412 "Ночной свет" "Выключен до следующего цикла (${until_lbl})" 2>/dev/null || true
    else
      # Включаем сейчас — если уже ночное окно 21:00..07:00, возвращаем чистый авторежим;
      # если ещё раньше 21:00 — включаем вручную с автоотключением в 07:00.
      if in_auto_night_window; then
        OVR_MODE=""
        OVR_UNTIL="0"
        save_state
        ensure_wlsunset_sched
        sync_eww "on"
        notify-send -t 1800 -r 9412 "Ночной свет" "Включён · авторежим (${AUTO_ON_TIME}–${AUTO_OFF_TIME})" 2>/dev/null || true
      else
        OVR_MODE="on"
        OVR_UNTIL="$(next_occurrence_ts "$AUTO_OFF_TIME")"
        PROMPTED_DATE="$(date '+%Y-%m-%d')"
        save_state
        ensure_wlsunset_force
        sync_eww "on"
        notify-send -t 1800 -r 9412 "Ночной свет" "Включён (${WARM_TEMP}K) · выключится в ${AUTO_OFF_TIME}" 2>/dev/null || true
      fi
    fi
    ;;
  auto)
    if ! command -v wlsunset >/dev/null 2>&1; then
      notify-send -t 3000 "Ночной свет" "Установи wlsunset: sudo pacman -S wlsunset" 2>/dev/null || true
      exit 1
    fi
    load_state
    OVR_MODE=""
    OVR_UNTIL="0"
    save_state
    st="$(reconcile 0)"
    sync_eww "$st"
    notify-send -t 2000 -r 9412 "Ночной свет" "Авторежим (${AUTO_ON_TIME}–${AUTO_OFF_TIME} + запрос на закате)" 2>/dev/null || true
    ;;
  status)
    reconcile 1
    ;;
  *)
    exit 1
    ;;
esac
