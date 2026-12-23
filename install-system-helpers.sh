#!/usr/bin/env bash
# Устанавливает/обновляет системные привилегированные helper-скрипты Niri ASCII
# в root-owned каталог /usr/local/libexec/niri-ascii (root:root, 0755).
#
# Использование:
#   sudo ./install-system-helpers.sh          # установить или обновить все helper-ы
#   ./install-system-helpers.sh --check       # проверить актуальность (0 = актуально, 1 = нужно обновить)
set -euo pipefail

CHECK_ONLY=0
if [[ "${1:-}" == "--check" ]]; then
  CHECK_ONLY=1
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$REPO_DIR/config/theme-hub"

if [[ $EUID -eq 0 ]]; then
  DST="/usr/local/libexec/niri-ascii"
  XRAY_SYS_BIN="/usr/local/bin/xray-sub-update.py"
  PAM_DST="/etc/pam.d/ascii-lock"
  USE_ROOT_OWNER=1
elif [[ "$CHECK_ONLY" -eq 1 ]]; then
  DST="${NIRI_HELPERS_DST_DIR:-/usr/local/libexec/niri-ascii}"
  XRAY_SYS_BIN="${NIRI_HELPERS_XRAY_BIN:-/usr/local/bin/xray-sub-update.py}"
  if [[ -n "${NIRI_HELPERS_PAM_FILE:-}" ]]; then
    PAM_DST="$NIRI_HELPERS_PAM_FILE"
  elif [[ -n "${NIRI_HELPERS_DST_DIR:-}" ]]; then
    PAM_DST="$DST/ascii-lock.pam"
  else
    PAM_DST="/etc/pam.d/ascii-lock"
  fi
  USE_ROOT_OWNER=0
elif [[ "${NIRI_HELPERS_SKIP_ROOT_CHECK:-0}" == "1" ]]; then
  DST="${NIRI_HELPERS_DST_DIR:-}"
  if [[ -z "$DST" ]]; then
    echo "Ошибка: в тестовом режиме задайте NIRI_HELPERS_DST_DIR" >&2
    exit 1
  fi
  XRAY_SYS_BIN="${NIRI_HELPERS_XRAY_BIN:-$DST/mock-xray-sub-update.py}"
  PAM_DST="${NIRI_HELPERS_PAM_FILE:-$DST/ascii-lock.pam}"
  USE_ROOT_OWNER=0
else
  echo "Запустите с правами root: sudo $0" >&2
  exit 1
fi
PAM_SRC="$REPO_DIR/config/ascii-lock/ascii-lock.pam"

# Пары "исходный файл в config/theme-hub:целевое имя в $DST"
ITEMS=(
  "niri-ascii-helper.py:niri-ascii-helper"
  "gpu-policy-helper.sh:gpu-policy-helper.sh"
  "install-gpu-policy.sh:install-gpu-policy.sh"
  "gpu-power-state.sh:gpu-power-state.sh"
  "gpu_handles.py:gpu_handles.py"
  "install-vpn-helper.sh:install-vpn-helper.sh"
  "xray-sub-update.py:xray-sub-update.py"
  "fix-dualshock.sh:fix-dualshock.sh"
  "71-sony-controller-leds.rules:71-sony-controller-leds.rules"
)

for entry in "${ITEMS[@]}"; do
  src_name="${entry%%:*}"
  if [[ ! -f "$SRC_DIR/$src_name" ]]; then
    echo "Ошибка: отсутствует исходник $SRC_DIR/$src_name" >&2
    exit 1
  fi
done

if [[ "$CHECK_ONLY" -eq 1 ]]; then
  for entry in "${ITEMS[@]}"; do
    src_name="${entry%%:*}"
    dst_name="${entry##*:}"
    if [[ ! -f "$DST/$dst_name" ]] || ! cmp -s "$SRC_DIR/$src_name" "$DST/$dst_name"; then
      exit 1
    fi
  done
  if [[ -f "$PAM_SRC" ]] && { [[ ! -f "$PAM_DST" ]] || ! cmp -s "$PAM_SRC" "$PAM_DST"; }; then
    exit 1
  fi
  if [[ -f "$XRAY_SYS_BIN" ]] && ! cmp -s "$SRC_DIR/xray-sub-update.py" "$XRAY_SYS_BIN"; then
    exit 1
  fi
  exit 0
fi

if [[ "$USE_ROOT_OWNER" -eq 1 ]]; then
  install -d -m 0755 -o root -g root "$DST"
else
  install -d -m 0755 "$DST"
fi

for entry in "${ITEMS[@]}"; do
  src_name="${entry%%:*}"
  dst_name="${entry##*:}"
  fmode=0755
  [[ "$dst_name" == *.rules ]] && fmode=0644
  if [[ "$USE_ROOT_OWNER" -eq 1 ]]; then
    install -m "$fmode" -o root -g root "$SRC_DIR/$src_name" "$DST/$dst_name"
  else
    install -m "$fmode" "$SRC_DIR/$src_name" "$DST/$dst_name"
  fi
done

# Обновление уже установленных систем: синхронизируем /usr/local/bin/xray-sub-update.py из root-owned $DST
if [[ -f "$XRAY_SYS_BIN" ]]; then
  if [[ "$USE_ROOT_OWNER" -eq 1 ]]; then
    install -m 0755 -o root -g root "$DST/xray-sub-update.py" "$XRAY_SYS_BIN"
  else
    install -m 0755 "$DST/xray-sub-update.py" "$XRAY_SYS_BIN"
  fi
fi

# Устанавливаем собственный PAM-сервис для ascii-lock (без перебора других сервисов)
if [[ -f "$PAM_SRC" ]]; then
  if [[ "$USE_ROOT_OWNER" -eq 1 ]]; then
    install -D -m 0644 -o root -g root "$PAM_SRC" "$PAM_DST"
  else
    install -D -m 0644 "$PAM_SRC" "$PAM_DST"
  fi
fi

echo "OK: системные helper-ы установлены/обновлены в $DST"
