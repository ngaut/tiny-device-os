/* The badge's shell and app (lua_runtime.h). SPDX-License-Identifier: Apache-2.0 */
#include "lua_runtime.h"
#include "system_ui.h"
#include "app_catalog.h"
#include "app_state.h"
#include "app_preview.h"
#include "thumbnail.h"
#ifdef ESP_PLATFORM
#include "app_data_store.h"
#endif
#include "frame_clock.h"

#include <stdatomic.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "badge_script.h"
#include "pose.h"
#include "cJSON.h"
#include "jv_crypto.h"
#include "jv_port.h"
#include "kernel_abi.h"

/* The scripts run on their own task: nested C calls in Lua (pcall, gsub callbacks, metamethods) take
   up to ~1.3 KB of C stack each, and 40 are allowed (LUAI_MAXCCALLS), far more than the kernel's or
   the network task's 16 / 8 KB. The stack is in PSRAM, so that task never touches flash: the storage
   worker loads and saves incoming code, the kernel's task does home and power. */
#define TASK_STACK (96 * 1024)
#define SHELL_STEPS 200000     /* the system shell's callbacks stay short: it answers every touch */
#define APP_MEMORY (512 * 1024)                          /* an app's Lua heap (PSRAM): the ui library and its own */
#define FRAME_STEPS BADGE_SCRIPT_FRAME_STEPS               /* VM instructions a frame may take (a few ms on the S3) */
#ifndef SCRIPT_SCREEN_SWAP
#define SCRIPT_SCREEN_SWAP 1            /* the display takes RGB565 high byte first */
#endif
#define LOAD_WAIT_MS 5000
#define SHELL_RELOAD_MS 300             /* after the last file came: libraries come one after another */
#define SHELL_CALL_BASE KABI_LIMIT_SHELL_CALL_BASE   /* the shell's requests to Jarvis: ids apart from the app's */
#define SQ 360                          /* a layer: the whole round screen */
#define SQ_AT 60                        /* where the 240 x 240 square in the middle starts */
#define KEY_565 0xf81f                  /* #ff00ff: where the shell's layer lets the app show through */

enum { SHELL, APP, N_VM };
typedef struct {
    badge_script_t *bs;
    const char *tag;
    struct {                            /* source borrowed from the waiting caller while pending */
        char name[32];
        const char *code;
        bool pending, syntax_only;
        char err[256];
    } req;
} vm_t;
static vm_t s_vm[N_VM] = {{.tag = "shell"}, {.tag = "app"}};

static jv_client_t *s_client;
static jv_mutex_t *s_mu;        /* the Lua states and the load requests */
static jv_mutex_t *s_qmu;       /* events and actions only */
static jv_mutex_t *s_pixels_mu, *s_files_mu; /* no frame copies or hashing under the input lock */
static bool s_threaded;         /* the script task runs; otherwise script_tick() comes from outside */
static script_hooks_t s_hooks;
/* The shell's frame rate (sys('frame_rate')): frames for it alone. An app on screen that draws every
   frame gets 60 a second whatever this is. Back to 30 whenever the shell starts again. */
static atomic_int s_shell_fps = 30;
static atomic_int s_app_fps = 60;      /* the app's, while it shows: the shell's choice (rt.sys('frame_rate')) */
static bool s_shell_motion;                      /* the shell asked for the motion sensor (its gestures) */
#define MOTION_MIN_MS 20                          /* the shell's motion rates (rt.sys('sensors')), held to these */
#define MOTION_MAX_MS 2000
static uint32_t s_motion_ms[2] = {40, 200};      /* ms between motion events: moving, still */
typedef void (*wake_fn)(void);
static _Atomic(wake_fn) s_kernel_wake;
static void wake(void) { if (s_kernel_wake) s_kernel_wake(); }
static _Atomic(wake_fn) s_display_wake;
static void repaint(void) { if (s_display_wake) s_display_wake(); }
static jv_event_t *s_wake;
/* An event or a reply for a script, and the script task woken for it (it sleeps until its next timer). */
static bool post_event(badge_script_t *bs, const char *name, const char *args)
{
    bool accepted=badge_script_event(bs, name, args);
    if (accepted && s_wake) jv_event_set(s_wake);
    return accepted;
}

static void post_reply(badge_script_t *bs, int id, bool ok, const char *data_json)
{
    badge_script_reply(bs, id, ok, data_json);
    if (s_wake) jv_event_set(s_wake);
}

static frame_clock_t s_clock[N_VM];
static atomic_uint s_frame_due, s_frames[N_VM];
static atomic_uint s_app_budget;
static atomic_bool s_wants[N_VM];
static volatile int s_voice_level;
static atomic_bool s_voice_busy;
static int (*s_text)(uint16_t *fb, const int clip[4], int x, int y, const char *text, uint32_t rgb, int size);
static bool (*s_has)(const char *text, int size);
static char s_kept_hash[65];    /* of the app in the store: an unchanged one is not written again */
static _Atomic uint32_t s_shell_reload_at;    /* 0: none due */

/* ------------------------------------------------------------------ the screen's two layers */
static uint16_t *s_layer[N_VM];                 /* SQ x SQ each, in the display's byte order (s_pixels_mu) */
static uint16_t *s_spare;                       /* output workspace while the display borrows APP */
static int s_dirty[N_VM][SCRIPT_RECTS][4];      /* what changed in each layer: up to SCRIPT_RECTS rectangles */
static int s_ndirty[N_VM];
static atomic_int s_mode = SCRIPT_LAYERS_SHELL;
static bool s_mode_new = true;                  /* the whole square again */
static atomic_bool s_app_pending;
static atomic_bool s_app_screen;                       /* the app presented (or got a picture) and holds it */

static inline uint16_t swap16(uint16_t v) { return SCRIPT_SCREEN_SWAP ? (uint16_t)(v >> 8 | v << 8) : v; }

/* Both layers have a word-aligned origin and even stride. Swap the bytes
   within each RGB565 pixel in pairs; keep odd rectangle edges intact. */
static void copy_pixels(uint16_t *dst, const uint16_t *src, int n)
{
    if (!SCRIPT_SCREEN_SWAP) {
        memcpy(dst, src, n * sizeof *src);
        return;
    }
    if (n && ((uintptr_t)src & 2)) {
        *dst++ = swap16(*src++);
        n--;
    }
    typedef uint32_t pixel_pair_t __attribute__((__may_alias__));
    const pixel_pair_t *in = (const pixel_pair_t *)src;
    pixel_pair_t *out = (pixel_pair_t *)dst;
    for (int i = n / 2; i > 0; i--) {
        uint32_t pair = *in++;
        *out++ = ((pair & 0x00ff00ffu) << 8) | ((pair >> 8) & 0x00ff00ffu);
    }
    if (n & 1) dst[n-1] = swap16(src[n-1]);
}

static long rect_area(const int r[4]) { return (long)(r[2] - r[0]) * (r[3] - r[1]); }
static void rect_unite(int a[4], const int b[4])
{
    if (b[0] < a[0]) a[0] = b[0];
    if (b[1] < a[1]) a[1] = b[1];
    if (b[2] > a[2]) a[2] = b[2];
    if (b[3] > a[3]) a[3] = b[3];
}
/* Add r to the n rectangles in list (room for SCRIPT_RECTS + 1): rectangles that overlap or nearly touch
   join; past SCRIPT_RECTS, the pair whose union adds least. */
static void add_rect(int (*list)[4], int *n, const int r[4])
{
    if (r[0] >= r[2] || r[1] >= r[3]) return;
    memcpy(list[(*n)++], r, sizeof(int[4]));
    for (bool joined = true; joined;) {
        joined = false;
        for (int i = 0; i < *n && !joined; i++)
            for (int j = i + 1; j < *n && !joined; j++) {
                int u[4] = {list[i][0], list[i][1], list[i][2], list[i][3]};
                rect_unite(u, list[j]);
                if (rect_area(u) <= rect_area(list[i]) + rect_area(list[j]) + 1024) {
                    memcpy(list[i], u, sizeof u);
                    memcpy(list[j], list[--*n], sizeof u);
                    joined = true;
                }
            }
    }
    while (*n > SCRIPT_RECTS) {
        int bi = 0, bj = 1;
        long best = -1;
        for (int i = 0; i < *n; i++)
            for (int j = i + 1; j < *n; j++) {
                int u[4] = {list[i][0], list[i][1], list[i][2], list[i][3]};
                rect_unite(u, list[j]);
                long grow = rect_area(u) - rect_area(list[i]) - rect_area(list[j]);
                if (best < 0 || grow < best) best = grow, bi = i, bj = j;
            }
        rect_unite(list[bi], list[bj]);
        memcpy(list[bj], list[--*n], sizeof(int[4]));
    }
}

static void grow(int i, int x0, int y0, int x1, int y1)     /* s_pixels_mu held */
{
    if (i == APP) s_app_pending = true;
    int list[SCRIPT_RECTS + 1][4], n = s_ndirty[i];
    memcpy(list, s_dirty[i], sizeof s_dirty[i]);
    add_rect(list, &n, (int[4]){x0, y0, x1, y1});
    memcpy(s_dirty[i], list, sizeof s_dirty[i]);
    s_ndirty[i] = n;
}

/* s_pixels_mu held. Never overwrite a frame still in use by the LCD.
   Full redraws need no copy. A partial redraw inherits untouched pixels. */
static void writable_app(bool whole)
{
    if (!s_spare) return;
    if (!whole) memcpy(s_spare, s_layer[APP], SQ * SQ * sizeof *s_spare);
    s_layer[APP] = s_spare;
    s_spare = NULL;
}

static void put(int i, const uint16_t *fb, int x0, int y0, int x1, int y1)
{
    if (!s_pixels_mu) return;
    jv_lock(s_pixels_mu);
    if (!s_layer[i]) { jv_unlock(s_pixels_mu); return; }
    if (i == APP) writable_app(x0 == 0 && y0 == 0 && x1 == SQ && y1 == SQ);
    if (x0 == 0 && x1 == SQ)
        copy_pixels(s_layer[i] + y0 * SQ, fb + y0 * SQ, (y1-y0) * SQ);
    else for (int r = y0; r < y1; r++)
        copy_pixels(s_layer[i] + r * SQ + x0, fb + r * SQ + x0, x1-x0);
    grow(i, x0, y0, x1, y1);
    jv_unlock(s_pixels_mu);
}

void script_layers(int mode)
{
    if (!s_pixels_mu || mode < SCRIPT_LAYERS_SHELL || mode > SCRIPT_LAYERS_APP_OVER) return;
    jv_lock(s_pixels_mu);
    bool changed = mode != s_mode;
    if (changed) {
        s_mode = mode;
        s_mode_new = true;
    }
    jv_unlock(s_pixels_mu);
    if (changed) { repaint(); wake(); }
}

int script_layers_now(void) { return s_mode; }

/* Slide the live shell over the live app. Only the previous shell pixels
   (a face, card or keyed overlay) need a snapshot. Never copy the app. */
