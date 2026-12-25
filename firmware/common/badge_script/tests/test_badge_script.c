/* Host tests for badge_script: the API, the runtime, scenes, the limits and the sandbox. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "badge_script.h"
#include "badge_raster.h"
#include "kernel_abi.h"

static int fails, checks;
#define CHECK(cond, ...) do { checks++; if (!(cond)) { fails++; printf("FAIL %s:%d ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* The runtime for a test script: a system library that hands it over. */
#define RT "local rt = use 'rt' "

static uint32_t clock_ms;
static char logbuf[16384], sent[4096], errors[2048];
static int n_errors;
static uint32_t now(void *u) { (void)u; return clock_ms; }
static void lg(const char *l, void *u)
{
    (void)u;
    size_t used = strlen(logbuf);
    snprintf(logbuf + used, sizeof logbuf - used, "%s\n", l);
}
static bool send_refuses;
static bool sd(const char *n, const char *d, void *u)
{
    (void)u;
    if (send_refuses) return false;
    size_t l = strlen(sent);
    snprintf(sent + l, sizeof sent - l, "%s=%s;", n, d);
    return true;
}
static void er(const char *m, void *u) { (void)u; n_errors++; size_t l = strlen(errors); snprintf(errors + l, sizeof errors - l, "%s|", m); }
static char shown[128], released[16], sounded[1024], called[4096];
static int battery_pct = 73, calls_ok = 1, last_call_id;
static void sh(const char *t, int ms, uint32_t rgb, void *u) { (void)u; snprintf(shown, sizeof shown, "%s|%d|%06x", t ? t : "(none)", ms, (unsigned)rgb); }
static void rl(void *u) { (void)u; snprintf(released, sizeof released, "released"); }
static char sysbuf[1024];
static char *sy(const char *op, const char *args, void *u)
{
    (void)u;
    size_t l = strlen(sysbuf);
    snprintf(sysbuf + l, sizeof sysbuf - l, "%s%s;", op, args);
    return strdup("\"ok\"");
}
static bool so(const char *j, void *u) { (void)u; snprintf(sounded, sizeof sounded, "%s", j); return true; }
static int bt(void *u) { (void)u; return battery_pct; }
static int bright = -9;
static int br(int p, void *u) { (void)u; bright = p; return p >= 0 ? p : 64; }
static int ml(void *u) { (void)u; return 42; }
static bool ca(int id, const char *op, const char *a, void *u)
{
    (void)u;
    if (!calls_ok) return false;
    size_t l = strlen(called);
    snprintf(called + l, sizeof called - l, "%d:%s:%s;", id, op, a);
    last_call_id = id;
    return true;
}

/* gfx: the rectangles presented, the whole screen as last presented */
static int rects[16][4], n_rects, presents;
static uint16_t screen[360 * 360];
static void pr(const uint16_t *fb, const int (*r)[4], int n, void *u)
{
    (void)u;
    presents++;
    n_rects = n;
    memcpy(rects, r, sizeof(int[4]) * (size_t)(n < 16 ? n : 16));
    memcpy(screen, fb, sizeof screen);
}
static uint16_t px(int x, int y) { return screen[y * 360 + x]; }           /* frame buffer pixels */
static uint16_t sq(int x, int y) { return px(x + 60, y + 60); }           /* on the square canvas */
static int repainted(void) { long a = 0; for (int i = 0; i < n_rects; i++) a += (long)(rects[i][2] - rects[i][0]) * (rects[i][3] - rects[i][1]); return (int)a; }

/* Text: ASCII size/2 pixels a character, others size (CJK is full width); draws a 2 x size bar at
   each character, in the clip. */
static int text_calls;
static int tx(uint16_t *fb, const int clip[4], int x, int y, const char *t, uint32_t rgb, int size, void *u)
{
    (void)u;
    uint16_t c = (uint16_t)(((rgb >> 8) & 0xf800) | ((rgb >> 5) & 0x07e0) | ((rgb >> 3) & 0x001f));
    if (fb) text_calls++;
    int pen = 0;
    for (const unsigned char *p = (const unsigned char *)t; *p; p++) {
        if ((*p & 0xc0) == 0x80) continue;
        if (fb)
            for (int yy = y; yy < y + size; yy++)
                for (int xx = x + pen; xx < x + pen + 2; xx++)
                    if (xx >= clip[0] && xx < clip[2] && yy >= clip[1] && yy < clip[3]) fb[yy * 360 + xx] = c;
        pen += *p < 0x80 ? size / 2 : size;
    }
    return pen;
}
/* The font has no snowman and no 4-byte characters (emoji). */
static bool hs_(const char *t, int size, void *u)
{
    (void)u, (void)size;
    for (const unsigned char *p = (const unsigned char *)t; *p; p++) if (*p >= 0xf0) return false;
    return !strstr(t, "\xe2\x98\x83");
}
/* Host images: "red" (revision image_rev) fills its box red; anything else is not there yet. */
static uint32_t image_rev = 1;
static int image_radius = -1;
static uint32_t ig(const char *key, uint16_t *fb, const int clip[4], int x, int y, int w, int h, int radius, void *u)
{
    (void)u, (void)x, (void)y, (void)w, (void)h;
    image_radius = radius;
    if (strcmp(key, "red")) return 0;
    if (fb) for (int yy = clip[1]; yy < clip[3]; yy++) for (int xx = clip[0]; xx < clip[2]; xx++) fb[yy * 360 + xx] = 0xf800;
    return image_rev;
}
static bool trying;
static bool tr(void *u) { (void)u; return trying; }

static bool imu_ok = true;
static float imu_v[10] = {10.5f, -2, 30, 1, 2, 3, 0, 0.1f, 0.99f, 1};
static bool im(float v[10], void *u) { (void)u; memcpy(v, imu_v, sizeof imu_v); return imu_ok; }
static uint32_t us_extra, us_step;
static uint32_t nus(void *u) { (void)u; us_extra += us_step; return clock_ms * 1000u + us_extra; }

/* Libraries for use(): test ones, then badge_scripts/lib (the system UI release and app libraries). */
static int lib_loads;
static char *lb(const char *name, size_t *len, bool *system, void *u)
{
    (void)u;
    static const struct { const char *name, *src; bool system; } T[] = {
        {"rt", "local _, rt = ... return rt", true},
        {"peek", "local _, rt = ... return rt == nil", false},
        {"greet", "local M = {} function M.hi(x) return 'hi ' .. x end counter = (counter or 0) + 1 return M", false},
        {"plain", "plain_ran = true", false},
        {"loopa", "use 'loopb' return 1", false},
        {"loopb", "use 'loopa' return 2", false},
        {"broken", "this is not lua", false},
        {"fails", "error('lib failed')", false},
        {"spin", "while true do end", false},
        {"two", "local g = use 'greet' return {g = g}", false},
    };
    for (size_t i = 0; i < sizeof T / sizeof T[0]; i++)
        if (!strcmp(T[i].name, name)) {
            lib_loads++;
            *len = strlen(T[i].src);
            *system = T[i].system;
            return strdup(T[i].src);
        }
    static const char *const SYSTEM[] = KABI_SYSTEM_UI;          /* abi/kernel.toml, as the release */
    static const char *const APP[] = {"motion", NULL};
    bool ours = false;
    for (size_t i = 0; i < KABI_SYSTEM_UI_COUNT; i++) if (!strcmp(name, SYSTEM[i])) ours = *system = true;
    for (int i = 0; APP[i]; i++) if (!strcmp(name, APP[i])) ours = true;
    if (!ours) return NULL;
    char path[512];
    snprintf(path, sizeof path, "%s/%s.lua", LIB_DIR, name);
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    char *buf = malloc(64 * 1024);
    size_t n = fread(buf, 1, 64 * 1024 - 1, f);
    fclose(f);
    buf[n] = 0;
    *len = n;
    return buf;
}

