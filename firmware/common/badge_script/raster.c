/* The badge's vector shapes, with smooth edges (badge_raster.h): discs and rings, arcs, thick lines,
   rounded rectangles and polygons, into a frame buffer inside a clip. No Lua: badge_script.c's gfx
   calls and scene nodes draw through it, and it can be tested alone.
   SPDX-License-Identifier: Apache-2.0 */
#include "badge_raster.h"
#include <math.h>
#include <stdbool.h>
#include <stddef.h>

static int row_from(const raster_t *g, float y) { return (int)fmaxf((float)g->clip[1], fminf((float)g->clip[3], y)); }

typedef struct { float sx,sy,ex,ey; bool wide; } wedge_t;        /* an arc's: between two angles */

/* One solid run of a row, clipped. */
static void span(const raster_t *g, int y, int left, int right, uint16_t color)
{
    if (y < g->clip[1] || y >= g->clip[3]) return;
    int x0 = left < g->clip[0] ? g->clip[0] : left, x1 = right > g->clip[2] ? g->clip[2] : right;
    if (x0 >= x1) return;
    g->work(g->ctx, (unsigned)(x1 - x0));
    uint16_t *row = g->fb + (y + g->co) * g->stride + g->co;
    for (int x = x0; x < x1; x++) row[x] = color;
}

/* Smooth edges (badge_raster.h): a pixel an edge crosses is the colour blended with what is already
   there, by how much of it the shape covers. Hard edges stepped visibly on every pill, ring and line. */
static inline float cover01(float v) { return v <= 0 ? 0 : v >= 1 ? 1 : v; }

/* One pixel at coverage c (0..1), clipped. */
static void plot(const raster_t *g, int x, int y, uint16_t color, float c)
{
    if (c <= 0 || x < g->clip[0] || x >= g->clip[2] || y < g->clip[1] || y >= g->clip[3]) return;
    uint16_t *p = g->fb + (y + g->co) * g->stride + g->co + x;
    badge_cover(p, color, (unsigned)(c * 32 + 0.5f));
}

static bool in_wedge(const wedge_t *w, float dx, float dy)
{
    bool a = w->sx * dy - w->sy * dx >= -1e-9f, b = dx * w->ey - dy * w->ex >= -1e-9f;
    return w->wide ? a || b : a && b;
}

/* A disc (width > r) or a ring of that width, centred on pixel (cx, cy), its outer edge r + 0.5 from
   the centre as before; w: only the wedge between two angles (an arc). */
static void circle_rows(const raster_t *g, float cx, float cy, float r,
                        float width, uint16_t color, const wedge_t *w)
{
    if (r < 0 || width <= 0) return;
    float inner = fmaxf(0, r - width);
    int y0 = row_from(g, cy - r - 1), y1 = row_from(g, cy + r + 2);
    for (int y = y0; y < y1; y++) {
        g->work(g->ctx, 1);
        float dy = y - cy, dy2 = dy * dy;
        if (dy2 >= (r + 1) * (r + 1)) continue;
        float xe = sqrtf((r + 1) * (r + 1) - dy2);                    /* coverage ends here */
        float xf = r * r > dy2 ? sqrtf(r * r - dy2) : -1;             /* full up to here (outer) */
        float xq = inner > 0 ? sqrtf(fmaxf(0, (inner + 1) * (inner + 1) - dy2)) : 0;   /* full from here */
        int left = (int)ceilf(cx - xe), right = (int)floorf(cx + xe);
        int fl = (int)ceilf(cx - xf), fr = (int)floorf(cx + xf);      /* the solid run(s) */
        int ql = (int)floorf(cx - xq), qr = (int)ceilf(cx + xq);
        if (!w && fl <= fr) {
            if (inner > 0 && ql >= fl && qr <= fr) {
                span(g, y, fl, ql + 1, color);
                span(g, y, qr, fr + 1, color);
            } else if (inner <= 0) span(g, y, fl, fr + 1, color);
            else fl = right + 1, fr = left - 1;                      /* (thin ring here: all by pixel) */
        } else fl = right + 1, fr = left - 1;
        if (left < g->clip[0]) left = g->clip[0];
        if (right >= g->clip[2]) right = g->clip[2] - 1;
        if (left > right) continue;
        int hl = 1, hr = 0;                                           /* a ring's hole in this row: */
        if (inner * inner > dy2) {                                    /* nothing is drawn there, so it */
            float xi = sqrtf(inner * inner - dy2);                    /* is not visited (a thin arc cost */
            hl = (int)ceilf(cx - xi), hr = (int)floorf(cx + xi);      /* its whole disc) */
        }
        unsigned edge = 0;
        for (int x = left; x <= right; x++) {
            if (x >= hl && x <= hr) { x = hr; continue; }
            bool solid = x >= fl && x <= fr && (inner <= 0 || x <= ql || x >= qr);
            if (solid) continue;                                      /* (drawn by span) */
            edge++;
            float dx = x - cx, d = sqrtf(dx * dx + dy2);
            float c = cover01(r + 1 - d) * (inner > 0 ? cover01(d - inner) : 1);
            if (c > 0 && (!w || in_wedge(w, dx, dy))) plot(g, x, y, color, c);
        }
        g->work(g->ctx, edge);
    }
}