static atomic_bool s_panel;
static atomic_int s_offset;
static int s_under_mode;
static uint16_t *s_under;

static void panel_position(bool active, int offset)
{
    if (!s_pixels_mu || !s_layer[SHELL]) return;
    if (offset < -SQ) offset = -SQ;
    if (offset > SQ) offset = SQ;
    jv_lock(s_pixels_mu);
    if (active && !s_panel) {
        s_under_mode = s_mode;
        if (s_mode != SCRIPT_LAYERS_APP) {
            if (!s_under) s_under = jv_alloc_big(SQ * SQ * sizeof *s_under);
            if (s_under) memcpy(s_under, s_layer[SHELL], SQ * SQ * sizeof *s_under);
            else s_under_mode = SCRIPT_LAYERS_APP;
        }
    }
    if (!active && s_panel) {
        if (s_under_mode != SCRIPT_LAYERS_APP)
            memcpy(s_layer[SHELL], s_under, SQ * SQ * sizeof *s_under);
        s_mode = s_under_mode;
    }
    if (s_panel != active || s_offset != offset) s_mode_new = true;
    s_panel = active;
    s_offset = offset;
    jv_unlock(s_pixels_mu);
    repaint();
    wake();
}

/* s_pixels_mu held. Used by LCD composition and non-consuming USB snapshots. */
static void compose_rect(uint16_t *o, int mode, int shift, int x0, int y0, int x1, int y1)
{
    const uint16_t key = swap16(KEY_565);
    for (int y = y0; y < y1; y++) {
        int row = y - shift;
        bool under = row < 0 || row >= SQ;
        int how = under ? s_under_mode : mode;
        const uint16_t *ap = s_layer[APP] + y * SQ;
        const uint16_t *sh = how == SCRIPT_LAYERS_APP ? ap :
                             under ? s_under + y * SQ : s_layer[SHELL] + row * SQ;
        if (how == SCRIPT_LAYERS_APP_OVER) {
            for (int x = x0; x < x1; x++) *o++ = sh[x] == key ? ap[x] : sh[x];
        } else {
            memcpy(o, sh + x0, (x1 - x0) * sizeof *o);
            o += x1 - x0;
        }
    }
}

bool script_screen_snapshot(uint16_t *out)
{
    if (!out || !s_pixels_mu) return false;
    jv_lock(s_pixels_mu);
    bool ready = s_layer[SHELL] && s_layer[APP];
    if (ready) compose_rect(out, s_panel ? SCRIPT_LAYERS_SHELL : s_mode, s_offset, 0, 0, SQ, SQ);
    jv_unlock(s_pixels_mu);
    return ready;
}

int script_compose(uint16_t **out, int rects[SCRIPT_RECTS][4])
{
    if (!s_pixels_mu) return 0;
    jv_lock(s_pixels_mu);
    if (!s_layer[SHELL] || !s_layer[APP]) { jv_unlock(s_pixels_mu); return 0; }
    int mode = s_mode, shift = s_offset;
    if (s_panel) mode = SCRIPT_LAYERS_SHELL;
    bool use[N_VM] = {mode != SCRIPT_LAYERS_APP,
                      mode != SCRIPT_LAYERS_SHELL || (shift && s_under_mode != SCRIPT_LAYERS_SHELL)};
    int list[SCRIPT_RECTS + 1][4], n = 0;
    if (s_mode_new || shift) {                      /* a new arrangement, or a panel sliding: all of it */
        add_rect(list, &n, (int[4]){0, 0, SQ, SQ});
        s_mode_new = false;
    }
    for (int i = 0; i < N_VM; i++) {
        if (!use[i]) continue;                      /* (a hidden one: drawn whole when shown) */
        for (int k = 0; k < s_ndirty[i]; k++) add_rect(list, &n, s_dirty[i][k]);
        s_ndirty[i] = 0;
    }
    /* They go into *out one after another: overlapping ones could add up to more than the screen. */
    long total = 0;
    for (int k = 0; k < n; k++) total += rect_area(list[k]);
    if (total > (long)SQ * SQ) {
        for (int k = 1; k < n; k++) rect_unite(list[0], list[k]);
        n = 1;
    }
    if (n == 1 && mode == SCRIPT_LAYERS_APP && !shift && rect_area(list[0]) == (long)SQ * SQ) {
        s_spare = *out;                             /* the app's whole layer is the frame: no copy */
        *out = s_layer[APP];
    } else {
        uint16_t *o = *out;
        for (int k = 0; k < n; k++) {
            compose_rect(o, mode, shift, list[k][0], list[k][1], list[k][2], list[k][3]);
            o += rect_area(list[k]);
        }
    }
    memcpy(rects, list, (size_t)n * sizeof(int[4]));
    bool consumed = use[APP] && atomic_exchange(&s_app_pending, false);
    jv_unlock(s_pixels_mu);
    if (consumed) wake();
    return n;
}

void script_transfer_done(uint16_t **out)
{
    jv_lock(s_pixels_mu);
    /* If the app wrote in the meantime it took the spare. The outgoing
       frame then becomes the next workspace. Otherwise return the spare. */
    if (s_spare) *out = s_spare;
    s_spare = NULL;
    jv_unlock(s_pixels_mu);
}

void script_safe_present(const uint16_t *fb, int x0, int y0, int x1, int y1) { put(SHELL, fb, x0, y0, x1, y1); repaint(); }

bool script_app_screen(void) { return s_app_screen; }

/* ------------------------------------------------------------------ remembered events */
/* The last state of what a script needs from its start (events come only on changes): each name,
   and which of the two get it again when they (re)start. */
static const struct { const char *name; bool to[N_VM]; } STICKY[] = {
    {KABI_EVENT_LINK, {true, true}},   {KABI_EVENT_PHASE, {true, true}},
    {KABI_EVENT_APP_SHOW, {true, false}},
};
#define N_STICKY (int)(sizeof STICKY / sizeof STICKY[0])
static char *s_sticky[N_STICKY];

static void remember(const char *event, const char *args)
{
    if (!strcmp(event,KABI_EVENT_LINK) && (!args || !strstr(args,"\"online\""))) s_voice_busy=false;
    if (!strcmp(event,KABI_EVENT_PHASE)) s_voice_busy=strcmp(args ? args : "", "[\"idle\"]")!=0;
    if (!strcmp(event,KABI_EVENT_VOICE_WAKE) && args && !strcmp(args,"[true]")) s_voice_busy=true;
    for (int i = 0; i < N_STICKY; i++) {
        if (strcmp(event, STICKY[i].name)) continue;
        char *copy = args ? strdup(args) : NULL;
        jv_lock(s_qmu);
        free(s_sticky[i]);
        s_sticky[i] = copy;
        jv_unlock(s_qmu);
    }
}

static bool to_shell(const char *event, const char *args)
{
    if (s_hooks.shell_event) s_hooks.shell_event(event, args);
    return s_vm[SHELL].bs && post_event(s_vm[SHELL].bs, event, args);
}

static void send_to(int vm, const char *event, const char *args)
{
    remember(event, args);
    if (vm == SHELL) to_shell(event, args);
    else if (s_vm[vm].bs) post_event(s_vm[vm].bs, event, args);
}

void script_event(const char *event, const char *args_json)
{
    remember(event, args_json);
    to_shell(event, args_json);
    if (s_vm[APP].bs) post_event(s_vm[APP].bs, event, args_json);
}
void script_shell_event(const char *event, const char *args_json) { send_to(SHELL, event, args_json); }
void script_app_event(const char *event, const char *args_json) { send_to(APP, event, args_json); }

/* ------------------------------------------------------------------ what the app holds, for the shell */
static struct { bool running, screen, touch, frames; int canvas; } s_told;
static bool s_told_once;
static atomic_bool app_vm_loaded;

static void tell_app_state(void)           /* the script task, after anything that may change it */
{
    badge_script_t *a = s_vm[APP].bs;
    bool running = a && badge_script_running(a), screen = s_app_screen;
    app_vm_loaded = running;
    bool touch = a && badge_script_reads_touch(a), frames = a && badge_script_wants_frames(a);
    int at = SQ_AT, canvas = 240;
    if (a) badge_script_canvas(a, &at, &canvas);
    if (s_told_once && running == s_told.running && screen == s_told.screen && touch == s_told.touch &&
        frames == s_told.frames && canvas == s_told.canvas)
        return;
    s_told.running = running, s_told.screen = screen, s_told.touch = touch, s_told.frames = frames;
    s_told.canvas = canvas;
    char args[128];
    snprintf(args, sizeof args, "[{\"running\":%s,\"screen\":%s,\"touch\":%s,\"frames\":%s,\"canvas\":%d}]",
             running ? "true" : "false", screen ? "true" : "false", touch ? "true" : "false", frames ? "true" : "false",
             canvas);
    /* Retry next tick if a burst filled the queue. */
    s_told_once = to_shell(KABI_EVENT_APP, args);
}

/* ------------------------------------------------------------------ the runtimes' hooks */
static int vm_of(void *u) { return (vm_t *)u == &s_vm[SHELL] ? SHELL : APP; }
static uint32_t h_now(void *u) { return jv_now_ms(); }
static uint32_t h_now_us(void *u) { return jv_now_us(); }
static void h_log(const char *line, void *u) { jv_log("%s", line); }
static void h_lock(void *u) { jv_lock(s_qmu); }
static void h_unlock(void *u) { jv_unlock(s_qmu); }

static void h_present(const uint16_t *fb, const int (*rects)[4], int n, void *u)
{
    int vm = vm_of(u);
    for (int i = 0; i < n; i++) put(vm, fb, rects[i][0], rects[i][1], rects[i][2], rects[i][3]);
    if (vm == APP) s_app_screen = true;
    if (vm != APP || !s_panel || s_offset) repaint();
}

static void h_release(void *u)
{
    if (vm_of(u) == APP) s_app_screen = false;
}

/* Jarvis trying an app on: a new app, an edit, the saved app, or a Kept app's update. */
static bool trial_name(const char *name)
{
    return !strncmp(name, "new@", 4) || !strncmp(name, "edit@", 5) || !strncmp(name, "save@", 5) || !strcmp(name, "update");
}
static bool h_trial(void *u) { (void)u; return true; }

/* Owned by the script task under s_mu. Preview VMs must never acquire
   the sensor or consume a debug pose intended for the live application. */
static struct {
    bool requested, simulated;
    uint32_t reads, missing, injected, until;
    pose_state_t last, test;
} app_motion;

static void release_motion(void)
{
    if (app_motion.requested && s_hooks.sensors) s_hooks.sensors(1,false,false);
    memset(&app_motion,0,sizeof app_motion);
}

