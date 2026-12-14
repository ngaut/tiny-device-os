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
    /* An app that paints its whole square (a background) fills the icon to its corners: no hard-cornered
       square inside the tile's margin. */
    for (int i=0;i<360*360;i++) src[i]=0;
    for (int y=60;y<300;y++) for (int x=60;x<300;x++) src[y*360+x]=0x1042;
    src[150*360+150]=0xffff;
    icon_scale(src,dst);
    assert(dst[0]==0x1042 && dst[ICON-1]==0x1042 && dst[ICON*ICON-1]==0x1042 && dst[(ICON-1)*ICON]==0x1042);
    puts("thumbnail: 4 checks passed");
}