static const float RAD = 3.14159265358979323846f / 180;

/* An arc's ends within 0..360 and how far it sweeps, clockwise from a (360: the whole ring). */
static float arc_sweep(double *a, double *b)
{
    *a = fmod(*a, 360); if (*a < 0) *a += 360;
    *b = fmod(*b, 360); if (*b < 0) *b += 360;
    float sweep = *b - *a;
    return sweep <= 0 ? sweep + 360 : sweep;
}

/* The box an arc's pixels lie in (badge_raster.h): its two ends at both edges of its width and where
   it crosses an axis, not its whole circle. */
void raster_arc_box(float x, float y, float r, double a, double b, float width, float box[4])
{
    float sweep = arc_sweep(&a, &b), out = r + 1, in = fmaxf(0, r - width);
    box[0] = x - r - 1, box[1] = y - r - 1, box[2] = x + r + 2, box[3] = y + r + 2;      /* (the ring's) */
    if (sweep == 360) return;
    float lo[2] = {INFINITY, INFINITY}, hi[2] = {-INFINITY, -INFINITY};
    for (int i = 0; i < 6; i++) {                          /* its two ends, then the axes it crosses */
        float deg = i == 0 ? (float)a : i == 1 ? (float)b : (i - 2) * 90.0f;
        if (i >= 2 && fmodf(deg - (float)a + 360, 360) > sweep) continue;
        float at[2] = {cosf(deg * RAD), sinf(deg * RAD)};
        for (int k = 0; k < 2; k++)
            for (int axis = 0; axis < 2; axis++) {
                float v = at[axis] * (k ? in : out);
                lo[axis] = fminf(lo[axis], v), hi[axis] = fmaxf(hi[axis], v);
            }
    }
    box[0] = fmaxf(box[0], x + lo[0] - 1), box[1] = fmaxf(box[1], y + lo[1] - 1);
    box[2] = fminf(box[2], x + hi[0] + 2), box[3] = fminf(box[3], y + hi[1] + 2);
}

void raster_arc(const raster_t *g, float x, float y, float r, double a, double b,
                     uint16_t color, float width)
{
    float sweep = arc_sweep(&a, &b);
    if (sweep == 360) { circle_rows(g, x, y, r, width, color, NULL); return; }
    /* Degrees clockwise from 3 o'clock (the screen's y grows down). */
    wedge_t w = {cosf((float)a * RAD), sinf((float)a * RAD), cosf((float)b * RAD), sinf((float)b * RAD), sweep > 180};
    float box[4];                                          /* only the rows and columns it reaches */
    raster_arc_box(x, y, r, a, b, width, box);
    int clip[4] = {(int)fmaxf((float)g->clip[0], floorf(box[0])), (int)fmaxf((float)g->clip[1], floorf(box[1])),
                   (int)fminf((float)g->clip[2], ceilf(box[2])), (int)fminf((float)g->clip[3], ceilf(box[3]))};
    if (clip[0] >= clip[2] || clip[1] >= clip[3]) return;
    raster_t part = *g;
    part.clip = clip;
    circle_rows(&part, x, y, r, width, color, &w);
}