static bool h_imu(float v[10], void *u)
{
    bool app = u == &s_vm[APP];
    if (app && !app_motion.requested) {
        app_motion.requested = true;
        if (s_hooks.sensors) s_hooks.sensors(1,true,false);
    }
    pose_state_t st;
    bool injected = app && app_motion.until && (int32_t)(app_motion.until-jv_now_ms())>0;
    if (injected) {
        st=app_motion.test;
        st.at_ms=jv_now_ms();
        app_motion.injected++;
    } else {
        if (app) app_motion.until=0;
        if (!pose_get(&st)) {
            if (app) app_motion.missing++;
            return false;
        }
    }
    if (app) {
        app_motion.reads++;
        app_motion.last=st;
        app_motion.simulated=injected;
    }
    v[0] = st.pitch, v[1] = st.roll, v[2] = st.yaw;
    for (int i = 0; i < 3; i++) v[3 + i] = st.gyro[i], v[6 + i] = st.accel[i];
    v[9] = st.still;
    return true;
}

static int h_text(uint16_t *fb, const int clip[4], int x, int y, const char *text, uint32_t rgb, int size, void *u)
{
    return s_text ? s_text(fb, clip, x, y, text, rgb, size) : 0;
}

static bool h_has(const char *text, int size, void *u)
{
    return !s_has || s_has(text, size);
}

/* The app's show(text) is a wish for the shell, which draws the line. */
static void h_show(const char *text, int ms, uint32_t rgb, void *u)
{
    if (vm_of(u) != APP) return;
    cJSON *a = cJSON_CreateArray();
    cJSON_AddItemToArray(a, text ? cJSON_CreateString(text) : cJSON_CreateNull());
    cJSON_AddItemToArray(a, cJSON_CreateNumber(ms));
    cJSON_AddItemToArray(a, cJSON_CreateNumber(rgb));
    char *s = cJSON_PrintUnformatted(a);
    cJSON_Delete(a);
    if (s) send_to(SHELL, KABI_EVENT_APP_SHOW, s);
    free(s);
}

static atomic_int local_app, generated_app;
static atomic_bool remote_active, remote_paused;
static atomic_uint taps_queued, taps_rejected;
static jv_mutex_t *app_switch;
static bool launch_slot(int index);
static const char *try_version(int slot, const char *code);
static const char *check_version(const char *code);
static void version_launched(int slot);
static bool stop_app(void);
static int active_slot(void)
{
    int local = local_app;
    return local ? local : generated_app ? generated_app : remote_active ? APP_SAVED_SLOT : 0;
}
static bool saved_paused(void) { return remote_paused; }
static void activity(const char *code, const char *note);

static bool h_send(const char *name, const char *data_json, void *u)
{
    if (vm_of(u) == APP && local_app) return false;
    return s_client && jv_client_event(s_client, name, data_json);
}

static bool h_call(int id, const char *op, const char *args, void *u)
{
    if (vm_of(u) == APP && local_app) return false;
    return s_client && jv_client_script_call(s_client, vm_of(u) == SHELL ? id + SHELL_CALL_BASE : id, op, args);
}

static void h_error(const char *message, void *u)
{
    if (vm_of(u) == APP && local_app) return;
    if (!s_client) return;
    cJSON *j = cJSON_CreateString(message);               /* badge_script gives valid UTF-8 */
    char *text = j ? cJSON_PrintUnformatted(j) : NULL;
    cJSON_Delete(j);
    if (text) jv_client_event(s_client, vm_of(u) == SHELL ? "shell_error" : "script_error", text);
    free(text);
}

static bool h_sound(const char *notes, void *u)
{
    bool ok = s_hooks.sound && s_hooks.sound(notes);
    if (ok) wake();                               /* (the kernel feeds a melody to the speaker) */
    return ok;
}
static int user_light = 60, current_light = 60;   /* the shell's level; now's (an app may set its own) */
static void h_brightness(int pct, void *u)
{
    current_light = pct < 0 ? user_light : pct;
    if (s_hooks.brightness) s_hooks.brightness(current_light);
}
int script_light(void) { return current_light; }
static int h_mic_level(void *u) { return s_hooks.mic_level ? s_hooks.mic_level() : -1; }
static int h_voice_level(void *u) { return s_voice_level; }
static int h_battery(void *u) { return s_hooks.battery ? s_hooks.battery() : -1; }
static int h_store_get(const char *key, char *out, size_t cap, void *u)
{
    return vm_of(u) == APP ? app_state_get(key, out, cap) : app_state_shell_get(key, out, cap);
}
static int h_store_set(const char *key, const char *value, size_t len, void *u)
{
    return vm_of(u) == APP ? app_state_set(key, value, len) : app_state_shell_set(key, value, len);
}
void script_voice_level(int level) { s_voice_level = level; }

/* ------------------------------------------------------------------ the shell's sys() */
static volatile bool s_finger_now, s_key_now;
void script_input_now(bool finger, bool key) { s_finger_now = finger, s_key_now = key; }

#define N_ACTIONS 4
static const char *s_actions[N_ACTIONS];

static void act(const char *what)
{
    jv_lock(s_qmu);
    for (int i = 0; i < N_ACTIONS; i++) {
        if (!s_actions[i]) {
            s_actions[i] = what;
            break;
        }
    }
    jv_unlock(s_qmu);
    wake();
}

const char *script_take_action(void)
{
#ifndef ESP_PLATFORM
    app_catalog_flush();
#endif
    if (!s_qmu) return NULL;
    jv_lock(s_qmu);
    const char *a = s_actions[0];
    if (a) {
        memmove(s_actions, s_actions + 1, (N_ACTIONS - 1) * sizeof s_actions[0]);
        s_actions[N_ACTIONS - 1] = NULL;
    }
    jv_unlock(s_qmu);
    return a;
}

static char *json_dup(const char *s) { return s ? strdup(s) : NULL; }

static char *h_sys(const char *op, const char *args_json, void *u)
{
    cJSON *a = cJSON_Parse(args_json);
    const cJSON *a0 = cJSON_GetArrayItem(a, 0), *a1 = cJSON_GetArrayItem(a, 1), *a2 = cJSON_GetArrayItem(a, 2),
                *a3 = cJSON_GetArrayItem(a, 3), *a4 = cJSON_GetArrayItem(a, 4);
    char *out = NULL;
    badge_script_t *app = s_vm[APP].bs;
    if (!strcmp(op, "catalog")) {
        if (cJSON_IsString(a0)) out = app_catalog_op(a0->valuestring, cJSON_IsNumber(a1) ? a1->valueint : 0,
                                                cJSON_IsBool(a2) ? cJSON_IsTrue(a2) : cJSON_IsNumber(a2) ? a2->valueint : -1,
                                                cJSON_GetStringValue(a3), cJSON_GetStringValue(a4));
    } else if (!strcmp(op, "voice_replies")) {
        if (s_hooks.voice_replies) {
            int enabled=s_hooks.voice_replies(cJSON_IsBool(a0) ? cJSON_IsTrue(a0) : -1);
            out=json_dup(enabled ? "true" : "false");
        }
    } else if (!strcmp(op, "wake_word")) {
        out = json_dup(s_hooks.wake_ready && s_hooks.wake_ready() ? "true" : "false");
    } else if (!strcmp(op, "talk")) {
        if (s_hooks.talk) s_hooks.talk(cJSON_IsTrue(a0));
    } else if (!strcmp(op, "layers")) {
        static const char *const MODES[] = {"shell", "app", "app+shell"};
        for (int i = 0; i < 3; i++)
            if (cJSON_IsString(a0) && !strcmp(a0->valuestring, MODES[i])) script_layers(i);
    } else if (!strcmp(op, "panel")) {
        panel_position(cJSON_IsNumber(a0), cJSON_IsNumber(a0) ? a0->valueint : 0);
    } else if (!strcmp(op, "retry")) {
        bool ok = s_client && (!s_hooks.wifi_retry || s_hooks.wifi_retry());
        if (ok) jv_client_retry(s_client);
        out = json_dup(ok ? "true" : "false");
    } else if (!strcmp(op, "volume") && s_hooks.volume) {
        int pct = cJSON_IsNumber(a0) && a0->valueint >= 0 && a0->valueint <= 100 ? a0->valueint : -1;
        char value[16];
        snprintf(value, sizeof value, "%d", s_hooks.volume(pct));
        out = strdup(value);
    } else if (!strcmp(op, "wifi_edit") && cJSON_IsString(a0) && cJSON_IsString(a1)) {
        bool ok = s_hooks.wifi_edit && s_hooks.wifi_edit(a0->valuestring, a1->valuestring);
        out = json_dup(ok ? "true" : "false");
    } else if (!strcmp(op, "backlight")) {
        if (cJSON_IsNumber(a0) && a0->valueint >= 0 && a0->valueint <= 100) {
            if (a0->valueint) user_light = a0->valueint;
            h_brightness(a0->valueint, NULL);
        }
        char level[16];
        snprintf(level, sizeof level, "%d", current_light);
        out = strdup(level);
    } else if (!strcmp(op, "home")) {
        act("home");
    } else if (!strcmp(op, "power")) {
        if (cJSON_IsString(a0) && !strcmp(a0->valuestring, "off")) act("off");
        else if (cJSON_IsString(a0) && !strcmp(a0->valuestring, "sleep")) act("sleep");
    } else if (!strcmp(op, "forget")) {
        if (s_hooks.forget) s_hooks.forget();
    } else if (!strcmp(op, "gesture") && cJSON_IsString(a0)) {
        char ev[40];
        snprintf(ev, sizeof ev, "[\"%.24s\"]", a0->valuestring);
        if (app) post_event(app, KABI_EVENT_GESTURE, ev);
        if (s_hooks.gesture) s_hooks.gesture(a0->valuestring);
    } else if (!strcmp(op, "wifi")) {
        static char buf[2048];                       /* (the script task only) */
        snprintf(buf, sizeof buf, "{}");
        if (s_hooks.wifi_state && !s_hooks.wifi_state(buf, sizeof buf)) snprintf(buf, sizeof buf, "{}");
        out = json_dup(buf);
    } else if (!strcmp(op, "wifi_setup")) {
        if (s_hooks.wifi_setup) s_hooks.wifi_setup(cJSON_IsTrue(a0));
    } else if (!strcmp(op, "wifi_scan")) {
        if (s_hooks.wifi_scan) s_hooks.wifi_scan();
    } else if (!strcmp(op, "wifi_join") && cJSON_IsString(a0)) {
        bool ok = s_hooks.wifi_join && s_hooks.wifi_join(a0->valuestring, cJSON_IsString(a1) ? a1->valuestring : "");
        out = json_dup(ok ? "true" : "false");
    } else if (!strcmp(op, "wifi_forget") && cJSON_IsString(a0)) {
        bool ok = s_hooks.wifi_forget && s_hooks.wifi_forget(a0->valuestring);
        out = json_dup(ok ? "true" : "false");
    } else if (!strcmp(op, "jarvis_host") && cJSON_IsString(a0)) {
        bool ok = s_hooks.jarvis_host && s_hooks.jarvis_host(a0->valuestring);
        out = json_dup(ok ? "true" : "false");
    } else if (!strcmp(op, "frame_rate") && cJSON_IsNumber(a0)) {
        int fps = a0->valueint;
        s_shell_fps = fps < 0 ? 0 : fps > 60 ? 60 : fps;
        if (cJSON_IsNumber(a1)) s_app_fps = a1->valueint < 0 ? 0 : a1->valueint > 60 ? 60 : a1->valueint;
        wake();
    } else if (!strcmp(op, "sensors")) {              /* what the shell needs now (the app's imu: its own) */
        s_shell_motion = cJSON_IsTrue(a0);
        const cJSON *rates[2] = {a2, a3};                /* (moving ms, still ms): optional */
        for (int i = 0; i < 2; i++)
            if (cJSON_IsNumber(rates[i]))
                s_motion_ms[i] = rates[i]->valueint < MOTION_MIN_MS ? MOTION_MIN_MS :
                                 rates[i]->valueint > MOTION_MAX_MS ? MOTION_MAX_MS : (uint32_t)rates[i]->valueint;
        if (s_hooks.sensors) s_hooks.sensors(0, s_shell_motion, cJSON_IsTrue(a1));
    } else if (!strcmp(op, "input")) {               /* is the finger / the key down now */
        char buf[48];
        snprintf(buf, sizeof buf, "{\"finger\":%s,\"key\":%s}", s_finger_now ? "true" : "false", s_key_now ? "true" : "false");
        out = json_dup(buf);
    } else if (!strcmp(op, "app")) {
        char buf[220];
        int at = SQ_AT, size = 240;
        if (app) badge_script_canvas(app, &at, &size);
        snprintf(buf, sizeof buf, "{\"running\":%s,\"screen\":%s,\"touch\":%s,\"frames\":%s,\"canvas\":%d,\"name\":\"%.24s\"}",
                 app && badge_script_running(app) ? "true" : "false", s_app_screen ? "true" : "false",
                 app && badge_script_reads_touch(app) ? "true" : "false",
                 app && badge_script_wants_frames(app) ? "true" : "false", size, app ? badge_script_name(app) : "");
        out = json_dup(buf);
    } else if (!strcmp(op, "app_touch")) {            /* the finger on the app's square, now */
        if (app) badge_script_touch(app, cJSON_IsTrue(a0), a1 ? a1->valueint : 0, a2 ? a2->valueint : 0, jv_now_ms(),
                                    cJSON_IsTrue(cJSON_GetArrayItem(a, 3)));
    } else if (!strcmp(op, "app_tap") && cJSON_IsString(a0)) {
        if (app) {
            int at=SQ_AT, size=240;
            badge_script_canvas(app,&at,&size);
            bool second=!strcmp(a0->valuestring,"double_tap");
            if (badge_script_tap(app,second,(a1 ? a1->valueint : 0)+SQ_AT-at,
                                 (a2 ? a2->valueint : 0)+SQ_AT-at)) {
                taps_queued++;
                if (s_wake) jv_event_set(s_wake);
            } else taps_rejected++;
        }
    }
    cJSON_Delete(a);
    return out;
}

