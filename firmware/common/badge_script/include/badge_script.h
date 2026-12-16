/*
 * Lua on the badge: the kernel's side of the system shell and of the app (badge_scripts/DESIGN.md).
 *
 * Each runtime is a sandboxed Lua 5.4 (no io, os, package, debug, load or require). abi/kernel.toml
 * lists every call. Globals: print, now, use, tone, melody, battery, brightness, mic_level,
 * voice_level, perf, imu, store, gfx, and the safe libraries. gfx.scene(nodes, bg) is the only way
 * pixels change: the kernel keeps the last scene's nodes, repaints only the rectangles where they
 * differ, and presents them; drawing calls (gfx.rect, gfx.text, ...) work inside a canvas node's
 * draw function, clipped to it.
 *
 * The runtime (events, timers, requests to Jarvis: on, after, every, cancel, send, show, touch,
 * targets, say, ask, jarvis, clock, remember, recall, fetch, tell, status, picture, command; sys for
 * the shell) is never a global. A system UI library gets it as use()'s second argument; the system
 * shell's chunk gets it as its argument. An app reaches it only through those libraries.
 *
 * Limits: memory (default 256 KB), VM instructions per call (default 20,000,000; pattern-matching
 * steps count too, with Lua built with LUA_BADGE), nested C calls (LUAI_MAXCCALLS, 40 on the
 * badge), timers (16), native graphics work (16 full-screen pixel visits per call). Frame callbacks
 * default to 60,000 instructions. A script over a limit gets a Lua error in that call; errors are
 * logged and reported, the badge carries on. Not thread-safe except badge_script_event(): one task
 * owns the script and calls badge_script_load() and badge_script_tick().
 *
 * Portable (tested on a PC). SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "kernel_abi.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    BADGE_SCRIPT_STEP_LIMIT = KABI_LIMIT_APP_EVENT_STEPS,
    BADGE_SCRIPT_FRAME_STEPS = KABI_LIMIT_FRAME_STEPS,
    /* A Kept tile draws the app's first screen once, in a sandbox on its own task: enough for an app
       that paints pixel art in Lua as it starts, a tenth of what the app itself may take. */
    BADGE_SCRIPT_PREVIEW_STEPS = 2000000,
    BADGE_SCRIPT_DRAW_PIXELS = 16 * 360 * 360, /* native pixel visits per call */
    /* A call that runs this long without a pause gives the CPU back (host breathe): the app check of a
       large app ran 5 s in one call and starved its core's idle task (the task watchdog fired). */
    BADGE_SCRIPT_BREATHE_MS = 100,
    BADGE_SCRIPT_SCENE_NODES = 4096,           /* nodes in one gfx.scene */
    BADGE_SCRIPT_MAX_CODE = KABI_LIMIT_SCRIPT_CODE,     /* bytes of Lua source */
    /* The system shell's Lua heap (PSRAM, taken only as used; ~5 MB is free). At 512 KB the
       loaded shell peaked within 2 KB of its limit; tests keep half of this free after loading. */
    BADGE_SCRIPT_SHELL_MEMORY = 2 * 1024 * 1024,
    /* An app's Lua heap (PSRAM): the ui library and its own (apps ran at 125-190 KB, 2026-12-14). */
    BADGE_SCRIPT_APP_MEMORY = 512 * 1024,
    /* The check's sandbox (freed as soon as it has judged): the app, plus the check's own code and what
       it explores, about 230 KB more. At the app's 512 KB a 16 KB app peaked at 382 KB in the check, so a
       large app would fail the check that runs fine. The badge's check and the host's check_app use the
       same, so the Mac never judges an app more harshly than the badge. */
    BADGE_SCRIPT_CHECK_MEMORY = 768 * 1024,
};

