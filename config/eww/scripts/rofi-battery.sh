#!/usr/bin/env bash
set -u

show_error() { rofi -e "$1"; }

if ! command -v rofi >/dev/null 2>&1; then
  notify-send 'Battery' 'Rofi is not installed.' 2>/dev/null || true
  exit 1
fi

find_battery() {
  local b
  for b in /sys/class/power_supply/*; do
    [[ -r "$b/type" && "$(<"$b/type")" == "Battery" && -r "$b/capacity" && -r "$b/status" ]] || continue
    printf '%s\n' "$b"
    return 0
  done
  return 1
}

battery="$(find_battery || true)"
if [[ -z "$battery" ]]; then
  show_error 'Не найдено устройство батареи в /sys/class/power_supply.'
  exit 1
fi

get_limit() {
  local file="$battery/charge_control_end_threshold" info result
  if [[ -r "$file" ]]; then
    cat "$file"
    return
  fi
  if command -v asusctl >/dev/null 2>&1; then
    info="$(asusctl battery info 2>/dev/null || true)"
    result="$(grep -Eio '(limit|threshold)[^0-9]{0,24}[0-9]{1,3}%?' <<< "$info" | grep -Eo '[0-9]{1,3}%?' | head -n1 || true)"
    if [[ -n "$result" ]]; then printf '%s\n' "${result%%%}"; return; fi
  fi
  printf '%s\n' 'не определён'
}

get_battery_health() {
  local full design
  if [[ -r "$battery/energy_full" && -r "$battery/energy_full_design" ]]; then
    full="$(cat "$battery/energy_full")"; design="$(cat "$battery/energy_full_design")"
  elif [[ -r "$battery/charge_full" && -r "$battery/charge_full_design" ]]; then
    full="$(cat "$battery/charge_full")"; design="$(cat "$battery/charge_full_design")"
  else
    printf '%s\n' 'нет данных'
    return
  fi
  if [[ "$design" =~ ^[0-9]+$ && "$full" =~ ^[0-9]+$ ]] && (( design > 0 )); then
    awk -v full="$full" -v design="$design" 'BEGIN { printf "%.0f%%", full*100/design }'
  else
    printf '%s\n' 'нет данных'
  fi
}

set_limit() {
  local limit="$1" file="$battery/charge_control_end_threshold" output status
  if command -v asusctl >/dev/null 2>&1; then
    output="$(asusctl battery limit "$limit" 2>&1)"; status=$?
    if (( status == 0 )); then return 0; fi
    show_error "Не удалось установить лимит через asusctl:\n$output\n\nДля ASUS проверь службу asusd: sudo systemctl enable --now asusd"
    return 1
  fi
  if [[ -w "$file" ]]; then
    if printf '%s\n' "$limit" > "$file"; then return 0; fi
  elif [[ -e "$file" ]] && command -v pkexec >/dev/null 2>&1; then
    output="$(printf '%s\n' "$limit" | pkexec tee "$file" 2>&1 >/dev/null)"; status=$?
    if (( status == 0 )); then return 0; fi
    show_error "Не удалось установить лимит:\n$output"
    return 1
  fi
  show_error 'Лимит зарядки этим способом не поддержан или требует настройки. На ASUS ROG обычно помогает asusctl + служба asusd.'
  return 1
}

STATS="$HOME/.config/eww/scripts/power-stats.py"

# --- Состояние дискретной Geforce (dGPU) ---
gpu_info() {
  local d st st_r line pw lim
  for d in /sys/bus/pci/devices/*; do
    [[ "$(cat "$d/vendor" 2>/dev/null)" == "0x10de" ]] || continue
    st="$(cat "$d/power/runtime_status" 2>/dev/null)"
    if [[ "$st" == active ]]; then
      # запрос НЕ будит карту — она уже активна
      line="$(nvidia-smi --query-gpu=power.draw,power.limit --format=csv,noheader 2>/dev/null | head -1)"
      if [[ -z "$line" ]]; then
        printf 'dGPU · активна · нет данных (перезагрузи после обновления NVIDIA)\n'
      else
        pw="$(awk -F, '$1 ~ /[0-9]/ {printf "%.0f", $1}' <<< "$line")"
        lim="$(awk -F, '$2 ~ /[0-9]/ {printf "%.0f", $2}' <<< "$line")"
        # В новых драйверах power.limit часто возвращает [N/A]. Берём
        # фактический Current Power Limit из секции GPU Ceiling Power Limit.
        if [[ -z "$lim" || "$lim" == 0 ]]; then
          lim="$(nvidia-smi -q -d POWER 2>/dev/null | awk '/GPU Ceiling Power Limit/{inside=1; next} inside && /Current Power Limit/{print $5; exit}')"
          [[ "$lim" =~ ^[0-9]+([.,][0-9]+)?$ ]] && lim="$(awk -v v="$lim" 'BEGIN{printf "%.0f", v}')" || lim="?"
        fi
        if [[ -z "$pw" ]]; then
          printf 'dGPU · активна · расход/лимит: нет данных\n'
        else
          printf 'dGPU · тянет %s Вт (лимит %s Вт)\n' "$pw" "$lim"
        fi
      fi
    else
      printf 'dGPU · спит (D3) · 0 Вт\n'
    fi
    return 0
  done
  printf 'dGPU · не на шине (выгружена) · 0 Вт\n'
}

# --- Расход всей системы ---
# От батареи честно всё целиком: /sys/class/power_supply/BAT0/power_now.
# От сети счётчик всей системы лёгким способом недоступен без root (RAPL energy
# закрыт), поэтому показываем крупнейшие потребители по отдельности.
system_draw_info() {
  local st now gpu_id gpu pw
  st="$(cat "$battery/status" 2>/dev/null)"
  if [[ "$st" == "Discharging" ]]; then
    now="$(cat "$battery/power_now" 2>/dev/null || true)"
    if [[ "$now" =~ ^[0-9]+$ ]]; then
      awk -v w="$now" 'BEGIN{printf "Расход системы: %.1f Вт (батарея)\n", w/1000000}'
    else
      printf 'Расход системы: нет данных\n'
    fi
    return 0
  fi
  # от сети: сначала состояние карты, потом запрос.
  # Порядок важен: nvidia-smi будит спящую dGPU, и меню само поднимало карту.
  local parts=""
  local gpu_st=""
  for d in /sys/bus/pci/devices/*; do
    [[ "$(cat "$d/vendor" 2>/dev/null)" == "0x10de" ]] || continue
    gpu_st="$(cat "$d/power/runtime_status" 2>/dev/null)"
    break
  done
  pw=""
  if [[ "$gpu_st" == active ]]; then
    pw="$(nvidia-smi --query-gpu=power.draw --format=csv,noheader 2>/dev/null | head -1 | awk '{printf "%.0f", $1}')"
  fi
  if [[ "$gpu_st" == active && -n "$pw" && "$pw" != 0 ]]; then
    parts="dGPU ${pw} Вт"
  else
    parts="dGPU спит"
  fi
  printf 'Расход системы: от сети (батарея не разряжается) · %s\n' "$parts"
}

while true; do
  capacity="$(cat "$battery/capacity" 2>/dev/null || echo '?')"
  status_raw="$(cat "$battery/status" 2>/dev/null || echo Unknown)"
  case "$status_raw" in
    Charging)      status="Заряд идёт" ;;
    Discharging)   status="Разряд" ;;
    "Not charging") status="Заряд не идёт" ;;
    Full)          status="Полный заряд" ;;
    *)             status="$status_raw" ;;
  esac
  health="$(get_battery_health)"
  # cycle_count = 0 означает, что драйвер не сообщает число циклов
  # (так, например, у ASUS через asus_wmi) — показывать «0» неверно.
  cycles="нет данных"
  if [[ -r "$battery/cycle_count" ]]; then
    c="$(cat "$battery/cycle_count" 2>/dev/null)"
    [[ "$c" =~ ^[0-9]+$ && "$c" -gt 0 ]] && cycles="$c"
  fi
  limit="$(get_limit)"
  info_line="Заряд: ${capacity}% · ${status}"
  health_line="Здоровье: ${health} · циклы: ${cycles}"
  if [[ "$limit" =~ ^[0-9]+$ ]]; then limit_line="Текущий лимит: ${limit}%"; else limit_line="Текущий лимит: ${limit}"; fi

  items=("$info_line" "$health_line" "$limit_line")
  actions=(info info info)

  # --- Живые показатели: расход всей системы + dGPU ---
  items+=("$(system_draw_info)")
  actions+=(info)
  items+=("$(gpu_info)")
  actions+=(info)

  # --- Режимы производительности ---
  # Если power-profiles-daemon активен — рисуем переключатель профилей.
  if [[ "$(systemctl is-active power-profiles-daemon 2>/dev/null)" == active ]] && command -v powerprofilesctl >/dev/null 2>&1 && [[ -x "$STATS" ]]; then
    while IFS=$'\t' read -r kind prof is_active label estimate; do
      [[ -n "$kind" ]] || continue
      if [[ "$kind" == "INFO" ]]; then
        items+=("Режим питания")
        actions+=(info)
        continue
      fi
      if [[ "$is_active" == 1 ]]; then marker='●'; else marker='○'; fi
      items+=("${marker} ${label}  ·  ${estimate}")
      actions+=("profile:${prof}")
    done < <("$STATS" menu 2>/dev/null)
    items+=("   «≈» — оценка пересчитана по другому режиму")
    items+=("   «?» — замеров пока нет")
    actions+=(info)
    actions+=(info)
  fi

  items+=('Установить лимит 60%' 'Установить лимит 80%' 'Установить лимит 100%')
  actions+=(limit60 limit80 limit100)
  if command -v asusctl >/dev/null 2>&1; then
    items+=('Разово зарядить до 100% (ASUS)')
    actions+=(oneshot)
  fi
  items+=('Закрыть')
  actions+=(close)

  choice="$(printf '%s\n' "${items[@]}" | rofi -dmenu -i -p 'Батарея' -l "${#items[@]}" -no-custom -format i)" || exit 0
  [[ "$choice" =~ ^[0-9]+$ ]] || exit 0
  index="$choice"
  (( index >= 0 && index < ${#actions[@]} )) || continue

  case "${actions[$index]}" in
    profile:*)
      prof="${actions[$index]#profile:}"
      if output="$(powerprofilesctl set "$prof" 2>&1)"; then
        eww update "power_profile=$prof" >/dev/null 2>&1 || true
      else
        show_error "Не удалось включить режим ${prof}:\n$output"
      fi
      ;;
    limit60) set_limit 60 || true ;;
    limit80) set_limit 80 || true ;;
    limit100) set_limit 100 || true ;;
    oneshot)
      output="$(asusctl battery oneshot 2>&1)"; status_code=$?
      (( status_code == 0 )) || show_error "Не удалось запустить разовую зарядку:\n$output"
      ;;
    close) exit 0 ;;
    info) ;;
  esac
done
