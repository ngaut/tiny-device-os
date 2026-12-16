/* See voice.h. SPDX-License-Identifier: Apache-2.0 */
#include "voice.h"
#include "debug_voice.h"

#include <math.h>
#include <stdatomic.h>
#include "wake_word.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_log.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "badge_hal.h"
#include "wifi.h"
#include "sugarat_audio.h"

#include "imu.h"
#include "pose.h"
#include "jv_port.h"
#include "jv_ws.h"
#include "kernel_abi.h"
#include "lua_runtime.h"
#include "cJSON.h"

static const char *TAG = "voice";

#define BASE_CAPS "\"battery\""

#define PEAK 9000                     /* the badge's amplifier clips above about a quarter of full scale */
#define GAIN_RECOVER (1.0f / 6400)    /* about 0.4 s to recover after a loud peak */

static jv_client_t *s_client;
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static voice_snapshot_t s_snap;
static float s_gain = 1.0f;
static int16_t s_prev[2];
static jv_mutex_t *s_audio_mu;          /* sugarat_audio_stream_write: one writer at a time */
static jv_mutex_t *s_talk_mu;
static jv_mutex_t *s_radio_mu;          /* network and local wake/button tasks */
static bool s_auto_talk;
static unsigned s_reply_queued, s_reply_silent;
static volatile int s_battery = -1;

/* A script's melody (voice_play_notes), fed to the speaker by voice_audio_pump(). */
static struct {
    struct { uint16_t freq, ms; uint8_t vol; } notes[64];
    int n, i;                           /* notes, the one playing (i == n: done) */
    uint32_t at;                        /* samples into it */
    float phase;
    int16_t chunk[320];
    size_t chunk_len, chunk_at;         /* generated, not yet accepted by the stream */
} s_tune;

/* An event for the script with string arguments (JSON-escaped by cJSON). */
static void script_strings(const char *event, const char *a, const char *b)
{
    cJSON *arr = cJSON_CreateArray();
    cJSON_AddItemToArray(arr, cJSON_CreateString(a));
    if (b) cJSON_AddItemToArray(arr, cJSON_CreateString(b));
    char *s = cJSON_PrintUnformatted(arr);
    cJSON_Delete(arr);
    if (s) script_event(event, s);
    free(s);
}

/* The Wi-Fi radio sleeps between the access point's beacons (modem sleep), except during a turn: then it
   stays awake, for no modem-sleep delays in the audio and no hum in the amplifier. Awake all the time it
   drew far more power and kept the badge warm. */
static void radio_awake(bool on)
{
    static int now = -1;
    if (on) {
        taskENTER_CRITICAL(&s_lock);
        bool usb = !strncmp(s_snap.detail, "usb:", 4) || !strcmp(s_snap.detail, JV_WS_USB);
        taskEXIT_CRITICAL(&s_lock);
        if (usb) on = false;
    }
    jv_lock(s_radio_mu);
    if (now != (int)on && esp_wifi_set_ps(on ? WIFI_PS_NONE : WIFI_PS_MIN_MODEM)==ESP_OK)
        now = on;
    jv_unlock(s_radio_mu);
}

static void on_link(jv_link_t link, const char *detail, void *user)
{
    static const char *const LINKS[] = KABI_LINKS;
    /* No registration codes in USB logs, app events or diagnostics. */
    if (link == JV_PAIRING && strcmp(detail, "approval")) detail = "requested";
    script_strings(KABI_EVENT_LINK, LINKS[link], detail);
    taskENTER_CRITICAL(&s_lock);
    s_snap.link = link;
    snprintf(s_snap.detail, sizeof s_snap.detail, "%s", detail);
    if (link != JV_ONLINE) {
        s_snap.phase = VOICE_IDLE;
    }
    taskEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG, "link %d %s", link, detail);
    if (link != JV_ONLINE) {
        wake_word_cancel();
        debug_voice_link_lost();
        radio_awake(false);
        script_strings(KABI_EVENT_PHASE,"idle",NULL);
    }
}

static atomic_int requested_replies;             /* (below: spoken replies on or off) */