/* ------------------------------------------------------------------ the libraries */
/* Jarvis keeps them on the badge (use(); the shell is one): read from flash at start and when one
   comes, both on tasks with internal-RAM stacks; the script task only reads these copies (s_files_mu). */
#define MAX_FILES KABI_LIMIT_FILES
#define MAX_FILE KABI_LIMIT_FILE_BYTES
static struct {
    char name[JV_FILE_NAME_MAX + 1];
    char *data;                     /* PSRAM, NUL after it */
    size_t len;
    char hash[65];
} s_files[MAX_FILES];

static int ui_list(char names[][JV_FILE_NAME_MAX + 1]);

static void tell_files(void)        /* the effective code: the UI release, then synced libraries */
{
    if (!s_client) return;
    cJSON *files=cJSON_CreateObject();
    jv_lock(s_files_mu);
    for (int i=0;i<MAX_FILES;i++) if (s_files[i].data)
        cJSON_AddStringToObject(files,s_files[i].name,s_files[i].hash);
    jv_unlock(s_files_mu);
    char names[UI_FILES][JV_FILE_NAME_MAX + 1];
    for (int i=0, n=ui_list(names);i<n;i++) {
        char hash[65];
        if (script_managed_file(names[i],hash,NULL)) {
            cJSON_DeleteItemFromObject(files,names[i]);
            cJSON_AddStringToObject(files,names[i],hash);
        }
    }
    char *manifest=cJSON_PrintUnformatted(files);
    cJSON_Delete(files);
    if (manifest) { jv_client_files(s_client,manifest); free(manifest); }
}

static bool hold_file(const char *name, const char *data, size_t len, bool save)   /* len 0: drop it */
{
    char *copy = NULL;
    if (len) {
        copy = jv_alloc_big(len + 1);
        if (!copy) return false;
        memcpy(copy, data, len);
        copy[len] = 0;
    }
    jv_lock(s_files_mu);
    int at = -1, free_at = -1;
    for (int i = 0; i < MAX_FILES; i++) {
        if (s_files[i].data && !strcmp(s_files[i].name, name)) at = i;
        if (!s_files[i].data && free_at < 0) free_at = i;
    }
    if (at>=0 && s_files[at].len==len && (!len || !memcmp(s_files[at].data,data,len))) {
        jv_unlock(s_files_mu); free(copy); return true;
    }
    if (at < 0) at = len ? free_at : -1;
    bool ok = at >= 0 || !len;
    /* The serialized storage worker is the sole library writer after startup. Never block
       preview readers while flash is busy. Publish only committed data. */
    if (ok && save) {
        jv_unlock(s_files_mu);
        ok = jv_file_save(name,data,len);
        jv_lock(s_files_mu);
    }
    if (ok && at >= 0) {
        free(s_files[at].data);
        s_files[at].data = copy;
        s_files[at].len = len;
        snprintf(s_files[at].name, sizeof s_files[at].name, "%s", name);
        if (len) jv_sha256_text(data, len, s_files[at].hash);
        copy = NULL;
    }
    jv_unlock(s_files_mu);
    free(copy);
    return ok;
}

static char *copy_library(const char *data, size_t size, size_t *len)
{
    char *out = jv_alloc_big(size + 1);
    if (out) {
        memcpy(out, data, size + 1);
        *len = size;
    }
    return out;
}

/* The system UI: the installed USB release (only a complete one: never a stale, individually synced
   library), or, with none, the firmware's offline copy: the system UI it was built with (abi/kernel.toml
   system_ui, marked system) and the app libraries Jarvis syncs (offline fallbacks). A release names its
   own libraries; s_files_mu guards it. */
static system_ui_t ui;
static atomic_bool ui_ready;
static const struct { const char *name, *code; bool system; } bundled[] = {
#include "offline_libraries.inc"
};
enum { BUNDLED = sizeof bundled / sizeof bundled[0] };

static int bundled_index(const char *name)
{
    for (int i = 0; i < BUNDLED; ++i)
        if (!strcmp(name, bundled[i].name)) return i;
    return -1;
}

/* The offline copy of `name`; any: a system one too (only while no release is installed: a release
   that dropped a library drops it). */
static char *bundled_library(const char *name, size_t *len, bool any)
{
    int i = bundled_index(name);
    if (i < 0 || (!any && bundled[i].system)) return NULL;
    return copy_library(bundled[i].code, strlen(bundled[i].code), len);
}

static bool ui_system_locked(const char *name)
{
    if (ui.data) return ui_find(&ui, name) >= 0;
    int i = bundled_index(name);
    return i >= 0 && bundled[i].system;
}

static bool ui_system(const char *name)            /* `name` is a system UI library */
{
    jv_lock(s_files_mu);
    bool system = ui_system_locked(name);
    jv_unlock(s_files_mu);
    return system;
}

static int ui_list(char names[][JV_FILE_NAME_MAX + 1])   /* the system UI's names (copies), at most UI_FILES */
{
    int n = 0;
    jv_lock(s_files_mu);
    if (ui.data) {
        for (int i = 0; i < ui.count; i++) snprintf(names[n++], JV_FILE_NAME_MAX + 1, "%s", ui.name[i]);
    } else {
        for (int i = 0; i < BUNDLED && n < UI_FILES; i++)
            if (bundled[i].system) snprintf(names[n++], JV_FILE_NAME_MAX + 1, "%s", bundled[i].name);
    }
    jv_unlock(s_files_mu);
    return n;
}

static char *h_lib(const char *name, size_t *len, bool *system, void *u)
{
    (void)u;
    char *out = NULL;
    jv_lock(s_files_mu);
    bool release = ui.data != NULL;
    int at = release ? ui_find(&ui, name) : -1;
    *system = ui_system_locked(name);
    if (at >= 0) {
        out = copy_library(ui.code[at], strlen(ui.code[at]), len);
    } else if (!*system) {
        for (int i = 0; i < MAX_FILES; ++i) {
            if (!s_files[i].data || strcmp(s_files[i].name, name)) continue;
            out = copy_library(s_files[i].data, s_files[i].len, len);
            break;
        }
    }
    jv_unlock(s_files_mu);
    if (!out && at < 0) out = bundled_library(name, len, !release);
    return out;
}

bool script_managed_file(const char *name, char hash[65], void *user)
{
    (void)user;
    if (!ui_system(name)) return false;
    if (!hash) return true; /* hello already includes the hashes published by tell_files() */
    size_t len=0; bool system; char *code=h_lib(name,&len,&system,NULL);
    hash[0]=0;
    if (code) { jv_sha256_text(code,len,hash); free(code); }
    return true; /* Protected even if allocation failed; never overwrite it. */
}

/* The preview sandbox: the app's first scene, captured whole. */
typedef struct { uint16_t *screen; bool drawn; } snapshot_t;

static void snapshot(const uint16_t *fb, const int (*rects)[4], int n, void *u)
{
    snapshot_t *snap = u;
    (void)rects, (void)n;
    memcpy(snap->screen, fb, SQ * SQ * sizeof *fb);
    snap->drawn = true;
}

static bool preview(const char *code, uint16_t *screen)
{
    snapshot_t snap = {.screen = screen};
    badge_script_host_t h = {.now_ms = h_now, .now_us = h_now_us, .lib = h_lib, .log = h_log,
        .present = snapshot, .text = h_text, .has = h_has, .imu = h_imu, .user = &snap,
        .realloc = jv_realloc_slow, .mem_limit = APP_MEMORY,
        .step_limit = BADGE_SCRIPT_PREVIEW_STEPS, .frame_step_limit = FRAME_STEPS};
    badge_script_t *vm = badge_script_new(&h);
    if (!vm) return false;
    if (!badge_script_load(vm, "preview", code)) {
        badge_script_tick(vm);
        badge_script_frame(vm);
    }
    badge_script_free(vm);
    return snap.drawn;
}

