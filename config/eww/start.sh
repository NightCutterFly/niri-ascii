#!/usr/bin/env bash
# Запуск Eww: демон, панель и фоновые наблюдатели.
#
# Важно: НЕ запускать отдельно `eww daemon` и следом `eww open bar`.
# Запуск напрямую через `eww open bar` поднимает один демон и открывает панель
# внутри него атомарно, без гонки IPC.
# Также очищает зависший демон/наблюдателей от предыдущей сессии Niri (с мёртвым
# WAYLAND_DISPLAY / NIRI_SOCKET), чтобы после выхода и повторного входа панель
# стартовала за ~1 сек, а не ждала таймаут старого IPC-сокета.
set -u

CFG="$HOME/.config/eww"
if [[ -z "${NIRI_SOCKET:-}" || ! -S "${NIRI_SOCKET:-}" ]]; then
  _live_ns=""
  _live_ns_mtime=0
  for _cand in "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"/niri.*.sock; do
    [[ -S "$_cand" ]] || continue
    _m="$(stat -c '%Y' "$_cand" 2>/dev/null || echo 0)"
    if (( _m >= _live_ns_mtime )); then
      _live_ns_mtime="$_m"
      _live_ns="$_cand"
    fi
  done
  [[ -n "$_live_ns" ]] && export NIRI_SOCKET="$_live_ns"
fi
CUR_NS="${NIRI_SOCKET:-}"

# Защита от двух параллельных запусков из автозапуска Niri/xdg.
exec 9>"$HOME/.cache/eww-start.lock"
flock -n 9 || exit 0

pid_has_env() {
  local pid="$1" key="$2" want="$3"
  [[ -z "$want" || ! -r "/proc/$pid/environ" ]] && return 0
  tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null | grep -Fxq "${key}=${want}"
}

need_restart=0
eww_pids=()
while IFS= read -r p; do
  [[ -n "$p" ]] && eww_pids+=("$p")
done < <(pgrep -x eww 2>/dev/null || true)

if [[ "${#eww_pids[@]}" -eq 1 ]]; then
  if ! pid_has_env "${eww_pids[0]}" "NIRI_SOCKET" "$CUR_NS"; then
    need_restart=1
  elif ! timeout 1.5 eww ping >/dev/null 2>&1; then
    need_restart=1
  fi
else
  need_restart=1
fi

if [[ "$need_restart" -eq 0 ]]; then
  # Один живой демон в текущей Wayland-сессии: просто убеждаемся, что bar открыт.
  if ! timeout 2 eww active-windows 2>/dev/null | grep -qx "bar: bar"; then
    timeout 3 eww open bar >/dev/null 2>&1 </dev/null 9>&- || true
  fi
else
  # Убиваем старый/зависший eww и его старые сокеты из прошлой сессии
  if [[ "${#eww_pids[@]}" -gt 0 ]]; then
    pkill -x eww >/dev/null 2>&1 || true
    for _ in $(seq 1 20); do
      pgrep -x eww >/dev/null 2>&1 || break
      sleep 0.05
    done
    pkill -9 -x eww >/dev/null 2>&1 || true
  fi
  rm -f "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"/eww-server_* 2>/dev/null || true

  # Защита от краша eww ("second time provided was later than self") при сбитых системных часах
  # (например, dual-boot с Windows): сбрасываем mtime только у файлов, чья дата в будущем.
  _ts_ref="$(mktemp "${XDG_RUNTIME_DIR:-/tmp}/.eww-now.XXXXXX" 2>/dev/null || true)"
  if [[ -n "$_ts_ref" ]]; then
    find "$CFG" "$HOME/.cache/eww" -maxdepth 3 -newer "$_ts_ref" -exec touch -c -r "$_ts_ref" {} + 2>/dev/null || true
    rm -f "$_ts_ref"
  fi

  # Синхронизируем :monitor в windows.yuck с доступными экранами до старта eww
  # (если основной внешний монитор отключён, безопасно откатится на 0).
  python3 "$CFG/scripts/bar-fit.py" --sync-monitor-only >/dev/null 2>&1 || true

  # Один процесс: сам поднимет демон и откроет bar без IPC-гонки.
  # Важно: закрываем fd 9 (9>&-), иначе демон унаследует flock.
  timeout 5 eww open bar >/dev/null 2>&1 </dev/null 9>&- || true

  # Ждём готовности IPC-сервера (макс ~3 сек), чтобы наблюдатели ниже не слали update в пустоту.
  for _ in $(seq 1 30); do
    timeout 0.5 eww ping >/dev/null 2>&1 && break
    sleep 0.1
  done
fi

exec 9>&-

