/* The kernel's loop: see kernel.h. SPDX-License-Identifier: Apache-2.0 */
#include "kernel.h"

#include <stdio.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

#include "badge_hal.h"
#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "sugarat_battery.h"

#include "kernel_abi.h"
#include "lua_runtime.h"
#include "text.h"
#include "voice.h"
#include "wake_word.h"
#include "usb_debug.h"
#include "wifi.h"

static const char *TAG = "kernel";

#define SQ HAL_SCREEN                   /* the layers: the whole round screen */
#define SQ_AT 60                        /* the square in the middle (the shell's input is on it) */
#define TICK_US 8000                    /* touch and key read this often while one is down */
#define TOUCH_CHECK_US 250000           /* until the touch line's interrupt has been seen: a read this often */
#define TALK_AFTER_MS 250
#define CLICK_GAP_US 400000
#define DEBOUNCE_US 20000
#define MOVE_PX 2                       /* a finger's move smaller than this is not told */
#define BATTERY_EVERY_US 30000000LL

static TaskHandle_t s_task, s_display;
static uint16_t *s_out;                 /* what script_compose puts together, for the panel */
static uint16_t *s_safe;                /* safe mode's own picture */
static bool s_lit, s_safe_standby;
static uint8_t s_safe_light;

/* ------------------------------------------------------------------ safe mode */
/* Without a shell (a new badge before Jarvis sent one, or one that fails): a line of status, the
   connection status, and hold the key to talk; the key twice: home. Enough to pair, to talk
   and to get a working shell from Jarvis; everything else is the shell's. */
static struct {
    bool on, talking;
    char drawn[160];
} s_sm;

static void center(const char *t, int y, uint32_t rgb, int size)
{
    static const int all[4] = {0, 0, SQ, SQ};
    int w = text_draw(NULL, 0, NULL, 0, 0, t, 0, size);
    text_draw(s_safe, SQ, all, (SQ - w) / 2, y + SQ_AT, t, rgb, size);
}

static struct { bool down, raw, talking, off_armed, woke; unsigned clicks; int64_t since, changed, deadline; } s_key;

static void safe_draw(const voice_snapshot_t *v)
{
    char status[96];
    static const char *const PHASE[] = {"Jarvis connected", "Listening", "Thinking", "Speaking"};
    if (s_key.off_armed) {
        snprintf(status, sizeof status, "Release to power off");
    } else if (v->link == JV_PAIRING) {
        snprintf(status, sizeof status, "%s", !strcmp(v->detail, "approval") ? "Server wants approval" : "Waiting for key");
    } else if (v->link == JV_ONLINE) {
        snprintf(status, sizeof status, "%s", v->phase == VOICE_THINKING && v->heard[0] && text_has(v->heard, 16)
                                                  ? v->heard : v->phase == VOICE_IDLE && wake_word_ready() ? "Say Jarvis" : PHASE[v->phase < 4 ? v->phase : 0]);
    } else if (v->link == JV_OFFLINE) {
        snprintf(status, sizeof status, v->detail[0] ? "Offline (%s)" : "Offline", v->detail);   /* (a reason code) */
    } else {
        snprintf(status, sizeof status, "Finding Jarvis");
    }
    char key[160];
    snprintf(key, sizeof key, "%s|%d", status, s_sm.talking);
    if (!strcmp(key, s_sm.drawn)) return;
    snprintf(s_sm.drawn, sizeof s_sm.drawn, "%s", key);
    memset(s_safe, 0, SQ * SQ * 2);
    center("Jarvis", 80, 0x35c7e8, 16);
    center(status, 130, s_sm.talking ? 0x35c7e8 : 0x8a8f98, 16);
    center("(safe mode)", 200, 0x5a5f68, 16);
    script_safe_present(s_safe, 0, 0, SQ, SQ);
}

static void safe_talk(bool on)
{
    if (on == s_sm.talking) return;
    s_sm.talking = on;
    voice_talk(on);
}

/* ------------------------------------------------------------------ input */
static struct { bool down; int x, y, rx, ry; } s_finger;


static unsigned contacts, releases, deferred, cancelled;
static int64_t unread_since;
static QueueHandle_t s_debug_queue;
static atomic_bool s_debug_pending, s_debug_abort;
static atomic_int s_debug_result;
static bool s_debug_active;
static debug_gesture_t s_debug_gesture;
static int64_t s_debug_since;

