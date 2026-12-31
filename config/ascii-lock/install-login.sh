#!/usr/bin/env bash
# Экспериментальный установщик ASCII-экрана входа в систему (greetd + Niri Wayland Greeter)
# с предупреждением, подтверждением, однократным снимком состояния (state manifest),
# автоматическим откатом при ошибке установки и идемпотентным --restore.
#
# Использование:
#   sudo ~/.config/ascii-lock/install-login.sh [--yes]             # установить / обновить ASCII Greetd
#   sudo ~/.config/ascii-lock/install-login.sh --restore           # безопасно вернуть исходный DM и конфиги
#   sudo ~/.config/ascii-lock/install-login.sh --restore-dm UNIT   # ручной откат (sddm.service / gdm.service / none)
set -euo pipefail

RESTORE_DIR="${ASCII_LOGIN_RESTORE_DIR:-/var/lib/ascii-lock/restore}"
MANIFEST="$RESTORE_DIR/manifest.env"
FILES_DIR="$RESTORE_DIR/files"
ETC_GREETD="${ASCII_LOGIN_ETC_GREETD:-/etc/greetd}"
POLKIT_DIR="${ASCII_LOGIN_POLKIT_DIR:-/etc/polkit-1/rules.d}"
BIN_DIR="${ASCII_LOGIN_BIN_DIR:-/usr/local/bin}"
SHARE_DIR="${ASCII_LOGIN_SHARE_DIR:-/usr/local/share/ascii-lock}"
CACHE_DIR="${ASCII_LOGIN_CACHE_DIR:-/var/cache/ascii-lock}"
KNOWN_DMS=(sddm.service gdm.service lightdm.service ly.service ly@tty1.service ly@tty2.service lxdm.service greetd.service)

ASSUME_YES=0
ACTION="install"
RESTORE_DM_ARG=""

usage() {
  cat <<EOF
Использование:
  sudo $0 [--yes]                  Установить / обновить экспериментальный ASCII Greetd
  sudo $0 --restore                Восстановить исходный Display Manager и конфиги из снимка
  sudo $0 --restore-dm <unit|none> Явно переключить Display Manager (sddm.service, gdm.service, lightdm.service, ly.service, none)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --yes|-y)
      ASSUME_YES=1
      shift
      ;;
    --restore|--restore-sddm)
      ACTION="restore"
      shift
      ;;
    --restore-dm)
      ACTION="restore-dm"
      RESTORE_DM_ARG="${2:-}"
      shift 2 || { echo "Ошибка: укажите юнит после --restore-dm" >&2; exit 2; }
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Неизвестный аргумент: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ "${ASCII_LOGIN_TEST_MODE:-0}" != "1" && "${EUID:-$(id -u)}" -ne 0 ]]; then
  echo "Запустите скрипт с sudo:" >&2
  echo "  sudo $0 $*" >&2
  exit 1
fi

atomic_write_file() {
  local dst="$1" mode="$2"
  local dir tmp
  dir="$(dirname "$dst")"
  install -d -m 0755 "$dir"
  tmp="$(mktemp "$dir/.tmp.XXXXXX")"
  cat > "$tmp"
  chmod "$mode" "$tmp"
  mv -f "$tmp" "$dst"
}

restore_one_file() {
  local existed="$1" rel="$2" dst="$3"
  if [[ "$existed" == "1" ]]; then
    if [[ -e "$FILES_DIR/$rel" || -L "$FILES_DIR/$rel" ]]; then
      install -d -m 0755 "$(dirname "$dst")"
      cp -a "$FILES_DIR/$rel" "$dst"
    else
      echo "Предупреждение: резервная копия $FILES_DIR/$rel не найдена, пропускаю $dst" >&2
    fi
  else
    rm -f "$dst"
  fi
}

do_restore_dm_explicit() {
  local dm="$1"
  if [[ -z "$dm" ]]; then
    echo "Укажите Display Manager: --restore-dm <sddm.service|gdm.service|lightdm.service|ly.service|none>" >&2
    exit 2
  fi
  systemctl disable greetd.service 2>/dev/null || true
  if [[ "$dm" != "none" ]]; then
    local unit_out
    unit_out="$(systemctl list-unit-files "$dm" --no-legend 2>/dev/null || true)"
    if ! grep -q "^${dm}[[:space:]]" <<< "$unit_out"; then
      echo "Ошибка: юнит $dm не найден в системе." >&2
      exit 1
    fi
    systemctl enable "$dm"
    echo "[ok] Включён $dm (применится при следующей перезагрузке)."
  else
    echo "[ok] greetd.service отключён (режим без Display Manager / TTY)."
  fi
}