/* store: one key in this fake; the real one is app_state.c (its own host test) */
static char store_k[40], store_v[64];
static int store_n = -1;
static int sg(const char *k, char *out, size_t cap, void *u)
{
    (void)u, (void)cap;
    if (store_n < 0 || strcmp(k, store_k)) return -1;
    memcpy(out, store_v, (size_t)store_n);
    return store_n;
}
static int ss(const char *k, const char *v, size_t n, void *u)
{
    (void)u;
    if (n > sizeof store_v) return 1;
    snprintf(store_k, sizeof store_k, "%s", k);
    store_n = v ? (int)n : -1;
    if (v) memcpy(store_v, v, n);
    return 0;
}

static void reset(void)
{
    logbuf[0] = sent[0] = errors[0] = shown[0] = released[0] = sounded[0] = called[0] = sysbuf[0] = 0;
    n_errors = presents = n_rects = text_calls = 0;
}

static void run(badge_script_t *s, uint32_t ms)
{
    for (uint32_t t = 0; t < ms; t += 10) {
        clock_ms += 10;
        badge_script_tick(s);
    }
}

static badge_script_host_t host(void)
{
    return (badge_script_host_t){.now_ms = now, .log = lg, .send = sd, .error = er, .show = sh, .release = rl,
        .sound = so, .battery = bt, .call = ca, .brightness = br, .mic_level = ml, .lib = lb, .present = pr,
        .text = tx, .has = hs_, .image = ig, .trial = tr, .now_us = nus, .imu = im, .frame_step_limit = BADGE_SCRIPT_FRAME_STEPS,
        .mem_limit = 256 * 1024, .step_limit = BADGE_SCRIPT_STEP_LIMIT};
}

