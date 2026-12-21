/*
 * ascii_screensaver.h — 5 real-time procedural ASCII animations in pure C
 * (120–240 FPS, zero per-frame allocations, bounds-safe for ASan/UBSan):
 *   0: fireworks   — colorful ASCII fireworks with gravity & fading sparks
 *   1: starfield   — 3D perspective starfield warp
 *   2: ascii-fire  — classic Doom-style propagating ASCII fire
 *   3: ascii-donut — spinning 3D torus (donut.c) with z-buffer & color shift
 *   4: crt-waves   — neon CRT plasma interference waves
 */
#ifndef ASCII_SCREENSAVER_H
#define ASCII_SCREENSAVER_H

#include <math.h>
#include <stdint.h>
#include <string.h>

enum {
    SS_ANIM_FIREWORKS = 0,
    SS_ANIM_STARFIELD = 1,
    SS_ANIM_FIRE      = 2,
    SS_ANIM_DONUT     = 3,
    SS_ANIM_WAVES     = 4,
    SS_ANIM_COUNT     = 5
};

#define SS_MAX_FW_PARTS 420
#define SS_NUM_STARS    260
#define SS_MAX_CELLS    (256 * 128)

typedef struct {
    float x, y, vx, vy;
    float life, max_life;
    uint8_t r, g, b;
} SsFwPart;

typedef struct {
    float x, y, z;
    uint8_t tint;
} SsStar;

typedef struct {
    int kind;
    int inited;
    uint32_t rng;
    float acc;
    float total_t;

    /* fireworks */
    SsFwPart fw[SS_MAX_FW_PARTS];
    int nfw;
    float fw_spawn_cd;

    /* starfield */
    SsStar stars[SS_NUM_STARS];

    /* doom fire (up to SS_MAX_CELLS) */
    uint8_t fire[SS_MAX_CELLS];

    /* donut z-buffer */
    float zbuf[SS_MAX_CELLS];
} SsState;

static inline uint32_t ss_xorshift(SsState *st) {
    uint32_t x = st->rng ? st->rng : 0xA511E9B3u;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    st->rng = x;
    return x;
}

static inline float ss_frand(SsState *st) {
    return (float)(ss_xorshift(st) & 0xFFFFFFu) / 16777216.0f;
}

static inline int ss_kind_from_name(const char *name, uint32_t seed) {
    if (!name || !name[0] || !strcmp(name, "random")) {
        return (int)(seed % SS_ANIM_COUNT);
    }
    if (!strcmp(name, "fireworks")) return SS_ANIM_FIREWORKS;
    if (!strcmp(name, "starfield")) return SS_ANIM_STARFIELD;
    if (!strcmp(name, "ascii-fire") || !strcmp(name, "fire")) return SS_ANIM_FIRE;
    if (!strcmp(name, "ascii-donut") || !strcmp(name, "donut")) return SS_ANIM_DONUT;
    if (!strcmp(name, "crt-waves") || !strcmp(name, "waves") || !strcmp(name, "plasma")) return SS_ANIM_WAVES;
    return SS_ANIM_FIREWORKS;
}

static inline void ss_init(SsState *st, int kind, uint32_t seed) {
    memset(st, 0, sizeof *st);
    st->kind = (kind >= 0 && kind < SS_ANIM_COUNT) ? kind : SS_ANIM_FIREWORKS;
    st->rng = seed ? seed : 0x51A7F00Du;
    st->inited = 1;

    if (st->kind == SS_ANIM_STARFIELD) {
        for (int i = 0; i < SS_NUM_STARS; i++) {
            st->stars[i].x = (ss_frand(st) * 2.0f - 1.0f) * 1.4f;
            st->stars[i].y = (ss_frand(st) * 2.0f - 1.0f) * 1.4f;
            st->stars[i].z = 0.08f + ss_frand(st) * 1.2f;
            st->stars[i].tint = (uint8_t)(ss_xorshift(st) % 3);
        }
    } else if (st->kind == SS_ANIM_FIRE) {
        memset(st->fire, 0, sizeof st->fire);
    }
}