/* A tile icon is ready: the shell draws its tiles again. */
static void icon_ready(void) { script_shell_event(KABI_EVENT_ICONS, NULL); }

/* The shell's host images: "icon:<slot>" (a tile icon, its round corners masked) and "preview" (the
   last app preview shown: its 240 x 240 square). */
static uint32_t h_image(const char *key, uint16_t *fb, const int clip[4], int x, int y, int w, int h, void *u)
{
    (void)u;
    const uint16_t *pixels = NULL;
    uint32_t rev = 0;
    int slot = 0, at = 0, size = w;
    int index = 0;
    if (sscanf(key, "icon:%d", &index) == 1 && (slot = app_catalog_slot(index))) {
        rev = app_preview_icon(slot, app_catalog_source(slot), &pixels);
        size = ICON;
    } else if (!strcmp(key, "preview")) {
        rev = app_preview_screen(&pixels);
        at = SQ_AT, size = SQ;
    }
    if (!rev || !fb) return rev;
    for (int r = clip[1]; r < clip[3]; r++)
        for (int c = clip[0]; c < clip[2]; c++) {
            int px = c - x, py = r - y;
            if (px >= w || py >= h || px + at >= size || py + at >= size || (slot && !icon_pixel(px, py, false)))
                continue;                          /* (never past the image: a node may be larger) */
            fb[r * SQ + c] = pixels[(py + at) * size + px + at];
        }
    return rev;
}

const char *script_on_file(const char *name, const char *data, size_t len, void *user)
{
    if (ui_system(name)) return NULL;
    if (len > MAX_FILE) return "the library is larger than the badge keeps";
    if (!hold_file(name,data,len,true)) return "Could not save library. Check badge storage.";
    tell_files();
    /* Managed UI dependencies update only through the package installer; app libraries never restart
       the shell. */
    return NULL;
}

/* ------------------------------------------------------------------ the script task */
static void replay(int vm)              /* where things stand, to one that just started */
{
    char *now[N_STICKY];
    jv_lock(s_qmu);
    for (int i = 0; i < N_STICKY; i++) now[i] = STICKY[i].to[vm] && s_sticky[i] ? strdup(s_sticky[i]) : NULL;
    jv_unlock(s_qmu);
    for (int i = 0; i < N_STICKY; i++) {
        if (now[i]) post_event(s_vm[vm].bs, STICKY[i].name, now[i]);
        free(now[i]);
    }
}

static void no_present(const uint16_t *fb, const int (*rects)[4], int n, void *u) { (void)fb, (void)rects, (void)n, (void)u; }

/* The check (badge_scripts/lib/check.lua) in a sandbox of its own, freed after: the app then starts
   fresh, without the check's memory or anything it touched. NULL, or the flaw (a static buffer). */
static const char *check_trial(const char *code)
{
    static char flaw[256];
    badge_script_host_t h = {.now_ms = h_now, .now_us = h_now_us, .lib = h_lib, .log = h_log, .present = no_present,
        .text = h_text, .has = h_has, .imu = h_imu, .store_get = h_store_get, .trial = h_trial,
        .realloc = jv_realloc_slow, .mem_limit = APP_MEMORY, .step_limit = BADGE_SCRIPT_STEP_LIMIT,
        .frame_step_limit = FRAME_STEPS};
    badge_script_t *vm = badge_script_new(&h);
    if (!vm) return "No memory to check this app.";
    const char *e = badge_script_load(vm, "check", code);
    if (e) snprintf(flaw, sizeof flaw, "%s", e);
    badge_script_free(vm);
    return e ? flaw : NULL;
}

static const char *load_here(int vm, const char *name, const char *code)   /* s_mu held */
{
    if (vm == APP) {
        if (s_client) jv_client_script_loading(s_client);
        s_app_budget = 0;
        release_motion();
        app_state_activate();      /* the old app's store is retired before the new one runs */
    }
    badge_script_t *bs = s_vm[vm].bs;
    if (vm == SHELL && s_panel) panel_position(false, 0);
    const char *err = vm == APP && code && *code && trial_name(name) ? check_trial(code) : NULL;
    if (err) return err;                           /* (the app on screen goes on as it was) */
    err = badge_script_load(bs, name, code);
    if (vm == APP) {
        jv_script_running(!local_app && badge_script_running(bs));
        if (!badge_script_running(bs)) s_app_screen = false;
        if (!badge_script_running(bs)) release_motion();
    }
    if (!err && badge_script_running(bs)) {
        replay(vm);
        if (vm == APP) {
            /* start and replay are queued. Validate them and the initial
               drawing even when a panel hides the app's regular frames. */
            badge_script_tick(bs);
            if (!badge_script_error(bs) && badge_script_wants_frames(bs))
                badge_script_frame(bs);
            err = badge_script_error(bs);
        }
        if (vm == SHELL) s_told_once = false;      /* and what the app holds */
    }
    if (vm == SHELL && !badge_script_running(bs)) script_layers(s_app_screen ? SCRIPT_LAYERS_APP : SCRIPT_LAYERS_SHELL);
    tell_app_state();
    return err;
}

static bool shell_from_file(void)       /* s_mu held, script task */
{
    size_t n = 0;
    s_shell_fps = 30;
    s_app_fps = 60;
    app_preview_reset();
    bool system;
    char *code = h_lib("shell", &n, &system, NULL);
    const char *err = load_here(SHELL, "shell", code ? code : "");
    if (err) jv_log("script: the shell does not run (%s)", err);
    free(code);
    return !err && script_shell_running();
}

static void ui_exchange(system_ui_t *other)
{
    jv_lock(s_files_mu);
    system_ui_t old = ui;
    ui = *other;
    *other = old;
    jv_unlock(s_files_mu);
}

/* USB owns the transaction. The script task owns Lua, including rollback.
   Nothing writes to storage from the task's external-RAM stack. */
static system_ui_t *ui_request;
static bool ui_force;
static uint8_t ui_result;

static bool shell_busy(void)
{
    return script_shell_running() && (s_voice_busy ||
        (s_hooks.playback_busy && s_hooks.playback_busy()) ||
        s_panel || s_finger_now || s_key_now || app_catalog_busy());
}

static void apply_ui(void)
{
    if (!ui_request) return;
    if (!ui_force && shell_busy()) ui_result = 252;
    else {
        ui_exchange(ui_request);
        /* A release is taken only when its shell loads and draws a frame: the shell first shows
           anything (ui.show, gfx.scene) in its frame callback, so loading alone proves little. */
        bool ok = shell_from_file() && badge_script_wants_frames(s_vm[SHELL].bs);
        if (ok) {
            badge_script_frame(s_vm[SHELL].bs);
            ok = badge_script_error(s_vm[SHELL].bs) == NULL;
        }
        if (ok) ui_result = 1;
        else {
            ui_result = 253;
            ui_exchange(ui_request);
            shell_from_file();
        }
    }
    ui_request = NULL;
}

static uint8_t swap_ui(system_ui_t *candidate, bool force)
{
    jv_lock(s_mu);
    ui_request = candidate;
    ui_force = force;
    if (!s_threaded) apply_ui();
    if (s_wake) jv_event_set(s_wake);
    for (int waited = 0; ui_request && waited < LOAD_WAIT_MS; waited += 5) {
        jv_unlock(s_mu);
        jv_sleep_ms(5);
        jv_lock(s_mu);
    }
    uint8_t result = ui_request ? 252 : ui_result;
    ui_request = NULL;
    jv_unlock(s_mu);
    return result;
}

uint8_t script_install_ui(const char *digest, const char *data, size_t len)
{
    if (!ui_ready) return 252;
    uint8_t result = ui_install(digest, data, len, swap_ui);
    if (result == 1 || result == 2) tell_files();
    if (result == 1 || result == 2)
        jv_log("system UI: %s %.12s, active slot=%d", result == 1 ? "installed" : "recovered",
               digest, active_slot());
    return result;
}

static bool app_drawable(void) { return s_panel || s_mode != SCRIPT_LAYERS_SHELL || !s_app_screen; }

/* Don't request another foreground frame until the display has taken
   the current picture. A hidden app still runs at its own cadence. */
static bool app_waiting_display(void)
{
    return s_app_pending && !s_panel && s_mode != SCRIPT_LAYERS_SHELL;
}

static void run_load_request(int vm, const char *name, const char *code, bool syntax_only, char error[256])
{
    if (syntax_only) {
        badge_script_check_syntax(s_vm[vm].bs, code, error, 256);
    } else {
        const char *err = load_here(vm, name, code);
        snprintf(error, 256, "%s", err ? err : "");
    }
}

/* The shell's motion events: the fused pose while it asked for the motion sensor, one every
   s_motion_ms[0] while the badge moves and s_motion_ms[1] while it is still (rt.sys('sensors'): the
   shell's choice, held to MOTION_MIN_MS..MOTION_MAX_MS). */
static uint32_t s_motion_at;
static uint32_t motion_due(void)                 /* ms until the next, UINT32_MAX when none is wanted */
{
    if (!s_shell_motion) return UINT32_MAX;
    pose_state_t st;
    uint32_t period = s_motion_ms[pose_get(&st) && !st.still ? 0 : 1];
    int32_t left = (int32_t)(s_motion_at + period - jv_now_ms());
    return left <= 0 ? 0 : (uint32_t)left;
}
static void send_motion(void)
{
    pose_state_t st;
    if (motion_due() || !pose_get(&st)) return;
    s_motion_at = jv_now_ms();
    char args[160];
    snprintf(args, sizeof args, "[%.2f,%.2f,%.3f,%.1f,%.1f,%.1f,%s]", st.pitch, st.roll, st.accel[2],
             st.gyro[0], st.gyro[1], st.gyro[2], st.still ? "true" : "false");
    post_event(s_vm[SHELL].bs, KABI_EVENT_MOTION, args);
}

static void tick_here(void)
{
    for (int i = 0; i < N_VM; i++) {
        vm_t *v = &s_vm[i];
        if (v->req.pending) {
            run_load_request(i, v->req.name, v->req.code, v->req.syntax_only, v->req.err);
            v->req.pending = false;
        }
    }
    if (s_vm[SHELL].bs) send_motion();
    unsigned frames = atomic_exchange(&s_frame_due, 0);
    for (int i = 0; i < N_VM; i++) {
        badge_script_tick(s_vm[i].bs);
        /* events first: what they change shows in this frame. The app's frames wait while the face
           covers what it shows; one that has shown nothing yet gets them, or a program that draws only
           in on("frame") would never show (and stay hidden for want of frames). */
        if ((frames & (1u << i)) && (i == SHELL ? s_shell_fps != 0 : app_drawable() && !app_waiting_display())) {
            uint32_t start = jv_now_us();
            badge_script_frame(s_vm[i].bs);
            if (i == APP) s_app_budget = frame_budget(s_app_budget, jv_now_us() - start);
            s_frames[i]++;
        }
        bool wants = badge_script_wants_frames(s_vm[i].bs);
        if (i==APP && app_motion.requested && !badge_script_running(s_vm[i].bs)) release_motion();
        if (s_wants[i] != wants) {
            s_wants[i] = wants;
            wake();
        }
    }
    if (s_panel && !script_shell_running()) panel_position(false, 0);
    /* A reload clears Lua's queue, selection and batch cursor. Drain input
       first and let open panels and presses finish before replacing the VM. */
    apply_ui();
    uint32_t due = s_shell_reload_at, now = jv_now_ms();
    if (due && (int32_t)(now - due) >= 0) {
        bool busy = shell_busy();
        uint32_t next = busy ? ((now + SHELL_RELOAD_MS) | 1u) : 0;
        if (atomic_compare_exchange_strong(&s_shell_reload_at, &due, next) && !busy) {
            if (!shell_from_file() && ui.data) {
                system_ui_t recovery = {0};
                ui_exchange(&recovery);
                free(recovery.data);
                jv_log("system UI: startup failed, using recovery");
                shell_from_file();
                tell_files();
            }
        }
    }
    tell_app_state();
}