/* ------------------------------------------------------------------ the runtime */
static void test_runtime(badge_script_t *s, badge_script_host_t h)
{
    reset();
    const char *e = badge_script_load(s, "hello", RT "print('hi', 1+1) rt.on('start', function() rt.send('started', {ok=true}) end)");
    CHECK(!e, "load: %s", e ? e : "");
    run(s, 20);
    CHECK(strstr(logbuf, "[hello] hi\t2\n"), "print: %s", logbuf);
    CHECK(strstr(sent, "started={\"ok\":true}"), "start event: %s", sent);

    /* The runtime is never a global: an app reaches it only through system libraries. */
    reset();
    e = badge_script_load(s, "globals",
        "local names = {'on', 'after', 'every', 'cancel', 'send', 'show', 'touch', 'say', 'ask', 'jarvis', 'clock', "
        "'remember', 'recall', 'fetch', 'tell', 'status', 'picture', 'command', 'draw', 'sys', '_call', '_hooks', 'targets'} "
        "local left = {} for _, n in ipairs(names) do if _G[n] ~= nil then left[#left + 1] = n end end "
        "for _, n in ipairs({'present', 'compose', 'release', 'roundrect', '_draws', '_pending', '_has'}) do "
        "  if gfx[n] ~= nil then left[#left + 1] = 'gfx.' .. n end end "
        "print('left', #left, table.concat(left, ' '), use 'peek')");
    CHECK(!e && strstr(logbuf, "left\t0\t\ttrue"), "no runtime globals; an app library gets no runtime: %s %s", e ? e : "", logbuf);
    e = badge_script_load(s, "touch", RT "local d, x, y = rt.touch()");
    CHECK(!e && badge_script_reads_touch(s), "rt.touch() claims the finger (%s)", e ? e : "");
    e = badge_script_load(s, "after", "x = 1");
    CHECK(!e && !badge_script_reads_touch(s), "the next script starts without it");

    /* sys: the shell's runtime only; the shell's chunk gets the runtime as its argument */
    reset();
    e = badge_script_load(s, "nosys", RT "print('sys', rt.sys)");
    CHECK(!e && strstr(logbuf, "sys\tnil"), "an app's runtime has no sys: %s", logbuf);
    {
        badge_script_host_t hs = h;
        hs.sys = sy;
        badge_script_t *shell = badge_script_new(&hs);
        reset();
        e = badge_script_load(shell, "shell", "local rt = ... print('shell', rt.sys('ping', 1, 'a'), type(rt.on))");
        CHECK(!e && strstr(logbuf, "shell\tok\tfunction") && strstr(sysbuf, "ping[1,\"a\"];"), "the shell: %s %s %s", e ? e : "", logbuf, sysbuf);
        badge_script_free(shell);
    }

    /* store: no store without the host's; keys checked here, binary values pass whole */
    reset();
    e = badge_script_load(s, "nostore", "local ok, why = store.set('a', 'b') "
        "assert(store.get('a') == nil and ok == false and why == 'unavailable') print('nostore ok')");
    CHECK(!e && strstr(logbuf, "nostore ok"), "no store hooks: get nil, set false: %s %s", e ? e : "", errors);
    {
        badge_script_host_t hs = h;
        hs.store_get = sg, hs.store_set = ss;
        badge_script_t *st = badge_script_new(&hs);
        reset();
        e = badge_script_load(st, "store", "assert(store.set('game.v1', 'a\\0b')) assert(store.get('game.v1') == 'a\\0b') "
            "assert(store.get('other') == nil) assert(store.set('game.v1', nil)) assert(store.get('game.v1') == nil) "
            "local ok, why = store.set('big', string.rep('x', 100)) assert(not ok and why == 'full') "
            "for _, k in ipairs({'', string.rep('k', 33), 'a b', 'ü'}) do assert(not pcall(store.get, k)) end "
            "assert(pcall(store.get, string.rep('k', 32))) "
            "assert(not pcall(store.set, 'n', 5)) assert(not pcall(store.set, 'n', {})) print('store ok')");
        CHECK(!e && strstr(logbuf, "store ok"), "store get/set through the host: %s %s", e ? e : "", errors);
        badge_script_free(st);
    }

    /* syntax and top-level errors: nothing runs */
    reset();
    e = badge_script_load(s, "bad", "this is not lua");
    CHECK(e && (strstr(e, "syntax error") || strstr(e, "expected")), "syntax: %s", e ? e : "(none)");
    CHECK(!badge_script_running(s), "not running after a syntax error");
    e = badge_script_load(s, "boom", "error('nope')");
    CHECK(e && strstr(e, "nope"), "top-level error: %s", e ? e : "");
    e = badge_script_load(s, "large turn", "local n=0 for i=1,2000000 do n=n+i end assert(n==2000001000000 and perf().instructions>200)");
    CHECK(!e, "bounded computation completes: %s", e ? e : "");

    /* an endless loop is stopped, also through pcall / xpcall / coroutines */
    const char *loops[] = {
        "while true do end",
        "while true do pcall(function() while true do end end) end",
        "while true do xpcall(function() while true do end end, function(m) return m end) end",
        "while true do coroutine.resume(coroutine.create(function() while true do end end)) end",
    };
    for (int i = 0; i < 4; i++) {
        reset();
        e = badge_script_load(s, "loop", loops[i]);
        CHECK(e && strstr(e, "too long"), "loop %d: %s", i, e ? e : "(none)");
    }
    reset();
    e = badge_script_load(s, "slow", RT "n = 0 rt.on('phase', function(p) n = n + 1 if p == 'spin' then while true do end end rt.send('phase', {p, n}) end)");
    badge_script_event(s, "phase", "[\"spin\"]");
    badge_script_event(s, "phase", "[\"idle\"]");
    run(s, 10);
    CHECK(!e && n_errors == 1 && strstr(errors, "on phase") && strstr(errors, "too long"), "handler loop: %s", errors);
    CHECK(strstr(sent, "phase=[\"idle\",2]"), "next event still runs: %s", sent);

    /* memory */
    reset();
    e = badge_script_load(s, "mem", "local t = {} for i = 1, 1e7 do t[i] = ('x'):rep(100) .. i end");
    CHECK(e && strstr(e, "memory"), "memory bomb: %s", e ? e : "(none)");
    e = badge_script_load(s, "mem2", "local s = ('x'):rep(10 * 1024 * 1024)");
    CHECK(e && strstr(e, "memory"), "huge string: %s", e ? e : "(none)");
    e = badge_script_load(s, "memback", "big = ('x'):rep(100 * 1024) print('fits')");
    CHECK(!e && strstr(logbuf, "fits"), "100 KB fits again: %s", e ? e : logbuf);

    /* sandbox */
    reset();
    e = badge_script_load(s, "sb", RT
        "rt.send('sb', {io = io == nil, os = os == nil, load = load == nil, require = require == nil, "
        "dofile = dofile == nil, debug = debug == nil, package = package == nil, dump = string.dump == nil, "
        "gc = collectgarbage == nil, math = math.floor(2.5), utf8 = utf8.len('héllo'), fmt = ('%05.1f'):format(3.14159)})");
    CHECK(!e && strstr(sent, "\"io\":true") && strstr(sent, "\"os\":true") && strstr(sent, "\"load\":true") &&
          strstr(sent, "\"require\":true") && strstr(sent, "\"debug\":true") && strstr(sent, "\"package\":true") &&
          strstr(sent, "\"dump\":true") && strstr(sent, "\"gc\":true") && strstr(sent, "\"math\":2") &&
          strstr(sent, "\"utf8\":5") && strstr(sent, "003.1"), "sandbox: %s", sent);
    e = badge_script_load(s, "bc", "\x1bLua\x54\x00");
    CHECK(e && strstr(e, "binary"), "bytecode refused: %s", e ? e : "(none)");

    /* timers */
    reset();
    e = badge_script_load(s, "t", RT "n = 0 id = rt.every(100, function() n = n + 1 if n == 3 then rt.cancel(id) rt.send('every', n) end end) "
                                  "rt.after(250, function() rt.send('after', now()) end)");
    uint32_t t0 = clock_ms;
    run(s, 1000);
    char want[64];
    snprintf(want, sizeof want, "after=%u;", (unsigned)(t0 + 250));
    CHECK(!e && strstr(sent, "every=3;") && strstr(sent, want) && !strstr(sent, "every=4"), "timers: %s (want %s)", sent, want);
    reset();
    e = badge_script_load(s, "tf", RT "n = 0 rt.every(50, function() n = n + 1 rt.send('n', n) error('boom') end) "
                                   "rt.every(50, function() if n > 0 then rt.send('other', 1) end end)");
    run(s, 500);
    CHECK(!e && n_errors == 1 && strstr(sent, "n=1;") && !strstr(sent, "n=2;") && strstr(sent, "other=1;"),
          "a failing every() stops, once, the others go on: %d %s", n_errors, sent);
    reset();
    e = badge_script_load(s, "far", RT "rt.after(1e12, function() rt.send('fired', 1) end)");
    run(s, 200);
    CHECK(!e && !strstr(sent, "fired"), "a delay too long for the clock is clamped: %s", sent);

    /* events with JSON arguments */
    reset();
    e = badge_script_load(s, "ev", RT "rt.on('message', function(d) rt.send('echo', {n = d.n * 2, list = d.list, name = d.who.name}) end) "
                                   "rt.on('text', function(k, t) rt.send('text', k .. ':' .. t) end)");
    badge_script_event(s, "message", "[{\"n\": 21, \"list\": [1, 2, 3], \"who\": {\"name\": \"Jarvis\"}}]");
    badge_script_event(s, "text", "[\"reply\", \"hello\"]");
    run(s, 10);
    CHECK(!e && strstr(sent, "\"n\":42") && strstr(sent, "\"list\":[1,2,3]") && strstr(sent, "\"name\":\"Jarvis\"") &&
          strstr(sent, "text=\"reply:hello\""), "events: %s", sent);

    /* frames pause after one returns false and resume on the next other callback */
    reset();
    e = badge_script_load(s, "idle", RT "n=0 rt.on('frame',function() n=n+1 if n>=3 then return false end end) "
                                    "rt.on('message',function() print('frames', n) end)");
    for (int i = 0; i < 6; i++) badge_script_frame(s);
    badge_script_event(s, "message", "[1]"); badge_script_tick(s);
    for (int i = 0; i < 4; i++) badge_script_frame(s);
    badge_script_event(s, "message", "[2]"); badge_script_tick(s);
    CHECK(!e && strstr(logbuf, "frames\t3\n") && strstr(logbuf, "frames\t4\n"), "frames pause and resume: %s", logbuf);
    reset();
    e = badge_script_load(s, "badframe", RT "local k = 0 rt.on('frame', function() k = k + 1 if k > 3 then return end oops() end)");
    for (int i = 0; i < 6; i++) { clock_ms += 16; badge_script_frame(s); }
    CHECK(!e && n_errors == 1, "a frame failing again and again: reported once (%d)", n_errors);

    /* show: the script's line, taken back when it goes */
    reset();
    e = badge_script_load(s, "show", RT "rt.show('Hi \\xff', 2000, 'cyan')");
    CHECK(!e && !strcmp(shown, "Hi ?|2000|64d2ff"), "show: %s %s", e ? e : "", shown);
    badge_script_load(s, "other", "x = 1");
    CHECK(!strncmp(shown, "(none)", 6), "taken back on reload: %s", shown);
    e = badge_script_load(s, "badcolor", RT "rt.show('x', 100, 'mauve')");
    CHECK(e && strstr(e, "colour"), "bad show colour: %s", e ? e : "");

    /* too large */
    char *big = malloc(BADGE_SCRIPT_MAX_CODE + 10);
    memset(big, ' ', BADGE_SCRIPT_MAX_CODE + 9);
    big[BADGE_SCRIPT_MAX_CODE + 9] = 0;
    e = badge_script_load(s, "big", big);
    CHECK(e && strstr(e, "too large"), "too large: %s", e ? e : "");
    free(big);

    /* the event queue holds 16; input keeps its own reserved room */
    reset();
    badge_script_load(s, "q", RT "n = 0 rt.on('phase', function() n = n + 1 end) rt.on('link', function() rt.send('n', n) end)");
    for (int i = 0; i < 30; i++) badge_script_event(s, "phase", "[\"x\"]");
    run(s, 10);
    badge_script_event(s, "link", "[\"online\", \"\"]");
    run(s, 10);
    CHECK(strstr(sent, "n=15;"), "queue cap (16 incl. start): %s", sent);
    reset();
    badge_script_load(s, "tap queue", RT "rt.on('touch',function(k,x,y) print(k..' '..x..' '..y) end)");
    for (int i = 0; i < 16; i++) badge_script_event(s, "phase", NULL);
    CHECK(badge_script_tap(s, true, 80, 120), "reserve app tap behind messages");
    run(s, 10);
    CHECK(strstr(logbuf, "double_tap 80 120"), "queued app tap reaches Lua with position");
    reset();
    badge_script_load(s, "burst", RT
        "local n=0 rt.on('finger',function(k) if k=='up' then n=n+1 end end) "
        "rt.on('key',function(k) if k=='up' then print('received '..n) end end)");
    for (int i = 0; i < 16; i++) badge_script_event(s, "phase", NULL);
    CHECK(!badge_script_event(s, "app", NULL), "full message queue asks sender to retry");
    badge_script_key(s, true, 0);
    for (int i = 0; i < 7; i++) { badge_script_finger(s, 1, 40, 80); badge_script_finger(s, 0, 40, 80); }
    badge_script_key(s, false, 50);
    run(s, 10);
    CHECK(strstr(logbuf, "received 7"), "seven taps and the key release survive a full queue");
    reset();
    badge_script_load(s, "input", RT
        "local peak=0 rt.on('finger',function(k,x,y) peak=math.max(peak,y) "
        "if k~='move' then print(k..y..'/'..peak) end end)");
    badge_script_finger(s, 1, 0, 0);
    for (int i = 0; i < 96; i++) badge_script_finger(s, 2, i % 2, i);
    badge_script_finger(s, 0, 0, 0);
    run(s, 10);
    CHECK(badge_script_input_losses(s) > 0 && strstr(logbuf, "cancel") && !strstr(logbuf, "up"), "overflow cancels instead of tapping: %s", logbuf);

    /* patterns and nested C calls are bounded */
    reset();
    e = badge_script_load(s, "pat", "local s = ('a'):rep(3000) return s:find('.-.-.-.-b')");
    CHECK(e && strstr(e, "too long") && strstr(e, "pattern"), "pattern stopped: %s", e ? e : "(none)");
    e = badge_script_load(s, "cs", RT "local function f(n) local ok, m = pcall(f, n + 1) return ok and m or n end "
                                   "local d = f(1) local function h(x) return (string.gsub('a', 'a', h)) end "
                                   "local ok, m = pcall(h, 1) rt.send('cs', {ok = ok, m = tostring(m):match('stack overflow') ~= nil})");
    CHECK(!e && strstr(sent, "\"ok\":false") && strstr(sent, "\"m\":true"), "C stack: %s %s", e ? e : "", sent);

    /* send: what JSON cannot hold becomes null, valid UTF-8, a size cap, a rate */
    reset();
    e = badge_script_load(s, "js", RT "local t = {} local c = t for i = 1, 20 do c.x = {} c = c.x end "
                                   "local cyc = {} cyc.me = cyc rt.send('deep', t) rt.send('cyc', cyc) "
                                   "rt.send('utf', '\\xff\\xfeok \\xe4\\xbd\\xa0') rt.send('big', ('x'):rep(20000))");
    CHECK(e && strstr(e, "too large") && strstr(sent, "deep={\"x\":{\"x\":{\"x\":{\"x\":{\"x\":{\"x\":{\"x\":{\"x\":null}}}}}}}}") &&
          strstr(sent, "cyc={\"me\":{\"me\":") && strstr(sent, "utf=\"??ok \xe4\xbd\xa0\""), "json: %s %s", e ? e : "", sent);
    reset();
    e = badge_script_load(s, "rate", RT "local n = 0 for i = 1, 30 do if rt.send('r', i) then n = n + 1 end end "
                                     "rt.after(1000, function() local m = 0 for i = 1, 30 do if rt.send('s', i) then m = m + 1 end end "
                                     "print('rate', n, m) end)");
    run(s, 1010);
    CHECK(!e && strstr(logbuf, "rate\t20\t10"), "rate: %s", logbuf);

    /* sound, the battery, brightness, the microphone */
    reset();
    e = badge_script_load(s, "snd", "print(tone(440, 200), battery(), mic_level()) melody({{523, 100}, {0, 50}, {659, 100, 30}}) brightness(150)");
    CHECK(!e && strstr(logbuf, "true\t73\t42") && !strcmp(sounded, "[[523,100,60],[0,50,60],[659,100,30]]") && bright == 100,
          "sound: %s / %s", logbuf, sounded);
    badge_script_load(s, NULL, "");
    CHECK(bright == -1, "brightness given back: %d", bright);
    e = badge_script_load(s, "dim", "brightness(2)");
    CHECK(!e && bright == 2, "a low brightness passes through (the embedder keeps a floor): %d", bright);
    badge_script_load(s, NULL, "");
    reset();
    e = badge_script_load(s, "read", "print('level', brightness(), brightness(30))");
    CHECK(!e && strstr(logbuf, "level\t64\t30"), "brightness() returns the level shown now: %s", logbuf);
    badge_script_load(s, NULL, "");

    /* requests to Jarvis: the services, answers, errors, timeouts, 8 waiting */
    reset();
    e = badge_script_load(s, "calls", RT
        "rt.say('hello') rt.ask('why?', function(a, err) rt.send('asked', {a = a, err = err}) end) "
        "rt.jarvis('time_now', {}, function(r) rt.send('tool', r) end) "
        "rt.clock(function(t, err) rt.send('clock', {t = t, err = err}) end) rt.remember('k', {1, 2}) "
        "rt.recall('k', function(v) rt.send('recall', v) end) rt.picture('https://x/y.png', function() end)");
    CHECK(!e && strstr(called, ":say:{\"text\":\"hello\"}") && strstr(called, ":ask:{\"prompt\":\"why?\"}") &&
          strstr(called, "\"name\":\"time_now\"") && strstr(called, ":clock:") && strstr(called, "\"value\":[1,2]") &&
          strstr(called, ":recall:{\"key\":\"k\"}") && strstr(called, ":picture:{\"source\":\"https://x/y.png\"}"),
          "calls: %s %s", e ? e : "", called);
    int first = last_call_id - 6;
    badge_script_reply(s, first + 1, true, "\"because\"");
    badge_script_reply(s, first + 2, true, "{\"ok\":true,\"result\":{\"mood\":\"happy\"}}");
    badge_script_reply(s, first + 5, true, "[1,2]");
    badge_script_reply(s, 9999, true, "1");
    run(s, 10);
    CHECK(strstr(sent, "asked={\"a\":\"because\"}") && strstr(sent, "\"mood\":\"happy\"") && strstr(sent, "recall=[1,2]"), "answers: %s", sent);
    run(s, 61000);
    CHECK(strstr(sent, "clock={\"err\":\"timeout\"}"), "timeout after a minute: %s", sent);
    reset();
    e = badge_script_load(s, "many", RT "local n = 0 for i = 1, 12 do if rt.ask('q', function() end) then n = n + 1 end end print('waiting', n)");
    CHECK(!e && strstr(logbuf, "waiting\t8"), "8 at most: %s", logbuf);
    reset();
    calls_ok = 0;
    e = badge_script_load(s, "off", RT "print('sent', rt.say('x'))");
    calls_ok = 1;
    CHECK(!e && strstr(logbuf, "sent\tfalse"), "offline: %s", logbuf);

    /* commands: tools for Jarvis, run when Jarvis calls them */
    reset();
    e = badge_script_load(s, "cmd", RT
        "rt.command('pomodoro', 'Start a 25 minute focus timer', function(d) return {started = true, note = d} end) "
        "rt.command('fail', 'Always fails', function() error('broken on purpose') end)");
    CHECK(!e && strstr(called, "\"name\":\"pomodoro\"") && strstr(called, "Start a 25 minute focus timer"), "commands sent: %s", called);
    reset();
    badge_script_event(s, "link", "[\"online\",\"\"]");
    badge_script_event(s, "_invoke", "[77,\"pomodoro\",\"until lunch\"]");
    badge_script_event(s, "_invoke", "[78,\"fail\",null]");
    badge_script_event(s, "_invoke", "[79,\"nothing\",null]");
    run(s, 10);
    CHECK(strstr(called, ":commands:") && strstr(called, "\"id\":77") && strstr(called, "\"note\":\"until lunch\"") &&
          strstr(called, "broken on purpose") && strstr(called, "no such command: nothing"), "invoked: %s", called);
    e = badge_script_load(s, "toomany", RT "for i = 1, 9 do rt.command('c' .. i, 'x', function() end) end");
    CHECK(e && strstr(e, "8 commands"), "8 at most: %s", e ? e : "");

    /* use(): libraries kept on the badge */
    reset();
    lib_loads = 0;
    e = badge_script_load(s, "uses", "local g = use 'greet' local again = use 'greet' local t = use 'two' "
                                     "print(g.hi('you'), again == g, t.g == g, counter, use 'plain', plain_ran)");
    CHECK(!e && strstr(logbuf, "hi you\ttrue\ttrue\t1\ttrue\ttrue\n") && lib_loads == 3, "use: %s %s %d", e ? e : "", logbuf, lib_loads);
    e = badge_script_load(s, "nolib", "use 'nothing'");
    CHECK(e && strstr(e, "no library nothing"), "a missing library: %s", e ? e : "");
    e = badge_script_load(s, "badname", "use '../x'");
    CHECK(e && strstr(e, "library name"), "a bad name: %s", e ? e : "");
    e = badge_script_load(s, "cycle", "use 'loopa'");
    CHECK(e && strstr(e, "uses itself"), "a cycle is an error: %s", e ? e : "");
    e = badge_script_load(s, "broken", "use 'broken'");
    CHECK(e && strstr(e, "lib:broken:1"), "a library's syntax error names it: %s", e ? e : "");
    e = badge_script_load(s, "spin", "pcall(use, 'spin')");
    CHECK(e && strstr(e, "too long"), "a library that loops cannot be caught: %s", e ? e : "");

    /* the IMU */
    reset();
    e = badge_script_load(s, "imu", "local p, r, y, gx, gy, gz, ax, ay, az, still = imu() print(p, y, gz, az, still)");
    imu_ok = false;
    badge_script_load(s, "noimu", "print('no imu', imu())");
    imu_ok = true;
    CHECK(!e && strstr(logbuf, "10.5\t30.0\t3.0\t0.99000000953674\ttrue") && strstr(logbuf, "no imu\tnil"), "imu(): %s", logbuf);
}

