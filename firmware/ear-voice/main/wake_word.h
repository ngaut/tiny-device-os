/* Local wake phrase detection. The detector itself never sends audio to a server. */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
typedef bool (*wake_allowed_fn)(void);
typedef bool (*wake_trigger_fn)(bool start);
bool wake_word_start(wake_allowed_fn allowed, wake_trigger_fn trigger);
bool wake_word_ready(void);
/* A reply that waits for an answer ended: listen a few seconds for it without the name (wake_follow.h). */
void wake_word_follow_up(void);
void wake_word_follow_end(void);
void wake_word_on_follow(void (*told)(bool open));   /* (the shell shows the window: voice.c) */      /* (a silent test is over: its window must not reach real speech) */
/* Going on after a pause: a hands-free turn ended on its pause (wake_session.h), and while Jarvis is
   still deciding (can: voice.c says a turn may join the words before it), speech that lasts starts a
   turn as a follow-up would (wake_follow.h), which Jarvis joins to those words. */
void wake_word_on_go_on(wake_allowed_fn can);
void wake_word_feed(const int16_t *pcm, size_t count);
void wake_word_cancel(void);
void wake_word_report(void);
/* Tuning over USB (badge.py wake-tune): the gain on WakeNet's input (x256), its threshold (x1000;
   0: the model's), the gate (0 off, 1 the VAD and the room's floor, 2 the VAD alone) and its margin
   over the room (x10; 0: WAKE_GATE_ABOVE). Negative leaves one as it is. Returns the settings now. */
void wake_word_tune(int gain_q8, int threshold_milli, int gate, int above_x10, int out[4]);