static inline void ss_hsv_to_rgb(float h, float s, float v, uint8_t *r, uint8_t *g, uint8_t *b) {
    h = fmodf(h, 1.0f);
    if (h < 0.0f) h += 1.0f;
    float c = v * s;
    float x = c * (1.0f - fabsf(fmodf(h * 6.0f, 2.0f) - 1.0f));
    float m = v - c;
    float rr = 0, gg = 0, bb = 0;
    int hi = (int)(h * 6.0f) % 6;
    switch (hi) {
        case 0: rr = c; gg = x; bb = 0; break;
        case 1: rr = x; gg = c; bb = 0; break;
        case 2: rr = 0; gg = c; bb = x; break;
        case 3: rr = 0; gg = x; bb = c; break;
        case 4: rr = x; gg = 0; bb = c; break;
        default: rr = c; gg = 0; bb = x; break;
    }
    int ri = (int)((rr + m) * 255.0f);
    int gi = (int)((gg + m) * 255.0f);
    int bi = (int)((bb + m) * 255.0f);
    *r = (uint8_t)(ri < 0 ? 0 : (ri > 255 ? 255 : ri));
    *g = (uint8_t)(gi < 0 ? 0 : (gi > 255 ? 255 : gi));
    *b = (uint8_t)(bi < 0 ? 0 : (bi > 255 ? 255 : bi));
}

static inline void ss_step_fireworks(SsState *st, float dt, int cols, int rows,
                                     uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                     const uint8_t *ramp16) {
    size_t cells = (size_t)cols * (size_t)rows;
    /* Subtle trail decay instead of harsh clear */
    for (size_t i = 0; i < cells; i++) {
        int d = (int)dens[i] - (int)(dt * 260.0f);
        if (d < 0) d = 0;
        dens[i] = (uint8_t)d;
        if (d == 0) {
            glyph[i] = ramp16[0];
            rgb[i * 3 + 0] = 0; rgb[i * 3 + 1] = 0; rgb[i * 3 + 2] = 0;
        } else {
            int ri = (d * 15) / 255;
            glyph[i] = ramp16[ri];
        }
    }

    st->fw_spawn_cd -= dt;
    if (st->fw_spawn_cd <= 0.0f) {
        st->fw_spawn_cd = 0.28f + ss_frand(st) * 0.45f;
        float cx = 14.0f + ss_frand(st) * (float)(cols - 28);
        float cy = 8.0f + ss_frand(st) * (float)(rows / 2 - 4);
        float hue = ss_frand(st);
        uint8_t br, bg, bb;
        ss_hsv_to_rgb(hue, 0.85f, 1.0f, &br, &bg, &bb);
        int burst = 44 + (int)(ss_xorshift(st) % 24);
        for (int k = 0; k < burst && st->nfw < SS_MAX_FW_PARTS; k++) {
            float ang = ss_frand(st) * 6.2831853f;
            float spd = 12.0f + ss_frand(st) * 38.0f;
            SsFwPart *p = &st->fw[st->nfw++];
            p->x = cx;
            p->y = cy;
            p->vx = cosf(ang) * spd * 1.35f;
            p->vy = sinf(ang) * spd * 0.72f - 4.0f;
            p->max_life = 0.85f + ss_frand(st) * 0.85f;
            p->life = p->max_life;
            p->r = br; p->g = bg; p->b = bb;
        }
    }

    int out_n = 0;
    for (int i = 0; i < st->nfw; i++) {
        SsFwPart p = st->fw[i];
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        p.vx *= (1.0f - 0.65f * dt);
        p.vy += 24.0f * dt;
        p.life -= dt;
        if (p.life <= 0.0f) continue;
        int ix = (int)p.x, iy = (int)p.y;
        if (ix >= 0 && ix < cols && iy >= 0 && iy < rows) {
            float k = p.life / p.max_life;
            int d = (int)(k * 255.0f);
            if (d > 255) d = 255;
            size_t idx = (size_t)iy * (size_t)cols + (size_t)ix;
            if (d >= dens[idx]) {
                dens[idx] = (uint8_t)d;
                int ri = 2 + (int)(k * 13.0f);
                if (ri > 15) ri = 15;
                glyph[idx] = ramp16[ri];
                rgb[idx * 3 + 0] = (uint8_t)((float)p.r * (0.4f + 0.6f * k));
                rgb[idx * 3 + 1] = (uint8_t)((float)p.g * (0.4f + 0.6f * k));
                rgb[idx * 3 + 2] = (uint8_t)((float)p.b * (0.4f + 0.6f * k));
            }
        }
        st->fw[out_n++] = p;
    }
    st->nfw = out_n;
}

