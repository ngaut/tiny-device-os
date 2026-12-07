/* See jv_client.h. SPDX-License-Identifier: Apache-2.0 */
#include "jv_client.h"
#include "kernel_abi.h"

#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>

#include "cJSON.h"
#include "jv_crypto.h"
#include "jv_port.h"
#include "jv_ws.h"

#define RATE 16000
#define FRAME 320                    /* 20 ms of samples per uplink frame */
#define UPLINK_BURST 2               /* yield to incoming messages after at most 40 ms of audio */
#define UPLINK_DRAIN_MS 1000         /* stop may drain a sealed tail, never chase the live mic */
#define RING (RATE * 3)              /* 3 s of microphone history */
#define EVENTS 24                    /* a script's sends and requests waiting for the network task */
#define RX_CAP KABI_LIMIT_RX_FRAME          /* includes JSON escaping and the frame header */
#define KEY_MAX 128
#define MAX_HOSTS 4
#define DEVICE_LEN 12                /* hex id from pairing */
#define SECRET_LEN 64                /* hex key from pairing */
#define STATE_KEYS 8

typedef enum { S_DONE, S_STABLE, S_UNREACHABLE, S_UNKNOWN, S_DENIED, S_IMPOSTOR, S_REPLACED } session_end_t;

struct jv_client {
    jv_config_t c;
    jv_mutex_t *mu;
    /* microphone ring: written by the mic task, read by the network task */
    int16_t *ring;
    uint64_t wr, rd;                 /* sample counters, rd only meaningful while talking */
    bool want_talk, talking, forget, retry;
    bool stop_pending;
    uint64_t stop_wr;                /* exclusive sample boundary captured on release */
    uint32_t stop_at;
    struct { char key[16]; char value[400]; bool dirty; } state[STATE_KEYS];   /* (value: JSON) */
    char caps[128];
    char typed[512];                 /* text typed for Jarvis (jv_client_text), "" if none */
    char gesture[16];                /* a motion gesture for Jarvis (jv_client_gesture), "" if none */
    /* script_event (call 0) or script_call (call = its id, name = the op); heap data; name "" = free */
    struct { char name[48]; char *data; int call; } events[EVENTS];
    char script_hash[65];            /* of the running script, "" = none (hello) */
    bool script_loading;
    char *files;                     /* {name: hash} of the files kept (hello), heap; NULL = none yet */
    bool files_dirty;
    char script_note[96];            /* why none runs, for Jarvis (hello "script_note"), "" = nothing */
    char cnonce[33], snonce[33];     /* this connection's handshake: script signatures name them */
    bool online;
    bool voice_active;              /* network task: do not switch transports mid-turn */
    /* One bounded, acknowledged storage operation. No flash or Lua load on
       the transport task. Generation prevents replies crossing reconnects. */
    jv_event_t *storage_wake;
    bool storage_started, storage_busy, storage_pending;
    unsigned generation, storage_generation, reply_generation;
    bool storage_script;
    char storage_name[72], storage_hash[65];
    char *storage_data;
    size_t storage_len;
    cJSON *storage_reply;
    bool replaced;                   /* Jarvis said another connection of this node took over */
    /* network task only */
    char device[DEVICE_LEN + 1];     /* from pairing; "" = not paired */
    char key[SECRET_LEN + 1];
    char session_key[SECRET_LEN + 1];
    char *resume_token; /* Encrypted by the Cloud, held only in RAM. */
    char resume_host[64], resume_device[32];
    char hosts[MAX_HOSTS][64];       /* the cloud Jarvis, or every Jarvis that answered discovery */
    uint16_t ports[MAX_HOSTS];
    int nhosts;
    char host[64];
    uint16_t port;
    jv_ws_t ws;
    bool waiting_ip;               /* state transition, independent of transport polling */
    uint32_t backoff_ms;
    uint32_t run_until;              /* host test: 0 = forever */
};

static int send_json(jv_client_t *c, cJSON *j);
static void storage_task(void *arg);
static int flush_storage_reply(jv_client_t *c);
static void add_files(jv_client_t *c, cJSON *message);

static void report(jv_client_t *c, jv_link_t l, const char *detail)
{
    if (c->c.on_link) c->c.on_link(l, detail ? detail : "", c->c.user);
}

jv_client_t *jv_client_new(const jv_config_t *config)
{
    /* The session catalog, JSON state and event slots do not need DMA memory.
       TLS needs contiguous internal SRAM while uploading a voice turn. */
    jv_client_t *c = jv_alloc_big(sizeof *c);
    if (!c) return NULL;
    memset(c, 0, sizeof *c);
    c->c = *config;
    snprintf(c->caps, sizeof c->caps, "%s", config->caps_json ? config->caps_json : "[]");
    if (!c->c.preroll_ms) c->c.preroll_ms = 300;
    if (!c->c.discovery_port) c->c.discovery_port = 8766;
    c->mu = jv_mutex_new();
    c->storage_wake = jv_event_new();
    c->ring = jv_alloc_big(RING * sizeof(int16_t));
    c->ws.fd = -1;
    if (!c->mu || !c->ring) {
        free(c);
        return NULL;
    }
    if (c->storage_wake && (config->on_file || config->on_script))
        c->storage_started = jv_storage_thread_start(storage_task,c);
    return c;
}

void jv_client_mic(jv_client_t *c, const int16_t *s, size_t n)
{
    jv_lock(c->mu);
    for (size_t i = 0; i < n; i++) {
        c->ring[(c->wr + i) % RING] = s[i];
    }
    c->wr += n;
    if (c->talking && c->wr - c->rd > RING) {
        c->rd = c->wr - RING;          /* the network fell behind by 3 s: drop the oldest */
    }
    jv_unlock(c->mu);
}

void jv_client_talk(jv_client_t *c, bool down)
{
    jv_lock(c->mu);
    if (!down && c->talking && !c->stop_pending) {
        c->stop_pending = true;
        c->stop_wr = c->wr;
        c->stop_at = jv_now_ms();
    }
    c->want_talk = down;
    jv_unlock(c->mu);
}

void jv_client_state(jv_client_t *c, const char *key, const char *value)
{
    if (strlen(value) >= sizeof c->state[0].value) return;   /* cut JSON would break the message */
    jv_lock(c->mu);
    int slot = -1;
    for (int i = 0; i < STATE_KEYS && slot < 0; i++) {
        if (strcmp(c->state[i].key, key) == 0) slot = i;
    }
    for (int i = 0; i < STATE_KEYS && slot < 0; i++) {
        if (!c->state[i].key[0]) slot = i;
    }
    if (slot >= 0) {
        snprintf(c->state[slot].key, sizeof c->state[slot].key, "%s", key);
        snprintf(c->state[slot].value, sizeof c->state[slot].value, "%s", value);
        c->state[slot].dirty = true;
    }
    jv_unlock(c->mu);
}

static bool app_call(int id) { return id > 0 && id < KABI_LIMIT_SHELL_CALL_BASE; }

void jv_client_script_loading(jv_client_t *c)
{
    jv_lock(c->mu);
    c->script_loading = true;
    for (int i = 0; i < EVENTS; i++) {
        if (!app_call(c->events[i].call)) continue;
        free(c->events[i].data);
        memset(&c->events[i], 0, sizeof c->events[i]);
    }
    jv_unlock(c->mu);
}

