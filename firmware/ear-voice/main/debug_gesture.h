/* One timed contact in full-screen pixels, from touchdown through release. */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#define DEBUG_TOUCH_POINTS 32
typedef struct { int ms, x, y; } debug_point_t;
typedef struct { int count; debug_point_t points[DEBUG_TOUCH_POINTS]; } debug_gesture_t;

static inline bool debug_gesture_valid(const debug_gesture_t *g)
{
    if (!g || g->count<2 || g->count>DEBUG_TOUCH_POINTS || g->points[0].ms!=0) return false;
    for (int i=0;i<g->count;i++) {
        const debug_point_t *p=&g->points[i];
        if (p->x<0 || p->x>=360 || p->y<0 || p->y>=360 || p->ms>5000 ||
            (i && p->ms<=g->points[i-1].ms)) return false;
    }
    return g->points[g->count-1].ms>=40;
}

static inline bool debug_gesture_sample(const debug_gesture_t *g, uint32_t elapsed, int *x, int *y)
{
    for (int i=1;i<g->count;i++) {
        const debug_point_t *b=&g->points[i], *a=b-1;
        if (elapsed<(uint32_t)b->ms) {
            int dt=(int)elapsed-a->ms, span=b->ms-a->ms;
            *x=a->x+(b->x-a->x)*dt/span;
            *y=a->y+(b->y-a->y)*dt/span;
            return true;
        }
    }
    *x=g->points[g->count-1].x;
    *y=g->points[g->count-1].y;
    return false;
}
