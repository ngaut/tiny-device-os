/*
 * Lua scripts on the badge: new behaviour without new firmware.
 *
 * Jarvis pushes a script (signed with the badge's own key, see jv_client.c and PROTOCOL.md); the
 * badge keeps it and runs it here, in a sandboxed Lua 5.4. The firmware stays in charge of what
 * must be fast or safe (audio, IMU fusion, Wi-Fi, keys); a script decides what the screen and the
 * face do, and talks to Jarvis.
 *
 * What a script can use (the whole API; there is no io, os, package, debug, load or require):
 *
 *   print(...)                  to the badge log
 *   now()                       milliseconds since boot
 *   after(ms, fn) -> id         call fn once, ms from now
 *   every(ms, fn) -> id         call fn every ms (at least 20); it stops if fn raises an error
 *   cancel(id)
 *   on(event, fn)               one handler per event; fn = nil removes it. Events:
 *                                 "start"    ()                     once, after the script loaded
 *                                 "phase"    (phase)                listening / thinking / speaking / idle
 *                                 "link"     (state, detail)        finding / pairing / connecting / online / offline
 *                                 "text"     (kind, text)           "transcript" (what Jarvis heard) / "reply"
 *                                 "message"  (data)                 a script_msg from Jarvis (any JSON value)
 *                                 "mood"     (mood)                 the face's mood now, as the screen shows
 *                                                                    it (listening: surprised; thinking: thinking)
 *                                 "touch"    (kind, x, y)           "tap" / "double_tap" on the face, x, y on
 *                                                                    the canvas (the square's ring: outside it)
 *   face(mood)                  show a mood (neutral, happy, sad, surprised, thinking, sleepy, ...);
 *                               face(nil) gives the face back to Jarvis and the firmware
 *   show(text [, ms [, color]])   a line of text on the screen (default 3 s; 0 = until show(nil))
 *   draw(shapes) / draw(nil)    the script's own picture instead of the face: an uncapped command list of
 *                                 {"fill", color}, {"circle", x, y, r, color [, filled]},
 *                                 {"rect", x, y, w, h, color [, filled]}, {"line", x1, y1, x2, y2, color [, width]},
 *                                 {"arc", x, y, r, from_deg, to_deg, color [, width]}, {"text", x, y, text, color [, size [, align]]}
 *                               (size 16 or 32: 32 when the large font has every letter; align
 *                               "left", "center" (on x) or "right" (ending at x))
 *                               (x, y in 0..239; colours by name or "#rrggbb")
 *   tone(freq, ms [, volume]) -> ok      a beep through the speaker (not while Jarvis speaks)
 *   melody({{freq, ms [, volume]}, ...}) -> ok   freq 0 = a rest; at most 64 notes, 8 s
 *   battery() -> percent | nil
 *   mic_level() -> 0..100 | nil   how loud it is around the badge now
 *   voice_level() -> 0..100       how loud Jarvis's voice is now (0 while it does not speak)
 *   brightness(percent) / brightness(nil)   the screen's backlight (5..100)
 *   store.get(key) -> value | nil, store.set(key, value | nil) -> true | false, reason
 *                               the app's own strings, kept on the badge across restarts, reboots and
 *                               updates (KABI_LIMIT_APP_STORE bytes in all; keys of 1..32 of A-Z a-z
 *                               0-9 _ . -); reason "full" or "unavailable" (no store: not a Kept app)
 *   Through Jarvis (on the Mac; fn(result) or fn(nil, error); false when it cannot be sent). The
 *   Mac decides what a program may do (server/jarvis/grants.py: camera, move, internet, speak,
 *   converse, commands); a call it was not granted gets fn(nil, "not allowed: ..."):
 *     say(text)                 Jarvis says it
 *     ask(prompt, fn)           an answer from Jarvis's language model (a request: 64 KB of JSON)
 *     jarvis(tool, args, fn)    a Jarvis tool: badge_face, status_get, time_now
 *     clock(fn)                 the local date and time {year, month, day, hour, min, sec, wday}
 *     remember(key, value) / recall(key, fn)   values kept on the Mac across restarts
 *     fetch(url, fn)            fn({status, type, body | json}): a public web page or API (GET)
 *     tell(text)                a whole turn, marked as coming from the program
 *     status(text)              a line in Jarvis's status note (what the program is doing); nil clears
 *     picture(url [, fn])       a picture on the screen instead of the face: the URL of a public
 *                               image; picture(nil) ends it
 *     command(name, description, fn)   a new tool for Jarvis's language model: when the wearer asks
 *                               for it, Jarvis calls fn(details) and uses what it returns;
 *                               command(name) removes it; 8 at most
 *   send(name, data) -> ok      a script_event to Jarvis (data: a table / number / string / bool,
 *                               at most 16 KB of JSON; what JSON cannot hold, or nested deeper than
 *                               8, becomes null). At most 20 at once, then 10 a second: false when
 *                               over that, or when the link's queue is full
 *   gfx: the frame buffer the script draws into and shows (realtime; colours as names, "#rrggbb"
 *   or 0xrrggbb). It is the whole round screen, 360 x 360; a script draws on a canvas in it: the
 *   240 x 240 square in the middle (the default), or the whole circle after gfx.canvas(360)
 *   (centre 180, 180; the corners are off the screen). Coordinates (and touch()) are the canvas's.
 *     gfx.canvas([size]) -> size, gfx.clear(color) (the whole screen: the ring around the square
 *     too), gfx.rect(x, y, w, h, color), gfx.pixels(x, y, w, h, rgb565_le_string),
 *     gfx.circle(x, y, radius, color [, filled [, width]]),
 *     gfx.line(x1, y1, x2, y2, color [, width]),
 *     gfx.arc(x, y, radius, from_deg, to_deg, color [, width]),
 *     gfx.roundrect(x, y, w, h, color [, radius]),
 *     gfx.indexed(x, y, w, h, byte_indices, rgb565_le_palette) (up to 256 colours),
 *     gfx.text(x, y, text, color [, size [, align]]) -> width (size 8 to 200 pixels; above 32 the
 *     large font scaled up), gfx.present() (shows what changed),
 *     gfx.compose(draw, ...) (publish once after draw succeeds; restores state on errors),
 *     gfx.release() (the face again). draw(shapes) above is Lua in the prelude, drawn with these.
 *   sys(op, ...) -> value       the system shell only (its host has sys): its calls into the kernel
 *   on("frame", function(dt_ms, n)) every display frame; touch() -> down, x, y (canvas pixels);
 *   imu() -> pitch, roll, yaw, gx, gy, gz, ax, ay, az, still: the badge held upright, screen toward
 *   the holder: pitch (tip) + = the top edge tips away, roll (tilt) + = the right side down, yaw
 *   (turn) + = turned right (drifts), degrees; gx..gz deg/s and ax..az g in the device frame (x
 *   right, y up the screen, z out of the screen toward the holder; az = -1 lying face down); nil
 *   without an IMU. on("gesture", function(name)): "shake", "tilt_left", "tilt_right",
 *   "tip_forward", "tip_back", "face_down" (the firmware's detectors; the motion library wraps them);
 *   perf() -> {fps, lua_ms, max_lua_ms, frames, over, touch_ms, screen_ms, memory_kb, instructions, draw_pixels}
 *   use(name) -> value            a library kept on the badge (Jarvis sends them): runs it once,
 *                               with the program's globals, and returns what it returns (true if
 *                               nothing); later calls return the same value. name: a-z, 0-9, _
 *   string, table, math, utf8, coroutine and the safe base functions
 *
 * Limits: memory (default 256 KB), VM instructions per call (default 20,000,000; pattern-matching
 * steps count too, with Lua built with LUA_BADGE), nested C calls (LUAI_MAXCCALLS, 40 on the
 * badge: each can take over 1 KB of C stack), timers (16), native graphics work
 * (16 full-screen pixel visits per call, including scanning and palette checks).
 * Frame callbacks default to 60,000 instructions; offscreen geometry is clipped before rasterization. A script over a limit gets a Lua error
 * in that call; errors are logged and reported, the badge carries on. Not thread-safe except
 * badge_script_event(): one task owns the script (on the badge, one with a large stack) and calls
 * badge_script_load() and badge_script_tick().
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
    BADGE_SCRIPT_DRAW_PIXELS = 16 * 360 * 360, /* native pixel visits per call */
    BADGE_SCRIPT_MAX_CODE = KABI_LIMIT_SCRIPT_CODE,     /* bytes of Lua source */
    /* The system shell's Lua heap (PSRAM, taken only as used; ~5 MB is free). At 512 KB the
       loaded shell peaked within 2 KB of its limit; tests keep half of this free after loading. */
    BADGE_SCRIPT_SHELL_MEMORY = 2 * 1024 * 1024,
};