/* The debug key (USB debug "key"): presses fed to key() as if the key moved, so a double click
   goes Home and a hold talks by the same rules as a finger on it. ms: down, up, down... A real
   press wins. */
static atomic_bool s_vkey_ready, s_vkey_busy;     /* busy: a USB request is waiting for its presses */
static atomic_int s_vkey_result;
static uint16_t s_vkey_ms[KERNEL_DEBUG_KEY_MAX];
static int s_vkey_n, s_vkey_i;
static bool s_vkey_active;
static int64_t s_vkey_next;

const char *kernel_debug_key(const uint16_t *ms, int n)
{
    if (n < 1 || n > KERNEL_DEBUG_KEY_MAX || !(n & 1)) return "an odd number (1 to 7) of durations: down, up, down...";
    for (int i = 0; i < n; i++) if (ms[i] < 40 || ms[i] > 3000) return "durations are 40..3000 ms";
    bool idle = false;
    if (!s_task || !atomic_compare_exchange_strong(&s_vkey_busy, &idle, true)) return "input busy";
    memcpy(s_vkey_ms, ms, (size_t)n * sizeof ms[0]);
    s_vkey_n = n;
    atomic_store(&s_vkey_result, 0);
    atomic_store(&s_vkey_ready, true);
    xTaskNotifyGive(s_task);
    int64_t until = esp_timer_get_time() + 25000000;
    while (!atomic_load(&s_vkey_result) && esp_timer_get_time() < until) vTaskDelay(1);
    int result = atomic_load(&s_vkey_result);
    atomic_store(&s_vkey_busy, false);
    return result == 1 ? NULL : result == 2 ? "the physical key was pressed" : "input timed out";
}

static bool vkey_down(int64_t now)
{
    if (!s_vkey_active && atomic_load(&s_vkey_ready)) {
        atomic_store(&s_vkey_ready, false);
        if (hal_key_down()) { atomic_store(&s_vkey_result, 2); return false; }
        s_vkey_active = true, s_vkey_i = 0;
        s_vkey_next = now + s_vkey_ms[0] * 1000LL;
    }
    if (!s_vkey_active) return false;
    if (hal_key_down()) { s_vkey_active = false; atomic_store(&s_vkey_result, 2); return false; }
    while (now >= s_vkey_next) {
        if (++s_vkey_i >= s_vkey_n) { s_vkey_active = false; atomic_store(&s_vkey_result, 1); return false; }
        s_vkey_next += s_vkey_ms[s_vkey_i] * 1000LL;
    }
    return !(s_vkey_i & 1);
}

static touch_capture_t capture;
static portMUX_TYPE capture_lock=portMUX_INITIALIZER_UNLOCKED;
static atomic_bool capturing;

const char *kernel_touch_batch(const char *action, uint32_t id, uint32_t after, touch_batch_t *batch)
{
    portENTER_CRITICAL(&capture_lock);
    uint32_t now=esp_timer_get_time()/1000;
    const char *err=touch_batch(&capture,now,action,id,after,batch);
    atomic_store(&capturing,capture.session!=0);
    portEXIT_CRITICAL(&capture_lock);
    return err;
}

static void record_physical(unsigned phase, int x, int y)
{
    if (!atomic_load(&capturing)) return;
    portENTER_CRITICAL(&capture_lock);
    uint32_t now=esp_timer_get_time()/1000;
    touch_append(&capture,now,phase,x+SQ_AT,y+SQ_AT);
    atomic_store(&capturing,capture.session!=0);
    portEXIT_CRITICAL(&capture_lock);
}

static void finger_sample(bool down, int x, int y, bool injected)
{
    bool shell = script_shell_running();
    if (down && !s_finger.down) {
        if (!injected) { contacts++; record_physical(TOUCH_DOWN,x,y); }
        s_finger.down = true;
        s_finger.rx = x, s_finger.ry = y;
        if (shell) script_finger(1, x, y);
    } else if (down && (abs(x - s_finger.rx) >= MOVE_PX || abs(y - s_finger.ry) >= MOVE_PX)) {
        s_finger.rx = x, s_finger.ry = y;
        if (!injected) record_physical(TOUCH_MOVE,x,y);
        if (shell) script_finger(2, x, y);
    } else if (!down && s_finger.down) {
        if (!injected) { releases++; record_physical(TOUCH_UP,s_finger.x,s_finger.y); }
        s_finger.down = false;
        if (shell) script_finger(0, s_finger.x, s_finger.y);
    }
    if (down) s_finger.x = x, s_finger.y = y;
}

