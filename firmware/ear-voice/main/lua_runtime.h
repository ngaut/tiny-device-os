/*
 * The badge's two Lua states (firmware/common/badge_script), wired to Jarvis and the screen: the
 * kernel's side of abi/kernel.toml.
 *
 *   - The system shell owns sys(), routes button and touch events and draws system panels.
 *     Firmware supplies a recovery UI if no writable release is usable. Safe mode in kernel.c
 *     handles input if the shell fails.
 *   - The app runs in a separate sandbox: a Kept app, from Jarvis or USB. The Jarvis app that ran
 *     last starts at boot; a crash pauses that until a manual retry.
 *   - Each VM draws into its own layer. script_compose() combines them for the screen.
 *   - Both VMs share one task. app_catalog runs storage jobs on an internal-RAM stack.
 *     app_preview uses a separate task for grid images. Only the shell paints the grid.
 *
 * Portable: the badge and the PC test badge (tests/host/badge_sim.c). SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "jv_client.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Before jv_client_run (from a task with an internal-RAM stack): starts the script task, the shell
   and the kept app, so hello names them. */
void script_init(jv_client_t *client);

/* Trusted USB only. Caller owns the bytes. 1 installed, 2 recovered,
   252 busy, 253 startup failed, 254 save failed, 255 invalid. */
uint8_t script_install_ui(const char *digest, const char *data, size_t len);

/* jv_config_t callbacks (the network task). */
struct cJSON *script_kept_read(const char *operation, const char **error, void *user);
const char *script_on_script(const char *name, const char *code, void *user);   /* the app */
void script_on_message(const char *data_json, void *user);                     /* script_msg: the app */
void script_on_shell_message(const char *data_json, void *user);               /* shell_msg: the shell */
void script_on_reply(int id, bool ok, const char *data_json, void *user);
void script_on_invoke(int id, const char *name, const char *args_json, void *user);
const char *script_on_file(const char *name, const char *data, size_t len, void *user);
bool script_managed_file(const char *name, char hash[65], void *user);

/* What only the kernel has. Any may be NULL. talk: hold-to-talk down / up; gesture: tell Jarvis. */
typedef struct {
    bool (*sound)(const char *notes_json);   /* [[freq, ms, volume], ...]; false = not now */
    int (*battery)(void);                    /* percent, -1 unknown */
    void (*brightness)(int percent);         /* the backlight, -1 = the kernel's own */
    int (*mic_level)(void);                  /* 0..100, -1 unknown */
    void (*talk)(bool on);
    int (*voice_replies)(int enabled);       /* -1 reads, 0/1 sets spoken replies (now; the shell keeps the choice) */
    bool (*wake_ready)(void);                /* local hands-free recognition available */
    bool (*playback_busy)(void);             /* queued/playing speech: defer shell reload */
    void (*gesture)(const char *name);
    int (*volume)(int percent);             /* -1 reads the level, 0..100 sets it (0: muted) */
    bool (*wifi_retry)(void);
    bool (*wifi_edit)(const char *ssid, const char *password);
    void (*forget)(void);                    /* pair again */
    size_t (*wifi_state)(char *out, size_t n);   /* the networks, as wifi.h (the setup password too) */
    void (*wifi_setup)(bool on);             /* the setup hotspot */
    void (*wifi_scan)(void);                 /* listen for networks ("nearby" in wifi_state) */
    bool (*wifi_join)(const char *ssid, const char *password);   /* keep and join ("": a kept one's own) */
    bool (*wifi_forget)(const char *ssid);
    bool (*jarvis_host)(const char *host);   /* which Jarvis: "" this Mac (USB or the network), else a Cloud host */
    void (*sensors)(int who, bool imu, bool mic);   /* who 0: the shell (sys('sensors')), 1: the app (its imu) */
    void (*shell_event)(const char *event, const char *args_json);   /* JSON events for the shell (the PC test badge prints them) */
} script_hooks_t;
void script_set_hooks(const script_hooks_t *hooks);

/* Events. script_event: both (link, phase, text); the others one of them. args_json: a JSON array of
   the handler's arguments (NULL = none). Any task. */
void script_event(const char *event, const char *args_json);
void script_shell_event(const char *event, const char *args_json);
void script_app_event(const char *event, const char *args_json);