static inline void ss_step_starfield(SsState *st, float dt, int cols, int rows,
                                     uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                     const uint8_t *ramp16) {
    size_t cells = (size_t)cols * (size_t)rows;
    memset(dens, 0, cells);
    memset(rgb, 0, cells * 3);
    memset(glyph, ramp16[0], cells);

    float cx = (float)cols * 0.5f;
    float cy = (float)rows * 0.5f;

    for (int i = 0; i < SS_NUM_STARS; i++) {
        SsStar *s = &st->stars[i];
        s->z -= dt * 0.62f;
        if (s->z <= 0.04f) {
            s->x = (ss_frand(st) * 2.0f - 1.0f) * 1.4f;
            s->y = (ss_frand(st) * 2.0f - 1.0f) * 1.4f;
            s->z = 1.05f + ss_frand(st) * 0.35f;
            s->tint = (uint8_t)(ss_xorshift(st) % 3);
        }
        float invz = 1.0f / s->z;
        int sx = (int)(cx + s->x * invz * (float)cols * 0.42f);
        int sy = (int)(cy + s->y * invz * (float)rows * 0.42f);
        if (sx < 0 || sx >= cols || sy < 0 || sy >= rows) continue;

        float bright = 1.0f - (s->z / 1.4f);
        if (bright < 0.12f) bright = 0.12f;
        if (bright > 1.0f) bright = 1.0f;
        int d = (int)(bright * 255.0f);
        size_t idx = (size_t)sy * (size_t)cols + (size_t)sx;
        if (d > dens[idx]) {
            dens[idx] = (uint8_t)d;
            int ri = 1 + (int)(bright * 14.0f);
            if (ri > 15) ri = 15;
            glyph[idx] = ramp16[ri];
            uint8_t r = (uint8_t)(bright * (s->tint == 2 ? 255.0f : 210.0f));
            uint8_t g = (uint8_t)(bright * (s->tint == 1 ? 230.0f : 225.0f));
            uint8_t b = (uint8_t)(bright * (s->tint == 0 ? 255.0f : 240.0f));
            rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
        }
    }
}

static inline void ss_step_fire(SsState *st, float dt, int cols, int rows,
                                uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                const uint8_t *ramp16) {
    st->acc += dt;
    while (st->acc >= 0.028f) {
        st->acc -= 0.028f;
        for (int c = 0; c < cols; c++) {
            st->fire[(rows - 1) * cols + c] = (uint8_t)(215 + (ss_xorshift(st) % 41));
        }
        for (int y = 0; y < rows - 1; y++) {
            for (int x = 0; x < cols; x++) {
                int src = (y + 1) * cols + x;
                int v = st->fire[src];
                int decay = (int)(ss_xorshift(st) % 9);
                int dx = (int)(ss_xorshift(st) % 3) - 1;
                int nx = x + dx;
                if (nx < 0) nx = 0;
                if (nx >= cols) nx = cols - 1;
                int nv = v - decay;
                if (nv < 0) nv = 0;
                st->fire[y * cols + nx] = (uint8_t)nv;
            }
        }
    }

    size_t cells = (size_t)cols * (size_t)rows;
    for (size_t i = 0; i < cells; i++) {
        uint8_t v = st->fire[i];
        dens[i] = v;
        glyph[i] = ramp16[(v * 15) / 255];
        uint8_t r, g, b;
        if (v < 85) {
            r = (uint8_t)(v * 3); g = 0; b = 0;
        } else if (v < 170) {
            r = 255; g = (uint8_t)((v - 85) * 3); b = 0;
        } else {
            r = 255; g = 255; b = (uint8_t)((v - 170) * 3);
        }
        rgb[i * 3 + 0] = r; rgb[i * 3 + 1] = g; rgb[i * 3 + 2] = b;
    }
}

