/* The badge's motion on a PC: the hand mount and the fusion's signs (the gestures are Lua now:
   badge_scripts/lib/gestures.lua, tested in firmware/common/badge_script/tests).
   cc -I.. test_motion_fusion.c ../motion_fusion.c -lm
   (tests/run_all.sh runs it)  SPDX-License-Identifier: Apache-2.0 */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "motion_fusion.h"

static int fails, checks;
#define CHECK(c, ...) do { checks++; if (!(c)) { fails++; printf("FAIL %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)
#define R2D 57.29577951308232f
#define D2R 0.017453292519943295f

/* pitch, roll (deg) of the fusion after 3 s at rest with this "up" in the DEVICE frame (the
   accelerometer reads +1 g along up), through the hand mount, as pose.c computes them */
static void settle(const float up_dev[3], float *pitch, float *roll)
{
    motion_fusion_t f;
    motion_fusion_init(&f);
    float g0[3] = {0, 0, 0}, a[3];
    motion_mount_apply(MOTION_MOUNT_HAND, up_dev, a);
    for (int i = 0; i < 300; i++) motion_fusion_update(&f, g0, a, 0.01f, true);
    float w = f.q[0], x = f.q[1], y = f.q[2], z = f.q[3];
    float r20 = 2 * (x * z - w * y), r21 = 2 * (y * z + w * x), r22 = 1 - 2 * (x * x + y * y);
    r21 = r21 > 1 ? 1 : (r21 < -1 ? -1 : r21);
    *pitch = -asinf(r21) * R2D;
    *roll = atan2f(-r20, r22) * R2D;
}


int main(void)
{
    /* the frame: upright (screen toward the holder, top edge up) is pitch 0, roll 0 */
    float p, r;
    CHECK(motion_mount_valid(MOTION_MOUNT_HAND), "the hand mount is a proper rotation");
    settle((float[]){0, 1, 0}, &p, &r);
    CHECK(fabsf(p) < 1 && fabsf(r) < 1, "upright: pitch %.1f roll %.1f", p, r);
    float th = 30 * D2R;
    settle((float[]){0, cosf(th), sinf(th)}, &p, &r);          /* top edge tipped away: the screen looks up */
    CHECK(fabsf(p - 30) < 2 && fabsf(r) < 2, "tipped forward 30: pitch +30 (%.1f), roll 0 (%.1f)", p, r);
    settle((float[]){-sinf(th), cosf(th), 0}, &p, &r);         /* right side down: +X points below level */
    CHECK(fabsf(r - 30) < 2 && fabsf(p) < 2, "right side down 30: roll +30 (%.1f), pitch 0 (%.1f)", r, p);
    settle((float[]){0, 0, -1}, &p, &r);                       /* face down: the screen normal points down */
    CHECK(p < -80, "face down: tipped back past 80 (pitch %.1f); the accelerometer's z is then -1 g", p);

    printf("motion: %d/%d checks passed\n", checks - fails, checks);
    return fails != 0;
}