/* Scan-convert a thick segment and its round caps once per visible row, the pixels near its edge by
   their distance from it (smooth). */
void raster_line(const raster_t *g, float ax, float ay, float bx, float by,
                      uint16_t color, float width)
{
    ax += 0.5f, ay += 0.5f, bx += 0.5f, by += 0.5f;
    if (width <= 0) return;
    if (width == 1 && (ax == bx || ay == by)) {
        int x0 = (int)fminf(ax, bx), x1 = (int)fmaxf(ax, bx) + 1;
        for (int y = row_from(g, fminf(ay, by)), y1 = row_from(g, fmaxf(ay, by) + 1); y < y1; y++)
            span(g, y, x0, x1, color);
        return;
    }
    float dx = bx - ax, dy = by - ay, len2 = dx * dx + dy * dy, len = sqrtf(len2), r = width / 2, R = r + 0.5f;
    float nx = len ? -dy / len * R : R, ny = len ? dx / len * R : 0;
    float xs[] = {ax + nx, bx + nx, bx - nx, ax - nx}, ys[] = {ay + ny, by + ny, by - ny, ay - ny};
    int y0 = row_from(g, floorf(fminf(ay, by) - R)), y1 = row_from(g, ceilf(fmaxf(ay, by) + R));
    for (int y = y0; y < y1; y++) {
        g->work(g->ctx, 1);
        float py = y + 0.5f, left = INFINITY, right = -INFINITY;
        for (int i = 0; i < 4; i++) {
            int j = (i + 1) % 4;
            if ((ys[i] <= py && py < ys[j]) || (ys[j] <= py && py < ys[i])) {
                float x = xs[i] + (py - ys[i]) * (xs[j] - xs[i]) / (ys[j] - ys[i]);
                left = fminf(left, x); right = fmaxf(right, x);
            }
        }
        for (int i = 0; i < 2; i++) {
            float cx = i ? bx : ax, cy = i ? by : ay, d = py - cy;
            if (fabsf(d) < R) {
                float w = sqrtf(fmaxf(0, R * R - d * d));
                left = fminf(left, cx - w); right = fmaxf(right, cx + w);
            }
        }
        if (left > right) continue;
        int x0 = (int)floorf(left - 0.5f), x1 = (int)ceilf(right - 0.5f);
        if (x0 < g->clip[0]) x0 = g->clip[0];
        if (x1 >= g->clip[2]) x1 = g->clip[2] - 1;
        if (x0 > x1) continue;
        g->work(g->ctx, (unsigned)(x1 - x0 + 1));
        for (int x = x0; x <= x1; x++) {
            float px = x + 0.5f - ax, qy = py - ay;
            float t = len2 > 0 ? (px * dx + qy * dy) / len2 : 0;
            t = t < 0 ? 0 : t > 1 ? 1 : t;
            float ex = px - t * dx, ey = qy - t * dy;
            plot(g, x, y, color, raster_corner(ex, ey, r));
        }
    }
}

/* A filled polygon, or several of n points each filled as one shape (non-zero winding: pieces that
   touch show no seam), smooth: four sub-rows a row, each span's ends to a fraction of a pixel, the
   coverage summed per pixel before it is blended. xy: canvas coordinates, m points in all. */
