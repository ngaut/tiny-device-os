/* USB gestures use screen pixels, then enter the kernel's normal touch path.
 * Pure timing/validation shared by firmware and host tests. */
#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef struct { int x0, y0, x1, y1, duration_ms; } debug_gesture_t;
static inline bool debug_gesture_valid(const debug_gesture_t *g)
{
    return g && g->x0 >= 0 && g->x0 < 360 && g->y0 >= 0 && g->y0 < 360 &&
        g->x1 >= 0 && g->x1 < 360 && g->y1 >= 0 && g->y1 < 360 &&
        g->duration_ms >= 40 && g->duration_ms <= 5000;
}
static inline bool debug_gesture_sample(const debug_gesture_t *g, uint32_t elapsed, int *x, int *y)
{
    uint32_t t = elapsed < (uint32_t)g->duration_ms ? elapsed : (uint32_t)g->duration_ms;
    *x = g->x0 + (g->x1 - g->x0) * (int)t / g->duration_ms;
    *y = g->y0 + (g->y1 - g->y0) * (int)t / g->duration_ms;
    return elapsed < (uint32_t)g->duration_ms;
}
