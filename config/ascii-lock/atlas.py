#!/usr/bin/env python3
"""
Glyph table, L1-cache-resident 8x15 glyph atlas generator, and ctypes wrapper
around ascii_core.so.
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import numpy as np

CELL_W = 8
CELL_H = 15
DEFAULT_COLS = 240  # 240 * 8  = 1920
DEFAULT_ROWS = 72   # 72  * 15 = 1080

# 0..94: standard printable ASCII (32..126)
ASCII_CHARS = "".join(chr(c) for c in range(32, 127))
# 95..122: box-drawing, blocks, password bullet & UI markers (28 chars)
BOX_CHARS = "┌─┐│└┘├┤┬┴┼╔═╗║╚╝╡╞•█▓▒░◆▸◂▪"
# 121..186: Russian Cyrillic uppercase & lowercase (66 chars)
CYR_UPPER = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
CYR_LOWER = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"

GLYPH_CHARS = ASCII_CHARS + BOX_CHARS + CYR_UPPER + CYR_LOWER
NUM_GLYPHS = len(GLYPH_CHARS)  # 187 (< 255; 255 = transparent sentinel)
NO_GLYPH = 255

CHAR_TO_GLYPH: dict[str, int] = {ch: i for i, ch in enumerate(GLYPH_CHARS)}

# 16-step ASCII density ramp from empty dark (' ') to dense bright ('@')
RAMP_STR = " .':,-~=+*xX#$%@"
RAMP_GLYPHS = np.array([CHAR_TO_GLYPH[c] for c in RAMP_STR], dtype=np.uint8)

G_SPACE = CHAR_TO_GLYPH[" "]
G_DASH = CHAR_TO_GLYPH["-"]
G_PIPE = CHAR_TO_GLYPH["|"]
G_SLASH = CHAR_TO_GLYPH["/"]
G_BSLASH = CHAR_TO_GLYPH["\\"]

ATLAS_VERSION = 4


def glyph_id(ch: str) -> int:
    return CHAR_TO_GLYPH.get(ch, CHAR_TO_GLYPH.get(ch.upper(), G_SPACE))


def encode_text(text: str) -> list[int]:
    return [glyph_id(ch) for ch in text]


def _draw_synthetic_glyph(ch: str) -> np.ndarray | None:
    """Pixel-perfect seamless box-drawing & block glyphs on CELL_W x CELL_H."""
    g = np.zeros((CELL_H, CELL_W), dtype=np.uint8)
    mx = CELL_W // 2      # 4
    my = CELL_H // 2      # 7

    def hline(x0: int, x1: int, y: int, val: int = 255):
        if 0 <= y < CELL_H:
            g[y, max(0, x0):min(CELL_W, x1)] = np.maximum(g[y, max(0, x0):min(CELL_W, x1)], val)

    def vline(x: int, y0: int, y1: int, val: int = 255):
        if 0 <= x < CELL_W:
            g[max(0, y0):min(CELL_H, y1), x] = np.maximum(g[max(0, y0):min(CELL_H, y1), x], val)

    # Single-line box drawing
    if ch == "─":
        hline(0, CELL_W, my)
        hline(0, CELL_W, my - 1, 90)
        return g
    if ch == "│":
        vline(mx, 0, CELL_H)
        vline(mx - 1, 0, CELL_H, 90)
        return g
    if ch == "┌":
        hline(mx, CELL_W, my)
        vline(mx, my, CELL_H)
        return g
    if ch == "┐":
        hline(0, mx + 1, my)
        vline(mx, my, CELL_H)
        return g
    if ch == "└":
        hline(mx, CELL_W, my)
        vline(mx, 0, my + 1)
        return g
    if ch == "┘":
        hline(0, mx + 1, my)
        vline(mx, 0, my + 1)
        return g
    if ch == "├":
        vline(mx, 0, CELL_H)
        hline(mx, CELL_W, my)
        return g
    if ch == "┤":
        vline(mx, 0, CELL_H)
        hline(0, mx + 1, my)
        return g
    if ch == "┬":
        hline(0, CELL_W, my)
        vline(mx, my, CELL_H)
        return g
    if ch == "┴":
        hline(0, CELL_W, my)
        vline(mx, 0, my + 1)
        return g
    if ch == "┼":
        hline(0, CELL_W, my)
        vline(mx, 0, CELL_H)
        return g

    # Double-line box drawing
    if ch == "═":
        hline(0, CELL_W, my - 1)
        hline(0, CELL_W, my + 1)
        return g
    if ch == "║":
        vline(mx - 1, 0, CELL_H)
        vline(mx + 1, 0, CELL_H)
        return g
    if ch == "╔":
        hline(mx - 1, CELL_W, my - 1)
        hline(mx + 1, CELL_W, my + 1)
        vline(mx - 1, my - 1, CELL_H)
        vline(mx + 1, my + 1, CELL_H)
        return g
    if ch == "╗":
        hline(0, mx + 2, my - 1)
        hline(0, mx, my + 1)
        vline(mx + 1, my - 1, CELL_H)
        vline(mx - 1, my + 1, CELL_H)
        return g
    if ch == "╚":
        hline(mx + 1, CELL_W, my - 1)
        hline(mx - 1, CELL_W, my + 1)
        vline(mx - 1, 0, my + 2)
        vline(mx + 1, 0, my)
        return g
    if ch == "╝":
        hline(0, mx, my - 1)
        hline(0, mx + 2, my + 1)
        vline(mx - 1, 0, my)
        vline(mx + 1, 0, my + 2)
        return g
    if ch == "╡":
        hline(0, mx + 1, my - 1)
        hline(0, mx + 1, my + 1)
        vline(mx + 1, 3, CELL_H - 3)
        return g
    if ch == "╞":
        hline(mx, CELL_W, my - 1)
        hline(mx, CELL_W, my + 1)
        vline(mx - 1, 3, CELL_H - 3)
        return g

    # Blocks & markers
    if ch == "█":
        g[:, :] = 255
        return g
    if ch == "▓":
        g[:, :] = 190
        g[::2, ::2] = 240
        return g
    if ch == "▒":
        g[::2, ::2] = 210
        g[1::2, 1::2] = 210
        return g
    if ch == "░":
        g[::2, ::2] = 135
        return g
    if ch == "•":
        yy, xx = np.ogrid[:CELL_H, :CELL_W]
        dist = np.sqrt((xx - 3.5) ** 2 + (yy - 7.0) ** 2)
        g[:, :] = np.clip((3.1 - dist) * 180.0, 0, 255).astype(np.uint8)
        return g
    if ch == "◆":
        yy, xx = np.ogrid[:CELL_H, :CELL_W]
        md = np.abs(xx - 3.5) * 1.2 + np.abs(yy - 7.0) * 0.85
        g[:, :] = np.clip((3.6 - md) * 180.0, 0, 255).astype(np.uint8)
        return g
    if ch == "▪":
        g[5:10, 2:6] = 245
        return g
    return None


def build_glyph_atlas(cache_dir: Path | None = None) -> np.ndarray:
    """Returns contiguous uint8 array of shape (NUM_GLYPHS, CELL_H, CELL_W)."""
    if cache_dir is None:
        cache_dir = Path(os.environ.get("ASCII_LOCK_CACHE", Path.home() / ".cache" / "ascii-lock"))
    atlas_file = cache_dir / f"atlas-{CELL_W}x{CELL_H}-v{ATLAS_VERSION}.bin"
    expected_bytes = NUM_GLYPHS * CELL_H * CELL_W

    if atlas_file.is_file() and atlas_file.stat().st_size == expected_bytes:
        return np.fromfile(atlas_file, dtype=np.uint8).reshape((NUM_GLYPHS, CELL_H, CELL_W))

    # Also check shared system cache (for greetd user)
    sys_atlas = Path("/var/cache/ascii-lock") / atlas_file.name
    if sys_atlas.is_file() and sys_atlas.stat().st_size == expected_bytes:
        return np.fromfile(sys_atlas, dtype=np.uint8).reshape((NUM_GLYPHS, CELL_H, CELL_W))

    import cairo
    import gi
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo

    atlas = np.zeros((NUM_GLYPHS, CELL_H, CELL_W), dtype=np.uint8)
    surf = cairo.ImageSurface(cairo.FORMAT_A8, CELL_W, CELL_H)
    cr = cairo.Context(surf)
    layout = PangoCairo.create_layout(cr)

    font_desc = Pango.FontDescription.from_string("JetBrainsMono Nerd Font Bold 9.2")
    layout.set_font_description(font_desc)
    stride = surf.get_stride()

    for idx, ch in enumerate(GLYPH_CHARS):
        if ch == " ":
            continue
        syn = _draw_synthetic_glyph(ch)
        if syn is not None:
            atlas[idx] = syn
            continue

        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)

        layout.set_text(ch, -1)
        _ink, logical = layout.get_pixel_extents()
        x = (CELL_W - logical.width) * 0.5 - logical.x
        y = (CELL_H - logical.height) * 0.5 - logical.y
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, layout)
        surf.flush()

        raw = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape((CELL_H, stride))[:, :CELL_W]
        # Crisp phosphor boost so strokes read sharply at 8x15
        boosted = np.clip(raw.astype(np.uint16) * 370 // 256, 0, 255).astype(np.uint8)
        atlas[idx] = boosted

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        atlas.tofile(atlas_file)
    except OSError:
        pass
    return atlas


class AsciiParticleStruct(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_float),
        ("y", ctypes.c_float),
        ("vx", ctypes.c_float),
        ("vy", ctypes.c_float),
        ("delay", ctypes.c_float),
        ("life", ctypes.c_float),
        ("max_life", ctypes.c_float),
        ("rgb", ctypes.c_uint32),
        ("bg_argb", ctypes.c_uint32),
        ("glyph", ctypes.c_uint8),
        ("pad", ctypes.c_uint8 * 3),
    ]


PARTICLE_DTYPE = np.dtype(
    [
        ("x", np.float32),
        ("y", np.float32),
        ("vx", np.float32),
        ("vy", np.float32),
        ("delay", np.float32),
        ("life", np.float32),
        ("max_life", np.float32),
        ("rgb", np.uint32),
        ("bg_argb", np.uint32),
        ("glyph", np.uint8),
        ("pad", np.uint8, (3,)),
    ],
    align=True,
)


def load_core_lib() -> ctypes.CDLL:
    here = Path(__file__).resolve().parent
    candidates = [
        here / "ascii_core.so",
        Path("/usr/local/share/ascii-lock/ascii_core.so"),
    ]
    so_path = next((p for p in candidates if p.is_file()), candidates[0])
    lib = ctypes.CDLL(str(so_path))

    u8_p = ctypes.POINTER(ctypes.c_uint8)
    u32_p = ctypes.POINTER(ctypes.c_uint32)

    lib.capture_screen_bgra.argtypes = [u8_p, ctypes.c_int, ctypes.c_int]
    lib.capture_screen_bgra.restype = ctypes.c_int

    lib.analyze_bgra_cells.argtypes = [
        u8_p, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        u8_p, u8_p, u8_p,
        u8_p, ctypes.c_int,
        ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8,
    ]
    lib.analyze_bgra_cells.restype = None

    lib.render_lock_frame.argtypes = [
        u32_p, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        u8_p, ctypes.c_int,
        u8_p, ctypes.c_int,
        ctypes.c_int, ctypes.c_float,
        u32_p,
        u8_p, u8_p, u8_p,
        u8_p, u8_p, u8_p,
        ctypes.c_int,
        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_int,
        u8_p, u32_p, u32_p,
    ]
    lib.render_lock_frame.restype = None

    lib.step_and_render_particles.argtypes = [
        u32_p, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int,
        u8_p, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_int,
        ctypes.c_float, ctypes.c_float, ctypes.c_float,
        ctypes.c_uint32,
    ]
    lib.step_and_render_particles.restype = ctypes.c_int

    return lib