restore_from_manifest() {
  local cleanup_manifest="${1:-1}"
  # shellcheck disable=SC1090
  source "$MANIFEST"

  restore_one_file "${EX_GREETD_CONFIG:-0}"    "etc/greetd/config.toml"                        "$ETC_GREETD/config.toml"
  restore_one_file "${EX_NIRI_GREETER_KDL:-0}" "etc/greetd/niri-greeter.kdl"                   "$ETC_GREETD/niri-greeter.kdl"
  restore_one_file "${EX_POLKIT_RULE:-0}"      "etc/polkit-1/rules.d/50-greeter-power.rules"   "$POLKIT_DIR/50-greeter-power.rules"
  restore_one_file "${EX_BIN_ASCII_LOCK:-0}"   "usr/local/bin/ascii-lock"                      "$BIN_DIR/ascii-lock"
  restore_one_file "${EX_BIN_GREETER_SESS:-0}" "usr/local/bin/niri-greeter-session"            "$BIN_DIR/niri-greeter-session"
  restore_one_file "${EX_BIN_QUIET_SESS:-0}"   "usr/local/bin/niri-quiet-session"              "$BIN_DIR/niri-quiet-session"

  if id greeter >/dev/null 2>&1; then
    [[ "${GREETER_ADDED_VIDEO:-0}" == "1" ]] && gpasswd -d greeter video >/dev/null 2>&1 || true
    [[ "${GREETER_ADDED_RENDER:-0}" == "1" ]] && gpasswd -d greeter render >/dev/null 2>&1 || true
  fi

  local had_greetd=0
  local u
  for u in ${PREV_DM_UNITS:-}; do
    [[ "$u" == "greetd.service" ]] && had_greetd=1
  done

  if (( had_greetd == 1 )); then
    systemctl enable greetd.service >/dev/null 2>&1 || true
    echo "[ok] Восстановлена исходная конфигурация greetd.service."
  else
    systemctl disable greetd.service 2>/dev/null || true
    if [[ "${PREV_DM_NONE:-0}" == "1" || -z "${PREV_DM_UNITS:-}" ]]; then
      echo "[ok] greetd.service отключён (восстановлен исходный режим без Display Manager)."
    else
      for u in ${PREV_DM_UNITS:-}; do
        local unit_out
        unit_out="$(systemctl list-unit-files "$u" --no-legend 2>/dev/null || true)"
        if grep -q "^${u}[[:space:]]" <<< "$unit_out"; then
          systemctl enable "$u"
          echo "[ok] Возвращён исходный Display Manager: $u"
        else
          echo "Предупреждение: исходный юнит $u отсутствует в системе (возможно, пакет был удалён)." >&2
        fi
      done
    fi
  fi

  if [[ "$cleanup_manifest" == "1" ]]; then
    rm -rf "$RESTORE_DIR"
  fi
}

do_restore() {
  if [[ ! -f "$MANIFEST" ]]; then
    echo "Ошибка: снимок исходного состояния ($MANIFEST) не найден." >&2
    echo "Скрипт не включает sddm.service вслепую, чтобы не сломать GDM/LightDM/Ly/TTY/Greetd." >&2
    echo "Для ручного выбора Display Manager выполните:" >&2
    echo "  sudo $0 --restore-dm <sddm.service|gdm.service|lightdm.service|ly.service|none>" >&2
    exit 1
  fi

  restore_from_manifest 1
  echo "[ok] Восстановление завершено (применится при следующей перезагрузке)."
  exit 0
}

case "$ACTION" in
  restore)
    do_restore
    ;;
  restore-dm)
    do_restore_dm_explicit "$RESTORE_DM_ARG"
    exit 0
    ;;
esac