static void debug_finish(int result)
{
    s_debug_active=false;
    atomic_store(&s_debug_result,result);
    atomic_store(&s_debug_pending,false);
}

static void debug_cancel(int reason)
{
    if (s_finger.down && script_shell_running()) script_finger(3,s_finger.x,s_finger.y);
    s_finger.down=false;
    debug_finish(reason);
}

const char *kernel_debug_gesture(const debug_gesture_t *g)
{
    if (!debug_gesture_valid(g)) return "invalid gesture";
    bool expected=false;
    if (!s_debug_queue || !atomic_compare_exchange_strong(&s_debug_pending,&expected,true)) return "input busy";
    s_debug_abort=false;
    s_debug_result=0;
    if (xQueueSend(s_debug_queue,g,0)!=pdTRUE) { s_debug_pending=false; return "input busy"; }
    xTaskNotifyGive(s_task);
    int64_t until=esp_timer_get_time()+7000000;
    while (!s_debug_result && esp_timer_get_time()<until) vTaskDelay(1);
    int result=s_debug_result;
    if (!result) { s_debug_abort=true; xTaskNotifyGive(s_task); return "input timed out; cancelling"; }
    return result==1 ? NULL : result==2 ? "physical input interrupted gesture" :
        result==3 ? "shell unavailable" : "input cancelled";
}

static void debug_input(int64_t now)
{
    if (!s_debug_active && xQueueReceive(s_debug_queue,&s_debug_gesture,0)==pdTRUE) {
        if (s_debug_abort) { debug_finish(4); return; }
        if (s_finger.down || hal_key_down() || unread_since) { debug_finish(2); return; }
        if (!script_shell_running()) { debug_finish(3); return; }
        s_debug_active=true;
        s_debug_since=now;
    }
    if (!s_debug_active) return;
    if (s_debug_abort || hal_key_down()) { debug_cancel(4); return; }
    if (!script_shell_running()) { debug_cancel(3); return; }
    int x,y;
    bool down=debug_gesture_sample(&s_debug_gesture,(uint32_t)((now-s_debug_since)/1000),&x,&y);
    /* Include the final endpoint before release, even if a frame was late. */
    finger_sample(true,x-SQ_AT,y-SQ_AT,true);
    if (!down) {
        finger_sample(false,x-SQ_AT,y-SQ_AT,true);
        debug_finish(1);
    }
}

static bool finger(int64_t now)
{
    bool down;
    int x=0,y=0;
    if (!hal_touch_read(&down,&x,&y)) {
        if (s_debug_active) debug_cancel(2);  /* unknown physical state: stop injecting */
        if (!unread_since) { unread_since=now; deferred++; }
        if (s_finger.down && now-unread_since>=250000) {
            record_physical(TOUCH_CANCEL,s_finger.x,s_finger.y);
            if (script_shell_running()) script_finger(3,s_finger.x,s_finger.y);
            s_finger.down=false;
            cancelled++;
            unread_since=-1;
        }
        return false;
    }
    if (unread_since==-1 && down) return false;
    unread_since=0;
    if (s_debug_active) {
        if (!down) return true;     /* the sensor is idle during an injected contact */
        debug_cancel(2);            /* physical contact always wins */
    }
    finger_sample(down,x-SQ_AT,y-SQ_AT,false);
    return true;
}

static void standby(void)
{
    if (!wake_word_ready()) { hal_deep_sleep(); return; }
    if (script_shell_running()) script_shell_event(KABI_EVENT_STANDBY, "[]");
    else if (!s_safe_standby) {
        s_safe_light=hal_lcd_get_backlight();
        s_safe_standby=true;
        hal_lcd_set_backlight(0);
    }
}