void jv_client_script_hash(jv_client_t *c, const char *hex)
{
    jv_lock(c->mu);
    snprintf(c->script_hash, sizeof c->script_hash, "%s", hex ? hex : "");
    c->script_loading = false;
    jv_unlock(c->mu);
}

void jv_client_files(jv_client_t *c, const char *manifest_json)
{
    char *copy = manifest_json ? strdup(manifest_json) : NULL;
    jv_lock(c->mu);
    free(c->files);
    c->files = copy;
    c->files_dirty = true;
    jv_unlock(c->mu);
}

void jv_client_script_note(jv_client_t *c, const char *note)
{
    jv_lock(c->mu);
    snprintf(c->script_note, sizeof c->script_note, "%s", note ? note : "");
    jv_unlock(c->mu);
}

static bool queue_event(jv_client_t *c, const char *name, const char *data_json, int call);

bool jv_client_event(jv_client_t *c, const char *name, const char *data_json)
{
    return queue_event(c, name, data_json, 0);
}

bool jv_client_script_call(jv_client_t *c, int id, const char *op, const char *args_json)
{
    return c->online && id > 0 && queue_event(c, op, args_json, id);     /* offline: no one would answer */
}

static bool queue_event(jv_client_t *c, const char *name, const char *data_json, int call)
{
    bool queued = false;
    jv_lock(c->mu);
    for (int i = 0; i < EVENTS && !queued; i++) {
        if (c->events[i].name[0]) continue;
        const char *d = data_json && *data_json ? data_json : "null";
        size_t n = strlen(d) + 1;
        c->events[i].data = n > 256 ? jv_alloc_big(n) : malloc(n);     /* up to 4 KB: PSRAM */
        if (!c->events[i].data) break;
        memcpy(c->events[i].data, d, n);
        snprintf(c->events[i].name, sizeof c->events[i].name, "%s", name);
        c->events[i].call = call;
        queued = true;
    }
    jv_unlock(c->mu);
    return queued;
}

void jv_client_text(jv_client_t *c, const char *text)
{
    jv_lock(c->mu);
    snprintf(c->typed, sizeof c->typed, "%s", text ? text : "");
    jv_unlock(c->mu);
}

void jv_client_gesture(jv_client_t *c, const char *name)
{
    jv_lock(c->mu);
    snprintf(c->gesture, sizeof c->gesture, "%s", name ? name : "");
    jv_unlock(c->mu);
}

static cJSON *msg_new(const char *type);
static int send_json(jv_client_t *c, cJSON *j);

/* Network task: the pending state fields, text, gesture and script events as messages. all = every
   field (after connect). */
static int flush_outbox(jv_client_t *c, bool all)
{
    if (flush_storage_reply(c)<0) return -1;
    jv_lock(c->mu);
    bool files_dirty=c->files_dirty;
    c->files_dirty=false;
    jv_unlock(c->mu);
    if (files_dirty) {
        cJSON *state=cJSON_CreateObject();
        cJSON_AddNumberToObject(state,"v",1);
        cJSON_AddStringToObject(state,"type",KABI_MSG_STATE);
        add_files(c,state);
        if (send_json(c,state)<0) return -1;
    }
    static char buf[4096];                 /* network task only; 8 keys of 16 + 400 bytes and the caps fit */
    int n = snprintf(buf, sizeof buf, "{\"v\":1,\"type\":\"" KABI_MSG_STATE "\"");
    bool any = false;
    jv_lock(c->mu);
    for (int i = 0; i < STATE_KEYS; i++) {
        if (c->state[i].key[0] && (all || c->state[i].dirty) && n < (int)sizeof buf - 80) {
            n += snprintf(buf + n, sizeof buf - (size_t)n, ",\"%s\":%s", c->state[i].key, c->state[i].value);
            any = true;
        }
        c->state[i].dirty = false;
    }
    char typed[sizeof c->typed], gesture[sizeof c->gesture];
    snprintf(typed, sizeof typed, "%s", c->typed);
    c->typed[0] = 0;
    snprintf(gesture, sizeof gesture, "%s", c->online ? c->gesture : "");   /* (offline: dropped, not kept) */
    c->gesture[0] = 0;
    cJSON *events[EVENTS] = {0};
    for (int i = 0; i < EVENTS; i++) {
        if (!c->events[i].name[0]) continue;
        bool app = app_call(c->events[i].call);
        if (app && c->script_loading) continue;
        cJSON *e = cJSON_CreateObject();
        cJSON_AddNumberToObject(e, "v", 1);
        cJSON *d = cJSON_Parse(c->events[i].data);
        if (c->events[i].call) {
            cJSON_AddStringToObject(e, "type", KABI_MSG_SCRIPT_CALL);
            cJSON_AddNumberToObject(e, "id", c->events[i].call);
            if (app) cJSON_AddStringToObject(e, "hash", c->script_hash);
            cJSON_AddStringToObject(e, "op", c->events[i].name);
            cJSON_AddItemToObject(e, "args", d ? d : cJSON_CreateObject());
        } else {
            cJSON_AddStringToObject(e, "type", KABI_MSG_SCRIPT_EVENT);
            cJSON_AddStringToObject(e, "name", c->events[i].name);
            cJSON_AddItemToObject(e, "data", d ? d : cJSON_CreateNull());
        }
        events[i] = e;
        free(c->events[i].data);
        c->events[i].data = NULL;
        c->events[i].name[0] = 0;
    }
    jv_unlock(c->mu);
    int r = 0;
    if (any) {
        snprintf(buf + n, sizeof buf - (size_t)n, "}");
        r = jv_ws_send(&c->ws, JV_WS_TEXT, buf, strlen(buf));
    }
    if (gesture[0] && r >= 0) {
        cJSON *g = msg_new(KABI_MSG_GESTURE);
        cJSON_AddStringToObject(g, "name", gesture);
        if (send_json(c, g) < 0) r = -1;
    }
    if (typed[0] && r >= 0) {
        cJSON *t = msg_new(KABI_MSG_TEXT);
        cJSON_AddStringToObject(t, "text", typed);
        if (send_json(c, t) < 0) r = -1;
    }
    for (int i = 0; i < EVENTS; i++) {
        if (!events[i]) continue;
        if (r < 0) cJSON_Delete(events[i]);
        else if (send_json(c, events[i]) < 0) r = -1;
    }
    return r < 0 ? -1 : 0;
}

void jv_client_forget(jv_client_t *c)
{
    jv_lock(c->mu);
    c->forget = true;
    jv_unlock(c->mu);
}

void jv_client_retry(jv_client_t *c)
{
    jv_lock(c->mu);
    c->retry = true;
    jv_unlock(c->mu);
}

bool jv_client_online(jv_client_t *c)
{
    return c->online;
}

/* ------------------------------------------------------------------ discovery */
/* Every host that answers within the window: a device that merely answers discovery cannot
   pass the handshake (it cannot prove the key), so the badge tries each until one does. */
