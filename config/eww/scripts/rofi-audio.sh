#!/usr/bin/env bash
# Меню вывода звука.
#
# Что было медленно и исправлено:
#   * после переключения устройства окно rofi закрывалось, а потоки
#     переносились по одному через pactl (по вызову на поток) — на это
#     уходили секунды. Теперь перенос ограничен по времени, а меню
#     остаётся открытым и само показывает новое устройство.
set -u

show_error() { rofi -e "$1"; }
if ! command -v wpctl >/dev/null 2>&1; then
  show_error 'Не найден wpctl. Нужны PipeWire и WirePlumber.'
  exit 1
fi
if ! command -v rofi >/dev/null 2>&1; then
  exit 1
fi

# Переносим уже играющие потоки на новое устройство, но не дольше
# полутора секунд: pactl на каждый поток — отдельный вызов.
move_streams() {
  command -v pactl >/dev/null 2>&1 || return 0
  local sink stream deadline
  sink="$(pactl get-default-sink 2>/dev/null || true)"
  [[ -n "$sink" ]] || return 0
  deadline=$((SECONDS + 2))
  while IFS= read -r stream; do
    [[ -n "$stream" ]] || continue
    pactl move-sink-input "$stream" "$sink" >/dev/null 2>&1 || true
    (( SECONDS > deadline )) && break
  done < <(pactl list short sink-inputs 2>/dev/null | awk '{print $1}')
}

while true; do
  status="$(wpctl status 2>&1)" || { show_error "Не удалось получить устройства PipeWire:\n$status"; exit 1; }
  ids=()
  labels=()
  items=('Переключить беззвучный режим')
  in_sinks=0
  while IFS= read -r line; do
    if [[ "$line" == *'Sinks:'* ]]; then in_sinks=1; continue; fi
    if [[ "$line" == *'Sources:'* ]] && (( in_sinks )); then in_sinks=0; fi
    (( in_sinks )) || continue
    if [[ "$line" =~ ([0-9]+)\.[[:space:]]+(.+)$ ]]; then
      id="${BASH_REMATCH[1]}"
      label="${BASH_REMATCH[2]}"
      label="${label%\ [vol:*}"
      prefix="${line%%"$id".*}"
      if [[ "$prefix" == *'*'* ]]; then
        items+=("Текущее · ${label}")
      else
        items+=("   ${label}")
      fi
      ids+=("$id")
      labels+=("$label")
    fi
  done <<< "$status"

  if ((${#ids[@]} == 0)); then
    show_error 'PipeWire не показал ни одного устройства вывода. Проверь: wpctl status'
    exit 1
  fi

  items+=('Закрыть')
  actions_close=$(( ${#ids[@]} + 1 ))

  choice="$(printf '%s\n' "${items[@]}" | rofi -dmenu -i -p 'Вывод звука' -l "${#items[@]}" -no-custom -format i)" || exit 0
  [[ "$choice" =~ ^[0-9]+$ ]] || exit 0
  index="$choice"

  if (( index == 0 )); then
    wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle >/dev/null 2>&1 \
      || show_error 'Не удалось переключить mute текущего устройства.'
    continue
  fi
  if (( index == actions_close )); then
    exit 0
  fi

  device_index=$((index - 1))
  (( device_index >= 0 && device_index < ${#ids[@]} )) || continue
  if ! wpctl set-default "${ids[$device_index]}" 2>/dev/null; then
    show_error "Не удалось выбрать устройство: ${labels[$device_index]}"
    continue
  fi
  move_streams
  # меню остаётся открытым — на следующей итерации покажет новое устройство
done