static void key(int64_t now)
{
    bool virt = vkey_down(now);               /* (first: a real press must reach it, to cancel it) */
    bool down = hal_key_down() || virt;
    bool shell = script_shell_running();
    static bool ready;
    if (!ready) {                             /* ignore the press that powered on the badge */
        ready = !down;
        return;
    }
    if (down != s_key.raw) {
        s_key.raw = down;
        s_key.changed = now;
    }
    if (down != s_key.down && now - s_key.changed < DEBOUNCE_US) return;
    if (!s_key.down && s_key.clicks &&
        (down ? s_key.changed : now) >= s_key.deadline) {
        unsigned clicks = s_key.clicks;
        s_key.clicks = 0;
        /* What one and two presses mean is the shell's (shell.lua); without one (safe mode): twice
           goes Home, once sleeps unless that press woke the screen. */
        if (!shell) {
            if (clicks == 2) script_home();
            else if (!down && !s_key.woke) standby();
        }
    }
    if (down && !s_key.down) {
        if (!s_key.clicks) s_key.woke=hal_lcd_get_backlight()==0;
        s_key.down = true;
        s_key.since = now;
        if (shell) script_key(true, 0);
    } else if (!down && s_key.down) {
        uint32_t held = (uint32_t)((now - s_key.since) / 1000);
        s_key.down = false;
        if (shell) script_key(false, held);
        if (s_key.talking) safe_talk(false);
        s_key.talking = false;
        if (held >= TALK_AFTER_MS) s_key.clicks = 0;
        else ++s_key.clicks;
        s_key.deadline = s_key.changed + CLICK_GAP_US;
        /* Three presses turn the badge off, shell or not: the wearer can always turn it off. */
        if (s_key.off_armed || s_key.clicks == 3) hal_power_off();
    } else if (down && !shell && !s_key.talking && (now - s_key.since) / 1000 >= TALK_AFTER_MS) {
        s_key.talking = true;
        safe_talk(true);
    }
}

static void actions(void)
{
    const char *a;
    while ((a = script_take_action())) {
        if (!strcmp(a, "home")) {
            script_home();
        } else if (!strcmp(a, "off")) {
            if (hal_key_down()) s_key.off_armed = true;    /* when it is let go */
            else hal_power_off();
        } else if (!strcmp(a, "sleep")) {
            standby();
        }
    }
}

/* ------------------------------------------------------------------ the loop */
static void flush(void)
{
    int r[SCRIPT_RECTS][4];
    int n = script_compose(&s_out, r);
    if (!n) return;
    esp_err_t err = ESP_OK;
    const uint16_t *pixels = s_out;
    for (int k = 0; k < n && err == ESP_OK; k++) {     /* each rectangle that changed, in turn */
        err = hal_lcd_draw_bitmap_safe(r[k][0], r[k][1], r[k][2], r[k][3], pixels);
        pixels += (r[k][2] - r[k][0]) * (r[k][3] - r[k][1]);
    }
    script_transfer_done(&s_out);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "Display write failed: %s", esp_err_to_name(err));
        return;
    }
    if (!s_lit) {                                      /* the first picture is up: light it */
        s_lit = true;
        hal_lcd_set_backlight((uint8_t)script_light());
    }
}

/* Only this task owns s_out and waits for vertical blank or DMA.
   Notifications coalesce; script_compose takes all pending damage at once. */
static void display_task(void *arg)
{
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        flush();
    }
}

static void draw_ready(void) { xTaskNotifyGive(s_display); }

/* The loop sleeps until something happens: the touch line or the key (an interrupt), the shell (a
   picture, an action, a new frame rate), or the next deadline (a frame, a held press, the battery). */
static void wake_from_isr(void)
{
    BaseType_t woken = pdFALSE;
    vTaskNotifyGiveFromISR(s_task, &woken);
    portYIELD_FROM_ISR(woken);
}

static void wake(void) { xTaskNotifyGive(s_task); }

/* The task watchdog (a core's idle task starved for 5 s): its own lines are ROM prints, kept off the
   USB link (usb_link.c), so they never reach the logs. Its hook notes which tasks held the cores; the
   kernel loop logs that through the framed log ("task_wdt", which log_check reports). */
