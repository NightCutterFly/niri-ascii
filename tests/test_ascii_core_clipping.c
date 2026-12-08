#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Include ascii_core.c directly to test static draw_particle_band() and
 * step_and_render_particles() under ASan + UBSan. */
#include "../config/ascii-lock/ascii_core.c"

static void test_clipping_case(const char *name, int ix, int iy, int w, int h,
                               int cell_w, int cell_h, int band_y0, int band_y1) {
    uint32_t *buf = calloc((size_t)w * (size_t)h, sizeof(uint32_t));
    uint8_t *glyph = malloc((size_t)cell_w * (size_t)cell_h);
    assert(buf != NULL && glyph != NULL);
    memset(glyph, 255, (size_t)cell_w * (size_t)cell_h);

    AsciiParticle pt;
    memset(&pt, 0, sizeof(pt));
    pt.rgb = 0x00FF8040u;
    pt.bg_argb = 0x00000000u;

    PDraw d = { .x = ix, .y = iy, .ia = 255 };
    draw_particle_band(buf, w, cell_w, cell_h, glyph, &pt, &d, 0, band_y0, band_y1);

    int expected_non_zero = 0;
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            int in_x = (x >= ix && x < ix + cell_w);
            int in_y = (y >= iy && y < iy + cell_h && y >= band_y0 && y < band_y1);
            uint32_t px = buf[(size_t)y * (size_t)w + (size_t)x];
            if (in_x && in_y) {
                assert(px != 0);
                expected_non_zero++;
            } else {
                assert(px == 0);
            }
        }
    }

    printf("PASS: %s (drawn pixels=%d)\n", name, expected_non_zero);
    free(glyph);
    free(buf);
}

int main(void) {
    const int w = 32, h = 24;
    const int cw = 8, ch = 8;

    /* Left boundary: partial and fully outside */
    test_clipping_case("left_partial", -3, 8, w, h, cw, ch, 0, h);
    test_clipping_case("left_outside", -8, 8, w, h, cw, ch, 0, h);
    test_clipping_case("left_far_outside", -100, 8, w, h, cw, ch, 0, h);

    /* Right boundary: partial and fully outside */
    test_clipping_case("right_partial", w - 3, 8, w, h, cw, ch, 0, h);
    test_clipping_case("right_outside", w, 8, w, h, cw, ch, 0, h);
    test_clipping_case("right_far_outside", w + 50, 8, w, h, cw, ch, 0, h);

    /* Top boundary: partial and fully outside */
    test_clipping_case("top_partial", 10, -4, w, h, cw, ch, 0, h);
    test_clipping_case("top_outside", 10, -8, w, h, cw, ch, 0, h);

    /* Bottom boundary: partial and fully outside */
    test_clipping_case("bottom_partial", 10, h - 2, w, h, cw, ch, 0, h);
    test_clipping_case("bottom_outside", 10, h, w, h, cw, ch, 0, h);

    /* Corners & sub-band clipping */
    test_clipping_case("top_left_corner", -5, -5, w, h, cw, ch, 0, h);
    test_clipping_case("bottom_right_corner", w - 2, h - 2, w, h, cw, ch, 0, h);
    test_clipping_case("sub_band_clip", -2, 4, w, h, cw, ch, 6, 10);

    /* Also exercise step_and_render_particles() with boundary particles */
    uint32_t *out = calloc((size_t)w * (size_t)h, sizeof(uint32_t));
    uint8_t *atlas = malloc((size_t)cw * (size_t)ch);
    assert(out != NULL && atlas != NULL);
    memset(atlas, 255, (size_t)cw * (size_t)ch);

    AsciiParticle pts[4];
    memset(pts, 0, sizeof(pts));
    pts[0] = (AsciiParticle){ .x = -3.0f, .y = 8.0f, .delay = 0.0f, .life = 1.0f, .max_life = 1.0f, .rgb = 0xFFFFFFu, .glyph = 0 };
    pts[1] = (AsciiParticle){ .x = (float)(w - 2), .y = 8.0f, .delay = 0.0f, .life = 1.0f, .max_life = 1.0f, .rgb = 0xFFFFFFu, .glyph = 0 };
    pts[2] = (AsciiParticle){ .x = 10.0f, .y = -3.0f, .delay = 0.0f, .life = 1.0f, .max_life = 1.0f, .rgb = 0xFFFFFFu, .glyph = 0 };
    pts[3] = (AsciiParticle){ .x = 10.0f, .y = (float)(h - 2), .delay = 0.0f, .life = 1.0f, .max_life = 1.0f, .rgb = 0xFFFFFFu, .glyph = 0 };

    int alive = step_and_render_particles(out, w, h, cw, ch, atlas, 1, pts, 4, 0.5f, 0.016f, 0.0f, 0xFFFFFFFFu);
    assert(alive == 4);
    printf("PASS: step_and_render_particles boundary test (alive=%d)\n", alive);

    free(atlas);
    free(out);
    return 0;
}
