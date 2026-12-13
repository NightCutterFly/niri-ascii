#!/usr/bin/env bash
# Чистый helper для pkexec (без && в командной строке, чтобы polkit-gnome не ругался на Pango-разметку).
# Использование: pkexec ~/.config/theme-hub/gpu-policy-helper.sh <auto|force-on|force-off> [wake|sleep|auto]
set -euo pipefail

MODE="${1:-auto}"
ACTION="${2:-auto}"
CONF="/etc/gpu-power-policy.conf"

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

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -x /usr/local/bin/gpu-power-state.sh ]]; then
  /usr/local/bin/gpu-power-state.sh "$ACTION" || true
elif [[ -x "$SCRIPT_DIR/gpu-power-state.sh" ]]; then
  "$SCRIPT_DIR/gpu-power-state.sh" "$ACTION" || true
fi