void raster_poly(const raster_t *g, const float *xy, int m, int n, uint16_t color)
{
    float *cx = g->scratch + 2 * RASTER_POLY_MAX, *cd = cx + RASTER_POLY_MAX, *cov = cd + RASTER_POLY_MAX;
    if (m < 3 || n < 3) return;
    float y0 = INFINITY, y1 = -INFINITY, x0 = INFINITY, x1 = -INFINITY;
    for (int i = 0; i < m; i++) {
        x0 = fminf(x0, xy[2 * i]), x1 = fmaxf(x1, xy[2 * i]);
        y0 = fminf(y0, xy[2 * i + 1]), y1 = fmaxf(y1, xy[2 * i + 1]);
    }
    int r0 = row_from(g, floorf(y0)), r1 = row_from(g, ceilf(y1));
    int c0 = (int)fmaxf((float)g->clip[0], floorf(x0)), c1 = (int)fminf((float)g->clip[2], ceilf(x1));
    if (r0 >= r1 || c0 >= c1) return;
    for (int row = r0; row < r1; row++) {
        g->work(g->ctx, (unsigned)(c1 - c0));
        for (int x = c0; x < c1; x++) cov[x] = 0;
        for (int sub = 0; sub < 4; sub++) {
            float sy = row + (sub + 0.5f) / 4;
            int k = 0;
            for (int p = 0; p < m; p++) {                     /* the crossings of this sub-row */
                int base = p / n * n, q = p + 1 == base + n ? base : p + 1;
                float ay = xy[2 * p + 1], by = xy[2 * q + 1];
                if (ay == by || sy < fminf(ay, by) || sy >= fmaxf(ay, by)) continue;
                float ax = xy[2 * p], bx = xy[2 * q];
                float x = ax + (sy - ay) * (bx - ax) / (by - ay);
                int j = k++;
                while (j > 0 && cx[j - 1] > x) { cx[j] = cx[j - 1], cd[j] = cd[j - 1]; j--; }
                cx[j] = x, cd[j] = by > ay ? 1.0f : -1.0f;
            }
            int wind = 0;                                      /* spans where the winding is not zero */
            float start = 0;
            for (int j = 0; j < k; j++) {
                int was = wind;
                wind += (int)cd[j];
                if (was == 0 && wind != 0) start = cx[j];
                else if (was != 0 && wind == 0) {
                    float a = fmaxf(start, (float)c0), b = fminf(cx[j], (float)c1);
                    for (int x = (int)floorf(a); x < b; x++) {
                        float o = fminf(x + 1.0f, b) - fmaxf((float)x, a);
                        if (o > 0) cov[x] += o / 4;
                    }
                }
            }
        }
        uint16_t *line = g->fb + (row + g->co) * g->stride + g->co;
        for (int x = c0; x < c1; x++) {
            float c = cov[x];
            if (c <= 0.004f) continue;
            badge_cover(&line[x], color, c >= 1 ? 32 : (unsigned)(c * 32 + 0.5f));
        }
    }
}

/* A rectangle; with radius r its corners are quarter circles, their edge pixels by coverage. */
void raster_rect(const raster_t *g, float x, float y, float w, float h, uint16_t color, float r)
{
    if (w <= 0 || h <= 0) return;
    r = fmaxf(0, fminf(r, fminf(floorf(w / 2), floorf(h / 2))));
    for (int row = row_from(g, y), y1 = row_from(g, y + h); row < y1; row++) {
        g->work(g->ctx, 1);
        float py = row + 0.5f, dy = fmaxf((y + r) - py, py - (y + h - r));   /* > 0: a corner row */
        if (r <= 0 || dy <= 0) { span(g, row, x, x + w, color); continue; }
        int k = (int)ceilf(r);
        span(g, row, x + k, x + w - k, color);
        g->work(g->ctx, (unsigned)(2 * k));
        for (int i = 0; i < k; i++) {
            float c = raster_corner(r - (i + 0.5f), dy, r);
            plot(g, (int)x + i, row, color, c);
            plot(g, (int)(x + w) - 1 - i, row, color, c);
        }
    }
}


void raster_circle(const raster_t *g, float cx, float cy, float r, float width, uint16_t color)
{
    circle_rows(g, cx, cy, r, width, color, NULL);
}
