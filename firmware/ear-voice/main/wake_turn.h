/* A hands-free turn, frame by frame: whether it records, where it ends (wake_session.h), and the two
   windows in which words start a turn without the name: after a reply that waits for an answer
   (wake_follow.h) and right after a pause while Jarvis still decides (wake_go_on.h). wake_word.c feeds
   it the VAD's frames and does what it says; every rule of the turn is here. Model, clock and audio
   free: host-tested (tests/host/test_wake_turn.c). */
#pragma once
#include <stdbool.h>
#include "wake_session.h"
#include "wake_follow.h"
#include "wake_go_on.h"

enum { WAKE_TURN_LIMIT_MS = 15000 };          /* (wake_session.h's: a turn this long ended on time, not a pause) */
enum { WAKE_NO_START = 0, WAKE_FOLLOW_UP = 1, WAKE_GOES_ON = 2 };

typedef struct {
    bool recording, going_on;     /* going_on: the turn recorded goes on from one Jarvis still decides */
    wake_session_t session;
    wake_follow_t follow;
    wake_go_on_t go_on;
} wake_turn_t;

/* May the turn being recorded go on recording? allowed: a turn may run now (idle or listening, nothing
   playing, no key); deciding: Jarvis still decides the turn this one goes on from (until it answers this
   one's start, its phase stays thinking). */
static inline bool wake_turn_may(const wake_turn_t *t, bool allowed, bool deciding)
{
    return allowed || (t->going_on && deciding);
}

/* A turn started: by the name, a follow-up, or going on. */
static inline void wake_turn_start(wake_turn_t *t, bool going_on)
{
    t->recording = true;
    t->going_on = going_on;
    t->session = (wake_session_t){0};
    wake_go_on_end(&t->go_on);
}

/* Stopped from outside (a cancel, not allowed, lost samples, the clock's limit): nothing goes on from it. */
static inline void wake_turn_stop(wake_turn_t *t) { t->recording = t->going_on = false; }

/* One VAD frame of the turn being recorded. True: it ended (its pause, or its time); after a pause,
   the wearer may still go on. */
static inline bool wake_turn_record(wake_turn_t *t, bool speech, unsigned ms)
{
    if (!t->recording || !wake_session_step(&t->session, speech, ms)) return false;
    wake_turn_stop(t);
    if (t->session.speech >= 180 && t->session.elapsed < WAKE_TURN_LIMIT_MS) wake_go_on_arm(&t->go_on);
    return true;
}

/* A reply that waits for an answer ended: its follow-up window (and nothing goes on any more). */
static inline void wake_turn_follow_up(wake_turn_t *t) { wake_follow_arm(&t->follow); wake_go_on_end(&t->go_on); }
static inline void wake_turn_follow_end(wake_turn_t *t) { t->follow = (wake_follow_t){0}; }
static inline bool wake_turn_follow_open(const wake_turn_t *t) { return t->follow.armed && t->follow.left_ms > 0; }

/* Does a window want the microphone's next frames? */
static inline bool wake_turn_listening(const wake_turn_t *t)
{
    return !t->recording && (t->follow.armed || t->go_on.f.armed);
}

/* One VAD frame while nothing records: allowed (a turn may start now), deciding (Jarvis still decides
   the last turn). Which window starts a turn: WAKE_GOES_ON, WAKE_FOLLOW_UP, or WAKE_NO_START. */
static inline int wake_turn_listen(wake_turn_t *t, bool allowed, bool deciding, bool speech, unsigned ms)
{
    if (t->recording) return WAKE_NO_START;
    if (t->go_on.f.armed && wake_go_on_step(&t->go_on, deciding, speech && deciding, ms)) return WAKE_GOES_ON;
    if (t->follow.armed && wake_follow_step(&t->follow, allowed, speech && allowed, ms)) return WAKE_FOLLOW_UP;
    return WAKE_NO_START;
}