static bool discover(jv_client_t *c)
{
    c->nhosts = 0;
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) return false;
    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &one, sizeof one);
    struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(c->c.discovery_port)};
    inet_pton(AF_INET, c->c.discovery_addr, &to.sin_addr);
    char msg[128];
    int n = snprintf(msg, sizeof msg, "{\"v\":1,\"type\":\"" KABI_MSG_DISCOVER "\",\"node\":\"%s\"}", c->c.node);
    for (int attempt = 0; attempt < 3 && !c->nhosts; attempt++) {
        sendto(fd, msg, (size_t)n, 0, (struct sockaddr *)&to, sizeof to);
        uint32_t until = jv_now_ms() + 700;
        while ((int32_t)(until - jv_now_ms()) > 0 && c->nhosts < MAX_HOSTS) {
            fd_set set;
            FD_ZERO(&set);
            FD_SET(fd, &set);
            struct timeval tv = {0, 100000};
            if (select(fd + 1, &set, NULL, NULL, &tv) <= 0) continue;
            char buf[256];
            struct sockaddr_in from;
            socklen_t fl = sizeof from;
            ssize_t r = recvfrom(fd, buf, sizeof buf - 1, 0, (struct sockaddr *)&from, &fl);
            if (r <= 0) continue;
            buf[r] = 0;
            cJSON *j = cJSON_Parse(buf);
            const cJSON *t = cJSON_GetObjectItem(j, "type"), *p = cJSON_GetObjectItem(j, "port");
            if (cJSON_IsString(t) && strcmp(t->valuestring, KABI_MSG_HERE) == 0 && cJSON_IsNumber(p)
                && p->valueint > 0 && p->valueint < 65536) {
                char ip[48];
                inet_ntop(AF_INET, &from.sin_addr, ip, sizeof ip);
                bool seen = false;
                for (int i = 0; i < c->nhosts; i++) {
                    seen |= strcmp(c->hosts[i], ip) == 0 && c->ports[i] == (uint16_t)p->valueint;
                }
                if (!seen) {
                    snprintf(c->hosts[c->nhosts], sizeof c->hosts[0], "%s", ip);
                    c->ports[c->nhosts++] = (uint16_t)p->valueint;
                    if (c->nhosts == 1) until = jv_now_ms() + 300;       /* a little longer for others */
                }
            }
            cJSON_Delete(j);
        }
    }
    close(fd);
    return c->nhosts > 0;
}

/* Stored as "<device>:<key>" in one NVS entry. */
static void load_key(jv_client_t *c)
{
    char buf[KEY_MAX];
    c->device[0] = c->key[0] = 0;
    if (!jv_key_load(buf, sizeof buf)) return;
    char *colon = strchr(buf, ':');
    if (!colon || colon - buf != DEVICE_LEN || strlen(colon + 1) != SECRET_LEN) return;   /* old or damaged */
    memcpy(c->device, buf, DEVICE_LEN);
    c->device[DEVICE_LEN] = 0;
    snprintf(c->key, sizeof c->key, "%s", colon + 1);
}

static bool save_key(jv_client_t *c, const char *device, const char *key)
{
    if (strlen(device) != DEVICE_LEN || strlen(key) != SECRET_LEN) return false;
    char buf[KEY_MAX];
    snprintf(buf, sizeof buf, "%s:%s", device, key);
    if (!jv_key_save(buf)) return false;
    snprintf(c->device, sizeof c->device, "%s", device);
    snprintf(c->key, sizeof c->key, "%s", key);
    return true;
}

/* ------------------------------------------------------------------ sending */
static int send_json(jv_client_t *c, cJSON *j)
{
    char *s = cJSON_PrintUnformatted(j);
    cJSON_Delete(j);
    if (!s) return -1;
    int r = jv_ws_send(&c->ws, JV_WS_TEXT, s, strlen(s));
    free(s);
    return r;
}

static cJSON *msg_new(const char *type)
{
    cJSON *j = cJSON_CreateObject();
    cJSON_AddNumberToObject(j, "v", 1);
    cJSON_AddStringToObject(j, "type", type);
    return j;
}

static int send_turn(jv_client_t *c, const char *action)
{
    cJSON *j = msg_new(KABI_MSG_TURN);
    cJSON_AddStringToObject(j, "action", action);
    return send_json(c, j);
}

/* Bounded producer/consumer work. Return 1 when the sealed turn is drained,
   0 when more work may remain, -1 on transport failure. The microphone keeps
   running for wake detection after release; those samples belong to no turn. */
static int pump_mic(jv_client_t *c)
{
    uint8_t frame[1 + FRAME * 2];
    frame[0] = 0x01;
    for (int sent = 0; sent < UPLINK_BURST; sent++) {
        size_t n;
        jv_lock(c->mu);
        bool stopping = c->stop_pending;
        uint64_t end = stopping ? c->stop_wr : c->wr;
        /* Ring overrun can advance rd past a sealed stop boundary. */
        uint64_t have = end > c->rd ? end - c->rd : 0;
        if (stopping && jv_now_ms() - c->stop_at >= UPLINK_DRAIN_MS) {
            if (have) c->rd = end;
            jv_unlock(c->mu);
            if (have) jv_log("uplink: discarded %u ms of unsent audio at stop deadline",
                             (unsigned)(have * 1000 / RATE));
            return 1;
        }
        n = have >= FRAME ? FRAME : (stopping ? (size_t)have : 0);
        for (size_t i = 0; i < n; i++) {
            int16_t v = c->ring[(c->rd + i) % RING];
            frame[1 + 2 * i] = (uint8_t)(v & 0xFF);          /* little-endian on the wire */
            frame[2 + 2 * i] = (uint8_t)((uint16_t)v >> 8);
        }
        c->rd += n;
        jv_unlock(c->mu);
        if (!n) return stopping ? 1 : 0;
        if (jv_ws_send(&c->ws, JV_WS_BINARY, frame, 1 + n * 2) < 0) return -1;
    }
    return 0;
}

/* ------------------------------------------------------------------ receiving */
static int on_cmd(jv_client_t *c, const cJSON *j)
{
    const cJSON *id = cJSON_GetObjectItem(j, "id"), *name = cJSON_GetObjectItem(j, "name");
    const cJSON *args = cJSON_GetObjectItem(j, "args");
    cJSON *a = msg_new(KABI_MSG_ACK);
    cJSON_AddItemToObject(a, "id", cJSON_Duplicate(id, 0));
    if (cJSON_IsString(name) && strcmp(name->valuestring, "badge_face") == 0) {
        const cJSON *mood = cJSON_GetObjectItem(args, "mood");
        bool ok = cJSON_IsString(mood) && c->c.on_face && c->c.on_face(mood->valuestring, c->c.user);
        cJSON_AddBoolToObject(a, "ok", ok);
        if (ok) {
            cJSON *r = cJSON_AddObjectToObject(a, "result");
            cJSON_AddStringToObject(r, "mood", mood->valuestring);
        } else {
            cJSON_AddStringToObject(a, "error", "unknown mood");
        }
    } else {
        cJSON_AddBoolToObject(a, "ok", false);
        cJSON_AddStringToObject(a, "error", "not available on this badge");
    }
    return send_json(c, a);
}

static const char *str_of(const cJSON *j, const char *name);

