/* An app's own store (app_state.h). The Lua task only touches RAM under mu.
   Files are read on the app switch path and written by the storage worker,
   both under wlock, so no write races another for the same slot. */
#include "app_state.h"
#include "jv_port.h"
#include "kernel_abi.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CAP KABI_LIMIT_APP_STORE
#define GAP_MS 1000          /* at most one write a second for an app that keeps saving */
#define RETRY_MS 5000

static jv_mutex_t *mu, *wlock;
static void (*kick)(void);
static char *cur, *nxt, *out, *wbuf;
/* cur: the running app's entries. nxt: what prepare read for the next app.
   out: a previous app's entries not yet written. */
static int cur_slot, nxt_slot, out_slot;
static size_t cur_len, nxt_len, out_len;
static bool cur_ok, nxt_ok, nxt_ready, nxt_keep, nxt_dirty;
static unsigned cur_gen, cur_saved;
static uint32_t last_write;

static void key_of(int slot, char key[16]) { snprintf(key, 16, ".state-%02u", (unsigned)slot); }

void app_state_init(void (*notify)(void))
{
    if (mu) return;
    kick = notify;
    cur = jv_alloc_big(CAP), nxt = jv_alloc_big(CAP), out = jv_alloc_big(CAP), wbuf = jv_alloc_big(CAP);
    if (!cur || !nxt || !out || !wbuf) {
        jv_log("app store: no memory");
        return;
    }
    wlock = jv_mutex_new();
    mu = jv_mutex_new();
}

/* Each entry: key length, value length (little endian), key, value. */
static bool valid(const char *b, size_t n)
{
    size_t at = 0;
    while (at < n) {
        if (n - at < 3) return false;
        size_t k = (unsigned char)b[at], v = (unsigned char)b[at + 1] | (size_t)(unsigned char)b[at + 2] << 8;
        if (!k || k > KABI_LIMIT_APP_STORE_KEY || n - at - 3 < k + v) return false;
        at += 3 + k + v;
    }
    return n <= CAP;
}

/* The entry's offset, or -1. */
static long find(const char *b, size_t n, const char *key, size_t *size)
{
    size_t klen = strlen(key);
    for (size_t at = 0; at < n;) {
        size_t k = (unsigned char)b[at], v = (unsigned char)b[at + 1] | (size_t)(unsigned char)b[at + 2] << 8;
        *size = 3 + k + v;
        if (k == klen && !memcmp(b + at + 3, key, k)) return (long)at;
        at += *size;
    }
    return -1;
}

/* wlock held. Written, then read back. An empty store removes the file. */
static bool save(int slot, const char *data, size_t n)
{
    char key[16], *back = NULL;
    size_t len = 0;
    key_of(slot, key);
    if (!jv_file_save(key, n ? data : NULL, n)) return false;
    if (!n) return jv_file_missing(key);
    bool same = jv_file_load(key, &back, &len) && len == n && !memcmp(back, data, n);
    free(back);
    return same;
}

static bool write_out(void)                /* wlock held */
{
    jv_lock(mu);
    int slot = out_slot;
    size_t n = out_len;
    if (slot) memcpy(wbuf, out, n);
    jv_unlock(mu);
    if (!slot) return true;
    bool ok = save(slot, wbuf, n);
    jv_lock(mu);
    if (ok && out_slot == slot) out_slot = 0;
    jv_unlock(mu);
    jv_log("app store: %d saved after the switch: %s", slot, ok ? "verified" : "failed");
    return ok;
}

void app_state_prepare(int slot)
{
    if (!mu) return;
    jv_lock(wlock);
    jv_lock(mu);
    bool dirty = cur_slot > 0 && cur_gen != cur_saved;
    bool pending = out_slot != 0;
    jv_unlock(mu);
    /* activate moves a changed store to out: an older one there is written now. */
    if (dirty && pending) write_out();
    char *data = NULL;
    size_t n = 0;
    bool ok = slot != APP_STATE_NONE, keep = false, dirty_next = false;
    jv_lock(mu);
    if (slot > 0 && slot == cur_slot) keep = true;
    else if (slot > 0 && slot == out_slot) {
        memcpy(nxt, out, out_len);          /* taken back unwritten: the newest copy */
        n = out_len;
        dirty_next = true;
    }
    jv_unlock(mu);
    if (slot > 0 && !keep && !dirty_next) {
        char key[16];
        key_of(slot, key);
        if (jv_file_load(key, &data, &n)) ok = valid(data, n);
        else ok = jv_file_missing(key);    /* there but unreadable: never overwrite it */
        if (!ok) jv_log("app store: %d unreadable; the app runs without it", slot);
        if (!ok || !data) n = 0;
    }
    jv_lock(mu);
    if (data && ok) memcpy(nxt, data, n);
    nxt_slot = slot, nxt_len = n, nxt_ok = ok, nxt_keep = keep, nxt_dirty = dirty_next;
    nxt_ready = true;
    jv_unlock(mu);
    jv_unlock(wlock);
    free(data);
}