#define REST_EVERY_MS 1000               /* a script that draws every frame keeps this task busy: */
#define REST_MS 10                       /* let its CPU's idle task run (the task watchdog) */

static void script_task(void *arg)
{
    uint32_t rested = jv_now_ms();
    for (;;) {
        jv_lock(s_mu);
        tick_here();
        jv_unlock(s_mu);
        if (jv_now_ms() - rested >= REST_EVERY_MS) {
            jv_sleep_ms(REST_MS);
            rested = jv_now_ms();
        }
        /* until the next timer of either script, the shell's reload, or a second; a frame, an event or a
           load wakes it at once (the chip can sleep meanwhile) */
        uint32_t wait = 1000;
        jv_lock(s_mu);
        for (int i = 0; i < N_VM; i++) {
            uint32_t d = s_vm[i].bs ? badge_script_idle_ms(s_vm[i].bs) : UINT32_MAX;
            if (d < wait) wait = d;
        }
        if (s_shell_reload_at) {
            int32_t d = (int32_t)(s_shell_reload_at - jv_now_ms());
            wait = d <= 0 ? 0 : (uint32_t)d < wait ? (uint32_t)d : wait;
        }
        uint32_t m = motion_due();
        if (m < wait) wait = m;
        jv_unlock(s_mu);
        if (wait) jv_event_wait(s_wake, wait);
    }
}

/* Load `code` into one of them on the script task and wait. NULL, or the error (a static buffer,
   valid until the next load). */
static const char *request_load(int vm, const char *name, const char *code, bool syntax_only)
{
    static char err[256];
    vm_t *v = &s_vm[vm];
    if (!s_threaded) {
        jv_lock(s_mu);
        run_load_request(vm, name, code, syntax_only, err);
        jv_unlock(s_mu);
        return err[0] ? err : NULL;
    }
    jv_lock(s_mu);
    if (v->req.code) {
        jv_unlock(s_mu);
        return "another script load is pending";
    }
    v->req.code = code ? code : "";
    snprintf(v->req.name, sizeof v->req.name, "%s", name ? name : "main");
    v->req.syntax_only = syntax_only;
    v->req.pending = true;
    jv_unlock(s_mu);
    if (s_wake) jv_event_set(s_wake);
    for (uint32_t waited = 0; waited < LOAD_WAIT_MS; waited += 5) {
        jv_sleep_ms(5);
        jv_lock(s_mu);
        bool done = !v->req.pending;
        if (done) snprintf(err, sizeof err, "%s", v->req.err);
        if (done || waited + 5 >= LOAD_WAIT_MS) {
            /* The VM consumes the source under this same mutex. Cancel an
               unstarted load before its caller releases the borrowed bytes. */
            v->req.pending = false;
            v->req.code = NULL;
        }
        jv_unlock(s_mu);
        if (done) return err[0] ? err : NULL;
    }
    return "the script task does not answer";
}

static const char *load(int vm, const char *name, const char *code)
{
    return request_load(vm, name, code, false);
}

/* The app VM with slot's store: Kept slots have one, the saved Jarvis app and Home none. */
static const char *load_app(int slot, const char *name, const char *code)
{
    app_state_prepare(slot == APP_STATE_NEW || (slot > 0 && slot <= APP_LOCAL_LIMIT) ? slot : APP_STATE_NONE);
    return load(APP, name, code);
}

/* ------------------------------------------------------------------ the app and its store */
static void hash_of(const char *code, char hex[65])
{
    hex[0] = 0;
    if (code && *code) jv_sha256_text(code, strlen(code), hex);
}

static void set_hash(const char *code)
{
    char hex[65];
    hash_of(code, hex);
    if (s_client) jv_client_script_hash(s_client, hex);
}

static bool keep(const char *code)
{
    char hex[65];
    hash_of(code, hex);
    if (!strcmp(hex,s_kept_hash)) return true;
    char *copy=NULL;
    if (*code) {
        copy=jv_alloc_big(strlen(code)+1);
        if (!copy) return false;
        strcpy(copy,code);
    }
    if (!jv_script_store_save(code)) { free(copy); return false; }
    strcpy(s_kept_hash,hex);
    app_catalog_set_saved(copy, s_kept_hash);
    return true;
}

static void pause_saved(const char *reason, bool persist_guard)
{
    remote_active=false;
    remote_paused=true;
    if (persist_guard && !jv_script_pause(s_kept_hash,true))
        jv_log("script: cannot save startup pause");
    set_hash("");
    jv_client_script_note(s_client,reason);
    jv_log("script: %s",reason);
    h_error(reason,&s_vm[APP]);
}

static bool resume_saved(void)
{
    /* A previous version may have left a pause for a different app.
       Retire it on a successful launch, even after a reboot. */
    char previous[65]={0};
    char empty[65]={0};
    if ((remote_paused || !jv_script_pause(previous,false) || previous[0]) &&
        !jv_script_pause(empty,true)) return false;
    remote_paused=false;
    return true;
}

static void saved_deleted(void)
{
    char clear[65] = {0};
    if (remote_paused && !jv_script_pause(clear, true))
        jv_log("catalog: could not clear startup pause");
    remote_paused = false;
    s_kept_hash[0] = 0;
    if (!local_app) activity("", "parked");
}

void script_init(jv_client_t *client)
{
    app_switch = jv_mutex_new();
    s_client = client;
    s_mu = jv_mutex_new();
    s_qmu = jv_mutex_new();
    s_pixels_mu = jv_mutex_new();
    s_files_mu = jv_mutex_new();
    if (!app_switch || !s_mu || !s_qmu || !s_pixels_mu || !s_files_mu) {
        jv_log("Cannot allocate script locks");
        return;
    }
    for (int i = 0; i < N_VM; i++) {
        s_layer[i] = jv_alloc_big(SQ * SQ * 2);
        if (s_layer[i]) memset(s_layer[i], 0, SQ * SQ * 2);
        /* The shell keeps the face and widgets. Foreground apps can spend longer on a turn. */
        badge_script_host_t h = {.now_ms = h_now, .log = h_log, .lock = h_lock, .unlock = h_unlock,
                                 .send = h_send, .error = h_error, .realloc = jv_realloc_slow,
                                 .show = h_show, .release = h_release, .sound = h_sound, .battery = h_battery,
                                 .call = h_call, .brightness = h_brightness, .mic_level = h_mic_level, .lib = h_lib,
                                 .voice_level = h_voice_level, .present = h_present, .text = h_text, .has = h_has,
                                 .image = i == SHELL ? h_image : NULL,
                                 .now_us = h_now_us, .imu = h_imu, .user = &s_vm[i],
                                 .store_get = h_store_get, .store_set = h_store_set,
                                 .sys = i == SHELL ? h_sys : NULL,
                                 .mem_limit = i == SHELL ? BADGE_SCRIPT_SHELL_MEMORY : APP_MEMORY,
                                 .step_limit = i == SHELL ? SHELL_STEPS : BADGE_SCRIPT_STEP_LIMIT,
                                 .frame_step_limit = FRAME_STEPS};
        s_vm[i].bs = badge_script_new(&h);
    }
    if (!s_vm[SHELL].bs || !s_vm[APP].bs) return;
    s_wake = jv_event_new();
    app_catalog_init((app_catalog_host_t){
        .vm_lock = s_mu, .switch_lock = app_switch, .active = active_slot,
        .paused = saved_paused, .run = launch_slot, .try_version = try_version, .check = check_version,
        .launched = version_launched, .stop = stop_app,
        .saved_deleted = saved_deleted, .wake = wake,
    });

    /* The libraries first: the shell is one, and the kept app may use them. */
    ui_restore(&ui);
    static char names[MAX_FILES][JV_FILE_NAME_MAX + 1];
    int nf = jv_file_list(names, MAX_FILES);
    for (int i = 0; i < nf; i++) {
        if (ui_system(names[i])) continue; /* Package or bundled recovery only. */
        char *d = NULL;
        size_t n = 0;
        if (jv_file_load(names[i], &d, &n) && n <= MAX_FILE) hold_file(names[i], d, n, false);
        free(d);
    }
    tell_files();
    app_preview_init(s_mu, TASK_STACK, preview, icon_ready);
    s_threaded = jv_thread_start("script", script_task, NULL, TASK_STACK);
    /* The shell starts on the script task (its stack: loading facekit nests deeper than this task's
       8 KB would take), at once. */
    s_shell_reload_at = jv_now_ms() | 1;
    if (s_wake) jv_event_set(s_wake);

    ui_ready = true;
    char *kept = NULL;
    bool have_kept=jv_script_store_load(&kept);
    if (have_kept) {
        hash_of(kept,s_kept_hash);
        app_catalog_set_saved(kept,s_kept_hash);
    }
    int startup=app_catalog_startup_generated();
    if (startup) {
        const char *code=startup>0 ? app_catalog_source(startup) : NULL;
        char hash[65], paused[65]={0};
        hash_of(code,hash);
        if (code && jv_script_crashed()) jv_script_pause(hash,true);
        if (!code || !jv_script_pause(paused,false) || !strcmp(hash,paused) || !launch_slot(startup))
            jv_client_script_note(client,"parked");
        return;
    }
    if (!have_kept) {
#ifdef ESP_PLATFORM
        if (app_data_store_unavailable() ||
            (app_data_store_open() && !app_data_store_missing("script.lua")))
            jv_client_script_note(client,"Saved app unreadable. Automatic replacement paused.");
        else if (app_data_store_open() && !app_data_store_missing("app-parked"))
            jv_client_script_note(client,"parked");
#endif
        return;
    }
    bool crashed=jv_script_crashed();
    char paused[65];
    if (!app_catalog_saved_kept()) {
        remote_paused=!jv_script_pause(paused,false) || !strcmp(paused,s_kept_hash);
        jv_client_script_note(client,"parked");
    } else if (crashed) {
        pause_saved("Paused after crash. Retry in Kept.",true);
    } else if (!jv_script_pause(paused,false) || !strcmp(paused,s_kept_hash)) {
        pause_saved("Startup paused. Retry in Kept.",false);
    } else {
        const char *err=load(APP,"kept",kept);
        if (err) {
            jv_log("script: startup failed: %s",err);
            load(APP,"home","");
            pause_saved("Cannot start app. Retry in Kept.",true);
        } else {
            remote_active=true;
            set_hash(kept);
        }
    }
}