/* ------------------------------------------------------------------ scenes */
static void test_scene(badge_script_t *s)
{
    /* The first scene repaints everything (the ring around the square takes the background too). */
    reset();
    const char *e = badge_script_load(s, "scene", RT
        "local n = {{'rect', 10, 20, 30, 10, '#ff0000'}, {'text', 100, 100, 'ab', '#00ff00', 20}, "
        "           {'circle', 200, 50, 10, '#0000ff', true}} "
        "local function show(bg) return gfx.scene(n, bg) end "
        "print('first', show('#202020')) "
        "rt.on('message', function(m) "
        "  if m == 'same' then print('same', show('#202020')) "
        "  elseif m == 'text' then n[2] = {'text', 100, 100, 'ac', '#00ff00', 20} print('text', show('#202020')) "
        "  elseif m == 'move' then n[1] = {'rect', 12, 20, 30, 10, '#ff0000'} print('move', show('#202020')) "
        "  elseif m == 'drop' then table.remove(n, 3) print('drop', show('#202020')) "
        "  elseif m == 'order' then n[1], n[2] = n[2], n[1] print('order', show('#202020')) "
        "  elseif m == 'bg' then print('bg', show('#000000')) end end)");
    CHECK(!e && presents == 1 && n_rects == 1 && repainted() == 360 * 360 && strstr(logbuf, "first\t1\t129600"),
          "the first scene: everything: %s %d %d %s", e ? e : "", presents, repainted(), logbuf);
    CHECK(px(0, 0) == 0x2104 && sq(10, 20) == 0xf800 && sq(39, 29) == 0xf800 && sq(40, 20) == 0x2104 && sq(100, 100) == 0x07e0 &&
          sq(200, 50) == 0x001f, "drawn: ring %04x rect %04x text %04x circle %04x", px(0, 0), sq(10, 20), sq(100, 100), sq(200, 50));
    presents = 0;
    badge_script_event(s, "message", "[\"same\"]");
    run(s, 10);
    CHECK(presents == 0 && strstr(logbuf, "same\t0\t0"), "an unchanged scene repaints nothing: %d %s", presents, logbuf);
    /* One text changes: only its box, the rest untouched. */
    badge_script_event(s, "message", "[\"text\"]");
    run(s, 10);
    CHECK(presents == 1 && n_rects == 1 && rects[0][0] == 156 && rects[0][1] == 160 && rects[0][2] == 184 &&
          sq(110, 100) == 0x07e0 && sq(10, 20) == 0xf800, "a changed text repaints its box: [%d %d %d %d]",
          rects[0][0], rects[0][1], rects[0][2], rects[0][3]);
    /* A rect moves 2 px: its old and new boxes (one rectangle), and the old pixels are gone. */
    badge_script_event(s, "message", "[\"move\"]");
    run(s, 10);
    CHECK(n_rects == 1 && rects[0][0] == 70 && rects[0][2] == 102 && sq(10, 20) == 0x2104 && sq(12, 20) == 0xf800,
          "moved: old and new boxes: [%d %d %d %d] %04x", rects[0][0], rects[0][1], rects[0][2], rects[0][3], sq(10, 20));
    /* A node removed: its box is cleared to the background. */
    badge_script_event(s, "message", "[\"drop\"]");
    run(s, 10);
    CHECK(n_rects == 1 && sq(200, 50) == 0x2104 && sq(12, 20) == 0xf800, "removed: cleared %04x", sq(200, 50));
    /* Two nodes swap places in the drawing order: both repaint (what is on top changed). */
    badge_script_event(s, "message", "[\"order\"]");
    run(s, 10);
    CHECK(n_rects >= 1 && strstr(logbuf, "order\t"), "reordered: repainted %d", n_rects);
    badge_script_event(s, "message", "[\"bg\"]");
    run(s, 10);
    CHECK(repainted() == 360 * 360 && px(0, 0) == 0, "a new background repaints everything: %d", repainted());

    /* A square that paints its own background (all four corners one colour) continues to the screen's
       edge: the ring takes that colour, and goes back to the scene's when the square stops. */
    reset();
    e = badge_script_load(s, "rim", RT
        "local n = {{'rect', 0, 0, 240, 240, '#000000'}, {'circle', 120, 120, 20, '#00ff00', true}} gfx.scene(n, '#202020') "
        "rt.on('message', function(m) if m == 'blink' then n[2][5] = '#0000ff' gfx.scene(n, '#202020') "
        "  else n[1] = {'rect', 0, 0, 240, 200, '#000000'} gfx.scene(n, '#202020') end end)");
    CHECK(!e && px(0, 0) == 0 && px(359, 180) == 0 && px(180, 20) == 0 && sq(120, 120) == 0x07e0,
          "the ring follows the square's background: %s %04x %04x", e ? e : "", px(0, 0), px(180, 20));
    presents = 0;
    badge_script_event(s, "message", "[\"blink\"]");
    run(s, 10);
    CHECK(presents == 1 && repainted() < 240 * 240 && px(0, 0) == 0, "an unchanged ring is not repainted: %d", repainted());
    badge_script_event(s, "message", "[\"short\"]");
    run(s, 10);
    CHECK(px(0, 0) == 0x2104 && px(180, 20) == 0x2104 && sq(10, 10) == 0, "corners disagree: the scene's ring: %04x", px(0, 0));

    /* Far-apart changes are separate rectangles, not one box spanning both. */
    reset();
    e = badge_script_load(s, "apart", RT
        "local n = {{'rect', 0, 0, 10, 10, 'red'}, {'rect', 230, 230, 10, 10, 'red'}} gfx.scene(n) "
        "n[1][6], n[2][6] = 'green', 'green' gfx.scene(n)");
    CHECK(!e && n_rects == 2 && repainted() == 200, "two small changes: two rectangles (%d, %d px)", n_rects, repainted());

    /* Canvas nodes: the app's own drawing, clipped to its box, repainted when rev changes. */
    reset();
    e = badge_script_load(s, "canvas", RT
        "local runs, rev = 0, 1 "
        "local function draw(w, h) runs = runs + 1 gfx.clear('#ffffff') gfx.rect(-50, -50, 500, 500, '#ff0000') "
        "  gfx.text(0, 0, 'hi', '#0000ff', 16) end "
        "local function scene() return gfx.scene({{'canvas', 20, 30, 40, 20, draw, rev}, {'rect', 0, 100, 10, 10, 'green'}}) end "
        "scene() print('runs', runs) scene() print('runs', runs) rev = 2 scene() print('runs', runs) "
        "local ok, err = pcall(gfx.rect, 0, 0, 1, 1, 'red') print('outside', ok, err)");
    CHECK(!e && strstr(logbuf, "runs\t1\n[canvas] runs\t1\n[canvas] runs\t2\n"), "canvas repaints when rev changes: %s %s", e ? e : "", logbuf);
    CHECK(sq(25, 35) == 0xf800 && sq(19, 35) == 0 && sq(60, 35) == 0 && sq(25, 29) == 0 && sq(20, 30) == 0x001f,
          "canvas clipped to its box: %04x %04x %04x", sq(25, 35), sq(19, 35), sq(60, 35));
    CHECK(strstr(logbuf, "outside\tfalse") && strstr(logbuf, "canvas node"), "drawing outside a canvas is an error: %s", logbuf);
    /* Something drawn over a canvas repaints the canvas under it, inside the dirty rectangle only. */
    reset();
    e = badge_script_load(s, "over", RT
        "local runs = 0 local function draw() runs = runs + 1 gfx.clear('#ffffff') end "
        "local n = {{'canvas', 0, 0, 100, 100, draw, 1}} gfx.scene(n) "
        "n[2] = {'rect', 10, 10, 5, 5, 'red'} gfx.scene(n) n[2] = nil gfx.scene(n) print('runs', runs)");
    CHECK(!e && strstr(logbuf, "runs\t3") && sq(12, 12) == 0xffff && repainted() == 25, "repainted under a removed node: %s %d", logbuf, repainted());

    /* gfx.poly: solid inside, a half-covered edge pixel blended, and pieces filled as one shape (n):
       two strips meeting inside a pixel row leave no seam there. */
    reset();
    e = badge_script_load(s, "poly", RT
        "local function draw() gfx.clear('#000000') gfx.poly({10, 10, 30.5, 10, 30.5, 30, 10, 30}, '#ffffff') "
        "  gfx.poly({40, 40, 60, 40, 60, 50.5, 40, 50.5,  40, 50.5, 60, 50.5, 60, 60, 40, 60}, '#ffffff', 4) end "
        "gfx.scene({{'canvas', 0, 0, 100, 100, draw, 1}}) "
        "print('bad', pcall(gfx.poly, {1, 2}, 'red'))");
    {
        uint16_t edge = sq(30, 20), seam = sq(50, 50);
        CHECK(!e && sq(20, 20) == 0xffff && sq(31, 20) == 0 && edge != 0 && edge != 0xffff && seam == 0xffff,
              "gfx.poly: inside %04x, half edge %04x, seam %04x: %s", sq(20, 20), edge, seam, e ? e : "");
    }

    /* The poly scene node: a filled shape in a scene, its edges smooth, its points not rounded. */
    reset();
    e = badge_script_load(s, "polynode", "gfx.scene({{'poly', {10, 10, 30.5, 10, 30.5, 30, 10, 30}, '#ffffff'}})");
    CHECK(!e && sq(20, 20) == 0xffff && sq(30, 20) != 0 && sq(30, 20) != 0xffff && sq(31, 20) == 0,
          "poly node: inside %04x, half edge %04x: %s", sq(20, 20), sq(30, 20), e ? e : "");

    /* Clipping: text and shapes never paint outside the dirty rectangle (a neighbour keeps its pixels). */
    reset();
    e = badge_script_load(s, "clip", RT
        "local n = {{'text', 0, 0, 'WWWW', '#ffffff', 20}, {'rect', 30, 0, 4, 4, '#ff0000'}} gfx.scene(n) "
        "n[2] = {'rect', 30, 0, 4, 4, '#00ff00'} gfx.scene(n)");
    CHECK(!e && sq(30, 0) == 0x07e0 && sq(20, 10) == 0xffff, "the neighbour's pixels stay: %04x %04x", sq(30, 0), sq(20, 10));

    /* Full screen canvas: coordinates from the screen's corner. */
    reset();
    e = badge_script_load(s, "round", "gfx.canvas(360) gfx.scene({{'rect', 0, 0, 2, 2, '#ff0000'}, {'rect', 358, 358, 2, 2, '#00ff00'}})");
    CHECK(!e && px(0, 0) == 0xf800 && px(359, 359) == 0x07e0, "gfx.canvas(360): %04x %04x", px(0, 0), px(359, 359));
    e = badge_script_load(s, "badcanvas", "gfx.canvas(300)");
    CHECK(e && strstr(e, "360"), "a canvas is 360 or 240: %s", e ? e : "");

    /* Every kind; fractions floored; bad nodes named. */
    reset();
    e = badge_script_load(s, "kinds",
        "gfx.scene({{'rect', 10.7, 20.2, 3.5, 2.9, '#ff0000'}, {'rect', 50, 50, 20, 20, '#ffffff', 6}, "
        "{'arc', 120, 120, 40, 0, 90, '#00ff00', 6}, {'line', 0, 200, 100, 200, '#0000ff', 3}, "
        "{'path', {0, 230, 50, 230, 50, 239}, '#ffff00', 2}, {'pixels', 200, 0, 2, 1, '\\0\\248\\224\\7'}, "
        "{'indexed', 200, 10, 2, 1, '\\0\\1', '\\0\\248\\224\\7'}})");
    CHECK(!e && sq(10, 20) == 0xf800 && sq(13, 20) == 0 && sq(50, 50) == 0 && sq(60, 60) == 0xffff && sq(158, 125) == 0x07e0 &&
          sq(50, 200) == 0x001f && sq(25, 230) == 0xffe0 && sq(200, 0) == 0xf800 && sq(201, 0) == 0x07e0 && sq(201, 10) == 0x07e0,
          "kinds: %s rect %04x/%04x rounded %04x arc %04x line %04x path %04x pixels %04x %04x", e ? e : "", sq(10, 20), sq(13, 20),
          sq(50, 50), sq(158, 125), sq(50, 200), sq(25, 230), sq(200, 0), sq(201, 0));
    static const char *const BAD[][2] = {
        {"gfx.scene({{'star', 1, 2}})", "scene node 1: kind is rect"},
        {"gfx.scene({{'rect', 1, 2, 3, 4, 'mauve'}})", "scene node 1 (rect): field 6"},
        {"gfx.scene({{'rect', 1, 2, 3, 'x', 'red'}})", "scene node 1 (rect): h is a number"},
        {"gfx.scene({{'text', 0, 0, 'a', 'red', 16, 'up'}})", "align is left"},
        {"gfx.scene({{'canvas', 0, 0, 1, 1, 5}})", "draw is a function"},
        {"gfx.scene({{'path', {1, 2}, 'red'}})", "2 or more"},
        {"gfx.scene({{'rect', 0, 0, 1, 1, 'red'}, 7})", "scene node 2 is a table"},
    };
    for (size_t i = 0; i < sizeof BAD / sizeof BAD[0]; i++) {
        e = badge_script_load(s, "bad", BAD[i][0]);
        CHECK(e && strstr(e, BAD[i][1]), "%s: %s", BAD[i][0], e ? e : "(none)");
    }

    /* measure: width, and whether the font has every letter; decode64 */
    reset();
    e = badge_script_load(s, "measure", "local a, b = gfx.measure('TEST', 120) local c = gfx.measure('x', 999) local d, f = gfx.measure('\\xe2\\x98\\x83') "
                                        "print('m', a, b, c, d, f) "
                                        "print('d', gfx.decode64('aGk=') == 'hi', #gfx.decode64('AAAA'))");
    CHECK(!e && strstr(logbuf, "m\t240\ttrue\t100\t16\tfalse") && strstr(logbuf, "d\ttrue\t3"), "measure: %s %s", e ? e : "", logbuf);

    /* Host images: drawn by the host, repainted when their revision changes. */
    reset();
    e = badge_script_load(s, "images", RT
        "local n = {{'image', 10, 10, 20, 20, 'red'}, {'image', 50, 10, 20, 20, 'later'}} print('a', gfx.scene(n)) "
        "print('b', gfx.scene(n)) rt.on('message', function() print('c', gfx.scene(n)) end)");
    CHECK(!e && sq(15, 15) == 0xf800 && sq(55, 15) == 0 && strstr(logbuf, "b\t0\t0"), "an image draws; one not there draws nothing: %s %s", e ? e : "", logbuf);
    image_rev = 2;
    badge_script_event(s, "message", "[1]");
    run(s, 10);
    CHECK(strstr(logbuf, "c\t1\t400"), "a new revision repaints it: %s", logbuf);
    /* An image's radius reaches the host (it shows the picture in that shape), and the shared corner edge
       is raster_rect's: outside 0, inside 32, an edge pixel between. */
    reset();
    e = badge_script_load(s, "round", RT "gfx.scene({{'image', 10, 10, 58, 58, 'red', 12}})");
    CHECK(!e && image_radius == 12, "an image's radius: %d %s", image_radius, e ? e : "");
    CHECK(raster_round_cover(0, 0, 58, 58, 12) == 0 && raster_round_cover(29, 29, 58, 58, 12) == 32 &&
          raster_round_cover(3, 4, 58, 58, 12) == 32 && raster_round_cover(2, 4, 58, 58, 12) > 0 &&
          raster_round_cover(2, 4, 58, 58, 12) < 32 && raster_round_cover(57, 57, 58, 58, 0) == 32,
          "round cover: %u %u", raster_round_cover(0, 0, 58, 58, 12), raster_round_cover(2, 4, 58, 58, 12));

    /* The screen is given back when a script that presented goes. */
    reset();
    badge_script_load(s, "shown", "gfx.scene({{'rect', 0, 0, 1, 1, 'red'}})");
    badge_script_load(s, NULL, "");
    CHECK(!strcmp(released, "released"), "released when it goes: %s", released);

    /* A scene's work counts against the call's graphics budget. */
    reset();
    e = badge_script_load(s, "heavy", RT "rt.on('message', function() for i = 1, 40 do gfx.scene(nil) gfx.scene({{'rect', 0, 0, 240, 240, i}}) end end)");
    badge_script_event(s, "message", "[1]");
    run(s, 10);
    CHECK(!e && strstr(errors, "graphics work limit"), "graphics budget: %s", errors);
}