static volatile uint32_t s_wdt_fired;
static const char *volatile s_wdt_running[2];
void IRAM_ATTR esp_task_wdt_isr_user_handler(void)
{
    s_wdt_running[0] = pcTaskGetName(xTaskGetCurrentTaskHandleForCore(0));
    s_wdt_running[1] = pcTaskGetName(xTaskGetCurrentTaskHandleForCore(1));
    s_wdt_fired++;
}

static void watchdog_report(void)
{
    static uint32_t told;
    uint32_t fired = s_wdt_fired;
    if (fired == told) return;
    ESP_LOGE(TAG, "task_wdt: the task watchdog fired%s: a core's idle task was starved for 5 s; running "
             "then: CPU 0 %s, CPU 1 %s", fired - told > 1 ? " more than once" : "",
             s_wdt_running[0] ? s_wdt_running[0] : "?", s_wdt_running[1] ? s_wdt_running[1] : "?");
    told = fired;
}

/* Every 30 s: how busy each CPU was and the busiest tasks (FreeRTOS's run-time stats), in the log. */
#if CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS
static void cpu_report(void)
{
    enum { MAX = 48 };
    static struct { TaskHandle_t h; UBaseType_t number; configRUN_TIME_COUNTER_TYPE t; } last[MAX];
    static int nlast;
    static configRUN_TIME_COUNTER_TYPE last_total;
    TaskStatus_t *ts = heap_caps_malloc(MAX * sizeof *ts, MALLOC_CAP_SPIRAM);
    if (!ts) return;
    configRUN_TIME_COUNTER_TYPE total = 0;
    int n = (int)uxTaskGetSystemState(ts, MAX, &total);
    configRUN_TIME_COUNTER_TYPE span = total - last_total;
    struct { const char *name; unsigned pct; } top[8] = {0};
    unsigned idle[2] = {0, 0};
    for (int i = 0; i < n && span; i++) {
        configRUN_TIME_COUNTER_TYPE before = 0;
        /* A task started since may reuse a stopped task's handle: its number tells them apart. */
        for (int j = 0; j < nlast; j++)
            if (last[j].h == ts[i].xHandle && last[j].number == ts[i].xTaskNumber && last[j].t <= ts[i].ulRunTimeCounter)
                before = last[j].t;
        unsigned pct = (unsigned)((ts[i].ulRunTimeCounter - before) * 100 / span);   /* of one CPU */
        if (!strncmp(ts[i].pcTaskName, "IDLE", 4)) {
            idle[ts[i].pcTaskName[4] == '1'] = pct;
            continue;
        }
        for (int k = 0; k < 8; k++) {
            if (pct > top[k].pct || (!top[k].name && k < 8)) {
                memmove(&top[k + 1], &top[k], (size_t)(7 - k) * sizeof top[0]);
                top[k].name = ts[i].pcTaskName;
                top[k].pct = pct;
                break;
            }
        }
    }
    if (last_total && span) {
        char list[200];
        int at = 0;
        for (int k = 0; k < 8 && top[k].name && at < (int)sizeof list - 24; k++)
            at += snprintf(list + at, sizeof list - (size_t)at, "%s%.12s %u%%", k ? ", " : "", top[k].name, top[k].pct);
        list[at] = 0;
        ESP_LOGI(TAG, "cpu: busy %u%% / %u%%; %s", 100 - (idle[0] > 100 ? 100 : idle[0]),
                 100 - (idle[1] > 100 ? 100 : idle[1]), list);
    }
    nlast = n < MAX ? n : MAX;
    for (int i = 0; i < nlast; i++)
        last[i].h = ts[i].xHandle, last[i].number = ts[i].xTaskNumber, last[i].t = ts[i].ulRunTimeCounter;
    last_total = total;
    free(ts);
}
#else
static void cpu_report(void) {}
#endif

