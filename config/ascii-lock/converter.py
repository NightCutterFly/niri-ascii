#!/usr/bin/env python3
"""
ASCII Lock & Login — Video/GIF converter, procedural presets, .abin memmap cache,
preview thumbnail generator, and configuration manager.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from atlas import (  # noqa: E402
    CELL_H,
    CELL_W,
    CHAR_TO_GLYPH,
    DEFAULT_COLS,
    DEFAULT_ROWS,
    G_BSLASH,
    G_DASH,
    G_PIPE,
    G_SLASH,
    G_SPACE,
    NUM_GLYPHS,
    RAMP_GLYPHS,
    build_glyph_atlas,
    load_core_lib,
)

ABIN_MAGIC = b"ASCIILK2"
HEADER_FMT = "<8sIIIII4x"
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 32 bytes (frames, cols, rows, fps_x100, loop_start)

VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".gif", ".avi", ".m4v", ".png", ".jpg", ".jpeg", ".webp"}

FRIENDLY_TITLES = {
    "01-spider-lily": "Красный ликорис",
    "02-mystic-eye": "Мистический глаз",
    "106557-673518279": "Неоновый ретровейв",
    "98909-650523248": "Вращающаяся планета",
    "gemini_generated_video_4440e64a": "Чёрная дыра Гаргантюа",
    "gemini_generated_video_8a85412f": "Печать рук (Аниме)",
    "matrix-rain": "Цифровой дождь (Код)",
    "cyber-vortex": "Кибер-вихрь (Портал)",
}

PROCEDURAL_IDS = ("matrix-rain", "cyber-vortex")


def default_video_dir() -> Path:
    ru = Path.home() / "Видео" / "ASCII"
    if ru.exists() or (Path.home() / "Видео").exists():
        return ru
    return Path.home() / "Videos" / "ASCII"


def get_config_path() -> Path:
    user_cfg = Path.home() / ".config" / "ascii-lock" / "config.json"
    if user_cfg.is_file() or os.geteuid() != 0:
        # In greeter mode (user 'greeter'), check /var/cache/ascii-lock/config.json first
        if getpass_user() == "greeter":
            sys_cfg = Path("/var/cache/ascii-lock/config.json")
            if sys_cfg.is_file():
                return sys_cfg
        return user_cfg
    sys_cfg = Path("/var/cache/ascii-lock/config.json")
    return sys_cfg if sys_cfg.is_file() else user_cfg


def getpass_user() -> str:
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except Exception:
        return os.environ.get("USER", "")


def get_cache_dir() -> Path:
    if getpass_user() == "greeter":
        sys_cache = Path("/var/cache/ascii-lock")
        if sys_cache.is_dir():
            return sys_cache
    return Path(os.environ.get("ASCII_LOCK_CACHE", Path.home() / ".cache" / "ascii-lock"))


DEFAULT_CONFIG = {
    "video_dir": str(default_video_dir()),
    "random": True,
    "selected": "01-spider-lily",
    "color_mode": "original",   # "original" | "blend" | "theme"
    "scanlines": True,
    "last_played": "",
    "titles": {},
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg["titles"] = dict(FRIENDLY_TITLES)
    p = get_config_path()
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                user_titles = data.pop("titles", None)
                cfg.update(data)
                if isinstance(user_titles, dict):
                    cfg["titles"].update(user_titles)
        except Exception:
            pass
    return cfg


def write_runtime_conf(cfg: dict | None = None, greeter: bool = False) -> None:
    """Плоский key=value конфиг для нативного бинарника ascii-lock (lock.conf)."""
    if cfg is None:
        cfg = load_config()
    pal = load_active_theme_colors() if not greeter else load_active_theme_colors_user()
    lines = [
        f"random={1 if cfg.get('random', True) else 0}",
        f"selected={cfg.get('selected', '')}",
        f"color_mode={cfg.get('color_mode', 'original')}",
        f"scanlines={1 if cfg.get('scanlines', True) else 0}",
        f"screensaver_mode={cfg.get('screensaver_mode', 'proc')}",
        f"screensaver_anim={cfg.get('screensaver_anim', 'fireworks')}",
        f"screensaver_clock={1 if cfg.get('screensaver_clock', True) else 0}",
    ]
    for k in ("bg", "fg", "accent", "warn"):
        lines.append(f"{k}={str(pal.get(k, '#000000')).lstrip('#')}")
    for it in list_catalog(cfg):
        abin = Path(it["abin"])
        if not abin.is_file():
            continue
        path = Path("/var/cache/ascii-lock") / abin.name if greeter else abin
        lines.append(f"anim={it['id']}|{path}|{it['kind'] if it['kind'] == 'procedural' else 'video'}")
    text = "\n".join(lines) + "\n"
    target = Path("/var/cache/ascii-lock/lock.conf") if greeter else Path.home() / ".config" / "ascii-lock" / "lock.conf"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".conf.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
        if greeter:
            target.chmod(0o644)
    except OSError:
        pass


def load_active_theme_colors_user() -> dict[str, str]:
    """Палитра активной темы пользователя (даже если процесс запущен от другого пользователя)."""
    return load_active_theme_colors()


def save_config(cfg: dict) -> None:
    p = Path.home() / ".config" / "ascii-lock" / "config.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    write_runtime_conf(cfg)
    sync_greeter_cache(cfg)


def load_active_theme_colors() -> dict[str, str]:
    """Reads current Theme Hub palette (or synced greeter palette)."""
    default_pal = {
        "bg": "#07080b",
        "bg_alt": "#14171f",
        "fg": "#e8ecf2",
        "accent": "#7dcfff",
        "warn": "#ff6b7b",
    }
    if getpass_user() == "greeter":
        gp = Path("/var/cache/ascii-lock/theme.json")
        if gp.is_file():
            try:
                d = json.loads(gp.read_text(encoding="utf-8"))
                default_pal.update({k: v for k, v in d.items() if isinstance(v, str)})
            except Exception:
                pass
        return default_pal

    hub_dir = Path.home() / ".config" / "theme-hub"
    state_p = hub_dir / "state.json"
    if state_p.is_file():
        try:
            st = json.loads(state_p.read_text(encoding="utf-8"))
            tid = st.get("theme", "monochrome")
            for sub in ("themes", "custom-themes"):
                tp = hub_dir / sub / f"{tid}.json"
                if tp.is_file():
                    th = json.loads(tp.read_text(encoding="utf-8"))
                    for k in ("bg", "bg_alt", "fg", "accent", "warn"):
                        if k in th:
                            default_pal[k] = th[k]
                    break
            if st.get("custom_accent"):
                default_pal["accent"] = st["custom_accent"]
        except Exception:
            pass
    return default_pal


def hex_to_u32(hex_col: str, fallback: int = 0x7DCFFF) -> int:
    s = hex_col.strip().lstrip("#")
    if len(s) == 6:
        try:
            return int(s, 16)
        except ValueError:
            pass
    return fallback


def slugify_stem(stem: str) -> str:
    out = []
    for ch in stem.strip():
        if ch.isalnum() or ch in ("-", "_"):
            out.append(ch)
        elif ch in (" ", "."):
            out.append("-")
    res = "".join(out).strip("-_")
    return res or "video"


def nice_title_for(item_id: str, cfg: dict | None = None) -> str:
    if cfg and item_id in cfg.get("titles", {}):
        return cfg["titles"][item_id]
    if item_id in FRIENDLY_TITLES:
        return FRIENDLY_TITLES[item_id]
    clean = item_id.replace("_", " ").replace("-", " ").strip()
    return clean[:1].upper() + clean[1:] if clean else item_id


def list_catalog(cfg: dict | None = None) -> list[dict]:
    """Lists all available animations: user videos in video_dir + procedural presets."""
    if cfg is None:
        cfg = load_config()
    cache_dir = get_cache_dir()
    items: list[dict] = []
    seen_ids: set[str] = set()

    vdir = Path(cfg.get("video_dir", str(default_video_dir()))).expanduser()
    if getpass_user() != "greeter" and vdir.is_dir():
        for f in sorted(vdir.iterdir(), key=lambda x: x.name.lower()):
            if f.is_file() and f.suffix.lower() in VIDEO_EXTS:
                item_id = slugify_stem(f.stem)
                if item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
                abin = cache_dir / f"{item_id}-{DEFAULT_COLS}x{DEFAULT_ROWS}.abin"
                thumb = cache_dir / f"{item_id}.png"
                items.append(
                    {
                        "id": item_id,
                        "title": nice_title_for(item_id, cfg),
                        "kind": "video",
                        "source": str(f),
                        "abin": str(abin),
                        "thumb": str(thumb),
                        "cached": abin.is_file(),
                    }
                )
    elif getpass_user() == "greeter" and cache_dir.is_dir():
        suffix = f"-{DEFAULT_COLS}x{DEFAULT_ROWS}.abin"
        for abin in sorted(cache_dir.glob(f"*{suffix}")):
            item_id = abin.name[: -len(suffix)]
            if item_id in PROCEDURAL_IDS or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            items.append(
                {
                    "id": item_id,
                    "title": nice_title_for(item_id, cfg),
                    "kind": "video",
                    "source": "",
                    "abin": str(abin),
                    "thumb": str(cache_dir / f"{item_id}.png"),
                    "cached": True,
                }
            )

    for pid in PROCEDURAL_IDS:
        abin = cache_dir / f"{pid}-{DEFAULT_COLS}x{DEFAULT_ROWS}.abin"
        thumb = cache_dir / f"{pid}.png"
        items.append(
            {
                "id": pid,
                "title": nice_title_for(pid, cfg),
                "kind": "procedural",
                "source": pid,
                "abin": str(abin),
                "thumb": str(thumb),
                "cached": abin.is_file(),
            }
        )
    return items


def write_abin(
    abin_path: Path,
    rgb: np.ndarray,
    dens: np.ndarray,
    glyph: np.ndarray,
    fps: float = 24.0,
    loop_start: int = 0,
) -> None:
    frames, rows, cols, _ = rgb.shape
    abin_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = abin_path.with_suffix(".abin.tmp")
    header = struct.pack(
        HEADER_FMT,
        ABIN_MAGIC,
        int(frames),
        int(cols),
        int(rows),
        int(round(fps * 100)),
        int(max(0, min(loop_start, max(0, frames - 1)))),
    )
    with open(tmp, "wb") as fh:
        fh.write(header)
        fh.write(np.ascontiguousarray(rgb, dtype=np.uint8).tobytes())
        fh.write(np.ascontiguousarray(dens, dtype=np.uint8).tobytes())
        fh.write(np.ascontiguousarray(glyph, dtype=np.uint8).tobytes())
    tmp.replace(abin_path)


class AsciiAnimation:
    """Zero-copy memmap wrapper around a pre-baked .abin animation."""

    def __init__(self, abin_path: Path):
        self.path = abin_path
        with open(abin_path, "rb") as fh:
            hdr = fh.read(HEADER_SIZE)
        magic, frames, cols, rows, fps_x100, loop_start = struct.unpack(HEADER_FMT, hdr)
        if magic != ABIN_MAGIC:
            raise ValueError(f"Invalid .abin header in {abin_path}")
        self.frames = int(frames)
        self.cols = int(cols)
        self.rows = int(rows)
        self.fps = max(1.0, fps_x100 / 100.0)
        self.loop_start = int(max(0, min(loop_start, max(0, self.frames - 1))))

        cell_n = self.frames * self.rows * self.cols
        off_rgb = HEADER_SIZE
        off_dens = off_rgb + cell_n * 3
        off_glyph = off_dens + cell_n

        self.rgb = np.memmap(
            abin_path, dtype=np.uint8, mode="r",
            offset=off_rgb, shape=(self.frames, self.rows, self.cols, 3),
        )
        self.dens = np.memmap(
            abin_path, dtype=np.uint8, mode="r",
            offset=off_dens, shape=(self.frames, self.rows, self.cols),
        )
        self.glyph = np.memmap(
            abin_path, dtype=np.uint8, mode="r",
            offset=off_glyph, shape=(self.frames, self.rows, self.cols),
        )


def render_thumbnail_png(abin_path: Path, thumb_path: Path) -> None:
    """Renders a representative frame of the ASCII animation into a 320x180 PNG thumbnail."""
    try:
        import cairo
        anim = AsciiAnimation(abin_path)
        atlas = build_glyph_atlas()
        lib = load_core_lib()

        w = anim.cols * CELL_W
        h = anim.rows * CELL_H
        out_argb = np.zeros((h, w), dtype=np.uint32)

        f_idx = min(anim.frames - 1, max(anim.loop_start, anim.frames // 2))
        v_rgb = np.ascontiguousarray(anim.rgb[f_idx])
        v_dens = np.ascontiguousarray(anim.dens[f_idx])
        v_glyph = np.ascontiguousarray(anim.glyph[f_idx])

        u8_p = ctypes.POINTER(ctypes.c_uint8)
        u32_p = ctypes.POINTER(ctypes.c_uint32)

        lib.render_lock_frame(
            out_argb.ctypes.data_as(u32_p), w, h,
            anim.cols, anim.rows, CELL_W, CELL_H,
            atlas.ctypes.data_as(u8_p), NUM_GLYPHS,
            RAMP_GLYPHS.ctypes.data_as(u8_p), len(RAMP_GLYPHS),
            3, 1.0,
            None,
            v_rgb.ctypes.data_as(u8_p), v_dens.ctypes.data_as(u8_p), v_glyph.ctypes.data_as(u8_p),
            v_rgb.ctypes.data_as(u8_p), v_dens.ctypes.data_as(u8_p), v_glyph.ctypes.data_as(u8_p),
            0,
            0x07080B, 0x7DCFFF, 0xE8ECF2,
            1,
            None, None, None,
        )

        src_surf = cairo.ImageSurface.create_for_data(
            memoryview(out_argb), cairo.FORMAT_ARGB32, w, h, w * 4
        )
        tw, th = 320, 180
        dst_surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, tw, th)
        cr = cairo.Context(dst_surf)
        cr.scale(tw / w, th / h)
        cr.set_source_surface(src_surf, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.paint()
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        dst_surf.write_to_png(str(thumb_path))
    except Exception:
        pass


def _frames_to_ascii_arrays(
    raw_frames: np.ndarray, cols: int = DEFAULT_COLS, rows: int = DEFAULT_ROWS
) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """
    Converts (N, rows*2, cols*2, 3) uint8 RGB frames into:
    - rgb:        (N, rows, cols, 3) uint8
    - dens:       (N, rows, cols)    uint8 [0..15]
    - glyph:      (N, rows, cols)    uint8 [0..NUM_GLYPHS-1]
    - loop_start: int frame index where the seamless infinite loop begins
                  (preserves intro bloom/opening once with 0 jump, then loops smoothly!)
    """
    n_frames = raw_frames.shape[0]
    f_float = raw_frames.astype(np.float32)

    # 1. Chroma-aware perceptual intensity at 2x resolution so saturated crimson/neon pops
    luma_rec = 0.299 * f_float[..., 0] + 0.587 * f_float[..., 1] + 0.114 * f_float[..., 2]
    max_rgb_hi = np.max(f_float, axis=-1)
    luma_hi = 0.52 * luma_rec + 0.48 * max_rgb_hi

    # 2. Drop isolated dead/black glitch frame(s) at start (e.g. single dark frame 0)
    if n_frames > 16:
        p95 = np.percentile(max_rgb_hi.reshape(n_frames, -1), 95, axis=1)
        tail_med = float(np.median(p95[n_frames // 3:]))
        if tail_med > 20.0:
            # Trim completely dark leading frames (<12% of sustained peak)
            vis_idxs = np.where(p95 >= max(16.0, tail_med * 0.14))[0]
            if len(vis_idxs) > 0 and 0 < vis_idxs[0] < n_frames // 4:
                cut = int(vis_idxs[0])
                f_float = f_float[cut:]
                max_rgb_hi = max_rgb_hi[cut:]
                p95 = p95[cut:]
                n_frames = f_float.shape[0]

    # 3. Detect genuine intro (e.g. flower blooming, eye opening, hands forming) vs continuous loop
    # A genuine intro has a gradual ramp over >= 0.5s (not just 1 dark frame)
    loop_anchor = 0
    if n_frames > 60:
        p95 = np.percentile(max_rgb_hi.reshape(n_frames, -1), 95, axis=1)
        tail_med = float(np.median(p95[n_frames // 3:]))
        # Check average brightness over first 6 frames (0.25s) to avoid false trigger on 1-frame dip
        head_p95 = float(np.mean(p95[:6]))
        if tail_med > 20.0 and head_p95 < tail_med * 0.65:
            full_idxs = np.where(p95 >= tail_med * 0.88)[0]
            if len(full_idxs) > 0:
                intro_end = int(full_idxs[0]) + 16
            else:
                intro_end = n_frames // 3
            intro_end = max(int(n_frames * 0.20), min(intro_end, int(n_frames * 0.42)))
            if n_frames - intro_end >= 64:
                loop_anchor = intro_end

    # 4. Seam-free tail crossfade:
    # Keep frames [0 .. N-k-1] 100% UNTOUCHED (zero intro->loop jump!).
    # Crossfade the last k frames smoothly from f[N-k..N] into f[loop_anchor..loop_anchor+k],
    # and set loop_start = loop_anchor + k so frame[N-1] flows seamlessly into frame[loop_start]!
    loop_start = loop_anchor
    seg_len = n_frames - loop_anchor
    if seg_len >= 60:
        k = min(24, seg_len // 5)
        # Check if clip already loops naturally (e.g. 360-deg planet): use shorter gentle blend
        end_diff = float(np.abs(f_float[-1] - f_float[loop_anchor]).mean())
        if end_diff < 5.0:
            k = min(8, k)
        t_lin = np.linspace(1.0 / (k + 1), k / (k + 1), k, dtype=np.float32)
        s = (t_lin * t_lin * (3.0 - 2.0 * t_lin))[:, None, None, None]  # smoothstep
        f_out = f_float.copy()
        f_out[-k:] = f_float[-k:] * (1.0 - s) + f_float[loop_anchor : loop_anchor + k] * s
        f_float = f_out
        loop_start = loop_anchor + k

    # 5. Gentle 3-frame temporal anti-flicker smoothing (respecting loop_start wrap!)
    # Kills MP4 compression shimmer so ASCII symbols stay silky smooth without blurring motion.
    if n_frames >= 6:
        idx_prev = np.arange(n_frames) - 1
        idx_prev[0] = 0
        if loop_start < n_frames:
            # Frame right after wrap uses the last frame as temporal neighbor
            pass
        idx_next = np.arange(n_frames) + 1
        idx_next[-1] = loop_start if loop_start < n_frames else n_frames - 1
        f_smooth = 0.18 * f_float[idx_prev] + 0.64 * f_float + 0.18 * f_float[idx_next]
    else:
        f_smooth = f_float

    luma_rec = 0.299 * f_smooth[..., 0] + 0.587 * f_smooth[..., 1] + 0.114 * f_smooth[..., 2]
    luma_hi = 0.52 * luma_rec + 0.48 * np.max(f_smooth, axis=-1)

    # 6. Clean void gate + contrast normalization + saturation boost
    hi_white = max(85.0, float(np.percentile(luma_hi, 99.2)))
    black_floor = 13.0

    # Downsample 2x2 blocks to (N, rows, cols, 3)
    rgb_cell = f_smooth.reshape(n_frames, rows, 2, cols, 2, 3).mean(axis=(2, 4))
    luma_cell_rec = 0.299 * rgb_cell[..., 0] + 0.587 * rgb_cell[..., 1] + 0.114 * rgb_cell[..., 2]
    luma_cell = 0.52 * luma_cell_rec + 0.48 * np.max(rgb_cell, axis=-1)

    norm_y = np.clip((luma_cell - black_floor) / max(1.0, hi_white - black_floor), 0.0, 1.0)
    curved_y = np.power(norm_y, 0.84)

    gray = luma_cell_rec[..., None]
    sat_rgb = gray + (rgb_cell - gray) * 1.32
    scale = (curved_y * 255.0) / np.maximum(luma_cell, 1.0)
    boosted_rgb = np.clip(sat_rgb * np.minimum(scale[..., None], 2.8), 0.0, 255.0)
    void_mask = curved_y < 0.035
    boosted_rgb[void_mask] = 0.0
    rgb_u8 = boosted_rgb.astype(np.uint8)

    ramp_max = len(RAMP_GLYPHS) - 1
    dens_u8 = np.clip(np.rint(curved_y * ramp_max), 0, ramp_max).astype(np.uint8)
    dens_u8[void_mask] = 0
    glyph_u8 = RAMP_GLYPHS[dens_u8]

    # 7. Directional contour edges from 2x-oversampled quadrants (higher threshold -> zero jitter)
    q = luma_hi.reshape(n_frames, rows, 2, cols, 2)
    q_tl = q[:, :, 0, :, 0]
    q_tr = q[:, :, 0, :, 1]
    q_bl = q[:, :, 1, :, 0]
    q_br = q[:, :, 1, :, 1]

    gx = (q_tr + q_br) - (q_tl + q_bl)
    gy = (q_bl + q_br) - (q_tl + q_tr)
    agx = np.abs(gx)
    agy = np.abs(gy)
    edge_mask = ((agx + agy) > (hi_white * 0.56)) & (dens_u8 >= 3) & (dens_u8 <= 13)

    vert = edge_mask & (agx > agy * 2.0)
    horiz = edge_mask & (agy > agx * 2.0)
    diag = edge_mask & ~(vert | horiz)
    slash = diag & (((gx > 0) & (gy > 0)) | ((gx < 0) & (gy < 0)))
    bslash = diag & ~slash

    glyph_u8[vert] = G_PIPE
    glyph_u8[horiz] = G_DASH
    glyph_u8[slash] = G_SLASH
    glyph_u8[bslash] = G_BSLASH

    return rgb_u8, dens_u8, glyph_u8, loop_start


def _probe_duration(src_path: Path) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "format=duration", "-of", "default=nw=1:nk=1",
                str(src_path),
            ],
            text=True, timeout=8,
        ).strip()
        return float(out)
    except Exception:
        return 0.0


def convert_video_to_abin(
    src_path: Path,
    abin_path: Path,
    thumb_path: Path | None = None,
    cols: int = DEFAULT_COLS,
    rows: int = DEFAULT_ROWS,
    fps: int = 24,
    max_frames: int = 260,
) -> Path:
    """
    Converts an MP4/WebM/GIF/image into a geometrically accurate (16:9 -> 8x15 cells),
    temporally smooth, seamless-looping .abin cache.
    """
    w2 = cols * 2
    h2 = rows * 2
    # True screen aspect (e.g. 1920x1080 -> 960x540) BEFORE resampling to non-square 2x2 cell grid
    aspect_w = (cols * CELL_W) // 2
    aspect_h = (rows * CELL_H) // 2
    aspect_vf = (
        f"scale={aspect_w}:{aspect_h}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={aspect_w}:{aspect_h},"
        f"scale={w2}:{h2}:flags=area"
    )
    ext = src_path.suffix.lower()

    if ext in {".png", ".jpg", ".jpeg", ".webp"}:
        cmd = [
            "ffmpeg", "-v", "error", "-i", str(src_path),
            "-vf", aspect_vf,
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        if res.returncode != 0 or len(res.stdout) < h2 * w2 * 3:
            err = (res.stderr or b"").decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ffmpeg не смог открыть изображение: {err or res.returncode}")
        raw = res.stdout[: h2 * w2 * 3]
        base = np.frombuffer(raw, dtype=np.uint8).reshape((1, h2, w2, 3)).astype(np.float32)
        n = 96
        t = np.linspace(0, 2 * math.pi, n, endpoint=False, dtype=np.float32)[:, None, None, None]
        pulse = 0.88 + 0.14 * np.sin(t)
        frames_arr = np.clip(base * pulse, 0, 255).astype(np.uint8)
    else:
        dur = _probe_duration(src_path)
        # Для клипов 14..25 сек аккуратно ускоряем полный цикл; длинные ролики (>25 сек)
        # ограничиваем первыми 15 секундами, чтобы конвертация всегда шла за 2-5 сек без зависаний.
        pts_vf = ""
        use_t = []
        if 14.0 < dur <= 25.0:
            target_dur = min(10.5, max_frames / float(fps))
            speed = dur / target_dur
            pts_vf = f"setpts=PTS/{speed:.4f},"
        elif dur > 25.0:
            use_t = ["-t", "15"]
            target_dur = min(10.5, max_frames / float(fps))
            speed = 15.0 / target_dur
            pts_vf = f"setpts=PTS/{speed:.4f},"
        else:
            max_sec = max_frames / float(fps)
            use_t = ["-t", f"{max_sec:.2f}"]

        cmd = [
            "ffmpeg", "-v", "error",
            *use_t,
            "-i", str(src_path),
            "-vf", f"{pts_vf}fps={fps},{aspect_vf}",
            "-frames:v", str(max_frames),
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
        if res.returncode != 0:
            err = (res.stderr or b"").decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ffmpeg ошибка: {err or res.returncode}")
        raw = res.stdout
        frame_bytes = h2 * w2 * 3
        n = len(raw) // frame_bytes
        if n < 1:
            raise RuntimeError(f"Не удалось декодировать кадры из {src_path.name}")
        frames_arr = np.frombuffer(raw[: n * frame_bytes], dtype=np.uint8).reshape((n, h2, w2, 3))

    rgb_u8, dens_u8, glyph_u8, loop_start = _frames_to_ascii_arrays(frames_arr, cols=cols, rows=rows)
    write_abin(abin_path, rgb_u8, dens_u8, glyph_u8, fps=float(fps), loop_start=loop_start)
    if thumb_path is not None:
        render_thumbnail_png(abin_path, thumb_path)
    return abin_path


def build_procedural_abin(
    preset_id: str,
    abin_path: Path,
    thumb_path: Path | None = None,
    cols: int = DEFAULT_COLS,
    rows: int = DEFAULT_ROWS,
) -> Path:
    fps = 24
    n_frames = 144  # 6.0s exact periodic loop

    rgb = np.zeros((n_frames, rows, cols, 3), dtype=np.uint8)
    dens = np.zeros((n_frames, rows, cols), dtype=np.uint8)
    glyph = np.full((n_frames, rows, cols), G_SPACE, dtype=np.uint8)

    if preset_id == "matrix-rain":
        rng = np.random.default_rng(42)
        code_pool = np.array(
            [CHAR_TO_GLYPH[c] for c in "0123456789ABCDEFZ<>+=-:*#$%&@"], dtype=np.uint8
        )
        speeds = rng.choice([1, 2, 3], size=cols, p=[0.35, 0.45, 0.20])
        phases = rng.integers(0, rows, size=cols)
        lengths = rng.integers(9, 26, size=cols)
        char_grid = rng.choice(code_pool, size=(rows, cols))

        yy = np.arange(rows)[:, None]
        for f in range(n_frames):
            # Periodic column head position (loops cleanly over n_frames since 144 = 2 * 72!)
            heads = (phases + f * speeds) % rows
            dist = (heads[None, :] - yy) % rows
            active = dist < lengths[None, :]
            inten = np.where(active, 1.0 - dist / lengths[None, :], 0.0)
            is_head = dist == 0

            d = np.clip(np.rint(inten * 15), 0, 15).astype(np.uint8)
            dens[f] = d

            # Flicker occasional characters
            mut = ((f + yy * 7 + np.arange(cols)[None, :] * 13) % 19) == 0
            cg = np.where(mut, np.roll(char_grid, f, axis=0), char_grid)
            glyph[f] = np.where(d > 0, cg, G_SPACE)

            g_chan = np.clip(inten * 235 + is_head * 60, 0, 255).astype(np.uint8)
            r_chan = np.where(is_head, 215, (inten ** 3 * 70)).astype(np.uint8)
            b_chan = np.where(is_head, 225, (inten ** 2 * 95)).astype(np.uint8)
            rgb[f, ..., 0] = r_chan
            rgb[f, ..., 1] = g_chan
            rgb[f, ..., 2] = b_chan
    else:
        # cyber-vortex: hypnotic 3D ASCII singularity / portal
        yy, xx = np.mgrid[0:rows, 0:cols]
        nx = (xx - cols * 0.5) / (cols * 0.26)
        ny = (yy - rows * 0.46) / (rows * 0.46)
        rad = np.sqrt(nx * nx + ny * ny) + 1e-4
        ang = np.arctan2(ny, nx)

        for f in range(n_frames):
            phase = (2.0 * math.pi * f) / n_frames
            swirl = np.sin(5.0 * ang - 7.5 * np.log(rad + 0.14) - phase * 2.0)
            rings = np.cos(10.0 * rad - phase * 3.0)
            core_glow = np.exp(-rad * 2.1)
            rim = np.exp(-((rad - 0.52) ** 2) * 16.0)

            val = np.clip((swirl * 0.42 + 0.45) * np.exp(-rad * 0.85) + rim * 0.65 + core_glow * 0.55, 0.0, 1.0)
            val = np.where(val < 0.08, 0.0, val)
            d = np.clip(np.rint(val * 15), 0, 15).astype(np.uint8)
            dens[f] = d
            glyph[f] = RAMP_GLYPHS[d]

            # Directional tangent strokes along vortex arms
            arm_edge = (d >= 4) & (d <= 12) & (np.abs(rings) > 0.72)
            tan_ang = (ang + math.pi * 0.5) % math.pi
            glyph[f] = np.where(arm_edge & (tan_ang < 0.35), G_DASH, glyph[f])
            glyph[f] = np.where(arm_edge & (tan_ang > 2.79), G_DASH, glyph[f])
            glyph[f] = np.where(arm_edge & (tan_ang >= 1.22) & (tan_ang <= 1.92), G_PIPE, glyph[f])

            # Rich cyan -> violet -> gold palette
            mix = 0.5 + 0.5 * np.sin(3.0 * ang + phase - rad * 2.5)
            r_c = np.clip(val * (90 + 165 * mix) + rim * 70, 0, 255).astype(np.uint8)
            g_c = np.clip(val * (210 - 80 * mix) + core_glow * 90, 0, 255).astype(np.uint8)
            b_c = np.clip(val * 255, 0, 255).astype(np.uint8)
            rgb[f, ..., 0] = np.where(d > 0, r_c, 0)
            rgb[f, ..., 1] = np.where(d > 0, g_c, 0)
            rgb[f, ..., 2] = np.where(d > 0, b_c, 0)

    write_abin(abin_path, rgb, dens, glyph, fps=float(fps))
    if thumb_path is not None:
        render_thumbnail_png(abin_path, thumb_path)
    return abin_path


def ensure_item_cached(item: dict) -> Path:
    abin = Path(item["abin"])
    thumb = Path(item["thumb"])
    if abin.is_file():
        if not thumb.is_file() and getpass_user() != "greeter":
            render_thumbnail_png(abin, thumb)
        return abin
    if item["kind"] == "procedural":
        return build_procedural_abin(item["id"], abin, thumb)
    return convert_video_to_abin(Path(item["source"]), abin, thumb)


def sync_greeter_cache(cfg: dict | None = None) -> None:
    """If /var/cache/ascii-lock exists & is writable, mirrors config, theme & caches for greetd."""
    sys_dir = Path("/var/cache/ascii-lock")
    if getpass_user() == "greeter" or not sys_dir.is_dir() or not os.access(sys_dir, os.W_OK):
        return
    try:
        if cfg is None:
            cfg = load_config()
        (sys_dir / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        pal = load_active_theme_colors()
        write_runtime_conf(cfg, greeter=True)
        (sys_dir / "theme.json").write_text(json.dumps(pal, ensure_ascii=False, indent=2), encoding="utf-8")

        user_cache = Path.home() / ".cache" / "ascii-lock"
        if user_cache.is_dir():
            for f in user_cache.glob("*.bin"):
                dst = sys_dir / f.name
                if not dst.is_file() or dst.stat().st_mtime < f.stat().st_mtime:
                    shutil.copy2(f, dst)
                    dst.chmod(0o644)
            for f in user_cache.glob("*.abin"):
                dst = sys_dir / f.name
                if not dst.is_file() or dst.stat().st_mtime < f.stat().st_mtime:
                    shutil.copy2(f, dst)
                    dst.chmod(0o644)
        write_runtime_conf(cfg, greeter=True)
    except OSError:
        pass


def pick_animation_for_session(override_id: str | None = None) -> tuple[AsciiAnimation, dict]:
    """Selects (random or pinned) animation, ensures its .abin cache exists, and opens memmap."""
    cfg = load_config()
    catalog = list_catalog(cfg)
    if not catalog:
        cache_dir = get_cache_dir()
        abin = build_procedural_abin(
            "cyber-vortex",
            cache_dir / f"cyber-vortex-{DEFAULT_COLS}x{DEFAULT_ROWS}.abin",
        )
        return AsciiAnimation(abin), {"id": "cyber-vortex", "title": "Кибер-вихрь"}

    chosen = None
    if override_id:
        chosen = next((it for it in catalog if it["id"] == override_id), None)

    if chosen is None:
        if cfg.get("random", True):
            videos = [it for it in catalog if it["kind"] == "video"]
            pool = videos if videos else catalog
            last_id = cfg.get("last_played", "")
            non_repeat = [it for it in pool if it["id"] != last_id] if len(pool) > 1 else pool
            chosen = random.choice(non_repeat)
            if getpass_user() != "greeter":
                cfg["last_played"] = chosen["id"]
                try:
                    save_config(cfg)
                except Exception:
                    pass
        else:
            sel = cfg.get("selected", "")
            chosen = next((it for it in catalog if it["id"] == sel), None)
            if chosen is None:
                chosen = catalog[0]

    abin_path = ensure_item_cached(chosen)
    return AsciiAnimation(abin_path), chosen


def import_user_video(src_file: Path) -> dict:
    """Copies a video/GIF/image into video_dir, pre-bakes its .abin + thumbnail, and returns catalog item."""
    cfg = load_config()
    vdir = Path(cfg.get("video_dir", str(default_video_dir()))).expanduser()
    vdir.mkdir(parents=True, exist_ok=True)
    dst = vdir / src_file.name
    if src_file.resolve() != dst.resolve():
        shutil.copy2(src_file, dst)

    item_id = slugify_stem(dst.stem)
    cache_dir = get_cache_dir()
    abin = cache_dir / f"{item_id}-{DEFAULT_COLS}x{DEFAULT_ROWS}.abin"
    thumb = cache_dir / f"{item_id}.png"
    convert_video_to_abin(dst, abin, thumb)
    write_runtime_conf(cfg)
    sync_greeter_cache(cfg)
    return {
        "id": item_id,
        "title": nice_title_for(item_id, cfg),
        "kind": "video",
        "source": str(dst),
        "abin": str(abin),
        "thumb": str(thumb),
        "cached": True,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="ASCII Lock video cache manager")
    ap.add_argument("--build-all", action="store_true", help="Pre-bake all videos & procedural presets")
    ap.add_argument("--sync-greeter", action="store_true", help="Mirror caches/theme to /var/cache/ascii-lock")
    ap.add_argument("--import-video", type=str, help="Import and convert a video/GIF file")
    ap.add_argument("--write-conf", action="store_true", help="Regenerate lock.conf for native ascii-lock")
    args = ap.parse_args()

    if args.write_conf:
        write_runtime_conf(load_config())
        return

    build_glyph_atlas()
    cfg = load_config()
    if not (Path.home() / ".config" / "ascii-lock" / "config.json").is_file():
        save_config(cfg)

    if args.import_video:
        it = import_user_video(Path(args.import_video))
        print(f"Imported {it['id']} -> {it['abin']}")
        return

    if args.build_all:
        cat = list_catalog(cfg)
        for it in cat:
            t_abin = Path(it["abin"])
            t_thumb = Path(it["thumb"])
            if it["kind"] == "procedural":
                build_procedural_abin(it["id"], t_abin, t_thumb)
                print(f"[ok] procedural: {it['id']} ({it['title']})")
            else:
                convert_video_to_abin(Path(it["source"]), t_abin, t_thumb)
                print(f"[ok] video:      {it['id']} ({it['title']})")
        write_runtime_conf(cfg)
        sync_greeter_cache(cfg)
        return

    if args.sync_greeter:
        sync_greeter_cache(cfg)


if __name__ == "__main__":
    main()
