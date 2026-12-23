#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#ifdef _OPENMP
#include <omp.h>
#endif

#include "wlr-screencopy-client.h"

static float g_sin_lut[64];
static int g_lut_ready = 0;

static void ensure_lut(void) {
    if (g_lut_ready) return;
    for (int i = 0; i < 64; i++) {
        g_sin_lut[i] = sinf((float)i * (6.2831853f / 64.0f));
    }
    g_lut_ready = 1;
}

/* DRM / wl_shm 32-bit formats */
#define FMT_ARGB8888 0
#define FMT_XRGB8888 1
#define FMT_ABGR8888 0x34324241u
#define FMT_XBGR8888 0x34324258u

typedef struct {
    struct wl_shm *shm;
    struct wl_output *output;
    struct zwlr_screencopy_manager_v1 *mgr;
    uint32_t mgr_ver;

    int have_format;
    uint32_t fmt;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t y_invert;

    int fd;
    size_t buf_size;
    uint8_t *shm_data;
    struct wl_shm_pool *pool;
    struct wl_buffer *wl_buf;

    int copy_sent;
    int done;   /* 1 = ready, -1 = failed */
} CaptureCtx;

static int is_supported_fmt(uint32_t fmt) {
    return (fmt == FMT_ARGB8888 || fmt == FMT_XRGB8888 ||
            fmt == FMT_ABGR8888 || fmt == FMT_XBGR8888);
}

static void start_frame_copy(CaptureCtx *ctx, struct zwlr_screencopy_frame_v1 *frame) {
    if (ctx->copy_sent || !ctx->have_format || !ctx->shm) {
        if (!ctx->have_format) ctx->done = -1;
        return;
    }
    ctx->copy_sent = 1;
    ctx->buf_size = (size_t)ctx->stride * (size_t)ctx->height;
    if (ctx->buf_size == 0) {
        ctx->done = -1;
        return;
    }
    ctx->fd = memfd_create("ascii-lock-screencopy", MFD_CLOEXEC);
    if (ctx->fd < 0) {
        ctx->done = -1;
        return;
    }
    if (ftruncate(ctx->fd, (off_t)ctx->buf_size) < 0) {
        ctx->done = -1;
        return;
    }
    ctx->shm_data = mmap(NULL, ctx->buf_size, PROT_READ | PROT_WRITE, MAP_SHARED, ctx->fd, 0);
    if (ctx->shm_data == MAP_FAILED) {
        ctx->shm_data = NULL;
        ctx->done = -1;
        return;
    }
    ctx->pool = wl_shm_create_pool(ctx->shm, ctx->fd, (int32_t)ctx->buf_size);
    ctx->wl_buf = wl_shm_pool_create_buffer(
        ctx->pool, 0, (int32_t)ctx->width, (int32_t)ctx->height,
        (int32_t)ctx->stride, ctx->fmt
    );
    zwlr_screencopy_frame_v1_copy(frame, ctx->wl_buf);
}

static void on_frame_buffer(void *data, struct zwlr_screencopy_frame_v1 *frame,
                            uint32_t format, uint32_t width, uint32_t height, uint32_t stride) {
    CaptureCtx *ctx = (CaptureCtx *)data;
    if (is_supported_fmt(format)) {
        /* Prefer XRGB8888/ARGB8888 if offered, otherwise accept XBGR/ABGR */
        if (!ctx->have_format || format == FMT_XRGB8888 || format == FMT_ARGB8888) {
            ctx->have_format = 1;
            ctx->fmt = format;
            ctx->width = width;
            ctx->height = height;
            ctx->stride = stride;
        }
    }
    if (ctx->mgr_ver < 3 && ctx->have_format && !ctx->copy_sent) {
        start_frame_copy(ctx, frame);
    }
}

static void on_frame_flags(void *data, struct zwlr_screencopy_frame_v1 *frame, uint32_t flags) {
    (void)frame;
    CaptureCtx *ctx = (CaptureCtx *)data;
    ctx->y_invert = (flags & ZWLR_SCREENCOPY_FRAME_V1_FLAGS_Y_INVERT) ? 1u : 0u;
}

static void on_frame_ready(void *data, struct zwlr_screencopy_frame_v1 *frame,
                           uint32_t tv_sec_hi, uint32_t tv_sec_lo, uint32_t tv_nsec) {
    (void)frame; (void)tv_sec_hi; (void)tv_sec_lo; (void)tv_nsec;
    CaptureCtx *ctx = (CaptureCtx *)data;
    ctx->done = 1;
}

static void on_frame_failed(void *data, struct zwlr_screencopy_frame_v1 *frame) {
    (void)frame;
    CaptureCtx *ctx = (CaptureCtx *)data;
    ctx->done = -1;
}

static void on_frame_damage(void *data, struct zwlr_screencopy_frame_v1 *frame,
                            uint32_t x, uint32_t y, uint32_t width, uint32_t height) {
    (void)data; (void)frame; (void)x; (void)y; (void)width; (void)height;
}

