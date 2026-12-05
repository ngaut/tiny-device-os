/*
 * The badge as Jarvis's mouth and ears: streams the microphone to Jarvis while the wearer holds
 * to talk, plays Jarvis's voice, and keeps the state safe mode shows. Glue between sugarat_audio,
 * the links and the portable jv_client.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "jv_client.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum { VOICE_IDLE = 0, VOICE_LISTENING, VOICE_THINKING, VOICE_SPEAKING } voice_phase_t;

typedef struct {
    jv_link_t link;
    char detail[64];         /* pairing code, error text or Jarvis's address */
    voice_phase_t phase;
    char heard[96];          /* last transcript */
    uint8_t speaker_level;   /* 0..100 while Jarvis speaks */
} voice_snapshot_t;

/* Start audio streaming and the Jarvis connection (USB, or Wi-Fi when it joins a network). Once. */
esp_err_t voice_start(void);

bool voice_started(void);

/* Hold-to-talk (the shell's sys("talk"), or safe mode). Any task. */
void voice_talk(bool down);

void voice_snapshot(voice_snapshot_t *out);

/* Battery percentage for Jarvis's status note (and voice_battery_percent, -1 until known). */
void voice_battery(int percent);
int voice_battery_percent(void);

/* A Lua script's notes (badge_script "sound": JSON [[freq, ms, volume], ...]), played through the
   speaker; false while Jarvis speaks. A new melody replaces one that plays. voice_audio_pump()
   feeds them to the speaker: call it every frame from the screen's task. */
bool voice_play_notes(const char *notes_json);
void voice_audio_pump(void);
bool voice_audio_busy(void);                    /* a script's melody is playing (the kernel feeds it) */

/* Wi-Fi's state for Jarvis's admin page (wifi_state_json, without the setup password). */
void voice_wifi(const char *state_json);
/* Text for Jarvis as if the wearer had said it (a debug console). */
void voice_text(const char *text);

/* Forget the pairing and pair again (the wearer held the link dot). */
void voice_forget(void);

#ifdef __cplusplus
}
#endif