void kernel_run(void)
{
    s_task = xTaskGetCurrentTaskHandle();
    s_out = heap_caps_malloc(SQ * SQ * 2, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    s_safe = heap_caps_calloc(SQ * SQ, 2, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_out || !s_safe) {
        ESP_LOGE(TAG, "no memory for the screen");
        return;
    }
    s_debug_queue=xQueueCreate(1,sizeof(debug_gesture_t));
    hal_input_irq(wake_from_isr);
    /* Leave the input loop above rendering on the main core so even a
       large composition cannot delay an interrupt-driven contact. */
    vTaskPrioritySet(NULL, 3);
    if (xTaskCreatePinnedToCore(display_task, "display", 4096, NULL, 1, &s_display, 0) != pdPASS) {
        ESP_LOGE(TAG, "Cannot start display task");
        return;
    }
    script_set_wake(wake, draw_ready);
    bool touch_irq_seen = false, retry_touch = false;
    int64_t next_battery = 0, next_cpu = 30000000, next_touch = 0;
    for (;;) {
        /* sleep until the soonest deadline (or anything above wakes it first) */
        int64_t now = esp_timer_get_time();
        int64_t until = next_battery < next_cpu ? next_battery : next_cpu;
        int64_t next_frame = now + script_frame_wait_us();
        if (next_frame < until) until = next_frame;
        if ((s_finger.down || s_key.down || hal_key_down() || s_vkey_active || atomic_load(&s_vkey_ready))
            && now + TICK_US < until)
            until = now + TICK_US;
        if (s_key.clicks && !s_key.down && !s_key.raw && s_key.deadline < until) until = s_key.deadline;
        if ((!touch_irq_seen || retry_touch) && next_touch < until) until = next_touch;
        if (voice_audio_busy() && now + 20000 < until) until = now + 20000;       /* a script's melody */
        if (until > now) {
            int64_t ms = (until - now + 999) / 1000;
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(ms) ? pdMS_TO_TICKS(ms) : 1);
        }
        now = esp_timer_get_time();
        bool line = hal_touch_irq_take();
        if (line) touch_irq_seen = true;
        if (line || s_finger.down || ((!touch_irq_seen || retry_touch) && now >= next_touch)) {
            /* Check again after a flash quiet window or a still-low IRQ.
               Otherwise the disabled interrupt can stay disarmed while idle. */
            bool sampled=finger(now);
            retry_touch = line || !sampled;
            next_touch = now + (retry_touch ? TICK_US : TOUCH_CHECK_US);
        }
        if (s_debug_queue) debug_input(now);
        watchdog_report();
        key(now);
        if (!s_finger.down) hal_input_rearm();
        script_input_now(s_finger.down, s_key.down);
        actions();
        if (s_safe_standby) {
            voice_snapshot_t v;
            voice_snapshot(&v);
            if (s_finger.down || s_key.down || v.phase!=VOICE_IDLE || script_shell_running()) {
                s_safe_standby=false;
                hal_lcd_set_backlight(s_safe_light);
            }
        }
        if (now > next_cpu) {
            next_cpu = now + 30000000;
            cpu_report();
            ESP_LOGI(TAG,"touch: down=%u up=%u deferred=%u cancelled=%u",
                     contacts,releases,deferred,cancelled);
            script_frame_report();
            wake_word_report();
            usb_debug_report();
            uint32_t waits, timeouts;
            hal_lcd_te_stats(&waits, &timeouts);
            ESP_LOGI(TAG, "display sync: %u waits, %u timeouts", (unsigned)waits, (unsigned)timeouts);
        }
        voice_audio_pump();                            /* a script's melody */
        if (!script_frame_wait_us()) {
            voice_snapshot_t v;
            voice_snapshot(&v);
            script_voice_level(v.phase == VOICE_SPEAKING ? v.speaker_level : 0);
            bool safe = !script_shell_running();
            if (safe != s_sm.on) {                     /* into safe mode, or out of it */
                s_sm.on = safe;
                s_sm.drawn[0] = 0;
                if (!safe && s_sm.talking) safe_talk(false);
                ESP_LOGI(TAG, "%s", safe ? "safe mode (no shell)" : "the shell runs");
            }
            if (safe) {
                bool app = !s_key.off_armed && script_app_screen() && v.phase == VOICE_IDLE && !s_sm.talking && v.link == JV_ONLINE;
                script_layers(app ? SCRIPT_LAYERS_APP : SCRIPT_LAYERS_SHELL);
                safe_draw(&v);
            }
            script_frame();
        }
        if (now > next_battery) {
            next_battery = now + BATTERY_EVERY_US;
            sugarat_battery_state_t b;
            if (sugarat_battery_get_state(&b) && b.available) voice_battery(b.percent);
            char w[400];
            if (wifi_state_json(w, sizeof w, false)) voice_wifi(w);   /* (no setup password) */
        }
    }
}
