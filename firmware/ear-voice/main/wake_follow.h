/* A follow-up without the name: when Jarvis's answer to the wearer has played, the badge listens a
   few seconds, and speech that lasts starts the next turn as "Jarvis" would (the client's 300 ms
   pre-roll keeps its first syllable). Every follow-up needed "Jarvis" again, and the name was the part
   most often missed. Silence or a cough sends nothing: no turn, no model call. Model and clock free:
   host-tested. */
#pragma once
#include <stdbool.h>

#define WAKE_FOLLOW_WINDOW_MS 5000      /* how long after the answer the badge listens */
#define WAKE_FOLLOW_SPEECH_MS 240       /* speech that starts a turn (within the 300 ms pre-roll) */

typedef struct { bool armed; unsigned left_ms, speech_ms, gap; } wake_follow_t;

/* An answer to the wearer ended (voice.c): listen once it has finished playing. */
static inline void wake_follow_arm(wake_follow_t *f) { *f = (wake_follow_t){.armed = true}; }

/* One VAD frame of ms. can: a turn may start (no audio playing, no turn running). True: start one. */
static inline bool wake_follow_step(wake_follow_t *f, bool can, bool speech, unsigned ms)
{
    if (!f->armed) return false;
    if (!can) {                                   /* still playing the answer: wait; later: give up */
        if (f->left_ms) *f = (wake_follow_t){0};
        return false;
    }
    if (!f->left_ms) f->left_ms = WAKE_FOLLOW_WINDOW_MS;
    /* Speech that lasts: one quiet frame inside a word is forgiven, two end it. Counting flickers up
       instead let room noise start turns. */
    if (speech) { f->speech_ms += ms; f->gap = 0; }
    else if (++f->gap >= 2) f->speech_ms = 0;
    else f->speech_ms = f->speech_ms > ms ? f->speech_ms - ms : 0;
    if (f->speech_ms >= WAKE_FOLLOW_SPEECH_MS) { *f = (wake_follow_t){0}; return true; }
    f->left_ms = f->left_ms > ms ? f->left_ms - ms : 0;
    if (!f->left_ms) *f = (wake_follow_t){0};
    return false;
}
