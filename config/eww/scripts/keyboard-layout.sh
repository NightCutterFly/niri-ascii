#!/usr/bin/env bash
# Раскладка клавиатуры — короткий код (RU/EN/...).
#
#   keyboard-layout.sh        — текущая раскладка
#   keyboard-layout.sh next   — следующая по кругу
#
# Второй режим нужен, чтобы иконка в панели менялась мгновенно:
# композитор применяет переключение не сразу, а ждать его приходилось
# бы ~70 мс. Теперь сначала обновляем иконку сами, а переключение
# идёт параллельно.
#
# Раньше здесь был python3 (парсинг JSON): ~22 мс каждые 1 с.
# Теперь — niri + sed: ~11 мс, а обновление приходит мгновенно от watch.sh.
set -u

map_name() {
  local low=" ${1,,} "
  case "$low" in
    *russian*|*" ru "*)       echo "RU" ;;
    *belarus*|*" by "*)       echo "BY" ;;
    *ukrain*|*" ua "*)        echo "UA" ;;
    *english*|*american*|*" us "*|*" (us)"*|*" gb "*|*" (gb)"*|*" uk "*|*" (uk)"*) echo "EN" ;;
    *kazakh*|*" kz "*)        echo "KZ" ;;
    *german*|*" de "*)        echo "DE" ;;
    *french*|*" fr "*)        echo "FR" ;;
    *spanish*|*" es "*)       echo "ES" ;;
    *) echo "${1:0:2}" | tr '[:lower:]' '[:upper:]' ;;
  esac
}

json="$(niri msg -j keyboard-layouts 2>/dev/null)"
if [[ -z "$json" ]]; then
  echo "--"
  exit 0
fi

idx="$(sed -n 's/.*"current_idx"[[:space:]]*:[[:space:]]*\([0-9]\+\).*/\1/p' <<<"$json")"
[[ -n "$idx" ]] || idx=0
names_raw="$(sed -n 's/.*"names"[[:space:]]*:[[:space:]]*\[\(.*\)\].*/\1/p' <<<"$json")"

mapfile -t names < <(printf '%s\n' "$names_raw" \
  | sed 's/^"//; s/"$//; s/","/\n/g' | sed '/^$/d')

total=${#names[@]}
if (( total == 0 )); then
  echo "--"
  exit 0
fi

if [[ "${1:-}" == "next" ]]; then
  idx=$(( (idx + 1) % total ))
fi

name="${names[$idx]}"
[[ -n "$name" ]] || { echo "--"; exit 0; }
map_name "$name"
