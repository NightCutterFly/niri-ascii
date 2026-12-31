#!/usr/bin/env bash
# Патчит /usr/local/bin/gpu-power-state.sh для поддержки /etc/gpu-power-policy.conf:
#   MODE=auto | force-off | force-on
#   TDP_WATTS=<число Вт, 0 = по умолчанию>
# Безопасно и идемпотентно: создаёт резервную копию .bak-pre-policy.
set -euo pipefail

if [[ $EUID -eq 0 ]]; then
  TARGET="/usr/local/bin/gpu-power-state.sh"
  POLICY_CONF="/etc/gpu-power-policy.conf"
  SHARE_DIR="/usr/local/share/niri-ascii"
  PM_CONF="/etc/modprobe.d/nvidia-pm.conf"
  SYSTEMD_DIR="/etc/systemd/system"
  UDEV_DIR="/etc/udev/rules.d"
elif [[ "${GPU_POLICY_SKIP_ROOT_CHECK:-0}" == "1" ]]; then
  TARGET="${GPU_POLICY_TARGET:-/usr/local/bin/gpu-power-state.sh}"
  POLICY_CONF="${GPU_POLICY_CONF:-/etc/gpu-power-policy.conf}"
  SHARE_DIR="${GPU_POLICY_SHARE_DIR:-/usr/local/share/niri-ascii}"
  PM_CONF="${GPU_POLICY_PM_CONF:-/etc/modprobe.d/nvidia-pm.conf}"
  SYSTEMD_DIR="${GPU_POLICY_SYSTEMD_DIR:-/etc/systemd/system}"
  UDEV_DIR="${GPU_POLICY_UDEV_DIR:-/etc/udev/rules.d}"
else
  echo "Запустите скрипт с правами root: sudo $0" >&2
  exit 1
fi

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ $EUID -eq 0 ]]; then
  python3 - "$SRC_DIR" <<'PY'
import os
from pathlib import Path
import stat
import sys

src_dir = Path(sys.argv[1])
def check_path(p: Path, expect_dir: bool = False) -> None:
    st = os.lstat(p)
    if expect_dir and not stat.S_ISDIR(st.st_mode):
        raise SystemExit(f"Ошибка безопасности: {p} не является каталогом")
    if not expect_dir and not stat.S_ISREG(st.st_mode):
        raise SystemExit(f"Ошибка безопасности: {p} не является обычным файлом (симлинки запрещены)")
    if st.st_uid != 0 or (st.st_mode & 0o022) != 0:
        raise SystemExit(
            f"Ошибка безопасности: {p} должен принадлежать root и не быть доступен на запись группе/остальным "
            "(запустите sudo ./install-system-helpers.sh)"
        )

check_path(src_dir, expect_dir=True)
for fn in ("gpu-power-state.sh", "gpu_handles.py"):
    cand = src_dir / fn
    if cand.exists() or cand.is_symlink():
        check_path(cand, expect_dir=False)
PY
fi
if [[ -f "$SRC_DIR/gpu_handles.py" ]]; then
  install -d -m 0755 "$SHARE_DIR"
  install -m 0755 "$SRC_DIR/gpu_handles.py" "$SHARE_DIR/gpu_handles.py"
fi
if [[ -f "$TARGET" && ! -f "${TARGET}.bak-pre-policy" ]]; then
  cp -a "$TARGET" "${TARGET}.bak-pre-policy"
fi

if [[ -f "$SRC_DIR/gpu-power-state.sh" ]]; then
  install -d -m 0755 "$(dirname "$TARGET")"
  install -m 0755 "$SRC_DIR/gpu-power-state.sh" "$TARGET"
  echo "OK: установлен/обновлён $TARGET из $SRC_DIR/gpu-power-state.sh"
elif [[ ! -f "$TARGET" ]]; then
  echo "Ошибка: исходный скрипт $SRC_DIR/gpu-power-state.sh не найден, установка $TARGET невозможна." >&2
  exit 1