# Перезапускаем наблюдателей, если они остались от прошлой сессии с другим NIRI_SOCKET/WAYLAND_DISPLAY
ensure_watcher() {
  local pattern="$1" env_key="$2" env_val="$3"
  shift 3
  local alive_ok=0 p
  while IFS= read -r p; do
    [[ -z "$p" ]] && continue
    if pid_has_env "$p" "$env_key" "$env_val"; then
      alive_ok=1
    else
      kill "$p" 2>/dev/null || true
    fi
  done < <(pgrep -f "$pattern" 2>/dev/null || true)

  if [[ "$alive_ok" -eq 0 ]]; then
    setsid -f "$@" >/dev/null 2>&1 </dev/null
  fi
}

# Убиваем старых python-наблюдателей eww из прошлой сессии Niri (niri-workspaces / niri-layout)
for s in "niri-workspaces.py" "niri-layout.py"; do
  while IFS= read -r p; do
    [[ -n "$p" ]] && ! pid_has_env "$p" "NIRI_SOCKET" "$CUR_NS" && kill "$p" 2>/dev/null || true
  done < <(pgrep -f "$CFG/scripts/$s" 2>/dev/null || true)
done

ensure_watcher "$CFG/scripts/watch.sh" "NIRI_SOCKET" "$CUR_NS" "$CFG/scripts/watch.sh"
ensure_watcher "$CFG/scripts/mpris-watch.sh" "NIRI_SOCKET" "$CUR_NS" "$CFG/scripts/mpris-watch.sh"
ensure_watcher "$CFG/scripts/eq-watch.sh" "NIRI_SOCKET" "$CUR_NS" "$CFG/scripts/eq-watch.sh"
ensure_watcher "$CFG/scripts/power-mode.sh watch" "NIRI_SOCKET" "$CUR_NS" "$CFG/scripts/power-mode.sh" watch
ensure_watcher "$CFG/scripts/eww-watchdog.sh" "NIRI_SOCKET" "$CUR_NS" "$CFG/scripts/eww-watchdog.sh"

# Синхронизируем переменную ascii_mode, дату и телеметрию с активным макетом Theme Hub
_amode="off"
_ulang="ru"
[[ -r "$HOME/.cache/eww/ascii-mode" ]] && read -r _amode < "$HOME/.cache/eww/ascii-mode" 2>/dev/null || true
[[ -r "$HOME/.cache/eww/lang" ]] && read -r _ulang < "$HOME/.cache/eww/lang" 2>/dev/null || true
_upd_args=(
  "ascii_mode=$_amode"
  "ui_lang=$_ulang"
  "date_text=$("$CFG/scripts/bar-tick.sh" 2>/dev/null || true)"
  "sys_stats=$("$CFG/scripts/sys-stats.sh" 2>/dev/null || true)"
)
if [[ "$need_restart" -eq 1 ]]; then
  _sink_out="$(LC_ALL=C wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null || true)"
  if [[ -n "$_sink_out" ]]; then
    [[ "$_sink_out" == *"[MUTED]"* ]] && _upd_args+=("volume_muted=muted") || _upd_args+=("volume_muted=unmuted")
    _vol="$(LC_ALL=C awk '/Volume:/ {v=int($2*100+0.5); if(v<0)v=0; if(v>100)v=100; print v; exit}' <<<"$_sink_out")"
    [[ -n "$_vol" ]] && _upd_args+=("volume_level=$_vol")
  fi
  _src_out="$(LC_ALL=C wpctl get-volume @DEFAULT_AUDIO_SOURCE@ 2>/dev/null || true)"
  if [[ -n "$_src_out" ]]; then
    [[ "$_src_out" == *"[MUTED]"* ]] && _upd_args+=("mic_muted=muted") || _upd_args+=("mic_muted=unmuted")
  fi
  _bri="$("$CFG/scripts/brightness.sh" 2>/dev/null || true)"
  [[ "$_bri" =~ ^[0-9]+$ ]] && _upd_args+=("brightness_level=$_bri")
fi
timeout 1.5 eww update "${_upd_args[@]}" >/dev/null 2>&1 || true
python3 "$CFG/scripts/bar-fit.py" >/dev/null 2>&1 || true
python3 "$CFG/scripts/audio-streams.py" sync >/dev/null 2>&1 &

has_readable_input() {
  local ev
  for ev in /dev/input/event*; do
    [[ -r "$ev" ]] && return 0
  done
  return 1
}
if has_readable_input; then
  ensure_watcher "$CFG/scripts/esc-watch.py" "NIRI_SOCKET" "$CUR_NS" "$CFG/scripts/esc-watch.py"
fi