typedef struct {
    uint32_t (*now_ms)(void *user);
    void (*log)(const char *line, void *user);
    void (*lock)(void *user);              /* guards the event queue (badge_script_event from other tasks) */
    void (*unlock)(void *user);
    /* Output. */
    bool (*send)(const char *name, const char *data_json, void *user);   /* false: not queued */
    /* show: text NULL hides it; ms 0 = until hidden. release: the script went after it presented a
       scene. sound: JSON [[freq, ms, volume], ...], false when it cannot play now. battery: percent,
       -1 unknown. call: a request for Jarvis (answer with badge_script_reply), false when it cannot
       be sent. */
    void (*show)(const char *text, int ms, uint32_t rgb, void *user);
    void (*release)(void *user);
    bool (*sound)(const char *notes_json, void *user);
    int (*battery)(void *user);
    bool (*call)(int id, const char *op, const char *args_json, void *user);
    /* brightness: the screen's backlight in percent, -1 = given back (the embedder decides what that means); returns the
       level the screen shows the app now, 0..100 (-1 unknown: an app reads its wearer's level instead of guessing one).
       mic_level: how loud the microphone hears it now, 0..100 (-1 unknown). */
    int (*brightness)(int percent, void *user);
    int (*mic_level)(void *user);
    /* voice_level: how loud Jarvis's voice is now, 0..100 (0 when it does not speak). */
    int (*voice_level)(void *user);
    /* The system shell's runtime only (NULL for a program): sys(op, ...) in Lua; args_json is a JSON
       array, the answer a malloc'd JSON value (freed by the caller) or NULL for nil. */
    char *(*sys)(const char *op, const char *args_json, void *user);
    /* The library `name`'s Lua source for use(): a malloc'd copy (freed by the caller) and its
       length, or NULL when the badge has none; *system: it is part of the system UI release (it
       gets the runtime). */
    char *(*lib)(const char *name, size_t *len, bool *system, void *user);
    /* The app's own store (store.get / store.set), kept on the badge; NULL: it has none. get copies
       the value into out (cap bytes, KABI_LIMIT_APP_STORE) and returns its length, -1 when absent.
       set: value NULL removes the key; 0 kept, 1 full, 2 no store. Memory only: never storage. */
    int (*store_get)(const char *key, char *out, size_t cap, void *user);
    int (*store_set)(const char *key, const char *value, size_t len, void *user);
    /* This load is Jarvis trying the app on (rt.trial): the ui library checks the app before it runs. */
    bool (*trial)(void *user);
    /* A script error (load or runtime), already logged: e.g. to tell Jarvis. */
    void (*error)(const char *message, void *user);
    void *(*realloc)(void *p, size_t size);   /* NULL = realloc / free; size 0 frees */
    /* The frame buffer (gfx): present copies n rectangles {x0, y0, x1, y1} (exclusive) of fb (360 x
       360, RGB565: the whole screen) to the script's layer. text draws UTF-8 text into fb (360 wide)
       with its top-left at x, y, size in pixels, only inside clip {x0, y0, x1, y1}, and returns its
       width (fb NULL: only measures); NULL where the platform has no fonts. has: the font draws
       every letter (gfx.measure's second answer). */
    void (*present)(const uint16_t *fb, const int (*rects)[4], int n, void *user);
    int (*text)(uint16_t *fb, const int clip[4], int x, int y, const char *text, uint32_t rgb, int size, void *user);
    bool (*has)(const char *text, int size, void *user);
    /* image nodes ({'image', x, y, w, h, key}): a picture the host keeps (an app's tile icon, its
       preview). fb NULL: only its revision, 0 while there is none (the node draws nothing); else
       draw it w x h at x, y of fb (360 wide) inside clip, and return the revision. */
    uint32_t (*image)(const char *key, uint16_t *fb, const int clip[4], int x, int y, int w, int h, int radius, void *user);
    uint32_t (*now_us)(void *user);        /* for perf(); NULL = now_ms * 1000 */
    /* The head now: pitch, roll, yaw (deg), gyro x y z (deg/s), accel x y z (g), still (0/1); false: no IMU */
    bool (*imu)(float out[10], void *user);
    /* breathe: one call (a load, the app check driving every control) has run BADGE_SCRIPT_BREATHE_MS
       without a pause: give the CPU back briefly (its idle task feeds the task watchdog). NULL = never. */
    void (*breathe)(void *user);
    void *user;
    size_t mem_limit;                      /* 0 = 256 KB */
    uint32_t step_limit;                   /* 0 = BADGE_SCRIPT_STEP_LIMIT */
    uint32_t frame_step_limit;             /* per frame (on "frame"); 0 = BADGE_SCRIPT_FRAME_STEPS */
} badge_script_host_t;

