/* The gain on WakeNet's input. This badge's microphone delivers speech at -24 to -30 dBFS a metre
   away (the Mac's speaker: peaks of 1000-2300 over a room at about 900). Over the speaker 4x heard
   16/20 names where 1x heard 13/20 at 40% volume, and 8/20 where 1x heard 2/20 at 15%; in the silent
   check (badge.py wake-check, room noise) soft speech 14/20 where 1x heard 9/20, normal 18/20 both,
   with no more false wakes (8x heard less). Loud speech close to the badge must not clip: the gain falls as the recent peak rises, so the
   loudest peak lands at WAKE_GAIN_TOP.
   Q8 (256 = 1x). Host-tested. */
#pragma once
#include <stdint.h>

#define WAKE_GAIN_MAX 1024        /* 4x */
#define WAKE_GAIN_TOP 24000       /* where the loudest recent peak lands */

typedef struct { unsigned peak; } wake_gain_t;            /* {0}: no history yet */

/* One chunk's peak (0..32768) in: the gain for it out. The remembered peak falls about 3% a chunk
   (to a tenth in some 2.4 s of 32 ms chunks), so after a shout the gain returns within seconds. */
static inline int wake_gain_step(wake_gain_t *g, unsigned chunk_peak)
{
    unsigned decayed = g->peak - g->peak / 32;
    g->peak = chunk_peak > decayed ? chunk_peak : decayed;
    if (!g->peak) return WAKE_GAIN_MAX;
    unsigned fit = (unsigned)WAKE_GAIN_TOP * 256u / g->peak;
    return fit >= WAKE_GAIN_MAX ? WAKE_GAIN_MAX : fit < 256 ? 256 : (int)fit;
}
