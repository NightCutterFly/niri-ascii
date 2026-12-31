#!/usr/bin/env bash
# Встроенный менеджер обоев Theme Hub:
#   - От сети (AC): видео-обои крутятся через mpvpaper (на дискретной NVIDIA dGPU, если активна),
#     анимированные GIF/WebP и статика — через awww.
#   - От батареи: живые видео/GIF автоматически превращаются в статичный кадр через awww на встройке
#     (dGPU остаётся выключенной в 0 Вт, батарея не расходуется).
# Использование:
#   wallpaper-ctl.sh set <путь_к_файлу> [имя_монитора|all]
#   wallpaper-ctl.sh restore
#   wallpaper-ctl.sh power-sync
#   wallpaper-ctl.sh random [имя_монитора|all]
set -u

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
  for _ws in "$XDG_RUNTIME_DIR"/wayland-*; do
    [[ -S "$_ws" && "$_ws" != *-awww-daemon.sock && "$_ws" != *-swww-daemon.sock ]] || continue
    export WAYLAND_DISPLAY="${_ws##*/}"
    break
  done
fi

STATE="$HOME/.config/theme-hub/wallpaper.json"
STATIC_CACHE="$HOME/.cache/theme-hub/wp-static"
mkdir -p "$HOME/.config/theme-hub" "$STATIC_CACHE"

is_video() {
  local lc="${1,,}"
  case "$lc" in
    *.mp4|*.webm|*.mkv|*.mov|*.m4v|*.avi) return 0 ;;
    *) return 1 ;;
  esac
}

is_animated() {
  local lc="${1,,}"
  case "$lc" in
    *.mp4|*.webm|*.mkv|*.mov|*.m4v|*.avi|*.gif) return 0 ;;
    *) return 1 ;;
  esac
}

# Возвращает 0 (true), если ноутбук сейчас работает ОТ БАТАРЕИ; 1 (false) на сети или ПК без батареи
on_battery() {
  local has_bat=0 ac_on=0 d bn t v
  for d in /sys/class/power_supply/*/; do
    [[ -r "${d}type" ]] || continue
    bn="${d%/}"
    bn="${bn##*/}"
    t="$(<"${d}type")"
    if [[ "$t" == "Battery" ]]; then
      if [[ -r "${d}scope" && "$(<"${d}scope")" == "Device" ]]; then
        continue
      fi
      case "${bn,,}" in
        *controller*|*hid*|*mouse*|*keyboard*) continue ;;
      esac
      has_bat=1
    elif [[ "$t" == "Mains" && -r "${d}online" ]]; then
      v="$(<"${d}online")"
      [[ "$v" == "1" ]] && ac_on=1
    fi
  done
  (( has_bat == 1 && ac_on == 0 ))
}

extract_static_frame() {
  local src="$1"
  local hash dst
  hash="$(printf '%s' "$src" | md5sum | awk '{print substr($1,1,16)}')"
  dst="$STATIC_CACHE/${hash}.jpg"
  if [[ -f "$dst" && "$dst" -nt "$src" ]]; then
    echo "$dst"
    return 0
  fi
  if command -v ffmpeg >/dev/null 2>&1; then
    ffmpeg -y -v error -ss 00:00:00.5 -i "$src" -frames:v 1 -q:v 2 "$dst" >/dev/null 2>&1 \
      || ffmpeg -y -v error -i "$src" -frames:v 1 -q:v 2 "$dst" >/dev/null 2>&1
    if [[ -f "$dst" ]]; then
      echo "$dst"
      return 0
    fi
  fi
  return 1
}

