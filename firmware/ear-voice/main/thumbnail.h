/* Convert a 360px RGB565 preview to a 58px icon. Trim plain margins and
   average each source block so thin strokes survive reduction. */
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <stdbool.h>
#include <math.h>

#define ICON 58

/* Coordinates relative to the central square, matching chrome.tile. */
static inline int icon_left(int slot) { return 11 + slot % 3 * 80; }
static inline int icon_top(int slot) { return 40 + slot / 3 * 83; }
static inline bool icon_pixel(int x, int y, bool marked)
{
    /* Samples are pixel centers in half-pixel units. Leave the 12px
       round corners and the status marker in the shell layer intact. */
    int dx = abs(2*x+1-ICON)-(ICON-24), dy = abs(2*y+1-ICON)-(ICON-24);
    if (dx>0 && dy>0 && dx*dx+dy*dy>24*24) return false;
    dx = 2*x+1-2*55;
    dy = 2*y+1-2*51;
    return !marked || dx*dx+dy*dy>24*24;
}

/* How much of pixel (x, y) lies inside the icon's 12px round corners: 0..32. The corner pixels are
   blended with the tile under them, so the corners are smooth (icon_pixel's cut stepped). */
static inline unsigned icon_cover(int x, int y)
{
    int dx = abs(2*x+1-ICON)-(ICON-24), dy = abs(2*y+1-ICON)-(ICON-24);   /* half pixels past the inset */
    if (dx<=0 || dy<=0) return 32;
    int d2 = dx*dx+dy*dy;
    if (d2 <= 23*23) return 32;
    if (d2 >= 25*25) return 0;
    int c = (int)((25 - sqrtf((float)d2)) * 16 + 0.5f);            /* 24 half pixels = the edge, at half */
    return c < 0 ? 0 : c > 32 ? 32 : (unsigned)c;
}

static inline int icon_origin(int center, int span)
{
    int start = center - span / 2;
    return start < 0 ? 0 : start + span > 360 ? 360 - span : start;
}

static inline void icon_scale(const uint16_t *src, uint16_t *out)
{
    int l=360, r=-1, t=360, b=-1;
    for (int y=0; y<360; ++y) {
        for (int x=0; x<360; ++x) {
            if (src[y*360+x] == src[0]) continue;
            if (x<l) l=x;
            if (x>r) r=x;
            if (y<t) t=y;
            b=y;
        }
    }
    int span = 1 + (r-l > b-t ? r-l : b-t);
    span += span/5;
    if (span < ICON) span = ICON;
    if (span > 360) span = 360;
    int ox = icon_origin((l+r)/2,span), oy = icon_origin((t+b)/2,span);
    for (int y=0; y<ICON; ++y) {
        int y0=oy+y*span/ICON, y1=oy+(y+1)*span/ICON;
        for (int x=0; x<ICON; ++x) {
            int x0=ox+x*span/ICON, x1=ox+(x+1)*span/ICON;
            unsigned n=(x1-x0)*(y1-y0), red=n/2, green=n/2, blue=n/2;
            for (int j=y0; j<y1; ++j) {
                for (int i=x0; i<x1; ++i) {
                    unsigned v=src[j*360+i];
                    red+=v>>11;
                    green+=(v>>5)&63;
                    blue+=v&31;
                }
            }
            out[y*ICON+x]=((red/n)<<11)|((green/n)<<5)|(blue/n);
        }
    }
}
