#include "wake_word.h"
#include <math.h>
#include "wake_session.h"
#include "wake_gate.h"
#include "wake_gain.h"
#include "wake_follow.h"
#include "esp_wn_iface.h"
#include "esp_wn_models.h"
#include "esp_vad.h"
#include "model_path.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_pm.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include <stdatomic.h>
#include <string.h>
#include <stdlib.h>

/* 4 s of audio (128 KB of PSRAM). 512 ms overflowed: a game's frame stalled the model 200 ms, and a UI
   install or an app saved by Jarvis (4-5 s of flash writes) up to 1.8 s; then "Jarvis" was lost. */
#define RING 65536
#define DROP_GUARD_US 300000          /* after lost samples: was 1.5 s deaf, a missed "Jarvis" each time */
static const char *TAG = "wake_word";
extern const uint8_t wake_model_start[] asm("_binary_wake_model_bin_start");
static int16_t *ring;
static atomic_uint wr, rd, dropped, frames, detections, elapsed_us, worst_us, mic_peak, chunks, skipped;
static atomic_uint vad_chunks, loud_chunks, room_floor;      /* (the gate's two halves, for the log) */
static atomic_bool ready, cancel_requested, follow_requested, follow_ended;
static bool listening_test(void);
/* gate_on: 1 the VAD and the room's floor (wake_gate_loud), 0 no gate. */
static atomic_int gain_q8 = 0, threshold_milli = 0, gate_on = 1, threshold_set = -1;   /* gain 0: automatic */
static atomic_int above_x10 = 0;      /* the gate's margin over the room, in tenths (0: WAKE_GATE_ABOVE) */
static TaskHandle_t task;
static wake_allowed_fn allowed, go_on_ok;
#define GO_ON_MS 8000                 /* after the pause: how long a turn may still go on (then not) */
static wake_trigger_fn trigger;

bool wake_word_ready(void) { return ready; }
static void (*follow_told)(bool open);
void wake_word_on_follow(void (*told)(bool open)) { follow_told = told; }
void wake_word_follow_up(void) { follow_requested = true; }
void wake_word_follow_end(void) { follow_requested = false; follow_ended = true; }
void wake_word_cancel(void) { cancel_requested = true; }
void wake_word_on_go_on(wake_allowed_fn can) { go_on_ok = can; }

void wake_word_feed(const int16_t *pcm, size_t count)
{
    if (!ready || !count) return;
    unsigned w = atomic_load_explicit(&wr, memory_order_relaxed);
    unsigned r = atomic_load_explicit(&rd, memory_order_acquire);
    if (count > RING - (w-r)) { dropped += count; return; }
    unsigned peak=0;
    for (size_t i=0; i<count; i++) {
        ring[(w+i)%RING]=pcm[i];
        unsigned amplitude=abs((int)pcm[i]);
        if (amplitude>peak) peak=amplitude;
    }
    unsigned old=mic_peak;
    while (peak>old && !atomic_compare_exchange_weak(&mic_peak,&old,peak)) {}
    atomic_store_explicit(&wr, w+count, memory_order_release);
    xTaskNotifyGive(task);
}

