/* Lua scripts on the badge (badge_script.h). SPDX-License-Identifier: Apache-2.0 */
#include "badge_script.h"
#include "badge_raster.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "lauxlib.h"
#include "lua.h"
#include "lualib.h"

enum {
    MAX_TIMERS = KABI_LIMIT_TIMERS,
    MAX_EVENTS = 16,
    QUEUE_SLOTS = MAX_EVENTS + 16, /* six tile presses, action and a key behind a message burst */
    MIN_PERIOD_MS = 20,
    HOOK_EVERY = 1000,          /* VM instructions between step checks */
    MAX_DEPTH = KABI_LIMIT_JSON_DEPTH,              /* JSON nesting */
    MAX_JSON = KABI_LIMIT_SEND_JSON,           /* bytes of JSON a send() may carry */
    CALL_JSON = 65536,          /* and a request to Jarvis (ask() takes long prompts) */
    SEND_BURST = 20,            /* send(): at most 20 at once, then 10 a second */
    SEND_PER_S = 10,
    MAX_DELAY_MS = 0x3fffffff,  /* timers: about 12 days, so the wrapping clock compares right */
    MAX_CALLS = 8,              /* requests to Jarvis waiting for an answer */
    CALL_TIMEOUT_MS = 60000,    /* then the callback gets (nil, "timeout") */
    MAX_SHOW = 96,              /* bytes of show() text */
    MAX_NOTES = 64,             /* melody(): notes, and at most 8 s of them */
    MAX_SOUND_MS = 8000,
    SCENE_RECTS = 8,            /* a scene repaints at most this many rectangles */
};

/* A node of the last scene drawn: what it was (a hash of its fields) and where (canvas pixels). */
typedef struct {
    uint64_t hash;
    int16_t box[4];             /* x0, y0, x1, y1 (exclusive) */
    int pos;                    /* its place in the scene's order */
} scene_node_t;

typedef struct {
    int id;
    int ref;                    /* the function, in the registry */
    uint32_t due, period;       /* period 0 = once */
} timer_t_;

typedef struct {
    char name[16];
    char *args;                 /* JSON array, heap; NULL = none */
    enum { JSON_EVENT, F_DOWN, F_MOVE, F_UP, F_CANCEL, K_DOWN, K_UP, TAP, DOUBLE_TAP } kind;
    uint32_t sampled_ms;
    union { struct { int x, y; }; uint32_t held_ms; };
} event_t;

/* A Lua state's memory. Small blocks (most of Lua's: tables, strings, closures) come from size-class
   free lists carved out of pages the host gives (POOL_PAGE bytes, kept until the state closes); the
   host's allocator (PSRAM on the badge: a locked general heap, ~50 us a call) serves only large ones.
   Lua passes a block's size back on every resize and free, so no block needs a header. */
enum { POOL_GRAIN = 16, POOL_CLASSES = 16, POOL_MAX = POOL_GRAIN * POOL_CLASSES, POOL_PAGE = 8192 };
typedef struct pool_page { struct pool_page *next; } pool_page_t;
typedef struct {
    size_t used, cap;
    void *(*resize)(void *, size_t);
    void *free[POOL_CLASSES];       /* each class's free blocks, linked through their first word */
    pool_page_t *pages;
    char *bump;                     /* the newest page's untouched rest */
    size_t left, paged;             /* its bytes; all pages' bytes (at most cap + one page) */
} lua_heap_t;

struct badge_script {
    badge_script_host_t h;
    lua_State *L;
    lua_heap_t heap;
    uint32_t draw_pixels;       /* bounded native graphics work in this call */
    uint32_t steps;             /* VM instructions in the current call */
    uint32_t breathed_ms;       /* when this call last gave the CPU back (h.breathe) */
    bool over_steps, over_draw;
    bool quiet, frame_failing;  /* a frame that failed before: its next failures are not reported */
    bool frames_paused;         /* its on('frame') returned false: none until its next other callback */
    int handlers;               /* registry ref of the event -> function table */
    timer_t_ timers[MAX_TIMERS];
    int next_timer;
    event_t queue[QUEUE_SLOTS];
    bool finger_open, key_open;  /* each accepted down owns one free slot for its release */
    int q_head, q_len;
    char name[32];
    char err[KABI_LIMIT_ERROR_TEXT], keep[KABI_LIMIT_ERROR_TEXT];   /* keep: err across an unload */
    bool held_show, held_brightness;
    int sys;                    /* registry ref of the prelude's internals: {sync, invoke} */
    struct { int id, ref; uint32_t at; } calls[MAX_CALLS];   /* id 0 = free */
    int next_call;
    uint32_t send_tokens_ms;    /* send() rate: SEND_BURST tokens, one per 1000/SEND_PER_S ms */
    int send_tokens;
    uint32_t limit;             /* VM instructions for this call */
    /* gfx: the frame buffer (RGB565, host realloc) and the last scene drawn into it */
    uint16_t *fb;
    float *poly;                /* gfx.poly's scratch, made on first use (raster_poly: POLY_BYTES) */
    struct {
        scene_node_t *last, *next;  /* the last scene's nodes; room for the next */
        int (*boxes)[4];            /* what differs, then the rectangles repainted */
        int n, cap;
        bool known;                 /* false: the next scene repaints everything */
        uint16_t bg;
        uint16_t rim;               /* the ring around a 240 canvas: bg, or the colour its square's corners agree on */
    } scene;
    int clip[4];                /* where primitives draw: canvas x0, y0, x1, y1 (exclusive) */
    bool painting;              /* in a canvas node's draw function: drawing calls work, */
    int ox, oy;                 /* from the node's corner */
    bool presented;             /* it has shown a scene (the host gets it back when it goes) */
    struct { bool down; int x, y; uint32_t at, seen; } touch;   /* (on the square); seen: at when last presented */
    int co, cs;                 /* the canvas: its corner in the frame buffer, its size (SQ_AT, SQ or 0, FB) */
    bool touch_handler, finger_handler;
    unsigned input_losses;
    volatile bool touch_read;   /* the script called touch(): presses on its square are its own */
    struct {
        uint32_t frames, over, last_frame_ms, fps_since, fps_frames;
        float fps, lua_ms, max_lua_ms;
        uint32_t touch_ms;
        badge_script_timing_t time;
    } perf;
};

static uint32_t now_ms(badge_script_t *s) { return s->h.now_ms ? s->h.now_ms(s->h.user) : 0; }

/* Event arguments (up to the size of Jarvis's answers, 16 KB and more): with the host's allocator
   (PSRAM on the badge), not the internal RAM malloc() takes from. */
static char *ev_dup(badge_script_t *s, const char *text)
{
    size_t n = strlen(text) + 1;
    char *p = s->h.realloc ? s->h.realloc(NULL, n) : malloc(n);
    if (p) memcpy(p, text, n);
    return p;
}

static void ev_free(badge_script_t *s, char *p)
{
    if (!p) return;
    if (s->h.realloc) s->h.realloc(p, 0);
    else free(p);
}

static void utf8_clean(char *t);
static void logf_(badge_script_t *s, const char *fmt, ...)
{
    char line[300];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof line, fmt, ap);
    va_end(ap);
    utf8_clean(line);                               /* (a long error is cut here, perhaps inside a character) */
    if (s->h.log) s->h.log(line, s->h.user);
}

static badge_script_t *self(lua_State *L)
{
    badge_script_t *s;
    lua_getallocf(L, (void **)&s);
    return s;
}

/* ------------------------------------------------------------------ limits */
static void *host_resize(lua_heap_t *heap, void *ptr, size_t size)
{
    if (!size) {
        if (heap->resize) heap->resize(ptr, 0);
        else free(ptr);
        return NULL;
    }
    return heap->resize ? heap->resize(ptr, size) : realloc(ptr, size);
}

static int pool_class(size_t size) { return size && size <= POOL_MAX ? (int)((size - 1) / POOL_GRAIN) : -1; }

static void *pool_take(lua_heap_t *heap, int k)
{
    void *p = heap->free[k];
    if (p) {
        heap->free[k] = *(void **)p;
        return p;
    }
    size_t size = (size_t)(k + 1) * POOL_GRAIN;
    if (heap->left < size) {
        if (heap->paged + POOL_PAGE > heap->cap + POOL_PAGE) return NULL;     /* (Lua collects, then retries) */
        pool_page_t *page = host_resize(heap, NULL, POOL_PAGE);
        if (!page) return NULL;
        page->next = heap->pages, heap->pages = page;
        heap->bump = (char *)page + POOL_GRAIN, heap->left = POOL_PAGE - POOL_GRAIN;
        heap->paged += POOL_PAGE;
    }
    p = heap->bump;
    heap->bump += size, heap->left -= size;
    return p;
}

static void pool_give(lua_heap_t *heap, void *p, int k)
{
    *(void **)p = heap->free[k];
    heap->free[k] = p;
}

static void heap_release(lua_heap_t *heap)        /* after lua_close: every block is free */
{
    while (heap->pages) {
        pool_page_t *next = heap->pages->next;
        host_resize(heap, heap->pages, 0);
        heap->pages = next;
    }
    memset(heap->free, 0, sizeof heap->free);
    heap->left = heap->paged = 0;
}

static void *heap_resize(void *ud, void *ptr, size_t osize, size_t nsize)
{
    lua_heap_t *heap = ud;
    size_t old = ptr ? osize : 0;
    int from = ptr ? pool_class(old) : -1, to = pool_class(nsize);
    if (nsize == 0) {
        if (from >= 0) pool_give(heap, ptr, from);
        else if (ptr) host_resize(heap, ptr, 0);
        heap->used -= old;
        return NULL;
    }
    if (nsize > old && nsize - old > heap->cap - heap->used) return NULL;
    void *p;
    if (ptr && from == to && to >= 0) p = ptr;                      /* the same class: it fits already */
    else if (to < 0 && from < 0) p = host_resize(heap, ptr, nsize);
    else {
        p = to >= 0 ? pool_take(heap, to) : host_resize(heap, NULL, nsize);
        if (!p) return NULL;
        if (ptr) {
            memcpy(p, ptr, old < nsize ? old : nsize);
            if (from >= 0) pool_give(heap, ptr, from);
            else host_resize(heap, ptr, 0);
        }
    }
    if (p) heap->used = heap->used - old + nsize;
    return p;
}

static void *alloc(void *ud, void *ptr, size_t osize, size_t nsize)
{
    badge_script_t *s = ud;
    return heap_resize(&s->heap, ptr, osize, nsize);
}

static void hook(lua_State *L, lua_Debug *ar)
{
    (void)ar;
    badge_script_t *s = self(L);
    s->steps += HOOK_EVERY;
    if (s->h.breathe && s->steps % (16 * HOOK_EVERY) == 0) {      /* (the clock read every 16 000 only) */
        uint32_t now = s->h.now_ms(s->h.user);
        if (now - s->breathed_ms >= BADGE_SCRIPT_BREATHE_MS) {
            s->h.breathe(s->h.user);
            s->breathed_ms = s->h.now_ms(s->h.user);
        }
    }
    if (s->steps > s->limit) {
        s->over_steps = true;
        luaL_error(L, "script ran too long (over %d instructions in one call)", (int)s->limit);
    }
}

/* lstrlib.c's match() (LUA_BADGE): pattern matching runs in C, where the count hook does not. */
void badge_script_match_step(lua_State *L)
{
    badge_script_t *s = self(L);
    if (++s->steps > s->limit) {
        s->over_steps = true;
        luaL_error(L, "script ran too long (a pattern match over %d steps in one call)", (int)s->limit);
    }
}

/* Text for Jarvis: the WebSocket carries only valid UTF-8 (the server drops the connection on
   anything else), so other bytes become '?'. In place. */
static void utf8_clean(char *t)
{
    unsigned char *p = (unsigned char *)t;
    while (*p) {
        int n = *p < 0x80 ? 0 : (*p & 0xe0) == 0xc0 ? 1 : (*p & 0xf0) == 0xe0 ? 2 : (*p & 0xf8) == 0xf0 ? 3 : -1;
        bool ok = n >= 0 && !(n == 1 && *p < 0xc2) && !(n == 3 && *p > 0xf4);
        for (int i = 1; ok && i <= n; i++) ok = (p[i] & 0xc0) == 0x80;
        if (ok && n == 2) ok = !(*p == 0xe0 && p[1] < 0xa0) && !(*p == 0xed && p[1] > 0x9f);  /* overlong, surrogates */
        if (ok && n == 3) ok = !(*p == 0xf0 && p[1] < 0x90) && !(*p == 0xf4 && p[1] > 0x8f);
        if (!ok) {
            *p++ = '?';
            continue;
        }
        p += n + 1;
    }
}

/* A string error gets the traceback; an error object (a table with __tostring: a message meant for
   the reader as it is, such as the check's) is its text alone. */
static int traceback(lua_State *L)
{
    if (lua_type(L, 1) == LUA_TTABLE && luaL_getmetafield(L, 1, "__tostring") != LUA_TNIL) {
        lua_pop(L, 1);
        luaL_tolstring(L, 1, NULL);
        return 1;
    }
    const char *msg = lua_tostring(L, 1);
    luaL_traceback(L, L, msg ? msg : "(error object is not a string)", 1);
    return 1;
}

/* Call the function on top of the stack (below it: nargs arguments) with the limits; errors are
   logged and reported. Returns true when it ran without error. */
static uint32_t now_us(badge_script_t *s);
static bool call_n(badge_script_t *s, int nargs, int nres, const char *what)
{
    lua_State *L = s->L;
    int base = lua_gettop(L) - nargs;
    lua_pushcfunction(L, traceback);
    lua_insert(L, base);
    s->steps = 0;
    s->draw_pixels = 0;
    s->over_steps = s->over_draw = false;
    s->breathed_ms = s->h.now_ms(s->h.user);
    if (!s->limit) s->limit = s->h.step_limit;
    const bool timed = strcmp(what, KABI_EVENT_FRAME) != 0;     /* (a frame times itself) */
    const uint32_t t0 = timed ? now_us(s) : 0;
    if (timed) s->perf.time.call_present_us = 0;
    int r = lua_pcall(L, nargs, nres, base);
    if (timed) {
        badge_script_timing_t *t = &s->perf.time;
        t->call_us = now_us(s) - t0, t->call_steps = s->steps, t->call_pixels = s->draw_pixels;
        *(strcmp(what, "timer") ? &t->other_us : &t->timers_us) += t->call_us;
    }
    s->limit = s->h.step_limit;
    if (r != LUA_OK) {
        const char *m = lua_tostring(L, -1);
        snprintf(s->err, sizeof s->err, "%s: %s", what, m ? m : "error");
        utf8_clean(s->err);
        if (!s->quiet) {                            /* (a frame that keeps failing: told once) */
            logf_(s, "script %s: %s", s->name, s->err);
            if (s->h.error) s->h.error(s->err, s->h.user);
        }
        lua_pop(L, 1);
    }
    lua_remove(L, base);
    return r == LUA_OK;
}
/* A callback other than a frame: something may have changed, so paused frames resume. */
static bool call(badge_script_t *s, int nargs, const char *what)
{
    s->frames_paused = false;
    return call_n(s, nargs, 0, what);
}

