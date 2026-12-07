#!/usr/bin/env bash
# Устанавливает умный синхронизатор Xray (/usr/local/bin/xray-sub-update.py):
#   - Доустанавливает пакет xray, если он ещё не установлен
#   - Создаёт /etc/xray и systemd-юниты xray-sub-update.{service,timer}, если их нет
#   - Бэкапит исходный /usr/local/bin/xray-sub-update.py.bak-orig
#   - Ставит обновлённый скрипт с защитой от фейковых узлов и проверкой HTTPS 204
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Запустите от root: sudo $0" >&2
  exit 1
fi

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SRC_DIR/xray-sub-update.py"
TARGET="/usr/local/bin/xray-sub-update.py"
ENV_FILE="/etc/xray/subscription.env"
SVC_FILE="/etc/systemd/system/xray-sub-update.service"
TMR_FILE="/etc/systemd/system/xray-sub-update.timer"

if [[ ! -f "$SRC" ]]; then
  echo "Не найден $SRC" >&2
  exit 1
fi

if [[ ! -x /usr/bin/xray ]] && command -v pacman >/dev/null 2>&1; then
  echo "Устанавливаю пакет xray..."
  pacman -S --needed --noconfirm xray
fi

mkdir -p /etc/xray
chmod 755 /etc/xray

if [[ -f "$TARGET" && ! -f "${TARGET}.bak-orig" ]]; then
  cp -a "$TARGET" "${TARGET}.bak-orig"
fi

# Страховка для чужих рабочих настроек: один раз сохраняем конфиг и env как были до установки
for f in /etc/xray/config.json /etc/xray/subscription.env /etc/xray/subscription.url; do
  if [[ -f "$f" && ! -f "${f}.bak-pre-helper" ]]; then
    cp -a "$f" "${f}.bak-pre-helper"
  fi
done

install -m 755 "$SRC" "$TARGET"
echo "OK: установлен $TARGET"

if [[ ! -f "$SVC_FILE" ]]; then
  cat > "$SVC_FILE" <<'EOF'
[Unit]
Description=Update Xray config from subscription URL
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/xray-sub-update.py
EOF
  chmod 644 "$SVC_FILE"
fi

if [[ ! -f "$TMR_FILE" ]]; then
  cat > "$TMR_FILE" <<'EOF'
[Unit]
Description=Periodically update Xray config from subscription URL

[Timer]
OnBootSec=45s
OnUnitActiveSec=4h
Persistent=true

[Install]
WantedBy=timers.target
EOF
  chmod 644 "$TMR_FILE"
fi

if command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload || true
fi

if [[ -f "$ENV_FILE" ]]; then
  grep -q '^SYNC_MODE=' "$ENV_FILE" || echo 'SYNC_MODE="adapt"' >> "$ENV_FILE"
  # Фрагментацию не навязываем: повторяем фактическое состояние текущего config.json (иначе
  # рабочий чужой сервер без fragment ломается после обновления).
  if ! grep -q '^KEEP_FRAGMENT=' "$ENV_FILE"; then
    if [[ -f /etc/xray/config.json ]] && grep -q '"fragment"' /etc/xray/config.json; then
      echo 'KEEP_FRAGMENT="1"' >> "$ENV_FILE"
    else
      echo 'KEEP_FRAGMENT="0"' >> "$ENV_FILE"
    fi
  fi
  grep -q '^AUTO_FAILOVER=' "$ENV_FILE" || echo 'AUTO_FAILOVER="1"' >> "$ENV_FILE"
  chmod 600 "$ENV_FILE"
fi

if [[ -f /etc/xray/subscription.url ]]; then
  "$TARGET" sync || true
  echo "OK: синхронизация и кэш узлов выполнены."
fi
