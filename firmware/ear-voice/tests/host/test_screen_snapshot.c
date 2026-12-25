/* Isolate compositor state: a live Lua task can legitimately paint between
 * two captures, so comparing concurrent screenshots is not a valid test. */
#include "../../main/lua_runtime.c"
#include <assert.h>

int main(void)
{
    s_pixels_mu=jv_mutex_new();
    assert(s_pixels_mu);
    uint16_t shell[SQ*SQ], app[SQ*SQ], under[SQ*SQ], pixels[SQ*SQ], before[SQ*SQ], lcd[SQ*SQ];
    s_layer[SHELL]=shell; s_layer[APP]=app; s_under=under;
    for (int i=0;i<SQ*SQ;i++) { shell[i]=swap16(0x001f); app[i]=swap16(0x07e0); under[i]=swap16(0xf800); }
    for (int mode=0;mode<=2;mode++) {
        for (int shift=-180;shift<=180;shift+=180) {
            for (int background=0;background<=2;background++) {
                s_mode=mode; s_panel=shift!=0; s_offset=shift; s_under_mode=background;
                shell[180*SQ+180]=swap16(KEY_565);
                s_mode_new=true; s_app_pending=true;
                grow(SHELL,2,3,40,50); grow(APP,1,1,5,5);
                assert(script_screen_snapshot(before));
                assert(s_mode_new && s_app_pending && s_ndirty[SHELL]==1 && s_dirty[SHELL][0][2]==40 && s_dirty[APP][0][2]==5);
                assert(script_screen_snapshot(pixels));
                assert(!memcmp(before,pixels,sizeof pixels));
                uint16_t *out=lcd; int r[SCRIPT_RECTS][4];
                assert(script_compose(&out,r)==1);
                assert(r[0][0]==0 && r[0][1]==0 && r[0][2]==SQ && r[0][3]==SQ);
                assert(!memcmp(before,out,sizeof pixels));
                assert(script_screen_snapshot(pixels)); /* also while LCD borrows APP */
                assert(!memcmp(before,pixels,sizeof pixels));
                script_transfer_done(&out);
            }
        }
    }
    /* Independent oracle for overlay keying and partial rectangle copies. */
    s_mode=SCRIPT_LAYERS_APP_OVER; s_panel=false; s_offset=0;
    assert(script_screen_snapshot(pixels));
    assert(pixels[180*SQ+180]==swap16(0x07e0) && pixels[0]==swap16(0x001f));
    s_ndirty[SHELL]=s_ndirty[APP]=0;
    s_mode_new=false; shell[9*SQ+7]=swap16(0xffff); grow(SHELL,7,9,8,10);
    assert(script_screen_snapshot(pixels));
    uint16_t *out=lcd; int r[SCRIPT_RECTS][4]; assert(script_compose(&out,r)==1);
    assert(r[0][0]==7 && r[0][1]==9 && r[0][2]==8 && r[0][3]==10 && out[0]==pixels[9*SQ+7]);
    script_transfer_done(&out);
    /* Two changes far apart go as two rectangles, one after the other in out, not the box around both. */
    shell[300*SQ+300]=swap16(0xf81f); grow(SHELL,7,9,8,10); grow(SHELL,300,300,301,301);
    assert(script_screen_snapshot(pixels));
    out=lcd; assert(script_compose(&out,r)==2);
    assert(r[0][2]-r[0][0]==1 && r[1][2]-r[1][0]==1 && out[0]==pixels[r[0][1]*SQ+r[0][0]] && out[1]==pixels[r[1][1]*SQ+r[1][0]]);
    script_transfer_done(&out);
    /* Bands that overlap but do not merge add up to more than the screen: they go as one rectangle,
       never past the end of out (the shell's top and bottom bands, the app's left and right). */
    grow(SHELL,0,0,SQ,100); grow(SHELL,0,260,SQ,SQ); grow(APP,0,0,100,SQ); grow(APP,260,0,SQ,SQ);
    out=lcd; int n=script_compose(&out,r);
    long total=0;
    for (int k=0;k<n;k++) total+=(long)(r[k][2]-r[k][0])*(r[k][3]-r[k][1]);
    assert(total<=(long)SQ*SQ);
    script_transfer_done(&out);
    puts("Snapshots preserve damage and DMA ownership; shell/app/keyed/sliding frames match LCD composition.");
    /* What Jarvis looks at: the app's own layer at half size, little endian, each pixel the mean of
       four; never the shell's layer, and nothing while no app holds the screen. */
    static uint8_t picture[SCRIPT_PICTURE*SCRIPT_PICTURE*2];
    for (int i=0;i<SQ*SQ;i++) { shell[i]=swap16(0x001f); app[i]=swap16(0x07e0); }
    s_layer[SHELL]=shell; s_layer[APP]=app;
    app[20*SQ+10]=app[20*SQ+11]=swap16(0xffff); app[21*SQ+10]=app[21*SQ+11]=swap16(0x0000);
    s_app_screen=false;
    assert(!script_app_picture(picture));
    s_app_screen=true;
    assert(script_app_picture(picture));
    assert(picture[0]==0xe0 && picture[1]==0x07);                       /* green, low byte first */
    const uint8_t *half=picture+2*(10*SCRIPT_PICTURE+5);                /* two white and two black: grey */
    assert((half[0] | half[1]<<8)==(16<<11 | 32<<5 | 16));
    for (int i=0;i<SCRIPT_PICTURE*SCRIPT_PICTURE;i++) assert((picture[2*i] | picture[2*i+1]<<8)!=0x001f);
    return 0;
}
