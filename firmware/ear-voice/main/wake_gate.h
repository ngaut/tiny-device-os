/* When WakeNet runs: around sound, not through silence. The model cost 11-13% of a core all day, most
   of it on a quiet room. A permissive VAD (cheap) opens the gate on sound; WakeNet then first hears the
   chunks kept while the gate was shut (the start of "Jarvis", before the VAD noticed it), then the live
   stream, until WAKE_GATE_HOLD_MS of quiet shut it again. Model and clock free: host-tested. */
#pragma once
#include <stdbool.h>

#define WAKE_GATE_HOLD_MS 2000        /* quiet after sound before the model rests again */
#define WAKE_GATE_KEEP 24             /* chunks kept while shut: 24 x 32 ms = 768 ms of lead-in */

typedef struct { bool shut; unsigned quiet_ms; } wake_gate_t;     /* {0}: open, as at start */

enum { WAKE_GATE_SKIP, WAKE_GATE_RUN, WAKE_GATE_OPENED };          /* OPENED: run the kept chunks first */

/* One chunk of ms milliseconds; heard: the VAD said speech in it. */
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