/* What Jarvis sends the badge to keep (PROTOCOL.md "script", "file") is signed with this
   badge's key over this connection's nonces, what it is ("<node>", "file:<name>")
   and the SHA-256 of its content: only the Jarvis that proved itself in the handshake can send it,
   one kind cannot stand for another (a node name has no ':'), and an old message cannot be
   replayed on a later connection. hash: the content's SHA-256 (hex). */
static bool signed_by_jarvis(jv_client_t *c, const char *what, const char *hash, const char *sig)
{
    char msg[256], mac[65];
    snprintf(msg, sizeof msg, "jarvis-script:%s:%s:%s:%s", c->snonce, c->cnonce, what, hash);
    jv_hmac_hex(c->session_key, msg, mac);
    return jv_equal(mac, sig);
}

/* a-z, 0-9 and _, starting with a letter, 24 at most: a file's name */
static bool valid_file_name(const char *s)
{
    size_t n = strlen(s);
    if (!n || n > 24 || s[0] < 'a' || s[0] > 'z') return false;
    for (; *s; s++)
        if (!((*s >= 'a' && *s <= 'z') || (*s >= '0' && *s <= '9') || *s == '_')) return false;
    return true;
}

/* A base64 field decoded into PSRAM (a NUL after the bytes): NULL when there is no memory. */
static uint8_t *decode_b64(const char *b64, size_t *len)
{
    size_t max = strlen(b64) / 4 * 3 + 3;
    uint8_t *out = jv_alloc_big(max + 1);
    if (!out) return NULL;
    *len = jv_base64_decode(b64, out, max);
    out[*len] = 0;
    return out;
}

/* Result ownership moves from the worker to the network loop. */
static cJSON *storage_result(jv_client_t *c, bool script, const char *name,
                            const char *hash, const char *error)
{
    cJSON *a=msg_new(script ? KABI_MSG_SCRIPT_STATUS : KABI_MSG_FILE_STATUS);
    cJSON_AddStringToObject(a,"name",name);
    cJSON_AddBoolToObject(a,"ok",!error);
    if (error) cJSON_AddStringToObject(a,"error",error);
    if (script && (!strcmp(name,"catalog") || !strncmp(name,"source@",7) || !strncmp(name,"stage@",6))) {
        if (!error && !strncmp(name,"stage@",6)) cJSON_AddStringToObject(a,"staged",hash);
    } else if (script) {
        if (!error) cJSON_AddBoolToObject(a,"startup_checked",true);
        jv_lock(c->mu);
        cJSON_AddStringToObject(a,"hash",c->script_hash);
        cJSON_AddStringToObject(a,"note",c->script_note);
        jv_unlock(c->mu);
    } else if (!error) cJSON_AddStringToObject(a,"hash",hash);
    return a;
}

static const char *queue_storage(jv_client_t *c, bool script, const char *name,
                                 char **data, size_t len, const char *hash)
{
    if (!c->storage_started) return "storage worker unavailable";
    if (len > (script ? KABI_LIMIT_SCRIPT_CODE : KABI_LIMIT_FILE_BYTES)) return "source exceeds storage limit";
    jv_lock(c->mu);
    if (c->storage_busy) { jv_unlock(c->mu); return "storage busy; retry after acknowledgement"; }
    /* The parsed text (or decoded binary) is already owned and terminated.
       Move it to the worker before the network task destroys the envelope. */
    c->storage_data = *data;
    *data = NULL;
    c->storage_busy=c->storage_pending=true;
    c->storage_len=len; c->storage_script=script;
    c->storage_generation=c->generation;
    snprintf(c->storage_name,sizeof c->storage_name,"%s",name);
    snprintf(c->storage_hash,sizeof c->storage_hash,"%s",len ? hash : "");
    jv_unlock(c->mu);
    jv_event_set(c->storage_wake);
    return NULL;
}

static void storage_task(void *arg)
{
    jv_client_t *c=arg;
    for (;;) {
        jv_event_wait(c->storage_wake,1000);
        jv_lock(c->mu);
        bool pending=c->storage_pending;
        c->storage_pending=false;
        bool current=c->online && c->storage_generation==c->generation;
        jv_unlock(c->mu);
        if (!pending) continue;
        const char *error=NULL;
        uint32_t started=jv_now_ms();
        cJSON *source=NULL;
        bool catalog=c->storage_script && !strcmp(c->storage_name,"catalog");
        bool reading=catalog || (c->storage_script && !strncmp(c->storage_name,"source@",7));
        if (current && reading) {
            if (!c->storage_len && c->c.kept_read)
                source=c->c.kept_read(c->storage_name,&error,c->c.user);
            if (!source && !error) error="Revision unavailable in Kept.";
        } else if (current) {
            error=c->storage_script ? c->c.on_script(c->storage_name,c->storage_data,c->c.user) :
                c->c.on_file(c->storage_name,c->storage_data,c->storage_len,c->c.user);

        }
        cJSON *reply=current ? storage_result(c,c->storage_script,c->storage_name,c->storage_hash,error) : NULL;
        if (source && reply) {
            if (cJSON_AddItemToObjectCS(reply, catalog ? "apps" : "source", source)) {
                source = NULL; /* reply now owns the snapshot */
            } else {
                cJSON_Delete(reply);
                error="Insufficient memory to send Kept data.";
                reply=storage_result(c,true,c->storage_name,c->storage_hash,error);
            }
        }
        cJSON_Delete(source);
        if (current) jv_log("jarvis: %s %s (%u bytes) %s",c->storage_script ? "script" : "file",
            c->storage_name,(unsigned)c->storage_len,error ? error : "accepted");
        jv_log("storage: %s %s %s (%u ms)",c->storage_script ? "script" : "file",
               c->storage_name,current ? (error ? error : "committed") : "cancelled stale request",
               (unsigned)(jv_now_ms()-started));
        jv_lock(c->mu);
        free(c->storage_data); c->storage_data=NULL;
        if (c->online && c->storage_generation==c->generation && reply) {
            c->storage_reply=reply; c->reply_generation=c->generation;
        } else {
            cJSON_Delete(reply); c->storage_busy=false;
        }
        jv_unlock(c->mu);
        /* Let the idle task run even during a continuous library transfer. */
        jv_sleep_ms(10);
    }
}

static int flush_storage_reply(jv_client_t *c)
{
    jv_lock(c->mu);
    cJSON *reply=c->storage_reply;
    bool current=c->online && c->reply_generation==c->generation;
    if (reply) { c->storage_reply=NULL; c->storage_busy=false; }
    jv_unlock(c->mu);
    if (!reply) return 0;
    if (!current) { cJSON_Delete(reply); return 0; }
    return send_json(c,reply);
}

/* A script from Jarvis: {name, code, sig}; code "" removes it. */
static int on_script(jv_client_t *c, const cJSON *j)
{
    const char *name = str_of(j, "name"), *sig = str_of(j, "sig");
    cJSON *body = cJSON_GetObjectItem(j, "code");
    const char *code = cJSON_IsString(body) ? body->valuestring : "";
    char hash[65];
    jv_sha256_text(code, strlen(code), hash);
    const char *err = NULL;
    if (!*name || strlen(name) >= sizeof c->storage_name || strchr(name, ':')) err = "bad script name";
    else if (!signed_by_jarvis(c, name, hash, sig)) err = "bad signature";
    else if (!c->c.on_script) err = "this badge runs no scripts";
    else if (!cJSON_IsString(body)) err = "missing script body";
    else err = queue_storage(c,true,name,&body->valuestring,strlen(code),hash);
    if (!err) return 0; /* Acknowledged only after the worker commits. */
    return send_json(c,storage_result(c,true,name,"",err));
}