/* Publish activity separately from storage. Only the kernel writes this state. */
static void activity(const char *code, const char *note)
{
    if (!s_client) return;
    char hash[65], value[128];
    hash_of(code,hash);
    jv_client_script_note(s_client,note);
    snprintf(value,sizeof value,"{\"hash\":\"%s\",\"note\":\"%s\"}",hash,note ? note : "");
    jv_client_state(s_client,"activity",value);
    jv_client_script_hash(s_client,hash);  /* release calls after the identity update */
}

/* Jarvis's direct installs: a new app, an edit of the open one, the saved app.
   A Kept app's staged version is the catalog's (install_version). */
static const char *install_remote(const char *name, const char *code)
{
    if (!s_vm[APP].bs) return "no script runtime";
    bool guarded_reset = !strncmp(name,"reset@",6);
    bool reset = guarded_reset || !strcmp(name,"reset");
    if (guarded_reset && *code) return "A reset must have an empty body.";
    if (!code[strspn(code, " \r\n\t\v\f")] && (*code || !reset))
        return "Empty update refused. Use an explicit app reset.";
    bool create=!strncmp(name,"new@",4), edit=!strncmp(name,"edit@",5);
    int previous=active_slot();
    if (create || edit || guarded_reset || !strncmp(name,"save@",5)) {
        char current[65];
        hash_of(app_catalog_source(previous),current);
        if (strcmp(strchr(name,'@')+1,current) || (edit && !generated_app))
            return "App changed. Open the intended app and try again.";
    }
    if (generated_app && !*code && reset) {
        if (!stop_app()) return "Could not stop app";
        if (!jv_file_save(".launch","home",4)) return "Could not save startup selection";
        return NULL;
    }
    static char err[256];
    /* An explicit Jarvis app replaces a running local app: it stays in Kept, and
       its store (written as it changed) comes back when it runs again. */
    int previous_local=local_app;
    local_app=0;
    const char *e = load_app(create ? APP_STATE_NEW : edit ? previous : APP_STATE_NONE, name, code);
    if (!e && (create || edit)) {
        int slot=app_catalog_save_generated(edit ? previous : 0,code);
        if (slot) {
            generated_app=slot;
            remote_active=false;
            app_catalog_remember_launch(slot);
            activity(code,"generated");
            return NULL;
        }
        e="Could not save kept app. Check badge storage.";
    }
    if (!e && !keep(code)) e="Could not save app. Check badge storage.";
    if (!e) {
        generated_app=0;
        if (*code && !app_catalog_keep_saved()) {
            load(APP, "home", "");
            remote_active = false;
            activity("", "parked");
            return "App saved but could not move to Kept";
        }
        if (!resume_saved()) {
            load(APP,"home","");
            pause_saved("App saved. Could not enable startup.",true);
            return "App saved but paused";
        }
        app_catalog_remember_launch(0);
        remote_active=*code!=0;
        activity(code,NULL);
        return NULL;
    }
    if (e != err) snprintf(err,sizeof err,"%s",e);
    const char *remote_code = app_catalog_source(previous);
    local_app=previous_local;
    if (local_app) jv_script_running(false);
    if (previous && remote_code) {
        if (load_app(previous,previous_local ? "local" : "kept",remote_code)) {
            load(APP,"home","");
            generated_app=local_app=0;
            if (previous==APP_SAVED_SLOT) pause_saved("Cannot restart app. Retry in Kept.",true);
            else activity("","parked");
        } else if (previous_local) activity(remote_code,"local app");
        else set_hash(remote_code);
    } else {
        load(APP,"home","");
        set_hash("");
    }
    return err;
}

/* A USB app's new version is not tried on by the check (only Jarvis's are): watch its early timers and
   frames before it is stored. Only the caller (the storage worker) waits: input, audio and Lua run on. */
static const char *watch_startup(void)
{
    static char err[256];
    const uint32_t startup_ms = 1200;
    badge_script_t *bs = s_vm[APP].bs;
    jv_lock(s_mu);
    bool watch = badge_script_wants_frames(bs) || badge_script_idle_ms(bs) <= startup_ms;
    if (watch && !badge_script_error(bs)) {
        jv_unlock(s_mu);
        jv_sleep_ms(startup_ms);
        jv_lock(s_mu);
    }
    const char *failure = badge_script_error(bs);
    if (failure) snprintf(err, sizeof err, "%s", failure);
    jv_unlock(s_mu);
    return failure ? err : NULL;
}

/* A Kept app's new version (app_catalog install_version, switch_lock held):
   started as the slot's app before it is stored. On an error the catalog
   restarts the previous app on its stored code. */
static const char *try_version(int slot, const char *code)
{
    bool generated = app_catalog_generated(slot);
    local_app = generated ? 0 : slot;
    generated_app = generated ? slot : 0;
    remote_active = false;
    if (local_app) jv_script_running(false);
    const char *e = load_app(slot, generated ? "update" : "local", code);
    return e || generated ? e : watch_startup();
}

static const char *check_version(const char *code)
{
    return request_load(APP, "check", code, true);
}

static void version_launched(int slot)
{
    bool generated = app_catalog_generated(slot);
    if (generated) app_catalog_remember_launch(slot);
    activity(app_catalog_source(slot), generated ? "generated" : "local app");
}

cJSON *script_kept_read(const char *operation, const char **error, void *user)
{
    jv_lock(app_switch);
    cJSON *code=!strcmp(operation,"catalog") ? app_catalog_kept_json() :
               !strncmp(operation,"source@",7) ? app_catalog_revision_json(operation+7,error) : NULL;
    if (!code && !*error && !strcmp(operation,"catalog")) *error="Insufficient memory to read Kept.";
    jv_unlock(app_switch);
    return code;
}

const char *script_on_script(const char *name, const char *code, void *user)
{
    jv_lock(app_switch);
    const char *err;
    if (!strncmp(name,"stage@",6)) {
        err = request_load(APP, "edit", code, true);
        if (!err) err = app_catalog_stage(name+6,code);
    } else {
        /* Only an explicit app request (its @hash names the active app) replaces a local app. */
        bool request = !strncmp(name,"new@",4) || !strncmp(name,"edit@",5) || !strncmp(name,"save@",5);
        err = local_app && !request ? "Local app active. Go Home on the badge first." : install_remote(name, code);
    }
    jv_unlock(app_switch);
    return err;
}

/* A local selection is session-only. Never overwrite the server app in flash.
   Block app RPCs before loading, including calls made by the start handler. */
static bool launch_slot(int index)
{
    int previous = active_slot();
    bool saved = index == APP_SAVED_SLOT;
    const char *code = app_catalog_source(index);
    if (!code) return false;

    bool generated=app_catalog_generated(index);
    local_app = saved || generated ? 0 : index;
    generated_app = generated ? index : 0;
    if (local_app) jv_script_running(false);
    if (!load_app(index, local_app ? "local" : "kept", code) && (local_app || resume_saved())) {
        remote_active = saved;
        if (saved || generated) app_catalog_remember_launch(index);
        activity(code, generated ? "generated" : saved ? NULL : "local app");
        return true;
    }
    generated_app=app_catalog_generated(previous) ? previous : 0;
    local_app = previous == APP_SAVED_SLOT || generated_app ? 0 : previous;
    const char *old = previous ? app_catalog_source(previous) : "";
    if (load_app(previous, "previous", old)) {
        load(APP, "home", "");
        local_app = generated_app = 0;
        remote_active = false;
        activity("", "parked");
    } else set_hash(old);
    return false;
}

/* Caller holds app_switch. Stopping a session does not erase its source. */
static bool stop_app(void)
{
    const char *err = load(APP, "home", "");
    if (err) {
        jv_log("script: stop: %s", err);
        return false;
    }
    local_app = generated_app = 0;
    remote_active = false;
    activity("", "parked");
    return true;
}

void script_home(void)
{
    if (!s_vm[APP].bs) return;
    jv_lock(app_switch);
    if (stop_app()) send_to(SHELL,KABI_EVENT_NAVIGATION,"[\"home\"]");
    jv_unlock(app_switch);
}

/* ------------------------------------------------------------------ from Jarvis */
void script_set_hooks(const script_hooks_t *hooks) { s_hooks = *hooks; }

void script_on_reply(int id, bool ok, const char *data_json, void *user)
{
    if (id >= SHELL_CALL_BASE) {
        if (s_vm[SHELL].bs) post_reply(s_vm[SHELL].bs, id - SHELL_CALL_BASE, ok, data_json);
    } else if (!local_app && s_vm[APP].bs) {
        post_reply(s_vm[APP].bs, id, ok, data_json);
    }
}

void script_on_invoke(int id, const char *name, const char *args_json, void *user)
{
    if (local_app) return;
    if (!s_vm[APP].bs) return;
    cJSON *a = cJSON_CreateArray();
    cJSON_AddItemToArray(a, cJSON_CreateNumber(id));
    cJSON_AddItemToArray(a, cJSON_CreateString(name));
    cJSON *d = cJSON_Parse(args_json);
    cJSON_AddItemToArray(a, d ? d : cJSON_CreateNull());
    char *s = cJSON_PrintUnformatted(a);
    cJSON_Delete(a);
    if (s) post_event(s_vm[APP].bs, "_invoke", s);
    free(s);
}

static void message_to(int vm, const char *data_json)
{
    size_t n = strlen(data_json) + 3;
    char *a = malloc(n);
    if (!a) return;
    snprintf(a, n, "[%s]", data_json);
    if (vm == SHELL) to_shell(KABI_EVENT_MESSAGE, a);
    else if (s_vm[vm].bs) post_event(s_vm[vm].bs, KABI_EVENT_MESSAGE, a);
    free(a);
}
void script_on_message(const char *data_json, void *user) { if (!local_app) message_to(APP, data_json); }
void script_on_shell_message(const char *data_json, void *user) { message_to(SHELL, data_json); }

/* A picture for the app's screen (picture()): w x h RGB565 (little endian), scaled to the square. */
/* ------------------------------------------------------------------ the kernel's loop */
void script_finger(int state, int x, int y)
{
    if (!s_vm[SHELL].bs) return;
    badge_script_finger(s_vm[SHELL].bs, state, x, y);
    if (s_wake) jv_event_set(s_wake);
}

void script_key(bool down, uint32_t held_ms)
{
    if (!s_vm[SHELL].bs) return;
    badge_script_key(s_vm[SHELL].bs, down, held_ms);
    if (s_wake) jv_event_set(s_wake);
}

