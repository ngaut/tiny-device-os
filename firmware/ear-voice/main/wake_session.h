/* Sample-clock policy for a hands-free turn, independent of model and network. */
#pragma once
#include <stdbool.h>
typedef struct { unsigned elapsed, silence, speech; } wake_session_t;
static inline bool wake_session_step(wake_session_t *s, bool speech, unsigned ms)
{
    s->elapsed += ms;
    /* Detection precedes the wake phrase's acoustic/VAD tail. Do not arm the
       short command endpoint on that tail; audio capture itself stays intact. */
    if (s->elapsed > 600 && speech) { s->speech += ms; s->silence = 0; }
    else s->silence += ms;
    return s->elapsed >= 15000 || (s->speech >= 180 && s->silence >= 800) ||
           (s->speech < 180 && s->elapsed >= 5000);
}
