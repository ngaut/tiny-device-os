/* When WakeNet runs: around sound, not through silence. The model cost 11-13% of a core all day, most
   of it on a quiet room. A permissive VAD (cheap) opens the gate on sound; WakeNet then first hears the
   chunks kept while the gate was shut (the start of "Jarvis", before the VAD noticed it), then the live
   stream, until WAKE_GATE_HOLD_MS of quiet shut it again. Model and clock free: host-tested.

   The VAD alone opened on a quiet room's steady noise (a fan, the Mac) a third to half of the time:
   sound counts only when it is also louder than the room (wake_gate_loud): the floor is the room's
   mean level, learnt from the chunks that are not loud (and, slowly, from those that are, so a fan
   switched on becomes the room), and "Jarvis" stands above it. */
#pragma once
#include <stdbool.h>

#define WAKE_GATE_HOLD_MS 2000        /* quiet after sound before the model rests again */
#define WAKE_GATE_KEEP 24             /* chunks kept while shut: 24 x 32 ms = 768 ms of lead-in */

#define WAKE_GATE_ABOVE 2.0f          /* louder than the room: 2 x its mean square (+3 dB) */
#define WAKE_GATE_FLOOR_MIN 4.0f      /* (a floor of digital silence: any sound would be "loud") */
#define WAKE_GATE_ROOM_MS 1500        /* the floor follows the chunks that are not loud within about this */
#define WAKE_GATE_LOUD_MS 10000       /* ... and loud ones only this slowly (a word barely moves it) */

/* above: the margin (0: WAKE_GATE_ABOVE), tunable on the badge (wake.tune above_x10). */
typedef struct { bool shut; unsigned quiet_ms; float floor, above; } wake_gate_t;    /* {0}: open, as at start */

enum { WAKE_GATE_SKIP, WAKE_GATE_RUN, WAKE_GATE_OPENED };          /* OPENED: run the kept chunks first */

/* Is a chunk of ms milliseconds with mean square `energy` louder than the room? Learns the room as it goes. */
static inline bool wake_gate_loud(wake_gate_t *g, float energy, unsigned ms)
{
    if (energy < WAKE_GATE_FLOOR_MIN) energy = WAKE_GATE_FLOOR_MIN;
    if (g->floor <= 0) g->floor = energy;                       /* (the first chunk: the room as it is) */
    bool loud = energy > g->floor * (g->above > 0 ? g->above : WAKE_GATE_ABOVE);
    float k = (float)ms / (loud ? WAKE_GATE_LOUD_MS : WAKE_GATE_ROOM_MS);
    g->floor += (energy - g->floor) * (k > 1 ? 1 : k);
    return loud;
}

/* One chunk of ms milliseconds; heard: the VAD said speech in it (and wake_gate_loud: above the room). */
static inline int wake_gate_step(wake_gate_t *g, bool heard, unsigned ms)
{
    if (heard) {
        g->quiet_ms = 0;
        if (g->shut) { g->shut = false; return WAKE_GATE_OPENED; }
        return WAKE_GATE_RUN;
    }
    if (g->shut) return WAKE_GATE_SKIP;
    g->quiet_ms += ms;
    if (g->quiet_ms >= WAKE_GATE_HOLD_MS) { g->shut = true; return WAKE_GATE_SKIP; }
    return WAKE_GATE_RUN;
}
