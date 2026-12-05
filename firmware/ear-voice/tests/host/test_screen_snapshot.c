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
                assert(s_mode_new && s_app_pending && s_dirty[SHELL].x1==40 && s_dirty[APP].x1==5);
                assert(script_screen_snapshot(pixels));
                assert(!memcmp(before,pixels,sizeof pixels));
                uint16_t *out=lcd; int r[4];
                assert(script_compose(&out,r));
                assert(r[0]==0 && r[1]==0 && r[2]==SQ && r[3]==SQ);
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
    s_dirty[SHELL].x0=s_dirty[SHELL].x1=0; s_dirty[APP].x0=s_dirty[APP].x1=0;
    s_mode_new=false; shell[9*SQ+7]=swap16(0xffff); grow(SHELL,7,9,8,10);
    assert(script_screen_snapshot(pixels));
    uint16_t *out=lcd; int r[4]; assert(script_compose(&out,r));
    assert(r[0]==7 && r[1]==9 && r[2]==8 && r[3]==10 && out[0]==pixels[9*SQ+7]);
    script_transfer_done(&out);
    puts("Snapshots preserve damage and DMA ownership; shell/app/keyed/sliding frames match LCD composition.");
    return 0;
}
