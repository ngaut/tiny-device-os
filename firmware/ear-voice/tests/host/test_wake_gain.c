/* wake_gain.h: soft speech is raised 4x, loud speech is not clipped, and the gain comes back. */
#include <assert.h>
#include <stdio.h>
#include "../../main/wake_gain.h"

int main(void)
{
    wake_gain_t g = {0};
    assert(wake_gain_step(&g, 0) == WAKE_GAIN_MAX);
    for (int i = 0; i < 50; i++) assert(wake_gain_step(&g, 2000) == WAKE_GAIN_MAX);      /* speech a metre off */
    int loud = wake_gain_step(&g, 16000);                                               /* close and loud */
    assert(loud < WAKE_GAIN_MAX && 16000u * (unsigned)loud / 256 <= WAKE_GAIN_TOP + 32);
    assert(wake_gain_step(&g, 32768) == 256);                                           /* full scale: 1x */
    int back = 0;
    while (wake_gain_step(&g, 900) < WAKE_GAIN_MAX) back++;                             /* quiet again */
    assert(back > 30 && back < 200);                                                    /* 1-6 s of chunks */
    puts("wake gain: 4 checks passed");
    return 0;
}
