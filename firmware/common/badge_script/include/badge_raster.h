/* The badge's vector shapes (raster.c) and smooth edges, shared by the drawing code and the host's
   pictures (lua_runtime.c's tile icons): a pixel an edge crosses is the colour blended with what is already there, by how
   much of it the shape covers. Colours are RGB565 as the frame buffer holds them.
   SPDX-License-Identifier: Apache-2.0 */
#pragma once
#include <stdint.h>
#include <math.h>

/* fg over bg by a / 32 (0..32). */
static inline uint16_t badge_blend565(uint16_t fg, uint16_t bg, unsigned a)
{
    uint32_t f = (fg | (uint32_t)fg << 16) & 0x07E0F81Fu, b = (bg | (uint32_t)bg << 16) & 0x07E0F81Fu;
    uint32_t m = ((f * a + b * (32 - a)) >> 5) & 0x07E0F81Fu;
    return (uint16_t)(m | m >> 16);
}

/* #ff00ff: where the shell's layer lets the app below show through (lua_runtime.c composes by it). An
   edge never blends with it: the blend is a near-magenta that is not the key, a fringe over the app. */
#define BADGE_KEY565 0xF81Fu

/* Paint *p with color at coverage a / 32: all of it, none, or a blend; over the key, all of it from
   half covered, else none (the app shows there). */
static inline void badge_cover(uint16_t *p, uint16_t color, unsigned a)
{
    if (a >= 32) *p = color;
    else if (*p == BADGE_KEY565) { if (a >= 16) *p = color; }
    else if (a) *p = badge_blend565(color, *p, a);
}

/* A round corner's edge, 0..1: a pixel whose centre is dx, dy past the corner circle's centre
   (radius r). raster_rect's corners and raster_round_cover share it: one edge to tune and test. */
static inline float raster_corner(float dx, float dy, float r)
{
    float c = r + 0.5f - sqrtf(dx * dx + dy * dy);
    return c <= 0 ? 0 : c >= 1 ? 1 : c;
}

/* How much of pixel (i, j) a w x h rectangle at 0, 0 with corners of radius r covers, 0..32: the edge
   raster_rect draws, for a picture shown in that shape (a Kept tile's icon, lua_runtime.c). */
static inline unsigned raster_round_cover(int i, int j, int w, int h, float r)
{
    r = fminf(r, fminf(floorf(w / 2.0f), floorf(h / 2.0f)));
    if (r <= 0) return 32;
    float px = i + 0.5f, py = j + 0.5f;
    float dx = fmaxf(r - px, px - (w - r)), dy = fmaxf(r - py, py - (h - r));
    if (dx <= 0 || dy <= 0) return 32;
    return (unsigned)(raster_corner(dx, dy, r) * 32 + 0.5f);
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
/* The box that arc's pixels lie in (x0, y0, x1, y1, exclusive): what a scene repaints when it moves. A
   short arc far from its centre takes a small part of its circle's box. */
void raster_arc_box(float x, float y, float r, double a, double b, float width, float box[4]);
void raster_line(const raster_t *g, float ax, float ay, float bx, float by, uint16_t color, float width);
void raster_rect(const raster_t *g, float x, float y, float w, float h, uint16_t color, float r);
/* xy: m points; n: they are polygons of n points each, filled as one shape (non-zero winding). */
void raster_poly(const raster_t *g, const float *xy, int m, int n, uint16_t color);