/* ------------------------------------------------------------------ frames and preview */
static void test_frames(badge_script_t *s, badge_script_host_t h)
{
    reset();
    clock_ms = 100000;
    const char *e = badge_script_load(s, "frames", RT
        "rt.on('frame', function(dt, n) local d, x, y = rt.touch() print('f', n, dt, d) end)");
    CHECK(!e && badge_script_wants_frames(s), "a script with on('frame') wants frames");
    badge_script_frame(s);
    clock_ms += 16;
    badge_script_touch(s, true, 50, 60, clock_ms, false);
    clock_ms += 5;
    badge_script_frame(s);
    CHECK(strstr(logbuf, "f\t1\t0\tfalse") && strstr(logbuf, "f\t2\t21\ttrue"), "frames: n, dt, the touch: %s", logbuf);
    clock_ms += 4000;
    badge_script_frame(s);
    clock_ms += 16;
    badge_script_frame(s);
    CHECK(strstr(logbuf, "f\t3\t0\t") && strstr(logbuf, "f\t4\t16\t"), "after a pause dt is 0: %s", logbuf);
    reset();
    e = badge_script_load(s, "spin", RT "local k = 0 rt.on('frame', function() k = k + 1 if k == 2 then while true do end end end) "
                                     "rt.on('message', function() rt.send('perf', perf()) end)");
    for (int i = 0; i < 3; i++) { badge_script_frame(s); clock_ms += 16; }
    badge_script_event(s, "message", "[1]");
    run(s, 1);
    CHECK(strstr(errors, "frame: ") && strstr(errors, "too long") && strstr(sent, "\"frames\":3") && strstr(sent, "\"over\":1"), "a frame over budget fails alone: %s | %s", errors, sent);

    /* A Kept tile is the app's first screen, drawn in a sandbox under BADGE_SCRIPT_PREVIEW_STEPS. */
    badge_script_host_t hp = h;
    hp.step_limit = BADGE_SCRIPT_PREVIEW_STEPS;
    badge_script_t *p = badge_script_new(&hp);
    reset();
    e = badge_script_load(p, "preview", "for y = 0, 179 do local row = {} for x = 0, 239, 3 do row[#row + 1] = {'rect', x, y, 1, 1, 0xffcc00} end "
                                        "gfx.scene(row) end");
    CHECK(!e && presents > 0, "a heavy start still draws its tile: %s", e ? e : "");
    badge_script_free(p);
}