/* ------------------------------------------------------------------ JSON <-> Lua */
/* Only inside a protected call (it allocates, and may raise). */
static void push_json(lua_State *L, const cJSON *j, int depth)
{
    luaL_checkstack(L, 3, "event data nested too deep");
    if (depth > MAX_DEPTH || !j || cJSON_IsNull(j)) {
        lua_pushnil(L);
    } else if (cJSON_IsBool(j)) {
        lua_pushboolean(L, cJSON_IsTrue(j));
    } else if (cJSON_IsNumber(j)) {
        double d = j->valuedouble;
        if (d == (double)(lua_Integer)d && d > -9.0e15 && d < 9.0e15) lua_pushinteger(L, (lua_Integer)d);
        else lua_pushnumber(L, d);
    } else if (cJSON_IsString(j)) {
        lua_pushstring(L, j->valuestring);
    } else if (cJSON_IsArray(j)) {
        lua_createtable(L, cJSON_GetArraySize(j), 0);
        int i = 1;
        for (const cJSON *e = j->child; e; e = e->next) {
            push_json(L, e, depth + 1);
            lua_rawseti(L, -2, i++);
        }
    } else if (cJSON_IsObject(j)) {
        lua_newtable(L);
        for (const cJSON *e = j->child; e; e = e->next) {
            push_json(L, e, depth + 1);
            lua_setfield(L, -2, e->string);
        }
    } else {
        lua_pushnil(L);
    }
}

/* A Lua value as JSON, for send(). Raises no Lua error (a longjmp would leak the cJSON tree): what
   cannot be sent becomes null (functions, nesting deeper than MAX_DEPTH, a cycle). *budget counts
   down the bytes the text will take; below 0 the caller refuses it, and the rest is not built. */
static cJSON *to_json(lua_State *L, int idx, int depth, long *budget)
{
    idx = lua_absindex(L, idx);
    if (*budget < 0 || !lua_checkstack(L, 3)) return cJSON_CreateNull();
    *budget -= 8;
    switch (lua_type(L, idx)) {
    case LUA_TBOOLEAN: return cJSON_CreateBool(lua_toboolean(L, idx));
    case LUA_TNUMBER: return cJSON_CreateNumber(lua_tonumber(L, idx));
    case LUA_TSTRING: {
        size_t n;
        const char *str = lua_tolstring(L, idx, &n);      /* a string already: no conversion */
        *budget -= (long)n;
        if (*budget < 0) return cJSON_CreateNull();
        cJSON *j = cJSON_CreateString(str);
        if (j) utf8_clean(j->valuestring);
        return j;
    }
    case LUA_TTABLE: {
        if (depth >= MAX_DEPTH) return cJSON_CreateNull();
        lua_Integer n = (lua_Integer)lua_rawlen(L, idx);
        bool array = n > 0;
        if (array) {                     /* a sequence and nothing else */
            lua_pushnil(L);
            lua_Integer count = 0;
            while (lua_next(L, idx)) {
                count++;
                lua_pop(L, 1);
            }
            array = count == n;
        }
        cJSON *out = array ? cJSON_CreateArray() : cJSON_CreateObject();
        if (!out) return NULL;
        if (array) {
            for (lua_Integer i = 1; i <= n && *budget >= 0; i++) {
                lua_rawgeti(L, idx, i);
                cJSON_AddItemToArray(out, to_json(L, -1, depth + 1, budget));
                lua_pop(L, 1);
            }
        } else {
            lua_pushnil(L);
            while (lua_next(L, idx)) {
                char k[48];
                const char *key = NULL;
                if (lua_type(L, -2) == LUA_TSTRING) {
                    key = lua_tostring(L, -2);
                } else if (lua_isinteger(L, -2)) {             /* formatted here: no allocation */
                    snprintf(k, sizeof k, LUA_INTEGER_FMT, (LUAI_UACINT)lua_tointeger(L, -2));
                    key = k;
                } else if (lua_type(L, -2) == LUA_TNUMBER) {
                    snprintf(k, sizeof k, "%.14g", (double)lua_tonumber(L, -2));
                    key = k;
                }
                if (key && *budget >= 0) {
                    *budget -= (long)strlen(key);
                    cJSON *v = to_json(L, -1, depth + 1, budget);
                    char *clean = strdup(key);                    /* cJSON copies the key */
                    if (clean) utf8_clean(clean);
                    if (!clean || !cJSON_AddItemToObject(out, clean, v)) cJSON_Delete(v);
                    free(clean);
                }
                lua_pop(L, 1);
            }
        }
        return out;
    }
    default: return cJSON_CreateNull();
    }
}

/* ------------------------------------------------------------------ the API */
static int l_print(lua_State *L)
{
    badge_script_t *s = self(L);
    int n = lua_gettop(L);           /* (before buffinit: in 5.4 it pushes a placeholder) */
    luaL_Buffer b;
    luaL_buffinit(L, &b);
    for (int i = 1; i <= n; i++) {
        if (i > 1) luaL_addchar(&b, '\t');
        luaL_tolstring(L, i, NULL);
        luaL_addvalue(&b);
    }
    luaL_pushresult(&b);
    logf_(s, "[%s] %s", s->name, lua_tostring(L, -1));
    return 0;
}

static int l_now(lua_State *L)
{
    lua_pushinteger(L, now_ms(self(L)));
    return 1;
}

static int add_timer(lua_State *L, bool repeat)
{
    badge_script_t *s = self(L);
    lua_Integer ms = luaL_checkinteger(L, 1);
    luaL_checktype(L, 2, LUA_TFUNCTION);
    if (ms < 0) ms = 0;
    if (ms > MAX_DELAY_MS) ms = MAX_DELAY_MS;
    if (repeat && ms < MIN_PERIOD_MS) ms = MIN_PERIOD_MS;
    for (int i = 0; i < MAX_TIMERS; i++) {
        if (s->timers[i].id) continue;
        lua_pushvalue(L, 2);
        s->timers[i].ref = luaL_ref(L, LUA_REGISTRYINDEX);
        s->timers[i].id = ++s->next_timer;
        s->timers[i].due = now_ms(s) + (uint32_t)ms;
        s->timers[i].period = repeat ? (uint32_t)ms : 0;
        lua_pushinteger(L, s->timers[i].id);
        return 1;
    }
    return luaL_error(L, "too many timers (%d)", MAX_TIMERS);
}
static int l_after(lua_State *L) { return add_timer(L, false); }
static int l_every(lua_State *L) { return add_timer(L, true); }

static void drop_timer(badge_script_t *s, int i)
{
    luaL_unref(s->L, LUA_REGISTRYINDEX, s->timers[i].ref);
    s->timers[i].id = 0;
}

static int l_cancel(lua_State *L)
{
    badge_script_t *s = self(L);
    lua_Integer id = luaL_checkinteger(L, 1);
    for (int i = 0; i < MAX_TIMERS; i++)
        if (s->timers[i].id && s->timers[i].id == id) drop_timer(s, i);
    return 0;
}

static int l_on(lua_State *L)
{
    badge_script_t *s = self(L);
    luaL_checkstring(L, 1);
    if (!lua_isnoneornil(L, 2)) luaL_checktype(L, 2, LUA_TFUNCTION);
    if (!strcmp(lua_tostring(L, 1), KABI_EVENT_TOUCH)) s->touch_handler = lua_isfunction(L, 2);
    if (!strcmp(lua_tostring(L, 1), KABI_EVENT_FINGER)) s->finger_handler = lua_isfunction(L, 2);
    lua_rawgeti(L, LUA_REGISTRYINDEX, s->handlers);
    lua_pushvalue(L, 1);
    lua_pushvalue(L, 2);
    lua_rawset(L, -3);
    return 0;
}

static int l_send(lua_State *L)
{
    badge_script_t *s = self(L);
    char name[48];
    size_t nlen;
    const char *n = luaL_checklstring(L, 1, &nlen);
    luaL_argcheck(L, nlen > 0 && nlen < sizeof name, 1, "name: 1 to 47 bytes");
    memcpy(name, n, nlen + 1);
    utf8_clean(name);
    /* At most SEND_BURST at once, then SEND_PER_S a second: false when over (or the link's queue is full). */
    uint32_t now = now_ms(s), step = 1000 / SEND_PER_S;
    while (s->send_tokens < SEND_BURST && now - s->send_tokens_ms >= step) {
        s->send_tokens++;
        s->send_tokens_ms += step;
    }
    if (s->send_tokens >= SEND_BURST) s->send_tokens_ms = now;
    if (s->send_tokens == 0) {
        lua_pushboolean(L, 0);
        return 1;
    }
    long budget = MAX_JSON;
    cJSON *j = to_json(L, 2, 0, &budget);
    char *text = budget >= 0 ? cJSON_PrintUnformatted(j) : NULL;
    cJSON_Delete(j);
    if (budget < 0 || (text && strlen(text) > MAX_JSON)) {
        free(text);
        return luaL_error(L, "send: data too large (at most %d bytes of JSON)", MAX_JSON);
    }
    if (!text) return luaL_error(L, "send: out of memory");
    s->send_tokens--;
    bool ok = s->h.send ? s->h.send(name, text, s->h.user) : false;
    free(text);
    lua_pushboolean(L, ok);
    return 1;
}

/* show(text [, ms [, color]]): a line of text on the screen; show(nil) hides it. */
static const struct { const char *name; uint32_t rgb; } COLORS[] = {
    {"white", 0xffffff}, {"red", 0xff3b30}, {"green", 0x34c759}, {"blue", 0x0a84ff}, {"yellow", 0xffd60a},
    {"orange", 0xff9f0a}, {"cyan", 0x64d2ff}, {"magenta", 0xff2d92}, {"purple", 0xbf5af2}, {"pink", 0xff6b9a},
    {"gray", 0x8e8e93}, {"black", 0x000000},
};

#define COLOR_HELP "a colour: a name (white, red, green, blue, yellow, orange, cyan, magenta, purple, pink, " \
                   "gray, black) or \"#rrggbb\""

/* A colour: a name above or "#rrggbb". */
static bool parse_color(const char *c, uint32_t *rgb)
{
    if (!c) return false;
    if (c[0] == '#' && strlen(c) == 7) {
        char *end;
        unsigned long v = strtoul(c + 1, &end, 16);
        if (!*end) {
            *rgb = (uint32_t)v;
            return true;
        }
    }
    for (size_t i = 0; i < sizeof COLORS / sizeof COLORS[0]; i++) {
        if (!strcmp(c, COLORS[i].name)) {
            *rgb = COLORS[i].rgb;
            return true;
        }
    }
    return false;
}

static uint32_t check_color(lua_State *L, int idx, uint32_t def)
{
    if (lua_isnoneornil(L, idx)) return def;
    uint32_t rgb;
    if (!parse_color(lua_tostring(L, idx), &rgb)) luaL_argerror(L, idx, COLOR_HELP);
    return rgb;
}

static int l_show(lua_State *L)
{
    badge_script_t *s = self(L);
    if (lua_isnoneornil(L, 1)) {
        s->held_show = false;
        if (s->h.show) s->h.show(NULL, 0, 0, s->h.user);
        return 0;
    }
    lua_settop(L, 3);                        /* (luaL_tolstring pushes: keep 1..3 the arguments) */
    char text[MAX_SHOW];
    size_t n;
    const char *t = luaL_tolstring(L, 1, &n);
    snprintf(text, sizeof text, "%s", t);
    utf8_clean(text);
    lua_Integer ms = luaL_optinteger(L, 2, 3000);
    if (ms < 0) ms = 0;
    if (ms > MAX_DELAY_MS) ms = MAX_DELAY_MS;
    uint32_t rgb = check_color(L, 3, 0xffffff);
    s->held_show = true;                     /* (hidden when the script goes) */
    if (s->h.show) s->h.show(text, (int)ms, rgb, s->h.user);
    return 0;
}

/* tone(freq, ms [, volume]) and melody({{freq, ms [, volume]}, ...}): through the speaker when
   Jarvis is not speaking; freq 0 is a rest. Returns false when it cannot play now. */
static int play_notes(lua_State *L, int list)
{
    badge_script_t *s = self(L);
    lua_Integer n = (lua_Integer)lua_rawlen(L, list);
    luaL_argcheck(L, n >= 1 && n <= MAX_NOTES, 1, "1 to 64 notes");
    cJSON *out = cJSON_CreateArray();
    long total = 0;
    const char *err = NULL;
    for (lua_Integer i = 1; i <= n && !err; i++) {
        lua_rawgeti(L, list, i);
        if (!lua_istable(L, -1)) {
            err = "each note is {freq, ms [, volume]}";
        } else {
            lua_rawgeti(L, -1, 1);
            lua_rawgeti(L, -2, 2);
            lua_rawgeti(L, -3, 3);
            lua_Number f = lua_tonumber(L, -3), ms = lua_tonumber(L, -2);
            lua_Number v = lua_isnumber(L, -1) ? lua_tonumber(L, -1) : 60;
            lua_pop(L, 3);
            if (!(f == 0 || (f >= 50 && f <= 8000))) err = "freq: 0 (a rest) or 50 to 8000 Hz";
            else if (!(ms >= 10 && ms <= 2000)) err = "ms: 10 to 2000 a note";
            else if (!(v >= 0 && v <= 100)) err = "volume: 0 to 100";
            else {
                total += (long)ms;
                cJSON *nt = cJSON_CreateArray();
                cJSON_AddItemToArray(nt, cJSON_CreateNumber((int)f));
                cJSON_AddItemToArray(nt, cJSON_CreateNumber((int)ms));
                cJSON_AddItemToArray(nt, cJSON_CreateNumber((int)v));
                cJSON_AddItemToArray(out, nt);
            }
        }
        lua_pop(L, 1);
    }
    if (!err && total > MAX_SOUND_MS) err = "at most 8 s of sound at once";
    if (err) {
        cJSON_Delete(out);
        return luaL_argerror(L, 1, err);
    }
    char *json = cJSON_PrintUnformatted(out);
    cJSON_Delete(out);
    bool ok = json && s->h.sound && s->h.sound(json, s->h.user);
    free(json);
    lua_pushboolean(L, ok);
    return 1;
}

static int l_tone(lua_State *L)
{
    lua_Number f = luaL_checknumber(L, 1), ms = luaL_checknumber(L, 2);
    lua_Number v = luaL_optnumber(L, 3, 60);
    lua_settop(L, 0);
    lua_createtable(L, 1, 0);
    lua_createtable(L, 3, 0);
    lua_pushnumber(L, f);
    lua_rawseti(L, -2, 1);
    lua_pushnumber(L, ms);
    lua_rawseti(L, -2, 2);
    lua_pushnumber(L, v);
    lua_rawseti(L, -2, 3);
    lua_rawseti(L, -2, 1);
    return play_notes(L, 1);
}

static int l_melody(lua_State *L)
{
    luaL_checktype(L, 1, LUA_TTABLE);
    return play_notes(L, 1);
}

