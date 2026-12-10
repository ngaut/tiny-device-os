/*
 * What the Jarvis client needs from the platform. jv_port_esp.c implements it on the badge
 * (FreeRTOS, NVS, esp_random); tests/host/jv_port_host.c implements it on a PC, so the same
 * client code runs against the real Jarvis server in tests.
 * Sockets are plain BSD sockets on both (lwIP on the badge).
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include "kernel_abi.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

uint32_t jv_now_ms(void);
/* How long a connection must last to count as healthy (its reconnect delay then starts over): 30 s
   on the badge; the host simulator lets a test shorten it (JV_STABLE_MS). */
uint32_t jv_stable_session_ms(void);
uint32_t jv_now_us(void);          /* microseconds, wrapping (for measuring) */
void jv_sleep_ms(uint32_t ms);
uint32_t jv_random(void);
void jv_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

/* A wake-up for a waiting task: jv_event_set from any task (one pending at most), jv_event_wait
   returns when it is set or after `ms`. */
typedef struct jv_event jv_event_t;
jv_event_t *jv_event_new(void);
void jv_event_set(jv_event_t *e);
void jv_event_wait(jv_event_t *e, uint32_t ms);

typedef struct jv_mutex jv_mutex_t;
jv_mutex_t *jv_mutex_new(void);
void jv_lock(jv_mutex_t *m);
void jv_unlock(jv_mutex_t *m);

/* The device key from pairing, kept across restarts (NVS on the badge). */
bool jv_key_load(char *buf, size_t size);
bool jv_key_save(const char *key);
void jv_key_erase(void);

/* The network is up (Wi-Fi joined, an address), so a failed discovery means no Jarvis rather
   than no Wi-Fi. */
bool jv_net_up(void);

/* The USB link: the badge plugged into the Mac running the USB bridge (scripts/usb_bridge.py), which
   carries one byte stream to Jarvis over the USB cable instead of Wi-Fi. up: the bridge was heard
   in the last 2 s. open: 0 once the bridge reached Jarvis, else -1. send: 0 or -1. recv: waits up
   to timeout_ms; bytes read (>0), 0 when none came, -1 when the stream is gone. One stream at a
   time, from one task. Platforms without it: up is false and the rest fail. */
bool jv_usb_up(void);
/* Explicit Cloud bridge advertisement for this exact configured TLS host. */
bool jv_usb_local_up(void);                     /* the Mac relays to its own Jarvis */
bool jv_usb_cloud_up(const char *host);
int jv_usb_open(const char *route, uint32_t timeout_ms);   /* route: "local" or "tls:<host>" */
int jv_usb_send(const void *data, size_t len);
int jv_usb_recv(void *buf, size_t cap, uint32_t timeout_ms);
void jv_usb_close(void);

/* TLS, for wss:// (a cloud Jarvis, port 443): the server's certificate checked against the platform's
   roots. NULL when it cannot connect, or has no TLS (the PC test badge). One thread per connection. */
void *jv_tls_open(const char *host, uint16_t port, uint32_t timeout_ms, bool via_usb);
int jv_tls_send(void *tls, const void *data, size_t len);                  /* 0, or -1 (gone) */
int jv_tls_recv(void *tls, void *buf, size_t cap, uint32_t timeout_ms);    /* >0 read, 0 nothing yet, -1 gone */
void jv_tls_close(void *tls);

/* The badge's script (Lua source, badge_script.h), kept across restarts. load: a heap copy in
   *code (free it), false if there is none. save: "" removes it. Not from a task whose stack is in
   PSRAM (jv_thread_start): flash writes need an internal-RAM stack. */
bool jv_script_store_load(char **code);
bool jv_script_store_save(const char *code);
/* Pause automatic launch by source digest. Empty digest clears the guard. */
bool jv_script_pause(char digest[65], bool write);

/* Named files Jarvis keeps on the badge (lua_runtime.c: the Lua libraries), kept across restarts.
   name: a-z, 0-9 and _ (24 at most). load: a heap copy (PSRAM, a NUL after the bytes) in *data
   and its length; false if there is none. save: len 0 removes it; false when it could not be kept
   (no appdata: the badge then holds it until the next restart). list: the names kept, written into
   names[max][25]; returns how many. Like the script store: not from a PSRAM-stack task. */
#define JV_FILE_NAME_MAX KABI_LIMIT_FILE_NAME
bool jv_file_load(const char *name, char **data, size_t *len);
bool jv_file_missing(const char *name);
bool jv_file_save(const char *name, const void *data, size_t len);
int jv_file_list(char names[][JV_FILE_NAME_MAX + 1], int max);

/* A task with a `stack`-byte stack that may be in slow memory (PSRAM on the badge: such a task
   must not touch flash). false when the platform has none. */
bool jv_thread_start(const char *name, void (*fn)(void *arg), void *arg, size_t stack);
/* Low-priority storage work: internal-RAM stack, safe while flash caches are disabled. */
bool jv_storage_thread_start(void (*fn)(void *arg), void *arg);

/* The script crash guard: jv_script_running(true) while a script runs. jv_script_crashed() is
   true (once, at start) when the badge restarted after a crash (panic, watchdog) while one ran. */
void jv_script_running(bool on);
bool jv_script_crashed(void);

/* Large buffers use PSRAM exclusively on the badge. Failure leaves internal memory for drivers. */
void *jv_alloc_big(size_t size);
/* realloc for many small blocks that need not be fast (a script's Lua state): PSRAM on the badge.
   size 0 frees. */
void *jv_realloc_slow(void *p, size_t size);

#ifdef __cplusplus
}
#endif
