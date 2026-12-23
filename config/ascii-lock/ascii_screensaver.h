/*
 * ascii_screensaver.h — 15 real-time procedural ASCII animations in pure C
 * (120–240 FPS, zero per-frame allocations, bounds-safe for ASan/UBSan):
 *    0: fireworks   — colorful ASCII fireworks with gravity & fading sparks
 *    1: starfield   — 3D perspective starfield warp
 *    2: ascii-fire  — classic Doom-style propagating ASCII fire
 *    3: ascii-donut — spinning 3D torus (donut.c) with z-buffer & color shift
 *    4: crt-waves   — neon CRT plasma interference waves
 *    5: matrix      — cascading neon Matrix digital rain
 *    6: cube3d      — spinning shaded 3D cube with z-buffer & glowing edges
 *    7: tunnel      — infinite 3D cyber warp tunnel
 *    8: aurora      — shimmering northern lights over starry night sky
 *    9: metaballs   — organic glowing neon liquid metaballs
 *   10: rain        — slanted neon night rain with expanding ground ripples
 *   11: dna         — rotating 3D bioluminescent DNA double helix
 *   12: galaxy      — 4-arm rotating spiral galaxy with golden core
 *   13: boids       — glowing flocking swarm with ribbon trails
 *   14: blackhole   — relativistic black hole & Doppler-shifted accretion disk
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
    SS_ANIM_MATRIX    = 5,
    SS_ANIM_CUBE3D    = 6,
    SS_ANIM_TUNNEL    = 7,
    SS_ANIM_AURORA    = 8,
    SS_ANIM_METABALLS = 9,
    SS_ANIM_RAIN      = 10,
    SS_ANIM_DNA       = 11,
    SS_ANIM_GALAXY    = 12,
    SS_ANIM_BOIDS     = 13,
    SS_ANIM_BLACKHOLE = 14,
    SS_ANIM_COUNT     = 15
};

#define SS_MAX_FW_PARTS 420
#define SS_NUM_STARS    260
#define SS_MAX_COLS     256
#define SS_MAX_CELLS    (256 * 128)
#define SS_MAX_DROPS    180
#define SS_MAX_RIPPLES  36
#define SS_MAX_BOIDS    84
#define SS_NUM_GALAXY   780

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
    float x, y, vx, vy, len;
    uint8_t hue_off;
} SsDrop;

typedef struct {
    float x, y, r, max_r;
    uint8_t active;
} SsRipple;

typedef struct {
    float x, y, vx, vy, hue;
} SsBoid;

typedef struct {
    float r, ang, spd, bright, hue;
} SsGalStar;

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

    /* shared z-buffer (donut, cube3d, dna) */
    float zbuf[SS_MAX_CELLS];

    /* matrix rain */
    float m_y[SS_MAX_COLS];
    float m_spd[SS_MAX_COLS];
    uint8_t m_len[SS_MAX_COLS];

    /* neon rain & ripples */
    SsDrop drops[SS_MAX_DROPS];
    SsRipple ripples[SS_MAX_RIPPLES];
    int rip_head;

    /* flocking boids */
    SsBoid boids[SS_MAX_BOIDS];

    /* spiral galaxy */
    SsGalStar gal[SS_NUM_GALAXY];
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