/* store: a storage primitive only. What to keep, and when, is the app's. */
static const char *store_key(lua_State *L)
{
    size_t n;
    const char *key = luaL_checklstring(L, 1, &n);
    if (!n || n > KABI_LIMIT_APP_STORE_KEY || strspn(key, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-") != n)
        luaL_error(L, "store key: 1 to %d of A-Z, a-z, 0-9, _ . -", KABI_LIMIT_APP_STORE_KEY);
    return key;
}

static int l_store_get(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *key = store_key(L);
    if (!s->h.store_get) {
        lua_pushnil(L);
        return 1;
    }
    luaL_Buffer b;
    char *out = luaL_buffinitsize(L, &b, KABI_LIMIT_APP_STORE);
    int n = s->h.store_get(key, out, KABI_LIMIT_APP_STORE, s->h.user);
    if (n < 0) {
        lua_pushnil(L);
        return 1;
    }
    luaL_pushresultsize(&b, (size_t)n);
    return 1;
}

static int l_store_set(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *key = store_key(L);
    size_t n = 0;
    const char *value = NULL;
    if (!lua_isnoneornil(L, 2)) {
        if (lua_type(L, 2) != LUA_TSTRING) return luaL_error(L, "store.set(key, value): value must be a string or nil");
        value = lua_tolstring(L, 2, &n);
    }
    int r = s->h.store_set ? s->h.store_set(key, value, n, s->h.user) : 2;
    if (!r) {
        lua_pushboolean(L, 1);
        return 1;
    }
    lua_pushboolean(L, 0);
    lua_pushstring(L, r == 1 ? "full" : "unavailable");
    return 2;
}

static int l_battery(lua_State *L)
{
    badge_script_t *s = self(L);
    int b = s->h.battery ? s->h.battery(s->h.user) : -1;
    if (b < 0) lua_pushnil(L);
    else lua_pushinteger(L, b);
    return 1;
}

/* _call(op, args [, fn]): a request for Jarvis (say, ask, tool, clock, remember, recall: the
   prelude below wraps them). fn(result) or fn(nil, error) when the answer comes (or after 60 s).
   Returns false when it could not be sent (offline, or 8 already waiting). */
static int l_call(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *op = luaL_checkstring(L, 1);
    luaL_argcheck(L, strlen(op) < 16, 1, "op too long");
    bool has_fn = !lua_isnoneornil(L, 3);
    if (has_fn) luaL_checktype(L, 3, LUA_TFUNCTION);
    int slot = -1;
    for (int i = 0; i < MAX_CALLS && slot < 0; i++)
        if (!s->calls[i].id) slot = i;
    if (has_fn && slot < 0) {
        lua_pushboolean(L, 0);
        return 1;
    }
    long budget = CALL_JSON;
    cJSON *j = to_json(L, 2, 0, &budget);
    char *args = budget >= 0 ? cJSON_PrintUnformatted(j) : NULL;
    cJSON_Delete(j);
    if (!args) return luaL_error(L, "%s: the request is too large (at most %d bytes of JSON)", op, CALL_JSON);
    int id = ++s->next_call;
    if (id <= 0) id = s->next_call = 1;
    bool ok = s->h.call && s->h.call(id, op, args, s->h.user);
    free(args);
    if (ok && has_fn) {
        lua_pushvalue(L, 3);
        s->calls[slot].ref = luaL_ref(L, LUA_REGISTRYINDEX);
        s->calls[slot].id = id;
        s->calls[slot].at = now_ms(s);
    }
    lua_pushboolean(L, ok);
    return 1;
}

/* The answers' wrappers: what a script calls. */
static int l_brightness(lua_State *L)
{
    badge_script_t *s = self(L);
    int pct = -1;
    if (!lua_isnoneornil(L, 1)) {
        lua_Integer p = luaL_checkinteger(L, 1);
        pct = p < 0 ? 0 : p > 100 ? 100 : (int)p;          /* (how dark an app may go: the embedder's) */
    }
    s->held_brightness = pct >= 0;
    int now = s->h.brightness ? s->h.brightness(pct, s->h.user) : -1;
    if (now < 0) lua_pushnil(L);
    else lua_pushinteger(L, now > 100 ? 100 : now);
    return 1;
}

static int l_voice_level(lua_State *L)
{
    badge_script_t *s = self(L);
    int v = s->h.voice_level ? s->h.voice_level(s->h.user) : 0;
    lua_pushinteger(L, v < 0 ? 0 : v > 100 ? 100 : v);
    return 1;
}

static int l_mic_level(lua_State *L)
{
    badge_script_t *s = self(L);
    int v = s->h.mic_level ? s->h.mic_level(s->h.user) : -1;
    if (v < 0) lua_pushnil(L);
    else lua_pushinteger(L, v);
    return 1;
}

/* use(name): the library `name` (host->lib), run once with the program's globals; its value is
   kept in the registry, so a second use() returns the same one. A library that uses itself, even
   through another, is an error rather than a loop. */
static const char LIBS[] = "badge.libs";
static const char RUNTIME[] = "badge.runtime";      /* the runtime table (open_sandbox) */

/* A library's code without its debug information (line numbers, local names): about 30% less of an
   app's 256 KiB (display.lua 50 -> 35 KiB). Libraries are trusted text compiled here; only their own
   error positions lose the line (lib:display:?), never an app's. */
typedef struct { luaL_Buffer b; int init; } dump_t;
static int dump_part(lua_State *L, const void *p, size_t n, void *ud)
{
    dump_t *d = ud;
    if (!d->init) { d->init = 1; luaL_buffinit(L, &d->b); }
    luaL_addlstring(&d->b, p, n);
    return 0;
}
static int strip_debug(lua_State *L, const char *chunk)        /* the function on top: replaced */
{
    dump_t d = {.init = 0};
    if (lua_dump(L, dump_part, &d, 1) != 0 || !d.init) return LUA_OK;   /* (keep it as it is) */
    luaL_pushresult(&d.b);
    lua_remove(L, -2);                         /* the original: garbage before the copy is built */
    size_t n;
    const char *code = lua_tolstring(L, -1, &n);
    int r = luaL_loadbufferx(L, code, n, chunk, "b");
    if (r != LUA_OK) return r;
    lua_remove(L, -2);                                             /* the dump */
    lua_gc(L, LUA_GCCOLLECT);                  /* both freed now: an app starts with what it keeps */
    return LUA_OK;
}

/* Run `text` (freed here, whatever happens) once under `key` in LIBS: the stack has the libraries
   table at 2. Returns 1 with the value on top. */
static int run_once(lua_State *L, const char *key, const char *chunk, char *text, size_t len, bool system,
                    const char *missing)
{
    badge_script_t *s = self(L);
    lua_pushlightuserdata(L, (void *)LIBS);                         /* loading: a marker */
    lua_setfield(L, 2, key);
    luaL_checkstack(L, 4, NULL);
    /* Nothing that can raise between getting the text and freeing it: it would leak. */
    int r = text ? luaL_loadbufferx(L, text, len, chunk, "t") : LUA_ERRFILE;
    free(text);
    if (r == LUA_OK) r = strip_debug(L, chunk);
    if (r != LUA_OK) {
        if (!text) lua_pushstring(L, missing);
        lua_pushnil(L);
        lua_setfield(L, 2, key);
        return lua_error(L);
    }
    lua_pushvalue(L, 1);
    if (system) lua_getfield(L, LUA_REGISTRYINDEX, RUNTIME);
    r = lua_pcall(L, system ? 2 : 1, 1, 0);
    if (r != LUA_OK || s->over_steps) {                             /* (ran too long: passed on as is) */
        lua_pushnil(L);
        lua_setfield(L, 2, key);
        return lua_error(L);
    }
    if (lua_isnil(L, -1)) {
        lua_pop(L, 1);
        lua_pushboolean(L, 1);
    }
    lua_pushvalue(L, -1);
    lua_setfield(L, 2, key);
    return 1;
}

/* What is already there for `key` (returns 1 with it on top), or 0 (nothing pushed). */
static int kept(lua_State *L, const char *key)
{
    lua_getfield(L, 2, key);
    if (lua_islightuserdata(L, -1)) return luaL_error(L, "%s uses itself", key);
    if (!lua_isnil(L, -1)) return 1;
    lua_pop(L, 1);
    return 0;
}

bool badge_script_name_ok(const char *name)
{
    size_t n = strlen(name);
    if (n < 1 || n > 24 || name[0] < 'a' || name[0] > 'z') return false;
    for (const char *p = name; *p; p++)
        if (!((*p >= 'a' && *p <= 'z') || (*p >= '0' && *p <= '9') || *p == '_')) return false;
    return true;
}

static int l_use(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *name = luaL_checkstring(L, 1);
    luaL_argcheck(L, badge_script_name_ok(name), 1, "a library name: a-z, 0-9 and _");
    lua_settop(L, 1);
    lua_getfield(L, LUA_REGISTRYINDEX, LIBS);                       /* 2: the libraries */
    if (kept(L, name)) return 1;
    char chunk[40], missing[80];
    snprintf(chunk, sizeof chunk, "=lib:%s", name);
    snprintf(missing, sizeof missing, "no library %s on this badge (Jarvis sends them)", name);
    size_t len = 0;
    bool system = false;
    char *text = s->h.lib ? s->h.lib(name, &len, &system, s->h.user) : NULL;
    return run_once(L, name, chunk, text, len, system, missing);
}

/* ------------------------------------------------------------------ gfx: the frame buffer */
/* The frame buffer is the whole round screen, FB x FB. A script's canvas is in it: the 240 x 240
   square in the middle (the default) or the whole circle (gfx.canvas(360)). Coordinates are the
   canvas's. Pixels change only through gfx.scene: drawing calls work inside a canvas node's draw
   function, and every primitive draws only inside the clip rectangle (canvas coordinates). */
enum { FB = 360, SQ = 240, SQ_AT = (FB - SQ) / 2, TEXT_MIN = 8, TEXT_MAX = 200 };

/* A pixel coordinate or size: any number, rounded down (programs compute them with fractions);
   far out of range clamps (the clip does the rest). */
static lua_Number clamp_coord(lua_Number v)
{
    if (v != v) return 0;                           /* NaN */
    if (v > 1e6) return 1000000;
    if (v < -1e6) return -1000000;
    return floor(v);
}

static lua_Integer coord(lua_State *L, int idx) { return (lua_Integer)clamp_coord(luaL_checknumber(L, idx)); }

static uint32_t color_at(lua_State *L, int idx)
{
    if (lua_type(L, idx) == LUA_TNUMBER) return (uint32_t)luaL_checkinteger(L, idx) & 0xffffff;
    uint32_t rgb;
    if (!parse_color(luaL_checkstring(L, idx), &rgb)) luaL_argerror(L, idx, COLOR_HELP);
    return rgb;
}

static uint16_t rgb565(uint32_t rgb)
{
    return (uint16_t)(((rgb >> 8) & 0xf800) | ((rgb >> 5) & 0x07e0) | ((rgb >> 3) & 0x001f));
}

static void clip_all(badge_script_t *s)
{
    s->clip[0] = s->clip[1] = 0;
    s->clip[2] = s->clip[3] = s->cs;
}

static bool framebuffer(badge_script_t *s)
{
    if (!s->fb) {                                   /* outside the Lua heap: not in the 256 KB */
        s->fb = s->h.realloc ? s->h.realloc(NULL, FB * FB * 2) : malloc(FB * FB * 2);
        if (!s->fb) return false;
        memset(s->fb, 0, FB * FB * 2);
        s->scene.known = false;
    }
    return true;
}

static badge_script_t *fb_of(lua_State *L)
{
    badge_script_t *s = self(L);
    if (!framebuffer(s)) luaL_error(L, "gfx: no memory for the frame buffer");
    return s;
}

/* The script, when it may draw now: inside a canvas node's draw function. */
static badge_script_t *painter(lua_State *L)
{
    badge_script_t *s = self(L);
    if (!s->painting) luaL_error(L, "gfx: draw inside a canvas node's draw function (ui.canvas{draw = ...})");
    return s;
}

/* A drawing call's coordinate: from the canvas node's corner. */
static lua_Integer at_x(lua_State *L, badge_script_t *s, int idx) { return coord(L, idx) + s->ox; }
static lua_Integer at_y(lua_State *L, badge_script_t *s, int idx) { return coord(L, idx) + s->oy; }

/* The part of (x, y, w, h) (canvas coordinates) inside the clip, in the frame buffer's; false if none. */
static bool clip_on(badge_script_t *s, lua_Integer x, lua_Integer y, lua_Integer w, lua_Integer h,
                    int *x0, int *y0, int *x1, int *y1)
{
    lua_Integer a = x < s->clip[0] ? s->clip[0] : x, b = y < s->clip[1] ? s->clip[1] : y;
    lua_Integer c = x + w > s->clip[2] ? s->clip[2] : x + w, d = y + h > s->clip[3] ? s->clip[3] : y + h;
    if (w <= 0 || h <= 0 || a >= c || b >= d) return false;
    *x0 = (int)a + s->co, *y0 = (int)b + s->co, *x1 = (int)c + s->co, *y1 = (int)d + s->co;
    return true;
}

/* Native shapes iterate only visible rows/pixels. Even million-pixel coordinates
   cannot turn a clipped primitive into an unbounded Lua or C loop. */
static void graphics_work(lua_State *L, unsigned n)
{
    badge_script_t *s=self(L);
    if (n > BADGE_SCRIPT_DRAW_PIXELS - s->draw_pixels) {
        s->over_steps = s->over_draw = true;   /* pcall/coroutine cannot swallow resource exhaustion */
        luaL_error(L, "graphics work limit exceeded; draw less in one call or split work across frames");
    }
    s->draw_pixels += n;
}

/* The shapes (raster.c) draw into this script's frame buffer and clip, counted as its graphics work. */
static void raster_work(void *ctx, unsigned n) { graphics_work((lua_State *)ctx, n); }
#define RAS(L, s) (&(raster_t){(s)->fb, FB, (s)->co, (s)->clip, raster_work, (L), (s)->poly})

#define POLY_MAX RASTER_POLY_MAX
/* Its scratch, in the host's memory (PSRAM on the badge) and only once used: the points, the
   crossings of a sub-row, their directions and a row's coverage. As static arrays they took 22 KB of
   internal RAM, and the voice task then could not start (ESP_ERR_NO_MEM). */
#define POLY_BYTES RASTER_POLY_BYTES
static float *poly_scratch(lua_State *L, badge_script_t *s)
{
    if (!s->poly) s->poly = s->h.realloc ? s->h.realloc(NULL, POLY_BYTES) : malloc(POLY_BYTES);
    if (!s->poly) luaL_error(L, "gfx.poly: no memory");
    return s->poly;
}

static void draw_pixels(lua_State *L, badge_script_t *s, lua_Integer x, lua_Integer y, lua_Integer w, lua_Integer h,
                        const uint8_t *p)
{
    int x0, y0, x1, y1;
    if (!clip_on(s, x, y, w, h, &x0, &y0, &x1, &y1)) return;
    graphics_work(L, (unsigned)((x1 - x0) * (y1 - y0)));
    for (int r = y0; r < y1; r++) {
        const uint8_t *row = p + ((size_t)(r - y - s->co) * (size_t)w + (size_t)(x0 - x - s->co)) * 2;
        for (int q = x0; q < x1; q++, row += 2) s->fb[r * FB + q] = (uint16_t)(row[0] | row[1] << 8);
    }
}

static void draw_indexed(lua_State *L, badge_script_t *s, lua_Integer x, lua_Integer y, lua_Integer w, lua_Integer h,
                         const uint8_t *p, const uint8_t *palette, bool flip)
{
    int x0, y0, x1, y1;
    if (!clip_on(s, x, y, w, h, &x0, &y0, &x1, &y1)) return;
    graphics_work(L, (unsigned)((x1 - x0) * (y1 - y0)));
    for (int r = y0; r < y1; r++) {
        const uint8_t *row = p + (size_t)(r - y - s->co) * (size_t)w;
        lua_Integer c = x0 - x - s->co;
        uint16_t *out = s->fb + r * FB + x0;
        for (int q = x0; q < x1; q++, c++) {
            unsigned at = 2u * row[flip ? w - 1 - c : c];
            *out++ = (uint16_t)(palette[at] | palette[at + 1] << 8);
        }
    }
}

static int text_size(lua_Number sz) { return (int)(sz < TEXT_MIN ? TEXT_MIN : sz > TEXT_MAX ? TEXT_MAX : sz); }
static int text_tall(int size) { return size * 5 / 4 + 4; }        /* the line, with what hangs below it */
static int text_over(int size) { return size / 8 + 2; }            /* glyphs reach past their advance by up to this */

/* The width of text at size (UTF-8 cleaned into buf, 256 bytes). */
static int measure(badge_script_t *s, const char *t, int size, char buf[256])
{
    snprintf(buf, 256, "%s", t);
    utf8_clean(buf);
    return s->h.text && *buf ? s->h.text(NULL, NULL, 0, 0, buf, 0, size, s->h.user) : 0;
}

static void draw_text(lua_State *L, badge_script_t *s, lua_Integer left, lua_Integer y, const char *buf, int w,
                      uint32_t rgb, int size)
{
    int x0, y0, x1, y1, over = text_over(size);
    if (!s->h.text || !w || !clip_on(s, left - over, y, w + 2 * over, text_tall(size), &x0, &y0, &x1, &y1)) return;
    graphics_work(L, (unsigned)((x1 - x0) * (y1 - y0)));
    const int clip[4] = {x0, y0, x1, y1};
    s->h.text(s->fb, clip, (int)(left + s->co), (int)(y + s->co), buf, rgb, size, s->h.user);
}

static void fill(lua_State *L, badge_script_t *s, uint16_t v)
{
    int x0, y0, x1, y1;
    if (!clip_on(s, 0, 0, s->cs, s->cs, &x0, &y0, &x1, &y1)) return;
    graphics_work(L, (unsigned)((x1 - x0) * (y1 - y0)));
    for (int r = y0; r < y1; r++)
        for (int q = x0; q < x1; q++) s->fb[r * FB + q] = v;
}

/* ---- the drawing calls (inside a canvas node) */
static int l_gfx_circle(lua_State *L)
{
    badge_script_t *s = painter(L);
    float x = at_x(L, s, 1), y = at_y(L, s, 2), r = coord(L, 3);
    uint16_t color = rgb565(color_at(L, 4));
    bool filled = lua_toboolean(L, 5);
    float width = lua_isnoneornil(L, 6) ? 2 : coord(L, 6);
    raster_circle(RAS(L, s), x, y, r, filled ? r + 1 : width, color);
    return 0;
}

static int l_gfx_arc(lua_State *L)
{
    badge_script_t *s = painter(L);
    float x = at_x(L, s, 1), y = at_y(L, s, 2), r = coord(L, 3);
    double a = luaL_checknumber(L, 4), b = luaL_checknumber(L, 5);
    luaL_argcheck(L, isfinite(a) && isfinite(b), 4, "finite angles");
    raster_arc(RAS(L, s), x, y, r, a, b, rgb565(color_at(L, 6)), lua_isnoneornil(L, 7) ? 4 : coord(L, 7));
    return 0;
}

static int l_gfx_line(lua_State *L)
{
    badge_script_t *s = painter(L);
    raster_line(RAS(L, s), at_x(L, s, 1), at_y(L, s, 2), at_x(L, s, 3), at_y(L, s, 4), rgb565(color_at(L, 5)),
              lua_isnoneornil(L, 6) ? 2 : coord(L, 6));
    return 0;
}

/* gfx.poly(points, color [, n]): points {x1, y1, x2, y2, ...} from the canvas's corner; n: they are
   polygons of n points each, filled as one shape. */
static int l_gfx_poly(lua_State *L)
{
    badge_script_t *s = painter(L);
    float *xy = poly_scratch(L, s);
    luaL_checktype(L, 1, LUA_TTABLE);
    uint16_t color = rgb565(color_at(L, 2));
    lua_Integer len = luaL_len(L, 1);
    if (len % 2 || len < 6 || len > 2 * POLY_MAX) luaL_argerror(L, 1, "points: 3 to 1024 x, y pairs");
    int m = (int)(len / 2);
    lua_Integer n = luaL_optinteger(L, 3, m);
    if (n < 3 || m % n) luaL_argerror(L, 3, "n: points a polygon, at least 3, dividing the points");
    for (int i = 0; i < (int)len; i++) {
        lua_geti(L, 1, i + 1);
        int ok;
        lua_Number v = lua_tonumberx(L, -1, &ok);
        lua_pop(L, 1);
        if (!ok || !isfinite(v)) luaL_argerror(L, 1, "points: numbers");
        v = v > 1e6 ? 1e6 : v < -1e6 ? -1e6 : v;           /* (fractions kept: they are the smooth edge) */
        xy[i] = (float)v + (float)(i % 2 ? s->oy : s->ox);
    }
    raster_poly(RAS(L, s), xy, m, (int)n, color);
    return 0;
}

static int l_gfx_rect(lua_State *L)
{
    badge_script_t *s = painter(L);
    raster_rect(RAS(L, s), at_x(L, s, 1), at_y(L, s, 2), coord(L, 3), coord(L, 4), rgb565(color_at(L, 5)),
              lua_isnoneornil(L, 6) ? 0 : coord(L, 6));
    return 0;
}

static int l_gfx_clear(lua_State *L)
{
    badge_script_t *s = painter(L);
    fill(L, s, rgb565(lua_isnoneornil(L, 1) ? 0 : color_at(L, 1)));
    return 0;
}

static const char PIXELS_HELP[] = "w * h pixels, 2 bytes each (RGB565, little endian)";

static int l_gfx_pixels(lua_State *L)
{
    badge_script_t *s = painter(L);
    lua_Integer x = at_x(L, s, 1), y = at_y(L, s, 2), w = coord(L, 3), h = coord(L, 4);
    size_t n;
    const uint8_t *p = (const uint8_t *)luaL_checklstring(L, 5, &n);
    luaL_argcheck(L, w > 0 && h > 0 && w <= FB && h <= FB && n == (size_t)(w * h * 2), 5, PIXELS_HELP);
    draw_pixels(L, s, x, y, w, h, p);
    return 0;
}

/* Byte indices into a palette of 1 to 256 RGB565 colours; NULL when they are right, else what is wrong. */
static const char *indexed_wrong(lua_State *L, lua_Integer w, lua_Integer h, const uint8_t *p, size_t n, size_t pn)
{
    if (!(w > 0 && h > 0 && w <= FB && h <= FB && n == (size_t)(w * h))) return "w * h byte indices";
    if (!(pn >= 2 && pn <= 512 && !(pn & 1))) return "1 to 256 RGB565 palette entries";
    graphics_work(L, (unsigned)n);
    for (size_t i = 0; i < n; i++)
        if (p[i] >= pn / 2) return "an index outside the palette";
    return NULL;
}

static int l_gfx_indexed(lua_State *L)
{
    badge_script_t *s = painter(L);
    lua_Integer x = at_x(L, s, 1), y = at_y(L, s, 2), w = coord(L, 3), h = coord(L, 4);
    size_t n, pn;
    const uint8_t *p = (const uint8_t *)luaL_checklstring(L, 5, &n);
    const uint8_t *palette = (const uint8_t *)luaL_checklstring(L, 6, &pn);
    const char *wrong = indexed_wrong(L, w, h, p, n, pn);
    if (wrong) return luaL_argerror(L, 5, wrong);
    draw_indexed(L, s, x, y, w, h, p, palette, lua_toboolean(L, 7));
    return 0;
}

static const char *const ALIGN[] = {"left", "center", "right", NULL};
static lua_Integer aligned(lua_Integer x, int w, int align) { return align == 1 ? x - w / 2 : align == 2 ? x - w : x; }

/* gfx.text(x, y, text, color [, size [, align]]) -> width */
static int l_gfx_text(lua_State *L)
{
    badge_script_t *s = painter(L);
    lua_Integer x = at_x(L, s, 1), y = at_y(L, s, 2);
    const char *t = luaL_checkstring(L, 3);
    uint32_t rgb = color_at(L, 4);
    int size = text_size(lua_isnoneornil(L, 5) ? 16 : (lua_Number)coord(L, 5));
    int align = luaL_checkoption(L, 6, "left", ALIGN);
    char buf[256];
    int w = measure(s, t, size, buf);
    draw_text(L, s, aligned(x, w, align), y, buf, w, rgb, size);
    lua_pushinteger(L, w);
    return 1;
}

/* gfx.measure(text [, size]) -> width, drawable (the font has every letter) */
static int l_gfx_measure(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *t = luaL_checkstring(L, 1);
    int size = text_size(lua_isnoneornil(L, 2) ? 16 : (lua_Number)coord(L, 2));
    char buf[256];
    lua_pushinteger(L, measure(s, t, size, buf));
    lua_pushboolean(L, !s->h.has || s->h.has(t, size, s->h.user));
    return 2;
}

/* gfx.decode64(text) -> bytes: base64 (a picture's pixels in an answer) */
static int l_gfx_decode64(lua_State *L)
{
    size_t n;
    const char *t = luaL_checklstring(L, 1, &n);
    luaL_Buffer b;
    luaL_buffinitsize(L, &b, n / 4 * 3 + 3);
    unsigned acc = 0;
    int bits = 0;
    for (size_t i = 0; i < n; i++) {
        char c = t[i];
        int v = c >= 'A' && c <= 'Z' ? c - 'A' : c >= 'a' && c <= 'z' ? c - 'a' + 26 :
                c >= '0' && c <= '9' ? c - '0' + 52 : c == '+' ? 62 : c == '/' ? 63 : -1;
        if (c == '=') break;
        if (v < 0) {
            if (c == '\n' || c == '\r' || c == ' ') continue;
            return luaL_argerror(L, 1, "base64");
        }
        acc = acc << 6 | (unsigned)v, bits += 6;
        if (bits >= 8) bits -= 8, luaL_addchar(&b, (char)(acc >> bits & 0xff));
    }
    luaL_pushresult(&b);
    return 1;
}

/* ---- gfx.scene */
/* A scene node, read from its table: what it draws and where (canvas coordinates). */
enum { N_RECT, N_CIRCLE, N_ARC, N_LINE, N_PATH, N_TEXT, N_PIXELS, N_INDEXED, N_CANVAS, N_IMAGE, N_POLY, N_KINDS };
static const char *const KIND[] = {"rect", "circle", "arc", "line", "path", "text", "pixels", "indexed", "canvas", "image",
                                   "poly", NULL};
static const char KINDS_HELP[] = "rect, circle, arc, line, path, text, pixels, indexed, canvas, image or poly";

typedef struct {
    int kind;
    float x, y, w, h, r, width;
    double a, b;
    uint16_t color;
    uint32_t rgb;
    bool filled;
    int size, tw;
    const uint8_t *data, *palette;
    const char *key;            /* an image's: the host's picture */
    uint32_t rev;               /* and its revision (0: none yet) */
    char text[256];
} node_t;

static lua_Number field(lua_State *L, int t, int i, int node, const char *kind, const char *name, bool optional, lua_Number dflt)
{
    int type = lua_geti(L, t, i);
    lua_Number v = dflt;
    if (type == LUA_TNUMBER) v = lua_tonumber(L, -1);
    else if (!(optional && type == LUA_TNIL)) luaL_error(L, "scene node %d (%s): %s is a number", node, kind, name);
    lua_pop(L, 1);
    if (!isfinite(v)) luaL_error(L, "scene node %d (%s): %s is a finite number", node, kind, name);
    return clamp_coord(v);
}

static uint32_t field_color(lua_State *L, int t, int i, int node, const char *kind)
{
    int type = lua_geti(L, t, i);
    uint32_t rgb = 0xffffff;
    if (type == LUA_TNUMBER && lua_isinteger(L, -1)) rgb = (uint32_t)lua_tointeger(L, -1) & 0xffffff;
    else if (type != LUA_TSTRING || !parse_color(lua_tostring(L, -1), &rgb))
        luaL_error(L, "scene node %d (%s): field %d is %s", node, kind, i, COLOR_HELP);
    lua_pop(L, 1);
    return rgb;
}

/* The string at t[i] (it stays alive in the table), its length in n. */
static const char *field_str(lua_State *L, int t, int i, size_t *n, int node, const char *kind, const char *name)
{
    if (lua_geti(L, t, i) != LUA_TSTRING && !lua_isnumber(L, -1))
        luaL_error(L, "scene node %d (%s): %s is a string", node, kind, name);
    const char *p = lua_tolstring(L, -1, n);
    lua_pop(L, 1);
    return p;
}

/* Read node `node` (the table at t) into n, and its box (canvas coordinates, x1/y1 exclusive). */
static void read_node(lua_State *L, badge_script_t *s, int t, int node, node_t *n, float box[4])
{
    luaL_checkstack(L, 4, NULL);
    n->rgb = 0;
    if (lua_geti(L, t, 1) != LUA_TSTRING) luaL_error(L, "scene node %d: start it with its kind: %s", node, KINDS_HELP);
    const char *k = lua_tostring(L, -1);
    n->kind = -1;
    for (int i = 0; KIND[i]; i++) if (!strcmp(k, KIND[i])) n->kind = i;
    lua_pop(L, 1);
    if (n->kind < 0) luaL_error(L, "scene node %d: kind is %s", node, KINDS_HELP);
    const char *kind = KIND[n->kind];
#define NUM(i, name) field(L, t, i, node, kind, name, false, 0)
#define OPT(i, name, d) field(L, t, i, node, kind, name, true, d)
    switch (n->kind) {
    case N_RECT:
        n->x = NUM(2, "x"), n->y = NUM(3, "y"), n->w = NUM(4, "w"), n->h = NUM(5, "h");
        n->rgb = field_color(L, t, 6, node, kind), n->r = OPT(7, "radius", 0);
        box[0] = n->x, box[1] = n->y, box[2] = n->x + n->w, box[3] = n->y + n->h;
        break;
    case N_CIRCLE: case N_ARC: {
        n->x = NUM(2, "x"), n->y = NUM(3, "y"), n->r = NUM(4, "r");
        int c = 5;
        if (n->kind == N_ARC) {
            lua_geti(L, t, 5), lua_geti(L, t, 6);
            if (!lua_isnumber(L, -2) || !lua_isnumber(L, -1)) luaL_error(L, "scene node %d (arc): from and to are degrees", node);
            n->a = lua_tonumber(L, -2), n->b = lua_tonumber(L, -1);
            lua_pop(L, 2);
            if (!isfinite(n->a) || !isfinite(n->b)) luaL_error(L, "scene node %d (arc): finite degrees", node);
            c = 7;
        }
        n->rgb = field_color(L, t, c, node, kind);
        if (n->kind == N_CIRCLE) {
            lua_geti(L, t, 6);
            n->filled = lua_toboolean(L, -1);
            lua_pop(L, 1);
            n->width = OPT(7, "width", 2);
        } else n->width = OPT(8, "width", 4);
        if (n->kind == N_ARC) raster_arc_box(n->x, n->y, n->r, n->a, n->b, n->width, box);
        else box[0] = n->x - n->r - 1, box[1] = n->y - n->r - 1, box[2] = n->x + n->r + 2, box[3] = n->y + n->r + 2;
        break;
    }
    case N_LINE:
        n->x = NUM(2, "x1"), n->y = NUM(3, "y1"), n->w = NUM(4, "x2"), n->h = NUM(5, "y2");
        n->rgb = field_color(L, t, 6, node, kind), n->width = OPT(7, "width", 2);
        box[0] = fminf(n->x, n->w) - n->width / 2 - 1, box[1] = fminf(n->y, n->h) - n->width / 2 - 1;
        box[2] = fmaxf(n->x, n->w) + n->width / 2 + 2, box[3] = fmaxf(n->y, n->h) + n->width / 2 + 2;
        break;
    case N_PATH: {
        if (lua_geti(L, t, 2) != LUA_TTABLE) luaL_error(L, "scene node %d (path): points is a list {x1, y1, x2, y2, ...}", node);
        lua_Integer m = luaL_len(L, -1);
        if (m < 4 || m % 2) luaL_error(L, "scene node %d (path): points is a list of 2 or more x, y pairs", node);
        lua_pop(L, 1);
        n->rgb = field_color(L, t, 3, node, kind), n->width = OPT(4, "width", 2);
        box[0] = box[1] = INFINITY, box[2] = box[3] = -INFINITY;
        lua_geti(L, t, 2);
        for (lua_Integer i = 1; i <= m; i++) {
            float v = (float)field(L, lua_gettop(L), (int)i, node, kind, "every point", false, 0);
            int axis = (int)((i + 1) % 2);
            box[axis] = fminf(box[axis], v), box[axis + 2] = fmaxf(box[axis + 2], v);
        }
        lua_pop(L, 1);
        float pad = n->width / 2 + 2;
        box[0] -= pad, box[1] -= pad, box[2] += pad, box[3] += pad;
        break;
    }
    case N_POLY: {
        if (lua_geti(L, t, 2) != LUA_TTABLE) luaL_error(L, "scene node %d (poly): points is a list {x1, y1, x2, y2, ...}", node);
        lua_Integer m = luaL_len(L, -1);
        if (m < 6 || m % 2 || m > 2 * POLY_MAX) luaL_error(L, "scene node %d (poly): points is 3 to %d x, y pairs", node, POLY_MAX);
        lua_pop(L, 1);
        n->rgb = field_color(L, t, 3, node, kind);
        n->size = (int)OPT(4, "n", (lua_Number)(m / 2));
        if (n->size < 3 || (m / 2) % n->size) luaL_error(L, "scene node %d (poly): n is at least 3 and divides the points", node);
        box[0] = box[1] = INFINITY, box[2] = box[3] = -INFINITY;
        lua_geti(L, t, 2);
        for (lua_Integer i = 1; i <= m; i++) {
            float v = (float)field(L, lua_gettop(L), (int)i, node, kind, "every point", false, 0);
            int axis = (int)((i + 1) % 2);
            box[axis] = fminf(box[axis], v), box[axis + 2] = fmaxf(box[axis + 2], v);
        }
        lua_pop(L, 1);
        box[0] -= 1, box[1] -= 1, box[2] += 2, box[3] += 2;
        break;
    }
    case N_TEXT: {
        n->x = NUM(2, "x"), n->y = NUM(3, "y");
        size_t len;
        const char *text = field_str(L, t, 4, &len, node, kind, "text");
        n->rgb = field_color(L, t, 5, node, kind);
        n->size = text_size(OPT(6, "size", 16));
        int align = 0;
        if (lua_geti(L, t, 7) == LUA_TSTRING) {
            const char *a = lua_tostring(L, -1);
            align = !strcmp(a, "center") ? 1 : !strcmp(a, "right") ? 2 : !strcmp(a, "left") ? 0 : -1;
        } else if (!lua_isnil(L, -1)) align = -1;
        lua_pop(L, 1);
        if (align < 0) luaL_error(L, "scene node %d (text): align is left, center or right", node);
        n->tw = measure(s, text, n->size, n->text);
        n->x = (float)aligned((lua_Integer)n->x, n->tw, align);
        box[0] = n->x - text_over(n->size), box[1] = n->y;
        box[2] = n->x + n->tw + text_over(n->size), box[3] = n->y + text_tall(n->size);
        break;
    }
    case N_PIXELS: case N_INDEXED: {
        n->x = NUM(2, "x"), n->y = NUM(3, "y"), n->w = NUM(4, "w"), n->h = NUM(5, "h");
        size_t len, plen = 0;
        n->data = (const uint8_t *)field_str(L, t, 6, &len, node, kind, "data");
        const char *wrong;
        if (n->kind == N_PIXELS) {
            wrong = n->w > 0 && n->h > 0 && n->w <= FB && n->h <= FB && len == (size_t)(n->w * n->h * 2) ? NULL : PIXELS_HELP;
        } else {
            n->palette = (const uint8_t *)field_str(L, t, 7, &plen, node, kind, "palette");
            lua_geti(L, t, 8);
            n->filled = lua_toboolean(L, -1);
            lua_pop(L, 1);
            wrong = indexed_wrong(L, (lua_Integer)n->w, (lua_Integer)n->h, n->data, len, plen);
        }
        if (wrong) luaL_error(L, "scene node %d (%s): %s", node, kind, wrong);
        box[0] = n->x, box[1] = n->y, box[2] = n->x + n->w, box[3] = n->y + n->h;
        break;
    }
    case N_CANVAS:
        n->x = NUM(2, "x"), n->y = NUM(3, "y"), n->w = NUM(4, "w"), n->h = NUM(5, "h");
        if (lua_geti(L, t, 6) != LUA_TFUNCTION) luaL_error(L, "scene node %d (canvas): draw is a function", node);
        lua_pop(L, 1);
        box[0] = n->x, box[1] = n->y, box[2] = n->x + n->w, box[3] = n->y + n->h;
        break;
    case N_IMAGE: {
        n->x = NUM(2, "x"), n->y = NUM(3, "y"), n->w = NUM(4, "w"), n->h = NUM(5, "h");
        size_t len;
        n->key = field_str(L, t, 6, &len, node, kind, "key");
        n->r = OPT(7, "radius", 0);                   /* (the host shows the picture with these round corners) */
        n->rev = s->h.image ? s->h.image(n->key, NULL, NULL, 0, 0, (int)n->w, (int)n->h, (int)n->r, s->h.user) : 0;
        box[0] = n->x, box[1] = n->y, box[2] = n->x + n->w, box[3] = n->y + n->h;
        break;
    }
    }
#undef NUM
#undef OPT
    n->color = rgb565(n->rgb);
}

/* Draw node n (its table at t) inside the clip. */
static void draw_node(lua_State *L, badge_script_t *s, int t, const node_t *n)
{
    switch (n->kind) {
    case N_RECT: raster_rect(RAS(L, s), n->x, n->y, n->w, n->h, n->color, n->r); break;
    case N_CIRCLE: raster_circle(RAS(L, s), n->x, n->y, n->r, n->filled ? n->r + 1 : n->width, n->color); break;
    case N_ARC: raster_arc(RAS(L, s), n->x, n->y, n->r, n->a, n->b, n->color, n->width); break;
    case N_LINE: raster_line(RAS(L, s), n->x, n->y, n->w, n->h, n->color, n->width); break;
    case N_PATH: {
        lua_geti(L, t, 2);
        lua_Integer m = luaL_len(L, -1);
        float px = 0, py = 0;
        for (lua_Integer i = 1; i + 1 <= m; i += 2) {
            lua_geti(L, -1, i), lua_geti(L, -2, i + 1);
            float x = (float)clamp_coord(lua_tonumber(L, -2)), y = (float)clamp_coord(lua_tonumber(L, -1));
            lua_pop(L, 2);
            if (i > 1) raster_line(RAS(L, s), px, py, x, y, n->color, n->width);
            px = x, py = y;
        }
        lua_pop(L, 1);
        break;
    }
    case N_POLY: {
        float *xy = poly_scratch(L, s);
        lua_geti(L, t, 2);
        int m = (int)luaL_len(L, -1);
        for (int i = 0; i < m; i++) {                   /* (fractions kept: they are the smooth edge) */
            lua_geti(L, -1, i + 1);
            lua_Number v = lua_tonumber(L, -1);
            lua_pop(L, 1);
            xy[i] = (float)(v > 1e6 ? 1e6 : v < -1e6 ? -1e6 : v);
        }
        lua_pop(L, 1);
        raster_poly(RAS(L, s), xy, m / 2, n->size, n->color);
        break;
    }
    case N_TEXT: draw_text(L, s, (lua_Integer)n->x, (lua_Integer)n->y, n->text, n->tw, n->rgb, n->size); break;
    case N_PIXELS: draw_pixels(L, s, (lua_Integer)n->x, (lua_Integer)n->y, (lua_Integer)n->w, (lua_Integer)n->h, n->data); break;
    case N_INDEXED:
        draw_indexed(L, s, (lua_Integer)n->x, (lua_Integer)n->y, (lua_Integer)n->w, (lua_Integer)n->h, n->data, n->palette, n->filled);
        break;
    case N_IMAGE: {
        int x0, y0, x1, y1;
        if (!n->rev || !clip_on(s, (lua_Integer)n->x, (lua_Integer)n->y, (lua_Integer)n->w, (lua_Integer)n->h, &x0, &y0, &x1, &y1)) break;
        graphics_work(L, (unsigned)((x1 - x0) * (y1 - y0)));
        const int clip[4] = {x0, y0, x1, y1};
        s->h.image(n->key, s->fb, clip, (int)n->x + s->co, (int)n->y + s->co, (int)n->w, (int)n->h, (int)n->r, s->h.user);
        break;
    }
    case N_CANVAS: {
        /* The app's own drawing, clipped to its box: drawing calls work while it runs. */
        const int clip[4] = {s->clip[0], s->clip[1], s->clip[2], s->clip[3]};
        if (n->x > s->clip[0]) s->clip[0] = (int)n->x;
        if (n->y > s->clip[1]) s->clip[1] = (int)n->y;
        if (n->x + n->w < s->clip[2]) s->clip[2] = (int)(n->x + n->w);
        if (n->y + n->h < s->clip[3]) s->clip[3] = (int)(n->y + n->h);
        lua_geti(L, t, 6);
        lua_pushnumber(L, n->w), lua_pushnumber(L, n->h);
        s->painting = true;
        s->ox = (int)n->x, s->oy = (int)n->y;
        int r = lua_pcall(L, 2, 0, 0);
        s->painting = false;
        s->ox = s->oy = 0;
        memcpy(s->clip, clip, sizeof clip);
        if (r != LUA_OK) lua_error(L);
        break;
    }
    }
}

/* FNV-1a over everything the node's table holds: a node that hashes the same draws the same.
   Functions (a canvas's draw) count by kind only; its rev says when it draws something else. */
static uint64_t mix(uint64_t h, const void *p, size_t n)
{
    const uint8_t *b = p;
    while (n--) h = (h ^ *b++) * 0x100000001b3ULL;
    return h;
}

static uint64_t hash_value(lua_State *L, int idx, uint64_t h, int depth)
{
    int type = lua_type(L, idx);
    h = mix(h, &type, sizeof type);
    switch (type) {
    case LUA_TNUMBER: {
        lua_Number v = lua_tonumber(L, idx);
        if (v == floor(v) && fabs(v) < 9e15) { int64_t i = (int64_t)v; h = mix(h, &i, sizeof i); }
        else h = mix(h, &v, sizeof v);
        break;
    }
    case LUA_TSTRING: {
        size_t n;
        const char *p = lua_tolstring(L, idx, &n);
        h = mix(mix(h, &n, sizeof n), p, n);
        break;
    }
    case LUA_TBOOLEAN: { int b = lua_toboolean(L, idx); h = mix(h, &b, sizeof b); break; }
    case LUA_TTABLE:
        if (depth < 2) {
            idx = lua_absindex(L, idx);
            lua_Integer n = luaL_len(L, idx);
            h = mix(h, &n, sizeof n);
            for (lua_Integer i = 1; i <= n; i++) {
                lua_geti(L, idx, i);
                h = hash_value(L, -1, h, depth + 1);
                lua_pop(L, 1);
            }
        }
        break;
    }
    return h;
}

static void box_add(int (*boxes)[4], int *n, const int b[4])
{
    if (b[0] >= b[2] || b[1] >= b[3]) return;
    memcpy(boxes[(*n)++], b, sizeof(int[4]));
}

static long area(const int b[4]) { return (long)(b[2] - b[0]) * (b[3] - b[1]); }

static void unite(int a[4], const int b[4])
{
    if (b[0] < a[0]) a[0] = b[0];
    if (b[1] < a[1]) a[1] = b[1];
    if (b[2] > a[2]) a[2] = b[2];
    if (b[3] > a[3]) a[3] = b[3];
}

/* Merge boxes into at most SCENE_RECTS rectangles: boxes that overlap or nearly touch join, then
   the pair whose union adds least, until few enough. Returns how many. */
static int merge(int (*b)[4], int n)
{
    for (bool joined = true; joined;) {
        joined = false;
        for (int i = 0; i < n; i++)
            for (int j = i + 1; j < n; j++) {
                int u[4] = {b[i][0], b[i][1], b[i][2], b[i][3]};
                unite(u, b[j]);
                if (area(u) <= area(b[i]) + area(b[j]) + 256) {
                    memcpy(b[i], u, sizeof u);
                    memcpy(b[j], b[--n], sizeof u);
                    joined = true, j = i;
                }
            }
    }
    while (n > SCENE_RECTS) {
        int bi = 0, bj = 1;
        long best = -1;
        for (int i = 0; i < n; i++)
            for (int j = i + 1; j < n; j++) {
                int u[4] = {b[i][0], b[i][1], b[i][2], b[i][3]};
                unite(u, b[j]);
                long grow = area(u) - area(b[i]) - area(b[j]);
                if (best < 0 || grow < best) best = grow, bi = i, bj = j;
            }
        unite(b[bi], b[bj]);
        memcpy(b[bj], b[--n], sizeof(int[4]));
    }
    return n;
}

static bool grow_scene(badge_script_t *s, int need)
{
    if (need <= s->scene.cap) return true;
    int cap = need < 64 ? 64 : need;
    size_t node = sizeof(scene_node_t), box = sizeof(int[4]);
    void *(*re)(void *, size_t) = s->h.realloc ? s->h.realloc : realloc;
    scene_node_t *a = re(s->scene.last, cap * node), *b;
    if (!a) return false;
    s->scene.last = a;
    if (!(b = re(s->scene.next, cap * node))) return false;
    s->scene.next = b;
    int (*boxes)[4] = re(s->scene.boxes, 3 * cap * box);     /* old + 2 x new, at worst */
    if (!boxes) return false;
    s->scene.boxes = boxes;
    s->scene.cap = cap;
    return true;
}

static int by_hash(const void *a, const void *b)
{
    uint64_t x = ((const scene_node_t *)a)->hash, y = ((const scene_node_t *)b)->hash;
    return x < y ? -1 : x > y;
}

static void present(badge_script_t *s, int (*rects)[4], int n)
{
    if (!n) return;
    s->presented = true;
    for (int i = 0; i < n; i++)
        for (int k = 0; k < 4; k++) rects[i][k] += s->co;
    if (s->h.present) s->h.present(s->fb, (const int (*)[4])rects, n, s->h.user);
    if (s->touch.at != s->touch.seen) {             /* a touch shown: how long it took to here */
        s->perf.touch_ms = now_ms(s) - s->touch.at;
        s->touch.seen = s->touch.at;
    }
}

/* gfx.scene(nodes [, bg]) -> rects, pixels: draw this scene, repainting only what differs from the
   last one. gfx.scene(nil): forget the last one (the next repaints everything). */
static int l_gfx_scene(lua_State *L)
{
    badge_script_t *s = fb_of(L);
    if (s->painting) return luaL_error(L, "gfx.scene: not inside a canvas node");
    if (lua_isnoneornil(L, 1)) {
        s->scene.known = false;
        return 0;
    }
    luaL_checktype(L, 1, LUA_TTABLE);
    uint16_t bg = rgb565(lua_isnoneornil(L, 2) ? 0 : color_at(L, 2));
    lua_Integer count = luaL_len(L, 1);
    if (count > BADGE_SCRIPT_SCENE_NODES)
        return luaL_error(L, "gfx.scene: %d nodes at most (this one has %d)", BADGE_SCRIPT_SCENE_NODES, (int)count);
    const int n = (int)count, old = s->scene.known ? s->scene.n : 0;
    if (!grow_scene(s, n > old ? n : old > 0 ? old : 1)) return luaL_error(L, "gfx.scene: no memory");
    const uint32_t t0 = now_us(s);
    node_t node;
    float box[4];
    for (int i = 0; i < n; i++) {
        if (lua_geti(L, 1, i + 1) != LUA_TTABLE) return luaL_error(L, "scene node %d is a table", i + 1);
        read_node(L, s, lua_gettop(L), i + 1, &node, box);
        scene_node_t *e = &s->scene.next[i];
        e->hash = hash_value(L, -1, 0xcbf29ce484222325ULL, 0);
        if (node.kind == N_IMAGE) e->hash = mix(e->hash, &node.rev, sizeof node.rev);
        e->box[0] = (int16_t)fmaxf(0, fminf(s->cs, floorf(box[0]))), e->box[1] = (int16_t)fmaxf(0, fminf(s->cs, floorf(box[1])));
        e->box[2] = (int16_t)fmaxf(0, fminf(s->cs, ceilf(box[2]))), e->box[3] = (int16_t)fmaxf(0, fminf(s->cs, ceilf(box[3])));
        e->pos = i;
        lua_pop(L, 1);
    }
    /* What differs: old nodes no longer there, new ones, and ones that moved in the drawing order. */
    int (*boxes)[4] = s->scene.boxes, nb = 0;
    bool whole = !s->scene.known || bg != s->scene.bg;
    if (!whole) {
        scene_node_t *last = s->scene.last;
        qsort(last, old, sizeof *last, by_hash);             /* pos keeps each one's place */
        int ordered = -1;
        for (int i = 0; i < n; i++) {
            scene_node_t *e = &s->scene.next[i];
            int lo = 0, hi = old;
            while (lo < hi) { int mid = (lo + hi) / 2; if (last[mid].hash < e->hash) lo = mid + 1; else hi = mid; }
            int match = -1;
            for (int j = lo; j < old && last[j].hash == e->hash; j++)
                if (last[j].pos >= 0) { match = j; if (last[j].pos > ordered) break; }
            if (match >= 0 && last[match].pos > ordered) {
                ordered = last[match].pos;
                last[match].pos = -1;                         /* matched: unchanged */
                continue;
            }
            if (match >= 0) {                                 /* there, but now over something else */
                int b[4] = {last[match].box[0], last[match].box[1], last[match].box[2], last[match].box[3]};
                box_add(boxes, &nb, b);
                last[match].pos = -1;
            }
            int b[4] = {e->box[0], e->box[1], e->box[2], e->box[3]};
            box_add(boxes, &nb, b);
        }
        for (int j = 0; j < old; j++)
            if (last[j].pos >= 0) {
                int b[4] = {last[j].box[0], last[j].box[1], last[j].box[2], last[j].box[3]};
                box_add(boxes, &nb, b);
            }
        if (nb > 64) {                                        /* many: their bounding box */
            for (int i = 1; i < nb; i++) unite(boxes[0], boxes[i]);
            nb = 1;
        } else nb = merge(boxes, nb);
        long total = 0;
        for (int i = 0; i < nb; i++) total += area(boxes[i]);
        if (total > (long)s->cs * s->cs * 3 / 5) whole = true;
    }
    long pixels = 0;
    if (whole) {
        for (int i = 0; i < FB * FB; i++) s->fb[i] = bg;       /* (the ring around a square canvas too) */
        nb = 1;
        boxes[0][0] = boxes[0][1] = -s->co, boxes[0][2] = boxes[0][3] = FB - s->co;
        pixels = FB * FB;
    }
    /* Repaint each rectangle: the background, then every node over it, in order. */
    for (int r = 0; r < nb; r++) {
        for (int k = 0; k < 4; k++) s->clip[k] = boxes[r][k] < 0 ? 0 : boxes[r][k] > s->cs ? s->cs : boxes[r][k];
        if (!whole) {
            fill(L, s, bg);
            pixels += area(s->clip);
        }
        for (int i = 0; i < n; i++) {
            const int16_t *b = s->scene.next[i].box;
            if (b[0] >= s->clip[2] || b[2] <= s->clip[0] || b[1] >= s->clip[3] || b[3] <= s->clip[1]) continue;
            lua_geti(L, 1, i + 1);
            read_node(L, s, lua_gettop(L), i + 1, &node, box);
            draw_node(L, s, lua_gettop(L), &node);
            lua_pop(L, 1);
        }
    }
    clip_all(s);
    if (whole) s->scene.rim = bg;
    if (s->cs == SQ) {
        /* A square that paints its own background (a face's black, a game's sky) continues to the screen's
           edge: the ring takes the colour its four corners agree on (else the scene's), so the round screen
           shows no hard-cornered square of it. Only a change repaints the ring. */
        const uint16_t *q = s->fb + s->co * FB + s->co;
        uint16_t c = q[0];
        if (q[SQ - 1] != c || q[(SQ - 1) * FB] != c || q[(SQ - 1) * FB + SQ - 1] != c) c = bg;
        if (c != s->scene.rim) {
            for (int y = 0; y < FB; y++)
                for (int x = 0; x < FB; x++)
                    if (y < s->co || y >= s->co + SQ || x < s->co || x >= s->co + SQ) s->fb[y * FB + x] = c;
            s->scene.rim = c;
            nb = 1;
            boxes[0][0] = boxes[0][1] = -s->co, boxes[0][2] = boxes[0][3] = FB - s->co;
            if (!whole) pixels += FB * FB - SQ * SQ;
        }
    }
    scene_node_t *t = s->scene.last;
    s->scene.last = s->scene.next, s->scene.next = t;
    s->scene.n = n, s->scene.known = true, s->scene.bg = bg;
    present(s, boxes, nb);
    s->perf.time.call_present_us += now_us(s) - t0;
    lua_pushinteger(L, nb);
    lua_pushinteger(L, pixels);
    return 2;
}

/* gfx.canvas([size]) -> size: 360 = the whole round screen (centre 180, 180; the corners are off it),
   240 = the square in the middle (the default). A new size repaints everything at the next scene. */
static int l_gfx_canvas(lua_State *L)
{
    badge_script_t *s = fb_of(L);
    if (!lua_isnoneornil(L, 1)) {
        lua_Integer n = luaL_checkinteger(L, 1);
        luaL_argcheck(L, n == FB || n == SQ, 1, "360 (the whole screen) or 240 (the square in the middle)");
        if (s->painting) return luaL_error(L, "gfx.canvas: not inside a canvas node");
        if (n != s->cs) s->scene.known = false;
        s->cs = (int)n;
        s->co = n == FB ? 0 : SQ_AT;
        clip_all(s);
    }
    lua_pushinteger(L, s->cs);
    return 1;
}

static int l_touch(lua_State *L)
{
    badge_script_t *s = self(L);
    s->touch_read = true;
    lua_pushboolean(L, s->touch.down);
    lua_pushinteger(L, s->touch.x + SQ_AT - s->co);     /* (given on the square: in the canvas's) */
    lua_pushinteger(L, s->touch.y + SQ_AT - s->co);
    return 3;
}

/* targets(list): the controls on screen, {x, y, w, h, id, pad} in canvas coordinates, for the USB and
   simulator hit map (badge_script_hit_map). The ui library keeps the list; the kernel keeps a reference
   and never calls into it. */
static const char targets_key = 0;
static int l_targets(lua_State *L)
{
    luaL_checktype(L, 1, LUA_TTABLE);
    lua_settop(L, 1);
    lua_rawsetp(L, LUA_REGISTRYINDEX, &targets_key);
    return 0;
}

char *badge_script_hit_map(badge_script_t *s, bool shell, int offset)
{
    enum { LIMIT = 96 };
    lua_State *L = s ? s->L : NULL;
    cJSON *root = cJSON_CreateObject();
    if (!root) return NULL;
    cJSON_AddStringToObject(root, "surface", shell ? "shell" : "app");
    cJSON *boxes = cJSON_AddArrayToObject(root, "boxes"), *padding = cJSON_AddArrayToObject(root, "padding");
    bool complete = boxes && padding, known = false;
    int base = L ? lua_gettop(L) : 0, ids = 0;
    if (L && lua_checkstack(L, LIMIT + 8)) {
        for (int i = 0; i < LIMIT; i++) lua_pushnil(L);
        lua_rawgetp(L, LUA_REGISTRYINDEX, &targets_key);
        if (lua_istable(L, -1)) {
            known = true;
            if (lua_rawlen(L, -1) > LIMIT) complete = false;
            for (size_t i = 1; i <= lua_rawlen(L, -1) && i <= LIMIT; i++) {
                lua_rawgeti(L, -1, (lua_Integer)i);
                double g[6] = {0};
                bool valid = lua_istable(L, -1);
                for (int j = 0; valid && j < 6; j++) {
                    if (j == 4) continue;
                    lua_rawgeti(L, -1, j + 1);
                    g[j] = lua_tonumber(L, -1);
                    valid = (lua_type(L, -1) == LUA_TNUMBER || (j == 5 && lua_isnil(L, -1))) && isfinite(g[j]) && fabs(g[j]) < 100000;
                    lua_pop(L, 1);
                }
                int id = 0;
                if (valid) {
                    lua_rawgeti(L, -1, 5);
                    if (lua_toboolean(L, -1)) {
                        id = 1;
                        while (id <= ids && !lua_rawequal(L, -1, base + id)) id++;
                        if (id > LIMIT) complete = false, id = 0;
                        else if (id > ids) lua_copy(L, -1, base + id), ids = id;
                    }
                    lua_pop(L, 1);
                    int at = s->co, a[5] = {(int)ceil(g[0]) + at, (int)ceil(g[1]) + at + offset,
                                            (int)ceil(g[0] + g[2]) + at, (int)ceil(g[1] + g[3]) + at + offset, id};
                    int pad = (int)g[5], p[5] = {a[0] - pad, a[1] - pad, a[2] + pad, a[3] + pad, id};
                    cJSON *row = cJSON_CreateIntArray(a, 5), *prow = cJSON_CreateIntArray(p, 5);
                    if (!row || !prow || !boxes || !padding) { cJSON_Delete(row); cJSON_Delete(prow); complete = false; }
                    else { cJSON_AddItemToArray(boxes, row); cJSON_AddItemToArray(padding, prow); }
                } else complete = false;
                lua_pop(L, 1);
            }
        }
        lua_settop(L, base);
    }
    cJSON_AddBoolToObject(root, "known", known);
    cJSON_AddBoolToObject(root, "complete", complete && known);
    char *json = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    return json;
}

static int l_imu(lua_State *L)
{
    badge_script_t *s = self(L);
    float v[10];
    if (!s->h.imu || !s->h.imu(v, s->h.user)) {
        lua_pushnil(L);
        return 1;
    }
    luaL_checkstack(L, 10, NULL);
    for (int i = 0; i < 9; i++) lua_pushnumber(L, v[i]);
    lua_pushboolean(L, v[9] != 0);
    return 10;
}

static int l_perf(lua_State *L)
{
    badge_script_t *s = self(L);
    lua_createtable(L, 0, 11);
    lua_pushinteger(L, s->steps); lua_setfield(L, -2, "instructions");
    lua_pushinteger(L, s->draw_pixels); lua_setfield(L, -2, "draw_pixels");
    lua_pushnumber(L, s->perf.fps);
    lua_setfield(L, -2, "fps");
    lua_pushnumber(L, s->perf.lua_ms);
    lua_setfield(L, -2, "lua_ms");
    lua_pushnumber(L, s->perf.max_lua_ms);
    lua_setfield(L, -2, "max_lua_ms");
    lua_pushinteger(L, s->perf.frames);
    lua_setfield(L, -2, "frames");
    lua_pushinteger(L, s->perf.over);
    lua_setfield(L, -2, "over");
    lua_pushinteger(L, s->perf.touch_ms);
    lua_setfield(L, -2, "touch_ms");
    lua_pushinteger(L, (lua_Integer)(s->heap.used / 1024));
    lua_setfield(L, -2, "memory_kb");
    return 1;
}

/* sys(op, ...) -> value: the system shell's calls into the kernel (only a runtime whose host has
   sys gets it): the arguments go as a JSON array, the answer comes back as a Lua value. */
static int l_sys(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *op = luaL_checkstring(L, 1);
    int n = lua_gettop(L);
    lua_createtable(L, n > 1 ? n - 1 : 0, 0);
    for (int i = 2; i <= n; i++) {
        lua_pushvalue(L, i);
        lua_rawseti(L, -2, i - 1);
    }
    long budget = MAX_JSON;
    cJSON *j = n > 1 ? to_json(L, lua_gettop(L), 0, &budget) : cJSON_CreateArray();
    if (j && !cJSON_IsArray(j)) {                   /* (to_json makes an object of a list with holes) */
        cJSON_Delete(j);
        j = cJSON_CreateArray();
    }
    char *args = budget >= 0 && j ? cJSON_PrintUnformatted(j) : NULL;
    cJSON_Delete(j);
    if (!args) return luaL_error(L, "sys %s: arguments too large", op);
    char *out = s->h.sys(op, args, s->h.user);
    free(args);
    cJSON *r = out ? cJSON_Parse(out) : NULL;
    free(out);
    if (!r) {
        lua_pushnil(L);
        return 1;
    }
    push_json(L, r, 0);
    cJSON_Delete(r);
    return 1;
}

static int l_hooks(lua_State *L)               /* the prelude hands over its internals, once */
{
    badge_script_t *s = self(L);
    luaL_checktype(L, 1, LUA_TTABLE);
    lua_pushvalue(L, 1);
    s->sys = luaL_ref(L, LUA_REGISTRYINDEX);
    return 0;
}

#define KABI_STR_(x) #x
#define KABI_STR(x) KABI_STR_(x)
/* The runtime's services, in Lua on its private table (the chunk's argument): requests to Jarvis
   and the commands Jarvis's language model may call. */
static const char PRELUDE[] =
    "local rt = ...\n"
    "local call, hooks = rt._call, rt._hooks\n"
    "rt._call, rt._hooks = nil, nil\n"
    "function rt.say(text) return call('say', {text = tostring(text)}) end\n"
    "function rt.ask(prompt, fn) return call('ask', {prompt = tostring(prompt)}, fn) end\n"
    "function rt.jarvis(tool, args, fn) return call('tool', {name = tostring(tool), args = args or {}}, fn) end\n"
    "function rt.clock(fn) return call('clock', {}, fn) end\n"
    "function rt.remember(key, value) return call('remember', {key = tostring(key), value = value}) end\n"
    "function rt.recall(key, fn) return call('recall', {key = tostring(key)}, fn) end\n"
    "function rt.fetch(url, fn) return call('fetch', {url = tostring(url)}, fn) end\n"
    "function rt.tell(text) return call('turn', {text = tostring(text)}) end\n"
    "function rt.status(text) return call('status', {text = text ~= nil and tostring(text) or nil}) end\n"
    "function rt.picture(source, fn) return call('picture', {source = tostring(source)}, fn) end\n"
    /* command(): a tool for Jarvis's language model, which calls fn(details) and gets its result */
    "local commands, dirty = {}, true\n"
    "local function sync()\n"
    "  if not dirty then return end\n"
    "  local list = {}\n"
    "  for name, c in pairs(commands) do list[#list + 1] = {name = name, description = c.d} end\n"
    "  if call('commands', {list = list}) then dirty = false end\n"
    "end\n"
    "function rt.command(name, description, fn)\n"
    "  if type(name) ~= 'string' or not name:match('^[a-z][a-z0-9_]*$') or #name > 24 then\n"
    "    error('command name: a-z, 0-9 and _, starting with a letter, 24 at most', 2) end\n"
    "  if description == nil and fn == nil then commands[name] = nil else\n"
    "    if type(description) ~= 'string' or type(fn) ~= 'function' then\n"
    "      error('command(name, description, fn)', 2) end\n"
    "    local n = 0 for _ in pairs(commands) do n = n + 1 end\n"
    "    if not commands[name] and n >= " KABI_STR(KABI_LIMIT_COMMANDS) " then error('" KABI_STR(KABI_LIMIT_COMMANDS) " commands at most', 2) end\n"
    "    commands[name] = {d = description:sub(1, 300), fn = fn} end\n"
    "  dirty = true sync()\n"
    "end\n"
    "local function invoke(id, name, args)\n"
    "  local c = commands[name]\n"
    "  if not c then call('result', {id = id, ok = false, error = 'no such command: ' .. tostring(name)}) return end\n"
    "  local ok, r = pcall(c.fn, args)\n"
    "  if ok then call('result', {id = id, ok = true, result = r})\n"
    "  else call('result', {id = id, ok = false, error = tostring(r)}) end\n"
    "end\n"
    "hooks({sync = function() dirty = true sync() end, invoke = invoke})\n";

/* pcall, xpcall and coroutine.resume catch errors, so a script could catch "ran too long" and
   carry on forever. These versions pass that one error on. */
static int rethrow_if_over(lua_State *L)
{
    if (self(L)->over_steps) return luaL_error(L, self(L)->over_draw ? "graphics work limit exceeded" : "script ran too long");
    return 0;
}

static int l_pcall(lua_State *L)
{
    luaL_checkany(L, 1);
    int n = lua_gettop(L);
    int r = lua_pcall(L, n - 1, LUA_MULTRET, 0);
    rethrow_if_over(L);
    lua_pushboolean(L, r == LUA_OK);
    lua_insert(L, 1);
    return lua_gettop(L);
}

static int l_xpcall(lua_State *L)
{
    int n = lua_gettop(L);
    luaL_checktype(L, 2, LUA_TFUNCTION);
    lua_pushvalue(L, 1);                     /* f, msgh, args..., f */
    lua_rotate(L, 3, 1);                     /* f, msgh, f, args... */
    int r = lua_pcall(L, n - 2, LUA_MULTRET, 2);
    rethrow_if_over(L);
    lua_pushboolean(L, r == LUA_OK);
    lua_replace(L, 1);                       /* status, msgh, results... */
    lua_remove(L, 2);
    return lua_gettop(L);
}

static int l_resume(lua_State *L)
{
    int n = lua_gettop(L);
    lua_pushvalue(L, lua_upvalueindex(1));   /* the real coroutine.resume */
    lua_insert(L, 1);
    lua_call(L, n, LUA_MULTRET);
    rethrow_if_over(L);
    return lua_gettop(L);
}

/* In a protected call: it allocates. */
static int open_sandbox(lua_State *L)
{
    badge_script_t *s = self(L);
    static const luaL_Reg libs[] = {
        {LUA_GNAME, luaopen_base},          {LUA_STRLIBNAME, luaopen_string}, {LUA_TABLIBNAME, luaopen_table},
        {LUA_MATHLIBNAME, luaopen_math},    {LUA_UTF8LIBNAME, luaopen_utf8},  {LUA_COLIBNAME, luaopen_coroutine},
        {NULL, NULL},
    };
    for (const luaL_Reg *l = libs; l->func; l++) {
        luaL_requiref(L, l->name, l->func, 1);
        lua_pop(L, 1);
    }
    static const char *const removed[] = {"dofile", "loadfile", "load", "collectgarbage", NULL};
    for (const char *const *r = removed; *r; r++) {
        lua_pushnil(L);
        lua_setglobal(L, *r);
    }
    lua_getglobal(L, "string");
    lua_pushnil(L);
    lua_setfield(L, -2, "dump");            /* bytecode out; and load is gone, so none comes in */
    lua_pop(L, 1);
    /* Everyone's: the device, the screen, the store. */
    static const luaL_Reg api[] = {
        {"print", l_print}, {"now", l_now}, {"use", l_use}, {"tone", l_tone}, {"melody", l_melody},
        {"battery", l_battery}, {"brightness", l_brightness}, {"mic_level", l_mic_level},
        {"voice_level", l_voice_level}, {"perf", l_perf}, {"imu", l_imu},
        {NULL, NULL},
    };
    lua_pushglobaltable(L);
    luaL_setfuncs(L, api, 0);
    static const luaL_Reg gfx[] = {
        {"scene", l_gfx_scene}, {"measure", l_gfx_measure}, {"canvas", l_gfx_canvas}, {"decode64", l_gfx_decode64},
        {"circle", l_gfx_circle}, {"line", l_gfx_line}, {"arc", l_gfx_arc}, {"rect", l_gfx_rect}, {"clear", l_gfx_clear},
        {"pixels", l_gfx_pixels}, {"indexed", l_gfx_indexed}, {"text", l_gfx_text}, {"poly", l_gfx_poly},
        {NULL, NULL},
    };
    luaL_newlib(L, gfx);
    lua_setfield(L, -2, "gfx");
    static const luaL_Reg store[] = {{"get", l_store_get}, {"set", l_store_set}, {NULL, NULL}};
    luaL_newlib(L, store);
    lua_setfield(L, -2, "store");
    lua_pushcfunction(L, l_pcall);
    lua_setfield(L, -2, "pcall");
    lua_pushcfunction(L, l_xpcall);
    lua_setfield(L, -2, "xpcall");
    lua_pop(L, 1);
    lua_getglobal(L, "coroutine");
    lua_getfield(L, -1, "resume");
    lua_pushcclosure(L, l_resume, 1);
    lua_setfield(L, -2, "resume");
    lua_pop(L, 1);
    lua_newtable(L);
    s->handlers = luaL_ref(L, LUA_REGISTRYINDEX);
    lua_newtable(L);
    lua_setfield(L, LUA_REGISTRYINDEX, LIBS);
    /* The runtime: events, timers and services. Never a global: the system UI's libraries get it
       from use(), the system shell as its chunk's argument; an app reaches it through them. */
    static const luaL_Reg runtime[] = {
        {"after", l_after}, {"every", l_every}, {"cancel", l_cancel}, {"on", l_on}, {"send", l_send},
        {"show", l_show}, {"touch", l_touch}, {"targets", l_targets}, {"_call", l_call}, {"_hooks", l_hooks},
        {NULL, NULL},
    };
    luaL_newlib(L, runtime);
    if (s->h.sys) {                                  /* the system shell's runtime only */
        lua_pushcfunction(L, l_sys);
        lua_setfield(L, -2, "sys");
    }
    lua_pushboolean(L, s->h.trial && s->h.trial(s->h.user));
    lua_setfield(L, -2, "trial");
    lua_pushvalue(L, -1);
    lua_setfield(L, LUA_REGISTRYINDEX, RUNTIME);
    if (luaL_loadbufferx(L, PRELUDE, sizeof PRELUDE - 1, "=prelude", "t") != LUA_OK) return lua_error(L);
    lua_insert(L, -2);
    lua_call(L, 1, 0);
    return 0;
}

/* ------------------------------------------------------------------ lifecycle */
badge_script_t *badge_script_new(const badge_script_host_t *host)
{
    /* The event queues and timer tables have the same lifetime and memory
       requirements as the Lua heap. Keep internal SRAM for DMA and task stacks. */
    badge_script_t *s = host->realloc ? host->realloc(NULL, sizeof *s) : malloc(sizeof *s);
    if (!s) return NULL;
    memset(s, 0, sizeof *s);
    s->h = *host;
    if (!s->h.mem_limit) s->h.mem_limit = 256 * 1024;
    if (!s->h.step_limit) s->h.step_limit = BADGE_SCRIPT_STEP_LIMIT;
    if (!s->h.frame_step_limit) s->h.frame_step_limit = BADGE_SCRIPT_FRAME_STEPS;
    s->limit = s->h.step_limit;
    s->co = SQ_AT, s->cs = SQ;
    clip_all(s);
    return s;
}

void badge_script_canvas(const badge_script_t *s, int *origin, int *size)
{
    *origin = s->co;
    *size = s->cs;
}

static void unload(badge_script_t *s)
{
    if (s->L) {
        lua_close(s->L);
        heap_release(&s->heap);
        s->L = NULL;
    }
    memset(s->timers, 0, sizeof s->timers);
    memset(s->calls, 0, sizeof s->calls);          /* their functions went with the state */
    memset(&s->perf, 0, sizeof s->perf);
    s->frame_failing = s->frames_paused = s->painting = false;
    s->co = SQ_AT, s->cs = SQ;
    clip_all(s);
    s->scene.known = false;                        /* a new script repaints its first scene whole */
    if (s->held_show && s->h.show) s->h.show(NULL, 0, 0, s->h.user);
    if (s->presented && s->h.release) s->h.release(s->h.user);
    if (s->held_brightness && s->h.brightness) s->h.brightness(-1, s->h.user);
    s->held_show = s->presented = s->held_brightness = false;
    s->name[0] = 0;
}

static event_t *queued(badge_script_t *s, int index)
{
    return &s->queue[(s->q_head + index) % QUEUE_SLOTS];
}

const char *badge_script_error(badge_script_t *s)
{
    return s->err[0] ? s->err : NULL;
}

void badge_script_check_syntax(const badge_script_t *s, const char *code, char *error, size_t error_size)
{
    lua_heap_t heap = {.cap=s->h.mem_limit, .resize=s->h.realloc};
    lua_State *L = lua_newstate(heap_resize, &heap);
    if (!L) {
        heap_release(&heap);
        snprintf(error, error_size, "No memory to check this edit.");
        return;
    }
    int rc = luaL_loadbufferx(L, code, strlen(code), "=edit", "t");
    if (rc == LUA_ERRSYNTAX)
        snprintf(error, error_size, "Lua syntax error: %s", lua_tostring(L, -1));
    else if (rc != LUA_OK)
        snprintf(error, error_size, "Could not check edit: %s", lua_tostring(L, -1));
    else error[0] = 0;
    lua_close(L);
    heap_release(&heap);
}

/* A failed load: the VM goes, what went wrong stays. */
static const char *unload_keeping_error(badge_script_t *s)
{
    memcpy(s->keep, s->err, sizeof s->keep);
    unload(s);
    memcpy(s->err, s->keep, sizeof s->err);
    return s->err;
}

const char *badge_script_load(badge_script_t *s, const char *name, const char *code)
{
    unload(s);
    s->touch_read = s->touch_handler = s->finger_handler = false;
    if (s->h.lock) s->h.lock(s->h.user);
    for (int i = 0; i < s->q_len; i++) ev_free(s, queued(s, i)->args);
    s->q_len = 0;
    s->finger_open = s->key_open = false;
    if (s->h.unlock) s->h.unlock(s->h.user);
    s->err[0] = 0;
    if (!code || !*code) return NULL;
    size_t len = strlen(code);
    if (len > BADGE_SCRIPT_MAX_CODE) {
        snprintf(s->err, sizeof s->err, "script too large (%u bytes, at most %d)", (unsigned)len, BADGE_SCRIPT_MAX_CODE);
        return s->err;
    }
    s->heap = (lua_heap_t){.cap=s->h.mem_limit, .resize=s->h.realloc};
    s->L = lua_newstate(alloc, s);
    if (!s->L) {
        heap_release(&s->heap);
        snprintf(s->err, sizeof s->err, "no memory for the script");
        return s->err;
    }
    snprintf(s->name, sizeof s->name, "%s", name && *name ? name : "main");
    lua_sethook(s->L, hook, LUA_MASKCOUNT, HOOK_EVERY);
    lua_gc(s->L, LUA_GCGEN, 0, 0);                  /* short pauses: frames should not stutter */
    s->send_tokens = SEND_BURST;
    s->send_tokens_ms = now_ms(s);
    lua_pushcfunction(s->L, open_sandbox);
    if (!call(s, 0, "start")) {
        return unload_keeping_error(s);
    }
    /* Source text only ("t"): never precompiled bytecode, which can break the VM's safety. */
    if (luaL_loadbufferx(s->L, code, len, s->name, "t") != LUA_OK) {
        snprintf(s->err, sizeof s->err, "%s", lua_tostring(s->L, -1));
        logf_(s, "script %s: %s", s->name, s->err);
        if (s->h.error) s->h.error(s->err, s->h.user);
        return unload_keeping_error(s);
    }
    int args = 0;
    if (s->h.sys) {                                 /* the system shell: the runtime is its argument */
        lua_getfield(s->L, LUA_REGISTRYINDEX, RUNTIME);
        args = 1;
    }
    if (!call(s, args, "load")) {
        return unload_keeping_error(s);
    }
    logf_(s, "script %s running (%u bytes of Lua, %u KB memory)", s->name, (unsigned)len, (unsigned)(s->heap.used / 1024));
    badge_script_event(s, KABI_EVENT_START, NULL);
    return NULL;
}

bool badge_script_event(badge_script_t *s, const char *name, const char *args_json)
{
    bool accepted=false;
    if (s->h.lock) s->h.lock(s->h.user);
    if (s->q_len < MAX_EVENTS) {
        event_t *e = queued(s, s->q_len);
        e->kind = JSON_EVENT;
        snprintf(e->name, sizeof e->name, "%s", name);
        e->args = args_json ? ev_dup(s, args_json) : NULL;
        if (!args_json || e->args) { s->q_len++; accepted=true; }
    }
    bool full = s->q_len >= MAX_EVENTS && !accepted;
    if (s->h.unlock) s->h.unlock(s->h.user);
    if (!accepted) logf_(s, "event %s dropped: %s", name, full ? "its queue is full" : "no memory for its data");
    return accepted;
}

static bool between(int a, int b, int c)
{
    return (a <= b && b <= c) || (a >= b && b >= c);
}

/* Keep the ends of straight runs, including every reversal. Never merge across
   a key or other event, or skip a corner that might invalidate a tap. */
static bool merge_move(badge_script_t *s, const event_t *next)
{
    if (s->q_len < 4) return false;
    const event_t *a = queued(s, s->q_len - 2);
    event_t *b = queued(s, s->q_len - 1);
    if (a->kind != F_MOVE || b->kind != F_MOVE) return false;
    if ((a->x == b->x && b->x == next->x && between(a->y, b->y, next->y)) ||
        (a->y == b->y && b->y == next->y && between(a->x, b->x, next->x))) {
        *b = *next;
        return true;
    }
    return false;
}

static int input_room(badge_script_t *s)
{
    return QUEUE_SLOTS - s->q_len - s->finger_open - s->key_open;
}

bool badge_script_tap(badge_script_t *s, bool second, int x, int y)
{
    if (s->h.lock) s->h.lock(s->h.user);
    bool ok=input_room(s)>0;
    if (ok) *queued(s,s->q_len++)=(event_t){.name=KABI_EVENT_TOUCH, .kind=second ? DOUBLE_TAP : TAP, .x=x, .y=y};
    if (s->h.unlock) s->h.unlock(s->h.user);
    return ok;
}

static void queue_input(badge_script_t *s, event_t e, bool *open)
{
    if (s->h.lock) s->h.lock(s->h.user);
    int room = input_room(s);
    if (e.kind == F_DOWN || e.kind == K_DOWN) {
        if (*open || room < 2) { s->input_losses++; goto done; }
        *open = true;
    } else {
        if (!*open) goto done;
        if (e.kind == F_MOVE) {
            if (merge_move(s, &e)) goto done;
            /* Lost motion could turn a drag into a tap. Use the reserved
               release to cancel instead. Ignore the rest of this contact. */
            if (!room) { s->input_losses++; e.kind = F_CANCEL; }
        }
        if (e.kind != F_MOVE) *open = false;
    }
    *queued(s, s->q_len++) = e;
done:
    if (s->h.unlock) s->h.unlock(s->h.user);
}

unsigned badge_script_input_losses(badge_script_t *s)
{
    if (s->h.lock) s->h.lock(s->h.user);
    unsigned n = s->input_losses;
    if (s->h.unlock) s->h.unlock(s->h.user);
    return n;
}

void badge_script_finger(badge_script_t *s, int state, int x, int y)
{
    event_t e = {.name = KABI_EVENT_FINGER, .sampled_ms = now_ms(s), .x = x, .y = y,
                 .kind = state == 1 ? F_DOWN : state == 2 ? F_MOVE : state == 0 ? F_UP : F_CANCEL};
    queue_input(s, e, &s->finger_open);
}

void badge_script_key(badge_script_t *s, bool down, uint32_t held_ms)
{
    event_t e = {.name = KABI_EVENT_KEY, .kind = down ? K_DOWN : K_UP, .held_ms = held_ms};
    queue_input(s, e, &s->key_open);
}

static bool pop_event(badge_script_t *s, event_t *out)
{
    bool got = false;
    if (s->h.lock) s->h.lock(s->h.user);
    if (s->q_len) {
        *out = s->queue[s->q_head];
        s->q_head = (s->q_head + 1) % QUEUE_SLOTS;
        s->q_len--;
        got = true;
    }
    if (s->h.unlock) s->h.unlock(s->h.user);
    return got;
}

/* The event's handler with its arguments, in a protected call: looking it up and turning the JSON
   into Lua allocate, and the script's memory may be full. Arguments: the event, the parsed
   JSON array (or NULL), as light userdata; the caller frees the JSON. */
static int dispatch_p(lua_State *L)
{
    badge_script_t *s = self(L);
    const event_t *e = lua_touserdata(L, 1);
    const char *name = e->name;
    const cJSON *a = lua_touserdata(L, 2);
    lua_settop(L, 0);
    if (!strcmp(name, "_reply")) {                 /* [id, ok, data]: an answer from Jarvis */
        const cJSON *id = cJSON_GetArrayItem(a, 0), *ok = cJSON_GetArrayItem(a, 1), *data = cJSON_GetArrayItem(a, 2);
        for (int i = 0; i < MAX_CALLS; i++) {
            if (!s->calls[i].id || !cJSON_IsNumber(id) || s->calls[i].id != id->valueint) continue;
            lua_rawgeti(L, LUA_REGISTRYINDEX, s->calls[i].ref);
            luaL_unref(L, LUA_REGISTRYINDEX, s->calls[i].ref);
            s->calls[i].id = 0;
            if (cJSON_IsTrue(ok)) {
                push_json(L, data, 0);
                lua_call(L, 1, 0);
            } else {
                lua_pushnil(L);
                lua_pushstring(L, cJSON_IsString(data) ? data->valuestring : "failed");
                lua_call(L, 2, 0);
            }
            break;
        }
        return 0;
    }
    if (!strcmp(name, "_invoke")) {                /* [id, name, args]: Jarvis runs one of the script's commands */
        lua_rawgeti(L, LUA_REGISTRYINDEX, s->sys);
        lua_getfield(L, -1, "invoke");
        lua_remove(L, -2);
        int k = 0;
        for (const cJSON *x = cJSON_IsArray(a) ? a->child : NULL; x && k < 3; x = x->next, k++) push_json(L, x, 0);
        lua_call(L, k, 0);
        return 0;
    }
    if (!strcmp(name, "link")) {                   /* online again: tell Jarvis the commands */
        const cJSON *st = cJSON_GetArrayItem(a, 0);
        if (cJSON_IsString(st) && !strcmp(st->valuestring, "online")) {
            lua_rawgeti(L, LUA_REGISTRYINDEX, s->sys);
            lua_getfield(L, -1, "sync");
            lua_call(L, 0, 0);
            lua_settop(L, 0);
        }
    }
    lua_rawgeti(L, LUA_REGISTRYINDEX, s->handlers);
    lua_getfield(L, -1, name);
    if (!lua_isfunction(L, -1)) return 0;
    lua_remove(L, 1);
    int n = 0;
    if (e->kind != JSON_EVENT) {
        static const char *const states[] = {NULL, "down", "move", "up", "cancel", "down", "up", "tap", "double_tap"};
        lua_pushstring(L, states[e->kind]);
        if (e->kind == K_DOWN || e->kind == K_UP) {
            lua_pushinteger(L, e->held_ms);
            n = 2;
        } else {
            lua_pushinteger(L, e->x);
            lua_pushinteger(L, e->y);
            n = 3;
            if (e->kind >= F_DOWN && e->kind <= F_CANCEL) {
                lua_pushinteger(L, e->sampled_ms);
                n++;
            }
        }
    } else if (cJSON_IsArray(a)) {
        n = cJSON_GetArraySize(a);
        luaL_checkstack(L, n + 3, "too many event arguments");
        for (const cJSON *x = a->child; x; x = x->next) push_json(L, x, 0);
    }
    lua_call(L, n, 0);
    return 0;
}

static void dispatch(badge_script_t *s, const event_t *e)
{
    char what[32];
    snprintf(what, sizeof what, "on %s", e->name);
    cJSON *a = e->args ? cJSON_Parse(e->args) : NULL;
    lua_pushcfunction(s->L, dispatch_p);
    lua_pushlightuserdata(s->L, (void *)e);
    lua_pushlightuserdata(s->L, a);
    call(s, 2, what);
    cJSON_Delete(a);
}

uint32_t badge_script_idle_ms(badge_script_t *s)
{
    if (!s || !s->L) return UINT32_MAX;
    uint32_t now = now_ms(s), best = UINT32_MAX;
    for (int i = 0; i < MAX_TIMERS; i++) {
        if (!s->timers[i].id) continue;
        int32_t d = (int32_t)(s->timers[i].due - now);
        if (d <= 0) return 0;
        if ((uint32_t)d < best) best = (uint32_t)d;
    }
    for (int i = 0; i < MAX_CALLS; i++) {
        if (!s->calls[i].id) continue;
        int32_t d = (int32_t)(s->calls[i].at + CALL_TIMEOUT_MS - now);
        if (d <= 0) return 0;
        if ((uint32_t)d < best) best = (uint32_t)d;
    }
    return best;
}

void badge_script_tick(badge_script_t *s)
{
    event_t e;
    while (pop_event(s, &e)) {
        if (s->L) dispatch(s, &e);
        ev_free(s, e.args);
    }
    if (!s->L) return;
    uint32_t now = now_ms(s);
    for (int i = 0; i < MAX_CALLS && s->L; i++) {   /* no answer for a minute: tell the script */
        if (!s->calls[i].id || now - s->calls[i].at < CALL_TIMEOUT_MS) continue;
        char args[48];
        snprintf(args, sizeof args, "[%d,false,\"timeout\"]", s->calls[i].id);
        event_t e = {.name = "_reply", .args = args};
        dispatch(s, &e);
    }
    for (int i = 0; i < MAX_TIMERS && s->L; i++) {
        timer_t_ *t = &s->timers[i];
        if (!t->id || (int32_t)(now - t->due) < 0) continue;
        int id = t->id;
        lua_rawgeti(s->L, LUA_REGISTRYINDEX, t->ref);
        if (t->period) {
            t->due += t->period;
            if ((int32_t)(now - t->due) >= 0) t->due = now + t->period;   /* fell behind: no burst */
        }
        bool ok = call(s, 0, "timer");
        /* once, or a periodic one that failed (it would fail again every period) */
        if (s->timers[i].id == id && (!s->timers[i].period || !ok)) drop_timer(s, i);
    }
}

void badge_script_touch(badge_script_t *s, bool down, int x, int y, uint32_t at_ms, bool cancelled)
{
    if (s->h.lock) s->h.lock(s->h.user);
    bool was_down = s->touch.down;
    bool changed = down != was_down || x != s->touch.x || y != s->touch.y;
    if (changed) {
        s->touch.down = down;
        s->touch.x = x;
        s->touch.y = y;
        s->touch.at = at_ms;
    }
    if (s->h.unlock) s->h.unlock(s->h.user);
    if ((s->finger_handler || s->finger_open) && (changed || cancelled)) {
        int state = cancelled ? 3 : !down ? 0 : was_down ? 2 : 1;
        badge_script_finger(s, state, x + SQ_AT - s->co, y + SQ_AT - s->co);
    }
}

static uint32_t now_us(badge_script_t *s) { return s->h.now_us ? s->h.now_us(s->h.user) : now_ms(s) * 1000u; }

/* The handler for `name` pushed, or false (nothing pushed). In a protected call: getfield allocates. */
static int push_handler_p(lua_State *L)
{
    badge_script_t *s = self(L);
    lua_rawgeti(L, LUA_REGISTRYINDEX, s->handlers);
    lua_getfield(L, -1, KABI_EVENT_FRAME);
    return 1;
}

badge_script_timing_t badge_script_timing(const badge_script_t *s) { return s->perf.time; }

bool badge_script_reads_touch(badge_script_t *s)
{
    return s->L && (s->touch_read || s->touch_handler || s->finger_handler);
}

bool badge_script_wants_frames(badge_script_t *s)
{
    if (!s->L) return false;
    lua_pushcfunction(s->L, push_handler_p);
    bool yes = lua_pcall(s->L, 0, 1, 0) == LUA_OK && lua_isfunction(s->L, -1);
    lua_pop(s->L, 1);
    return yes;
}

#define FRAME_GAP_MS 500
void badge_script_frame(badge_script_t *s)
{
    /* Nothing to animate (its last frame returned false): no Lua at all until a touch, finger,
       gesture, message or timer runs one of its callbacks. */
    if (!s->L || s->frames_paused) return;
    lua_pushcfunction(s->L, push_handler_p);
    if (lua_pcall(s->L, 0, 1, 0) != LUA_OK || !lua_isfunction(s->L, -1)) {
        lua_pop(s->L, 1);
        return;
    }
    uint32_t now = now_ms(s), t0 = now_us(s);
    uint32_t dt = s->perf.frames ? now - s->perf.last_frame_ms : 0;
    if (dt > FRAME_GAP_MS) dt = 0;          /* after a pause (Jarvis had the screen): carry on, no jump */
    s->perf.last_frame_ms = now;
    lua_pushinteger(s->L, dt);
    lua_pushinteger(s->L, s->perf.frames + 1);
    s->limit = s->h.frame_step_limit ? s->h.frame_step_limit : s->h.step_limit;
    s->quiet = s->frame_failing;
    bool ok = call_n(s, 2, 1, KABI_EVENT_FRAME);
    if (ok) {
        s->frames_paused = lua_isboolean(s->L, -1) && !lua_toboolean(s->L, -1);
        lua_pop(s->L, 1);
    }
    s->quiet = false;
    s->frame_failing = !ok;
    const uint32_t frame_us = now_us(s) - t0;
    s->perf.time.frames_us += frame_us;
    float ms = (float)frame_us / 1000.0f;
    s->perf.frames++;
    if (!ok) s->perf.over++;
    s->perf.lua_ms = s->perf.frames == 1 ? ms : s->perf.lua_ms * 0.9f + ms * 0.1f;
    if (ms > s->perf.max_lua_ms) s->perf.max_lua_ms = ms;
    if (!s->perf.fps_since) s->perf.fps_since = now;
    s->perf.fps_frames++;
    if (now - s->perf.fps_since >= 1000) {
        s->perf.fps = (float)s->perf.fps_frames * 1000.0f / (float)(now - s->perf.fps_since);
        s->perf.fps_since = now;
        s->perf.fps_frames = 0;
    }
}


bool badge_script_running(const badge_script_t *s) { return s->L != NULL; }

void badge_script_free(badge_script_t *s)
{
    if (!s) return;
    unload(s);
    event_t e;
    while (pop_event(s, &e)) ev_free(s, e.args);
    void (*release)(void *) = s->h.realloc ? NULL : free;
    void *owned[] = {s->fb, s->poly, s->scene.last, s->scene.next, s->scene.boxes, s};
    for (size_t i = 0; i < sizeof owned / sizeof *owned; i++)
        if (owned[i]) { if (release) release(owned[i]); else s->h.realloc(owned[i], 0); }
}

void badge_script_reply(badge_script_t *s, int id, bool ok, const char *data_json)
{
    size_t n = (data_json ? strlen(data_json) : 4) + 32;
    char *a = s->h.realloc ? s->h.realloc(NULL, n) : malloc(n);
    if (!a) return;
    snprintf(a, n, "[%d,%s,%s]", id, ok ? "true" : "false", data_json && *data_json ? data_json : "null");
    badge_script_event(s, "_reply", a);
    ev_free(s, a);
}