static void on_phase(const char *phase, bool listen, void *user)
{
    static const char *const PHASES[] = KABI_PHASES;      /* in voice_phase_t's order */
    _Static_assert(KABI_PHASES_COUNT == 4, "idle, listening, thinking, speaking");
    voice_phase_t p = VOICE_IDLE;
    for (int i = 0; i < KABI_PHASES_COUNT; i++)
        if (strcmp(phase, PHASES[i]) == 0) p = (voice_phase_t)i;
    taskENTER_CRITICAL(&s_lock);
    s_snap.phase = p;
    taskEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG,"phase %s",phase);
    debug_voice_phase(p);
    /* A reply that waits for an answer (Jarvis's model says so: listen): the next words need no
       "Jarvis" (wake_follow.h). A spoken one only while replies are spoken (else the wearer never heard
       it); one with no words (the wearer had not finished: [wait]) at once. Any other opens no window. */
    static bool spoke;
    if (p == VOICE_SPEAKING) spoke = true;
    if (p == VOICE_IDLE) {
        if (listen && (!spoke || requested_replies)) wake_word_follow_up();
        spoke = false;
    }
    if (p==VOICE_IDLE && (s_reply_queued || s_reply_silent)) {
        ESP_LOGI(TAG,"reply PCM: queued=%u silent=%u",s_reply_queued,s_reply_silent);
        s_reply_queued=s_reply_silent=0;
    }
    radio_awake(p != VOICE_IDLE);
    script_strings(KABI_EVENT_PHASE, phase, NULL);
}

/* Spoken replies: on until the shell says otherwise (it keeps the wearer's choice, settings.lua). */
static atomic_int requested_replies = 1;
static int voice_replies(int enabled)
{
    if (enabled>=0) {
        requested_replies=!!enabled;
        if (!enabled) {
            voice_snapshot_t state;
            voice_snapshot(&state);
            if (state.phase==VOICE_SPEAKING) sugarat_audio_stream_flush();
        }
    }
    return requested_replies;
}

/* Jarvis's voice: limit peaks for this amplifier, soften hiss with a [1 2 1] low-pass, queue it. */
static void on_audio(const int16_t *pcm, size_t n, void *user)
{
    if (!requested_replies) { s_reply_silent+=n; return; }
    if (!debug_voice_reply(pcm,n)) return;
    int16_t out[640];
    while (n && requested_replies) {
        size_t k = n < 640 ? n : 640;
        for (size_t i = 0; i < k; i++) {
            int32_t x = ((int32_t)s_prev[0] + 2 * s_prev[1] + pcm[i]) / 4;
            s_prev[0] = s_prev[1];
            s_prev[1] = pcm[i];
            float a = (float)abs(x);
            if (a * s_gain > PEAK) {
                s_gain = PEAK / a;
            } else {
                s_gain += (1.0f - s_gain) * GAIN_RECOVER;
            }
            out[i] = (int16_t)(x * s_gain);
        }
        size_t done = 0;
        for (int tries = 0; done < k && tries < 400 && requested_replies; tries++) {      /* at most ~2 s waiting for room */
            jv_lock(s_audio_mu);
            done += sugarat_audio_stream_write(out + done, k - done);
            jv_unlock(s_audio_mu);
            if (done < k) jv_sleep_ms(5);
        }
        s_reply_queued+=done;
        pcm += k;
        n -= k;
    }
}

static void on_flush(void *user)
{
    sugarat_audio_stream_flush();
}

static void on_text(const char *kind, const char *text, void *user)
{
    debug_voice_text(kind,text);
    script_strings(KABI_EVENT_TEXT, kind, text);
    if (strcmp(kind, "transcript") == 0) {
        taskENTER_CRITICAL(&s_lock);
        snprintf(s_snap.heard, sizeof s_snap.heard, "%s", text);
        taskEXIT_CRITICAL(&s_lock);
    }
}

static volatile int s_mic_level = -1;

/* How loud it is: 0 (below -60 dBFS) .. 100 (full scale), quick up and slow down, for scripts. */
static void on_mic(const int16_t *samples, size_t count, void *user)
{
    jv_client_mic(s_client, samples, count);
    wake_word_feed(samples, count);
    if (!count) return;
    /* (integers and a float: the S3 has no double-precision unit, and a double sum here, two software
       operations a sample 16 000 times a second, was most of the microphone task's 3% of a core) */
    int64_t sum = 0;
    for (size_t i = 0; i < count; i++) sum += (int32_t)samples[i] * samples[i];
    float db = 10.0f * log10f((float)sum / (float)count / (32768.0f * 32768.0f) + 1e-12f);
    int level = db <= -60 ? 0 : db >= 0 ? 100 : (int)((db + 60) * 100 / 60);
    int was = s_mic_level < 0 ? 0 : s_mic_level;
    s_mic_level = level > was ? level : was - (was - level + 7) / 8;
}

