/*
 * Sugarat audio component for the SDGOODS ESP32-S3 round badge.
 * SPDX-License-Identifier: Apache-2.0
 *
 * Ownership: this component owns the speaker (I2S0 TX + PA enable GPIO) and the
 * microphone (I2S1 RX). It replaces sdgoods_audio_init(): an application calls
 * one of them, never both, because the ESP32-S3 has only these two I2S ports.
 * BSP calls that remain safe: sdgoods_audio_get_volume/set_volume (the control
 * center volume; playback follows it by default) and sdgoods_audio_bgm_stop
 * (a no-op without sdgoods_audio_init). sdgoods_audio_bgm_start, record and play
 * fail while this component owns the ports. The foundation BSP's set_volume switches
 * the PA off while BSP music is idle; playback switches it back on at the next block,
 * so a volume change during playback pops unless the BSP limits that call to its own
 * music (see README.md).
 *
 * All operations run on one audio task. A new request stops the current one.
 * Callbacks run on that task: never call LVGL from them.
 *
 * Format: 16 kHz, 16-bit PCM. Playback accepts mono or stereo (mixed to mono);
 * recordings are mono.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

/** Fixed I2S sample rate matching the board's speaker and microphone setup. */
#define SUGARAT_AUDIO_SAMPLE_RATE 16000u

/** What the audio task is doing. */
typedef enum {
    SUGARAT_AUDIO_STATE_IDLE = 0,
    SUGARAT_AUDIO_STATE_PLAYING,
    SUGARAT_AUDIO_STATE_RECORDING,
    SUGARAT_AUDIO_STATE_MONITORING, /* microphone level meter, no storage */
    SUGARAT_AUDIO_STATE_STREAMING,  /* continuous microphone capture plus queued playback */
} sugarat_audio_state_t;

/** Completion events. */
typedef enum {
    SUGARAT_AUDIO_EVENT_PLAYBACK_DONE = 0,
    SUGARAT_AUDIO_EVENT_RECORD_DONE,
    SUGARAT_AUDIO_EVENT_STOPPED, /* stopped by sugarat_audio_stop() or a newer request */
    SUGARAT_AUDIO_EVENT_ERROR,
} sugarat_audio_event_type_t;

/** Event payload. */
typedef struct {
    sugarat_audio_event_type_t type;
    sugarat_audio_state_t operation; /* the operation that finished */
    esp_err_t error;                 /* ESP_OK except for ERROR */
    uint32_t duration_ms;            /* audio played or recorded */
} sugarat_audio_event_t;

/** Event callback; runs on the audio task. */
typedef void (*sugarat_audio_event_cb_t)(const sugarat_audio_event_t *event, void *user_data);

/** Configuration; obtain defaults from sugarat_audio_default_config(). */
typedef struct {
    /** Right shift from 32-bit microphone slots to 16-bit PCM; 14 matches the BSP. */
    uint8_t mic_shift;
    /** Scale playback by sdgoods_audio_get_volume(); otherwise by volume_percent. */
    bool follow_system_volume;
    uint8_t volume_percent;
    sugarat_audio_event_cb_t on_event;
    void *user_data;
} sugarat_audio_config_t;

/** Snapshot of the audio task. */
typedef struct {
    bool ready;
    sugarat_audio_state_t state;
    uint8_t level_percent;   /* microphone RMS level mapped from -60..0 dBFS */
    uint8_t peak_percent;    /* decaying peak of level_percent */
    float level_dbfs;
    uint32_t recorded_ms;    /* length of the stored recording */
    uint32_t progress_ms;    /* position in the current operation */
    uint8_t volume_percent;  /* effective playback volume */
    esp_err_t last_error;
    uint8_t out_level_percent; /* streaming: RMS of the block last sent to the speaker, -50..0 dBFS */
    bool out_active;           /* streaming: queued audio reached the speaker within the last 120 ms */
    bool test_muted;
    uint32_t stream_mic_blocks, stream_restarts;
    uint32_t last_reply_ms, last_reply_underruns; /* streaming: the last reply that finished playing */
} sugarat_audio_status_t;