/* ------------------------------------------------------------------ ui: apps and the check */
static bool read_file(const char *path, char *source, size_t capacity)
{
    FILE *file = fopen(path, "rb");
    if (!file) return false;
    size_t n = fread(source, 1, capacity - 1, file);
    fclose(file);
    source[n] = 0;
    return true;
}

static void tap_at(badge_script_t *s, int x, int y)
{
    badge_script_tap(s, false, x, y);
    run(s, 10);
}

static void test_ui(badge_script_t *s)
{
    static char code[32768];
    /* The stopwatch runs: its first screen, a tap on Start, ticks that repaint only the digits. */
    CHECK(read_file(LIB_DIR "/../../tests/apps/stopwatch.lua", code, sizeof code), "stopwatch source");
    reset();
    clock_ms = 200000;
    const char *e = badge_script_load(s, "stopwatch", code);
    run(s, 10);
    CHECK(!e && presents == 1 && repainted() == 360 * 360, "the stopwatch shows its screen: %s %s %d", e ? e : "", errors, presents);
    char *map = badge_script_hit_map(s, false, 0);
    CHECK(map && strstr(map, "\"boxes\":[[") && strstr(map, "\"complete\":true"), "its controls are in the hit map: %s", map ? map : "");
    int bx = 0, by = 0;
    if (map) {                                     /* the first control's centre, on the square */
        int b[4];
        const char *at = strstr(map, "\"boxes\":[[");
        if (at && sscanf(at, "\"boxes\":[[%d,%d,%d,%d", &b[0], &b[1], &b[2], &b[3]) == 4)
            bx = (b[0] + b[2]) / 2 - 60, by = (b[1] + b[3]) / 2 - 60;
    }
    free(map);
    presents = 0;
    tap_at(s, bx, by);
    CHECK(presents == 1 && !n_errors, "Start repaints: %d %s", presents, errors);
    presents = 0;
    run(s, 300);
    int area = repainted();
    CHECK(presents >= 2 && area < 240 * 70, "ticks repaint only the digits (%d presents, last %d px)", presents, area);
    tap_at(s, bx, by);                              /* pause: ticks stop */
    presents = 0;
    run(s, 500);
    CHECK(presents == 0, "paused: no ticks, nothing drawn (%d)", presents);

    /* Tried on (rt.trial), the check runs first: a broken app never starts (the corpus and the writer's
       examples run under the real fonts in tests/test_app_corpus.py). */
    /* (In a sandbox with the check's own memory, as the badge tries an app on: lua_runtime.c check_trial.
       The 256 KB of the other tests no longer held the ui libraries, the check and an app.) */
    badge_script_host_t ht = host();
    ht.mem_limit = BADGE_SCRIPT_CHECK_MEMORY;
    badge_script_t *t = badge_script_new(&ht);
    trying = true;
    reset();
    e = badge_script_load(t, "new", "local ui = use 'ui' ui.app{init = {n = 0}, view = function(s) return ui.page{ui.title 'Hi', "
                                    "ui.buttons{{'a', 'A', main = true}, {'b', 'B', main = true}}} end, update = function() end}");
    CHECK(e && strstr(e, "ux-main") && !strstr(e, "traceback") && presents == 0, "a flaw refuses it before it draws: %s", e ? e : "");
    reset();
    CHECK(read_file(LIB_DIR "/../../tests/apps/stopwatch.lua", code, sizeof code), "stopwatch source");
    e = badge_script_load(t, "new", code);
    CHECK(!e && presents == 0, "a good app passes, and only the check ran: %s", e ? e : "");
    trying = false;
    badge_script_free(t);
}