bool script_shell_running(void) { return s_vm[SHELL].bs && badge_script_running(s_vm[SHELL].bs); }

static unsigned frame_rate(int vm)
{
    if (vm == SHELL) return script_shell_running() ? s_shell_fps : 30;
    if (!s_wants[APP] || !app_drawable()) return 0;
    /* How fast a showing app draws is the shell's (60 until it says; it slows it behind a panel and
       stops it at rest). Events, timers and elapsed frame time are independent of this rate. */
    return script_shell_running() ? (unsigned)s_app_fps : 60;
}

static uint32_t vm_wait(int vm, uint32_t now, bool take)
{
    if (vm == APP && app_waiting_display()) return UINT32_MAX;
    return frame_wait(&s_clock[vm], now, frame_rate(vm), vm == APP ? s_app_budget : 0, take);
}

uint32_t script_frame_wait_us(void)
{
    uint32_t wait = UINT32_MAX, now = jv_now_us();
    for (int i = 0; i < N_VM; i++) {
        uint32_t d = vm_wait(i, now, false);
        if (d < wait) wait = d;
    }
    return wait;
}

void script_frame_report(void)
{
    int slot = active_slot();
    jv_log("active app: %s slot=%d vm_loaded=%d",
           slot == APP_SAVED_SLOT ? "saved Jarvis" : slot ? "local" : "none",
           slot, (int)app_vm_loaded);
    if (s_vm[SHELL].bs) jv_log("shell input: rejected or cancelled=%u", badge_script_input_losses(s_vm[SHELL].bs));
    jv_log("app taps: queued=%u rejected=%u",(unsigned)taps_queued,(unsigned)taps_rejected);
    jv_log("frames: shell %u app %u panel %u targets %u/%u",
           (unsigned)s_frames[SHELL], (unsigned)s_frames[APP], (unsigned)s_panel,
           frame_rate(SHELL), frame_rate(APP));
}

void script_set_wake(void (*fn)(void), void (*draw)(void))
{
    s_kernel_wake = fn;
    s_display_wake = draw;
    repaint(); /* includes frames produced before the kernel task started */
}

void script_set_font(int (*text)(uint16_t *fb, const int clip[4], int x, int y, const char *text, uint32_t rgb, int size),
                     bool (*has)(const char *text, int size))
{
    s_text = text;
    s_has = has;
}

void script_tick(void)
{
    if (!s_vm[SHELL].bs || s_threaded) return;
    jv_lock(s_mu);
    tick_here();
    jv_unlock(s_mu);
}

void script_frame(void)
{
    uint32_t now = jv_now_us();
    unsigned due = 0;
    for (int i = 0; i < N_VM; i++)
        if (!vm_wait(i, now, true)) due |= 1u << i;
    if (!s_vm[SHELL].bs || !due) return;
    atomic_fetch_or(&s_frame_due, due);
    if (s_threaded) {
        if (s_wake) jv_event_set(s_wake);
        return;
    }
    jv_lock(s_mu);
    tick_here();
    jv_unlock(s_mu);
}

/* USB inspection never runs Lua, changes the catalog or consumes display damage. */
char *script_debug_hit_map(void)
{
    if (!s_mu) return NULL;
    jv_lock(s_mu);
    bool shell=s_panel || s_mode==SCRIPT_LAYERS_SHELL || !app_vm_loaded;
    char *json=badge_script_hit_map(s_vm[shell ? SHELL : APP].bs,shell,s_panel ? s_offset : 0);
    jv_unlock(s_mu);
    return json;
}

bool script_debug_tilt(int pitch,int roll,int ms)
{
    if (!s_mu || pitch < -180 || pitch > 180 || roll < -90 || roll > 90 || ms<0 || ms>5000)
        return false;
    jv_lock(s_mu);
    bool ok=app_motion.requested && app_vm_loaded;
    if (ok) {
        float p=pitch*0.01745329252f, r=roll*0.01745329252f;
        app_motion.test=(pose_state_t){.pitch=pitch,.roll=roll,.yaw=app_motion.last.yaw,
            .accel={-sinf(r),cosf(r)*cosf(p),cosf(r)*sinf(p)},.still=true};
        app_motion.until=ms ? jv_now_ms()+ms : 0;
    }
    jv_unlock(s_mu);
    return ok;
}

static void debug_pose(cJSON *o,const char *key,const pose_state_t *st)
{
    cJSON *p=cJSON_AddObjectToObject(o,key);
    cJSON_AddNumberToObject(p,"age_ms",(uint32_t)(jv_now_ms()-st->at_ms));
    cJSON_AddNumberToObject(p,"pitch",st->pitch);
    cJSON_AddNumberToObject(p,"roll",st->roll);
    cJSON_AddNumberToObject(p,"yaw",st->yaw);
    cJSON_AddItemToObject(p,"accel_g",cJSON_CreateFloatArray(st->accel,3));
    cJSON_AddItemToObject(p,"gyro_dps",cJSON_CreateFloatArray(st->gyro,3));
    cJSON_AddBoolToObject(p,"still",st->still);
}

char *script_debug_source(void)
{
    if (!s_mu) return NULL;
    jv_lock(s_mu);
    const int slot=active_slot();
    const char *code=slot ? app_catalog_source(slot) : NULL;
    cJSON *o=code ? cJSON_CreateObject() : NULL;
    if (o) {
        cJSON_AddNumberToObject(o,"slot",slot);
        cJSON_AddStringToObject(o,"source",code);
    }
    jv_unlock(s_mu);
    char *out=o ? cJSON_PrintUnformatted(o) : NULL;
    cJSON_Delete(o);
    return out;
}

char *script_debug_state(void)
{
    if (!s_mu) return strdup("{}");
    cJSON *o = cJSON_CreateObject(), *busy = cJSON_CreateArray(), *apps = cJSON_CreateArray();
    if (!o || !busy || !apps) { cJSON_Delete(o); cJSON_Delete(busy); cJSON_Delete(apps); return NULL; }
    jv_lock(s_mu);
    cJSON_AddBoolToObject(o,"shell_running",script_shell_running());
    cJSON_AddBoolToObject(o,"app_running",app_vm_loaded);
    cJSON_AddNumberToObject(o,"active_slot",active_slot());
    cJSON_AddBoolToObject(o,"finger_down",s_finger_now);
    cJSON_AddBoolToObject(o,"key_down",s_key_now);
    cJSON_AddBoolToObject(o,"panel",s_panel);
    cJSON_AddNumberToObject(o,"panel_offset",s_offset);
    cJSON_AddNumberToObject(o,"shell_input_losses",s_vm[SHELL].bs ? badge_script_input_losses(s_vm[SHELL].bs) : 0);
    cJSON_AddNumberToObject(o,"app_taps_queued",taps_queued);
    cJSON_AddNumberToObject(o,"app_taps_rejected",taps_rejected);
    cJSON_AddNumberToObject(o,"shell_frames",s_frames[SHELL]);
    cJSON_AddNumberToObject(o,"app_frames",s_frames[APP]);
    if (s_vm[APP].bs) {
        for (int v = 0; v < N_VM; v++) {           /* each VM's time so far, by kind: where the CPU goes */
            if (!s_vm[v].bs) continue;
            const badge_script_timing_t t = badge_script_timing(s_vm[v].bs);
            cJSON *cpu=cJSON_AddObjectToObject(o,v==APP ? "app_cpu_us" : "shell_cpu_us");
            cJSON_AddNumberToObject(cpu,"frames",t.frames_us);
            cJSON_AddNumberToObject(cpu,"timers",t.timers_us);
            cJSON_AddNumberToObject(cpu,"other",t.other_us);
        }
        const badge_script_timing_t t = badge_script_timing(s_vm[APP].bs);
        cJSON *call=cJSON_AddObjectToObject(o,"app_last_call");     /* (a tap's handler or a timer) */
        cJSON_AddNumberToObject(call,"ms",t.call_us/1000.0);
        cJSON_AddNumberToObject(call,"instructions",t.call_steps);
        cJSON_AddNumberToObject(call,"pixels",t.call_pixels);
        cJSON_AddNumberToObject(call,"present_ms",t.call_present_us/1000.0);
        cJSON_AddNumberToObject(o,"app_present_to_screen_ms",t.screen_us/1000.0);
    }
    cJSON *motion=cJSON_AddObjectToObject(o,"motion");
    cJSON_AddBoolToObject(motion,"app_requested",app_motion.requested);
    cJSON_AddNumberToObject(motion,"reads",app_motion.reads);
    cJSON_AddNumberToObject(motion,"missing",app_motion.missing);
    cJSON_AddNumberToObject(motion,"injected",app_motion.injected);
    cJSON_AddBoolToObject(motion,"override_active",app_motion.until && (int32_t)(app_motion.until-jv_now_ms())>0);
    cJSON_AddBoolToObject(motion,"last_simulated",app_motion.simulated);
    if (app_motion.reads) debug_pose(motion,"last_app",&app_motion.last);
    pose_state_t st;
    if (pose_get(&st)) debug_pose(motion,"sensor",&st);
    if (s_panel) cJSON_AddItemToArray(busy,cJSON_CreateString("panel"));
    if (s_finger_now) cJSON_AddItemToArray(busy,cJSON_CreateString("finger"));
    if (s_key_now) cJSON_AddItemToArray(busy,cJSON_CreateString("key"));
    if (s_voice_busy) cJSON_AddItemToArray(busy,cJSON_CreateString("voice"));
    if (s_hooks.playback_busy && s_hooks.playback_busy()) cJSON_AddItemToArray(busy,cJSON_CreateString("playback"));
    if (app_catalog_busy()) cJSON_AddItemToArray(busy,cJSON_CreateString("storage"));
    cJSON_AddItemToObject(o,"ui_update_busy",busy);
    for (int slot=1; slot<=APP_SAVED_SLOT; slot++) {
        if (!app_catalog_source(slot)) continue;
        cJSON *app=cJSON_CreateObject();
        cJSON_AddNumberToObject(app,"slot",slot);
        const char *names[]={"title","kept","tag","id","name","source"};
        for (unsigned i=0;i<6;i++) {
            char *json=app_catalog_op(names[i],slot,0,NULL,NULL);
            cJSON *v=json ? cJSON_Parse(json) : NULL;
            if (v) cJSON_AddItemToObject(app,names[i],v);
            free(json);
        }
        cJSON_AddItemToArray(apps,app);
    }
    cJSON_AddItemToObject(o,"apps",apps);
    jv_unlock(s_mu);
    cJSON *libs=cJSON_AddObjectToObject(o,"ui_hashes");
    char names[UI_FILES][JV_FILE_NAME_MAX + 1];
    for (int i=0, n=ui_list(names);i<n;i++) {
        char hash[65];
        if (script_managed_file(names[i],hash,NULL)) cJSON_AddStringToObject(libs,names[i],hash);
    }
    char *json=cJSON_PrintUnformatted(o);
    cJSON_Delete(o);
    return json;
}
