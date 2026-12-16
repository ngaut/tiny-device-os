/* Going on after a pause (wake_word.c): a hands-free turn ended on its pause, and while Jarvis still
   decides, speech that lasts (wake_follow.h's rule) starts a turn that joins the words before it. Only
   the gap in which someone carries on a sentence: speech must begin within WAKE_GO_ON_MS of the pause,
   so a colleague talking later, while Jarvis works (writing an app takes 10 to 30 s), never cuts it;
   later words are a new turn and need the name. Model and clock free: host-tested. */
#pragma once
#include <stdbool.h>
#include "wake_follow.h"

#define WAKE_GO_ON_MS 2500      /* after the pause was heard: how long the wearer may still go on */

typedef struct { wake_follow_t f; unsigned age_ms; } wake_go_on_t;

static inline void wake_go_on_arm(wake_go_on_t *g) { *g = (wake_go_on_t){0}; wake_follow_arm(&g->f); }
static inline void wake_go_on_end(wake_go_on_t *g) { *g = (wake_go_on_t){0}; }

/* One VAD frame of ms. deciding: Jarvis still decides (its thinking phase, nothing playing, no key).
   True: start the turn that goes on. */
static inline bool wake_go_on_step(wake_go_on_t *g, bool deciding, bool speech, unsigned ms)
{
    if (!g->f.armed) return false;
    g->age_ms += ms;
    if (g->age_ms > WAKE_GO_ON_MS && g->f.speech_ms == 0) {   /* (speech begun in time may finish) */
        wake_go_on_end(g);
        return false;
    }
    if (!deciding) {                     /* before Jarvis starts thinking: wait; once it has answered: over */
        if (g->f.left_ms) wake_go_on_end(g);
        return false;
    }
    bool start = wake_follow_step(&g->f, true, speech, ms);
    if (start) wake_go_on_end(g);
    return start;
}
