/* Lua scripts on the badge (badge_script.h). SPDX-License-Identifier: Apache-2.0 */
#include "badge_script.h"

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
};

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

typedef struct {
    size_t used, cap;
    void *(*resize)(void *, size_t);
} lua_heap_t;

struct badge_script {
    badge_script_host_t h;
    lua_State *L;
    lua_heap_t heap;
    uint32_t draw_pixels;       /* bounded native graphics work in this call */
    uint32_t steps;             /* VM instructions in the current call */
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
    char err[256];
    bool held_show, held_draw, held_brightness;
    int sys;                    /* registry ref of the prelude's internals: {sync, invoke} */
    struct { int id, ref; uint32_t at; } calls[MAX_CALLS];   /* id 0 = free */
    int next_call;
    uint32_t send_tokens_ms;    /* send() rate: SEND_BURST tokens, one per 1000/SEND_PER_S ms */
    int send_tokens;
    uint32_t limit;             /* VM instructions for this call */
    /* gfx: the frame buffer (RGB565, host realloc), what changed since the last present */
    uint16_t *fb;
    int dx0, dy0, dx1, dy1;     /* dirty rectangle, x1/y1 exclusive; dx0 >= dx1 = clean */
    unsigned compose_depth;
    bool compose_pending;
    unsigned releases;          /* gfx.release() calls: a picture waiting in a scope that released is dropped */
    struct { bool down; int x, y; uint32_t at, seen; } touch;   /* (on the square); seen: at when last presented */
    int co, cs;                 /* the canvas: its corner in the frame buffer, its size (SQ_AT, SQ or 0, FB) */
    bool touch_handler, finger_handler;
    unsigned input_losses;
    volatile bool touch_read;   /* the script called touch(): presses on its square are its own */
    struct {
        uint32_t frames, over, last_frame_ms, fps_since, fps_frames;
        float fps, lua_ms, max_lua_ms;
        uint32_t touch_ms, screen_us, call_us;   /* call_us: the last callback other than a frame */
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

static void logf_(badge_script_t *s, const char *fmt, ...)
{
    char line[300];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof line, fmt, ap);
    va_end(ap);
    if (s->h.log) s->h.log(line, s->h.user);
}

static badge_script_t *self(lua_State *L)
{
    badge_script_t *s;
    lua_getallocf(L, (void **)&s);
    return s;
}

/* ------------------------------------------------------------------ limits */
static void *heap_resize(void *ud, void *ptr, size_t osize, size_t nsize)
{
    lua_heap_t *heap = ud;
    size_t old = ptr ? osize : 0;
    if (nsize == 0) {
        if (heap->resize) heap->resize(ptr, 0);
        else free(ptr);
        heap->used -= old;
        return NULL;
    }
    if (nsize > old && nsize - old > heap->cap - heap->used) return NULL;
    void *p = heap->resize ? heap->resize(ptr, nsize) : realloc(ptr, nsize);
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

static int traceback(lua_State *L)
{
    const char *msg = lua_tostring(L, 1);
    luaL_traceback(L, L, msg ? msg : "(error object is not a string)", 1);
    return 1;
}

/* Call the function on top of the stack (below it: nargs arguments) with the limits; errors are
   logged and reported. Returns true when it ran without error. */
static void present_frame(badge_script_t *s);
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
    if (!s->limit) s->limit = s->h.step_limit;
    /* One callback, one picture (h.one_picture, for apps): its gfx.present() calls publish once,
       when it returns (as inside gfx.compose). An app that presented a scene and then its view in
       the same tap showed the scene for a moment before the view replaced it, and pushed both. */
    const unsigned depth = s->compose_depth, releases = s->releases;
    const bool pending = s->compose_pending;
    if (s->h.one_picture) {
        s->compose_depth = depth + 1;
        s->compose_pending = false;
    }
    const bool timed = strcmp(what, KABI_EVENT_FRAME) != 0;     /* (a frame times itself) */
    const uint32_t t0 = timed ? now_us(s) : 0;
    int r = lua_pcall(L, nargs, nres, base);
    if (timed) s->perf.call_us = now_us(s) - t0;
    /* It let go of the screen (draw(nil)): what it drew before that is not shown after. */
    const bool released = s->releases != releases;
    const bool requested = s->h.one_picture && s->compose_pending && !released;
    if (s->h.one_picture) {
        s->compose_depth = depth;
        s->compose_pending = pending && !released;
    }
    if (requested) {
        if (depth) s->compose_pending = true;
        else present_frame(s);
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
        pct = p < 5 ? 5 : p > 100 ? 100 : (int)p;          /* never quite dark */
    }
    s->held_brightness = pct >= 0;
    if (s->h.brightness) s->h.brightness(pct, s->h.user);
    return 0;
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
static int run_once(lua_State *L, const char *key, const char *chunk, char *text, size_t len, const char *missing)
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
    r = lua_pcall(L, 1, 1, 0);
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
    char *text = s->h.lib ? s->h.lib(name, &len, s->h.user) : NULL;
    return run_once(L, name, chunk, text, len, missing);
}

/* ------------------------------------------------------------------ gfx: the frame buffer */
/* The frame buffer is the whole round screen, FB x FB. A script draws on a canvas in it: by default
   the 240 x 240 square in the middle (SQ_AT from the edge; the ring around it takes gfx.clear's
   colour), or the whole circle with gfx.canvas(360). Coordinates are the canvas's. */
enum { FB = 360, SQ = 240, SQ_AT = (FB - SQ) / 2, TEXT_MIN = 8, TEXT_MAX = 200 };

/* A pixel coordinate or size: any number, rounded down (programs compute them with fractions);
   far out of range clamps (the clip does the rest). */
static lua_Integer coord(lua_State *L, int idx)
{
    lua_Number v = luaL_checknumber(L, idx);
    if (v != v) return 0;                           /* NaN */
    if (v > 1e6) return 1000000;
    if (v < -1e6) return -1000000;
    return (lua_Integer)floor(v);
}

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

static bool framebuffer(badge_script_t *s)
{
    if (!s->fb) {                                   /* outside the Lua heap: not in the 256 KB */
        s->fb = s->h.realloc ? s->h.realloc(NULL, FB * FB * 2) : malloc(FB * FB * 2);
        if (!s->fb) return false;
        memset(s->fb, 0, FB * FB * 2);
        s->dx0 = s->dy0 = 0;
        s->dx1 = s->dy1 = FB;
    }
    return true;
}

static badge_script_t *fb_of(lua_State *L)
{
    badge_script_t *s = self(L);
    if (!framebuffer(s)) luaL_error(L, "gfx: no memory for the frame buffer");
    return s;
}

static void dirty(badge_script_t *s, int x0, int y0, int x1, int y1)
{
    if (s->dx0 >= s->dx1) {
        s->dx0 = x0, s->dy0 = y0, s->dx1 = x1, s->dy1 = y1;
        return;
    }
    if (x0 < s->dx0) s->dx0 = x0;
    if (y0 < s->dy0) s->dy0 = y0;
    if (x1 > s->dx1) s->dx1 = x1;
    if (y1 > s->dy1) s->dy1 = y1;
}

/* The part of (x, y, w, h) (canvas coordinates) on the canvas, in the frame buffer's; false if none. */
static bool clip_on(badge_script_t *s, lua_Integer x, lua_Integer y, lua_Integer w, lua_Integer h,
                    int *x0, int *y0, int *x1, int *y1)
{
    x += s->co, y += s->co;
    lua_Integer lo = s->co, hi = s->co + s->cs;
    lua_Integer a = x < lo ? lo : x, b = y < lo ? lo : y;
    lua_Integer c = x + w > hi ? hi : x + w, d = y + h > hi ? hi : y + h;
    if (w <= 0 || h <= 0 || a >= c || b >= d) return false;
    *x0 = (int)a, *y0 = (int)b, *x1 = (int)c, *y1 = (int)d;
    return true;
}

/* Native shapes iterate only visible rows/pixels. Even million-pixel coordinates
   cannot turn a clipped primitive into an unbounded Lua or C loop. */
static void graphics_work(lua_State *L, unsigned n)
{
    badge_script_t *s=self(L);
    if (n > BADGE_SCRIPT_DRAW_PIXELS - s->draw_pixels) {
        s->over_steps = s->over_draw = true;   /* pcall/coroutine cannot swallow resource exhaustion */
        luaL_error(L, "graphics work limit exceeded; redraw only changed content or split work across frames");
    }
    s->draw_pixels += n;
}

static void span(lua_State *L, badge_script_t *s, int y, int left, int right, uint16_t color)
{
    int x0 = left < 0 ? 0 : left > s->cs ? s->cs : left;
    int x1 = right < 0 ? 0 : right > s->cs ? s->cs : right;
    if (x0 >= x1 || y < 0 || y >= s->cs) return;
    graphics_work(L, (unsigned)(x1-x0));
    uint16_t *row=s->fb+(y+s->co)*FB+s->co;
    for (int x=x0;x<x1;x++) row[x]=color;
    dirty(s,x0+s->co,y+s->co,x1+s->co,y+s->co+1);
}

typedef struct { float sx,sy,ex,ey; bool wide; } wedge_t;
static void arc_span(lua_State *L, badge_script_t *s, int y, int left, int right,
                     float cx, float cy, uint16_t color, const wedge_t *w)
{
    if (!w) { span(L,s,y,left,right,color); return; }
    int x0=left<0 ? 0 : left>s->cs ? s->cs : left;
    int x1=right<0 ? 0 : right>s->cs ? s->cs : right;
    if (x0>=x1) return;
    graphics_work(L,(unsigned)(x1-x0));
    uint16_t *row=s->fb+(y+s->co)*FB+s->co;
    for (int x=x0;x<x1;x++) {
        float dx=x-cx,dy=y-cy;
        bool a=w->sx*dy-w->sy*dx>=-1e-9f, b=dx*w->ey-dy*w->ex>=-1e-9f;
        if (w->wide ? a||b : a&&b) row[x]=color;
    }
    dirty(s,x0+s->co,y+s->co,x1+s->co,y+s->co+1);
}

static void circle_rows(lua_State *L, badge_script_t *s, float cx, float cy, float r,
                        float width, uint16_t color, const wedge_t *w)
{
    if (r<0 || width<=0) return;
    int y0=(int)fmaxf(0,fminf(s->cs,cy-r)), y1=(int)fmaxf(0,fminf(s->cs,cy+r+1));
    float inner=fmaxf(0,r-width);
    for (int y=y0;y<y1;y++) {
        graphics_work(L,1);
        float dy=y-cy;
        float xo=floorf(sqrtf(fmaxf(0,r*r-dy*dy))+0.5f);
        if (fabsf(dy)>=inner) arc_span(L,s,y,cx-xo,cx+xo+1,cx,cy,color,w);
        else {
            float xi=floorf(sqrtf(fmaxf(0,inner*inner-dy*dy))+0.5f);
            arc_span(L,s,y,cx-xo,cx-xi,cx,cy,color,w);
            arc_span(L,s,y,cx+xi+1,cx+xo+1,cx,cy,color,w);
        }
    }
}

static int l_gfx_circle(lua_State *L)
{
    float x=coord(L,1), y=coord(L,2), r=coord(L,3);
    uint16_t color=rgb565(color_at(L,4));
    bool filled=lua_toboolean(L,5);
    float width=lua_isnoneornil(L,6) ? 2 : coord(L,6);
    circle_rows(L,fb_of(L),x,y,r,filled ? r+1 : width,color,NULL);
    return 0;
}

static int l_gfx_arc(lua_State *L)
{
    float x=coord(L,1), y=coord(L,2), r=coord(L,3);
    double a=luaL_checknumber(L,4), b=luaL_checknumber(L,5);
    luaL_argcheck(L,isfinite(a) && isfinite(b),4,"finite angles");
    uint16_t color=rgb565(color_at(L,6));
    float width=lua_isnoneornil(L,7) ? 4 : coord(L,7);
    a=fmod(a,360); if(a<0) a+=360;
    b=fmod(b,360); if(b<0) b+=360;
    float sweep=b-a; if(sweep<=0) sweep+=360;
    const float rad=3.14159265358979323846f/180;
    wedge_t w={cosf(a*rad),sinf(a*rad),cosf(b*rad),sinf(b*rad),sweep>180};
    circle_rows(L,fb_of(L),x,y,r,width,color,sweep==360 ? NULL : &w);
    return 0;
}

/* Scan-convert a thick segment and its round caps once per visible row. No
   per-pixel Lua calls, repeated thick-dot overdraw, or walk along offscreen lines. */
static int l_gfx_line(lua_State *L)
{
    float ax=coord(L,1)+0.5f, ay=coord(L,2)+0.5f;
    float bx=coord(L,3)+0.5f, by=coord(L,4)+0.5f;
    uint16_t color=rgb565(color_at(L,5));
    float width=lua_isnoneornil(L,6) ? 2 : coord(L,6);
    if(width<=0) return 0;
    badge_script_t *s=fb_of(L);
    if(width==1 && (ax==bx || ay==by)) {
        int x0=(int)fminf(ax,bx),x1=(int)fmaxf(ax,bx)+1;
        int y0=(int)fmaxf(0,fminf(s->cs,fminf(ay,by)));
        int y1=(int)fmaxf(0,fminf(s->cs,fmaxf(ay,by)+1));
        for(int y=y0;y<y1;y++) span(L,s,y,x0,x1,color);
        return 0;
    }
    float dx=bx-ax,dy=by-ay,len=hypotf(dx,dy),r=width/2;
    float nx=len ? -dy/len*r : r, ny=len ? dx/len*r : 0;
    float xs[]={ax+nx,bx+nx,bx-nx,ax-nx}, ys[]={ay+ny,by+ny,by-ny,ay-ny};
    int y0=(int)fmaxf(0,fminf(s->cs,floorf(fminf(ay,by)-r)));
    int y1=(int)fmaxf(0,fminf(s->cs,ceilf(fmaxf(ay,by)+r)));
    for(int y=y0;y<y1;y++) {
        graphics_work(L,1);
        float py=y+0.5f,left=INFINITY,right=-INFINITY;
        for(int i=0;i<4;i++) {
            int j=(i+1)%4;
            if((ys[i]<=py && py<ys[j]) || (ys[j]<=py && py<ys[i])) {
                float x=xs[i]+(py-ys[i])*(xs[j]-xs[i])/(ys[j]-ys[i]);
                left=fminf(left,x); right=fmaxf(right,x);
            }
        }
        for(int i=0;i<2;i++) {
            float cx=i ? bx : ax, cy=i ? by : ay, d=py-cy;
            if(fabsf(d)<r) {
                float w=sqrtf(fmaxf(0,r*r-d*d));
                left=fminf(left,cx-w); right=fmaxf(right,cx+w);
            }
        }
        if(left<=right) span(L,s,y,ceilf(left-0.5f),ceilf(right-0.5f),color);
    }
    return 0;
}

static int l_gfx_roundrect(lua_State *L)
{
    float x=coord(L,1), y=coord(L,2), w=coord(L,3), h=coord(L,4);
    uint16_t color=rgb565(color_at(L,5));
    float r=lua_isnoneornil(L,6) ? 12 : coord(L,6);
    if(w<=0 || h<=0) return 0;
    r=fmaxf(0,fminf(r,fminf(floorf(w/2),floorf(h/2))));
    badge_script_t *s=fb_of(L);
    int y0=(int)fmaxf(0,fminf(s->cs,y)), y1=(int)fmaxf(0,fminf(s->cs,y+h));
    for(int row=y0;row<y1;row++) {
        graphics_work(L,1);
        float i=fminf(row-y,y+h-1-row), inset=0;
        if(i<r) { float d=r-i-0.5f; inset=floorf(r-sqrtf(r*r-d*d)+0.5f); }
        span(L,s,row,x+inset,x+w-inset,color);
    }
    return 0;
}

static int l_gfx_clear(lua_State *L)
{
    uint16_t v = rgb565(lua_isnoneornil(L, 1) ? 0 : color_at(L, 1));
    badge_script_t *s = fb_of(L);
    graphics_work(L, FB * FB);
    /* The whole canvas is word-aligned. Store two RGB565 pixels per write. */
    _Static_assert(FB % 2 == 0, "even canvas width");
    uint32_t pair = (uint32_t)v << 16 | v;
    typedef uint32_t pixel_pair_t __attribute__((__may_alias__));
    pixel_pair_t *words = (pixel_pair_t *)s->fb;
    for (int i = 0; i < FB * FB / 2; i++) words[i] = pair;
    dirty(s, 0, 0, FB, FB);
    return 0;
}

static int l_gfx_rect(lua_State *L)
{
    lua_Integer x = coord(L, 1), y = coord(L, 2);
    lua_Integer w = coord(L, 3), h = coord(L, 4);
    uint16_t v = rgb565(color_at(L, 5));
    badge_script_t *s = fb_of(L);
    int x0, y0, x1, y1;
    if (!clip_on(s, x, y, w, h, &x0, &y0, &x1, &y1)) return 0;
    graphics_work(L, (unsigned)((x1-x0)*(y1-y0)));
    for (int r = y0; r < y1; r++)
        for (int q = x0; q < x1; q++) s->fb[r * FB + q] = v;
    dirty(s, x0, y0, x1, y1);
    return 0;
}

/* gfx.pixels(x, y, w, h, data): data is w * h RGB565 pixels, little endian (a sprite, a picture) */
static int l_gfx_pixels(lua_State *L)
{
    lua_Integer x = coord(L, 1), y = coord(L, 2);
    lua_Integer w = coord(L, 3), h = coord(L, 4);
    size_t n;
    const uint8_t *p = (const uint8_t *)luaL_checklstring(L, 5, &n);
    luaL_argcheck(L, w > 0 && h > 0 && w <= FB && h <= FB && n == (size_t)(w * h * 2), 5,
                  "w * h pixels, 2 bytes each (RGB565, little endian)");
    badge_script_t *s = fb_of(L);
    int x0, y0, x1, y1;
    if (!clip_on(s, x, y, w, h, &x0, &y0, &x1, &y1)) return 0;
    graphics_work(L, (unsigned)((x1-x0)*(y1-y0)));
    for (int r = y0; r < y1; r++) {
        const uint8_t *row = p + ((size_t)(r - y - s->co) * (size_t)w + (size_t)(x0 - x - s->co)) * 2;
        for (int q = x0; q < x1; q++, row += 2) s->fb[r * FB + q] = (uint16_t)(row[0] | row[1] << 8);
    }
    dirty(s, x0, y0, x1, y1);
    return 0;
}

/* Byte-indexed sprites share a compact RGB565 palette. No per-pixel Lua calls,
   temporary expanded bitmap, or allocation in the render loop. */
static int l_gfx_indexed(lua_State *L)
{
    lua_Integer x=coord(L,1), y=coord(L,2), w=coord(L,3), h=coord(L,4);
    size_t n,pn;
    const uint8_t *p=(const uint8_t *)luaL_checklstring(L,5,&n);
    const uint8_t *palette=(const uint8_t *)luaL_checklstring(L,6,&pn);
    int flip=lua_toboolean(L,7);              /* mirrored: each row right to left (no reversed copy) */
    luaL_argcheck(L,w>0 && h>0 && w<=FB && h<=FB && n==(size_t)(w*h),5,"w * h byte indices");
    luaL_argcheck(L,pn>=2 && pn<=512 && !(pn&1),6,"1 to 256 RGB565 palette entries");
    graphics_work(L, (unsigned)n);
    for (size_t i=0;i<n;i++)
        luaL_argcheck(L,p[i]<pn/2,5,"index outside palette");
    badge_script_t *s=fb_of(L);
    int x0,y0,x1,y1;
    if (!clip_on(s,x,y,w,h,&x0,&y0,&x1,&y1)) return 0;
    graphics_work(L, (unsigned)((x1-x0)*(y1-y0)));
    for (int r=y0;r<y1;r++) {
        const uint8_t *row=p+(size_t)(r-y-s->co)*(size_t)w;
        lua_Integer c=x0-x-s->co;
        uint16_t *out=s->fb+r*FB+x0;
        for (int q=x0;q<x1;q++,c++) {
            unsigned at=2u*row[flip ? w-1-c : c];
            *out++=(uint16_t)(palette[at]|palette[at+1]<<8);
        }
    }
    dirty(s,x0,y0,x1,y1);
    return 0;
}

/* gfx.text(x, y, text, color [, size [, align]]) -> width. size: pixels, TEXT_MIN to TEXT_MAX (16
   the default; above 32 the large font is scaled up). align "center" / "right": x is the middle /
   the right end. */
static int l_gfx_text(lua_State *L)
{
    lua_Integer x = coord(L, 1), y = coord(L, 2);
    const char *t = luaL_checkstring(L, 3);
    uint32_t rgb = color_at(L, 4);
    lua_Integer sz = lua_isnoneornil(L, 5) ? 16 : coord(L, 5);
    int size = (int)(sz < TEXT_MIN ? TEXT_MIN : sz > TEXT_MAX ? TEXT_MAX : sz);
    static const char *const ALIGN[] = {"left", "center", "right", NULL};
    int align = luaL_checkoption(L, 6, "left", ALIGN);
    badge_script_t *s = fb_of(L);
    if (!s->h.text || !*t) {
        lua_pushinteger(L, 0);
        return 1;
    }
    char buf[256];
    snprintf(buf, sizeof buf, "%s", t);
    utf8_clean(buf);
    int w = s->h.text(NULL, 0, 0, buf, 0, size, s->h.user);
    lua_Integer left = align == 1 ? x - w / 2 : align == 2 ? x - w : x;
    int tall = size * 5 / 4 + 4;                       /* the line, with what hangs below it */
    int x0, y0, x1, y1;
    if (clip_on(s, left, y, w, tall, &x0, &y0, &x1, &y1)) {
        graphics_work(L, (unsigned)((x1-x0)*(y1-y0)));
        s->h.text(s->fb, (int)(left + s->co), (int)(y + s->co), buf, rgb, size, s->h.user);
        dirty(s, x0, y0, x1, y1);
    }
    lua_pushinteger(L, w);
    return 1;
}

static void present_frame(badge_script_t *s)
{
    s->held_draw = true;                            /* (the face comes back when the script goes) */
    if (s->dx0 >= s->dx1) return;
    if (s->h.present) s->h.present(s->fb, s->dx0, s->dy0, s->dx1, s->dy1, s->h.user);
    s->dx0 = s->dx1 = 0;
    if (s->touch.at != s->touch.seen) {             /* a touch shown: how long it took to here */
        s->perf.touch_ms = now_ms(s) - s->touch.at;
        s->touch.seen = s->touch.at;
    }
}

static int l_gfx_present(lua_State *L)
{
    badge_script_t *s=fb_of(L);
    if (s->compose_depth) s->compose_pending=true;
    else present_frame(s);
    return 0;
}

bool badge_script_blit(badge_script_t *s, const uint16_t *pixels,
                       int x, int y, int w, int h,
                       bool (*mask)(int, int, void *), void *user)
{
    if (!s || !s->L || !pixels || x<0 || y<0 || w<=0 || h<=0 ||
        w>FB || h>FB || x>FB-w || y>FB-h || !framebuffer(s)) return false;
    for (int row=0; row<h; ++row)
        for (int col=0; col<w; ++col)
            if (!mask || mask(col,row,user))
                s->fb[(y+row)*FB+x+col]=pixels[row*w+col];
    dirty(s,x,y,x+w,y+h);
    if (s->compose_depth) s->compose_pending=true;
    else present_frame(s);
    return true;
}

/* Restore the publication scope in C, even if a budget hook or allocation
   failure interrupts Lua cleanup. Never replace the app's gfx.present. */
static int l_gfx_compose(lua_State *L)
{
    luaL_checkany(L,1);
    badge_script_t *s=self(L);
    unsigned depth=s->compose_depth,releases=s->releases;
    bool pending=s->compose_pending;
    s->compose_depth=depth+1;
    s->compose_pending=false;
    int result=lua_pcall(L,lua_gettop(L)-1,0,0);
    bool released=s->releases!=releases;
    bool requested=s->compose_pending && !released;
    s->compose_depth=depth;
    s->compose_pending=pending && !released;
    if (result!=LUA_OK) return lua_error(L);
    if (s->over_steps) return luaL_error(L,s->over_draw ? "graphics work limit exceeded" : "script ran too long");
    if (requested) {
        if (depth) s->compose_pending=true;
        else present_frame(s);
    }
    return 0;
}

static int l_gfx_release(lua_State *L)
{
    badge_script_t *s = self(L);
    s->held_draw = false;
    s->releases++;
    s->compose_pending = false;
    if (s->h.release) s->h.release(s->h.user);
    return 0;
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

/* gfx.canvas([size]) -> size: 360 = the whole round screen (centre 180, 180; the corners are off it),
   240 = the square in the middle (the default). */
/* Keep references, not a second copy of the hit map. A USB/simulator read
 * walks raw array entries under the VM lock; it never calls app code. */
static const char target_tables[2]={0,0};
static int l_hit_tables(lua_State *L)
{
    for (int k=0;k<2;k++) {
        luaL_checktype(L,k+1,LUA_TTABLE);
        lua_pushvalue(L,k+1);
        lua_rawsetp(L,LUA_REGISTRYINDEX,&target_tables[k]);
    }
    return 0;
}

char *badge_script_hit_map(badge_script_t *s, bool shell, int offset)
{
    enum { LIMIT=96 };
    lua_State *L=s ? s->L : NULL;
    cJSON *root=cJSON_CreateObject();
    if (!root) return NULL;
    cJSON_AddStringToObject(root,"surface",shell ? "shell" : "app");
    bool complete=true,known=false;
    int base=L ? lua_gettop(L) : 0, ids=0;
    if (L && lua_checkstack(L,LIMIT+8)) {
        for (int i=0;i<LIMIT;i++) lua_pushnil(L);
        known=true;
        for (int k=0;k<2;k++) {
            cJSON *rows=cJSON_AddArrayToObject(root,k ? "padding" : "boxes");
            lua_rawgetp(L,LUA_REGISTRYINDEX,&target_tables[k]);
            if (!lua_istable(L,-1)) { known=false; lua_pop(L,1); continue; }
            if (lua_rawlen(L,-1)>LIMIT) complete=false;
            for (size_t i=1;i<=lua_rawlen(L,-1) && i<=LIMIT;i++) {
                lua_rawgeti(L,-1,i);
                int a[5]={0};
                double geometry[4]={0};
                bool valid=lua_istable(L,-1);
                for (int j=0;valid && j<4;j++) {
                    lua_rawgeti(L,-1,j+1);
                    double n=lua_tonumber(L,-1);
                    valid=lua_type(L,-1)==LUA_TNUMBER && isfinite(n) && fabs(n)<100000;
                    if (valid) geometry[j]=n;
                    lua_pop(L,1);
                }
                if (valid) {
                    lua_rawgeti(L,-1,5);
                    if (lua_toboolean(L,-1)) {
                        int id=1;
                        while (id<=ids && !lua_rawequal(L,-1,base+id)) id++;
                        if (id>LIMIT) complete=false;
                        else {
                            if (id>ids) { lua_copy(L,-1,base+id); ids=id; }
                            a[4]=id;
                        }
                    }
                    lua_pop(L,1);
                    /* Core entries store width/height; expanded entries store right/bottom. */
                    a[0]=(int)ceil(geometry[0])+60; a[1]=(int)ceil(geometry[1])+60+offset;
                    a[2]=(int)ceil(geometry[2]+(k ? 0 : geometry[0]))+60;
                    a[3]=(int)ceil(geometry[3]+(k ? 0 : geometry[1]))+60+offset;
                    cJSON *row=cJSON_CreateIntArray(a,5);
                    if (!row || !rows) { cJSON_Delete(row); complete=false; }
                    else cJSON_AddItemToArray(rows,row);
                } else complete=false;
                lua_pop(L,1);
            }
            lua_pop(L,1);
        }
        lua_settop(L,base);
    }
    cJSON_AddBoolToObject(root,"known",known);
    cJSON_AddBoolToObject(root,"complete",complete && known);
    char *json=cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    return json;
}

static int l_gfx_canvas(lua_State *L)
{
    badge_script_t *s = fb_of(L);
    if (!lua_isnoneornil(L, 1)) {
        lua_Integer n = luaL_checkinteger(L, 1);
        luaL_argcheck(L, n == FB || n == SQ, 1, "360 (the whole screen) or 240 (the square in the middle)");
        s->cs = (int)n;
        s->co = n == FB ? 0 : SQ_AT;
    }
    lua_pushinteger(L, s->cs);
    return 1;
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
    lua_pushnumber(L, s->perf.screen_us / 1000.0);
    lua_setfield(L, -2, "screen_ms");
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
    lua_pushnil(L);
    lua_setglobal(L, "_hooks");
    return 0;
}

#define KABI_STR_(x) #x
#define KABI_STR(x) KABI_STR_(x)
static const char PRELUDE[] =
    "local call = _call _call = nil\n"
    "-- draw(shapes) / draw(nil): a whole picture at once, drawn with gfx (the shapes are Lua now)\n"
    "local G, floor, max, min = gfx, math.floor, math.max, math.min\n"
    "local NAMES = {white = 1, red = 1, green = 1, blue = 1, yellow = 1, orange = 1, cyan = 1, magenta = 1,\n"
    "  purple = 1, pink = 1, gray = 1, black = 1}\n"
    "local KINDS = {fill = 0, circle = 3, rect = 4, line = 4, arc = 5, text = 2}\n"
    "local function color_ok(c)\n"
    "  return c == nil or math.type(c) == 'integer' or (type(c) == 'string' and (NAMES[c] or c:match('^#%x%x%x%x%x%x$')))\n"
    "end\n"
    "function draw(shapes)\n"
    "  if shapes == nil then G.release() return end\n"
    "  if type(shapes) ~= 'table' or #shapes < 1 then error('draw: a nonempty list of shapes', 2) end\n"
    "  for i, sh in ipairs(shapes) do\n"
    "    if type(sh) ~= 'table' then error('draw: shape ' .. i .. ' is not a table', 2) end\n"
    "    local n = KINDS[sh[1]]\n"
    "    if not n then error('draw: shape ' .. i .. ': kind is fill, circle, rect, line, arc or text', 2) end\n"
    "    for k = 2, n + 1 do\n"
    "      if type(sh[k]) ~= 'number' then error('draw: shape ' .. i .. ' (' .. sh[1] .. '): number ' .. (k - 1) .. ' missing', 2) end\n"
    "    end\n"
    "    local c = sh[n + (sh[1] == 'text' and 3 or 2)]\n"
    "    if not color_ok(c) then error('draw: shape ' .. i .. ' (' .. sh[1] .. '): colour: a name or \"#rrggbb\"', 2) end\n"
    "  end\n"
    "  if shapes[1][1] ~= 'fill' then G.clear('black') end\n"
    "  for _, sh in ipairs(shapes) do\n"
    "    local k = sh[1]\n"
    "    if k == 'fill' then G.clear(sh[2] or 'white')\n"
    "    elseif k == 'circle' then\n"
    "      local x, y, r = floor(sh[2]), floor(sh[3]), floor(sh[4])\n"
    "      G.circle(x, y, r, sh[5] or 'white', sh[6], 2)\n"
    "    elseif k == 'rect' then\n"
    "      local x, y, w, h, c = floor(sh[2]), floor(sh[3]), floor(sh[4]), floor(sh[5]), sh[6] or 'white'\n"
    "      if sh[7] then G.rect(x, y, w, h, c)\n"
    "      else G.rect(x, y, w, 2, c) G.rect(x, y + h - 2, w, 2, c) G.rect(x, y, 2, h, c) G.rect(x + w - 2, y, 2, h, c) end\n"
    "    elseif k == 'line' then\n"
    "      G.line(floor(sh[2]), floor(sh[3]), floor(sh[4]), floor(sh[5]), sh[6] or 'white', min(20, max(1, floor(tonumber(sh[7]) or 2))))\n"
    "    elseif k == 'arc' then\n"
    "      G.arc(floor(sh[2]), floor(sh[3]), floor(sh[4]), sh[5], sh[6], sh[7] or 'white', min(40, max(1, floor(tonumber(sh[8]) or 4))))\n"
    "    else\n"
    "      local al = sh[7]\n"
    "      if al ~= 'center' and al ~= 'right' then al = 'left' end\n"
    "      G.text(floor(sh[2]), floor(sh[3]), tostring(sh[4]), sh[5] or 'white', tonumber(sh[6]) or 16, al)\n"
    "    end\n"
    "  end\n"
    "  G.present()\n"
    "end\n"
    "function say(text) return call('say', {text = tostring(text)}) end\n"
    "function ask(prompt, fn) return call('ask', {prompt = tostring(prompt)}, fn) end\n"
    "function jarvis(tool, args, fn) return call('tool', {name = tostring(tool), args = args or {}}, fn) end\n"
    "function clock(fn) return call('clock', {}, fn) end\n"
    "function remember(key, value) return call('remember', {key = tostring(key), value = value}) end\n"
    "function recall(key, fn) return call('recall', {key = tostring(key)}, fn) end\n"
    "function fetch(url, fn) return call('fetch', {url = tostring(url)}, fn) end\n"
    "function tell(text) return call('turn', {text = tostring(text)}) end\n"
    "function status(text) return call('status', {text = text ~= nil and tostring(text) or nil}) end\n"
    "function picture(source, fn)\n"
    "  if source == nil then draw(nil) return true end\n"
    "  draw({{'fill', 'black'}})\n"                     /* the screen is the script's until draw(nil) */
    "  local ok = call('picture', {source = tostring(source)}, fn)\n"
    "  if not ok then draw(nil) end\n"                   /* not sent (offline): give the face back */
    "  return ok\n"
    "end\n"
    /* command(): a tool for Jarvis's language model, which calls fn(details) and gets its result */
    "local commands, dirty = {}, true\n"
    "local function sync()\n"
    "  if not dirty then return end\n"
    "  local list = {}\n"
    "  for name, c in pairs(commands) do list[#list + 1] = {name = name, description = c.d} end\n"
    "  if call('commands', {list = list}) then dirty = false end\n"
    "end\n"
    "function command(name, description, fn)\n"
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
    "_hooks({sync = function() dirty = true sync() end, invoke = invoke})\n";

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
    static const luaL_Reg api[] = {
        {"print", l_print}, {"now", l_now},   {"after", l_after}, {"every", l_every}, {"cancel", l_cancel},
        {"on", l_on},       {"send", l_send},   {"show", l_show},
        {"tone", l_tone}, {"melody", l_melody}, {"battery", l_battery}, {"_call", l_call},
        {"brightness", l_brightness}, {"mic_level", l_mic_level}, {"voice_level", l_voice_level}, {"_hooks", l_hooks}, {"use", l_use},
        {"touch", l_touch}, {"perf", l_perf}, {"imu", l_imu},
        {NULL, NULL},
    };
    lua_pushglobaltable(L);
    luaL_setfuncs(L, api, 0);
    static const luaL_Reg gfx[] = {
        {"circle", l_gfx_circle}, {"line", l_gfx_line}, {"arc", l_gfx_arc}, {"roundrect", l_gfx_roundrect},
        {"clear", l_gfx_clear}, {"rect", l_gfx_rect}, {"pixels", l_gfx_pixels}, {"indexed", l_gfx_indexed}, {"text", l_gfx_text},
        {"present", l_gfx_present}, {"compose", l_gfx_compose}, {"release", l_gfx_release}, {"canvas", l_gfx_canvas}, {"_hit_tables",l_hit_tables}, {NULL, NULL},
    };
    luaL_newlib(L, gfx);
    lua_setfield(L, -2, "gfx");
    static const luaL_Reg store[] = {{"get", l_store_get}, {"set", l_store_set}, {NULL, NULL}};
    luaL_newlib(L, store);
    lua_setfield(L, -2, "store");
    if (s->h.sys) {                                  /* the system shell's runtime only */
        lua_pushcfunction(L, l_sys);
        lua_setfield(L, -2, "sys");
    }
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
    if (luaL_loadbufferx(L, PRELUDE, sizeof PRELUDE - 1, "=prelude", "t") != LUA_OK) return lua_error(L);
    lua_call(L, 0, 0);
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
        s->L = NULL;
    }
    memset(s->timers, 0, sizeof s->timers);
    memset(s->calls, 0, sizeof s->calls);          /* their functions went with the state */
    memset(&s->perf, 0, sizeof s->perf);
    s->frame_failing = s->frames_paused = false;
    s->compose_depth=0;
    s->compose_pending=false;
    s->co = SQ_AT, s->cs = SQ;
    if (s->fb) {                                   /* a new script starts with a black buffer */
        memset(s->fb, 0, FB * FB * 2);
        s->dx0 = s->dy0 = 0;
        s->dx1 = s->dy1 = FB;
    }
    if (s->held_show && s->h.show) s->h.show(NULL, 0, 0, s->h.user);
    if (s->held_draw && s->h.release) s->h.release(s->h.user);
    if (s->held_brightness && s->h.brightness) s->h.brightness(-1, s->h.user);
    s->held_show = s->held_draw = s->held_brightness = false;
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
        char keep[256];
        snprintf(keep, sizeof keep, "%s", s->err);
        unload(s);
        snprintf(s->err, sizeof s->err, "%s", keep);
        return s->err;
    }
    /* Source text only ("t"): never precompiled bytecode, which can break the VM's safety. */
    if (luaL_loadbufferx(s->L, code, len, s->name, "t") != LUA_OK) {
        snprintf(s->err, sizeof s->err, "%s", lua_tostring(s->L, -1));
        logf_(s, "script %s: %s", s->name, s->err);
        if (s->h.error) s->h.error(s->err, s->h.user);
        char keep[256];
        snprintf(keep, sizeof keep, "%s", s->err);
        unload(s);
        snprintf(s->err, sizeof s->err, "%s", keep);
        return s->err;
    }
    if (!call(s, 0, "load")) {
        char keep[256];
        snprintf(keep, sizeof keep, "%s", s->err);
        unload(s);
        snprintf(s->err, sizeof s->err, "%s", keep);
        return s->err;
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
    if (s->h.unlock) s->h.unlock(s->h.user);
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

void badge_script_timing(badge_script_t *s, uint32_t *call_us, uint32_t *screen_us)
{
    *call_us = s ? s->perf.call_us : 0;
    *screen_us = s ? s->perf.screen_us : 0;
}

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
    float ms = (float)(now_us(s) - t0) / 1000.0f;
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

void badge_script_shown(badge_script_t *s, uint32_t present_to_screen_us) { s->perf.screen_us = present_to_screen_us; }

bool badge_script_running(const badge_script_t *s) { return s->L != NULL; }
const char *badge_script_name(const badge_script_t *s) { return s->name; }
size_t badge_script_memory(const badge_script_t *s) { return s->L ? s->heap.used : 0; }

void badge_script_free(badge_script_t *s)
{
    if (!s) return;
    unload(s);
    event_t e;
    while (pop_event(s, &e)) ev_free(s, e.args);
    if (s->fb) {
        if (s->h.realloc) s->h.realloc(s->fb, 0);
        else free(s->fb);
    }
    if (s->h.realloc) s->h.realloc(s, 0);
    else free(s);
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