typedef struct badge_script badge_script_t;

/* The names the badge takes for a library (Jarvis checks the same): a-z, 0-9 and _, starting with
   a letter, 24 at most. */
bool badge_script_name_ok(const char *name);

badge_script_t *badge_script_new(const badge_script_host_t *host);

/* Replace the running script with `code` (NULL or "" = no script) and run its top level and the
   "start" event. Returns NULL, or the error (valid until the next call); on an error no script
   runs. Whatever the old script held (face, screen, text, brightness) is given back first. */
const char *badge_script_load(badge_script_t *s, const char *name, const char *code);
/* Compile source in a separate bounded state without executing it. Empty error means success. */
void badge_script_check_syntax(const badge_script_t *s, const char *code, char *error, size_t error_size);

/* Queue an event for the script: args_json is a JSON array of the handler's arguments (NULL = no
   arguments). Any thread. Returns false when full or allocation failed. */
bool badge_script_event(badge_script_t *s, const char *name, const char *args_json);

/* Native input shares FIFO order and reserves space for releases. Finger
   states: 0 up, 1 down, 2 move, otherwise cancel. Any thread. */
unsigned badge_script_input_losses(badge_script_t *s);
void badge_script_finger(badge_script_t *s, int state, int x, int y);
/* Completed app taps share the reserved input space. False on saturation. */
bool badge_script_tap(badge_script_t *s, bool second, int x, int y);
void badge_script_key(badge_script_t *s, bool down, uint32_t held_ms);

/* Jarvis's answer to a call (host.call's id): ok with data_json (any JSON value), or not ok with
   data_json a JSON string (the error). Any thread. */
void badge_script_reply(badge_script_t *s, int id, bool ok, const char *data_json);

/* Run queued events and due timers. Call from the owning task when one is due (badge_script_idle_ms)
   or an event was queued. */
void badge_script_tick(badge_script_t *s);

/* Milliseconds until the next timer (or a call's timeout) is due: 0 = now, UINT32_MAX = none. The
   owning task. */
uint32_t badge_script_idle_ms(badge_script_t *s);

/* The screen's frame: the latest touch (down, and x, y on the 240 x 240 square in the middle; touch()
   gives them on the script's canvas; at_ms when it last changed) and then the script's
   on("frame", dt_ms) handler. From the owning task, once per display frame. */
void badge_script_touch(badge_script_t *s, bool down, int x, int y, uint32_t at_ms, bool cancelled);
void badge_script_frame(badge_script_t *s);
bool badge_script_wants_frames(badge_script_t *s);   /* it has an on("frame") handler */
/* Last Lua failure since load, or NULL. Borrowed under the VM lock. */
const char *badge_script_error(badge_script_t *s);
/* Calling touch() or registering a touch handler claims presses on the app canvas. */
bool badge_script_reads_touch(badge_script_t *s);
/* How long the last presented frame took from there to the screen (the host measures it). */

char *badge_script_hit_map(badge_script_t *s, bool shell, int offset); /* caller frees */
bool badge_script_running(const badge_script_t *s);
/* The script's canvas in the frame buffer: its corner (60 for the square, 0 for the whole screen)
   and size (240 or 360). */
void badge_script_canvas(const badge_script_t *s, int *origin, int *size);

void badge_script_free(badge_script_t *s);
/* Where a script's time goes, for debugging. Totals wrap. */
typedef struct {
    uint32_t call_us;           /* its last callback other than a frame: run time, */
    uint32_t call_steps;        /* Lua instructions, */
    uint32_t call_pixels;       /* pixels drawn, */
    uint32_t call_present_us;   /* and its scenes' repaint and present */
    uint32_t frames_us, timers_us, other_us;   /* all its time: frames, timers, everything else */
} badge_script_timing_t;
badge_script_timing_t badge_script_timing(const badge_script_t *s);

#ifdef __cplusplus
}
#endif