typedef struct {
    uint32_t (*now_ms)(void *user);
    void (*log)(const char *line, void *user);
    void (*lock)(void *user);              /* guards the event queue (badge_script_event from other tasks) */
    void (*unlock)(void *user);
    /* Output. mood NULL = give the face back to the firmware. */
    void (*face)(const char *mood, void *user);
    bool (*send)(const char *name, const char *data_json, void *user);   /* false: not queued */
    /* show: text NULL hides it; ms 0 = until hidden. release: the script gave its screen back
       (gfx.release, draw(nil), or it went), after it presented with gfx. sound: JSON [[freq, ms,
       volume], ...], false when it cannot play now. battery: percent, -1 unknown. call: a request
       for Jarvis (answer with badge_script_reply), false when it cannot be sent. */
    void (*show)(const char *text, int ms, uint32_t rgb, void *user);
    void (*release)(void *user);
    bool (*sound)(const char *notes_json, void *user);
    int (*battery)(void *user);
    bool (*call)(int id, const char *op, const char *args_json, void *user);
    /* brightness: the screen's backlight in percent, -1 = back to the firmware's. mic_level: how
       loud the microphone hears it now, 0..100 (-1 unknown). */
    void (*brightness)(int percent, void *user);
    int (*mic_level)(void *user);
    /* voice_level: how loud Jarvis's voice is now, 0..100 (0 when it does not speak). */
    int (*voice_level)(void *user);
    /* The system shell's runtime only (NULL for a program): sys(op, ...) in Lua; args_json is a JSON
       array, the answer a malloc'd JSON value (freed by the caller) or NULL for nil. */
    char *(*sys)(const char *op, const char *args_json, void *user);
    /* The library `name`'s Lua source for use(): a malloc'd copy (freed by the caller) and its
       length, or NULL when the badge has none. */
    char *(*lib)(const char *name, size_t *len, void *user);
    /* The app's own store (store.get / store.set), kept on the badge; NULL: it has none. get copies
       the value into out (cap bytes, KABI_LIMIT_APP_STORE) and returns its length, -1 when absent.
       set: value NULL removes the key; 0 kept, 1 full, 2 no store. Memory only: never storage. */
    int (*store_get)(const char *key, char *out, size_t cap, void *user);
    int (*store_set)(const char *key, const char *value, size_t len, void *user);
    /* A script error (load or runtime), already logged: e.g. to tell Jarvis. */
    void (*error)(const char *message, void *user);
    void *(*realloc)(void *p, size_t size);   /* NULL = realloc / free; size 0 frees */
    /* The frame buffer (gfx): present copies the rectangle [x0, x1) x [y0, y1) of fb (360 x 360,
       RGB565: the whole screen) to the script's layer, until release. text
       draws UTF-8 text into fb (360 wide, RGB565) with its top-left at x, y, size in pixels, and
       returns its width (fb NULL: only measures); NULL where the platform has no fonts. */
    void (*present)(const uint16_t *fb, int x0, int y0, int x1, int y1, void *user);
    int (*text)(uint16_t *fb, int x, int y, const char *text, uint32_t rgb, int size, void *user);
    uint32_t (*now_us)(void *user);        /* for perf(); NULL = now_ms * 1000 */
    /* The head now: pitch, roll, yaw (deg), gyro x y z (deg/s), accel x y z (g), still (0/1); false: no IMU */
    bool (*imu)(float out[10], void *user);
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
   gives them on the script's canvas; at_ms when it
   last changed) and then the script's on("frame", dt_ms) handler, which draws with gfx and calls
   gfx.present(). From the owning task, once per display frame. */
