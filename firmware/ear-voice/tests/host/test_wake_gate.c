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

    /* The room: a steady noise becomes the floor and stops counting; speech above it counts at once,
       and a long word barely raises the floor; a quieter room or a fan switched on is learnt. */
    wake_gate_t room = {0};
    int loud = 0;
    for (int i = 0; i < 300; i++) loud += wake_gate_loud(&room, 900.0f * (i % 2 ? 1.3f : 0.7f), 32);   /* a fan */
    assert(loud == 0);
    assert(wake_gate_loud(&room, 900.0f * 2.5f, 32));               /* soft "Jarvis", 4 dB above */
    for (int i = 0; i < 25; i++) assert(wake_gate_loud(&room, 900.0f * 10, 32));   /* a 0.8 s word, 10 dB */
    assert(room.floor < 900.0f * 2);                             /* (about 2 dB) */
    for (int i = 0; i < 150; i++) wake_gate_loud(&room, 100.0f, 32);   /* the fan stops: in 5 s */
    assert(room.floor < 200.0f);
    assert(wake_gate_loud(&room, 900.0f, 32));                       /* now the old fan's level is loud */
    for (int i = 0; i < 1500; i++) wake_gate_loud(&room, 900.0f, 32);    /* switched on again: in 50 s */
    assert(!wake_gate_loud(&room, 900.0f, 32));
    wake_gate_t silent = {0};
    for (int i = 0; i < 100; i++) wake_gate_loud(&silent, 0.0f, 32);
    assert(!wake_gate_loud(&silent, 7.0f, 32));                      /* digital silence: a hiss is not loud */
    wake_gate_t strict = {.above = 4.0f};
    for (int i = 0; i < 100; i++) wake_gate_loud(&strict, 900.0f, 32);
    assert(!wake_gate_loud(&strict, 900.0f * 3, 32) && wake_gate_loud(&strict, 900.0f * 5, 32));   /* tuned */
    puts("wake gate: 13 checks passed");
    return 0;
}