/** Streaming microphone callback: 16 kHz mono samples, called on the microphone task every 16 ms. */
typedef void (*sugarat_audio_mic_cb_t)(const int16_t *samples, size_t count, void *user_data);

/** Streaming configuration. */
typedef struct {
    sugarat_audio_mic_cb_t on_mic; /* may be NULL for playback only */
    void *user_data;
    uint32_t playback_buffer_ms;   /* PSRAM playback queue, 200..10000 ms */
    void (*prepare_mic)(int16_t *samples, size_t count); /* optional input fixture before metering */
} sugarat_audio_stream_config_t;

/* Volatile output isolation for a USB test. Keeps I2S and its timing active. */
void sugarat_audio_test_mute(bool mute);
uint32_t sugarat_audio_test_frames(void);

/**
 * Default configuration: 5 s recording buffer, BSP microphone scaling, system volume.
 * @returns Configuration with no callback.
 */
sugarat_audio_config_t sugarat_audio_default_config(void);

/**
 * Take ownership of I2S0/I2S1 and the PA pin and start the audio task.
 * Call after LVGL and touch initialization (internal RAM budget), instead of sdgoods_audio_init().
 * @param config Configuration copied by the component; NULL uses defaults.
 * @returns ESP_OK; ESP_ERR_INVALID_STATE if already initialized; ESP_ERR_INVALID_ARG;
 *          ESP_ERR_NO_MEM; or the I2S driver error when another owner holds a port.
 */
esp_err_t sugarat_audio_init(const sugarat_audio_config_t *config);

/** Stop the current operation; the speaker is muted and released before the task idles. */
void sugarat_audio_stop(void);

/**
 * Start streaming: the microphone runs continuously and calls config->on_mic, while the speaker
 * plays whatever sugarat_audio_stream_write() queues and sends silence otherwise. Playback starts
 * once 200 ms are queued (or after 250 ms for a shorter burst); a queue that runs dry fades out and
 * resumes after 120 ms are queued again. The amplifier switches on when queued audio arrives and
 * off after 800 ms without audio.
 * Runs until sugarat_audio_stop() or another request. The config is copied; the playback queue
 * is allocated once, on the first call, and its size cannot change afterwards.
 * @param config Callbacks and queue size.
 * @returns ESP_OK when queued; ESP_ERR_INVALID_STATE before init; ESP_ERR_INVALID_ARG;
 *          ESP_ERR_NO_MEM when the queue cannot be allocated.
 */
esp_err_t sugarat_audio_stream_start(const sugarat_audio_stream_config_t *config);

/**
 * Queue 16 kHz mono samples for playback without blocking. Call from one task only.
 * @param samples PCM samples.
 * @param count Number of samples.
 * @returns Number of samples accepted: whole samples only, fewer when the queue is full, 0 before
 *          the first start. Write the remainder later.
 */
size_t sugarat_audio_stream_write(const int16_t *samples, size_t count);

/** Samples waiting in the playback queue. */
size_t sugarat_audio_stream_queued(void);

/** Discard queued playback; the audio task clears the queue at its next 16 ms block. */
void sugarat_audio_stream_flush(void);

/**
 * Let the stream rest (or not): no microphone and nothing written to the speaker, so the I2S hardware
 * stops and the chip may sleep. Playback wakes the speaker by itself (sugarat_audio_stream_write);
 * the microphone comes back when rest is turned off (about 200 ms of warm-up first).
 */
void sugarat_audio_stream_rest(bool on);

/**
 * Copy the current status.
 * @param out Destination snapshot.
 * @returns false when out is NULL; otherwise true.
 */
bool sugarat_audio_get_status(sugarat_audio_status_t *out);

#ifdef __cplusplus
}
#endif
