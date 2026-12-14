/* The badge's vector shapes (raster.c) and smooth edges, shared by the drawing code and the host's
   pictures (lua_runtime.c's tile icons): a pixel an edge crosses is the colour blended with what is already there, by how
   much of it the shape covers. Colours are RGB565 as the frame buffer holds them.
   SPDX-License-Identifier: Apache-2.0 */
#pragma once
#include <stdint.h>

/* fg over bg by a / 32 (0..32). */
static inline uint16_t badge_blend565(uint16_t fg, uint16_t bg, unsigned a)
{
    uint32_t f = (fg | (uint32_t)fg << 16) & 0x07E0F81Fu, b = (bg | (uint32_t)bg << 16) & 0x07E0F81Fu;
    uint32_t m = ((f * a + b * (32 - a)) >> 5) & 0x07E0F81Fu;
    return (uint16_t)(m | m >> 16);
}

/* Paint *p with color at coverage a / 32: all of it, none, or a blend. */
static inline void badge_cover(uint16_t *p, uint16_t color, unsigned a)
{
    if (a >= 32) *p = color;
    else if (a) *p = badge_blend565(color, *p, a);
}

/* Where raster.c draws: a frame buffer (stride pixels a row), the canvas's corner in it (co), the
   clip in canvas coordinates (x0, y0, x1, y1, exclusive), work(ctx, n) told before n pixels or rows
   are drawn (it may not return: badge_script.c's limit raises a Lua error), and scratch: raster_poly's
   RASTER_POLY_BYTES (unused by the others). */
typedef struct {
    uint16_t *fb;
    int stride, co;
    const int *clip;
    void (*work)(void *ctx, unsigned n);
    void *ctx;
    float *scratch;
} raster_t;

enum { RASTER_FB = 360, RASTER_POLY_MAX = 1024 };
#define RASTER_POLY_BYTES ((2 * RASTER_POLY_MAX + RASTER_POLY_MAX + RASTER_POLY_MAX + RASTER_FB + 2) * sizeof(float))

/* A disc (width > r) or a ring of that width, centred on pixel (cx, cy), its edge r + 0.5 out. */
void raster_circle(const raster_t *g, float cx, float cy, float r, float width, uint16_t color);
/* Degrees clockwise from 3 o'clock, a to b. */
void raster_arc(const raster_t *g, float x, float y, float r, double a, double b, uint16_t color, float width);
void raster_line(const raster_t *g, float ax, float ay, float bx, float by, uint16_t color, float width);
void raster_rect(const raster_t *g, float x, float y, float w, float h, uint16_t color, float r);
/* xy: m points; n: they are polygons of n points each, filled as one shape (non-zero winding). */
void raster_poly(const raster_t *g, const float *xy, int m, int n, uint16_t color);
