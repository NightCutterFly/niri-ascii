#!/usr/bin/env bash
# Универсальная запись экрана для Niri (wf-recorder).
#   screen-record.sh toggle [full|area]
#   screen-record.sh status
set -u

CONF="$HOME/.config/theme-hub/capture-state.json"
PIDFILE="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/niri-screenrec.pid"

if [[ "${1:-}" == "status" ]]; then
  if [[ -r "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE" 2>/dev/null)" 2>/dev/null; then
    echo "recording"
  else
    rm -f "$PIDFILE" 2>/dev/null || true
    echo "idle"
  fi
  exit 0
fi

# Если запись уже идёт — останавливаем и уведомляем
if [[ -r "$PIDFILE" ]]; then
  pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  rm -f "$PIDFILE"
  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    kill -INT "$pid" 2>/dev/null || true
    notify-send -a "Запись экрана" "Запись сохранена" "Файл сохранён в папку видеозаписей" 2>/dev/null || true
    exit 0
  fi
fi

if ! command -v wf-recorder >/dev/null 2>&1; then
  notify-send -u normal -a "Запись экрана" "Не установлен wf-recorder" "Откройте Центр настроек → Снимки и запись → Установить рекордер" 2>/dev/null || true
  exit 1
fi

OUT_DIR="$HOME/Видео/Screencasts"
FPS="60"
AUDIO_MODE="off"
if [[ -r "$CONF" ]]; then
  eval "$(python3 -c '
import json, os, shlex
p = os.path.expanduser("~/.config/theme-hub/capture-state.json")
try:
    d = json.load(open(p))
    print("OUT_DIR=" + shlex.quote(os.path.expanduser(d.get("video_dir", "~/Видео/Screencasts"))))
    print("FPS=" + shlex.quote(str(int(d.get("fps", 60)))))
    print("AUDIO_MODE=" + shlex.quote(str(d.get("audio", "off"))))
except Exception:
    pass
' 2>/dev/null)"
fi

mkdir -p "$OUT_DIR"
OUT_FILE="$OUT_DIR/Screencast_$(date '+%Y-%m-%d_%H-%M-%S').mp4"

ARGS=(-r "$FPS" -f "$OUT_FILE")
if [[ "${2:-full}" == "area" ]] && command -v slurp >/dev/null 2>&1; then
  GEOM="$(slurp 2>/dev/null || true)"
  [[ -z "$GEOM" ]] && exit 0
  ARGS+=(-g "$GEOM")
fi

if [[ "$AUDIO_MODE" == "system" ]]; then
  DEF_SINK="$(pactl get-default-sink 2>/dev/null || true)"
  [[ -n "$DEF_SINK" ]] && ARGS+=("--audio=${DEF_SINK}.monitor")
elif [[ "$AUDIO_MODE" == "mic" ]]; then
  DEF_SRC="$(pactl get-default-source 2>/dev/null || true)"
  [[ -n "$DEF_SRC" ]] && ARGS+=("--audio=$DEF_SRC")
fi

LOG_FILE="${XDG_RUNTIME_DIR:-/tmp}/wf-recorder-${UID}.log"
setsid -f wf-recorder "${ARGS[@]}" >"$LOG_FILE" 2>&1 </dev/null &
sleep 0.25
rec_pid="$(pgrep -u "$UID" -n -x wf-recorder 2>/dev/null || true)"
if [[ -n "$rec_pid" ]]; then
  printf '%s\n' "$rec_pid" > "$PIDFILE"
  notify-send -a "Запись экрана" "Запись началась (${FPS} FPS)" "$OUT_FILE" 2>/dev/null || true
fi
