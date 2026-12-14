/* wake_gate.h: the model runs around sound, rests through quiet, and hears the lead-in on reopening. */
#include <assert.h>
#include <stdio.h>
#include "../../main/wake_gate.h"

int main(void)
{
    wake_gate_t g = {0};
    assert(wake_gate_step(&g, false, 32) == WAKE_GATE_RUN);          /* open at start */
    int runs = 1;
    while (wake_gate_step(&g, false, 32) == WAKE_GATE_RUN) runs++;
    assert(runs * 32 >= WAKE_GATE_HOLD_MS - 32 && runs * 32 < WAKE_GATE_HOLD_MS + 32);   /* then rests */
    for (int i = 0; i < 1000; i++) assert(wake_gate_step(&g, false, 32) == WAKE_GATE_SKIP);
    assert(wake_gate_step(&g, true, 32) == WAKE_GATE_OPENED);        /* sound: the kept chunks first */
    assert(wake_gate_step(&g, true, 32) == WAKE_GATE_RUN);
    assert(wake_gate_step(&g, false, 32) == WAKE_GATE_RUN);          /* the hold after sound */
    for (int i = 0; i < 30; i++) assert(wake_gate_step(&g, false, 32) == WAKE_GATE_RUN);
    assert(wake_gate_step(&g, true, 32) == WAKE_GATE_RUN);           /* speech within the hold keeps it open */
    puts("wake gate: 5 checks passed");
    return 0;
}
