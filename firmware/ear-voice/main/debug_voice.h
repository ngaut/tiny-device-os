/* One volatile, owner-authenticated replay, clocked by real microphone samples. */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "cJSON.h"
#include "voice.h"

void debug_voice_init(void);
const char *debug_voice_request(uint32_t owner, cJSON *request, cJSON *result);
void debug_voice_mic(int16_t *pcm, size_t count);
void debug_voice_tick(void);
void debug_voice_phase(voice_phase_t phase);
void debug_voice_text(const char *kind, const char *text);
bool debug_voice_reply(const int16_t *pcm, size_t count);
void debug_voice_real_turn(void);
void debug_voice_wake_start(void);
bool debug_voice_heard(void);
bool debug_voice_listening(void);
void debug_voice_link_lost(void);