/* A file from Jarvis (the scripts' libraries): {name, data (text) or b64 (bytes), sig}. */
static int on_file(jv_client_t *c, const cJSON *j)
{
    const char *name = str_of(j, "name"), *sig = str_of(j, "sig");
    cJSON *d = cJSON_GetObjectItem(j, "data"), *b = cJSON_GetObjectItem(j, "b64");
    char *bytes = NULL;
    size_t len = 0;
    const char *err = NULL;
    if (cJSON_IsString(b)) {
        bytes = (char *)decode_b64(b->valuestring, &len);
        if (!bytes) err = "no memory for the file";
    } else if (cJSON_IsString(d)) {
        len = strlen(d->valuestring);
    }
    const char *data = bytes ? (const char *)bytes : cJSON_IsString(d) ? d->valuestring : "";
    char hash[65], what[40];
    jv_sha256_text(data, len, hash);
    snprintf(what, sizeof what, "file:%s", name);
    if (err) {
    } else if (!valid_file_name(name)) err = "bad file name";
    else if (!signed_by_jarvis(c, what, hash, sig)) err = "bad signature";
    else if (!c->c.on_file) err = "this badge keeps no files";
    else if (c->c.managed_file && c->c.managed_file(name,hash,c->c.user)) {
        free(bytes);
        cJSON *reply=storage_result(c,false,name,hash,hash[0] ? NULL : "UI manifest unavailable");
        cJSON_AddBoolToObject(reply,"managed",true);
        jv_log("library %s: protected UI package; sync skipped",name);
        return send_json(c,reply);
    } else if (!bytes && !cJSON_IsString(d)) err = "missing file body";
    else err = queue_storage(c,false,name,bytes ? &bytes : &d->valuestring,len,hash);
    free(bytes);
    if (!err) return 0;
    return send_json(c,storage_result(c,false,name,"",err));
}

static int handle_text(jv_client_t *c, const char *text)
{
    cJSON *j = cJSON_Parse(text);
    if (!j) return 0;
    const cJSON *t = cJSON_GetObjectItem(j, "type");
    int r = 0;
    if (cJSON_IsString(t)) {
        const char *type = t->valuestring;
        if (strcmp(type, KABI_MSG_STATUS) == 0) {
            const cJSON *p = cJSON_GetObjectItem(j, "phase");
            if (cJSON_IsString(p)) c->voice_active=strcmp(p->valuestring,"idle")!=0;
            if (cJSON_IsString(p) && c->c.on_phase) c->c.on_phase(p->valuestring, c->c.user);
        } else if (strcmp(type, KABI_MSG_METRICS) == 0) {
            /* Log only known numeric timings, never transcript, reply or arbitrary fields.
               All values are elapsed milliseconds since the Cloud received the command. */
            static const char *const fields[] = {"asr_ms", "llm_first_ms", "first_sentence_ms",
                "first_audio_ms", "llm_done_ms", "audio_sent_ms", "total_ms"};
            for (size_t i=0; i<sizeof fields/sizeof fields[0]; i++) {
                const cJSON *v=cJSON_GetObjectItem(j,fields[i]);
                if (cJSON_IsNumber(v) && v->valuedouble>=0 && v->valuedouble<=3600000)
                    jv_log("voice timing: %s=%d",fields[i],v->valueint);
            }
            const cJSON *token=cJSON_GetObjectItem(j,"resume_token");
            if (c->ws.tls && cJSON_IsString(token) && strlen(token->valuestring)<=8192) {
                char *next=strdup(token->valuestring);
                if (next) {
                    free(c->resume_token);
                    c->resume_token=next;
                    snprintf(c->resume_host,sizeof c->resume_host,"%s",c->host);
                    snprintf(c->resume_device,sizeof c->resume_device,"%s",c->device);
                }
            }
            const cJSON *history=cJSON_GetObjectItem(j,"history_turns");
            if (cJSON_IsNumber(history) && history->valueint>=0)
                jv_log("conversation: previous turns=%d",history->valueint);
        } else if (strcmp(type, KABI_MSG_AUDIO_FLUSH) == 0) {
            if (c->c.on_flush) c->c.on_flush(c->c.user);
        } else if (strcmp(type, KABI_MSG_CMD) == 0) {
            r = on_cmd(c, j);
        } else if (strcmp(type, KABI_MSG_SCRIPT) == 0) {
            r = on_script(c, j) < 0 ? -1 : 0;
        } else if (strcmp(type, KABI_MSG_FILE) == 0) {
            r = on_file(c, j) < 0 ? -1 : 0;
        } else if (strcmp(type, KABI_MSG_SCRIPT_REPLY) == 0) {
            const cJSON *id = cJSON_GetObjectItem(j, "id"), *ok = cJSON_GetObjectItem(j, "ok");
            const cJSON *d = cJSON_IsTrue(ok) ? cJSON_GetObjectItem(j, "result") : cJSON_GetObjectItem(j, "error");
            char *dj = d ? cJSON_PrintUnformatted(d) : NULL;
            if (c->c.on_script_reply && cJSON_IsNumber(id))
                c->c.on_script_reply(id->valueint, cJSON_IsTrue(ok), dj ? dj : "null", c->c.user);
            free(dj);
        } else if (strcmp(type, KABI_MSG_SCRIPT_PICTURE) == 0) {     /* a picture for the script's screen */
            const cJSON *w = cJSON_GetObjectItem(j, "w"), *h = cJSON_GetObjectItem(j, "h"), *d = cJSON_GetObjectItem(j, "data");
            if (c->c.on_script_picture && cJSON_IsNumber(w) && cJSON_IsNumber(h) && cJSON_IsString(d))
                c->c.on_script_picture(w->valueint, h->valueint, d->valuestring, c->c.user);
        } else if (strcmp(type, KABI_MSG_SCRIPT_INVOKE) == 0) {      /* Jarvis runs one of the script's commands */
            const cJSON *id = cJSON_GetObjectItem(j, "id"), *nm = cJSON_GetObjectItem(j, "name");
            const cJSON *d = cJSON_GetObjectItem(j, "args");
            char *dj = d ? cJSON_PrintUnformatted(d) : NULL;
            if (c->c.on_script_invoke && cJSON_IsNumber(id) && cJSON_IsString(nm))
                c->c.on_script_invoke(id->valueint, nm->valuestring, dj ? dj : "null", c->c.user);
            free(dj);
        } else if (strcmp(type, KABI_MSG_SCRIPT_MSG) == 0) {
            const cJSON *d = cJSON_GetObjectItem(j, "data");
            char *dj = d ? cJSON_PrintUnformatted(d) : NULL;
            if (c->c.on_script_msg) c->c.on_script_msg(dj ? dj : "null", c->c.user);
            free(dj);
        } else if (strcmp(type, KABI_MSG_SHELL_MSG) == 0) {
            const cJSON *d = cJSON_GetObjectItem(j, "data");
            char *dj = d ? cJSON_PrintUnformatted(d) : NULL;
            if (c->c.on_shell_msg) c->c.on_shell_msg(dj ? dj : "null", c->c.user);
            free(dj);
        } else if (strcmp(type, KABI_MSG_WIFI) == 0) {
            const cJSON *ss = cJSON_GetObjectItem(j, "ssid"), *pw = cJSON_GetObjectItem(j, "password"),
                        *fg = cJSON_GetObjectItem(j, "forget");
            bool ok = c->c.on_wifi && (cJSON_IsString(ss) || cJSON_IsString(fg)) &&
                      c->c.on_wifi(cJSON_IsString(ss) ? ss->valuestring : "", cJSON_IsString(pw) ? pw->valuestring : "",
                                   cJSON_IsString(fg) ? fg->valuestring : NULL, c->c.user);
            jv_log("jarvis: Wi-Fi %s", ok ? "set" : "refused");
        } else if (strcmp(type, KABI_MSG_TRANSCRIPT) == 0 || strcmp(type, KABI_MSG_REPLY) == 0) {
            const cJSON *s = cJSON_GetObjectItem(j, "text");
            if (cJSON_IsString(s) && c->c.on_text) c->c.on_text(type, s->valuestring, c->c.user);
        } else if (strcmp(type, KABI_MSG_ERROR) == 0) {
            const cJSON *s = cJSON_GetObjectItem(j, "message");
            jv_log("jarvis: error %s", cJSON_IsString(s) ? s->valuestring : "?");
            if (cJSON_IsString(s) && strncmp(s->valuestring, "replaced", 8) == 0) {
                c->replaced = true;           /* the connection closes next */
                r = -1;
            }
        }
    }
    cJSON_Delete(j);
    return r;
}

