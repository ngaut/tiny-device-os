#include "debug_voice.h"
#include "usb_owner.h"
#include "wake_word.h"
#include "sugarat_audio.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "mbedtls/base64.h"
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

/* HELD: a listened clip kept for the next listen (another threshold, another gain), freed on cancel or
   after LISTEN_KEEP_US unused. */
enum { IDLE, UPLOAD, PLAY, DRAIN, DONE, HELD };
#define LISTEN_KEEP_US 600000000LL
static SemaphoreHandle_t lock;
static atomic_bool allocated, replaying, drop_late_reply, listening;
static struct {
    int state, id, phases, detections;
    uint32_t owner, reply_samples;
    int peak;
    bool physical_input, started, listen;
    int16_t *pcm;
    size_t size, received, cursor;
    int64_t deadline, quiet_since, last_mic;
    const char *error;
    char transcript[160], answer[256];
} run;

void debug_voice_init(void) { lock=xSemaphoreCreateMutex(); }

static void enter(void) { xSemaphoreTake(lock,portMAX_DELAY); }
static void leave(void) { xSemaphoreGive(lock); }

static void finish(const char *why)
{
    free(run.pcm);
    run.pcm=NULL;
    run.error=why;
    if (run.state==PLAY) {
        if (why) {
            drop_late_reply=true;
            wake_word_cancel();
            sugarat_audio_stream_flush();
        }
        run.state=DRAIN;
        run.quiet_since=0;
        replaying=false;
    } else {
        run.state=DONE;
        allocated=false;
    }
}

void debug_voice_tick(void)
{
    if (!allocated) return;
    enter();
    int64_t now=esp_timer_get_time();
    if (run.state==DRAIN) {
        sugarat_audio_status_t audio={0};
        sugarat_audio_get_status(&audio);
        if (audio.out_active || sugarat_audio_stream_queued()) run.quiet_since=0;
        else if (!run.quiet_since) run.quiet_since=now;
        else if (now-run.quiet_since>900000) {
            sugarat_audio_test_mute(false);
            run.state=DONE;
            allocated=false;
        }
    } else if (run.state==HELD) {
        if (run.owner!=usb_owner_generation() || now>=run.deadline) {
            free(run.pcm); run.pcm=NULL; run.state=DONE; allocated=false;
        }
    } else if (run.state==PLAY && run.listen) {
        /* A silent listen: the clip went to the wake detector alone; keep it for the next. */
        if (run.owner!=usb_owner_generation()) { wake_word_follow_end(); listening=false; finish("USB disconnected"); }
        else if (now-run.last_mic>3000000) { wake_word_follow_end(); listening=false; finish("Microphone sample clock stalled"); }
        else if (run.cursor==run.size && now>=run.quiet_since+1500000) {
            wake_word_follow_end();        /* (else a window left open would start a real, billed turn) */
            listening=false;
            run.state=HELD; run.cursor=0; run.deadline=now+LISTEN_KEEP_US;
        }
    } else if (run.state==PLAY || run.state==UPLOAD) {
        if (run.owner!=usb_owner_generation()) finish("USB disconnected");
        else if (now>=run.deadline) finish("Voice test timed out");
        else if (run.state==PLAY && now-run.last_mic>3000000) finish("Microphone sample clock stalled");
        else if (run.state==PLAY && !run.phases && run.cursor==run.size &&
                 now>=run.quiet_since+2000000) finish("Wake word was not detected");
    }
    leave();
}

void debug_voice_mic(int16_t *pcm,size_t count)
{
    if (!allocated) return;
    enter();
    if (run.state==PLAY) {
        size_t n=run.size-run.cursor;
        if (n>count) n=count;
        if (n) memcpy(pcm,run.pcm+run.cursor,n*sizeof(*pcm));
        memset(pcm+n,0,(count-n)*sizeof(*pcm));
        run.cursor+=n;
        run.last_mic=esp_timer_get_time();
        if (n && run.cursor==run.size) run.quiet_since=run.last_mic;
    } else if (run.state==DRAIN && !run.physical_input) memset(pcm,0,count*sizeof(*pcm));
    leave();
}

void debug_voice_phase(voice_phase_t phase)
{
    if (phase==VOICE_IDLE) drop_late_reply=false;
    if (!replaying) return;
    enter();
    if (run.state==PLAY) {
        if (phase!=VOICE_IDLE) run.phases|=1<<phase;
        else if (run.phases) finish(NULL);
    }
    leave();
}

void debug_voice_link_lost(void)
{
    if (!replaying) return;
    enter();
    if (run.state==PLAY) finish("Cloud disconnected");
    leave();
}

void debug_voice_real_turn(void)
{
    if (allocated) {
        enter();
        run.physical_input=true;
        if (run.state==PLAY) finish("Interrupted by the physical button");
        leave();
    }
    drop_late_reply=false;
}

/* The wake detector heard the name during a silent listen: counted, and no turn starts (voice.c). */
bool debug_voice_listening(void) { return listening; }

bool debug_voice_heard(void)
{
    if (!listening) return false;
    enter();
    bool mine=run.state==PLAY && run.listen;
    if (mine) run.detections++;
    leave();
    return mine;
}

void debug_voice_wake_start(void)
{
    if (!replaying) drop_late_reply=false;
}