fi

if [[ ! -f "${TARGET}.bak-pre-policy" ]]; then
  cp -a "$TARGET" "${TARGET}.bak-pre-policy"
fi

python3 - "$TARGET" <<'PY'
from pathlib import Path
import re
import sys

p = Path(sys.argv[1])
txt = p.read_text(encoding="utf-8")

# 1. Добавляем POLICY_CONF и read_policy() после HOLDERS_FILE
policy_block = r'''POLICY_CONF="${GPU_POWER_POLICY_CONF:-/etc/gpu-power-policy.conf}"
POLICY_MODE="auto"
POLICY_TDP=0

read_policy() {
  POLICY_MODE="auto"
  POLICY_TDP=0
  [[ -r "$POLICY_CONF" ]] || return 0
  local k v
  while IFS='=' read -r k v; do
    k="${k// /}"
    v="${v// /}"
    v="${v//\"/}"
    case "$k" in
      MODE)
        [[ "$v" == auto || "$v" == force-off || "$v" == force-on ]] && POLICY_MODE="$v"
        ;;
      TDP_WATTS)
        [[ "$v" =~ ^[0-9]+$ ]] && POLICY_TDP="$v"
        ;;
    esac
  done < "$POLICY_CONF"
}
'''

if "POLICY_CONF=" not in txt:
    txt = txt.replace(
        'HOLDERS_FILE="$RUN_DIR/gpu-power.holders"\n',
        'HOLDERS_FILE="$RUN_DIR/gpu-power.holders"\n' + policy_block,
        1,
    )

# 2. Обновляем set_power_limit(), чтобы уважать TDP_WATTS из /etc/gpu-power-policy.conf
new_set_pl = '''set_power_limit() {         # лимит мощности GPU (уважает TDP_WATTS из /etc/gpu-power-policy.conf)
  read_policy
  command -v nvidia-smi >/dev/null 2>&1 || return 0
  local min max cur target last_pl
  min="$(nvidia-smi -i 0 --query-gpu=power.min_limit --format=csv,noheader,nounits 2>/dev/null | awk '{print int($1)}')"
  max="$(nvidia-smi -i 0 --query-gpu=power.max_limit --format=csv,noheader,nounits 2>/dev/null | awk '{print int($1)}')"
  [[ "$max" =~ ^[0-9]+$ ]] && (( max > 0 )) || return 1
  [[ "$min" =~ ^[0-9]+$ ]] && (( min >= 25 )) || min=35
  if (( POLICY_TDP > 0 )); then
    target="$POLICY_TDP"
    (( target < min )) && target="$min"
    (( target > max )) && target="$max"
  else
    target="$max"
  fi
  last_pl="$(cat "$PL_FLAG" 2>/dev/null || true)"
  [[ -e "$PL_FLAG" && "$last_pl" == "$target" ]] && return 0
  cur="$(nvidia-smi -i 0 --query-gpu=enforced.power.limit --format=csv,noheader,nounits 2>/dev/null | awk '{print int($1)}')"
  [[ "$cur" =~ ^[0-9]+$ ]] || cur="$(nvidia-smi -i 0 --query-gpu=power.limit --format=csv,noheader,nounits 2>/dev/null | awk '{print int($1)}')"
  if [[ "$cur" != "$target" ]]; then
    nvidia-smi -i 0 -pl "$target" >/dev/null 2>&1 && log "лимит мощности GPU -> ${target} Вт"
  fi
  printf '%s' "$target" > "$PL_FLAG" 2>/dev/null
  return 0
}'''

txt, n_pl = re.subn(
    r"set_power_limit\(\)\s*\{.*?\n\}",
    new_set_pl,
    txt,
    count=1,
    flags=re.DOTALL,
)
if n_pl == 0:
    raise SystemExit("Не найдена функция set_power_limit() в " + str(p))