void app_state_activate(void)
{
    if (!mu) return;
    bool wake = false;
    jv_lock(mu);
    if (!(nxt_ready && nxt_keep)) {
        if (cur_slot > 0 && cur_gen != cur_saved) {
            if (out_slot && out_slot != cur_slot) jv_log("app store: %d lost an unwritten change", out_slot);
            memcpy(out, cur, cur_len);
            out_len = cur_len, out_slot = cur_slot;
            wake = true;
        }
        cur_slot = APP_STATE_NONE, cur_len = 0, cur_ok = false, cur_gen = cur_saved = 0;
        if (nxt_ready) {
            char *t = cur;
            cur = nxt, nxt = t;
            cur_slot = nxt_slot, cur_len = nxt_len, cur_ok = nxt_ok;
            if (nxt_dirty) {
                cur_gen = 1;
                if (out_slot == cur_slot) out_slot = 0;
                wake = true;
            }
        }
    }
    nxt_ready = nxt_keep = nxt_dirty = false;
    jv_unlock(mu);
    if (wake && kick) kick();
}

void app_state_adopt(int slot)
{
    if (!mu || slot <= 0) return;
    jv_lock(wlock);
    jv_lock(mu);
    bool mine = cur_slot == APP_STATE_NEW;
    if (mine) {
        cur_slot = slot;
        cur_gen = cur_saved + 1;           /* written even when empty: that removes a stale file */
    }
    if (out_slot == slot) out_slot = 0;
    jv_unlock(mu);
    jv_unlock(wlock);
    if (!mine && !app_state_erase(slot)) jv_log("app store: stale store in %d", slot);
    if (mine && kick) kick();
}

bool app_state_erase(int slot)
{
    if (slot <= 0) return false;
    char key[16];
    key_of(slot, key);
    if (mu) {
        jv_lock(wlock);
        jv_lock(mu);
        if (out_slot == slot) out_slot = 0;
        if (cur_slot == slot) cur_slot = APP_STATE_NONE, cur_ok = false, cur_len = 0, cur_gen = cur_saved = 0;
        jv_unlock(mu);
    }
    bool ok = jv_file_missing(key) || (jv_file_save(key, NULL, 0) && jv_file_missing(key));
    if (mu) jv_unlock(wlock);
    return ok;
}

uint32_t app_state_flush(void)
{
    if (!mu) return 0;
    jv_lock(wlock);
    bool retry = !write_out();
    jv_lock(mu);
    int slot = cur_slot;
    unsigned gen = cur_gen;
    size_t n = cur_len;
    bool dirty = slot > 0 && cur_gen != cur_saved;
    uint32_t now = jv_now_ms(), since = now - last_write;
    bool wait = dirty && last_write && since < GAP_MS;
    if (dirty && !wait) memcpy(wbuf, cur, n);
    jv_unlock(mu);
    if (dirty && !wait) {
        last_write = now | 1;
        if (save(slot, wbuf, n)) {
            jv_lock(mu);
            if (cur_slot == slot) cur_saved = gen;
            dirty = cur_gen != cur_saved;
            jv_unlock(mu);
        } else {
            jv_log("app store: %d write failed", slot);
            retry = true;
        }
    }
    jv_unlock(wlock);
    if (retry) return RETRY_MS;
    if (wait) return GAP_MS - since;
    return dirty ? GAP_MS : 0;
}

int app_state_get(const char *key, char *dst, size_t cap)
{
    if (!mu) return -1;
    jv_lock(mu);
    size_t size;
    long at = cur_ok ? find(cur, cur_len, key, &size) : -1;
    int n = -1;
    if (at >= 0) {
        size_t k = (unsigned char)cur[at];
        n = (int)(size - 3 - k);
        if ((size_t)n > cap) n = (int)cap;
        memcpy(dst, cur + at + 3 + k, (size_t)n);
    }
    jv_unlock(mu);
    return n;
}

int app_state_set(const char *key, const char *value, size_t len)
{
    size_t klen = strlen(key);
    if (!mu || !klen || klen > KABI_LIMIT_APP_STORE_KEY) return 2;
    jv_lock(mu);
    if (!cur_ok) {
        jv_unlock(mu);
        return 2;
    }
    size_t size = 0;
    long at = find(cur, cur_len, key, &size);
    if (at >= 0 && value && size == 3 + klen + len && !memcmp(cur + at + 3 + klen, value, len)) {
        jv_unlock(mu);
        return 0;                          /* unchanged: no write */
    }
    size_t rest = cur_len - (at >= 0 ? size : 0);
    if (value && (len > CAP || rest + 3 + klen + len > CAP)) {
        jv_unlock(mu);
        return 1;
    }
    if (at < 0 && !value) {
        jv_unlock(mu);
        return 0;
    }
    if (at >= 0) memmove(cur + at, cur + at + size, cur_len - (size_t)at - size);
    cur_len = rest;
    if (value) {
        char *e = cur + cur_len;
        e[0] = (char)klen, e[1] = (char)(len & 255), e[2] = (char)(len >> 8);
        memcpy(e + 3, key, klen);
        memcpy(e + 3 + klen, value, len);
        cur_len += 3 + klen + len;
    }
    cur_gen++;
    jv_unlock(mu);
    if (kick) kick();
    return 0;
}
