/* Convert a 360px RGB565 preview to a 58px icon. Trim plain margins and
   average each source block so thin strokes survive reduction. An app that paints a whole screen
   (its background is the content) fills the icon edge to edge with its middle square, so the icon's
   round corners (icon_cover) are its corners: a margin left it a hard-cornered square inside the tile. */
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <stdbool.h>
#include <math.h>

#define ICON 58

/* Where a tile sits and how round its corners are is the shell's (chrome.lua C.tile: the icon node's
   radius); the host shows the icon with that radius (lua_runtime.c h_image, raster_round_cover). */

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
    int span = 1 + (r-l > b-t ? r-l : b-t), ox = 60, oy = 60;
    if (span >= 200) span = 240;                     /* a whole screen: the 240px square in the middle */
    else {
        span += span/5;
        if (span < ICON) span = ICON;
        ox = icon_origin((l+r)/2,span), oy = icon_origin((t+b)/2,span);
    }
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