static int mic_level(void) { return s_mic_level; }

/* A gesture the shell saw (shake, tilt_left, face_down ...; home): for Jarvis (lua_runtime.c tells the app). */
static void on_gesture(const char *name)
{
    if (s_client) jv_client_gesture(s_client, name);
}

static size_t wifi_for_shell(char *out, size_t n) { return wifi_state_json(out, n, true); }

/* Wake recognition owns an ongoing microphone stream, including screen-off standby.
   Without it, only the shell or a physical press keeps capture alive. */
static atomic_bool s_mic_want = true, s_talk_down;
static void mic_apply(void) { sugarat_audio_stream_rest(!(s_mic_want || s_talk_down || wake_word_ready())); }
static void sensors(int who, bool imu, bool mic)
{
    imu_want(who ? IMU_APP : IMU_SHELL, imu);
    if (!who) {
        s_mic_want = mic;
        mic_apply();
    }
}
static void jarvis_host(char *host, size_t n, void *user) { wifi_jarvis(host, n); }

static bool on_wifi(const char *ssid, const char *password, const char *forget, void *user)
{
    if (forget && forget[0]) return wifi_forget(forget);
    return wifi_set(ssid, password);
}

static void set_brightness(int percent)
{
    hal_lcd_set_backlight((uint8_t)(percent < 0 ? 60 : percent));     /* 60: the badge's default */
}

/* The speaker's volume, now. The shell keeps the wearer's (settings.lua). */
static int speaker_volume(int percent)
{
    if (percent >= 0) hal_set_volume(percent);
    return hal_volume();
}

static bool wake_allowed(void)
{
    voice_snapshot_t state;
    voice_snapshot(&state);
    sugarat_audio_status_t audio;
    bool playing=sugarat_audio_get_status(&audio) && audio.out_active;
    return !s_talk_down && !playing &&
           (state.phase==VOICE_IDLE || state.phase==VOICE_LISTENING);
}

/* A follow-up window opened or closed (wake_follow.h): the shell shows it. */
static void follow_told(bool open) { script_shell_event(KABI_EVENT_VOICE_FOLLOW, open ? "[true]" : "[false]"); }

static bool playback_busy(void)
{
    sugarat_audio_status_t audio;
    return sugarat_audio_get_status(&audio) && audio.out_active;
}

/* Going on after a pause (wake_word.h): Jarvis is still deciding on a hands-free turn, nothing plays and
   no key is held, so speech now joins the words before it (Jarvis cancels its decision and joins them). */
static bool go_on_allowed(void)
{
    voice_snapshot_t state;
    voice_snapshot(&state);
    return !s_talk_down && state.link==JV_ONLINE && state.phase==VOICE_THINKING && !playback_busy();
}

static bool wake_trigger(bool start)
{
    jv_lock(s_talk_mu);
    bool accepted=false;
    if (start && debug_voice_heard()) {      /* a silent wake test over USB: counted, no turn */
        jv_unlock(s_talk_mu);
        ESP_LOGI(TAG,"wake phrase: heard in a silent test (no turn)");
        return false;
    }
    if (start) {
        voice_snapshot_t state;
        voice_snapshot(&state);
        if (!s_talk_down && state.link==JV_ONLINE && (state.phase==VOICE_IDLE || go_on_allowed())) {
            s_auto_talk=true;
            debug_voice_wake_start();
            /* Local feedback and radio wake must not wait for a Cloud round trip. */
            script_shell_event(KABI_EVENT_VOICE_WAKE,"[true]");
            radio_awake(true);
            jv_client_talk(s_client,true);
            accepted=true;
        }
        if (!accepted) script_shell_event(KABI_EVENT_VOICE_WAKE,"[false]");
        ESP_LOGI(TAG,"wake phrase: %s",accepted ? "starting cloud turn" : "cloud unavailable");
    } else if (s_auto_talk) {
        s_auto_talk=false;
        jv_client_talk(s_client,s_talk_down);
    }
    jv_unlock(s_talk_mu);
    return accepted;
}