static inline void ss_step_donut(SsState *st, float dt, int cols, int rows,
                                 uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                 const uint8_t *ramp16) {
    (void)dt;
    size_t cells = (size_t)cols * (size_t)rows;
    memset(dens, 0, cells);
    memset(rgb, 0, cells * 3);
    memset(glyph, ramp16[0], cells);
    for (size_t i = 0; i < cells; i++) st->zbuf[i] = 0.0f;

    float A = st->total_t * 1.15f;
    float B = st->total_t * 0.68f;
    float cA = cosf(A), sA = sinf(A), cB = cosf(B), sB = sinf(B);
    float cx = (float)cols * 0.5f;
    float cy = (float)rows * 0.45f;

    for (float theta = 0.0f; theta < 6.2831853f; theta += 0.055f) {
        float ct = cosf(theta), st_ = sinf(theta);
        for (float phi = 0.0f; phi < 6.2831853f; phi += 0.022f) {
            float cp = cosf(phi), sp = sinf(phi);
            float h = ct + 2.0f;
            float D = 1.0f / (sp * h * sA + st_ * cA + 5.0f);
            float t = sp * h * cA - st_ * sA;
            int x = (int)(cx + 58.0f * D * (cp * h * cB - t * sB));
            int y = (int)(cy + 30.0f * D * (cp * h * sB + t * cB));
            if (x < 0 || x >= cols || y < 0 || y >= rows) continue;
            size_t idx = (size_t)y * (size_t)cols + (size_t)x;
            if (D > st->zbuf[idx]) {
                st->zbuf[idx] = D;
                float lum = ((st_ * sA - sp * ct * cA) * cB - sp * ct * sA - st_ * cA - cp * ct * sB);
                float k = (lum + 0.6f) / 1.9f;
                if (k < 0.08f) k = 0.08f;
                if (k > 1.0f) k = 1.0f;
                dens[idx] = (uint8_t)(k * 255.0f);
                int ri = 1 + (int)(k * 14.0f);
                if (ri > 15) ri = 15;
                glyph[idx] = ramp16[ri];
                uint8_t r, g, b;
                ss_hsv_to_rgb(fmodf(st->total_t * 0.06f + phi * 0.159f, 1.0f), 0.72f, 0.35f + 0.65f * k, &r, &g, &b);
                rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
            }
        }
    }
}

static inline void ss_step_waves(SsState *st, float dt, int cols, int rows,
                                 uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                 const uint8_t *ramp16) {
    (void)dt;
    float t = st->total_t * 1.4f;
    for (int y = 0; y < rows; y++) {
        float fy = (float)y * 0.11f;
        for (int x = 0; x < cols; x++) {
            float fx = (float)x * 0.075f;
            float v = sinf(fx + t)
                    + sinf(fy * 1.3f - t * 0.8f)
                    + sinf((fx + fy) * 0.7f + t * 0.6f)
                    + sinf(sqrtf((fx - 6.0f) * (fx - 6.0f) + (fy - 4.8f) * (fy - 4.8f)) * 1.5f - t * 1.2f);
            float k = (v + 4.0f) * 0.125f;
            if (k < 0.0f) k = 0.0f;
            if (k > 1.0f) k = 1.0f;
            size_t idx = (size_t)y * (size_t)cols + (size_t)x;
            dens[idx] = (uint8_t)(k * 240.0f);
            int ri = (int)(k * 15.0f);
            glyph[idx] = ramp16[ri];
            uint8_t r, g, b;
            ss_hsv_to_rgb(0.52f + 0.32f * k + 0.04f * sinf(t * 0.3f), 0.80f, 0.18f + 0.82f * k, &r, &g, &b);
            rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
        }
    }
}

static inline void ss_render(SsState *st, float dt, int cols, int rows,
                             uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                             const uint8_t *ramp16) {
    if (cols <= 0 || rows <= 0 || (size_t)cols * (size_t)rows > SS_MAX_CELLS) return;
    st->total_t += dt;
    switch (st->kind) {
        case SS_ANIM_FIREWORKS: ss_step_fireworks(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_STARFIELD: ss_step_starfield(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_FIRE:      ss_step_fire(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_DONUT:     ss_step_donut(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_WAVES:     ss_step_waves(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        default:                ss_step_fireworks(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
    }
}

#endif /* ASCII_SCREENSAVER_H */
