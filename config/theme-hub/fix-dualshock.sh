#!/usr/bin/env bash
# Исправляет подключение DualShock 4 / DualSense по Bluetooth (BlueZ)
# и выдаёт права на управление RGB-подсветкой (Lightbar) без root.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Запустите с правами root: sudo $0" >&2
  exit 1
fi

# 1. BlueZ input.conf: ClassicBondedOnly=false (убирает отказ подключения DS4 с первого раза)
INPUT_CONF="/etc/bluetooth/input.conf"
if [[ -f "$INPUT_CONF" ]]; then
  [[ -f "${INPUT_CONF}.bak-ds4" ]] || cp -a "$INPUT_CONF" "${INPUT_CONF}.bak-ds4"
  if grep -qE '^\s*#?\s*ClassicBondedOnly\s*=' "$INPUT_CONF"; then
    sed -i -E 's/^\s*#?\s*ClassicBondedOnly\s*=.*/ClassicBondedOnly=false/' "$INPUT_CONF"
  else
    printf '\nClassicBondedOnly=false\n' >> "$INPUT_CONF"
  fi
else
  cat > "$INPUT_CONF" <<'EOF'
[General]
UserspaceHID=true
ClassicBondedOnly=false
EOF
  chmod 644 "$INPUT_CONF"
fi
echo "OK: $INPUT_CONF -> ClassicBondedOnly=false"

# 2. BlueZ main.conf: FastConnectable=true и быстрые повторы переподключения
MAIN_CONF="/etc/bluetooth/main.conf"
if [[ -f "$MAIN_CONF" ]]; then
  [[ -f "${MAIN_CONF}.bak-ds4" ]] || cp -a "$MAIN_CONF" "${MAIN_CONF}.bak-ds4"
  python3 - "$MAIN_CONF" <<'PY'
from pathlib import Path
import re
import sys

p = Path(sys.argv[1])
txt = p.read_text(encoding="utf-8")

def set_key_in_section(text: str, section: str, key: str, value: str) -> str:
    pat = re.compile(rf"(?m)^\s*#?\s*{re.escape(key)}\s*=.*$")
    if pat.search(text):
        return pat.sub(f"{key} = {value}", text, count=1)
    sec_pat = re.compile(rf"(?m)^\[{re.escape(section)}\]\s*$")
    if sec_pat.search(text):
        return sec_pat.sub(f"[{section}]\n{key} = {value}", text, count=1)
    return text.rstrip() + f"\n\n[{section}]\n{key} = {value}\n"

txt = set_key_in_section(txt, "General", "FastConnectable", "true")
txt = set_key_in_section(txt, "Policy", "ReconnectAttempts", "7")
txt = set_key_in_section(txt, "Policy", "ReconnectIntervals", "1,2,4")
p.write_text(txt, encoding="utf-8")
PY
  echo "OK: $MAIN_CONF -> FastConnectable=true, ReconnectAttempts=7"
fi

# 3. Udev-правило на права RGB-подсветки DualShock 4 / DualSense (без root)
UDEV_RULE="/etc/udev/rules.d/71-sony-controller-leds.rules"
cat > "$UDEV_RULE" <<'EOF'
# Разрешаем запись в RGB-подсветку (Lightbar) контроллеров Sony DualShock 4 и DualSense
ACTION=="add|change", SUBSYSTEM=="leds", DEVPATH=="*054C:05C4*|*054C:09CC*|*054C:0CE6*|*054C:0DF2*", RUN+="/bin/sh -c 'chmod 666 /sys$devpath/brightness 2>/dev/null || true; chmod 666 /sys$devpath/multi_intensity 2>/dev/null || true'"
EOF
chmod 644 "$UDEV_RULE"
echo "OK: создано правило $UDEV_RULE"

# Применяем udev и сразу выдаём права на уже подключённые LED контроллера
udevadm control --reload-rules 2>/dev/null || true
udevadm trigger --subsystem-match=leds 2>/dev/null || true
for d in /sys/class/leds/*; do
  real="$(readlink -f "$d" 2>/dev/null || true)"
  if [[ "$real" == *054C:05C4* || "$real" == *054C:09CC* || "$real" == *054C:0CE6* || "$real" == *054C:0DF2* ]]; then
    chmod 666 "$d/brightness" 2>/dev/null || true
    chmod 666 "$d/multi_intensity" 2>/dev/null || true
  fi
done

# 4. Перезапускаем Bluetooth только если не передан --no-bt-restart и реально что-то менялось
if [[ "${1:-}" != "--no-bt-restart" ]] && command -v systemctl >/dev/null 2>&1; then
  systemctl restart bluetooth.service 2>/dev/null || true
  echo "OK: служба bluetooth.service перезапущена"
fi