static void worker(void *arg)
{
    srmodel_list_t *models = srmodel_load(wake_model_start);
    char *name = models ? esp_srmodel_filter(models, "wn", "jarvis") : NULL;
    const esp_wn_iface_t *wn = name ? esp_wn_handle_from_name(name) : NULL;
    /* The aggressive mode (DET_MODE_95): the normal one often needed "Jarvis" twice. */
    model_iface_data_t *model = wn ? wn->create(name, DET_MODE_95) : NULL;
    int n = model ? wn->get_samp_chunksize(model) : 0;
    vad_handle_t vad = vad_create(VAD_MODE_2);
    vad_handle_t gate_vad = vad_create(VAD_MODE_0);       /* (the most permissive: it only gates the model) */
    int16_t *pcm = n>0 && n<=2048 ? heap_caps_malloc(n*2, MALLOC_CAP_SPIRAM) : NULL;
    int16_t *kept = pcm ? heap_caps_malloc((size_t)WAKE_GATE_KEEP*n*2, MALLOC_CAP_SPIRAM) : NULL;
    if (!model || !pcm || !kept || !vad || !gate_vad || wn->get_samp_rate(model)!=16000 || wn->get_channel_num(model)!=1) {
        ESP_LOGE(TAG,"initialization failed; physical button remains available");
        free(pcm); free(kept);
        if (vad) vad_destroy(vad);
        if (gate_vad) vad_destroy(gate_vad);
        if (model) wn->destroy(model);
        vTaskDelete(NULL);
        return;
    }
    esp_pm_lock_handle_t cpu;
    ESP_ERROR_CHECK(esp_pm_lock_create(ESP_PM_CPU_FREQ_MAX,0,"wake_model",&cpu));
    ready = true;
    ESP_LOGI(TAG,"ready: Jarvis, %d samples, local detection, threshold %.3f",n,
             (double)wn->get_det_threshold(model,1));
    int16_t vad_pcm[480], gate_pcm[480];
    int vad_n=0, gate_n=0, kept_at=0, kept_n=0;
    wake_gate_t gate={0};
    wake_gain_t loudness={0};
    wake_follow_t follow={0}, go_on={0};
    int16_t go_pcm[480];
    int go_n=0;
    int64_t go_on_since=0;
    bool going_on=false;          /* this recording goes on from a turn Jarvis is still deciding */
    bool follow_shown=false;
    const int16_t *feed[WAKE_GATE_KEEP+1];
    bool recording=false;
    unsigned last_dropped=0;
    int64_t cooldown=esp_timer_get_time()+1500000, recording_since=0;
    wake_session_t session={0};
    for (;;) {
        /* A turn may record while one is allowed, or while it goes on from a turn Jarvis still decides
           (until Jarvis answers its start with "listening", the phase stays thinking). */
        bool may=allowed() || (going_on && go_on_ok && go_on_ok());
        if (recording && (atomic_load(&cancel_requested) || !may ||
                          esp_timer_get_time()-recording_since >= 15000000)) {
            trigger(false); recording=false; vad_n=0; going_on=false;
            cooldown=esp_timer_get_time()+1500000;
            ESP_LOGI(TAG,"turn stopped: interrupted or time limit");
        }
        unsigned r=atomic_load_explicit(&rd,memory_order_relaxed);
        unsigned w=atomic_load_explicit(&wr,memory_order_acquire);
        if (w-r<(unsigned)n) { ulTaskNotifyTake(pdTRUE,pdMS_TO_TICKS(100)); continue; }
        unsigned chunk_peak=0;
        for (int i=0;i<n;i++) {
            int v=ring[(r+i)%RING];
            unsigned a=(unsigned)abs(v);
            if (a>chunk_peak) chunk_peak=a;
        }
        int gain=gain_q8 ? gain_q8 : wake_gain_step(&loudness,chunk_peak);     /* (wake_gain.h) */
        for (int i=0;i<n;i++) {
            int v=ring[(r+i)%RING];
            if (gain!=256) { v=v*gain/256; v=v>32767 ? 32767 : v<-32768 ? -32768 : v; }
            pcm[i]=(int16_t)v;
        }
        int want=threshold_milli;
        if (want!=threshold_set) {
            if (want) wn->set_det_threshold(model,want/1000.0f,1); else wn->reset_det_threshold(model);
            threshold_set=want;
            ESP_LOGI(TAG,"threshold %.3f, gain %s%.2f, gate %s",(double)wn->get_det_threshold(model,1),
                     gain_q8 ? "" : "auto, now ",gain/256.0,
                     gate_on ? "on" : "off");
        }
        atomic_store_explicit(&rd,r+n,memory_order_release);
        bool can=allowed() || (recording && going_on && go_on_ok && go_on_ok());
        bool cancelled=atomic_exchange(&cancel_requested,false);
        unsigned lost=dropped;
        if (cancelled || !can || lost!=last_dropped) {
            if (recording) { trigger(false); recording=false; going_on=false; cooldown=esp_timer_get_time()+1500000; }
            vad_n=0;
        }
        if (!can || cancelled) cooldown=esp_timer_get_time()+1500000;
        if (lost!=last_dropped) {          /* a gap in the stream: what was kept is not its lead-in */
            int64_t guard=esp_timer_get_time()+DROP_GUARD_US;
            if (guard>cooldown) cooldown=guard;
            kept_n=0;
        }
        last_dropped=lost;
        if (atomic_exchange(&follow_ended,false)) follow=(wake_follow_t){0};
        if (atomic_exchange(&follow_requested,false)) { wake_follow_arm(&follow); go_on=(wake_follow_t){0}; }
        if (go_on.armed && (recording || esp_timer_get_time()-go_on_since>(int64_t)GO_ON_MS*1000)) go_on=(wake_follow_t){0};
        if (!recording && go_on.armed && go_on_ok) {   /* Jarvis still deciding: the wearer may go on */
            for (int i=0;i<n && go_on.armed;i++) {
                go_pcm[go_n++]=ring[(r+i)%RING];
                if (go_n<480) continue;
                go_n=0;
                bool ok=go_on_ok() && !cancelled;
                bool speech=ok && vad_process(vad,go_pcm,16000,30)==VAD_SPEECH;
                if (wake_follow_step(&go_on,ok,speech,30)) {
                    ESP_LOGI(TAG,"going on: speech while Jarvis decides");
                    recording=trigger(true);
                    going_on=recording;
                    recording_since=esp_timer_get_time();
                    session=(wake_session_t){0}; vad_n=0;
                    cooldown=esp_timer_get_time()+1500000;
                }
            }
        }
        if (!recording && follow.armed) {          /* after an answer: the next words need no name */
            for (int i=0;i<n && follow.armed;i++) {
                vad_pcm[vad_n++]=ring[(r+i)%RING];      /* (the microphone as it is: the gain lifts noise too) */
                if (vad_n<480) continue;
                vad_n=0;
                bool speech=can && !cancelled && vad_process(vad,vad_pcm,16000,30)==VAD_SPEECH;
                if (wake_follow_step(&follow,can && !cancelled,speech,30)) {
                    ESP_LOGI(TAG,"follow-up: speech after the answer");
                    recording=trigger(true);
                    going_on=false;
                    recording_since=esp_timer_get_time();
                    session=(wake_session_t){0}; vad_n=0;
                    cooldown=esp_timer_get_time()+1500000;
                }
            }
        }
        bool follow_open=follow.armed && follow.left_ms>0;
        if (follow_open!=follow_shown) {
            follow_shown=follow_open;
            if (follow_told && !listening_test()) follow_told(follow_open);
        }
        if (recording) {
            for (int i=0;i<n && recording;i++) {
                vad_pcm[vad_n++]=pcm[i];
                if (vad_n==480) {
                    vad_n=0;
                    bool speech=vad_process(vad,vad_pcm,16000,30)==VAD_SPEECH;
                    if (wake_session_step(&session,speech,30)) {
                        trigger(false); recording=false; going_on=false;
                        cooldown=esp_timer_get_time()+1500000;
                        ESP_LOGI(TAG,"turn ended: %u ms, speech %u ms",session.elapsed,session.speech);
                        if (session.speech >= 180 && session.elapsed < 15000) {   /* ended on a pause */
                            wake_follow_arm(&go_on);
                            go_on_since=esp_timer_get_time(); go_n=0;
                        }
                    }
                }
            }
        }
        /* WakeNet hears the stream around sound (wake_gate.h); through quiet it rests, keeping the
           last chunks as the lead-in it hears first when sound starts. While its own answer plays
           (or no turn is allowed) it hears nothing, and nothing kept from then. */
        int runs=0;
        chunks++;
        if (!can || cancelled) {
            kept_n=0;
            gate=(wake_gate_t){.shut=true,.floor=gate.floor};       /* (the room stays learnt) */
        } else {
            bool heard=false;
            int64_t sum=0;
            for (int i=0;i<n;i++) {
                sum+=(int32_t)pcm[i]*pcm[i];
                gate_pcm[gate_n++]=pcm[i];
                if (gate_n==480) { gate_n=0; heard|=vad_process(gate_vad,gate_pcm,16000,30)==VAD_SPEECH; }
            }
            gate.above=(float)above_x10/10.0f;
            bool loud=wake_gate_loud(&gate,(float)sum/(float)n,(unsigned)(n/16));
            room_floor=(unsigned)gate.floor;
            if (heard) vad_chunks++;
            if (loud) loud_chunks++;
            heard=heard && loud;
            int step=gate_on ? wake_gate_step(&gate,heard,(unsigned)(n/16)) : WAKE_GATE_RUN;
            if (step==WAKE_GATE_OPENED)
                for (int k=0;k<kept_n;k++) feed[runs++]=kept+(size_t)((kept_at-kept_n+k+WAKE_GATE_KEEP)%WAKE_GATE_KEEP)*n;
            if (step!=WAKE_GATE_SKIP) { feed[runs++]=pcm; kept_n=0; }
            else {
                memcpy(kept+(size_t)kept_at*n,pcm,n*sizeof(*pcm));
                kept_at=(kept_at+1)%WAKE_GATE_KEEP;
                if (kept_n<WAKE_GATE_KEEP) kept_n++;
            }
        }
        if (!runs) skipped++;
        for (int k=0;k<runs;k++) {
            esp_pm_lock_acquire(cpu);
            int64_t begin=esp_timer_get_time();
            int detected=wn->detect(model,(int16_t *)feed[k]);
            unsigned cost=esp_timer_get_time()-begin;
            esp_pm_lock_release(cpu);
            frames++; elapsed_us+=cost;
            if (cost>worst_us) worst_us=cost;
            if (!recording && esp_timer_get_time()>=cooldown && detected==WAKENET_DETECTED) {
                detections++;
                ESP_LOGI(TAG,"detected Jarvis%s",k+1<runs ? " (in the lead-in)" : "");
                recording=trigger(true);
                going_on=false;
                recording_since=esp_timer_get_time();
                session=(wake_session_t){0}; vad_n=0;
                cooldown=esp_timer_get_time()+1500000;
            }
        }
        taskYIELD();
    }
}

