/* Bounded diagnostic worker. No rendering, storage or USB writes on input/RX tasks. */
#include "usb_debug.h"
#include "app_data_store.h"
#include "debug_voice.h"
#include "usb_owner.h"
#include "debug_image.h"
#include "debug_trace_json.h"
#include "kernel.h"
#include "lua_runtime.h"
#include "wifi.h"
#include "voice.h"
#include "wake_word.h"
#include "sugarat_imu.h"
#include "sugarat_battery.h"
#include "sugarat_audio.h"
#include "badge_hal.h"
#include "jv_crypto.h"
#include "cJSON.h"
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_crt_bundle.h"
#include <strings.h>
#include "esp_mac.h"
#include "esp_timer.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>

#define SCREEN_BYTES (360u*360*2)
typedef struct { uint32_t generation; uint8_t cid; char json[1025]; } request_t;
static QueueHandle_t queue;
static usb_debug_send_fn transmit;
static _Thread_local uint32_t request_generation;

static bool send_frame(char kind,uint8_t cid,uint8_t seq,const uint8_t *data,size_t len)
{
    return transmit(request_generation,kind,cid,seq,data,len);
}
static atomic_bool busy;

static void error(uint8_t cid, const char *message)
{
    cJSON *o=cJSON_CreateObject();
    cJSON_AddBoolToObject(o,"ok",false);
    cJSON_AddStringToObject(o,"error",message);
    char *s=cJSON_PrintUnformatted(o);
    if (s) send_frame('q',cid,0,(const uint8_t *)s,strlen(s));
    free(s); cJSON_Delete(o);
}

static void reply(uint8_t cid, const char *format, const void *bytes, size_t n)
{
    char hash[65],header[220];
    jv_sha256_text(bytes,n,hash);
    int len=snprintf(header,sizeof header,"{\"ok\":true,\"protocol\":1,\"format\":\"%s\",\"bytes\":%u,\"sha256\":\"%s\"}",format,(unsigned)n,hash);
    if (!send_frame('q',cid,0,(const uint8_t *)header,len)) return;
    uint8_t seq=0;
    const uint8_t *p=bytes;
    while (n) {
        size_t chunk=n>1024 ? 1024 : n;
        if (!send_frame('B',cid,seq++,p,chunk)) return;
        n-=chunk; p+=chunk;
    }
    send_frame('B',cid,seq,NULL,0);
}