static void on_frame_dmabuf(void *data, struct zwlr_screencopy_frame_v1 *frame,
                            uint32_t format, uint32_t width, uint32_t height) {
    (void)data; (void)frame; (void)format; (void)width; (void)height;
}

static void on_frame_buffer_done(void *data, struct zwlr_screencopy_frame_v1 *frame) {
    CaptureCtx *ctx = (CaptureCtx *)data;
    start_frame_copy(ctx, frame);
}

static const struct zwlr_screencopy_frame_v1_listener frame_listener = {
    .buffer = on_frame_buffer,
    .flags = on_frame_flags,
    .ready = on_frame_ready,
    .failed = on_frame_failed,
    .damage = on_frame_damage,
    .linux_dmabuf = on_frame_dmabuf,
    .buffer_done = on_frame_buffer_done,
};

static void on_global(void *data, struct wl_registry *reg, uint32_t name,
                      const char *interface, uint32_t version) {
    CaptureCtx *ctx = (CaptureCtx *)data;
    if (strcmp(interface, wl_shm_interface.name) == 0) {
        ctx->shm = wl_registry_bind(reg, name, &wl_shm_interface, 1);
    } else if (strcmp(interface, wl_output_interface.name) == 0 && !ctx->output) {
        ctx->output = wl_registry_bind(reg, name, &wl_output_interface, 1);
    } else if (strcmp(interface, zwlr_screencopy_manager_v1_interface.name) == 0) {
        uint32_t v = version < 3 ? version : 3;
        ctx->mgr_ver = v;
        ctx->mgr = wl_registry_bind(reg, name, &zwlr_screencopy_manager_v1_interface, v);
    }
}

static void on_global_remove(void *data, struct wl_registry *reg, uint32_t name) {
    (void)data; (void)reg; (void)name;
}

static const struct wl_registry_listener reg_listener = {
    .global = on_global,
    .global_remove = on_global_remove,
};

/*
 * Captures the primary Wayland output via zwlr_screencopy_manager_v1 into
 * Cairo FORMAT_ARGB32 bytes ([B, G, R, 255] on little-endian) scaled to dst_w x dst_h.
 * Zero clipboard interaction, zero disk writes, ~3ms latency.
 * Returns 0 on success, negative on failure.
 */
int capture_screen_bgra(uint8_t *out_bgra, int dst_w, int dst_h) {
    if (!out_bgra || dst_w <= 0 || dst_h <= 0) return -1;

    struct wl_display *dpy = wl_display_connect(NULL);
    if (!dpy) return -2;

    CaptureCtx ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.fd = -1;

    struct wl_registry *reg = wl_display_get_registry(dpy);
    wl_registry_add_listener(reg, &reg_listener, &ctx);
    wl_display_roundtrip(dpy);

    int rc = -3;
    struct zwlr_screencopy_frame_v1 *frame = NULL;
    if (!ctx.shm || !ctx.output || !ctx.mgr) {
        goto cleanup;
    }

    frame = zwlr_screencopy_manager_v1_capture_output(ctx.mgr, 0, ctx.output);
    zwlr_screencopy_frame_v1_add_listener(frame, &frame_listener, &ctx);
    wl_display_flush(dpy);

    int wl_fd = wl_display_get_fd(dpy);
    int elapsed_ms = 0;
    while (ctx.done == 0 && elapsed_ms < 500) {
        int prepared = 0;
        while (wl_display_prepare_read(dpy) != 0) {
            if (wl_display_dispatch_pending(dpy) < 0) {
                ctx.done = -1;
                break;
            }
        }
        if (ctx.done == 0) prepared = 1;
        if (ctx.done != 0) {
            if (prepared) wl_display_cancel_read(dpy);
            break;
        }
        wl_display_flush(dpy);
        struct pollfd pfd = { .fd = wl_fd, .events = POLLIN };
        int pr = poll(&pfd, 1, 50);
        if (pr > 0) {
            if (wl_display_read_events(dpy) < 0 || wl_display_dispatch_pending(dpy) < 0) {
                ctx.done = -1;
                break;
            }
        } else {
            wl_display_cancel_read(dpy);
            elapsed_ms += 50;
        }
    }

    if (ctx.done == 1 && ctx.shm_data && ctx.width > 0 && ctx.height > 0) {
        int swap_rb = (ctx.fmt == FMT_ABGR8888 || ctx.fmt == FMT_XBGR8888);
        uint32_t sw = ctx.width;
        uint32_t sh = ctx.height;
        uint32_t stride = ctx.stride;

        if ((int)sw == dst_w && (int)sh == dst_h && !swap_rb && !ctx.y_invert) {
            for (int y = 0; y < dst_h; y++) {
                const uint8_t *src = ctx.shm_data + (size_t)y * stride;
                uint8_t *dst = out_bgra + (size_t)y * (size_t)dst_w * 4;
                memcpy(dst, src, (size_t)dst_w * 4);
                for (int x = 0; x < dst_w; x++) {
                    dst[x * 4 + 3] = 255;
                }
            }
        } else {
            for (int y = 0; y < dst_h; y++) {
                uint32_t sy = (uint32_t)(((uint64_t)y * sh) / (uint32_t)dst_h);
                if (sy >= sh) sy = sh - 1;
                if (ctx.y_invert) sy = (sh - 1) - sy;
                const uint8_t *src_row = ctx.shm_data + (size_t)sy * stride;
                uint8_t *dst_row = out_bgra + (size_t)y * (size_t)dst_w * 4;
                for (int x = 0; x < dst_w; x++) {
                    uint32_t sx = (uint32_t)(((uint64_t)x * sw) / (uint32_t)dst_w);
                    if (sx >= sw) sx = sw - 1;
                    const uint8_t *p = src_row + sx * 4;
                    if (swap_rb) {
                        dst_row[x * 4 + 0] = p[2];
                        dst_row[x * 4 + 1] = p[1];
                        dst_row[x * 4 + 2] = p[0];
                        dst_row[x * 4 + 3] = 255;
                    } else {
                        dst_row[x * 4 + 0] = p[0];
                        dst_row[x * 4 + 1] = p[1];
                        dst_row[x * 4 + 2] = p[2];
                        dst_row[x * 4 + 3] = 255;
                    }
                }
            }
        }
        rc = 0;
    }

cleanup:
    if (frame) zwlr_screencopy_frame_v1_destroy(frame);
    if (ctx.wl_buf) wl_buffer_destroy(ctx.wl_buf);
    if (ctx.pool) wl_shm_pool_destroy(ctx.pool);
    if (ctx.shm_data) munmap(ctx.shm_data, ctx.buf_size);
    if (ctx.fd >= 0) close(ctx.fd);
    if (ctx.mgr) zwlr_screencopy_manager_v1_destroy(ctx.mgr);
    if (ctx.output) wl_output_destroy(ctx.output);
    if (ctx.shm) wl_shm_destroy(ctx.shm);
    if (reg) wl_registry_destroy(reg);
    wl_display_disconnect(dpy);
    return rc;
}