static void handle_audio(jv_client_t *c, const uint8_t *d, size_t len)
{
    if (len < 3 || d[0] != 0x02 || !c->c.on_audio) return;
    int16_t pcm[FRAME * 2];
    size_t n = (len - 1) / 2, off = 0;
    while (off < n) {
        size_t k = n - off < FRAME * 2 ? n - off : FRAME * 2;
        for (size_t i = 0; i < k; i++) {
            pcm[i] = (int16_t)(d[1 + 2 * (off + i)] | d[2 + 2 * (off + i)] << 8);
        }
        c->c.on_audio(pcm, k, c->c.user);
        off += k;
    }
}

/* ------------------------------------------------------------------ pairing */
static bool connect_jarvis(jv_client_t *c)
{
    char route[80];
    snprintf(route,sizeof route,"%s%s",c->port==443 && jv_usb_cloud_up(c->host) ? "usb:" : "",c->host);
    report(c, JV_CONNECTING, route);
    int rc = jv_ws_connect(&c->ws, c->host, c->port, KABI_WS_PATH, RX_CAP, 4000);
    if (rc >= 0) return true;
    report(c, JV_OFFLINE, rc == JV_WS_TIMEOUT ? "Cloud timed out" :
                          rc == JV_WS_TLS_FAILED ? "TLS connection failed" :
                          rc == JV_WS_UPGRADE_FAILED ? "WebSocket refused" : "cannot reach Jarvis");
    return false;
}

static bool pair(jv_client_t *c)
{
    char code[8];
    snprintf(code, sizeof code, "%06u", (unsigned)(jv_random() % 900000 + 100000));
    if (!connect_jarvis(c)) return false;
    cJSON *j = msg_new(KABI_MSG_PAIR);
    cJSON_AddStringToObject(j, "node", c->c.node);
    cJSON_AddStringToObject(j, "code", code);
    if (send_json(c, j) < 0) {
        report(c, JV_OFFLINE, "pair request failed");
        jv_ws_close(&c->ws);
        return false;
    }
    report(c, JV_PAIRING, code);
    bool ok = false;
    const char *failure = "pairing timed out";
    uint32_t until = jv_now_ms() + 200000;
    while ((int32_t)(until - jv_now_ms()) > 0) {
        int op;
        uint8_t *d;
        size_t n;
        int r = jv_ws_poll(&c->ws, 500, &op, &d, &n);
        if (r < 0) { failure = "pairing disconnected"; break; }
        if (r == 0 || op != JV_WS_TEXT) continue;
        cJSON *m = cJSON_Parse((char *)d);
        const cJSON *t = cJSON_GetObjectItem(m, "type"), *k = cJSON_GetObjectItem(m, "key");
        const cJSON *dev = cJSON_GetObjectItem(m, "device");
        bool done = false;
        if (cJSON_IsString(t) && strcmp(t->valuestring, KABI_MSG_PAIRED) == 0) {
            failure = "invalid key reply";
            if (cJSON_IsString(k) && cJSON_IsString(dev) &&
                strlen(k->valuestring) == SECRET_LEN && strlen(dev->valuestring) == DEVICE_LEN) {
                ok = save_key(c, dev->valuestring, k->valuestring);
                failure = "key storage failed";
            }
            done = true;
        } else if (cJSON_IsString(t) && strcmp(t->valuestring, KABI_MSG_PAIRING) == 0) {
            const cJSON *state = cJSON_GetObjectItem(m, "state");
            if (cJSON_IsString(state) && !strcmp(state->valuestring, "waiting"))
                report(c, JV_PAIRING, "approval");
        } else if (cJSON_IsString(t) && strcmp(t->valuestring, KABI_MSG_ERROR) == 0) {
            const cJSON *s = cJSON_GetObjectItem(m, "message");
            const char *msg = cJSON_IsString(s) ? s->valuestring : "";
            failure = !strcmp(msg, "pairing timed out") ? "pairing timed out" :
                      !strcmp(msg, "too many pairing requests") ? "pairing queue full" :
                      !strcmp(msg, "pairing declined") ? "pairing declined" : "pairing refused";
            done = true;
        }
        cJSON_Delete(m);
        if (done) break;
    }
    if (!ok) report(c, JV_OFFLINE, failure);
    jv_ws_close(&c->ws);
    return ok;
}

/* ------------------------------------------------------------------ one connection */
/* The next text message, or NULL (closed / timed out). Valid until the next poll. */
static cJSON *next_json(jv_client_t *c, uint32_t timeout_ms)
{
    for (uint32_t until = jv_now_ms() + timeout_ms; (int32_t)(until - jv_now_ms()) > 0;) {
        int op;
        uint8_t *d;
        size_t n;
        int r = jv_ws_poll(&c->ws, 200, &op, &d, &n);
        if (r < 0) return NULL;
        if (r > 0 && op == JV_WS_TEXT) return cJSON_Parse((char *)d);
    }
    return NULL;
}

static bool is_type(const cJSON *j, const char *type)
{
    const cJSON *t = cJSON_GetObjectItem(j, "type");
    return cJSON_IsString(t) && strcmp(t->valuestring, type) == 0;
}

static const char *str_of(const cJSON *j, const char *name)
{
    const cJSON *v = cJSON_GetObjectItem(j, name);
    return cJSON_IsString(v) ? v->valuestring : "";
}

