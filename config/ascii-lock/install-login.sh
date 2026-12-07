#!/usr/bin/env bash
# Установщик ASCII-экрана входа в систему (greetd + Niri Wayland Greeter).
# Использование:
#   sudo ~/.config/ascii-lock/install-login.sh            # включить ASCII-вход в Niri
#   sudo ~/.config/ascii-lock/install-login.sh --restore  # вернуть SDDM
set -euo pipefail

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  echo "Запустите скрипт с sudo:"
  echo "  sudo $0 $*"
  exit 1
fi

TARGET_USER="${SUDO_USER:-$(awk -F: '$3>=1000 && $3<60000 {print $1; exit}' /etc/passwd)}"
USER_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
SRC_DIR="$USER_HOME/.config/ascii-lock"
SHARE_DIR="/usr/local/share/ascii-lock"
CACHE_DIR="/var/cache/ascii-lock"

if [[ "${1:-}" == "--restore" || "${1:-}" == "--restore-sddm" ]]; then
  systemctl disable greetd.service 2>/dev/null || true
  systemctl enable sddm.service
  echo "[ok] Возвращён экран входа SDDM (применится при следующей перезагрузке)."
  exit 0
fi

echo "==> 1/4 Проверка и установка greetd..."
if ! command -v greetd >/dev/null 2>&1; then
  pacman -S --needed --noconfirm greetd
fi

echo "==> 2/4 Сборка и копирование движка ASCII-входа..."
install -d -m 0755 "$SHARE_DIR"
su - "$TARGET_USER" -c "'$SRC_DIR/build.sh'"
install -m 0755 "$SRC_DIR/ascii-lock" /usr/local/bin/ascii-lock

echo "==> 3/4 Синхронизация кэша анимаций и темы в $CACHE_DIR..."
install -d -m 0755 -o "$TARGET_USER" -g "$TARGET_USER" "$CACHE_DIR"
su - "$TARGET_USER" -c "python3 '$SRC_DIR/converter.py' --sync-greeter" || true
chmod 0755 "$CACHE_DIR"
chmod 0644 "$CACHE_DIR"/* 2>/dev/null || true

echo "==> 4/4 Настройка /etc/greetd/niri-greeter.kdl, обёрток сессий и /etc/greetd/config.toml..."
install -d -m 0755 /etc/greetd /usr/local/bin

cat > /usr/local/bin/niri-greeter-session <<'SH'
#!/bin/sh
[ -t 1 ] && printf '\033[?25l\033[2J\033[H'
exec /usr/bin/niri --config /etc/greetd/niri-greeter.kdl >/dev/null 2>&1
SH
chmod 0755 /usr/local/bin/niri-greeter-session

cat > /usr/local/bin/niri-quiet-session <<'SH'
#!/bin/sh
[ -t 1 ] && printf '\033[?25l\033[2J\033[H'
LOG="${XDG_RUNTIME_DIR:-/tmp}/niri-quiet-session-$(id -u).log"
exec >"$LOG" 2>&1

echo "=== $(date -Is) niri-quiet-session start: VT=${XDG_VTNR:-?} SID=${XDG_SESSION_ID:-?} ==="

# Если предыдущая сессия niri.service ещё активна или завершается (например, быстрый перезаход
# после «Выйти из Niri» или оставшаяся ручная сессия на другом TTY), корректно закрываем её
# и ждём полного выхода старого niri-session перед запуском новой сессии на VT1.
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
chmod 0755 /usr/local/bin/niri-quiet-session

cat > /etc/greetd/niri-greeter.kdl <<'KDL'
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

if [[ -f /etc/greetd/config.toml && ! -f /etc/greetd/config.toml.bak ]]; then
  cp -a /etc/greetd/config.toml /etc/greetd/config.toml.bak
fi

cat > /etc/greetd/config.toml <<'TOML'
[terminal]
vt = 1

[default_session]
command = "/usr/local/bin/niri-greeter-session"
user = "greeter"
TOML

# Даём пользователю greeter доступ к видеокарте (группа video/render) и право на перезагрузку/выключение
usermod -aG video,render greeter 2>/dev/null || true
install -d -m 0755 /etc/polkit-1/rules.d
cat > /etc/polkit-1/rules.d/50-greeter-power.rules <<'POLKIT'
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
chmod 0644 /etc/polkit-1/rules.d/50-greeter-power.rules
rm -f /dev/shm/ascii-login-handoff.bin /dev/shm/ascii-login-handoff.bin.tmp 2>/dev/null || true

for dm in sddm.service gdm.service lightdm.service ly.service ly@tty2.service lxdm.service; do
  systemctl disable "$dm" 2>/dev/null || true
done
systemctl enable greetd.service

echo ""
echo "[ГОТОВО] ASCII-экран входа в Niri успешно установлен и активирован!"
echo " - Любые изменения видео, режима «Рандом» и темы в Theme Hub синхронизируются автоматически."
echo " - При входе в систему ASCII-анимация входа плавно рассыпется прямо поверх рабочего стола Niri."
echo " - Для возврата SDDM в любой момент: sudo ~/.config/ascii-lock/install-login.sh --restore"