static inline uint8_t clamp_u8(int v) {
    return v < 0 ? 0 : (v > 255 ? 255 : (uint8_t)v);
}

/*
 * Analyzes a w x h BGRA buffer into cols x rows ASCII cells:
 * - out_rgb: 3 bytes per cell (R, G, B), subtly boosted so desktop structure reads cleanly
 * - out_dens: 1 byte per cell (0 .. ramp_len - 1)
 * - out_glyph: 1 byte per cell (glyph index in atlas, including edge strokes '|', '-', '/', '\\')
 */
void analyze_bgra_cells(
    const uint8_t *bgra, int w, int h,
    int cols, int rows, int cell_w, int cell_h,
    uint8_t *out_rgb, uint8_t *out_dens, uint8_t *out_glyph,
    const uint8_t *ramp_glyphs, int ramp_len,
    uint8_t g_dash, uint8_t g_pipe, uint8_t g_slash, uint8_t g_bslash
) {
    int half_w = cell_w / 2;
    int half_h = cell_h / 2;
    if (half_w < 1) half_w = 1;
    if (half_h < 1) half_h = 1;

    for (int cy = 0; cy < rows; cy++) {
        int y0 = cy * cell_h;
        for (int cx = 0; cx < cols; cx++) {
            int x0 = cx * cell_w;
            int idx = cy * cols + cx;

            int sum_r = 0, sum_g = 0, sum_b = 0;
            int q_tl = 0, q_tr = 0, q_bl = 0, q_br = 0;
            int n_tl = 0, n_tr = 0, n_bl = 0, n_br = 0;
            int count = 0;

            for (int dy = 0; dy < cell_h && (y0 + dy) < h; dy++) {
                const uint8_t *row_p = bgra + ((size_t)(y0 + dy) * (size_t)w + (size_t)x0) * 4;
                for (int dx = 0; dx < cell_w && (x0 + dx) < w; dx++) {
                    int b = row_p[dx * 4 + 0];
                    int g = row_p[dx * 4 + 1];
                    int r = row_p[dx * 4 + 2];
                    sum_r += r;
                    sum_g += g;
                    sum_b += b;
                    int luma = (77 * r + 150 * g + 29 * b) >> 8;
                    if (dy < half_h) {
                        if (dx < half_w) { q_tl += luma; n_tl++; }
                        else { q_tr += luma; n_tr++; }
                    } else {
                        if (dx < half_w) { q_bl += luma; n_bl++; }
                        else { q_br += luma; n_br++; }
                    }
                    count++;
                }
            }
            if (count == 0) count = 1;
            int r = sum_r / count;
            int g = sum_g / count;
            int b = sum_b / count;
            int luma = (77 * r + 150 * g + 29 * b) >> 8;

            /* Gentle gamma/contrast lift so mid-dark windows remain visible in ASCII */
            int lift_r = clamp_u8((r * 290) >> 8);
            int lift_g = clamp_u8((g * 290) >> 8);
            int lift_b = clamp_u8((b * 290) >> 8);
            out_rgb[idx * 3 + 0] = (uint8_t)lift_r;
            out_rgb[idx * 3 + 1] = (uint8_t)lift_g;
            out_rgb[idx * 3 + 2] = (uint8_t)lift_b;

            int d = (luma * (ramp_len - 1) + 110) / 245;
            if (d < 0) d = 0;
            if (d >= ramp_len) d = ramp_len - 1;
            /* Ensure non-black desktop areas get at least a faint dot */
            if (d == 0 && luma > 10 && ramp_len > 1) d = 1;
            out_dens[idx] = (uint8_t)d;

            if (n_tl > 0) q_tl /= n_tl;
            if (n_tr > 0) q_tr /= n_tr;
            if (n_bl > 0) q_bl /= n_bl;
            if (n_br > 0) q_br /= n_br;

            int gx = (q_tr + q_br) - (q_tl + q_bl);
            int gy = (q_bl + q_br) - (q_tl + q_tr);
            int agx = gx < 0 ? -gx : gx;
            int agy = gy < 0 ? -gy : gy;

            uint8_t ch = ramp_glyphs[d];
            if (agx + agy > 95) {
                if (agx > agy * 2) {
                    ch = g_pipe;
                } else if (agy > agx * 2) {
                    ch = g_dash;
                } else if ((gx > 0 && gy > 0) || (gx < 0 && gy < 0)) {
                    ch = g_slash;
                } else {
                    ch = g_bslash;
                }
            }
            out_glyph[idx] = ch;
        }
    }
}

