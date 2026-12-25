/* The vector shapes (firmware/common/badge_script/raster.c) alone, no Lua: solid inside, smooth at
   the edge, clipped, and polygons filled as one shape without a seam.
   SPDX-License-Identifier: Apache-2.0 */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../../../common/badge_script/raster.c"

static uint16_t fb[RASTER_FB * RASTER_FB];
static float scratch[RASTER_POLY_BYTES / sizeof(float)];
static unsigned worked;
static void work(void *ctx, unsigned n) { (void)ctx; worked += n; }

/* An arc as its definition says, every pixel of the clip asked: what raster_arc must draw. */
static void arc_by_pixel(uint16_t *out, const int *clip, float cx, float cy, float r, double a, double b,
                         uint16_t color, float width)
{
    float sweep = arc_sweep(&a, &b), inner = fmaxf(0, r - width);
    wedge_t w = {cosf((float)a * RAD), sinf((float)a * RAD), cosf((float)b * RAD), sinf((float)b * RAD), sweep > 180};
    for (int y = clip[1]; y < clip[3]; y++)
        for (int x = clip[0]; x < clip[2]; x++) {
            float dx = x - cx, dy = y - cy, d = sqrtf(dx * dx + dy * dy);
            float c = cover01(r + 1 - d) * (inner > 0 ? cover01(d - inner) : 1);
            if (c > 0 && (sweep == 360 || in_wedge(&w, dx, dy)))
                badge_cover(&out[y * RASTER_FB + x], color, (unsigned)(c * 32 + 0.5f));
        }
}

static uint16_t want[RASTER_FB * RASTER_FB];

/* Arcs and rings: the pixels of the definition, all inside raster_arc_box, for the work of the ring
   they cover and not of their whole disc (two thin arcs took 100 ms of a frame on the badge). */
static void arcs(const raster_t *g, unsigned *worked)
{
    static const struct { float x, y, r; double a, b; float width; int clip[4]; unsigned most; } CASES[] = {
        {180, 180, 134, 20, 98, 2, {0, 0, 360, 360}, 2500},          /* thin, a quarter: was 56 000 */
        {180, 180, 106, 300, 18, 2, {0, 0, 360, 360}, 2500},         /* across 0 degrees */
        {180, 180, 140, 135, 45, 10, {0, 0, 360, 360}, 14000},       /* a wide dial, 270 degrees */
        {180, 180, 100, 0, 360, 2, {0, 0, 360, 360}, 5000},          /* a thin ring */
        {180, 180, 100, 90, 90, 6, {0, 0, 360, 360}, 7000},          /* from = to: the whole ring */
        {60.5f, 70.25f, 30.5f, -40, 200, 5, {0, 0, 360, 360}, 2500}, /* off the pixel grid */
        {180, 180, 134, 20, 98, 2, {200, 150, 330, 300}, 2500},      /* clipped */
        {180, 180, 20, 10, 350, 40, {0, 0, 360, 360}, 3000},         /* a pie: no hole */
        {350, 350, 60, 170, 280, 3, {0, 0, 360, 360}, 1500},         /* off the corner */
    };
    for (unsigned i = 0; i < sizeof CASES / sizeof *CASES; i++) {
        raster_t h = *g;
        h.clip = CASES[i].clip;
        memset(fb, 0, sizeof fb), memset(want, 0, sizeof want);
        *worked = 0;
        raster_arc(&h, CASES[i].x, CASES[i].y, CASES[i].r, CASES[i].a, CASES[i].b, 0xffff, CASES[i].width);
        arc_by_pixel(want, CASES[i].clip, CASES[i].x, CASES[i].y, CASES[i].r, CASES[i].a, CASES[i].b, 0xffff, CASES[i].width);
        float box[4];
        raster_arc_box(CASES[i].x, CASES[i].y, CASES[i].r, CASES[i].a, CASES[i].b, CASES[i].width, box);
        int drawn = 0;
        for (int y = 0; y < RASTER_FB; y++)
            for (int x = 0; x < RASTER_FB; x++) {
                uint16_t got = fb[y * RASTER_FB + x];
                if (got != want[y * RASTER_FB + x]) { printf("arc %u: pixel %d, %d is %04x, not %04x\n", i, x, y, got, want[y * RASTER_FB + x]); exit(1); }
                if (!got) continue;
                drawn++;
                if (x < floorf(box[0]) || x >= ceilf(box[2]) || y < floorf(box[1]) || y >= ceilf(box[3])) {
                    printf("arc %u: pixel %d, %d outside its box %g %g %g %g\n", i, x, y, box[0], box[1], box[2], box[3]);
                    exit(1);
                }
            }
        if (!drawn || *worked > CASES[i].most) { printf("arc %u: %d pixels for %u work (at most %u)\n", i, drawn, *worked, CASES[i].most); exit(1); }
    }
    float box[4];                                            /* a short arc's box is a small part of its circle's */
    raster_arc_box(180, 180, 134, 20, 98, 2, box);
    assert((box[2] - box[0]) * (box[3] - box[1]) < 270 * 270 / 3);
}

int main(void)
{
    int clip[4] = {0, 0, 100, 100};
    raster_t g = {fb, RASTER_FB, 0, clip, work, NULL, scratch};
    const uint16_t W = 0xffff;
    #define PX(x, y) fb[(y) * RASTER_FB + (x)]

    raster_circle(&g, 50, 50, 20, 21, W);                     /* a disc */
    assert(PX(50, 50) == W && PX(50, 30) != 0 && PX(50, 28) == 0);
    assert(PX(35, 36) != 0 && PX(35, 36) != W);               /* an edge pixel, 20.5 px out: blended */
    assert(PX(65, 64) == PX(35, 36));                         /* symmetric */

    memset(fb, 0, sizeof fb);
    float strips[] = {10, 10, 30, 10, 30, 20.5f, 10, 20.5f,  10, 20.5f, 30, 20.5f, 30, 30, 10, 30};
    raster_poly(&g, strips, 8, 4, W);                         /* two strips meeting inside row 20 */
    assert(PX(20, 20) == W && PX(20, 25) == W && PX(9, 20) == 0);

    memset(fb, 0, sizeof fb);
    raster_rect(&g, 10, 40, 60, 20, W, 10);                   /* a pill: corners smooth, middle solid */
    assert(PX(40, 50) == W && PX(10, 40) == 0 && PX(12, 42) != W);

    memset(fb, 0, sizeof fb);
    raster_line(&g, 90, 50, 150, 50, W, 4);                   /* clipped at x = 100 */
    assert(PX(95, 50) == W && PX(100, 50) == 0 && worked > 0);
    /* Over the shell's see-through key, an edge is the colour or the key, never a near-magenta blend
       (a fringe around shell pills over an app). Elsewhere it still blends. */
    for (int i = 0; i < RASTER_FB * RASTER_FB; i++) fb[i] = BADGE_KEY565;
    raster_rect(&g, 10, 40, 60, 20, 0x2124, 10);
    raster_circle(&g, 70, 20, 10, 11, 0x2124);
    int edges = 0;
    for (int y = 0; y < 100; y++)
        for (int x = 0; x < 100; x++) {
            assert(PX(x, y) == BADGE_KEY565 || PX(x, y) == 0x2124);
            edges += PX(x, y) == 0x2124;
        }
    assert(edges > 0 && PX(10, 40) == BADGE_KEY565 && PX(40, 50) == 0x2124);
    int whole[4] = {0, 0, RASTER_FB, RASTER_FB};
    g.clip = whole;
    arcs(&g, &worked);
    puts("raster ok");
    return 0;
}
