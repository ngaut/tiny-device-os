#include <assert.h>
#include <stdio.h>
#include "../../main/thumbnail.h"

static uint16_t src[360*360], dst[ICON*ICON];
int main(void)
{
    for (int i=0;i<360*360;i++) src[i]=0x1042;
    icon_scale(src,dst);
    for (int i=0;i<ICON*ICON;i++) assert(dst[i]==0x1042);

    /* A tiny glyph survives, even near an edge. */
    src[359*360+359]=0xffff;
    icon_scale(src,dst);
    assert(dst[ICON*ICON-1]==0xffff);

    /* The full-width line falls between nearest-neighbour samples. */
    for(int i=0;i<360;i++) src[180*360+i]=0xffff;
    icon_scale(src,dst);
    assert(dst[(ICON/2)*ICON+ICON/2]>0x1042 && dst[(ICON/2)*ICON+ICON/2]<0xffff);
    /* The shell draws a status glyph in the lower right of marked icons. */
    assert(icon_pixel(52,48,false) && !icon_pixel(52,48,true));
    assert(!icon_pixel(0,0,false) && icon_pixel(ICON/2,ICON/2,true));
    /* the corners blend: outside 0, inside 32, an edge pixel between */
    assert(icon_cover(0,0) == 0 && icon_cover(ICON/2,ICON/2) == 32 && icon_cover(3,4) == 32);
    assert(icon_cover(2,4) > 0 && icon_cover(2,4) < 32);
    for (int slot=0; slot<6; ++slot) {
        assert(icon_left(slot)+ICON/2==40+80*(slot%3));
        assert(icon_top(slot)+ICON<103+83*(slot/3));
    }
    puts("thumbnail: 4 checks passed");
}
