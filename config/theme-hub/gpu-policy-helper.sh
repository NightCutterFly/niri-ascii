#!/usr/bin/env bash
# Чистый helper для pkexec (без && в командной строке, чтобы polkit-gnome не ругался на Pango-разметку).
# Использование: pkexec ~/.config/theme-hub/gpu-policy-helper.sh <auto|force-on|force-off> [wake|sleep|auto]
set -euo pipefail

MODE="${1:-auto}"
ACTION="${2:-auto}"
if [[ $EUID -eq 0 ]]; then
  CONF="/etc/gpu-power-policy.conf"
  BACKEND_SCRIPT="/usr/local/bin/gpu-power-state.sh"
else
  CONF="${GPU_POLICY_CONF:-/etc/gpu-power-policy.conf}"
  BACKEND_SCRIPT="${GPU_POWER_SCRIPT:-/usr/local/bin/gpu-power-state.sh}"
fi

case "$MODE" in
  auto|force-on|force-off) ;;
  *) echo "Неизвестный режим: $MODE" >&2; exit 2 ;;
esac

case "$ACTION" in
  wake|sleep|auto) ;;
  *) echo "Неизвестное действие: $ACTION" >&2; exit 2 ;;
esac

TDP=0
if [[ -r "$CONF" ]]; then
  TDP="$(awk -F= '/^TDP_WATTS=/{print $2; exit}' "$CONF" 2>/dev/null || echo 0)"
fi
[[ "$TDP" =~ ^[0-9]+$ ]] || TDP=0

cat > "$CONF" <<EOF
MODE=${MODE}
TDP_WATTS=${TDP}
EOF
chmod 644 "$CONF"

if [[ -x "$BACKEND_SCRIPT" ]]; then
  exec "$BACKEND_SCRIPT" "$ACTION"
else
  echo "Ошибка: GPU backend не установлен или не исполняем ($BACKEND_SCRIPT)." >&2
  exit 127
fi