static inline uint8_t ss_ascii_glyph(char ch) {
    if (ch < 32 || ch > 126) return 0;
    return (uint8_t)(ch - 32);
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
    if (!strcmp(name, "matrix")) return SS_ANIM_MATRIX;
    if (!strcmp(name, "cube3d") || !strcmp(name, "cube")) return SS_ANIM_CUBE3D;
    if (!strcmp(name, "tunnel")) return SS_ANIM_TUNNEL;
    if (!strcmp(name, "aurora")) return SS_ANIM_AURORA;
    if (!strcmp(name, "metaballs")) return SS_ANIM_METABALLS;
    if (!strcmp(name, "rain")) return SS_ANIM_RAIN;
    if (!strcmp(name, "dna")) return SS_ANIM_DNA;
    if (!strcmp(name, "galaxy")) return SS_ANIM_GALAXY;
    if (!strcmp(name, "boids")) return SS_ANIM_BOIDS;
    if (!strcmp(name, "blackhole")) return SS_ANIM_BLACKHOLE;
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
    } else if (st->kind == SS_ANIM_MATRIX) {
        for (int c = 0; c < SS_MAX_COLS; c++) {
            st->m_y[c] = -ss_frand(st) * 72.0f;
            st->m_spd[c] = 14.0f + ss_frand(st) * 28.0f;
            st->m_len[c] = (uint8_t)(10 + (ss_xorshift(st) % 24));
        }
    } else if (st->kind == SS_ANIM_RAIN) {
        for (int i = 0; i < SS_MAX_DROPS; i++) {
            st->drops[i].x = ss_frand(st) * 240.0f;
            st->drops[i].y = ss_frand(st) * 72.0f;
            st->drops[i].vx = -14.0f - ss_frand(st) * 8.0f;
            st->drops[i].vy = 42.0f + ss_frand(st) * 34.0f;
            st->drops[i].len = 2.0f + ss_frand(st) * 3.0f;
            st->drops[i].hue_off = (uint8_t)(ss_xorshift(st) % 40);
        }
    } else if (st->kind == SS_ANIM_BOIDS) {
        for (int i = 0; i < SS_MAX_BOIDS; i++) {
            float a = ss_frand(st) * 6.2831853f;
            st->boids[i].x = 40.0f + ss_frand(st) * 160.0f;
            st->boids[i].y = 12.0f + ss_frand(st) * 48.0f;
            st->boids[i].vx = cosf(a) * 28.0f;
            st->boids[i].vy = sinf(a) * 14.0f;
            st->boids[i].hue = (float)i / (float)SS_MAX_BOIDS;
        }
    } else if (st->kind == SS_ANIM_GALAXY) {
        for (int i = 0; i < SS_NUM_GALAXY; i++) {
            float u = ss_frand(st);
            float r = powf(u, 0.72f); /* denser near core */
            int arm = i % 4;
            float spread = (ss_frand(st) - 0.5f) * (0.45f + 0.65f * r);
            st->gal[i].r = r;
            st->gal[i].ang = (float)arm * 1.5707963f + r * 4.4f + spread;
            st->gal[i].spd = 0.22f + (1.0f - r) * 0.55f;
            st->gal[i].bright = 0.35f + 0.65f * ss_frand(st);
            st->gal[i].hue = r < 0.22f ? (0.08f + ss_frand(st) * 0.08f)
                                       : (0.55f + r * 0.25f + (ss_frand(st) - 0.5f) * 0.08f);
        }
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
    /* Frame-rate-independent trail decay (works cleanly at 240+ Hz too) */
    st->acc += dt * 260.0f;
    int dec = (int)st->acc;
    if (dec > 0) st->acc -= (float)dec;
    if (dec > 0) {
        for (size_t i = 0; i < cells; i++) {
            int d = (int)dens[i] - dec;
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
    }

    st->fw_spawn_cd -= dt;
    if (st->fw_spawn_cd <= 0.0f) {
        st->fw_spawn_cd = 0.28f + ss_frand(st) * 0.45f;
        float cx = 14.0f + ss_frand(st) * (float)(cols > 28 ? cols - 28 : 1);
        float cy = 8.0f + ss_frand(st) * (float)(rows > 16 ? rows / 2 - 4 : 1);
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

static inline void ss_step_matrix(SsState *st, float dt, int cols, int rows,
                                  uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                  const uint8_t *ramp16) {
    static const char mchars[] = "0123456789ABCDEFZXYKMWQ$#@%*+=<>:;~";
    const uint32_t mlen = (uint32_t)(sizeof(mchars) - 1);
    size_t cells = (size_t)cols * (size_t)rows;
    memset(dens, 0, cells);
    memset(rgb, 0, cells * 3);
    memset(glyph, ramp16[0], cells);

    uint32_t tick = (uint32_t)(st->total_t * 11.0f);
    for (int c = 0; c < cols; c++) {
        st->m_y[c] += st->m_spd[c] * dt;
        int tail = (int)st->m_len[c];
        if (st->m_y[c] - (float)tail > (float)rows) {
            st->m_y[c] = -ss_frand(st) * 18.0f;
            st->m_spd[c] = 14.0f + ss_frand(st) * 28.0f;
            st->m_len[c] = (uint8_t)(10 + (ss_xorshift(st) % 26));
            tail = (int)st->m_len[c];
        }
        int head = (int)st->m_y[c];
        for (int k = 0; k < tail; k++) {
            int y = head - k;
            if (y < 0 || y >= rows) continue;
            size_t idx = (size_t)y * (size_t)cols + (size_t)c;
            float fade = 1.0f - ((float)k / (float)tail);
            uint32_t h = (uint32_t)(c * 73856093u ^ y * 19349663u ^ ((tick + (uint32_t)(c & 7)) * 83492791u));
            glyph[idx] = ss_ascii_glyph(mchars[h % mlen]);
            dens[idx] = (uint8_t)(fade * 255.0f);
            if (k == 0) {
                rgb[idx * 3 + 0] = 225;
                rgb[idx * 3 + 1] = 255;
                rgb[idx * 3 + 2] = 232;
            } else if (k == 1) {
                rgb[idx * 3 + 0] = 110;
                rgb[idx * 3 + 1] = 255;
                rgb[idx * 3 + 2] = 145;
            } else {
                rgb[idx * 3 + 0] = (uint8_t)(12.0f * fade);
                rgb[idx * 3 + 1] = (uint8_t)(45.0f + 200.0f * fade * fade);
                rgb[idx * 3 + 2] = (uint8_t)(30.0f * fade);
            }
        }
    }
}

static inline void ss_step_cube3d(SsState *st, float dt, int cols, int rows,
                                  uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                  const uint8_t *ramp16) {
    (void)dt;
    size_t cells = (size_t)cols * (size_t)rows;
    memset(dens, 0, cells);
    memset(rgb, 0, cells * 3);
    memset(glyph, ramp16[0], cells);
    for (size_t i = 0; i < cells; i++) st->zbuf[i] = 0.0f;

    float ax = st->total_t * 0.85f;
    float ay = st->total_t * 1.12f;
    float az = st->total_t * 0.47f;
    float sx = sinf(ax), cx_ = cosf(ax);
    float sy = sinf(ay), cy_ = cosf(ay);
    float sz = sinf(az), cz_ = cosf(az);
    float cx = (float)cols * 0.5f;
    float cy = (float)rows * 0.45f;
    float scale = (float)rows * 0.72f;

    const float half = 1.0f;
    const float step = 0.045f;
    for (int face = 0; face < 6; face++) {
        float nx = 0, ny = 0, nz = 0;
        if (face == 0) nz = 1.0f;
        else if (face == 1) nz = -1.0f;
        else if (face == 2) nx = 1.0f;
        else if (face == 3) nx = -1.0f;
        else if (face == 4) ny = 1.0f;
        else ny = -1.0f;

        /* Rotate face normal */
        float rny = ny * cx_ - nz * sx, rnz = ny * sx + nz * cx_;
        float rnx = nx * cy_ + rnz * sy; rnz = -nx * sy + rnz * cy_;
        float fnx = rnx * cz_ - rny * sz, fny = rnx * sz + rny * cz_, fnz = rnz;
        float diff = fnx * 0.35f - fny * 0.45f + fnz * 0.82f;
        float shade = 0.25f + 0.75f * (diff > 0.0f ? diff : 0.0f);
        float fhue = fmodf(st->total_t * 0.05f + (float)face * 0.165f, 1.0f);

        for (float u = -half; u <= half; u += step) {
            for (float v = -half; v <= half; v += step) {
                float px, py, pz;
                if (face == 0)      { px = u; py = v; pz = half; }
                else if (face == 1) { px = -u; py = v; pz = -half; }
                else if (face == 2) { px = half; py = v; pz = -u; }
                else if (face == 3) { px = -half; py = v; pz = u; }
                else if (face == 4) { px = u; py = half; pz = -v; }
                else                { px = u; py = -half; pz = v; }

                float y1 = py * cx_ - pz * sx, z1 = py * sx + pz * cx_;
                float x2 = px * cy_ + z1 * sy, z2 = -px * sy + z1 * cy_;
                float x3 = x2 * cz_ - y1 * sz, y3 = x2 * sz + y1 * cz_;
                float invz = 1.0f / (z2 + 3.8f);
                int ix = (int)(cx + x3 * invz * scale * 1.95f);
                int iy = (int)(cy + y3 * invz * scale);
                if (ix < 0 || ix >= cols || iy < 0 || iy >= rows) continue;
                size_t idx = (size_t)iy * (size_t)cols + (size_t)ix;
                if (invz > st->zbuf[idx]) {
                    st->zbuf[idx] = invz;
                    int is_edge = (fabsf(u) > 0.90f || fabsf(v) > 0.90f);
                    float k = is_edge ? 1.0f : shade;
                    dens[idx] = (uint8_t)(k * 255.0f);
                    int ri = is_edge ? 15 : (2 + (int)(k * 12.0f));
                    if (ri > 15) ri = 15;
                    glyph[idx] = ramp16[ri];
                    uint8_t r, g, b;
                    ss_hsv_to_rgb(fhue, is_edge ? 0.35f : 0.78f, k, &r, &g, &b);
                    rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
                }
            }
        }
    }
}

static inline void ss_step_tunnel(SsState *st, float dt, int cols, int rows,
                                  uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                  const uint8_t *ramp16) {
    (void)dt;
    float t = st->total_t;
    float cx = (float)cols * 0.5f + sinf(t * 0.7f) * (float)cols * 0.08f;
    float cy = (float)rows * 0.48f + cosf(t * 0.5f) * (float)rows * 0.08f;
    for (int y = 0; y < rows; y++) {
        float dy = ((float)y - cy) * 1.95f;
        for (int x = 0; x < cols; x++) {
            float dx = (float)x - cx;
            float dist = sqrtf(dx * dx + dy * dy);
            float z = 34.0f / (dist + 3.2f);
            float ang = atan2f(dy, dx);
            float u = z - t * 2.6f;
            float v = ang * (6.0f / 3.1415926f) + sinf(z * 0.65f - t * 0.9f) * 0.8f + t * 0.35f;
            float rings = 0.5f + 0.5f * cosf(u * 3.1415926f * 1.4f);
            float spokes = 0.5f + 0.5f * cosf(v * 3.1415926f);
            float pat = rings * 0.65f + spokes * 0.35f;
            float fog = dist / ((float)rows * 0.95f);
            if (fog > 1.0f) fog = 1.0f;
            float k = pat * fog;
            if (k < 0.0f) k = 0.0f;
            if (k > 1.0f) k = 1.0f;
            size_t idx = (size_t)y * (size_t)cols + (size_t)x;
            dens[idx] = (uint8_t)(k * 250.0f);
            glyph[idx] = ramp16[(int)(k * 15.0f)];
            uint8_t r, g, b;
            ss_hsv_to_rgb(0.55f + 0.28f * sinf(u * 0.45f) + 0.08f * t, 0.82f, 0.12f + 0.88f * k, &r, &g, &b);
            rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
        }
    }
}

static inline void ss_step_aurora(SsState *st, float dt, int cols, int rows,
                                  uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                  const uint8_t *ramp16) {
    (void)dt;
    float t = st->total_t;
    for (int y = 0; y < rows; y++) {
        float yn = (float)y / (float)rows;
        for (int x = 0; x < cols; x++) {
            float xn = (float)x / (float)cols;
            float wave1 = sinf(xn * 8.5f + t * 0.55f) * 0.16f + sinf(xn * 17.0f - t * 0.35f) * 0.07f;
            float wave2 = cosf(xn * 6.0f - t * 0.42f + 1.2f) * 0.14f;
            float d1 = yn - (0.34f + wave1);
            float d2 = yn - (0.50f + wave2);
            float band1 = expf(-(d1 * d1) * 32.0f);
            float band2 = expf(-(d2 * d2) * 26.0f);
            float rays = 0.55f + 0.45f * sinf(xn * 52.0f + sinf(yn * 4.0f - t) * 2.2f + t * 1.4f);
            float k = (band1 * 0.95f + band2 * 0.65f) * rays;
            if (k > 1.0f) k = 1.0f;

            size_t idx = (size_t)y * (size_t)cols + (size_t)x;
            /* Faint twinkling background stars */
            uint32_t sh = (uint32_t)(x * 374761393u ^ y * 668265263u);
            if (k < 0.10f && (sh & 255u) == 0u && yn < 0.78f) {
                float tw = 0.45f + 0.55f * sinf(t * 2.5f + (float)(sh >> 8));
                dens[idx] = (uint8_t)(tw * 165.0f);
                glyph[idx] = ramp16[tw > 0.75f ? 5 : 2];
                rgb[idx * 3 + 0] = (uint8_t)(180.0f * tw);
                rgb[idx * 3 + 1] = (uint8_t)(205.0f * tw);
                rgb[idx * 3 + 2] = (uint8_t)(255.0f * tw);
            } else {
                dens[idx] = (uint8_t)(k * 245.0f);
                glyph[idx] = ramp16[(int)(k * 15.0f)];
                float hue = 0.38f + 0.18f * (1.0f - yn) + 0.14f * band2;
                uint8_t r, g, b;
                ss_hsv_to_rgb(hue, 0.78f, k, &r, &g, &b);
                rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
            }
        }
    }
}

static inline void ss_step_metaballs(SsState *st, float dt, int cols, int rows,
                                     uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                     const uint8_t *ramp16) {
    (void)dt;
    float t = st->total_t;
    float bx[5], by[5];
    bx[0] = (0.50f + 0.33f * sinf(t * 0.71f)) * (float)cols;
    by[0] = (0.48f + 0.30f * cosf(t * 0.53f)) * (float)rows;
    bx[1] = (0.50f + 0.35f * cosf(t * 0.62f + 1.1f)) * (float)cols;
    by[1] = (0.48f + 0.28f * sinf(t * 0.84f + 0.4f)) * (float)rows;
    bx[2] = (0.50f + 0.30f * sinf(t * 0.93f + 2.3f)) * (float)cols;
    by[2] = (0.48f + 0.32f * cosf(t * 0.47f + 1.7f)) * (float)rows;
    bx[3] = (0.50f + 0.36f * cosf(t * 0.41f + 3.5f)) * (float)cols;
    by[3] = (0.48f + 0.26f * sinf(t * 0.76f + 2.8f)) * (float)rows;
    bx[4] = (0.50f + 0.24f * sinf(t * 1.07f + 4.2f)) * (float)cols;
    by[4] = (0.48f + 0.24f * cosf(t * 0.91f + 0.9f)) * (float)rows;

    const float rad2 = 340.0f;
    for (int y = 0; y < rows; y++) {
        for (int x = 0; x < cols; x++) {
            float sum = 0.0f;
            for (int i = 0; i < 5; i++) {
                float dx = (float)x - bx[i];
                float dy = ((float)y - by[i]) * 1.95f;
                sum += rad2 / (dx * dx + dy * dy + 14.0f);
            }
            size_t idx = (size_t)y * (size_t)cols + (size_t)x;
            if (sum < 0.72f) {
                dens[idx] = 0;
                glyph[idx] = ramp16[0];
                rgb[idx * 3 + 0] = 0; rgb[idx * 3 + 1] = 0; rgb[idx * 3 + 2] = 0;
            } else {
                float k = (sum - 0.72f) / 1.55f;
                if (k > 1.0f) k = 1.0f;
                dens[idx] = (uint8_t)(k * 255.0f);
                glyph[idx] = ramp16[1 + (int)(k * 14.0f)];
                uint8_t r, g, b;
                ss_hsv_to_rgb(0.78f - 0.32f * k + t * 0.03f, 0.85f, 0.25f + 0.75f * k, &r, &g, &b);
                rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
            }
        }
    }
}

static inline void ss_step_rain(SsState *st, float dt, int cols, int rows,
                                uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                const uint8_t *ramp16) {
    size_t cells = (size_t)cols * (size_t)rows;
    memset(dens, 0, cells);
    memset(rgb, 0, cells * 3);
    memset(glyph, ramp16[0], cells);

    int ground = (rows * 78) / 100;
    if (ground < 4) ground = rows - 1;

    /* Subtle wet horizon reflection */
    for (int x = 0; x < cols; x++) {
        size_t idx = (size_t)ground * (size_t)cols + (size_t)x;
        dens[idx] = 48;
        glyph[idx] = ramp16[2];
        rgb[idx * 3 + 0] = 35; rgb[idx * 3 + 1] = 65; rgb[idx * 3 + 2] = 105;
    }

    /* Rain streaks */
    uint8_t g_slash = ss_ascii_glyph('/');
    for (int i = 0; i < SS_MAX_DROPS; i++) {
        SsDrop *d = &st->drops[i];
        d->x += d->vx * dt;
        d->y += d->vy * dt;
        if (d->y >= (float)ground) {
            if (d->x >= 2.0f && d->x < (float)(cols - 2)) {
                SsRipple *rp = &st->ripples[st->rip_head];
                st->rip_head = (st->rip_head + 1) % SS_MAX_RIPPLES;
                rp->x = d->x;
                rp->y = (float)ground + ss_frand(st) * (float)(rows - ground - 1);
                rp->r = 0.5f;
                rp->max_r = 4.0f + ss_frand(st) * 7.5f;
                rp->active = 1;
            }
            d->x = ss_frand(st) * (float)(cols + 40);
            d->y = -ss_frand(st) * 14.0f;
            d->vy = 42.0f + ss_frand(st) * 34.0f;
        }
        int steps = (int)d->len;
        for (int s = 0; s < steps; s++) {
            int ix = (int)(d->x - (float)s * d->vx * 0.015f);
            int iy = (int)(d->y - (float)s);
            if (ix < 0 || ix >= cols || iy < 0 || iy >= ground) continue;
            size_t idx = (size_t)iy * (size_t)cols + (size_t)ix;
            float fade = 1.0f - (float)s / (float)(steps + 1);
            dens[idx] = (uint8_t)(fade * 225.0f);
            glyph[idx] = (s == 0) ? g_slash : ramp16[2];
            uint8_t r, g, b;
            ss_hsv_to_rgb(0.55f + (float)d->hue_off * 0.002f, 0.55f, 0.35f + 0.65f * fade, &r, &g, &b);
            rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
        }
    }

    /* Expanding ground ripples */
    for (int i = 0; i < SS_MAX_RIPPLES; i++) {
        SsRipple *rp = &st->ripples[i];
        if (!rp->active) continue;
        rp->r += dt * 11.0f;
        if (rp->r >= rp->max_r) {
            rp->active = 0;
            continue;
        }
        float fade = 1.0f - (rp->r / rp->max_r);
        for (int a = 0; a < 24; a++) {
            float ang = (float)a * (6.2831853f / 24.0f);
            int ix = (int)(rp->x + cosf(ang) * rp->r * 1.9f);
            int iy = (int)(rp->y + sinf(ang) * rp->r * 0.42f);
            if (ix < 0 || ix >= cols || iy < ground || iy >= rows) continue;
            size_t idx = (size_t)iy * (size_t)cols + (size_t)ix;
            uint8_t nd = (uint8_t)(fade * 210.0f);
            if (nd > dens[idx]) {
                dens[idx] = nd;
                glyph[idx] = ramp16[2 + (int)(fade * 8.0f)];
                rgb[idx * 3 + 0] = (uint8_t)(120.0f * fade);
                rgb[idx * 3 + 1] = (uint8_t)(215.0f * fade);
                rgb[idx * 3 + 2] = (uint8_t)(255.0f * fade);
            }
        }
    }
}

static inline void ss_draw_sphere3d(int cols, int rows, float sx, float sy, float z,
                                    float rad_x, float rad_y, float hue, float sat,
                                    float boost, float *zbuf, uint8_t *rgb,
                                    uint8_t *dens, uint8_t *glyph,
                                    const uint8_t *ramp16) {
    int rx = (int)ceilf(rad_x);
    int ry = (int)ceilf(rad_y);
    if (rx < 1) rx = 1;
    if (ry < 1) ry = 1;
    int x0 = (int)sx - rx, x1 = (int)sx + rx;
    int y0 = (int)sy - ry, y1 = (int)sy + ry;
    for (int iy = y0; iy <= y1; iy++) {
        if (iy < 0 || iy >= rows) continue;
        float ny = ((float)iy - sy) / (rad_y > 0.2f ? rad_y : 0.2f);
        for (int ix = x0; ix <= x1; ix++) {
            if (ix < 0 || ix >= cols) continue;
            float nx = ((float)ix - sx) / (rad_x > 0.2f ? rad_x : 0.2f);
            float d2 = nx * nx + ny * ny;
            if (d2 > 1.0f) continue;
            float nz = sqrtf(1.0f - d2);
            float z_here = z + nz * 0.28f;
            size_t idx = (size_t)iy * (size_t)cols + (size_t)ix;
            if (z_here <= zbuf[idx]) continue;
            zbuf[idx] = z_here;

            /* 3D directional lighting + crisp specular highlight */
            float diff = -nx * 0.42f - ny * 0.52f + nz * 0.74f;
            if (diff < 0.0f) diff = 0.0f;
            float spec = powf(diff, 7.0f) * 0.65f;
            float depth_fade = 0.45f + 0.55f * ((z + 1.4f) * 0.36f);
            if (depth_fade < 0.28f) depth_fade = 0.28f;
            if (depth_fade > 1.0f) depth_fade = 1.0f;
            float k = (0.18f + 0.82f * diff + spec) * depth_fade * boost;
            if (k > 1.0f) k = 1.0f;

            dens[idx] = (uint8_t)(k * 255.0f);
            int ri = 1 + (int)(k * 14.0f);
            if (ri > 15) ri = 15;
            glyph[idx] = ramp16[ri];
            uint8_t r, g, b;
            float eff_sat = sat * (1.0f - spec * 0.75f);
            if (eff_sat < 0.08f) eff_sat = 0.08f;
            ss_hsv_to_rgb(hue, eff_sat, k, &r, &g, &b);
            rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
        }
    }
}

static inline void ss_step_dna(SsState *st, float dt, int cols, int rows,
                               uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                               const uint8_t *ramp16) {
    (void)dt;
    size_t cells = (size_t)cols * (size_t)rows;
    memset(dens, 0, cells);
    memset(rgb, 0, cells * 3);
    memset(glyph, ramp16[0], cells);
    for (size_t i = 0; i < cells; i++) st->zbuf[i] = -99.0f;

    float t = st->total_t;
    float cx = (float)cols * 0.5f;
    float cy = (float)rows * 0.45f;

    /* Subtle floating bioluminescent micro-particles in background */
    for (int p = 0; p < 55; p++) {
        uint32_t h = (uint32_t)(p * 2654435761u ^ 0x9E3779B9u);
        float px = fmodf((float)(h & 1023u) * 0.27f + t * (2.5f + (float)(p % 5)), (float)cols);
        float py = fmodf((float)((h >> 10) & 1023u) * 0.13f + sinf(t * 0.7f + (float)p) * 3.5f + (float)rows, (float)rows);
        int ix = (int)px, iy = (int)py;
        if (ix >= 0 && ix < cols && iy >= 0 && iy < rows) {
            size_t idx = (size_t)iy * (size_t)cols + (size_t)ix;
            float tw = 0.35f + 0.45f * (0.5f + 0.5f * sinf(t * 2.4f + (float)p * 1.7f));
            dens[idx] = (uint8_t)(tw * 145.0f);
            glyph[idx] = ramp16[tw > 0.6f ? 4 : 2];
            uint8_t r, g, b;
            ss_hsv_to_rgb((p & 1) ? 0.54f : 0.85f, 0.65f, tw * 0.7f, &r, &g, &b);
            rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
        }
    }

    /* 3D diagonal tilt + gentle breathing pitch so helix has real perspective */
    float tilt = -0.30f + 0.08f * sinf(t * 0.42f);
    float ct = cosf(tilt), st_ = sinf(tilt);
    float cam_dist = 4.6f;
    float fov_x = (float)cols * 0.46f;
    float fov_y = (float)rows * 0.82f;
    float helix_r = 1.05f;
    float span = 3.55f;

    /* Traveling bioluminescent replication pulse along the helix */
    float pulse_pos = fmodf(t * 1.35f, span * 2.4f) - span * 1.2f;

    /* 1. Volumetric 3D base-pair rungs with color-coded A-T / C-G halves */
    const int n_rungs = 26;
    for (int i = 0; i < n_rungs; i++) {
        float u = -span + (2.0f * span) * ((float)i / (float)(n_rungs - 1));
        float ang = u * 2.15f - t * 1.55f;
        float x1 = u, y1 = sinf(ang) * helix_r, z1 = cosf(ang) * helix_r;
        float x2 = u, y2 = -y1, z2 = -z1;

        float pdist = fabsf(u - pulse_pos);
        float pboost = 1.0f + 0.55f * expf(-(pdist * pdist) * 2.8f);
        int pair_type = i & 1;
        float hue_a = pair_type ? 0.52f : 0.38f; /* cyan or emerald */
        float hue_b = pair_type ? 0.90f : 0.11f; /* magenta or amber */

        const int segs = 13;
        for (int s = 1; s < segs; s++) {
            float f = (float)s / (float)segs;
            float rx = x1 + (x2 - x1) * f;
            float ry = y1 + (y2 - y1) * f;
            float rz = z1 + (z2 - z1) * f;
            /* Apply 3D tilt around Z */
            float tx = rx * ct - ry * st_;
            float ty = rx * st_ + ry * ct;
            float invz = 1.0f / (cam_dist - rz);
            float sx = cx + tx * invz * fov_x;
            float sy = cy + ty * invz * fov_y;
            float scale = invz * 4.2f;
            int is_mid = (s == segs / 2);
            float rad = is_mid ? 1.45f * scale : 1.05f * scale;
            float hue = (f < 0.5f) ? hue_a : hue_b;
            float boost = (is_mid ? 1.25f : 0.88f) * pboost;
            ss_draw_sphere3d(cols, rows, sx, sy, rz, rad * 1.45f, rad * 0.72f,
                             hue, is_mid ? 0.45f : 0.78f, boost,
                             st->zbuf, rgb, dens, glyph, ramp16);
        }
    }

    /* 2. Thick shaded 3D double-helix backbones + phosphate bead nodes */
    const int n_steps = 170;
    for (int i = 0; i < n_steps; i++) {
        float u = -span + (2.0f * span) * ((float)i / (float)(n_steps - 1));
        float ang = u * 2.15f - t * 1.55f;
        float pdist = fabsf(u - pulse_pos);
        float pboost = 1.0f + 0.50f * expf(-(pdist * pdist) * 2.5f);

        for (int strand = 0; strand < 2; strand++) {
            float a = ang + (strand ? 3.1415926f : 0.0f);
            float bx = u;
            float by = sinf(a) * helix_r;
            float bz = cosf(a) * helix_r;

            float tx = bx * ct - by * st_;
            float ty = bx * st_ + by * ct;
            float invz = 1.0f / (cam_dist - bz);
            float sx = cx + tx * invz * fov_x;
            float sy = cy + ty * invz * fov_y;
            float scale = invz * 4.5f;

            /* Larger glowing phosphate node every ~7 steps */
            int is_node = ((i % 7) == 0);
            float rad = (is_node ? 2.35f : 1.55f) * scale;
            float hue = (strand == 0 ? 0.54f : 0.86f) + 0.04f * sinf(t * 0.4f + u * 0.5f);
            ss_draw_sphere3d(cols, rows, sx, sy, bz + (is_node ? 0.05f : 0.0f),
                             rad * 1.65f, rad * 0.82f,
                             hue, is_node ? 0.55f : 0.80f,
                             (is_node ? 1.25f : 1.0f) * pboost,
                             st->zbuf, rgb, dens, glyph, ramp16);
        }
    }
}

static inline void ss_step_galaxy(SsState *st, float dt, int cols, int rows,
                                  uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                  const uint8_t *ramp16) {
    size_t cells = (size_t)cols * (size_t)rows;
    memset(dens, 0, cells);
    memset(rgb, 0, cells * 3);
    memset(glyph, ramp16[0], cells);

    float cx = (float)cols * 0.5f;
    float cy = (float)rows * 0.46f;
    float rx = (float)cols * 0.44f;
    float ry = (float)rows * 0.38f;
    float tilt = 0.52f + 0.12f * sinf(st->total_t * 0.25f);

    for (int i = 0; i < SS_NUM_GALAXY; i++) {
        SsGalStar *s = &st->gal[i];
        s->ang += s->spd * dt;
        float px = cosf(s->ang) * s->r * rx;
        float py = sinf(s->ang) * s->r * ry * tilt;
        int ix = (int)(cx + px);
        int iy = (int)(cy + py);
        if (ix < 0 || ix >= cols || iy < 0 || iy >= rows) continue;
        size_t idx = (size_t)iy * (size_t)cols + (size_t)ix;
        float core = 1.0f - s->r * 0.65f;
        float k = s->bright * core;
        if (k > 1.0f) k = 1.0f;
        uint8_t nd = (uint8_t)(k * 255.0f);
        if (nd > dens[idx]) {
            dens[idx] = nd;
            glyph[idx] = ramp16[1 + (int)(k * 14.0f)];
            uint8_t r, g, b;
            ss_hsv_to_rgb(s->hue, s->r < 0.18f ? 0.35f : 0.72f, k, &r, &g, &b);
            rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = b;
        }
    }
}

static inline void ss_step_boids(SsState *st, float dt, int cols, int rows,
                                 uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                 const uint8_t *ramp16) {
    size_t cells = (size_t)cols * (size_t)rows;
    /* Frame-rate-independent glowing trail decay (works cleanly at 240+ Hz too) */
    st->acc += dt * 195.0f;
    int dec = (int)st->acc;
    if (dec > 0) st->acc -= (float)dec;
    if (dec > 0) {
        for (size_t i = 0; i < cells; i++) {
            int d = (int)dens[i] - dec;
            if (d < 0) d = 0;
            dens[i] = (uint8_t)d;
            if (d == 0) {
                glyph[i] = ramp16[0];
                rgb[i * 3 + 0] = 0; rgb[i * 3 + 1] = 0; rgb[i * 3 + 2] = 0;
            } else {
                glyph[i] = ramp16[(d * 15) / 255];
            }
        }
    }

    /* Moving attractor on a Lissajous curve */
    float t = st->total_t;
    float tx = (0.5f + 0.34f * sinf(t * 0.75f)) * (float)cols;
    float ty = (0.46f + 0.30f * sinf(t * 1.15f + 0.9f)) * (float)rows;

    for (int i = 0; i < SS_MAX_BOIDS; i++) {
        SsBoid *b = &st->boids[i];
        float ax = (tx - b->x) * 0.85f;
        float ay = (ty - b->y) * 1.15f;

        /* Local separation + alignment */
        for (int j = 0; j < SS_MAX_BOIDS; j++) {
            if (i == j) continue;
            float dx = b->x - st->boids[j].x;
            float dy = (b->y - st->boids[j].y) * 2.0f;
            float d2 = dx * dx + dy * dy;
            if (d2 > 0.01f && d2 < 36.0f) {
                float inv = 14.0f / (d2 + 1.0f);
                ax += dx * inv;
                ay += dy * inv * 0.5f;
            } else if (d2 < 220.0f) {
                ax += (st->boids[j].vx - b->vx) * 0.04f;
                ay += (st->boids[j].vy - b->vy) * 0.04f;
            }
        }

        b->vx += ax * dt;
        b->vy += ay * dt;
        float spd = sqrtf(b->vx * b->vx + b->vy * b->vy * 4.0f);
        if (spd > 56.0f) {
            float k = 56.0f / spd;
            b->vx *= k; b->vy *= k;
        } else if (spd < 18.0f && spd > 0.01f) {
            float k = 18.0f / spd;
            b->vx *= k; b->vy *= k;
        }
        b->x += b->vx * dt;
        b->y += b->vy * dt;
        if (b->x < 2.0f) { b->x = 2.0f; b->vx = fabsf(b->vx); }
        if (b->x >= (float)(cols - 2)) { b->x = (float)(cols - 3); b->vx = -fabsf(b->vx); }
        if (b->y < 2.0f) { b->y = 2.0f; b->vy = fabsf(b->vy); }
        if (b->y >= (float)(rows - 2)) { b->y = (float)(rows - 3); b->vy = -fabsf(b->vy); }

        int ix = (int)b->x, iy = (int)b->y;
        if (ix >= 0 && ix < cols && iy >= 0 && iy < rows) {
            size_t idx = (size_t)iy * (size_t)cols + (size_t)ix;
            dens[idx] = 255;
            glyph[idx] = ramp16[14];
            uint8_t r, g, bcol;
            ss_hsv_to_rgb(b->hue + t * 0.04f, 0.85f, 1.0f, &r, &g, &bcol);
            rgb[idx * 3 + 0] = r; rgb[idx * 3 + 1] = g; rgb[idx * 3 + 2] = bcol;
        }
    }
}

static inline void ss_step_blackhole(SsState *st, float dt, int cols, int rows,
                                     uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                                     const uint8_t *ramp16) {
    (void)dt;
    float t = st->total_t;
    float cx = (float)cols * 0.5f;
    float cy = (float)rows * 0.45f;
    float r_eh = (float)rows * 0.33f; /* Gargantua shadow radius */

    /* Subtle dramatic tilt of the accretion plane + gentle breathing */
    float tilt = -0.17f + 0.035f * sinf(t * 0.35f);
    float ct = cosf(tilt), st_ = sinf(tilt);

    for (int y = 0; y < rows; y++) {
        float dy0 = ((float)y - cy) * 1.92f;
        for (int x = 0; x < cols; x++) {
            float dx0 = (float)x - cx;
            /* Rotate into black hole's tilted frame */
            float dx = dx0 * ct - dy0 * st_;
            float dy = dx0 * st_ + dy0 * ct;
            float r = sqrtf(dx * dx + dy * dy);
            float rn = r / r_eh; /* normalized radius: 1.0 = shadow edge */
            size_t idx = (size_t)y * (size_t)cols + (size_t)x;

            /* 1. Front equatorial accretion disk (passes IN FRONT of lower shadow!) */
            float disk_y = dy * 4.2f;
            float disk_r = sqrtf(dx * dx + disk_y * disk_y) / r_eh;
            float front_mask = (dy > -r_eh * 0.08f) ? 1.0f : 0.0f;
            float front_disk = 0.0f;
            if (disk_r > 1.05f && disk_r < 4.3f) {
                float radial = expf(-powf((disk_r - 2.05f) / 1.15f, 2.0f));
                float thin = expf(-powf(dy / (r_eh * 0.24f), 2.0f));
                float phi = atan2f(disk_y, dx);
                float kepler = 3.4f / (0.45f + disk_r * 0.65f);
                float spiral1 = 0.55f + 0.45f * sinf(phi * 3.0f + disk_r * 4.8f - t * kepler);
                float spiral2 = 0.62f + 0.38f * sinf(phi * 7.0f - disk_r * 7.2f - t * kepler * 1.35f);
                float rings = 0.72f + 0.28f * sinf(disk_r * 13.0f - t * 1.6f);
                front_disk = radial * thin * spiral1 * spiral2 * rings;
            }

            /* 2. Gravitationally lensed upper & lower Einstein arches (far side bent over/under shadow) */
            float arch = 0.0f;
            if (rn >= 0.96f) {
                float ang = atan2f(dy, dx);
                /* Upper arch brighter & taller (observer slightly above equatorial plane) */
                float upper_bias = (dy < 0.0f) ? 1.0f : 0.68f;
                float arch_r = expf(-powf((rn - 1.24f) / 0.34f, 2.0f));
                /* Smoothly strongest above/below the poles and merging into the disk sides */
                float polar = 0.55f + 0.45f * fabsf(sinf(ang));
                float flow = 0.58f + 0.42f * sinf(ang * 4.0f + rn * 8.5f - t * 3.2f);
                float fine = 0.70f + 0.30f * sinf(ang * 9.0f - rn * 12.0f - t * 4.6f);
                arch = arch_r * polar * upper_bias * flow * fine * 0.95f;
            }

            /* 3. Razor-sharp incandescent photon ring at rn ~= 1.02 */
            float photon = 0.0f;
            if (rn >= 0.92f) {
                float ang = atan2f(dy, dx);
                float shimmer = 0.85f + 0.15f * sinf(ang * 6.0f - t * 5.2f);
                photon = expf(-powf((rn - 1.02f) / 0.075f, 2.0f)) * 1.30f * shimmer;
            }

            /* Relativistic Doppler beaming: approaching left side is scorching hot & bright */
            float doppler = 0.62f + 0.58f * (-dx / (r + r_eh * 0.45f));
            if (doppler < 0.30f) doppler = 0.30f;

            /* Inside the event horizon shadow: only the foreground disk can occlude it! */
            float intensity;
            if (rn < 0.97f) {
                intensity = front_disk * front_mask * doppler * 1.28f;
                /* Soft darkening right near the horizon silhouette */
                if (intensity < 0.05f) {
                    dens[idx] = 0;
                    glyph[idx] = ramp16[0];
                    rgb[idx * 3 + 0] = 0; rgb[idx * 3 + 1] = 0; rgb[idx * 3 + 2] = 0;
                    continue;
                }
            } else {
                float disk_all = front_disk * (front_mask ? 1.28f : 0.85f);
                intensity = (photon + arch + disk_all) * doppler;
            }

            if (intensity > 1.35f) intensity = 1.35f;
            float k = intensity > 1.0f ? 1.0f : intensity;

            /* Gravitationally lensed background starfield */
            if (k < 0.07f && rn > 1.05f) {
                /* Bend star sampling coordinates around the black hole */
                float bend = 1.0f - 0.52f / (rn * rn + 0.15f);
                int bx = (int)(cx + dx0 * bend);
                int by = (int)(cy + dy0 * bend * 0.52f);
                uint32_t sh = (uint32_t)(bx * 2654435761u ^ by * 2246822519u);
                if ((sh & 383u) == 0u) {
                    float tw = 0.55f + 0.45f * sinf(t * 2.2f + (float)(sh >> 10));
                    dens[idx] = (uint8_t)(tw * 180.0f);
                    glyph[idx] = ramp16[tw > 0.78f ? 6 : 3];
                    rgb[idx * 3 + 0] = (uint8_t)(205.0f * tw);
                    rgb[idx * 3 + 1] = (uint8_t)(220.0f * tw);
                    rgb[idx * 3 + 2] = (uint8_t)(255.0f * tw);
                    continue;
                }
            }

            if (k < 0.03f) {
                dens[idx] = 0;
                glyph[idx] = ramp16[0];
                rgb[idx * 3 + 0] = 0; rgb[idx * 3 + 1] = 0; rgb[idx * 3 + 2] = 0;
                continue;
            }

            dens[idx] = (uint8_t)(k * 255.0f);
            glyph[idx] = ramp16[1 + (int)(k * 14.0f)];

            /* Blackbody + Doppler color: deep crimson-orange -> blazing gold -> incandescent blue-white */
            float hot = intensity * 0.78f;
            if (hot > 1.0f) hot = 1.0f;
            float hue = 0.025f + 0.095f * hot + (doppler > 1.0f ? 0.025f * (doppler - 1.0f) : 0.0f);
            float sat = 0.96f - 0.72f * hot * hot;
            if (sat < 0.06f) sat = 0.06f;
            uint8_t rcol, gcol, bcol;
            ss_hsv_to_rgb(hue, sat, k, &rcol, &gcol, &bcol);
            rgb[idx * 3 + 0] = rcol; rgb[idx * 3 + 1] = gcol; rgb[idx * 3 + 2] = bcol;
        }
    }

    /* 4. Orbiting relativistic plasma sparks spiraling around the accretion disk */
    for (int i = 0; i < 42; i++) {
        float phase = (float)i * 1.6180339f * 6.2831853f;
        float rem = fmodf((float)i * 0.37f - t * 0.22f, 2.65f);
        if (rem < 0.0f) rem += 2.65f;
        float orbit_r = r_eh * (1.25f + rem);
        float omega = 2.6f / (0.35f + (orbit_r / r_eh) * 0.55f);
        float a = phase - t * omega;
        float lx = cosf(a) * orbit_r;
        float ly = sinf(a) * orbit_r * 0.24f;
        /* Only draw sparks in front of shadow or outside shadow */
        if (sinf(a) < 0.0f && sqrtf(lx * lx + ly * ly) < r_eh * 1.02f) continue;
        float sx0 = lx * ct + ly * st_;
        float sy0 = -lx * st_ + ly * ct;
        int ix = (int)(cx + sx0);
        int iy = (int)(cy + sy0 / 1.92f);
        if (ix >= 0 && ix < cols && iy >= 0 && iy < rows) {
            size_t idx = (size_t)iy * (size_t)cols + (size_t)ix;
            dens[idx] = 255;
            glyph[idx] = ramp16[15];
            rgb[idx * 3 + 0] = 255;
            rgb[idx * 3 + 1] = 240;
            rgb[idx * 3 + 2] = 205;
        }
    }
}

static inline void ss_render(SsState *st, float dt, int cols, int rows,
                             uint8_t *rgb, uint8_t *dens, uint8_t *glyph,
                             const uint8_t *ramp16) {
    if (cols <= 0 || rows <= 0 || cols > SS_MAX_COLS || (size_t)cols * (size_t)rows > SS_MAX_CELLS) return;
    st->total_t += dt;
    switch (st->kind) {
        case SS_ANIM_FIREWORKS: ss_step_fireworks(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_STARFIELD: ss_step_starfield(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_FIRE:      ss_step_fire(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_DONUT:     ss_step_donut(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_WAVES:     ss_step_waves(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_MATRIX:    ss_step_matrix(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_CUBE3D:    ss_step_cube3d(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_TUNNEL:    ss_step_tunnel(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_AURORA:    ss_step_aurora(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_METABALLS: ss_step_metaballs(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_RAIN:      ss_step_rain(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_DNA:       ss_step_dna(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_GALAXY:    ss_step_galaxy(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_BOIDS:     ss_step_boids(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        case SS_ANIM_BLACKHOLE: ss_step_blackhole(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
        default:                ss_step_fireworks(st, dt, cols, rows, rgb, dens, glyph, ramp16); break;
    }
}

#endif /* ASCII_SCREENSAVER_H */