static inline void apply_color_mode(
    int r, int g, int b, int color_mode,
    int acc_r, int acc_g, int acc_b,
    int fg_r, int fg_g, int fg_b,
    int *out_r, int *out_g, int *out_b
) {
    if (color_mode == 0) {
        *out_r = r; *out_g = g; *out_b = b;
        return;
    }
    int luma = (77 * r + 150 * g + 29 * b) >> 8;
    /* Theme-tinted ramp: shadows -> accent, highlights -> accent/fg mix */
    int tr, tg, tb;
    if (luma < 170) {
        int f = (luma * 256) / 170;
        tr = (acc_r * f) >> 8;
        tg = (acc_g * f) >> 8;
        tb = (acc_b * f) >> 8;
    } else {
        int f = ((luma - 170) * 256) / 85;
        tr = acc_r + (((fg_r - acc_r) * f) >> 8);
        tg = acc_g + (((fg_g - acc_g) * f) >> 8);
        tb = acc_b + (((fg_b - acc_b) * f) >> 8);
    }
    if (color_mode == 1) {
        *out_r = clamp_u8(tr);
        *out_g = clamp_u8(tg);
        *out_b = clamp_u8(tb);
    } else {
        /* Blend: 62% original video color + 38% active theme tint */
        *out_r = clamp_u8((r * 159 + tr * 97) >> 8);
        *out_g = clamp_u8((g * 159 + tg * 97) >> 8);
        *out_b = clamp_u8((b * 159 + tb * 97) >> 8);
    }
}

/*
 * Renders a full lock/greeter frame into out_argb (w * h uint32_t, Cairo ARGB32).
 * stage 1: Live Desktop pixels -> Desktop ASCII crystallization
 * stage 2: Desktop ASCII -> Video Frame 0 morph (smoothly stepping density & colors)
 * stage 3: Live Video ASCII playback
 * Also composites HUD box background + HUD glyphs and optional CRT scanlines.
 */
