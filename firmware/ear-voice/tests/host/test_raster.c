/* The vector shapes (firmware/common/badge_script/raster.c) alone, no Lua: solid inside, smooth at
   the edge, clipped, and polygons filled as one shape without a seam.
   SPDX-License-Identifier: Apache-2.0 */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../../../common/badge_script/raster.c"

static uint16_t fb[RASTER_FB * RASTER_FB];
static float scratch[RASTER_POLY_BYTES / sizeof(float)];
static unsigned worked;
static void work(void *ctx, unsigned n) { (void)ctx; worked += n; }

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
    puts("raster ok");
    return 0;
}
