/* Local wake phrase detection. The detector itself never sends audio to a server. */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
typedef bool (*wake_allowed_fn)(void);
typedef bool (*wake_trigger_fn)(bool start);
bool wake_word_start(wake_allowed_fn allowed, wake_trigger_fn trigger);
bool wake_word_ready(void);
void wake_word_feed(const int16_t *pcm, size_t count);
void wake_word_cancel(void);
void wake_word_report(void);
/* Tuning over USB (badge.py wake-tune): the gain on WakeNet's input (x256), its threshold (x1000;
   0: the model's), the gate on or off. Negative leaves one as it is. Returns the settings now. */
void wake_word_tune(int gain_q8, int threshold_milli, int gate, int out[3]);