void render_lock_frame(
    uint32_t *out_argb, int w, int h,
    int cols, int rows, int cell_w, int cell_h,
    const uint8_t *atlas, int num_glyphs,
    const uint8_t *ramp_glyphs, int ramp_len,
    int stage, float progress,
    const uint32_t *desktop_argb,
    const uint8_t *desk_rgb, const uint8_t *desk_dens, const uint8_t *desk_glyph,
    const uint8_t *vid_rgb, const uint8_t *vid_dens, const uint8_t *vid_glyph,
    int color_mode,
    uint32_t bg_hex, uint32_t accent_hex, uint32_t fg_hex,
    int scanlines,
    const uint8_t *hud_glyph, const uint32_t *hud_fg, const uint32_t *hud_bg
) {
    int bg_r = (bg_hex >> 16) & 0xFF;
    int bg_g = (bg_hex >> 8) & 0xFF;
    int bg_b = bg_hex & 0xFF;

    int acc_r = (accent_hex >> 16) & 0xFF;
    int acc_g = (accent_hex >> 8) & 0xFF;
    int acc_b = accent_hex & 0xFF;

    int fg_r = (fg_hex >> 16) & 0xFF;
    int fg_g = (fg_hex >> 8) & 0xFF;
    int fg_b = fg_hex & 0xFF;

    int glyph_stride = cell_w * cell_h;
    float inv_cols = cols > 1 ? 1.0f / (float)(cols - 1) : 1.0f;
    float inv_rows = rows > 1 ? 1.0f / (float)(rows - 1) : 1.0f;

    /* Fill leftover margins if w > cols*cell_w or h > rows*cell_h */
    int grid_w = cols * cell_w;
    int grid_h = rows * cell_h;
    uint32_t bg_px = 0xFF000000u | ((uint32_t)bg_r << 16) | ((uint32_t)bg_g << 8) | (uint32_t)bg_b;
    if (grid_w < w || grid_h < h) {
        for (int i = 0; i < w * h; i++) out_argb[i] = bg_px;
    }

#ifdef _OPENMP
#pragma omp parallel for schedule(static)
#endif
    for (int cy = 0; cy < rows; cy++) {
        int y0 = cy * cell_h;
        float ny = (float)cy * inv_rows - 0.5f;

        for (int cx = 0; cx < cols; cx++) {
            int x0 = cx * cell_w;
            int idx = cy * cols + cx;
            float nx = (float)cx * inv_cols - 0.5f;

            /* Radial + slight diagonal distance in [0..1] */
            float dist = sqrtf(nx * nx + ny * ny * 0.85f) * 1.38f;
            if (dist > 1.0f) dist = 1.0f;

            if (stage == 1 && desktop_argb) {
                float lp = progress * 1.58f - dist * 0.58f;
                if (lp <= 0.001f) {
                    /* Pure untouched desktop pixels */
                    for (int dy = 0; dy < cell_h; dy++) {
                        const uint32_t *src = desktop_argb + (size_t)(y0 + dy) * (size_t)w + (size_t)x0;
                        uint32_t *dst = out_argb + (size_t)(y0 + dy) * (size_t)w + (size_t)x0;
                        memcpy(dst, src, (size_t)cell_w * sizeof(uint32_t));
                    }
                    continue;
                }
                if (lp > 1.0f) lp = 1.0f;
                float p = lp * lp * (3.0f - 2.0f * lp);

                int dr = desk_rgb[idx * 3 + 0];
                int dg = desk_rgb[idx * 3 + 1];
                int db = desk_rgb[idx * 3 + 2];
                int g_id = desk_glyph[idx];
                if (g_id >= num_glyphs) g_id = 0;
                const uint8_t *g_bmp = atlas + g_id * glyph_stride;

                /* Wavefront accent glow */
                float wave_glow = 0.0f;
                float wd = lp - 0.42f;
                if (wd < 0.0f) wd = -wd;
                if (wd < 0.16f) wave_glow = (0.16f - wd) * (0.35f / 0.16f);
                int glow_r = (int)(acc_r * wave_glow);
                int glow_g = (int)(acc_g * wave_glow);
                int glow_b = (int)(acc_b * wave_glow);

                /* Phase A (0..0.35): pixelate to cell color; Phase B (0.25..1.0): carve ASCII */
                float q_pix = p < 0.35f ? (p / 0.35f) : 1.0f;
                float q_asc = p > 0.22f ? ((p - 0.22f) / 0.78f) : 0.0f;
                int iq_pix = (int)(q_pix * 256.0f);
                int iq_asc = (int)(q_asc * 256.0f);

                for (int dy = 0; dy < cell_h; dy++) {
                    const uint32_t *src = desktop_argb + (size_t)(y0 + dy) * (size_t)w + (size_t)x0;
                    uint32_t *dst = out_argb + (size_t)(y0 + dy) * (size_t)w + (size_t)x0;
                    const uint8_t *grow = g_bmp + dy * cell_w;
                    for (int dx = 0; dx < cell_w; dx++) {
                        uint32_t spx = src[dx];
                        int sr = (spx >> 16) & 0xFF;
                        int sg = (spx >> 8) & 0xFF;
                        int sb = spx & 0xFF;

                        /* Blend raw pixel -> cell average */
                        int br = sr + (((dr - sr) * iq_pix) >> 8);
                        int bgc = sg + (((dg - sg) * iq_pix) >> 8);
                        int bb = sb + (((db - sb) * iq_pix) >> 8);

                        /* Target ASCII pixel color */
                        int cov = grow[dx];
                        int ar = bg_r + (((dr - bg_r) * cov) >> 8) + ((glow_r * (cov + 64)) >> 8);
                        int ag = bg_g + (((dg - bg_g) * cov) >> 8) + ((glow_g * (cov + 64)) >> 8);
                        int ab = bg_b + (((db - bg_b) * cov) >> 8) + ((glow_b * (cov + 64)) >> 8);

                        int fr = clamp_u8(br + (((ar - br) * iq_asc) >> 8));
                        int fg = clamp_u8(bgc + (((ag - bgc) * iq_asc) >> 8));
                        int fb = clamp_u8(bb + (((ab - bb) * iq_asc) >> 8));

                        dst[dx] = 0xFF000000u | ((uint32_t)fr << 16) | ((uint32_t)fg << 8) | (uint32_t)fb;
                    }
                }
                continue;
            }

            /* Stage 2 (morph Desktop ASCII -> Video Frame 0) or Stage 3 (Live Video) */
            int cr, cg, cb;
            int g_id;

            int vr_raw = vid_rgb[idx * 3 + 0];
            int vg_raw = vid_rgb[idx * 3 + 1];
            int vb_raw = vid_rgb[idx * 3 + 2];
            int vr, vg, vb;
            apply_color_mode(vr_raw, vg_raw, vb_raw, color_mode,
                             acc_r, acc_g, acc_b, fg_r, fg_g, fg_b,
                             &vr, &vg, &vb);

            if (stage == 2) {
                float lp = progress * 1.48f - dist * 0.48f;
                if (lp < 0.0f) lp = 0.0f;
                if (lp > 1.0f) lp = 1.0f;
                float p = lp * lp * (3.0f - 2.0f * lp);
                int ip = (int)(p * 256.0f);

                int dr = desk_rgb[idx * 3 + 0];
                int dg = desk_rgb[idx * 3 + 1];
                int db = desk_rgb[idx * 3 + 2];

                cr = dr + (((vr - dr) * ip) >> 8);
                cg = dg + (((vg - dg) * ip) >> 8);
                cb = db + (((vb - db) * ip) >> 8);

                if (p < 0.06f) {
                    g_id = desk_glyph[idx];
                } else if (p > 0.88f) {
                    g_id = vid_glyph[idx];
                } else {
                    float d_interp = (float)desk_dens[idx] * (1.0f - p) + (float)vid_dens[idx] * p;
                    int di = (int)(d_interp + 0.5f);
                    if (di < 0) di = 0;
                    if (di >= ramp_len) di = ramp_len - 1;
                    g_id = ramp_glyphs[di];
                }
            } else {
                cr = vr;
                cg = vg;
                cb = vb;
                g_id = vid_glyph[idx];
            }

            if (g_id < 0 || g_id >= num_glyphs) g_id = 0;
            const uint8_t *g_bmp = atlas + g_id * glyph_stride;

            uint32_t hbg = hud_bg ? hud_bg[idx] : 0;
            uint32_t hfg = hud_fg ? hud_fg[idx] : 0;
            int hbg_a = (int)((hbg >> 24) & 0xFF);
            int hg_id = hud_glyph ? hud_glyph[idx] : 255;

            if (g_id == 0 && hbg_a == 0 && hg_id == 255) {
                /* Fast path for empty dark cell */
                for (int dy = 0; dy < cell_h; dy++) {
                    uint32_t *dst = out_argb + (size_t)(y0 + dy) * (size_t)w + (size_t)x0;
                    uint32_t px = bg_px;
                    if (scanlines && ((y0 + dy) % 3 == 2)) {
                        int sr = (bg_r * 212) >> 8;
                        int sg = (bg_g * 212) >> 8;
                        int sb = (bg_b * 212) >> 8;
                        px = 0xFF000000u | ((uint32_t)sr << 16) | ((uint32_t)sg << 8) | (uint32_t)sb;
                    }
                    for (int dx = 0; dx < cell_w; dx++) dst[dx] = px;
                }
                continue;
            }

            int hbg_r = (int)((hbg >> 16) & 0xFF);
            int hbg_g = (int)((hbg >> 8) & 0xFF);
            int hbg_b = (int)(hbg & 0xFF);

            int hfg_a = (int)((hfg >> 24) & 0xFF);
            int hfg_r = (int)((hfg >> 16) & 0xFF);
            int hfg_g = (int)((hfg >> 8) & 0xFF);
            int hfg_b = (int)(hfg & 0xFF);
            const uint8_t *hg_bmp = (hg_id < num_glyphs) ? (atlas + hg_id * glyph_stride) : NULL;

            for (int dy = 0; dy < cell_h; dy++) {
                uint32_t *dst = out_argb + (size_t)(y0 + dy) * (size_t)w + (size_t)x0;
                const uint8_t *grow = g_bmp + dy * cell_w;
                const uint8_t *hrow = hg_bmp ? (hg_bmp + dy * cell_w) : NULL;
                int scan_mul = (scanlines && ((y0 + dy) % 3 == 2)) ? 214 : 256;

                for (int dx = 0; dx < cell_w; dx++) {
                    int cov = grow[dx];
                    int pr = bg_r + (((cr - bg_r) * cov) >> 8);
                    int pg = bg_g + (((cg - bg_g) * cov) >> 8);
                    int pb = bg_b + (((cb - bg_b) * cov) >> 8);

                    if (hbg_a > 0) {
                        pr = pr + (((hbg_r - pr) * hbg_a) >> 8);
                        pg = pg + (((hbg_g - pg) * hbg_a) >> 8);
                        pb = pb + (((hbg_b - pb) * hbg_a) >> 8);
                    }
                    if (hrow && hfg_a > 0) {
                        int hcov = (hrow[dx] * hfg_a) >> 8;
                        if (hcov > 0) {
                            pr = pr + (((hfg_r - pr) * hcov) >> 8);
                            pg = pg + (((hfg_g - pg) * hcov) >> 8);
                            pb = pb + (((hfg_b - pb) * hcov) >> 8);
                        }
                    }

                    if (scan_mul != 256) {
                        pr = (pr * scan_mul) >> 8;
                        pg = (pg * scan_mul) >> 8;
                        pb = (pb * scan_mul) >> 8;
                    }
                    dst[dx] = 0xFF000000u | ((uint32_t)pr << 16) | ((uint32_t)pg << 8) | (uint32_t)pb;
                }
            }
        }
    }
}