void debug_voice_text(const char *kind,const char *text)
{
    if (!replaying) return;
    enter();
    if (run.state==PLAY) {
        bool heard=!strcmp(kind,"transcript");
        char *dest=heard ? run.transcript : run.answer;
        size_t cap=heard ? sizeof run.transcript : sizeof run.answer;
        size_t n=strnlen(text,cap);
        if (n==cap) {
            n--;
            while (n && ((unsigned char)text[n]&0xc0)==0x80) n--;
        }
        memcpy(dest,text,n);
        dest[n]=0;
    }
    leave();
}

bool debug_voice_reply(const int16_t *pcm,size_t n)
{
    if (!replaying) return !drop_late_reply;
    enter();
    if (run.state==PLAY) {
        run.reply_samples+=n;
        for (size_t i=0;i<n;i++) {
            int v=abs((int)pcm[i]);
            if (v>run.peak) run.peak=v;
        }
    }
    leave();
    return !drop_late_reply;
}

static int number(cJSON *o,const char *name)
{
    cJSON *v=cJSON_GetObjectItemCaseSensitive(o,name);
    return cJSON_IsNumber(v) && v->valuedouble==v->valueint ? v->valueint : -1;
}

static const char *request_locked(uint32_t owner,cJSON *o,cJSON *out)
{
    const char *action=cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(o,"action"));
    int id=number(o,"id");
    if (!action || id<=0 || !owner || owner!=usb_owner_generation()) return "Invalid voice test";
    if (!strcmp(action,"begin")) {
        int size=number(o,"samples");
        if (allocated) return "Another voice test is active";
        if (size<=0 || size>16000*60) return "Expected up to 60 seconds of 16 kHz mono PCM";
        int16_t *pcm=heap_caps_malloc(size*sizeof(*pcm),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
        if (!pcm) return "Insufficient replay memory";
        memset(&run,0,sizeof run);
        run.state=UPLOAD; run.id=id; run.owner=owner; run.pcm=pcm; run.size=size;
        run.deadline=esp_timer_get_time()+15000000;
        allocated=true;
    } else if (run.owner!=owner || run.id!=id) return "Unknown voice test";
    else if (!strcmp(action,"chunk")) {
        const char *b64=cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(o,"pcm"));
        if (!b64 || run.state!=UPLOAD || number(o,"offset")!=(int)run.received) return "Unexpected audio chunk";
        size_t n=0;
        if (mbedtls_base64_decode((uint8_t *)(run.pcm+run.received),(run.size-run.received)*2,
                &n,(const unsigned char *)b64,strlen(b64)) || !n || n%2) return "Invalid PCM chunk";
        run.received+=n/2;
        run.deadline=esp_timer_get_time()+15000000;
        return NULL;
    } else if (!strcmp(action,"play")) {
        voice_snapshot_t v; voice_snapshot(&v);
        sugarat_audio_status_t audio={0}; sugarat_audio_get_status(&audio);
        if (run.state!=UPLOAD || run.received!=run.size) return "Incomplete voice fixture";
        if (v.phase!=VOICE_IDLE || v.link!=JV_ONLINE || !wake_word_ready() || audio.out_active ||
            sugarat_audio_stream_queued() || voice_audio_busy()) return "Voice or playback unavailable";
        sugarat_audio_test_mute(true);
        run.started=true; run.last_mic=esp_timer_get_time();
        run.state=PLAY; run.deadline=run.last_mic+180000000;
        drop_late_reply=false; replaying=true;
    } else if (!strcmp(action,"listen")) {
        /* The clip to the wake detector alone, as microphone input: nothing plays, no turn starts,
           no model is called (debug_voice_heard). Again with the same clip after a wake.tune. */
        voice_snapshot_t v; voice_snapshot(&v);
        sugarat_audio_status_t audio={0}; sugarat_audio_get_status(&audio);
        if (!(run.state==HELD || (run.state==UPLOAD && run.received==run.size))) return "Incomplete voice fixture";
        if (v.phase!=VOICE_IDLE || !wake_word_ready() || audio.out_active) return "Voice or playback unavailable";
        if (cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(o,"follow"))) wake_word_follow_up();   /* as after an answer */
        run.listen=true; run.detections=0; run.cursor=0;
        run.started=true; run.last_mic=esp_timer_get_time(); run.quiet_since=0;
        run.state=PLAY; listening=true;
    } else if (!strcmp(action,"cancel")) {
        if (run.state==HELD) { free(run.pcm); run.pcm=NULL; run.state=DONE; allocated=false; }
        else if (run.state==PLAY && run.listen) { wake_word_follow_end(); listening=false; finish("Cancelled"); }
        else if (run.state==UPLOAD || run.state==PLAY) finish("Cancelled");
    } else if (strcmp(action,"status")) return "Unknown voice test action";
    static const char *const states[]={"idle","upload","playing","draining","done","held"};
    cJSON_AddNumberToObject(out,"detections",run.detections);
    cJSON_AddStringToObject(out,"state",states[run.state]);
    if (run.error) cJSON_AddStringToObject(out,"error",run.error);
    cJSON_AddNumberToObject(out,"phases",run.phases);
    cJSON_AddNumberToObject(out,"reply_samples",run.reply_samples);
    cJSON_AddNumberToObject(out,"reply_peak",run.peak);
    cJSON_AddNumberToObject(out,"muted_frames",run.started ? sugarat_audio_test_frames() : 0);
    cJSON_AddStringToObject(out,"transcript",run.transcript);
    cJSON_AddStringToObject(out,"reply",run.answer);
    return NULL;
}

const char *debug_voice_request(uint32_t owner,cJSON *o,cJSON *out)
{
    if (!lock || !out) return "Voice debugger unavailable";
    enter();
    const char *error=request_locked(owner,o,out);
    leave();
    return error;
}
