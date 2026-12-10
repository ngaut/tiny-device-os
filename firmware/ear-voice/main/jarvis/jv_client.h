/*
 * The badge's side of protocol/PROTOCOL.md: find Jarvis on the LAN, pair once, then hold-to-talk
 * voice turns. Runs on one network task (jv_client_run never returns); the microphone, the UI
 * and the speaker talk to it through the thread-safe calls below.
 * Portable: the same code is tested on a PC against the real Jarvis server.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

struct cJSON;

typedef enum {
    JV_FINDING = 0,    /* looking for Jarvis on the LAN */
    JV_PAIRING,        /* detail = request code, then "approval" while the request waits on the admin page */
    JV_CONNECTING,
    JV_ONLINE,
    JV_OFFLINE,        /* detail = why; it retries by itself */
} jv_link_t;

typedef struct {
    const char *node;            /* KABI_NODE: "badge" */
    const char *fw;
    const char *caps_json;       /* JSON array, e.g. "[\"battery\"]" */
    const char *discovery_addr;  /* "255.255.255.255" on the badge */
    uint16_t discovery_port;     /* 8766 */
    uint32_t preroll_ms;         /* sound from just before the press, sent with the turn (300) */
    /* A Jarvis on the internet (wss://, port 443), tried before this network's: its host name into host
       ("" none). Asked before each connection, so a new one counts at once. NULL: none. */
    void (*server)(char *host, size_t size, void *user);

    /* Callbacks run on the network task except on_script/on_file, which run on
       a serialized storage worker with an internal-RAM stack. */
    void (*on_link)(jv_link_t link, const char *detail, void *user);
    void (*on_phase)(const char *phase, void *user);               /* listening / thinking / speaking / idle */
    void (*on_audio)(const int16_t *pcm, size_t samples, void *user);  /* Jarvis's voice, 16 kHz mono */
    void (*on_flush)(void *user);                                   /* drop queued playback */
    void (*on_text)(const char *kind, const char *text, void *user);  /* "transcript" / "reply" */
    /* A new script from Jarvis, its signature already checked (made with this badge's key for this
       connection, so nobody else can send one and an old one cannot be replayed). code "" = remove
       the script. Return NULL when it runs (and is kept), else the error; the client tells Jarvis.
       Then set the new hash with jv_client_script_hash(). */
    struct cJSON *(*kept_read)(const char *operation, const char **error, void *user); /* owned array or source string for the reply */
    const char *(*on_script)(const char *name, const char *code, void *user);
    void (*on_script_msg)(const char *data_json, void *user);        /* script_msg: data for the app */
    void (*on_shell_msg)(const char *data_json, void *user);         /* shell_msg: data for the system shell */
    /* wifi: a network to keep and join, or (forget set) one to forget; from the admin page, over this
       authenticated link. true = done. */
    bool (*on_wifi)(const char *ssid, const char *password, const char *forget, void *user);
    /* script_reply: Jarvis's answer to jv_client_script_call (ok: result JSON, else error JSON). */
    void (*on_script_reply)(int id, bool ok, const char *data_json, void *user);
    /* script_invoke: Jarvis's language model calls a command the script registered; the script
       answers with a script_call "result". */
    void (*on_script_invoke)(int id, const char *name, const char *args_json, void *user);
    /* script_picture: w x h RGB565 (little endian), base64, for the script's screen. */
    void (*on_script_picture)(int w, int h, const char *rgb565_base64, void *user);
    /* file: a file Jarvis keeps on this badge (the scripts' libraries), signed like a script (the
       name signed is "file:<name>"); len 0 = remove it. Return NULL when it is taken, else the
       error. Then set the new list with jv_client_files(). NULL: this badge takes no files. */
    const char *(*on_file)(const char *name, const char *data, size_t len, void *user);
    /* Is this a protected UI library? Supply hash only when the caller needs its effective digest. */
    bool (*managed_file)(const char *name, char hash[65], void *user);
    void *user;
} jv_config_t;

typedef struct jv_client jv_client_t;

jv_client_t *jv_client_new(const jv_config_t *config);

/* The network loop: discovery, pairing, connection, reconnects. Never returns. */
void jv_client_run(jv_client_t *c);

/* For the host test: run until online + idle for this long after the last turn, then return. */
void jv_client_run_for(jv_client_t *c, uint32_t ms);
/* Ends jv_client_run_for after the step in progress (the host simulator, on SIGTERM). */
void jv_client_stop(jv_client_t *c);

/* Any thread. Microphone samples, 16 kHz mono; kept as pre-roll while not talking. */
void jv_client_mic(jv_client_t *c, const int16_t *samples, size_t count);

/* Any thread. Start/stop a voice turn (wake detector or physical button).
   Stop seals the microphone sample boundary immediately. The transport drains
   that tail for at most 1 s between socket writes, then ends the turn; a slow
   connection may lose the unsent tail, but cannot keep uploading the live mic. */
void jv_client_talk(jv_client_t *c, bool down);

/* Any thread. One state field, value as JSON, e.g. ("battery", "87").
   Sent at once when online, and every field again after each (re)connect. Up to 8 keys. */
void jv_client_state(jv_client_t *c, const char *key, const char *value_json);



/* Text for Jarvis as if it had been said (a debug console). Sent from the network task when online;
   a newer text replaces one not sent yet. Any thread. */
void jv_client_text(jv_client_t *c, const char *text);

/* Any thread. Wake a backed-off connection without interrupting an active one. */
void jv_client_retry(jv_client_t *c);
/* Any thread. Forget the device key: the next connection pairs again. */
void jv_client_forget(jv_client_t *c);

/* SHA-256 (hex) of the script this badge runs, "" for none: sent in hello so Jarvis knows whether
   to send its own. Any thread. */
void jv_client_script_hash(jv_client_t *c, const char *hex);
/* Drop the outgoing VM's calls and hold new ones until its hash is published. */
void jv_client_script_loading(jv_client_t *c);

/* A motion gesture ("shake", "tilt_left", "face_down" ...: motion.h) for Jarvis (gesture {name}:
   standing instructions on them). The latest one is sent with the next outbox; offline it is
   dropped. Any thread. */
void jv_client_gesture(jv_client_t *c, const char *name);

/* The files this badge keeps, for hello ("files"): a JSON object {name: SHA-256 hex}, so Jarvis
   sends only what differs. Any thread. */
void jv_client_files(jv_client_t *c, const char *manifest_json);

/* Why no script runs (e.g. it was stopped after a crash), for Jarvis in hello ("script_note"): it
   then does not send its script by itself. Cleared when a script is accepted. Any thread. */
void jv_client_script_note(jv_client_t *c, const char *note);

/* A script_event for Jarvis (name, data as JSON), sent from the network task when online;
   wait (24, shared with script calls). false when it was dropped. Any thread. */
bool jv_client_event(jv_client_t *c, const char *name, const char *data_json);

/* A script's request for Jarvis (script_call {id, op, args}; it answers script_reply). false when
   offline or the queue (shared with script_event) is full. Any thread. */
bool jv_client_script_call(jv_client_t *c, int id, const char *op, const char *args_json);

bool jv_client_online(jv_client_t *c);

#ifdef __cplusplus
}
#endif