typedef struct {
    float x;
    float y;
    float vx;
    float vy;
    float delay;
    float life;
    float max_life;
    uint32_t rgb;      /* 0x00RRGGBB */
    uint32_t bg_argb;  /* optional cell backdrop 0xAARRGGBB that fades fast */
    uint8_t glyph;
    uint8_t pad[3];
} AsciiParticle;

/*
 * Steps particle physics and renders onto transparent premultiplied Cairo ARGB32 buffer.
 * Returns the number of still-alive particles.
 */
typedef struct { int x, y, ia; } PDraw;

static void draw_particle_band(uint32_t *out_argb, int w, int cell_w, int cell_h,
                               const uint8_t *g_bmp, const AsciiParticle *pt, const PDraw *d,
                               int ibg_fade, int band_y0, int band_y1) {
    int ix = d->x, iy = d->y, ia = d->ia;
    int r = (int)((pt->rgb >> 16) & 0xFF);
    int g = (int)((pt->rgb >> 8) & 0xFF);
    int b = (int)(pt->rgb & 0xFF);
    int bga = (int)(((pt->bg_argb >> 24) & 0xFF) * ibg_fade) >> 8;
    int bgr = (int)((pt->bg_argb >> 16) & 0xFF);
    int bgg = (int)((pt->bg_argb >> 8) & 0xFF);
    int bgb = (int)(pt->bg_argb & 0xFF);

    int dy_start = iy < band_y0 ? band_y0 - iy : 0;
    int dy_end = (iy + cell_h > band_y1) ? (band_y1 - iy) : cell_h;
    int dx_start = ix < 0 ? -ix : 0;
    int dx_end = (ix + cell_w > w) ? (w - ix) : cell_w;
    if (dx_start >= dx_end || dy_start >= dy_end) return;

    int has_bg = (bga > 0);

    for (int dy = dy_start; dy < dy_end; dy++) {
        uint32_t *row = out_argb + (size_t)(iy + dy) * (size_t)w;
        const uint8_t *grow = g_bmp + (size_t)dy * (size_t)cell_w;
        for (int dx = dx_start; dx < dx_end; dx++) {
            int cov = (grow[dx] * ia) >> 8;
            int pa = cov;
            int pr = (r * cov) >> 8;
            int pg = (g * cov) >> 8;
            int pb = (b * cov) >> 8;
            if (has_bg && bga > pa) {
                int inv = 255 - cov;
                pa = cov + ((bga * inv) >> 8);
                pr += (bgr * bga * inv) >> 16;
                pg += (bgg * bga * inv) >> 16;
                pb += (bgb * bga * inv) >> 16;
            }
            if (pa <= 0) continue;
            int px = ix + dx;
            uint32_t cur = row[px];
            if (cur == 0) {
                row[px] = ((uint32_t)pa << 24) | ((uint32_t)pr << 16) | ((uint32_t)pg << 8) | (uint32_t)pb;
            } else {
                int inv = 255 - pa;
                int oa = clamp_u8(pa + ((((int)((cur >> 24) & 0xFF)) * inv) >> 8));
                int or_ = clamp_u8(pr + ((((int)((cur >> 16) & 0xFF)) * inv) >> 8));
                int og = clamp_u8(pg + ((((int)((cur >> 8) & 0xFF)) * inv) >> 8));
                int ob = clamp_u8(pb + ((((int)(cur & 0xFF)) * inv) >> 8));
                row[px] = ((uint32_t)oa << 24) | ((uint32_t)or_ << 16) | ((uint32_t)og << 8) | (uint32_t)ob;
            }
        }
    }
}