/* Input for the shell (the kernel's task): a finger on the screen (state 1 down, 2 moved, 0 up; x, y
   on the 240 x 240 square in the middle, outside it on the ring: -60..299) and the power key (down /
   up, held ms). */
void script_finger(int state, int x, int y);
void script_key(bool down, uint32_t held_ms);
/* The input now (the kernel's task, every read): for the shell's sys("input"), so a timer that ran
   late cannot take a press that has ended for one still held. */
void script_input_now(bool finger, bool key);

/* The kernel advances independent frame clocks. UINT32_MAX means no frame
   deadline. Events and timers still run on the script task (script_tick on PC). */
void script_frame(void);
void script_tick(void);
uint32_t script_frame_wait_us(void);
void script_frame_report(void);
void script_set_wake(void (*fn)(void), void (*draw)(void));  /* called when there is something new: a picture, an action, a rate */
bool script_shell_running(void);
void script_voice_level(int level);      /* Jarvis's voice now, 0..100: voice_level() (the kernel's task) */

/* The screen. Each layer is the whole round screen, 360 x 360 (a script draws on a canvas in it:
   the square in the middle, or all of it). Layers: SHELL (the shell's alone), APP (the app's),
   APP_OVER (the app's with the shell's over it, but where the shell drew #ff00ff). script_compose:
   what changed since last time, put together: up to SCRIPT_RECTS rectangles {x0, y0, x1, y1} (x1/y1
   exclusive), their pixels one after another in out, row by row, in the display's byte order;
   returns how many (0: nothing changed). */
enum { SCRIPT_RECTS = 4 };
enum { SCRIPT_LAYERS_SHELL, SCRIPT_LAYERS_APP, SCRIPT_LAYERS_APP_OVER };
void script_layers(int mode);            /* (safe mode; the shell says it with sys("layers")) */
int script_layers_now(void);
/* One consumer with a persistent full-screen workspace. Its pointer may
   rotate with the app layer. On success, finish every transfer before
   composing again, even if the LCD write failed. */
int script_compose(uint16_t **out, int rects[SCRIPT_RECTS][4]);
void script_transfer_done(uint16_t **out);
/* Read-only full 360x360 frame in display byte order. Does not acknowledge damage. */
bool script_screen_snapshot(uint16_t *out);
/* The running app's own layer for Jarvis to look at: SCRIPT_PICTURE x SCRIPT_PICTURE pixels (half
   size), RGB565 little endian, two bytes each. false while no app holds the screen. */
enum { SCRIPT_PICTURE = 180 };
bool script_app_picture(uint8_t *out);
/* Caller frees JSON. No credentials, transcripts or app source. */
char *script_debug_hit_map(void);
char *script_debug_state(void);
/* USB debug: {"slot":n,"source":...} for the app on screen (its Lua source), or NULL with none. */
char *script_debug_source(void);
bool script_debug_tilt(int pitch,int roll,int ms);
/* USB debug: a made-up gesture motion (shake, tilt_left, tilt_right, tip_forward, tip_back, face_down) for the
   shell's detector and the app, 1.6 s; a made-up microphone level (0..100) for ms (0..5000). */
bool script_debug_move(const char *name);
bool script_debug_mic(int level, int ms);
/* Safe mode draws the shell's layer itself: the rectangle of fb (360 x 360 RGB565) to that layer. */
void script_safe_present(const uint16_t *fb, int x0, int y0, int x1, int y1);
/* The scripts' font: text draws (gfx.text: text_square), has tells whether it draws every letter (gfx._has). */
void script_set_font(int (*text)(uint16_t *fb, const int clip[4], int x, int y, const char *text, uint32_t rgb, int size),
                     bool (*has)(const char *text, int size));
/* The screen's level the shell set (60 until it does): the kernel lights the first picture at it. */
int script_light(void);
bool script_app_screen(void);            /* the app shows something of its own */

/* What the shell asked for that needs the kernel's task (flash, power): one at a time, NULL = none.
   "home" (the app stops), "off" (power off when the key is let go), "sleep". */
const char *script_take_action(void);
/* Stop the app and preserve stored sources. Called on the kernel task. */
void script_home(void);

#ifdef __cplusplus
}
#endif