detect_active_dms() {
  local dm
  local active=()
  for dm in "${KNOWN_DMS[@]}"; do
    if systemctl is-enabled "$dm" >/dev/null 2>&1; then
      active+=("$dm")
    fi
  done
  if (( ${#active[@]} == 0 )); then
    echo "none (TTY)"
  else
    echo "${active[*]}"
  fi
}

CURRENT_DM_DESC="$(detect_active_dms)"
echo "================================================================="
echo "  [ЭКСПЕРИМЕНТАЛЬНО] Установка системного экрана входа ASCII Greetd"
echo "================================================================="
echo "  Текущий Display Manager : $CURRENT_DM_DESC"
echo "  Будут изменены конфиги  : $ETC_GREETD/{config.toml,niri-greeter.kdl}"
echo "                            $POLKIT_DIR/50-greeter-power.rules"
echo "                            $BIN_DIR/{ascii-lock,niri-greeter-session,niri-quiet-session}"
echo "  Системная служба        : greetd.service (текущий DM будет отключён)"
echo "  Снимок для отката       : $RESTORE_DIR"
echo "  Команда отката          : sudo ~/.config/ascii-lock/install-login.sh --restore"
echo "  Изменения вступят в силу после перезагрузки."
echo "================================================================="

if [[ "$ASSUME_YES" -ne 1 ]]; then
  read -r -p "Продолжить установку экспериментального ASCII Greetd? [y/N]: " _ans || _ans="n"
  if [[ ! "$_ans" =~ ^[Yy]$ ]]; then
    echo "Отменено пользователем. Системный Display Manager не изменялся."
    exit 0
  fi
fi

TARGET_USER="${SUDO_USER:-$(awk -F: '$3>=1000 && $3<60000 {print $1; exit}' /etc/passwd)}"
USER_HOME="${ASCII_LOGIN_USER_HOME:-$(getent passwd "$TARGET_USER" | cut -d: -f6)}"
SRC_DIR="$USER_HOME/.config/ascii-lock"

SNAPSHOT_CREATED_THIS_RUN=0
CHANGES_STARTED=0
INSTALL_COMMITTED=0

on_install_exit() {
  local rc=$?
  if (( rc != 0 && INSTALL_COMMITTED == 0 )); then
    if (( CHANGES_STARTED == 1 )) && [[ -f "$MANIFEST" ]]; then
      echo "" >&2
      echo "Ошибка во время установки ASCII Greetd (код $rc) — выполняю автоматический откат..." >&2
      set +e
      restore_from_manifest "$SNAPSHOT_CREATED_THIS_RUN"
      echo "Откат завершён. Исходный Display Manager восстановлен." >&2
    elif (( SNAPSHOT_CREATED_THIS_RUN == 1 )); then
      rm -rf "$RESTORE_DIR" 2>/dev/null || true
    fi
  fi
}
trap on_install_exit EXIT

snapshot_if_needed() {
  if [[ -f "$MANIFEST" ]]; then
    echo "==> Исходный снимок состояния уже существует ($MANIFEST) — сохраняем его без изменений."
    return 0
  fi

  install -d -m 0700 "$RESTORE_DIR" "$FILES_DIR"

  local prev_dms=()
  local dm
  for dm in "${KNOWN_DMS[@]}"; do
    if systemctl is-enabled "$dm" >/dev/null 2>&1; then
      prev_dms+=("$dm")
    fi
  done
  local prev_dm_none=0
  [[ "${#prev_dms[@]}" -eq 0 ]] && prev_dm_none=1

  backup_one() {
    local src="$1" rel="$2"
    if [[ -e "$src" || -L "$src" ]]; then
      install -d -m 0755 "$FILES_DIR/$(dirname "$rel")"
      cp -a "$src" "$FILES_DIR/$rel"
      echo "1"
    else
      echo "0"
    fi
  }

  local ex_cfg ex_kdl ex_polkit ex_lock ex_gs ex_qs
  ex_cfg="$(backup_one "$ETC_GREETD/config.toml" "etc/greetd/config.toml")"
  ex_kdl="$(backup_one "$ETC_GREETD/niri-greeter.kdl" "etc/greetd/niri-greeter.kdl")"
  ex_polkit="$(backup_one "$POLKIT_DIR/50-greeter-power.rules" "etc/polkit-1/rules.d/50-greeter-power.rules")"
  ex_lock="$(backup_one "$BIN_DIR/ascii-lock" "usr/local/bin/ascii-lock")"
  ex_gs="$(backup_one "$BIN_DIR/niri-greeter-session" "usr/local/bin/niri-greeter-session")"
  ex_qs="$(backup_one "$BIN_DIR/niri-quiet-session" "usr/local/bin/niri-quiet-session")"

  local greeter_existed=0 added_video=0 added_render=0
  if id greeter >/dev/null 2>&1; then
    greeter_existed=1
    local g_groups
    g_groups=" $(id -nG greeter 2>/dev/null || true) "
    [[ "$g_groups" != *" video "* ]] && added_video=1
    [[ "$g_groups" != *" render "* ]] && added_render=1
  else
    added_video=1
    added_render=1
  fi

  atomic_write_file "$MANIFEST" 0600 <<EOF
MANIFEST_VERSION=1
CREATED_AT="$(date -Is)"
PREV_DM_UNITS="${prev_dms[*]}"
PREV_DM_NONE=${prev_dm_none}
EX_GREETD_CONFIG=${ex_cfg}
EX_NIRI_GREETER_KDL=${ex_kdl}
EX_POLKIT_RULE=${ex_polkit}
EX_BIN_ASCII_LOCK=${ex_lock}
EX_BIN_GREETER_SESS=${ex_gs}
EX_BIN_QUIET_SESS=${ex_qs}
GREETER_EXISTED=${greeter_existed}
GREETER_ADDED_VIDEO=${added_video}
GREETER_ADDED_RENDER=${added_render}
EOF
  SNAPSHOT_CREATED_THIS_RUN=1
  echo "==> Сохранён снимок исходного Display Manager ($MANIFEST)."
}

echo "==> 1/5 Создание снимка исходного состояния и проверка greetd..."
snapshot_if_needed
if ! command -v greetd >/dev/null 2>&1; then
  pacman -S --needed --noconfirm greetd
fi

echo "==> 2/5 Сборка и копирование движка ASCII-входа..."
install -d -m 0755 "$SHARE_DIR" "$BIN_DIR"
if [[ "${ASCII_LOGIN_TEST_MODE:-0}" != "1" ]]; then
  su - "$TARGET_USER" -c "'$SRC_DIR/build.sh'"
fi
if [[ ! -s "$SRC_DIR/ascii-lock" || ! -x "$SRC_DIR/ascii-lock" ]]; then
  echo "Ошибка: $SRC_DIR/ascii-lock не собран или не исполняем." >&2
  exit 1
fi
CHANGES_STARTED=1
install -m 0755 "$SRC_DIR/ascii-lock" "$BIN_DIR/ascii-lock"
if [[ -f "$SRC_DIR/ascii-lock.pam" && "${ASCII_LOGIN_TEST_MODE:-0}" != "1" ]]; then
  install -D -m 0644 -o root -g root "$SRC_DIR/ascii-lock.pam" /etc/pam.d/ascii-lock
fi

echo "==> 3/5 Синхронизация кэша анимаций и темы в $CACHE_DIR..."
if [[ "${ASCII_LOGIN_TEST_MODE:-0}" != "1" ]]; then
  install -d -m 0755 -o "$TARGET_USER" -g "$TARGET_USER" "$CACHE_DIR"
  if ! su - "$TARGET_USER" -c "python3 '$SRC_DIR/converter.py' --sync-greeter"; then
    echo "Предупреждение: не удалось синхронизировать кэш анимаций для greeter (экран входа будет использовать встроенный fallback)." >&2
  fi
  chmod 0755 "$CACHE_DIR"
  find "$CACHE_DIR" -maxdepth 1 -type f -exec chmod 0644 {} + 2>/dev/null || true
fi

echo "==> 4/5 Атомарная запись конфигов Greetd, обёрток сессий и Polkit..."
atomic_write_file "$BIN_DIR/niri-greeter-session" 0755 <<'SH'
#!/bin/sh
[ -t 1 ] && printf '\033[?25l\033[2J\033[H'
exec /usr/bin/niri --config /etc/greetd/niri-greeter.kdl >/dev/null 2>&1
SH

atomic_write_file "$BIN_DIR/niri-quiet-session" 0755 <<'SH'
#!/bin/sh
[ -t 1 ] && printf '\033[?25l\033[2J\033[H'
LOG="${XDG_RUNTIME_DIR:-/tmp}/niri-quiet-session-$(id -u).log"
exec >"$LOG" 2>&1

echo "=== $(date -Is) niri-quiet-session start: VT=${XDG_VTNR:-?} SID=${XDG_SESSION_ID:-?} ==="

if command -v systemctl >/dev/null 2>&1; then
  st="$(systemctl --user is-active niri.service 2>/dev/null || true)"
  if [ "$st" = "active" ] || [ "$st" = "activating" ] || [ "$st" = "deactivating" ] || pgrep -u "$(id -u)" -x niri-session >/dev/null 2>&1; then
    echo "Existing niri session detected (state=$st); stopping cleanly before starting greetd session..."
    systemctl --user stop niri.service 2>/dev/null || true
    i=0
    while [ "$i" -lt 60 ]; do
      st="$(systemctl --user is-active niri.service 2>/dev/null || true)"
      if [ "$st" != "active" ] && [ "$st" != "activating" ] && [ "$st" != "deactivating" ] && ! pgrep -u "$(id -u)" -x niri-session >/dev/null 2>&1; then
        break
      fi
      sleep 0.1
      i=$((i + 1))
    done
    systemctl --user reset-failed 2>/dev/null || true
  fi
fi

exec /usr/bin/niri-session
SH

atomic_write_file "$ETC_GREETD/niri-greeter.kdl" 0644 <<'KDL'
input {
    keyboard {
        xkb {
            layout "us,ru"
            options "grp:alt_shift_toggle"
        }
        numlock
    }
    touchpad {
        tap
        natural-scroll
    }
}

hotkey-overlay {
    skip-at-startup
}

cursor {
    hide-when-typing
    hide-after-inactive-ms 2500
}

animations {
    off
}

binds {
    Mod+Shift+E { quit skip-confirmation=true; }
}

spawn-sh-at-startup "/usr/local/bin/ascii-lock --greeter; niri msg action quit --skip-confirmation"
KDL

atomic_write_file "$ETC_GREETD/config.toml" 0644 <<'TOML'
[terminal]
vt = 1

[default_session]
command = "/usr/local/bin/niri-greeter-session"
user = "greeter"
TOML

atomic_write_file "$POLKIT_DIR/50-greeter-power.rules" 0644 <<'POLKIT'
polkit.addRule(function(action, subject) {
    if (subject.user == "greeter" && (
        action.id == "org.freedesktop.login1.reboot" ||
        action.id == "org.freedesktop.login1.reboot-multiple-sessions" ||
        action.id == "org.freedesktop.login1.power-off" ||
        action.id == "org.freedesktop.login1.power-off-multiple-sessions"
    )) {
        return polkit.Result.YES;
    }
});
POLKIT

echo "==> 5/5 Настройка групп greeter и переключение Display Manager..."
if [[ "${ASCII_LOGIN_TEST_MODE:-0}" != "1" ]] && ! id greeter >/dev/null 2>&1 && command -v systemd-sysusers >/dev/null 2>&1; then
  systemd-sysusers >/dev/null 2>&1 || true
fi
if id greeter >/dev/null 2>&1; then
  usermod -aG video,render greeter 2>/dev/null || true
fi
if [[ "${ASCII_LOGIN_TEST_MODE:-0}" != "1" && ! -r /etc/pam.d/ascii-lock ]]; then
  echo "Предупреждение: /etc/pam.d/ascii-lock отсутствует — вход по паролю может не работать (запустите sudo ./install-system-helpers.sh)." >&2
fi
rm -f /dev/shm/ascii-login-handoff.bin /dev/shm/ascii-login-handoff.bin.tmp 2>/dev/null || true

for dm in "${KNOWN_DMS[@]}"; do
  [[ "$dm" == "greetd.service" ]] && continue
  if systemctl is-enabled "$dm" >/dev/null 2>&1; then
    systemctl disable "$dm"
  fi
done
systemctl enable greetd.service

INSTALL_COMMITTED=1

echo ""
echo "[ГОТОВО] Экспериментальный ASCII-экран входа в Niri установлен и активирован!"
echo " - Изменения вступят в силу после перезагрузки."
echo " - Любые изменения видео, режима «Рандом» и темы в Theme Hub синхронизируются автоматически."
echo " - Для безопасного отката к исходному Display Manager: sudo ~/.config/ascii-lock/install-login.sh --restore"