void badge_script_touch(badge_script_t *s, bool down, int x, int y, uint32_t at_ms, bool cancelled);
void badge_script_frame(badge_script_t *s);
bool badge_script_wants_frames(badge_script_t *s);   /* it has an on("frame") handler */
/* Last Lua failure since load, or NULL. Borrowed under the VM lock. */
const char *badge_script_error(badge_script_t *s);
/* Calling touch() or registering a touch handler claims presses on the app canvas. */
bool badge_script_reads_touch(badge_script_t *s);
/* How long the last presented frame took from there to the screen (the host measures it). */
void badge_script_shown(badge_script_t *s, uint32_t present_to_screen_us);

char *badge_script_hit_map(badge_script_t *s, bool shell, int offset); /* caller frees */
bool badge_script_running(const badge_script_t *s);
/* The script's canvas in the frame buffer: its corner (60 for the square, 0 for the whole screen)
   and size (240 or 360). */
void badge_script_canvas(const badge_script_t *s, int *origin, int *size);
/* Owning task only: native UI pixels join the script's framebuffer and
   publication transaction. Coordinates are physical (360 square), RGB565
   in host byte order. Optional mask uses source-relative coordinates. */
bool badge_script_blit(badge_script_t *s, const uint16_t *pixels,
                       int x, int y, int w, int h,
                       bool (*mask)(int x, int y, void *user), void *user);
const char *badge_script_name(const badge_script_t *s);
size_t badge_script_memory(const badge_script_t *s);   /* bytes the script's Lua state holds */

void badge_script_free(badge_script_t *s);

#ifdef __cplusplus
}
#endif