/*
 * Шаг физики (последовательно) + отрисовка частиц на прозрачный premultiplied ARGB32
 * (параллельно по горизонтальным полосам: порядок наложения сохраняется).
 * Возвращает число живых частиц.
 */
int step_and_render_particles(
    uint32_t *out_argb, int w, int h,
    int cell_w, int cell_h,
    const uint8_t *atlas, int num_glyphs,
    AsciiParticle *particles, int count,
    float elapsed, float dt, float gravity,
    uint32_t bg_hex
) {
    ensure_lut();
    int dissolve = (bg_hex != 0xFFFFFFFFu && elapsed < 0.26f);
    int bgr0 = (int)((bg_hex >> 16) & 0xFF);
    int bgg0 = (int)((bg_hex >> 8) & 0xFF);
    int bgb0 = (int)(bg_hex & 0xFF);
    float prog = elapsed * (1.0f / 0.26f);
    float inv_w = 1.0f / (float)(w > 0 ? w : 1);
    float inv_h = 1.0f / (float)(h > 0 ? h : 1);
    float base_a = 1.0f - prog * 1.48f;

#ifdef _OPENMP
#pragma omp parallel for schedule(static)
#endif
    for (int y = 0; y < h; y++) {
        uint32_t *row_p = out_argb + (size_t)y * (size_t)w;
        if (!dissolve) { memset(row_p, 0, (size_t)w * 4); continue; }
        float ny = (float)y * inv_h - 0.52f;
        float ny2 = ny * ny;
        for (int x = 0; x < w; x += 8) {
            float nx = (float)x * inv_w - 0.5f;
            float a_f = base_a + (nx * nx + ny2) * 0.92f;
            uint32_t px = 0;
            if (a_f > 0.01f) {
                if (a_f > 1.0f) a_f = 1.0f;
                int ia = (int)(a_f * a_f * 245.0f);
                px = ((uint32_t)ia << 24) | ((uint32_t)((bgr0 * ia) >> 8) << 16) |
                     ((uint32_t)((bgg0 * ia) >> 8) << 8) | (uint32_t)((bgb0 * ia) >> 8);
            }
            int lim = (x + 8 <= w) ? 8 : (w - x);
            for (int k = 0; k < lim; k++) row_p[x + k] = px;
        }
    }

    static PDraw *draws = NULL;
    static int draws_cap = 0;
    if (count > draws_cap) {
        free(draws);
        draws_cap = count + 1024;
        draws = (PDraw *)malloc((size_t)draws_cap * sizeof(PDraw));
        if (!draws) { draws_cap = 0; return 0; }
    }

    int glyph_stride = cell_w * cell_h;
    int alive = 0;
    float bg_fade = 1.0f - (elapsed * (1.0f / 0.22f));
    if (bg_fade < 0.0f) bg_fade = 0.0f;
    int ibg_fade = (int)(bg_fade * bg_fade * 256.0f);
    float damp = 1.0f - 0.8f * dt;

    for (int i = 0; i < count; i++) {
        AsciiParticle *pt = &particles[i];
        draws[i].ia = -1;
        if (pt->life <= 0.0f) continue;
        float alpha = 1.0f;
        if (elapsed >= pt->delay) {
            pt->vy += gravity * dt;
            int lut_idx = ((int)(pt->y * 0.28f) + (i & 31) * 2) & 63;
            pt->vx += g_sin_lut[lut_idx] * 42.0f * dt;
            pt->vx *= damp;
            pt->x += pt->vx * dt;
            pt->y += pt->vy * dt;
            pt->life -= dt;
            if (pt->life <= 0.0f || !(pt->max_life > 0.0001f)) { pt->life = 0.0f; continue; }
            alpha = pt->life / pt->max_life;
            if (alpha > 1.0f) alpha = 1.0f;
            alpha = alpha * (2.0f - alpha);
        }
        int ix = (int)(pt->x + 0.5f);
        int iy = (int)(pt->y + 0.5f);
        if (iy >= h + 32) { pt->life = 0.0f; continue; }
        alive++;
        if (ix + cell_w <= 0 || ix >= w || iy + cell_h <= 0 || iy >= h) continue;
        if (pt->glyph >= num_glyphs) continue;
        draws[i].x = ix;
        draws[i].y = iy;
        draws[i].ia = (int)(alpha * 255.0f);
    }

    const int nb = 12;
    int band_h = (h + nb - 1) / nb;
#ifdef _OPENMP
#pragma omp parallel for schedule(dynamic, 1)
#endif
    for (int b = 0; b < nb; b++) {
        int y0 = b * band_h, y1 = y0 + band_h;
        if (y1 > h) y1 = h;
        for (int i = 0; i < count; i++) {
            const PDraw *d = &draws[i];
            if (d->ia < 0 || d->y >= y1 || d->y + cell_h <= y0) continue;
            const AsciiParticle *pt = &particles[i];
            draw_particle_band(out_argb, w, cell_w, cell_h, atlas + pt->glyph * glyph_stride, pt, d, ibg_fade, y0, y1);
        }
    }
    return alive;
}