static void network_task(void *arg)
{
    /* Streaming must be started from a worker task, not the audio task or LVGL. */
    sugarat_audio_stream_config_t sc = {.on_mic = on_mic, .prepare_mic=debug_voice_mic, .playback_buffer_ms = 3000};
    esp_err_t err = sugarat_audio_stream_start(&sc);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "audio stream: %s", esp_err_to_name(err));
    }
    jv_client_run(s_client);              /* never returns */
}

esp_err_t voice_start(void)
{
    if (s_client) {
        return ESP_OK;
    }
    s_audio_mu = jv_mutex_new();
    s_talk_mu = jv_mutex_new();
    s_radio_mu = jv_mutex_new();
    if (!s_audio_mu || !s_talk_mu || !s_radio_mu) return ESP_ERR_NO_MEM;
    jv_config_t cfg = {
        .node = KABI_NODE,
        .fw = "ear-voice-0.1",
        .caps_json = "[" BASE_CAPS "]",
        .discovery_addr = "255.255.255.255",
        .discovery_port = 8766,
        .preroll_ms = 300,
        .server = jarvis_host,                /* the cloud Jarvis (wifi.c keeps its address) */
        .on_link = on_link, .on_phase = on_phase, .on_audio = on_audio, .on_flush = on_flush,
        .on_text = on_text, .on_wifi = on_wifi,
        .kept_read = script_kept_read, .on_script = script_on_script, .on_script_msg = script_on_message, .on_shell_msg = script_on_shell_message,
        .on_script_reply = script_on_reply,
        .on_script_invoke = script_on_invoke, .on_file = script_on_file,
        .managed_file = script_managed_file,
    };
    s_client = jv_client_new(&cfg);
    if (!s_client) {
        return ESP_ERR_NO_MEM;
    }
    script_hooks_t hooks2 = {.volume = speaker_volume, .wifi_retry = wifi_retry_now, .wifi_edit = wifi_edit,
                             .sound = voice_play_notes, .battery = voice_battery_percent, .brightness = set_brightness,
                             .mic_level = mic_level, .talk = voice_talk, .wake_ready = wake_word_ready, .voice_replies = voice_replies, .playback_busy = playback_busy, .gesture = on_gesture, .forget = voice_forget,
                             .wifi_state = wifi_for_shell, .wifi_setup = wifi_setup, .wifi_scan = wifi_scan,
                             .wifi_join = wifi_set, .wifi_forget = wifi_forget, .jarvis_host = wifi_set_jarvis,
                             .sensors = sensors};
    script_set_hooks(&hooks2);
    script_init(s_client);
    wake_word_on_follow(follow_told);
    if (!wake_word_start(wake_allowed,wake_trigger)) ESP_LOGE(TAG,"wake detector could not start");
    wake_word_on_go_on(go_on_allowed);
    /* Internal-RAM stack: this task writes the device key and the script to NVS (flash), which a
       PSRAM stack must not do. About 4 KB is used at most (two 640-sample buffers, JSON, a frame,
       a script's signature check), and mbedTLS's handshake (wss://, a cloud Jarvis) about 6 KB more;
       the script itself runs on its own task (lua_runtime.c). */
    if (xTaskCreatePinnedToCore(network_task, "jarvis", 12288, NULL, 5, NULL, 1) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}

void voice_talk(bool down)
{
    if (!s_client) return;
    if (down) {
        debug_voice_real_turn();
        sugarat_audio_stream_flush();      /* stop Jarvis talking at once; the server flushes too */
        radio_awake(true);
    }
    jv_lock(s_talk_mu);
    if (down) { wake_word_cancel(); s_auto_talk=false; }
    s_talk_down = down;
    mic_apply();                           /* (resting: the microphone back now, after its warm-up) */
    jv_client_talk(s_client, down || s_auto_talk);
    jv_unlock(s_talk_mu);
}

void voice_snapshot(voice_snapshot_t *out)
{
    taskENTER_CRITICAL(&s_lock);
    *out = s_snap;
    taskEXIT_CRITICAL(&s_lock);
    sugarat_audio_status_t st;
    out->speaker_level = sugarat_audio_get_status(&st) && st.out_active ? st.out_level_percent : 0;
}

bool voice_play_notes(const char *notes_json)
{
    if (!s_client || !s_audio_mu) return false;
    taskENTER_CRITICAL(&s_lock);
    bool speaking = s_snap.phase == VOICE_SPEAKING;
    taskEXIT_CRITICAL(&s_lock);
    if (speaking) return false;                        /* Jarvis's voice goes first */
    cJSON *a = cJSON_Parse(notes_json);
    if (!cJSON_IsArray(a)) {
        cJSON_Delete(a);
        return false;
    }
    jv_lock(s_audio_mu);
    int n = 0;
    for (const cJSON *x = a->child; x && n < 64; x = x->next, n++) {
        s_tune.notes[n].freq = (uint16_t)cJSON_GetArrayItem(x, 0)->valueint;
        s_tune.notes[n].ms = (uint16_t)cJSON_GetArrayItem(x, 1)->valueint;
        s_tune.notes[n].vol = (uint8_t)cJSON_GetArrayItem(x, 2)->valueint;
    }
    s_tune.n = n;                                      /* a new melody replaces one playing */
    s_tune.i = 0;
    s_tune.at = 0;
    s_tune.chunk_len = s_tune.chunk_at = 0;
    jv_unlock(s_audio_mu);
    cJSON_Delete(a);
    return true;
}

static bool tune_busy(void) { return s_tune.i < s_tune.n || s_tune.chunk_at < s_tune.chunk_len; }

/* The melody's next samples into out (at most max). */
static size_t tune_fill(int16_t *out, size_t max)
{
    size_t k = 0;
    while (k < max && s_tune.i < s_tune.n) {
        const uint16_t f = s_tune.notes[s_tune.i].freq;
        const uint32_t len = s_tune.notes[s_tune.i].ms * 16u, ramp = 80;      /* 5 ms fades */
        const float amp = PEAK * s_tune.notes[s_tune.i].vol / 100.0f;
        for (; k < max && s_tune.at < len; k++, s_tune.at++) {
            float env = 1.0f;
            if (s_tune.at < ramp) env = (float)s_tune.at / ramp;
            else if (len - s_tune.at < ramp) env = (float)(len - s_tune.at) / ramp;
            out[k] = f ? (int16_t)(amp * env * sinf(s_tune.phase)) : 0;
            s_tune.phase += 2.0f * 3.14159265f * f / 16000.0f;
            if (s_tune.phase > 6.2831853f) s_tune.phase -= 6.2831853f;
        }
        if (s_tune.at >= len) {
            s_tune.i++;
            s_tune.at = 0;
        }
    }
    return k;
}

bool voice_audio_busy(void) { return s_audio_mu && tune_busy(); }

void voice_audio_pump(void)
{
    debug_voice_tick();
    if (!s_audio_mu || !tune_busy()) return;           /* (a glance: idle most frames) */
    taskENTER_CRITICAL(&s_lock);
    voice_phase_t phase = s_snap.phase;
    taskEXIT_CRITICAL(&s_lock);
    jv_lock(s_audio_mu);
    if (phase == VOICE_SPEAKING) {                     /* Jarvis started talking: the melody stops */
        s_tune.i = s_tune.n;
        s_tune.chunk_at = s_tune.chunk_len;
    }
    for (int chunks = 0; chunks < 25 && tune_busy(); chunks++) {      /* up to 0.5 s a call */
        if (s_tune.chunk_at == s_tune.chunk_len) {      /* the next 20 ms */
            s_tune.chunk_len = tune_fill(s_tune.chunk, 320);
            s_tune.chunk_at = 0;
        }
        size_t w = sugarat_audio_stream_write(s_tune.chunk + s_tune.chunk_at, s_tune.chunk_len - s_tune.chunk_at);
        s_tune.chunk_at += w;
        if (s_tune.chunk_at < s_tune.chunk_len) break;  /* the queue is full: more next time */
    }
    jv_unlock(s_audio_mu);
}

int voice_battery_percent(void)
{
    return s_battery;
}

void voice_battery(int percent)
{
    s_battery = percent;
    if (!s_client) return;
    char v[8];
    snprintf(v, sizeof v, "%d", percent);
    jv_client_state(s_client, "battery", v);
}

void voice_wifi(const char *state_json)
{
    if (s_client) jv_client_state(s_client, "wifi", state_json);
}

void voice_forget(void)
{
    if (s_client) jv_client_forget(s_client);
}