/* hello -> challenge -> auth -> welcome (server/jarvis/auth.py). The key never crosses the
   network, and nothing else is sent before the server has proved it knows the key. */
#include "jv_cloud.h"

static void add_files(jv_client_t *c, cJSON *h)
{
    if (c->c.on_file) {                            /* the files it keeps, so Jarvis sends only what differs */
        jv_lock(c->mu);
        cJSON *f = c->files ? cJSON_Parse(c->files) : NULL;
        jv_unlock(c->mu);
        cJSON_AddItemToObject(h, "files", f ? f : cJSON_CreateObject());
        cJSON *managed=cJSON_CreateArray();
        if (f && c->c.managed_file) {
            for (cJSON *file=f->child; file; file=file->next) {
                if (file->string && c->c.managed_file(file->string,NULL,c->c.user))
                    cJSON_AddItemToArray(managed,cJSON_CreateString(file->string));
            }
        }
        cJSON_AddItemToObject(h,"managed_files",managed);
    }
}

static session_end_t handshake(jv_client_t *c)
{
    char cnonce[33], msg[160], mac[65];
    jv_random_hex(cnonce, 16);
    cJSON *h = msg_new(KABI_MSG_HELLO);
    cJSON_AddStringToObject(h, "node", c->c.node);
    cJSON_AddStringToObject(h, "fw", c->c.fw);
    cJSON_AddNumberToObject(h, "abi", KABI_VERSION);   /* abi/kernel.toml: Jarvis warns when it is not its own */
    jv_lock(c->mu);
    cJSON *caps = cJSON_Parse(c->caps);
    jv_unlock(c->mu);
    cJSON_AddItemToObject(h, "caps", caps ? caps : cJSON_CreateArray());
    cJSON_AddStringToObject(h, "device", c->device);
    cJSON_AddStringToObject(h, "cnonce", cnonce);
    cJSON_AddStringToObject(h, "codec", "pcm16");
    if (c->c.on_script) {                          /* a node that runs scripts names the one it keeps */
        jv_lock(c->mu);
        cJSON_AddBoolToObject(h, "kept_apps", true);
        if (c->c.kept_read) cJSON_AddBoolToObject(h,"staged_edits",true);
        cJSON_AddStringToObject(h, "script", c->script_hash);
        if (c->script_note[0]) cJSON_AddStringToObject(h, "script_note", c->script_note);
        jv_unlock(c->mu);
    }
    if (c->ws.tls) cJSON_AddBoolToObject(h,"conversation_resume",true);
    add_files(c,h);
#ifdef ESP_PLATFORM
    bool offered = cloud_hello(c,h);
#endif
    memcpy(c->session_key,c->key,sizeof c->key);
    if (send_json(c, h) < 0) return S_UNREACHABLE;

    cJSON *ch = next_json(c, 5000);
    if (!ch) return S_UNREACHABLE;
    if (is_type(ch, KABI_MSG_ERROR)) {
        session_end_t e = !strcmp(str_of(ch, "message"), "unknown device") ? S_UNKNOWN : S_UNREACHABLE;
        cJSON_Delete(ch);
        return e;
    }
    const char *snonce = str_of(ch, "snonce");
    bool proved = false;
    if (is_type(ch, KABI_MSG_CHALLENGE) && strlen(snonce) == 32) {
        if (cJSON_GetObjectItem(ch,"p256")) {
#ifdef ESP_PLATFORM
            if (!offered || !cloud_session(c,str_of(ch,"p256"),cnonce,snonce))
#endif
            {
                cJSON_Delete(ch);
                return S_IMPOSTOR;
            }
        }
        snprintf(msg, sizeof msg, "jarvis-server:%s:%s", cnonce, snonce);
        jv_hmac_hex(c->session_key, msg, mac);
        proved = jv_equal(mac, str_of(ch, "proof"));
    }
    if (!proved) {
        cJSON_Delete(ch);
        return S_IMPOSTOR;
    }
    snprintf(msg, sizeof msg, "jarvis-client:%s:%s", snonce, cnonce);
    snprintf(c->cnonce, sizeof c->cnonce, "%s", cnonce);
    snprintf(c->snonce, sizeof c->snonce, "%s", snonce);
    cJSON_Delete(ch);
    jv_hmac_hex(c->session_key, msg, mac);
    cJSON *a = msg_new(KABI_MSG_AUTH);
    cJSON_AddStringToObject(a, "mac", mac);
    if (c->ws.tls && c->resume_token && !strcmp(c->resume_host,c->host) &&
        !strcmp(c->resume_device,c->device))
        cJSON_AddStringToObject(a,"resume_token",c->resume_token);
    if (send_json(c, a) < 0) return S_UNREACHABLE;

    cJSON *w = next_json(c, 5000);
    session_end_t end = S_UNREACHABLE;
    if (w && is_type(w, KABI_MSG_WELCOME)) {
        if (!jv_equal(c->session_key,c->key)) jv_log("cloud public-key authentication accepted");
        end = S_DONE;
    } else if (w && is_type(w, KABI_MSG_ERROR)) {
        end = S_DENIED;                     /* the server knew this ID and proved its key */
    }
    cJSON_Delete(w);
    return end;
}