bool wake_word_start(wake_allowed_fn a, wake_trigger_fn t)
{
    allowed=a; trigger=t;
    ring=heap_caps_malloc(RING*sizeof(*ring),MALLOC_CAP_SPIRAM);
    if (!ring) return false;
    if (xTaskCreatePinnedToCoreWithCaps(worker,"wake_word",12288,NULL,2,&task,0,
                                      MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT)!=pdPASS) {
        free(ring); ring=NULL; return false;
    }
    return true;
}

void wake_word_tune(int g, int t, int on, int above, int out[4])
{
    if (g == 0 || (g >= 64 && g <= 64 * 256)) gain_q8 = g;
    if (t >= 0 && t <= 999) threshold_milli = t;
    if (on == 0 || on == 1) gate_on = on;
    if (above >= 0 && above <= 100) above_x10 = above;
    out[0] = gain_q8, out[1] = threshold_milli, out[2] = gate_on, out[3] = above_x10;
}

#include "debug_voice.h"
static bool listening_test(void) { return debug_voice_listening(); }

void wake_word_report(void)
{
    unsigned f=atomic_exchange(&frames,0), us=atomic_exchange(&elapsed_us,0);
    unsigned c=atomic_exchange(&chunks,0), quiet=atomic_exchange(&skipped,0);
    unsigned v=atomic_exchange(&vad_chunks,0), l=atomic_exchange(&loud_chunks,0), fl=room_floor;
    /* resting: chunks WakeNet skipped; vad, loud: chunks each half of the gate heard sound in; floor: the
       room's level, its RMS in dBFS */
    ESP_LOGI(TAG,"ready=%d detections=%u dropped_samples=%u mean_us=%u max_us=%u mic_peak=%u resting=%u%% "
             "vad=%u%% loud=%u%% floor=%ddBFS gate=%d",
             (int)ready,(unsigned)detections,(unsigned)dropped,f?us/f:0,
             atomic_exchange(&worst_us,0),atomic_exchange(&mic_peak,0),c?quiet*100/c:0,
             c?v*100/c:0,c?l*100/c:0,fl?(int)(10.0f*log10f((float)fl/(32768.0f*32768.0f))):-99,(int)gate_on);
}
