/* An app's own store, and the shell's (app_state.h). The Lua task only touches RAM under mu.
   Files are read on the app switch path (the shell's: at start) and written by the storage
   worker, both under wlock, so no write races another for the same file. */
#include "app_state.h"
#include "jv_port.h"
#include "kernel_abi.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CAP KABI_LIMIT_APP_STORE          /* an app's store, and any one value */
#define SHELL_CAP KABI_LIMIT_SHELL_STORE  /* the shell's store (its language's words too) */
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
/* The shell's store: one, for as long as the badge runs. */
#define SHELL_FILE ".state-shell"
static char *sh;
static size_t sh_len;
static bool sh_ok;
static unsigned sh_gen, sh_saved;
static uint32_t sh_last_write;

static void key_of(int slot, char key[16]) { snprintf(key, 16, ".state-%02u", (unsigned)slot); }


/* Each entry: key length, value length (little endian), key, value. */
static bool valid(const char *b, size_t n, size_t cap)
{
    size_t at = 0;
    while (at < n) {
        if (n - at < 3) return false;
        size_t k = (unsigned char)b[at], v = (unsigned char)b[at + 1] | (size_t)(unsigned char)b[at + 2] << 8;
        if (!k || k > KABI_LIMIT_APP_STORE_KEY || n - at - 3 < k + v) return false;
        at += 3 + k + v;
    }
    return n <= cap;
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

int app_state_copy(int slot, char *dst)
{
    if (!mu || slot <= 0) return -1;
    jv_lock(wlock);                        /* (no write of slot's file meanwhile) */
    jv_lock(mu);
    int n = -1;
    if (cur_slot == slot && cur_ok) memcpy(dst, cur, cur_len), n = (int)cur_len;
    else if (out_slot == slot) memcpy(dst, out, out_len), n = (int)out_len;
    jv_unlock(mu);
    if (n < 0) {
        char key[16], *data = NULL;
        size_t len = 0;
        key_of(slot, key);
        if (jv_file_load(key, &data, &len)) {
            if (valid(data, len, CAP)) memcpy(dst, data, len), n = (int)len;
        } else if (jv_file_missing(key)) n = 0;          /* nothing kept yet */
        free(data);
    }
    jv_unlock(wlock);
    return n;
}

size_t app_state_entry(const char *b, size_t n, size_t at, const char **key, size_t *klen,
                       const char **value, size_t *vlen)
{
    if (at + 3 > n) return 0;
    size_t k = (unsigned char)b[at], v = (unsigned char)b[at + 1] | (size_t)(unsigned char)b[at + 2] << 8;
    if (n - at - 3 < k + v) return 0;
    *key = b + at + 3, *klen = k, *value = b + at + 3 + k, *vlen = v;
    return at + 3 + k + v;
}

void app_state_init(void (*notify)(void))
{
    if (mu) return;
    kick = notify;
    cur = jv_alloc_big(CAP), nxt = jv_alloc_big(CAP), out = jv_alloc_big(CAP), wbuf = jv_alloc_big(SHELL_CAP);
    sh = jv_alloc_big(SHELL_CAP);
    if (!cur || !nxt || !out || !wbuf || !sh) {
        jv_log("app store: no memory");
        return;
    }
    char *data = NULL;
    size_t n = 0;
    if (jv_file_load(SHELL_FILE, &data, &n)) sh_ok = valid(data, n, SHELL_CAP);
    else sh_ok = jv_file_missing(SHELL_FILE);         /* there but unreadable: never overwrite it */
    if (sh_ok && data) memcpy(sh, data, n), sh_len = n;
    if (!sh_ok) jv_log("shell store: unreadable; the shell runs without it");
    free(data);
    wlock = jv_mutex_new();
    mu = jv_mutex_new();
}

/* wlock held. Written, then read back. An empty store removes the file. */
static bool save_file(const char *key, const char *data, size_t n)
{
    char *back = NULL;
    size_t len = 0;
    if (!jv_file_save(key, n ? data : NULL, n)) return false;
    if (!n) return jv_file_missing(key);
    bool same = jv_file_load(key, &back, &len) && len == n && !memcmp(back, data, n);
    free(back);
    return same;
}

static bool save(int slot, const char *data, size_t n)
{
    char key[16];
    key_of(slot, key);
    return save_file(key, data, n);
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
        if (jv_file_load(key, &data, &n)) ok = valid(data, n, CAP);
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

/* wlock held: the shell's store, if it changed (at most once a second, like an app's). */
static uint32_t flush_shell(void)
{
    jv_lock(mu);
    unsigned gen = sh_gen;
    size_t n = sh_len;
    bool dirty = sh_ok && sh_gen != sh_saved;
    uint32_t now = jv_now_ms(), since = now - sh_last_write;
    bool wait = dirty && sh_last_write && since < GAP_MS;
    if (dirty && !wait) memcpy(wbuf, sh, n);
    jv_unlock(mu);
    if (!dirty) return 0;
    if (wait) return GAP_MS - since;
    sh_last_write = now | 1;
    if (!save_file(SHELL_FILE, wbuf, n)) {
        jv_log("shell store: write failed");
        return RETRY_MS;
    }
    jv_lock(mu);
    sh_saved = gen;
    dirty = sh_gen != sh_saved;
    jv_unlock(mu);
    return dirty ? GAP_MS : 0;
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
    uint32_t shell = flush_shell();
    jv_unlock(wlock);
    uint32_t app = retry ? RETRY_MS : wait ? GAP_MS - since : dirty ? GAP_MS : 0;
    return !app ? shell : !shell || app < shell ? app : shell;
}

/* mu held: one store's entries (an app's or the shell's). */
static int kv_get(const char *b, size_t len, const char *key, char *dst, size_t cap)
{
    size_t size;
    long at = find(b, len, key, &size);
    if (at < 0) return -1;
    size_t k = (unsigned char)b[at];
    int n = (int)(size - 3 - k);
    if ((size_t)n > cap) n = (int)cap;
    memcpy(dst, b + at + 3 + k, (size_t)n);
    return n;
}

/* mu held. 0: done (gen counts a change), 1: full. */
static int kv_set(char *b, size_t cap, size_t *len, unsigned *gen, const char *key, const char *value, size_t vlen)
{
    size_t klen = strlen(key), size = 0;
    long at = find(b, *len, key, &size);
    if (at >= 0 && value && size == 3 + klen + vlen && !memcmp(b + at + 3 + klen, value, vlen))
        return 0;                          /* unchanged: no write */
    size_t rest = *len - (at >= 0 ? size : 0);
    if (value && (vlen > CAP || rest + 3 + klen + vlen > cap)) return 1;
    if (at < 0 && !value) return 0;
    if (at >= 0) memmove(b + at, b + at + size, *len - (size_t)at - size);
    *len = rest;
    if (value) {
        char *e = b + *len;
        e[0] = (char)klen, e[1] = (char)(vlen & 255), e[2] = (char)(vlen >> 8);
        memcpy(e + 3, key, klen);
        memcpy(e + 3 + klen, value, vlen);
        *len += 3 + klen + vlen;
    }
    ++*gen;
    return 0;
}

int app_state_get(const char *key, char *dst, size_t cap)
{
    if (!mu) return -1;
    jv_lock(mu);
    int n = cur_ok ? kv_get(cur, cur_len, key, dst, cap) : -1;
    jv_unlock(mu);
    return n;
}

int app_state_set(const char *key, const char *value, size_t len)
{
    size_t klen = strlen(key);
    if (!mu || !klen || klen > KABI_LIMIT_APP_STORE_KEY) return 2;
    jv_lock(mu);
    unsigned before = cur_gen;
    int r = cur_ok ? kv_set(cur, CAP, &cur_len, &cur_gen, key, value, len) : 2;
    bool changed = cur_gen != before;
    jv_unlock(mu);
    if (changed && kick) kick();
    return r;
}

int app_state_shell_get(const char *key, char *dst, size_t cap)
{
    if (!mu) return -1;
    jv_lock(mu);
    int n = sh_ok ? kv_get(sh, sh_len, key, dst, cap) : -1;
    jv_unlock(mu);
    return n;
}

int app_state_shell_set(const char *key, const char *value, size_t len)
{
    size_t klen = strlen(key);
    if (!mu || !klen || klen > KABI_LIMIT_APP_STORE_KEY) return 2;
    jv_lock(mu);
    unsigned before = sh_gen;
    int r = sh_ok ? kv_set(sh, SHELL_CAP, &sh_len, &sh_gen, key, value, len) : 2;
    bool changed = sh_gen != before;
    jv_unlock(mu);
    if (changed && kick) kick();
    return r;
}