stop_mpvpaper() {
  local target="${1:-all}"
  if [[ "$target" == "all" ]]; then
    pkill -x mpvpaper 2>/dev/null || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      pgrep -x mpvpaper >/dev/null 2>&1 || return 0
      sleep 0.03
    done
    pkill -9 -x mpvpaper 2>/dev/null || true
    return 0
  fi
  local p killed=()
  for p in $(pgrep -x mpvpaper 2>/dev/null || true); do
    if tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -qE "(^| )(${target}|ALL|\*)( |$)"; then
      kill "$p" 2>/dev/null || true
      killed+=("$p")
    fi
  done
  if (( ${#killed[@]} > 0 )); then
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      local any=0
      for p in "${killed[@]}"; do
        kill -0 "$p" 2>/dev/null && { any=1; break; }
      done
      (( any == 0 )) && return 0
      sleep 0.03
    done
    for p in "${killed[@]}"; do
      kill -9 "$p" 2>/dev/null || true
    done
  fi
}

BG_CLI=""
BG_DAEMON=""
detect_bg_tool() {
  if command -v awww >/dev/null 2>&1 && command -v awww-daemon >/dev/null 2>&1; then
    BG_CLI="awww"
    BG_DAEMON="awww-daemon"
    return 0
  elif command -v swww >/dev/null 2>&1 && command -v swww-daemon >/dev/null 2>&1; then
    BG_CLI="swww"
    BG_DAEMON="swww-daemon"
    return 0
  fi
  return 1
}

ensure_awww() {
  detect_bg_tool || return 1
  if ! pgrep -x "$BG_DAEMON" >/dev/null 2>&1; then
    setsid -f "$BG_DAEMON" >/dev/null 2>&1 </dev/null
  fi
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    "$BG_CLI" query >/dev/null 2>&1 && return 0
    sleep 0.1
  done
  # Перезапуск подвисшего демона (например, после старого сокета)
  pkill -x "$BG_DAEMON" 2>/dev/null || true
  sleep 0.15
  setsid -f "$BG_DAEMON" >/dev/null 2>&1 </dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    "$BG_CLI" query >/dev/null 2>&1 && return 0
    sleep 0.1
  done
  return 1
}

read_cfg() {
  python3 - "$STATE" "$1" "$2" <<'PY'
import json, sys
from pathlib import Path

p = Path(sys.argv[1])
key, default = sys.argv[2], sys.argv[3]
try:
    data = json.loads(p.read_text(encoding="utf-8"))
    val = data.get(key, default)
    print(default if val is None else val)
except Exception:
    print(default)
PY
}

apply_awww_image() {
  local img="$1"
  local out="${2:-all}"
  local resize="$3"
  local tr dur fps err=""
  tr="$(read_cfg transition grow)"
  dur="$(read_cfg duration 0.65)"
  fps="$(read_cfg fps 60)"

  if ensure_awww; then
    local args=(img "$img" --resize "$resize" --transition-type "$tr" --transition-duration "$dur" --transition-fps "$fps")
    if [[ -n "$out" && "$out" != "all" ]]; then
      args+=(-o "$out")
    fi
    local err_f
    err_f="$(mktemp "${XDG_RUNTIME_DIR:-/tmp}/wp-awww-err.XXXXXX")"
    if "$BG_CLI" "${args[@]}" </dev/null >/dev/null 2>"$err_f"; then
      rm -f "$err_f"
      return 0
    fi
    err="$(<"$err_f")"
    rm -f "$err_f"
    # Повтор с базовыми флагами (на случай неподдерживаемого transition/resize в другой версии awww/swww)
    local fb_args=(img "$img")
    [[ -n "$out" && "$out" != "all" ]] && fb_args+=(-o "$out")
    if "$BG_CLI" "${fb_args[@]}" </dev/null >/dev/null 2>&1; then
      return 0
    fi
  else
    if detect_bg_tool; then
      err="${BG_DAEMON} не отвечает"
    else
      err="не установлен awww (yay -S awww)"
    fi
  fi

  if command -v swaybg >/dev/null 2>&1; then
    pkill -x swaybg 2>/dev/null || true
    setsid -f swaybg -i "$img" -m fill >/dev/null 2>&1 </dev/null
    return 0
  fi
  [[ -n "$err" ]] && echo "$err" >&2
  return 1
}

apply_media() {
  local file="$1"
  local out="${2:-all}"
  if [[ ! -f "$file" ]]; then
    echo "файл обоев не найден: $file" >&2
    return 1
  fi

  local resize
  resize="$(read_cfg resize crop)"

  # На батарее любые живые обои (видео / GIF) превращаем в статичный кадр на встройке (awww)
  if is_animated "$file" && on_battery; then
    stop_mpvpaper "$out"
    local frame
    frame="$(extract_static_frame "$file" || true)"
    if [[ -n "$frame" && -f "$frame" ]]; then
      apply_awww_image "$frame" "$out" "$resize"
      return $?
    elif is_video "$file" && ! command -v ffmpeg >/dev/null 2>&1; then
      echo "для видео-обоев от батареи нужен ffmpeg (sudo pacman -S ffmpeg)" >&2
      return 1
    fi
  fi

  if is_video "$file"; then
    if ! command -v mpvpaper >/dev/null 2>&1; then
      echo "mpvpaper не установлен (yay -S mpvpaper)" >&2
      return 1
    fi
    stop_mpvpaper "$out"
    sleep 0.1
    local panscan="1.0"
    [[ "$resize" == "fit" || "$resize" == "no" ]] && panscan="0.0"
    local mpv_out="ALL"
    [[ -n "$out" && "$out" != "all" ]] && mpv_out="$out"

    # ВАЖНО: Запускаем mpvpaper СТРОГО на встройке (AMD/Intel VA-API + Mesa EGL) и полностью
    # запрещаем CUDA/NVDEC (CUDA_VISIBLE_DEVICES=""), чтобы:
    #   1) после выхода из сна mpvpaper НИКОГДА не ловил NVIDIA Xid 31 / UVM fatal error (Xid 154);
    #   2) не было зелёного экрана (NVIDIA EGL -> AMD Niri);
    #   3) mpvpaper не удерживал /dev/nvidia* и не мешал выгрузке dGPU в 0 Вт.
    local igpu_id="" igpu_icd="" mesa_egl="" va_drv=""
    local _d _v _dev _cls
    for _d in /sys/bus/pci/devices/*; do
      [[ -r "$_d/vendor" && -r "$_d/device" && -r "$_d/class" ]] || continue
      _v="$(<"$_d/vendor")"
      _cls="$(<"$_d/class")"
      if [[ ( "$_v" == "0x1002" || "$_v" == "0x8086" ) && "$_cls" == 0x03* ]]; then
        _dev="$(<"$_d/device")"
        igpu_id="${_v#0x}:${_dev#0x}"
        [[ "$_v" == "0x1002" ]] && va_drv="radeonsi"
        break
      fi
    done
    if [[ "$igpu_id" == 1002:* ]]; then
      for _p in /usr/share/vulkan/icd.d/radeon_icd*.json; do
        [[ -f "$_p" ]] && { igpu_icd="$_p"; break; }
      done
    elif [[ "$igpu_id" == 8086:* ]]; then
      for _p in /usr/share/vulkan/icd.d/intel_icd*.json; do
        [[ -f "$_p" ]] && { igpu_icd="$_p"; break; }
      done
    fi
    if [[ -z "$igpu_icd" ]]; then
      for _p in /usr/share/vulkan/icd.d/radeon_icd*.json /usr/share/vulkan/icd.d/intel_icd*.json; do
        [[ -f "$_p" ]] && { igpu_icd="$_p"; break; }
      done
    fi
    for _p in /usr/share/glvnd/egl_vendor.d/*mesa*.json; do
      [[ -f "$_p" ]] && { mesa_egl="$_p"; break; }
    done

    local env_args=(
      -u DRI_PRIME
      -u __NV_PRIME_RENDER_OFFLOAD
      -u __NV_PRIME_RENDER_OFFLOAD_PROVIDER
      -u __GLX_VENDOR_LIBRARY_NAME
      -u __VK_LAYER_NV_optimus
      CUDA_VISIBLE_DEVICES=""
    )
    [[ -n "$va_drv" ]] && env_args+=("LIBVA_DRIVER_NAME=${va_drv}")
    [[ -n "$mesa_egl" ]] && env_args+=("__EGL_VENDOR_LIBRARY_FILENAMES=${mesa_egl}")
    [[ -n "$igpu_icd" ]] && env_args+=("VK_DRIVER_FILES=${igpu_icd}" "VK_ICD_FILENAMES=${igpu_icd}")
    [[ -n "$igpu_id" ]] && env_args+=("MESA_VK_DEVICE_SELECT=${igpu_id}!")

    local err_f
    err_f="$(mktemp "${XDG_RUNTIME_DIR:-/tmp}/wp-mpv-err.XXXXXX")"
    setsid -f env "${env_args[@]}" \
      mpvpaper -p -o "no-audio loop hwdec=vaapi,vaapi-copy panscan=${panscan}" "$mpv_out" "$file" </dev/null >/dev/null 2>"$err_f"
    sleep 0.4
    if pgrep -x mpvpaper >/dev/null 2>&1; then
      rm -f "$err_f"
      return 0
    fi
    local mpv_err=""
    [[ -f "$err_f" ]] && mpv_err="$(<"$err_f")"
    rm -f "$err_f"
    [[ -n "$mpv_err" ]] && echo "$mpv_err" >&2 || echo "ошибка запуска mpvpaper" >&2
    return 1
  fi

  stop_mpvpaper "$out"
  apply_awww_image "$file" "$out" "$resize"
}

save_state_set() {
  local img="$1"
  local out="${2:-all}"
  python3 - "$STATE" "$img" "$out" <<'PY'
import configparser, json, os, sys
from pathlib import Path

state_p = Path(sys.argv[1])
img = os.path.abspath(os.path.expanduser(sys.argv[2]))
out = sys.argv[3] or "all"

data = {
    "folder": str(Path(img).parent),
    "current": img,
    "per_output": {},
    "transition": "grow",
    "duration": 0.65,
    "fps": 60,
    "resize": "crop",
    "auto_theme": False,
}
if state_p.is_file():
    try:
        old = json.loads(state_p.read_text(encoding="utf-8"))
        if isinstance(old, dict):
            data.update(old)
    except Exception:
        pass

if out == "all":
    data["current"] = img
    data["per_output"] = {}
else:
    po = data.get("per_output") if isinstance(data.get("per_output"), dict) else {}
    po[out] = img
    data["per_output"] = po
    data["current"] = img

state_p.parent.mkdir(parents=True, exist_ok=True)
tmp = state_p.with_suffix(".json.tmp")
tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
os.replace(tmp, state_p)

wp_ini = Path.home() / ".config" / "waypaper" / "config.ini"
if wp_ini.is_file():
    try:
        cp = configparser.ConfigParser()
        cp.read(wp_ini, encoding="utf-8")
        if not cp.has_section("Settings"):
            cp.add_section("Settings")
        cp.set("Settings", "wallpaper", img)
        with wp_ini.open("w", encoding="utf-8") as f:
            cp.write(f)
    except Exception:
        pass
PY
}

list_saved_targets() {
  [[ -f "$STATE" ]] || return 0
  python3 - "$STATE" <<'PY'
import json, os, sys
from pathlib import Path

p = Path(sys.argv[1])
try:
    d = json.loads(p.read_text(encoding="utf-8"))
except Exception:
    sys.exit(0)
po = d.get("per_output") if isinstance(d.get("per_output"), dict) else {}
if po:
    for o, path in po.items():
        ep = os.path.expanduser(str(path))
        if os.path.isfile(ep):
            print(f"{o}\t{ep}")
else:
    cur = os.path.expanduser(str(d.get("current", "")))
    if os.path.isfile(cur):
        print(f"all\t{cur}")
PY
}

cmd="${1:-restore}"
case "$cmd" in
  set)
    img="${2:-}"
    out="${3:-all}"
    [[ -f "$img" ]] || exit 1
    save_state_set "$img" "$out"
    apply_media "$img" "$out"
    ;;
  restore)
    if [[ -f "$STATE" ]]; then
      ensure_awww || true
      list_saved_targets | while IFS=$'\t' read -r out img; do
        apply_media "$img" "$out" || true
      done
    else
      ensure_awww || true
      if command -v waypaper >/dev/null 2>&1; then
        waypaper --restore >/dev/null 2>&1 || true
      fi
    fi
    ;;
  sleep-pause)
    # Аккуратно останавливаем живые видео-обои перед уходом в сон
    stop_mpvpaper all
    ;;
  power-sync)
    # Переключает только живые обои (видео/GIF) при смене питания AC <-> батарея
    if [[ -f "$STATE" ]]; then
      list_saved_targets | while IFS=$'\t' read -r out img; do
        if is_animated "$img"; then
          apply_media "$img" "$out" || true
        fi
      done
    fi
    ;;
  random)
    out="${2:-all}"
    has_mpv=0
    command -v mpvpaper >/dev/null 2>&1 && has_mpv=1
    picked="$(python3 - "$STATE" "$has_mpv" <<'PY'
import json, os, random, sys
from pathlib import Path

p = Path(sys.argv[1])
has_mpv = sys.argv[2] == "1"
folder = None
cur = ""
if p.is_file():
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        folder = d.get("folder")
        cur = str(d.get("current", ""))
    except Exception:
        pass
cands_dirs = [folder, "~/Wallpapers", "~/Pictures", "~/Изображения"]
exts = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
if has_mpv:
    exts |= {".mp4", ".webm", ".mkv", ".mov", ".m4v"}
imgs = []
for cd in cands_dirs:
    if not cd:
        continue
    dp = Path(os.path.expanduser(cd))
    if dp.is_dir():
        imgs = sorted(str(f) for f in dp.iterdir() if f.is_file() and f.suffix.lower() in exts)
        if imgs:
            break
if not imgs:
    sys.exit(1)
pool = [x for x in imgs if x != cur] or imgs
print(random.choice(pool))
PY
)"
    if [[ -n "$picked" && -f "$picked" ]]; then
      save_state_set "$picked" "$out"
      apply_media "$picked" "$out"
      echo "$picked"
    fi
    ;;
  *)
    exit 1
    ;;
esac