static session_end_t session(jv_client_t *c)
{
    if (!connect_jarvis(c)) return S_UNREACHABLE;
    session_end_t hs = handshake(c);
    if (hs != S_DONE) {
        if (hs == S_UNKNOWN) {
            jv_log("jarvis: %s returned unknown device for ID %s before challenge", c->host, c->device);
            report(c, JV_OFFLINE, "Jarvis does not know this badge.");
        } else if (hs == S_DENIED) {
            report(c, JV_OFFLINE, "Badge proof rejected");
        } else if (hs == S_IMPOSTOR) {
            jv_log("jarvis: %s could not prove the key: not our Jarvis", c->host);
            report(c, JV_OFFLINE, "a device here pretends to be Jarvis");
        } else {
            report(c, JV_OFFLINE, "no answer from Jarvis");
        }
        jv_ws_close(&c->ws);
        return hs;
    }
    jv_lock(c->mu);
    c->generation++; c->online = true;
    jv_unlock(c->mu);
    char route[80];
    snprintf(route,sizeof route,"%s%s",c->ws.tls && c->ws.usb ? "usb:" : "",c->host);
    c->voice_active=false;
    report(c, JV_ONLINE, route);
    const uint32_t online_since = jv_now_ms();
    uint32_t idle_since = online_since;
    bool first = true;

    for (;;) {
        /* UI requests */
        jv_lock(c->mu);
        bool start = c->want_talk && !c->talking, forget = c->forget;
        c->forget = c->retry = false;
        if (start) {
            uint64_t pre = (uint64_t)c->c.preroll_ms * RATE / 1000;
            if (pre > RING) pre = RING;
            c->rd = c->wr > pre ? c->wr - pre : 0;            /* include the moment before the press */
            /* Publish before any blocking write so a concurrent release seals
               this turn, including one that arrives during the start message. */
            c->talking = true;
            c->stop_pending = false;
        }
        jv_unlock(c->mu);
        if (!c->talking && !c->voice_active && c->port==443 &&
            (bool)c->ws.usb!=jv_usb_cloud_up(c->host)) {
            jv_log("switching Cloud transport to %s",c->ws.usb ? "Wi-Fi" : "USB");
            break;
        }
        if (forget) {
            free(c->resume_token); c->resume_token=NULL;
            jv_key_erase();
            c->device[0] = c->key[0] = 0;
            break;
        }
        if (flush_outbox(c, first) < 0) break;
        first = false;
        if (start) {
            if (send_turn(c, "start") < 0) break;
        }
        int pumped = c->talking ? pump_mic(c) : 0;
        if (pumped < 0) break;
        if (pumped > 0) {
            jv_lock(c->mu);
            uint32_t stopped_ms = jv_now_ms() - c->stop_at;
            c->talking = false;
            c->stop_pending = false;
            jv_unlock(c->mu);
            if (send_turn(c, "end") < 0) break;
            jv_log("uplink: turn ended after %u ms drain", (unsigned)stopped_ms);
            idle_since = jv_now_ms();
        }

        int op;
        uint8_t *d;
        size_t n;
        /* Talking: every 5 ms (the microphone's frames); quiet 2 s: up to 40 ms, 10 s: 100 ms (data still
           wakes it at once; only what the badge sends waits, at most that long), so the chip can sleep. */
        uint32_t quiet = jv_now_ms() - idle_since;
        int wait = c->talking ? 5 : quiet > 10000 ? 100 : quiet > 2000 ? 40 : 10;
        int r = jv_ws_poll(&c->ws, (uint32_t)wait, &op, &d, &n);
        if (r < 0) break;
        if (r > 0) {
            if (op == JV_WS_TEXT) {
                if (handle_text(c, (char *)d) < 0) break;
            } else {
                handle_audio(c, d, n);
            }
            idle_since = jv_now_ms();
        }
        if (c->run_until && (int32_t)(jv_now_ms() - c->run_until) > 0 && !c->talking
            && jv_now_ms() - idle_since > 1500) {
            break;
        }
    }
    if (c->replaced) {
        report(c, JV_OFFLINE, "Another connection of this badge took over. Retrying in a minute.");
    } else if (c->online) {
        report(c, JV_OFFLINE, "connection lost");
    }
    jv_lock(c->mu);
    c->online = false; c->generation++;
    cJSON_Delete(c->storage_reply); c->storage_reply=NULL;
    if (!c->storage_data) c->storage_busy=false;
    c->talking = false;
    c->stop_pending = false;
    jv_unlock(c->mu);
    jv_ws_close(&c->ws);
    if (c->replaced) {
        c->replaced = false;
        return S_REPLACED;
    }
    return jv_now_ms() - online_since >= 30000u ? S_STABLE : S_DONE;
}

/* A newly available authenticated route need not inherit Wi-Fi backoff.
   Pass NULL during identity/duplicate-session cooldowns or for a route
   already tried, so an unreachable relay cannot cause a tight loop. */
static void nap(jv_client_t *c, uint32_t ms, bool waiting_ip, const char *new_route)
{
    for (uint32_t until = jv_now_ms() + ms; (int32_t)(until - jv_now_ms()) > 0;) {
        jv_lock(c->mu);
        bool wake = c->forget || c->retry;
        jv_unlock(c->mu);
        if (new_route && (*new_route ? jv_usb_cloud_up(new_route) : jv_usb_up())) {
            c->backoff_ms = 0;
            jv_log("USB route available; retrying now");
            return;
        }
        if (waiting_ip && jv_net_up()) return;
        if (wake || (c->run_until && (int32_t)(jv_now_ms() - c->run_until) >= 0)) return;
        jv_sleep_ms(100);
    }
}

static void step(jv_client_t *c)
{
    jv_lock(c->mu);
    bool forget = c->forget;
    if (c->retry || forget) c->waiting_ip = false;
    if (c->retry) c->backoff_ms = 0;
    c->forget = c->retry = false;
    jv_unlock(c->mu);
    if (forget) {                                   /* the wearer asked to pair again */
        free(c->resume_token); c->resume_token=NULL;
        jv_key_erase();
        c->device[0] = c->key[0] = 0;
    }
    uint32_t wait = 0;
    char cloud[64] = "";
    if (c->c.server) c->c.server(cloud, sizeof cloud, c->c.user);
    /* Only an explicit, matching Cloud tunnel may override Wi-Fi. An ordinary
       local bridge still cannot redirect a configured Cloud badge. */
    bool usb = !cloud[0] && jv_usb_up();
    bool cloud_usb=cloud[0] && jv_usb_cloud_up(cloud);
    if (!usb && !cloud_usb && !jv_net_up()) {        /* the USB tunnel needs no badge Wi-Fi */
        if (!c->waiting_ip) report(c, JV_OFFLINE, "no Wi-Fi");
        c->waiting_ip = true;
        nap(c, 2000, true, cloud);
        return;
    }
    c->waiting_ip = false;
    if (!c->device[0]) load_key(c);
    if (usb) {                                      /* the bridge leads to Jarvis: no discovery */
        c->nhosts = 1;
        snprintf(c->hosts[0], sizeof c->hosts[0], "%s", JV_WS_USB);
        c->ports[0] = 0;
    } else if (cloud[0]) {                          /* TLS to the configured endpoint only */
        c->nhosts = 1;
        snprintf(c->hosts[0], sizeof c->hosts[0], "%s", cloud);
        c->ports[0] = 443;
        report(c, JV_FINDING, cloud);
    } else {
        report(c, JV_FINDING, NULL);
    }
    if (!usb && !cloud[0] && !discover(c)) {
        report(c, JV_OFFLINE, "Jarvis not found on this network");
    } else if (!c->device[0]) {
        /* First pairing goes to the first answer. */
        snprintf(c->host, sizeof c->host, "%s", c->hosts[0]);
        c->port = c->ports[0];
        if (pair(c)) return;                                            /* connect right away when paired */
    } else {
        session_end_t end = S_UNREACHABLE;
        for (int i = 0; i < c->nhosts; i++) {               /* until one proves it is our Jarvis */
            snprintf(c->host, sizeof c->host, "%s", c->hosts[i]);
            c->port = c->ports[i];
            end = session(c);
            if (end != S_IMPOSTOR) break;
        }
        if (end == S_UNKNOWN || end == S_DENIED) wait = 60000;                     /* revoked: no point retrying fast */
        if (end == S_STABLE) {
            c->backoff_ms = 0;
            return;                         /* reconnect immediately after a healthy session */
        }
        if (end == S_REPLACED) wait = 60000;                    /* the same node is live elsewhere: do
                                                                   not fight it for the connection */
    }
    c->backoff_ms = c->backoff_ms ? (c->backoff_ms * 2 > 15000 ? 15000 : c->backoff_ms * 2) : 1000;
    nap(c, wait > c->backoff_ms ? wait : c->backoff_ms, !wait && !usb && !jv_net_up(),
        !wait && !usb && !cloud_usb ? cloud : NULL);
}

void jv_client_run(jv_client_t *c)
{
    for (;;) step(c);
}

void jv_client_run_for(jv_client_t *c, uint32_t ms)
{
    c->run_until = jv_now_ms() + ms;
    while ((int32_t)(jv_now_ms() - c->run_until) < 0) step(c);
}