# 3. Обновляем apply_profile(), чтобы в режиме force-off не форсировать шумный performance от сети
old_prof_line = '  if [[ "$cur" == 1 ]]; then prof=performance; else prof=power-saver; fi'
new_prof_line = '  read_policy\n  if [[ "$cur" == 1 ]]; then\n    if [[ "$POLICY_MODE" == "force-off" ]]; then prof=balanced; else prof=performance; fi\n  else\n    prof=power-saver\n  fi'
if old_prof_line in txt:
    txt = txt.replace(old_prof_line, new_prof_line, 1)

# 4. Обновляем do_auto(), чтобы уважать MODE=force-off / force-on / auto
new_do_auto = '''do_auto() {
  local ac i settled=0 want
  read_policy
  ac="$(ac_online)" || return 0           # нет данных о питании — ничего не делаем
  apply_profile

  for (( i = 1; i <= RETRIES; i++ )); do
    read_policy
    ac="$(ac_online)" || return 0         # питание могло смениться, пока ждали
    case "$POLICY_MODE" in
      force-off) want=absent ;;
      force-on)  want=ready ;;
      *)         [[ "$ac" == 1 ]] && want=ready || want=absent ;;
    esac
    if [[ "$want" == ready ]]; then
      if [[ "$(gpu_state)" == ready ]]; then
        set_power_limit
        clear_holders_note
        break
      fi
      if [[ -z "$SYSROOT" && $settled -eq 0 ]]; then
        udevadm settle --timeout=2 >/dev/null 2>&1
        settled=1
        [[ "$(gpu_state)" == ready ]] && { set_power_limit; clear_holders_note; break; }
      fi
      wake_gpu && break
    else
      [[ "$(gpu_state)" == absent ]] && { clear_holders_note; break; }
      if [[ -z "$SYSROOT" && $settled -eq 0 ]]; then
        udevadm settle --timeout=2 >/dev/null 2>&1
        settled=1
        [[ "$(gpu_state)" == absent ]] && { clear_holders_note; break; }
      fi
      sleep_gpu && break
    fi
    (( i < RETRIES )) && sleep "$RETRY_DELAY"
  done
  return 0
}'''

txt, n_auto = re.subn(
    r"do_auto\(\)\s*\{.*?\n\}",
    new_do_auto,
    txt,
    count=1,
    flags=re.DOTALL,
)
if n_auto == 0:
    raise SystemExit("Не найдена функция do_auto() в " + str(p))

# 5. Добавляем вывод политики в do_status()
if 'политика dGPU:' not in txt:
    txt = txt.replace(
        '  echo "питание:           $ac"\n',
        '  read_policy\n  echo "питание:           $ac"\n  echo "политика dGPU:     $POLICY_MODE  (TDP: $( (( POLICY_TDP > 0 )) && echo "${POLICY_TDP} Вт" || echo "по умолчанию"))"\n',
        1,
    )

p.write_text(txt, encoding="utf-8")
PY

chmod 755 "$TARGET"
bash -n "$TARGET"

if [[ ! -f "$POLICY_CONF" ]]; then
  install -d -m 0755 "$(dirname "$POLICY_CONF")"
  cat > "$POLICY_CONF" <<'EOF'
# Управляется из Theme Hub -> Видеокарта (dGPU)
MODE=auto
TDP_WATTS=0
EOF
  chmod 644 "$POLICY_CONF"
fi

echo "OK: $TARGET обновлён и теперь учитывает $POLICY_CONF (MODE + TDP_WATTS)."