static char *status(void)
{
    char *runtime=script_debug_state();
    cJSON *o=runtime ? cJSON_Parse(runtime) : NULL;
    free(runtime);
    if (!o) return NULL;
    cJSON_AddBoolToObject(o,"physical_touch_capture",true);
    cJSON_AddStringToObject(o,"usb_security","mutual TLS");
    cJSON_AddBoolToObject(o,"app_storage_mounted",app_data_store_dir()[0] != 0);
    sugarat_audio_status_t audio;
    if (sugarat_audio_get_status(&audio)) {
        cJSON_AddBoolToObject(o,"audio_test_muted",audio.test_muted);
        cJSON_AddNumberToObject(o,"mic_blocks",audio.stream_mic_blocks);
        cJSON_AddNumberToObject(o,"audio_restarts",audio.stream_restarts);
        /* the last reply: so one played while USB was away (on the badge's own Wi-Fi) can be judged later */
        cJSON_AddNumberToObject(o,"last_reply_ms",audio.last_reply_ms);
        cJSON_AddNumberToObject(o,"last_reply_underruns",audio.last_reply_underruns);
    }
    sugarat_battery_state_t battery;
    if (sugarat_battery_get_state(&battery) && battery.available) {
        cJSON_AddNumberToObject(o,"battery_mv",battery.average_mv);
        cJSON_AddNumberToObject(o,"battery_percent",battery.percent);
    }
    cJSON *motion=cJSON_GetObjectItemCaseSensitive(o,"motion");
    sugarat_imu_state_t imu;
    if (motion && sugarat_imu_get_state(&imu)) {
        cJSON_AddBoolToObject(motion,"running",imu.running);
        cJSON_AddBoolToObject(motion,"calibrated",imu.gyro_bias_learned);
        cJSON_AddNumberToObject(motion,"samples",imu.samples);
        cJSON_AddNumberToObject(motion,"hz",imu.sample_hz);
        cJSON_AddNumberToObject(motion,"read_errors",imu.read_errors);
    }
    const esp_app_desc_t *app=esp_app_get_description();
    cJSON_AddStringToObject(o,"firmware",app->version);
    char elf[65];
    for (int i=0;i<32;i++) snprintf(elf+i*2,3,"%02x",app->app_elf_sha256[i]);
    cJSON_AddStringToObject(o,"firmware_elf_sha256",elf);
    uint8_t mac[6]; char id[18];
    esp_read_mac(mac,ESP_MAC_WIFI_STA);
    snprintf(id,sizeof id,"%02X:%02X:%02X:%02X:%02X:%02X",mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
    cJSON_AddStringToObject(o,"badge",id);
    cJSON_AddNumberToObject(o,"uptime_ms",esp_timer_get_time()/1000);
    cJSON_AddNumberToObject(o,"internal_heap_free",heap_caps_get_free_size(MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT));
    cJSON_AddNumberToObject(o,"internal_dma_largest",heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL|MALLOC_CAP_DMA));
    cJSON_AddNumberToObject(o,"psram_free",heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    cJSON_AddNumberToObject(o,"backlight",hal_lcd_get_backlight());
    char wifi[4096];
    if (wifi_debug_state_json(wifi,sizeof wifi)) {
        cJSON *w=cJSON_Parse(wifi);
        if (w) cJSON_AddItemToObject(o,"wifi",w);
    }
    voice_snapshot_t voice; voice_snapshot(&voice);
    cJSON_AddNumberToObject(o,"cloud_link",voice.link);
    cJSON_AddNumberToObject(o,"voice_phase",voice.phase);
    cJSON_AddStringToObject(o,"link_detail",voice.detail);
    char *s=cJSON_PrintUnformatted(o); cJSON_Delete(o);
    return s;
}

static bool integer(cJSON *o,const char *name,int *out)
{
    cJSON *v=cJSON_GetObjectItemCaseSensitive(o,name);
    if (!cJSON_IsNumber(v) || v->valuedouble!=v->valueint) return false;
    *out=v->valueint; return true;
}

static esp_err_t probe_header(esp_http_client_event_t *e)
{
    cJSON *o=e->user_data;
    if (e->event_id==HTTP_EVENT_ON_HEADER && !strcasecmp(e->header_key,"Location"))
        cJSON_AddStringToObject(o,"location",e->header_value);
    if (e->event_id==HTTP_EVENT_ON_HEADER && !strcasecmp(e->header_key,"Set-Cookie")) {
        cJSON *cookies=cJSON_GetObjectItemCaseSensitive(o,"cookies");
        if (!cookies) cookies=cJSON_AddArrayToObject(o,"cookies");
        if (cJSON_GetArraySize(cookies)<8 && strlen(e->header_value)<1024)
            cJSON_AddItemToArray(cookies,cJSON_CreateString(e->header_value));
    }
    return ESP_OK;
}

/* Detect captive portals from the badge's own address, without following
   redirects, submitting data or weakening HTTPS certificate checks. */
static char *network_probe(cJSON *request)
{
    cJSON *o=cJSON_CreateObject();
    if (!o) return NULL;
    cJSON *u=cJSON_GetObjectItemCaseSensitive(request,"url");
    cJSON *data=cJSON_GetObjectItemCaseSensitive(request,"body");
    cJSON *cookie=cJSON_GetObjectItemCaseSensitive(request,"cookie");
    const char *url=cJSON_IsString(u) ? u->valuestring : "http://connectivitycheck.gstatic.com/generate_204";
    if ((strncmp(url,"http://",7) && strncmp(url,"https://",8)) || strlen(url)>768 ||
        (data && !cJSON_IsString(data)) || (cookie && !cJSON_IsString(cookie)) ||
        (cookie && (strchr(cookie->valuestring,'\r') || strchr(cookie->valuestring,'\n')))) {
        cJSON_Delete(o); return strdup("{\"result\":\"Invalid HTTP request\"}");
    }
    cJSON_AddStringToObject(o,"url",url);
    esp_http_client_config_t config={.url=url,.timeout_ms=4000,
        .disable_auto_redirect=true,.event_handler=probe_header,.user_data=o,
        .crt_bundle_attach=esp_crt_bundle_attach};
    esp_http_client_handle_t h=esp_http_client_init(&config);
    if (h && cookie) esp_http_client_set_header(h,"Cookie",cookie->valuestring);
    size_t body_len=data ? strlen(data->valuestring) : 0;
    if (h && data) {
        esp_http_client_set_method(h,HTTP_METHOD_POST);
        esp_http_client_set_header(h,"Content-Type","application/x-www-form-urlencoded");
    }
    esp_err_t err=h ? esp_http_client_open(h,(int)body_len) : ESP_ERR_NO_MEM;
    if (err==ESP_OK && body_len && esp_http_client_write(h,data->valuestring,body_len)!=(int)body_len) err=ESP_FAIL;
    if (err==ESP_OK) {
        int64_t length=esp_http_client_fetch_headers(h);
        if (length<0) err=ESP_FAIL;
        else {
            int code=esp_http_client_get_status_code(h);
            cJSON_AddNumberToObject(o,"http_status",code);
            char *body=malloc(16385);
            if (body) {
                int n=code==204 ? 0 : esp_http_client_read_response(h,body,16384);
                if (n>0) { body[n]=0; cJSON_AddStringToObject(o,"body",body); }
                cJSON_AddBoolToObject(o,"truncated",n==16384);
                free(body);
            }
        }
    }
    cJSON_AddStringToObject(o,"result",esp_err_to_name(err));
    if (h) { esp_http_client_close(h); esp_http_client_cleanup(h); }
    char *json=cJSON_PrintUnformatted(o); cJSON_Delete(o); return json;
}

static void execute(uint8_t cid,cJSON *o)
{
    cJSON *op=cJSON_GetObjectItemCaseSensitive(o,"op");
    if (!cJSON_IsString(op)) { error(cid,"missing op"); return; }
    if (!strcmp(op->valuestring,"voice.test")) {
        cJSON *out=cJSON_CreateObject();
        const char *why=debug_voice_request(request_generation,o,out);
        char *json=why ? NULL : cJSON_PrintUnformatted(out);
        if (json) reply(cid,"json",json,strlen(json));
        else error(cid,why ? why : "Voice test status unavailable");
        free(json);
        cJSON_Delete(out);
    } else if (!strcmp(op->valuestring,"network.probe")) {
        char *s=network_probe(o);
        if (s) reply(cid,"json",s,strlen(s)); else error(cid,"probe unavailable");
        free(s);
    } else if (!strcmp(op->valuestring,"status")) {
        char *s=status();
        if (s) reply(cid,"json",s,strlen(s)); else error(cid,"status unavailable");
        free(s);
    } else if (!strcmp(op->valuestring,"touch.areas")) {
        char *map=script_debug_hit_map();
        if (map) reply(cid,"json",map,strlen(map)); else error(cid,"hit map unavailable");
        free(map);
    } else if (!strcmp(op->valuestring,"touch.capture")) {
        int id,after;
        cJSON *action=cJSON_GetObjectItemCaseSensitive(o,"action");
        if (!cJSON_IsString(action) || !integer(o,"session",&id) || id<1 ||
            !integer(o,"after",&after) || after<0) { error(cid,"invalid capture request"); return; }
        touch_batch_t batch;
        const char *err=kernel_touch_batch(action->valuestring,id,after,&batch);
        if (err) { error(cid,err); return; }
        /* One compact JSON response, allocated only on the diagnostic worker. */
        size_t cap=128+batch.count*54;
        char *body=malloc(cap);
        if (!body) { error(cid,"capture unavailable"); return; }
        size_t n=snprintf(body,cap,"{\"first\":%lu,\"total\":%lu,\"lost\":%lu,\"samples\":[",
                          (unsigned long)batch.first,(unsigned long)batch.total,(unsigned long)batch.lost);
        for (size_t i=0;i<batch.count;i++) {
            touch_sample_t *p=&batch.samples[i];
            n+=snprintf(body+n,cap-n,"%s[%lu,%u,%d,%d]",i?",":"",(unsigned long)p->ms,
                        (unsigned)p->phase,(int)p->x,(int)p->y);
        }
        memcpy(body+n,"]}",2);
        reply(cid,"json",body,n+2);
        free(body);
    } else if (!strcmp(op->valuestring,"source")) {            /* the app on screen, to read what it does */
        char *s=script_debug_source();
        if (!s) error(cid,"no app on screen");
        else reply(cid,"json",s,strlen(s));
        free(s);
    } else if (!strcmp(op->valuestring,"screen")) {
        uint8_t *pixels=heap_caps_malloc(SCREEN_BYTES,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
        if (!pixels || !script_screen_snapshot((uint16_t *)pixels)) error(cid,"screen unavailable");
        else {
            uint8_t *rle=heap_caps_malloc(SCREEN_BYTES,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
            size_t n=rle ? debug_image_rle(pixels,SCREEN_BYTES,rle) : 0;
            reply(cid,n ? "rgb565be-rle" : "rgb565be",n ? rle : pixels,n ? n : SCREEN_BYTES);
            free(rle);
        }
        free(pixels);
    } else if (!strcmp(op->valuestring,"motion.tilt")) {
        int p,r,ms;
        if (!integer(o,"pitch",&p) || !integer(o,"roll",&r) || !integer(o,"ms",&ms) ||
            !script_debug_tilt(p,r,ms)) error(cid,"Invalid tilt or no motion app");
        else reply(cid,"json","{}",2);
    } else if (!strcmp(op->valuestring,"motion.move")) {      /* a made-up gesture motion: shake, tilt_left... */
        const cJSON *name=cJSON_GetObjectItemCaseSensitive(o,"name");
        if (!cJSON_IsString(name) || !script_debug_move(name->valuestring))
            error(cid,"name: shake, tilt_left, tilt_right, tip_forward, tip_back or face_down");
        else reply(cid,"json","{}",2);
    } else if (!strcmp(op->valuestring,"wake.tune")) {        /* the wake detector's gain, threshold, gate */
        int g=-1,t=-1,on=-1,above=-1,now[4];
        integer(o,"gain_q8",&g); integer(o,"threshold_milli",&t); integer(o,"gate",&on); integer(o,"above_x10",&above);
        wake_word_tune(g,t,on,above,now);
        char body[128];
        int n=snprintf(body,sizeof body,"{\"gain_q8\":%d,\"threshold_milli\":%d,\"gate\":%d,\"above_x10\":%d}",
                       now[0],now[1],now[2],now[3]);
        reply(cid,"json",body,n);
    } else if (!strcmp(op->valuestring,"mic.level")) {        /* a made-up microphone level for ms */
        int level,ms;
        if (!integer(o,"level",&level) || !integer(o,"ms",&ms) || !script_debug_mic(level,ms))
            error(cid,"level 0..100, ms 0..5000");
        else reply(cid,"json","{}",2);
    } else if (!strcmp(op->valuestring,"key")) {            /* the key pressed: ms = down, up, down... */
        const cJSON *ms=cJSON_GetObjectItemCaseSensitive(o,"ms");
        uint16_t pattern[KERNEL_DEBUG_KEY_MAX];
        int n=cJSON_IsArray(ms) ? cJSON_GetArraySize(ms) : 0;
        bool ok=n>=1 && n<=KERNEL_DEBUG_KEY_MAX;
        for (int i=0;ok && i<n;i++) {
            const cJSON *v=cJSON_GetArrayItem(ms,i);
            ok=cJSON_IsNumber(v) && v->valueint>=0 && v->valueint<=65535;
            if (ok) pattern[i]=(uint16_t)v->valueint;
        }
        const char *why=ok ? kernel_debug_key(pattern,n) : "ms: a list of press durations";
        if (why) error(cid,why);
        else reply(cid,"json","{\"released\":true}",17);
    } else if (!strcmp(op->valuestring,"gesture") || !strcmp(op->valuestring,"touch.trace")) {
        debug_gesture_t g={.count=2};
        if (!strcmp(op->valuestring,"touch.trace")) {
            if (!debug_trace_parse(cJSON_GetObjectItemCaseSensitive(o,"points"),&g)) {
                error(cid,"invalid timed touch path"); return;
            }
        } else if (!integer(o,"x0",&g.points[0].x) || !integer(o,"y0",&g.points[0].y) ||
                   !integer(o,"x1",&g.points[1].x) || !integer(o,"y1",&g.points[1].y) ||
                   !integer(o,"duration_ms",&g.points[1].ms) || !debug_gesture_valid(&g)) {
            error(cid,"coordinates must be 0..359; duration 40..5000 ms"); return;
        }
        const char *why=kernel_debug_gesture(&g);
        if (why) error(cid,why);
        else reply(cid,"json","{\"released\":true}",17);
    } else if (!strcmp(op->valuestring,"wifi.scan")) {
        wifi_scan(); reply(cid,"json","{\"queued\":true}",15);
    } else if (!strcmp(op->valuestring,"wifi.join")) {
        cJSON *ssid=cJSON_GetObjectItemCaseSensitive(o,"ssid"), *pass=cJSON_GetObjectItemCaseSensitive(o,"password");
        if (!cJSON_IsString(ssid) || !ssid->valuestring[0] || strlen(ssid->valuestring)>32 ||
            (pass && !cJSON_IsString(pass))) { error(cid,"invalid network"); return; }
        const char *password=pass ? pass->valuestring : "";
        if (strlen(password)>64 || (password[0] && strlen(password)<8)) { error(cid,"invalid password length"); return; }
        if (wifi_set(ssid->valuestring,password)) reply(cid,"json","{\"queued\":true}",15);
        else error(cid,"Wi-Fi queue busy");
    } else if (!strcmp(op->valuestring,"jarvis.host")) {
        cJSON *host=cJSON_GetObjectItemCaseSensitive(o,"host");
        if (!cJSON_IsString(host) || !wifi_set_jarvis(host->valuestring)) {
            error(cid,"a host name only (letters, digits, . and -), or \"\" for a local Jarvis"); return;
        }
        reply(cid,"json","{\"queued\":true}",15);
    } else error(cid,"unknown op");
}

/* What the worker did since the last report (usb_debug_report): requests, the time they took, and
   the most frequent op, so its share of a CPU in the kernel's "cpu:" line has a name. */
static unsigned served, served_us;
static struct { char op[24]; unsigned n; } ops[8];

static void counted(const char *op, unsigned us)
{
    served++; served_us+=us;
    int k=0;
    while (k<8 && ops[k].n && strncmp(ops[k].op,op,sizeof ops[k].op-1)) k++;
    if (k==8) return;                                    /* (more than 8 kinds: the rest uncounted) */
    if (!ops[k].n) strlcpy(ops[k].op,op,sizeof ops[k].op);
    ops[k].n++;
}

void usb_debug_report(void)
{
    int top=0;
    for (int k=1;k<8;k++) if (ops[k].n>ops[top].n) top=k;
    if (served) ESP_LOGI("usb_debug","served %u requests in %u ms (most: %s x%u)",served,served_us/1000,ops[top].op,ops[top].n);
    served=served_us=0;
    memset(ops,0,sizeof ops);
}

static void worker(void *unused)
{
    request_t request;
    for (;;) {
        if (xQueueReceive(queue,&request,portMAX_DELAY)!=pdTRUE) continue;
        int64_t began=esp_timer_get_time();
        cJSON *o=cJSON_ParseWithOpts(request.json,NULL,true);
        request_generation=request.generation;
        if (request_generation==usb_owner_generation() && cJSON_IsObject(o)) execute(request.cid,o); else error(request.cid,"invalid JSON");
        cJSON *op=cJSON_IsObject(o) ? cJSON_GetObjectItemCaseSensitive(o,"op") : NULL;
        counted(cJSON_IsString(op) ? op->valuestring : "?",(unsigned)(esp_timer_get_time()-began));
        cJSON_Delete(o);
        memset(&request,0,sizeof request); /* do not retain network passwords */
        busy=false;
    }
}

void usb_debug_start(usb_debug_send_fn send)
{
    debug_voice_init();
    transmit=send;
    queue=xQueueCreate(1,sizeof(request_t));
    /* Diagnostics use spare CPU only (the idle priority): Studio's mirror asks for screens back to back,
       and at priority 1 it took half a core beside a game drawing every frame; between them a CPU's idle
       task did not run for 5 s (the task watchdog), and the game's taps waited. At 0 it shares time with
       the idle task, and the wearer's app comes first. */
    if (queue && xTaskCreate(worker,"usb_debug",12288,NULL,tskIDLE_PRIORITY,NULL)!=pdPASS) {
        vQueueDelete(queue); queue=NULL;
    }
}

void usb_debug_request(uint8_t cid,uint8_t seq,const uint8_t *data,size_t len)
{
    request_generation=usb_owner_generation();
    if (!request_generation) return;
    if (!queue || !cid || seq || !len || len>1024 || memchr(data,0,len)) { error(cid,"invalid request or debug unavailable"); return; }
    bool expected=false;
    if (!atomic_compare_exchange_strong(&busy,&expected,true)) { error(cid,"debug busy"); return; }
    request_t request={.cid=cid,.generation=request_generation};
    memcpy(request.json,data,len);
    if (xQueueSend(queue,&request,0)!=pdTRUE) { busy=false; error(cid,"debug busy"); }
    memset(&request,0,sizeof request);
}