/* ------------------------------------------------------------------ a long call breathes */
static int breaths;
static uint32_t ticking_ms;
static uint32_t ticking(void *u) { (void)u; return ticking_ms += 3; }    /* (time moves as the VM runs) */
static void breathe(void *u) { (void)u; breaths++; }

static void test_breathe(void)
{
    badge_script_host_t h = host();
    h.now_ms = ticking, h.breathe = breathe;
    badge_script_t *b = badge_script_new(&h);
    const char *e = badge_script_load(b, "short", RT "local x = 0 for i = 1, 100 do x = x + i end");
    CHECK(e == NULL && breaths == 0, "a short call never breathes (%d)", breaths);
    e = badge_script_load(b, "long", RT "local x = 0 for i = 1, 400000 do x = x + i end");
    CHECK(e == NULL && breaths > 0, "a long call gives the CPU back (host breathe) as it runs (%s)", e ? e : "ok");
    badge_script_free(b);
}

int main(void)
{
    badge_script_host_t h = host();
    badge_script_t *s = badge_script_new(&h);
    test_runtime(s, h);
    test_scene(s);
    test_frames(s, h);
    test_ui(s);
    badge_script_free(s);
    test_breathe();
    printf("badge_script: %d/%d checks passed\n", checks - fails, checks);
    return fails ? 1 : 0;
}
