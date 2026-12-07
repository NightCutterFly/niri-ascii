#!/usr/bin/env bash
# Режим питания и частота экрана — по факту подключения к сети.
#
#   power-mode.sh        — применить режим под текущее состояние питания
#   power-mode.sh watch  — следить за состоянием (udevadm) и переключать
#
#   от сети:    power-profiles-daemon → performance, экран на максимуме
#   от батареи: power-profiles-daemon → power-saver, экран на минимуме
set -u

CACHE_DIR="$HOME/.cache/eww"
LOG="$CACHE_DIR/power-mode.log"
mkdir -p "$CACHE_DIR" 2>/dev/null || true

log() {
  printf '%s %s\n' "$(date '+%H:%M:%S')" "$*" >>"$LOG" 2>/dev/null || true
  if [[ -f "$LOG" ]] && (( $(wc -l < "$LOG" 2>/dev/null || echo 0) > 500 )); then
    tail -n 200 "$LOG" >"$LOG.tmp" 2>/dev/null && mv -f "$LOG.tmp" "$LOG" 2>/dev/null || true
  fi
}

# --- состояние сети: 1 = подключено ---
ac_online() {
  local d
  for d in /sys/class/power_supply/*/; do
    [[ "$(cat "$d/type" 2>/dev/null)" == "Mains" ]] || continue
    cat "$d/online" 2>/dev/null && return
  done
  echo ""
}

# --- внутренний экран ноутбука (eDP-*) и только его собственные частоты ---
edp_modes_json() {
  python3 - <<'PY' 2>/dev/null
import json, subprocess

r = subprocess.run(["niri", "msg", "-j", "outputs"], capture_output=True, text=True, timeout=2.0)
if r.returncode != 0 or not r.stdout.strip():
    raise SystemExit(0)
data = json.loads(r.stdout)
for name, info in data.items():
    if not name.startswith("eDP"):
        continue
    if info.get("logical") is None:
        continue
    modes = info.get("modes") or []
    cm = info.get("current_mode")
    if not isinstance(cm, int) or not (0 <= cm < len(modes)):
        continue
    w, h = modes[cm]["width"], modes[cm]["height"]
    same = sorted({m["refresh_rate"] for m in modes if m["width"] == w and m["height"] == h})
    if len(same) >= 2:
        low = f"{w}x{h}@{same[0]/1000:.3f}"
        high = f"{w}x{h}@{same[-1]/1000:.3f}"
        print(f"{name}\t{w}x{h}\t{low}\t{high}")
    break
PY
}

apply() {
  local online out res low high prof
  online="$(ac_online)"
  [[ -n "$online" ]] || { log "нет данных о питании"; return 1; }

  if [[ "$online" == "1" ]]; then
    prof="performance"
    powerprofilesctl set "$prof" >/dev/null 2>&1
    log "от сети: $prof"
    if command -v asusctl >/dev/null 2>&1 && [[ -r "$CACHE_DIR/kbd-led-state" ]]; then
      local saved_led
      saved_led="$(<"$CACHE_DIR/kbd-led-state")"
      case "$saved_led" in
        low|med|high) asusctl leds set "$saved_led" >/dev/null 2>&1 || true ;;
      esac
    fi
  else
    prof="power-saver"
    powerprofilesctl set "$prof" >/dev/null 2>&1
    log "от батареи: $prof"
    if command -v asusctl >/dev/null 2>&1; then
      local cur_led
      cur_led="$(asusctl leds get 2>/dev/null | awk '{print tolower($NF)}')"
      case "$cur_led" in
        low|med|high) printf '%s\n' "$cur_led" > "$CACHE_DIR/kbd-led-state" 2>/dev/null || true ;;
        off)          rm -f "$CACHE_DIR/kbd-led-state" 2>/dev/null || true ;;
      esac
      asusctl leds set off >/dev/null 2>&1 || true
    fi
  fi
  eww update "power_profile=$prof" >/dev/null 2>&1 || true

  IFS=$'\t' read -r out res low high <<< "$(edp_modes_json)"
  if [[ -n "${out:-}" && -n "${low:-}" && -n "${high:-}" ]]; then
    local target
    if [[ "$online" == "1" ]]; then target="$high"; else target="$low"; fi
    niri msg output "$out" mode "$target" >/dev/null 2>&1 \
      && log "частота $out: $target (разрешение $res)" \
      || log "не удалось сменить частоту $out на $target"
  fi

  # Живые обои: от сети — видео на dGPU, от батареи — статичный кадр на встройке
  if [[ -x "$HOME/.config/theme-hub/wallpaper-ctl.sh" ]]; then
    "$HOME/.config/theme-hub/wallpaper-ctl.sh" power-sync >/dev/null 2>&1 || true
  fi
}

check_and_apply() {
  local cur
  cur="$(ac_online)"
  if [[ -n "$cur" && "$cur" != "$last" ]]; then
    log "питание изменилось: $cur"
    apply
    last="$cur"
  fi
}

case "${1:-apply}" in
  watch)
    last=""
    check_and_apply
    while true; do
      if command -v udevadm >/dev/null 2>&1; then
        while IFS= read -r _; do
          check_and_apply
        done < <(udevadm monitor --udev --subsystem-match=power_supply 2>/dev/null)
      else
        check_and_apply
      fi
      sleep 5
    done
    ;;
  *)
    apply
    ;;
esac