# Включаем сохранение VRAM NVIDIA при сне/гибернации (предотвращает Xid 31 / Xid 154 после выхода из сна)
install -d -m 0755 "$(dirname "$PM_CONF")"
if [[ -f "$PM_CONF" ]]; then
  if grep -q 'NVreg_PreserveVideoMemoryAllocations=0' "$PM_CONF"; then
    sed -i 's/NVreg_PreserveVideoMemoryAllocations=0/NVreg_PreserveVideoMemoryAllocations=1/g' "$PM_CONF"
    echo "OK: $PM_CONF обновлён (NVreg_PreserveVideoMemoryAllocations=1)."
  elif ! grep -q 'NVreg_PreserveVideoMemoryAllocations=' "$PM_CONF"; then
    echo 'options nvidia NVreg_PreserveVideoMemoryAllocations=1' >> "$PM_CONF"
    echo "OK: в $PM_CONF добавлен NVreg_PreserveVideoMemoryAllocations=1."
  fi
else
  cat > "$PM_CONF" <<'EOF'
options nvidia NVreg_DynamicPowerManagement=0x02 NVreg_PreserveVideoMemoryAllocations=1
EOF
  chmod 644 "$PM_CONF"
  echo "OK: создан $PM_CONF (NVreg_PreserveVideoMemoryAllocations=1)."
fi

# Устанавливаем универсальные systemd-юниты и udev-правило для авто-переключения dGPU
# (ATTR{type}=="Mains" работает на Lenovo AC/AC0/ADP0/ADP1/ACAD, ASUS, Dell, HP и игнорирует USB-C ucsi-source-psy)
install -d -m 0755 "$SYSTEMD_DIR" "$UDEV_DIR"

cat > "$SYSTEMD_DIR/gpu-power-apply.service" <<'EOF'
[Unit]
Description=Power source policy: dGPU on AC / off on battery, power profile
After=systemd-udevd.service systemd-modules-load.service
Before=display-manager.service sleep.target shutdown.target
Conflicts=sleep.target shutdown.target
StartLimitIntervalSec=0

[Service]
Type=oneshot
ExecStart=/usr/local/bin/gpu-power-state.sh auto
TimeoutStartSec=300

[Install]
WantedBy=multi-user.target
EOF
chmod 644 "$SYSTEMD_DIR/gpu-power-apply.service"

cat > "$SYSTEMD_DIR/gpu-power-apply.timer" <<'EOF'
[Unit]
Description=Periodically reconcile dGPU power state (self-healing)

[Timer]
OnBootSec=10
OnUnitInactiveSec=30
AccuracySec=2s

[Install]
WantedBy=timers.target
EOF
chmod 644 "$SYSTEMD_DIR/gpu-power-apply.timer"

cat > "$UDEV_DIR/99-gpu-power.rules" <<'EOF'
# Любое изменение состояния сетевого адаптера (Mains: AC/AC0/ADP0/ADP1/ACAD) -> применить политику питания.
# Решение принимает gpu-power-state.sh по ФАКТИЧЕСКОМУ состоянию питания, игнорируя USB-C ucsi-source-psy.
SUBSYSTEM=="power_supply", ATTR{type}=="Mains", ACTION=="add|change", RUN+="/usr/bin/systemctl --no-block start gpu-power-apply.service"
EOF
chmod 644 "$UDEV_DIR/99-gpu-power.rules"
echo "OK: установлены $SYSTEMD_DIR/gpu-power-apply.{service,timer} и $UDEV_DIR/99-gpu-power.rules"

if [[ "${GPU_POLICY_SKIP_SYSTEMCTL:-0}" != "1" ]] && command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload >/dev/null 2>&1 || true
  systemctl enable gpu-power-apply.service gpu-power-apply.timer >/dev/null 2>&1 && echo "OK: включены gpu-power-apply.service и gpu-power-apply.timer" || true
  systemctl start gpu-power-apply.timer >/dev/null 2>&1 || true
  if command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules >/dev/null 2>&1 || true
  fi
  for svc in nvidia-suspend.service nvidia-hibernate.service nvidia-resume.service; do
    unit_out="$(systemctl list-unit-files "$svc" --no-legend 2>/dev/null || true)"
    if grep -q "$svc" <<< "$unit_out"; then
      systemctl enable "$svc" >/dev/null 2>&1 && echo "OK: включена служба $svc" || true
    fi
  done
fi

