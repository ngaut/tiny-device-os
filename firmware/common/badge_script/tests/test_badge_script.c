/* Host tests for badge_script: the API, the limits and the sandbox. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "badge_script.h"
#include <math.h>

static int fails, checks;
#define CHECK(cond, ...) do { checks++; if (!(cond)) { fails++; printf("FAIL %s:%d ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static uint32_t clock_ms;
static char logbuf[16384], sent[2048], errors[2048];
static int n_errors;

static uint32_t now(void *u) { (void)u; return clock_ms; }
static void lg(const char *l, void *u) { (void)u; strncat(logbuf, l, sizeof logbuf - strlen(logbuf) - 2); strcat(logbuf, "\n"); }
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

static char shown[128], drawn[2048], sounded[1024], called[2048];
static int show_ms, battery_pct = 73, calls_ok = 1, last_call_id;
static void sh(const char *t, int ms, uint32_t rgb, void *u) { (void)u; snprintf(shown, sizeof shown, "%s|%d|%06x", t ? t : "(none)", ms, (unsigned)rgb); show_ms = ms; }
static void rl(void *u) { (void)u; snprintf(drawn, sizeof drawn, "(none)"); }
static char sysbuf[8192];
static char input_now[64] = "{\"finger\":true,\"key\":true}";
static char app_state[200] = "{\"running\":false,\"screen\":false,\"touch\":false,\"frames\":false,\"name\":\"\"}";
static int speaker_percent=70;
static bool voice_replies=true;
static bool wifi_test, panel_test, network_changed;
static char saved_label[8][20];
static char panel_text[2048];
static int marks_test[8], fail_once, pending_test;
static char *sy(const char *op, const char *args, void *u)
{
    (void)u;
    if (strcmp(op, "echo")) {                                     /* the shell's: recorded */
        size_t l = strlen(sysbuf);
        snprintf(sysbuf + l, sizeof sysbuf - l, "%s%s;", op, args);
        if (!strcmp(op,"volume")) {
            if (args[1]!=']') speaker_percent=atoi(args+1);
            char value[16];
            snprintf(value,sizeof value,"%d",speaker_percent);
            return strdup(value);
        }
        if (!strcmp(op,"voice_replies")) {
            if (!strcmp(args,"[true]")) voice_replies=true;
            if (!strcmp(args,"[false]")) voice_replies=false;
            return strdup(voice_replies ? "true" : "false");
        }
        if (!strcmp(op,"retry")) return strdup("true");
        if (panel_test && !strcmp(op,"wifi"))
            return strdup("{\"status\":\"connected\",\"jarvis\":\"tiny-device-os.vercel.app\",\"ssid\":\"Test Net\"}");
        if (wifi_test && network_changed && !strcmp(op,"wifi"))
            return strdup("{\"status\":\"offline\",\"nearby\":[{\"ssid\":\"other\",\"open\":true}]}");
        if (wifi_test && !strcmp(op,"wifi"))
            return strdup("{\"status\":\"offline\",\"networks\":[\"saved\"],\"nearby\":[{\"ssid\":\"saved\"}]}");
        if (wifi_test && !strcmp(op,"wifi_join")) return strdup("true");
        if (!strcmp(op, "catalog")) {
            const char *comma = strchr(args, ',');
            int id = comma ? atoi(comma + 1) : 0;
            if (id < 0 || id > 7) return NULL;
            int mark = marks_test[id];
            if (strstr(args,"pending")) return strdup(pending_test ? "-1" : "0");
            if (strstr(args, "rename")) {
                const char *v=strrchr(args, ',')+1;
                snprintf(saved_label[id],sizeof saved_label[id],"%.*s",(int)strlen(v)-1,v);
                return strdup("true");
            }
            if (strstr(args, "name")) return strdup(saved_label[id][0] ? saved_label[id] : "\"\"");
            if (strstr(args,"icon_async")) return strdup("true");
            if (strstr(args, "count")) return strdup("7");
            if (strstr(args, "title")) return strdup("[\"Test app\"]");
            if (strstr(args, "preview") || strstr(args, "run")) return strdup("true");
            if (strstr(args, "mark")) {
                pending_test = fail_once == id;
                if (pending_test) fail_once = 0;
                else marks_test[id] = atoi(strrchr(args, ',') + 1);
                return strdup("true");
            }
            return strdup(strstr(args, "state") ? (mark == 3 ? "3" : mark == 2 ? "2" : mark ? "1" : "0") : "0");
        }
        return !strcmp(op, "app") ? strdup(app_state) : !strcmp(op, "input") ? strdup(input_now) : NULL;
    }
    char *out = malloc(strlen(args) + 64);
    snprintf(out, strlen(args) + 64, "{\"op\":\"%s\",\"args\":%s}", op, args);
    return out;
}
static bool so(const char *j, void *u) { (void)u; snprintf(sounded, sizeof sounded, "%s", j); return true; }
static int bt(void *u) { (void)u; return battery_pct; }
static int bright = -9;
static void br(int p, void *u) { (void)u; bright = p; }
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
/* gfx: what was presented, and a text drawer that marks its box */
static int presented[4] = {-1, -1, -1, -1}, presents, text_x;
static uint16_t shown_px[240 * 240], whole_px[360 * 360];   /* the square in the middle; the whole screen */
static void ring_preview(const char *name)
{
    const char *dir=getenv("BADGE_RING_PREVIEWS");
    if (!dir) return;
    char path[512]; snprintf(path,sizeof path,"%s/%s.ppm",dir,name);
    FILE *f=fopen(path,"wb");
    if (!f) return;
    fprintf(f,"P6\n360 360\n255\n");
    for (size_t i=0;i<360*360;i++) {
        uint16_t v=whole_px[i];
        fputc((v>>11)*255/31,f); fputc(((v>>5)&63)*255/63,f); fputc((v&31)*255/31,f);
    }
    fclose(f);
}
static void pr(const uint16_t *fb, int x0, int y0, int x1, int y1, void *u)
{
    (void)u;
    presented[0] = x0, presented[1] = y0, presented[2] = x1, presented[3] = y1;
    presents++;
    memcpy(whole_px, fb, sizeof whole_px);
    for (int r = 0; r < 240; r++) memcpy(shown_px + r * 240, fb + (r + 60) * 360 + 60, 240 * 2);
}
static int tx(uint16_t *fb, int x, int y, const char *t, uint32_t rgb, int size, void *u)
{
    (void)u, (void)rgb;
    int w = (int)strlen(t) * size / 2;
    if (fb) {
        if (panel_test || wifi_test) {
            size_t n=strlen(panel_text);
            snprintf(panel_text+n,sizeof panel_text-n,"%s|",t);
        }
        text_x = x - 60;                                   /* (on the square) */
        if (x >= 0 && x < 360 && y >= 0 && y < 360) fb[y * 360 + x] = 0xffff;
    }
    return w;
}
static bool imu_ok = true;
static float imu_v[10] = {10.5f, -2, 30, 1, 2, 3, 0, 0.1f, 0.99f, 1};   /* pitch, roll, yaw, gyro, accel, still */
static bool im(float v[10], void *u)
{
    (void)u;
    for (int i = 0; i < 10; i++) v[i] = imu_v[i];
    return imu_ok;
}
static uint32_t us_extra, us_step;            /* us_step: each read moves the clock on (time spent) */
static uint32_t nus(void *u) { (void)u; us_extra += us_step; return clock_ms * 1000u + us_extra; }

/* Libraries for use(): name -> source */
static int lib_loads;
static char lib_names[512];                                     /* ",name,name,..." read from badge_scripts/lib */
static char *lb(const char *name, size_t *len, void *u)
{
    (void)u;
    static const struct { const char *name, *src; } L[] = {
        {"greet", "local M = {} function M.hi(x) return 'hi ' .. x end counter = (counter or 0) + 1 return M"},
        {"plain", "plain_ran = true"},
        {"loopa", "use 'loopb' return 1"},
        {"loopb", "use 'loopa' return 2"},
        {"broken", "this is not lua"},
        {"fails", "error('lib failed')"},
        {"spin", "while true do end"},
        {"two", "local g = use 'greet' return {g = g}"},
    };
    for (size_t i = 0; i < sizeof L / sizeof L[0]; i++)
        if (!strcmp(L[i].name, name)) {
            lib_loads++;
            *len = strlen(L[i].src);
            return strdup(L[i].src);
        }
    static const char *const OURS[] = {"apps","settings","widgets","keyboard","chrome","display", "core", "motion", "picker", "gestures", "shell", "halo", "captions", "stack", "sfx", "facekit", "wifi", NULL};
    bool ours = false;
    for (int i = 0; OURS[i]; i++) ours = ours || !strcmp(name, OURS[i]);
    if (ours) {                                                  /* badge_scripts/lib */
        size_t used = strlen(lib_names);
        snprintf(lib_names + used, sizeof lib_names - used, ",%s", name);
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
    return NULL;
}


/* store: one key in this fake; the real one is app_state.c (its own host test) */
static char store_k[40], store_v[64];
static int store_n = -1;
static int sg(const char *k, char *out, size_t cap, void *u)
{
    (void)u;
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

static void reset(void) { logbuf[0] = sent[0] = errors[0] = shown[0] = drawn[0] = sounded[0] = called[0] = 0; n_errors = 0; }

/* A contact as the kernel sends it: (state, x, y, sampled_ms), sampled now. */
static void finger(badge_script_t *s, const char *state_xy)
{
    char ev[96];
    size_t n = strlen(state_xy);
    snprintf(ev, sizeof ev, "%.*s,%u]", (int)(n - 1), state_xy, (unsigned)clock_ms);
    badge_script_event(s, "finger", ev);
}

static void run(badge_script_t *s, uint32_t ms)
{
    for (uint32_t t = 0; t < ms; t += 10) {
        clock_ms += 10;
        badge_script_tick(s);
    }
}

static void finger_event(badge_script_t *s, const char *what, int x, int y, int wait)
{
    badge_script_finger(s,!strcmp(what,"down") ? 1 : !strcmp(what,"move") ? 2 : !strcmp(what,"up") ? 0 : 3,x,y);
    run(s,wait);
    badge_script_frame(s);
}

static void press_at(badge_script_t *s, int x, int y, int wait)
{
    finger_event(s,"down",x,y,wait);
    finger_event(s,"up",x,y,40);
}

/* Reach navigation through the same edge swipes the wearer uses. */
static void open_inbox(badge_script_t *s)
{
    finger_event(s,"down",120,270,20);
    finger_event(s,"up",120,20,180);
    press_at(s,40,20,40);
}
static void open_connection(badge_script_t *s)
{
    finger_event(s,"down",120,-40,20);
    finger_event(s,"up",120,160,180);
    press_at(s,90,20,40);
}

static bool read_fixture(const char *path, char *source, size_t capacity)
{
    FILE *file = fopen(path, "rb");
    CHECK(file != NULL, "Open fixture %s", path);
    if (!file) return false;
    size_t n = fread(source, 1, capacity - 1, file);
    bool complete = fgetc(file) == EOF && !ferror(file);
    fclose(file);
    CHECK(complete, "Read complete fixture %s", path);
    source[n] = 0;
    return complete;
}

/* Multi-second input simulations yield between samples, just as the device's
   event loop does. Each sample still runs under production limits. */
static const char *fixture_load(badge_script_t *s, const char *name, const char *code)
{
    size_t cap=strlen(code)+512;
    char *wrapped=malloc(cap);
    snprintf(wrapped,cap,"local co=coroutine.create(function() %s end) "
        "on('message',function() local ok,err=coroutine.resume(co) assert(ok,err) "
        "if coroutine.status(co)=='dead' then print('fixture_finished') on('message',nil) end end)",code);
    const char *err=badge_script_load(s,name,wrapped);
    free(wrapped);
    if(err) return err;
    for(int i=0;i<20000 && !n_errors && !strstr(logbuf,"fixture_finished");i++) {
        badge_script_event(s,"message","[]");
        badge_script_tick(s);
    }
    return n_errors ? errors : strstr(logbuf,"fixture_finished") ? NULL : "fixture did not finish";
}

int main(void)
{
    badge_script_host_t h = {.now_ms = now, .log = lg, .send = sd, .error = er,
                             .show = sh, .release = rl, .sound = so, .battery = bt, .call = ca,
                             .brightness = br, .mic_level = ml, .lib = lb, .present = pr, .text = tx, .now_us = nus, .imu = im,
                             .frame_step_limit = BADGE_SCRIPT_FRAME_STEPS,
                             .mem_limit = 256 * 1024, .step_limit = BADGE_SCRIPT_STEP_LIMIT};
    badge_script_t *s = badge_script_new(&h);

    /* load, print, start */
    reset();
    const char *e = badge_script_load(s, "hello", "print('hi', 1+1) on('start', function() send('started', {ok=true}) end)");
    CHECK(!e, "load: %s", e ? e : "");
    run(s, 20);
    CHECK(strstr(logbuf, "[hello] hi\t2\n"), "print: %s", logbuf);
    CHECK(strstr(sent, "started={\"ok\":true}"), "start event: %s", sent);
    CHECK(!badge_script_reads_touch(s), "a script that never calls touch() does not read the finger");

    /* touch(): from its first call, presses on the script's square are its own; a new script starts
       without (a picture left holding the screen must not stop the wearer from talking) */
    reset();
    e = badge_script_load(s, "finger", "local d, x, y = touch()");
    CHECK(!e && badge_script_reads_touch(s), "touch() called: it reads the finger (%s)", e ? e : "");
    e = badge_script_load(s, "listener", "on('touch',function() end)");
    CHECK(!e && badge_script_reads_touch(s), "tap-only app owns its buttons");
    e = badge_script_load(s, "picture", "draw({{'fill', 'red'}})");
    CHECK(!e && !badge_script_reads_touch(s), "the next script starts without it");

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

    /* sys(): only a runtime whose host has it (the system shell); arguments as JSON, the answer back */
    reset();
    e = badge_script_load(s, "nosys", "print('sys', type(sys))");
    CHECK(!e && strstr(logbuf, "sys\tnil"), "a program has no sys(): %s", logbuf);
    reset();
    e=badge_script_load(s,"app control bounds",
        "local d=use 'display' d.begin('bounds') "
        "d.row('page',0,'Page') d.toggle('replies',49,'Voice replies',true) "
        "assert(d.hit(0,0)=='page' and d.hit(239,48)=='page' and not d.hit(240,20)) "
        "assert(d.hit(0,49)=='replies' and d.hit(239,97)=='replies') "
        "local id,g=d.hit(140,97) d.target(0,98,240,30,nil) assert(not d.retains(id,g,140,98)) "
        "d.control('edge',0,200,240,40,'At edge') assert(d.hit(239,239)=='edge') "
        "local function rejects(fn) local ok,err=pcall(fn) assert(not ok and err:find('240x240 touch area',1,true)) end "
        "rejects(function() d.text_action('pause',0,240,110,36,'Pause') end) "
        "rejects(function() d.text_action('reset',128,205,112,36,'Reset') end) "
        "rejects(function() d.control('left',-1,10,40,30,'Left') end) "
        "rejects(function() d.control('right',220,10,21,30,'Right') end) "
        "rejects(function() d.control(nil,10,-1,40,30,'Disabled') end) "
        "rejects(function() d.target(10,10,0,30,'empty') end) "
        "assert(d.hit(239,239)=='edge' and not d.hit(20,250)) "
        "d.text_action('pause',0,160,110,40,'Pause') assert(d.hit(2,162)=='pause')");
    CHECK(!e && !n_errors,"app controls reject unreachable rectangles with repairable layout errors: %s",e?e:errors);
    reset();
    presents=0;
    e=badge_script_load(s,"empty picker taps",
        "local d=use 'display' local s=d.picker{points={},select=error,paint=function() end} "
        "s.draw() for i=1,50 do s.touch('tap',i,i) end");
    CHECK(!e && presents==1,"50 empty taps cause zero additional presents: %d, %s",presents,e?e:"");
    reset();
    e=badge_script_load(s,"board picks stay on the board",
        "local d=use 'display' local picked={} local pts={{id='piece',x=20,y=40},{id='other',x=44,y=40}} "
        "local s=d.picker{points=function() return pts end,paint=function() end,"
        "select=function(id) picked[#picked+1]=id; pts={{id='move',x=68,y=80},{id='next',x=92,y=80}} end} "
        "s.draw() s.touch('tap',32,40) assert(#picked==0 and d.hit(120,214)~='cancel') "
        "s.touch('tap',29,45) s.touch('tap',77,85) assert(#picked==2 and picked[1]=='piece' and picked[2]=='move')");
    CHECK(!e && !n_errors,"two off-center taps make a move without a menu: %s",e?e:errors);
    reset();
    e=badge_script_load(s,"crowded picker",
        "local d=use 'display' local pts={} local selected,actions=nil,0 "
        "local s=d.picker{chooser=true,area={0,0,210,200},points=function() return pts end,"
        "select=function(id) selected=id end,paint=function() d.control('other',200,200,40,40,'A') end,"
        "action=function(id) assert(id=='other') actions=actions+1 end} "
        "local tap=function(x,y) s.touch('tap',x,y) end "
        "for i=1,11 do pts[i]={x=35,y=35,id=i,label='Site '..i} end "
        "s.draw() tap(100,100) assert(not selected) tap(35,35) "
        "s.touch('double_tap',30,54) assert(not selected and d.hit(200,214)=='next') "
        "tap(200,214) tap(32,214) tap(200,214) local wanted=d.hit(50,106).id "
        "tap(50,106) assert(selected==wanted) "
        "s.touch('double_tap',230,218) assert(actions==0) tap(230,218) assert(actions==1) "
        "local a={id='a',x=20,y=20,label='A'} local b={id='b',x=20,y=38,label='B'} "
        "pts={b,a} tap(20,21) assert(selected=='a') selected=wanted "
        "tap(20,30) assert(d.hit(0,22).id=='a' and d.hit(239,189).id=='b') "
        "a.x=40 tap(120,72) assert(selected==wanted) "
        "tap(30,29) pts={b} tap(175,72) assert(selected==wanted) "
        "pts={b,a} tap(30,29) s.cancel() assert(d.hit(230,218)=='other')");
    CHECK(!e && !n_errors,"picker preserves identity, cancellation and paged choices: %s",e?e:errors);
    reset();
    e=badge_script_load(s,"shared typography",
        "local d=use 'display' "
        "local lines=d.lines('alpha beta gamma',16,80,3) assert(lines[1]=='alpha beta' and lines[2]=='gamma') "
        "lines=d.lines('a'..string.char(13,10)..'b',16,60,2) assert(lines[1]=='a' and lines[2]=='b') "
        "assert(d.fit('abc',16,3)=='') "
        "lines=d.lines(string.rep('中国',120),16,96,3) assert(#lines==3 and lines[3]:sub(-3)=='...') "
        "for _,v in ipairs(lines) do assert(utf8.len(v) and gfx.text(0,-400,v,0,16)<=96) end "
        "local n,px=d.readout(123456789,54,180) assert(n=='123456789' and px<54 and px>=16) "
        "d.render('long',function() d.stack{{'title',string.rep('W',50)},{'text',string.rep('long ',150)},"
        "{'big',123456789},{'ring',1,'33:20:00',note=string.rep('中',20)},{'bar',1}} end)");
    CHECK(!e && !n_errors,"stacked rows fit long numbers, words and Unicode safely: %s",e?e:errors);
    reset();
    e=badge_script_load(s,"unreachable footer",
        "local d=use 'display' d.render('app',function() d.pill('reset',120,240,100,36,'Reset') end)");
    CHECK(e && strstr(e,"240x240 touch area"),"an unreachable app control fails startup instead of installing a dead button: %s",e?e:"");
    {
        badge_script_host_t hs = h;
        hs.sys = sy;
        badge_script_t *sh_ = badge_script_new(&hs);
        reset();
        e = badge_script_load(sh_, "shell", "local r = sys('echo', 1, 'a', true) print('got', r.op, r.args[1], r.args[2], r.args[3]) "
                                           "print('none', sys('nothing'))");
        CHECK(!e && strstr(logbuf, "got\techo\t1\ta\ttrue") && strstr(logbuf, "none\tnil"), "the shell's sys(): %s %s", e ? e : "", logbuf);
        reset();
        wifi_test = true;
        e = badge_script_load(sh_, "retry", "local w=use 'wifi' w.open() w.tap(90,60) "
                              "after(6000,function() w.draw(true) print('retry drawn') end)");
        run(sh_,6100);
        CHECK(!e && !n_errors && strstr(logbuf,"retry drawn"), "saved Wi-Fi retry: %s",errors);
        panel_text[0]=0;
        e = badge_script_load(sh_, "privacy", "local w=use 'wifi' w.open() w.tap(90,60) "
                              "after(6000,function() w.tap(40,90) w.tap(60,90) w.draw(true) end) "
                              "after(6200,function() w.tap(200,35) w.draw(true) end)");
        run(sh_,6100);
        CHECK(!e && !n_errors && strstr(panel_text,"*_") && !strstr(panel_text,"a_"), "password hidden by default");
        panel_text[0]=0;
        run(sh_,200);
        CHECK(strstr(panel_text,"a_") && strstr(panel_text,"Hide"), "explicit password reveal");
        panel_text[0]=0;
        e = badge_script_load(sh_,"display",
            "local d=use 'display' local enabled,v=true,nil "
            "local function page() if d.layout(enabled) then d.control(enabled and 'ok',0,12,90,40,'OK') end "
            "if d.region('v',0,60,220,24,v) then d.label(120,60,v) end end "
            "local function paint() return d.render('home',page,false,0) end "
            "assert(paint() and not paint()) local id,g=d.hit(50,15) assert(id=='ok') "
            "v=23 assert(paint() and d.hit(50,15)=='ok') enabled=false assert(paint()) "
            "local id2,g2=d.hit(50,15) assert(not id2 and g2~=g) "
            "enabled=true d.render('other',function() end) assert(paint() and d.hit(50,15)=='ok') "
            "assert(not pcall(d.render,'broken',function() error('broken') end)) "
            "assert(d.render('broken',page) and d.hit(50,15)=='ok')");
        CHECK(!e && !n_errors,"display refresh, nil values, targets, layout and failed paint: %s",e?e:errors);
        reset(); presents=0;
        e=badge_script_load(sh_,"direct incremental drawing",
            "local d=use 'display' d.render('direct',function() end) "
            "assert(d.render('direct',function() d.circle(40,40,9,0xff0000,true) end,false,0)) "
            "assert(d.render('direct',function() d.box(60,40,10,10,0x00ff00,0) end,false,0)) "
            "assert(d.render('direct',function() d.line(80,40,90,40,0x0000ff,1) end,false,0)) "
            "assert(d.render('direct',function() d.arc(100,40,8,0,90,0xff0000,2) end,false,0)) "
            "assert(d.render('direct',function() d.label(120,40,'A',0xffffff,16) end,false,0)) "
            "assert(not d.render('direct',function() d.fit('measure only',16,90) end,false,0)) "
            "assert(not d.render('direct',function() end,false,0))");
        CHECK(!e && !n_errors && presents==6 && whole_px[100*360+100]==0xf800 &&
              whole_px[105*360+125]==0x07e0,
              "incremental primitives publish pixels; measurement and empty paints stay idle: %s (%d)",e?e:errors,presents);
        e=badge_script_load(sh_,"text measurement cache",
            "local d=use 'display' local original=gfx.text local measured=0 "
            "gfx.text=function(...) measured=measured+1 return original(...) end "
            "local name=string.rep('中国',12) local first=d.fit(name,16,90) local cold=measured "
            "assert(utf8.len(first) and cold>1) "
            "for i=1,50 do assert(d.fit(name,16,90)==first) end assert(measured==cold) "
            "d.fit(name,20,90) assert(measured>cold) local n=measured "
            "d.fit(name,20,120,'') assert(measured>n) "
            "assert(d.fit('plain',16,nil,'!')=='plain!') "
            "for i=1,60 do d.fit('value '..i,16,90) end "
            "n=measured assert(d.fit(name,16,90)==first and measured>n) "
            "local big=string.rep('x',257) d.fit(big,16,90) n=measured "
            "d.fit(big,16,90) assert(measured>n) "
            "d.fit('small',16,90,big) n=measured d.fit('small',16,90,big) assert(measured>n) "
            "print('text_fit: cold measurements',cold,'repeat measurements',0) gfx.text=original");
        CHECK(!e && !n_errors,"bounded text cache preserves UTF-8, dimensions, suffix and eviction: %s",e?e:errors);
        reset(); presents=0;
        e=fixture_load(sh_,"idle press workload",
            "local d=use 'display' local value=0 "
            "local function paint(full) "
            "  if full then d.target(0,0,90,40,'row') end "
            "  if d.region('value',0,60,90,40,value) then d.label(45,60,value) end "
            "end "
            "local function press(interval) coroutine.yield() "
            "  assert(d.capture(45,20)=='row') "
            "  assert(not d.render('page',paint,false,interval)) "
            "  d.release() d.render('page',paint,false,interval) end "
            "d.render('page',paint) "
            "for i=1,20 do press(nil) press(0) end "
            "local held,g=d.capture(45,20) value=1 "
            "assert(not d.render('page',paint,false,0) and d.retains(held,g,45,20)) "
            "d.release() assert(d.render('page',paint,false,0)) "
            "d.capture(45,20) d.refresh() assert(not d.render('page',paint)) "
            "d.release() assert(d.render('page',paint))");
        CHECK(!e && !n_errors && presents==3,
              "40 unchanged press/release cycles, one value change and one refresh: %d presents (%s)",
              presents,e?e:errors);
        reset();
        e=badge_script_load(sh_,"captured layout",
            "local d=use 'display' local id='first' local paints=0 "
            "local function paint() paints=paints+1 d.target(0,0,90,40,id) end "
            "d.render('list',paint) local held,g=d.capture(40,20) assert(held=='first') "
            "id='second' assert(not d.render('list',paint,true,0)) "
            "assert(paints==1 and d.hit(40,20)=='first' and d.retains(held,g,40,20)) "
            "d.release() assert(d.render('list',paint,false,0) and d.hit(40,20)=='second') "
            "held,g=d.capture(40,20) d.render('other',paint) "
            "assert(not d.retains(held,g,40,20)) d.release()");
        CHECK(!e && !n_errors,"press freezes pixels and targets until release; view change cancels it: %s",e?e:errors);
        e=badge_script_load(sh_,"configuration footers",
            "local c=use 'chrome' local w=use 'wifi' local s=use 'settings' "
            "local G=use 'gestures' local L=G.unlinked(now()) local function link(st,why) local n=sys('wifi') L=G.link(L,st,why,type(n)=='table' and n or {},now()) s.link(L) return L end "
            "link('offline','no Wi-Fi') s.open() s.draw(true) "
            "assert(c.hit(35,264)=='wifi' and c.hit(120,264)=='retry' and c.hit(205,264)=='back') "
            "s.quick() s.draw(true) assert(c.hit(35,264)=='settings' and c.hit(120,264)=='mute' and c.hit(205,264)=='close') "
            "w.open() w.draw(true) assert(c.hit(40,264)=='Scan' and c.hit(120,264)=='Phone' and c.hit(200,264)=='Close') "
            "w.close() local k=use 'keyboard' c.begin('keyboard') "
            "k.draw({mode=1,text='',ssid='home'},true) "
            "assert(c.hit(40,264)=='mode' and c.hit(120,264)=='del' and c.hit(200,264)=='submit')");
        CHECK(!e && !n_errors,"Wi-Fi, Settings and keyboard share full footer touch areas: %s",e?e:errors);
        e = badge_script_load(sh_, "touch padding",
            "local d=use 'display' d.begin('buttons') "
            "d.control('a',10,20,60,36,'A',nil,nil,15) "
            "d.control('b',80,20,60,36,'B',nil,nil,{left=20,top=4}) "
            "assert(d.hit(65,33)=='a' and d.hit(80,33)=='b') "
            "assert(d.hit(70,33)==nil and d.hit(79,33)==nil) "
            "assert(d.hit(95,16)=='b' and d.hit(95,15)==nil and d.hit(95,56)==nil) "
            "assert(d.hit(12,66)=='a') d.control(nil,10,62,60,30,'Off') "
            "assert(d.hit(12,66)==nil) d.begin('next') assert(d.hit(1,22)==nil) "
            "d.target(10,10,15,15,'plain') assert(d.hit(9,10)==nil and d.hit(10,10)=='plain')");
        CHECK(!e && !n_errors,"visible buttons win and ambiguous margins stay inactive: %s",e?e:errors);
        e = fixture_load(sh_, "shared text actions",
            "local d=use 'display' d.begin('text') "
            "d.text_action('remove',124,162,116,62,'Remove',d.danger,{right=8,bottom=16},22) "
            "for x=124,239 do coroutine.yield() for y=162,223 do assert(d.hit(x,y)=='remove') end end "
            "assert(d.hit(247,239)=='remove' and not d.hit(248,239)) "
            "local id,g=d.capture(180,190) d.text_action(nil,0,162,116,62,'Disabled') "
            "assert(not d.retains(id,g,110,190)) d.release() "
            "d.begin('choices') d.segments(0,142,240,42,{{'low','Low'},{'mid','Mid'},{'high','High'}},2,{top=3,bottom=3}) "
            "assert(d.hit(0,139)=='low' and d.hit(79,183)=='low') "
            "assert(d.hit(80,142)=='mid' and d.hit(159,186)=='mid' and d.hit(239,186)=='high') "
            "assert(not d.hit(40,138) and not d.hit(40,187)) "
            "d.begin('keyboard') local k=use 'keyboard' local s={mode=1,text='abc',ssid='home'} k.draw(s,true) "
            "assert(d.hit(24,-42)=='back' and d.hit(215,-3)=='back' and not d.hit(120,0)) "
            "for x=171,233 do assert(d.hit(x,20)=='field' and d.hit(x,49)=='field') end "
            "k.tap(s,d.hit(233,49),true) assert(s.reveal) "
            "k.tap(s,'field',true) assert(not s.reveal) "
            "d.begin('rename') k.draw(s,false) k.tap(s,d.hit(171,20),false) assert(s.text=='')");
        CHECK(!e && !n_errors,"text actions, segment boundaries and keyboard labels share their full touch areas: %s",e?e:errors);
        e=badge_script_load(sh_,"UTF-8 edit",
            "local k=use 'keyboard' local s={text='A中文'} "
            "k.tap(s,'del',false) assert(s.text=='A中' and utf8.len(s.text)==2) "
            "k.tap(s,'del',false) assert(s.text=='A') k.tap(s,'del',false) assert(s.text=='') "
            "k.tap(s,'del',false) assert(s.text=='')");
        CHECK(!e && !n_errors,"Delete removes one complete UTF-8 character, including at empty input: %s",e?e:errors);
        reset();
        e=fixture_load(sh_,"keyboard viewport",
            "local d,k=use 'display',use 'keyboard' local text=gfx.text local field "
            "gfx.text=function(x,y,s,color,size,align) "
            "  if x==13 and y==27 then field=s assert(utf8.len(s) and text(0,-400,s,0,size)<=154) end "
            "  return text(x,y,s,color,size,align) end "
            "local st={mode=1,ssid='test',text=string.rep('Wi',16)..'中文',reveal=true} "
            "local function check(secret) coroutine.yield() d.begin('keys') k.draw(st,secret) end "
            "check(false) assert(field:sub(1,3)=='...' and field:sub(-7)=='中文_') "
            "check(true) assert(field:sub(1,3)=='...' and field:sub(-7)=='中文_') "
            "st.reveal=false check(true) assert(field==string.rep('*',14)..'_') "
            "st.text='中文' check(true) assert(field=='**_') "
            "st.reveal=true check(true) assert(field=='中文_') "
            "k.tap(st,'del',true) check(true) assert(field=='中_') "
            "st.text='' check(true) assert(field=='Password') check(false) assert(field=='App name')");
        CHECK(!e && !n_errors,"keyboard keeps the typed suffix, cursor and password masking: %s",e?e:errors);
        reset();
        e = badge_script_load(sh_, "voice reply preference",
            "local s=use 'settings' local c=use 'chrome' local v=sys('volume') "
            "s.quick() s.tap('settings') s.tap('sound') s.draw(true) "
            "assert(c.hit(12,22)=='replies' and c.hit(225,22)=='replies') "
            "assert(sys('voice_replies')) s.tap('replies') s.draw(true) "
            "assert(not sys('voice_replies') and sys('volume')==v) "
            "assert(c.hit(12,22)=='replies') s.tap('replies') "
            "assert(sys('voice_replies') and sys('volume')==v)");
        CHECK(!e && !n_errors,"Voice replies toggles across the full row without changing volume: %s",e?e:errors);
        e = badge_script_load(sh_, "release retention",
            "local d=use 'display' d.begin('test') d.target(0,0,60,40,'a') "
            "local id,g=d.hit(30,20) assert(d.retains(id,g,63,20)) "
            "assert(not d.retains(id,g,69,20)) d.target(62,0,60,40,'b') "
            "assert(not d.retains(id,g,63,20)) "
            "d.control(nil,0,41,60,30,'Disabled') assert(not d.retains(id,g,30,42)) "
            "d.begin('other') d.target(0,0,60,40,'a') assert(not d.retains(id,g,30,20))");
        CHECK(!e && !n_errors,"release tolerance respects neighbours, disabled controls and screen changes: %s",e?e:errors);
        e = badge_script_load(sh_, "Wi-Fi reorder",
            "local w=use 'wifi' local c=use 'chrome' local joined "
            "local net={status='offline',networks={'home'},nearby={{ssid='home'},{ssid='away'}}} "
            "sys=function(op,name) if op=='wifi' then return net end if op=='wifi_join' then joined=name end return true end "
            "w.open() w.draw(true) local id=c.hit(90,60) "
            "net.nearby={{ssid='away'},{ssid='home'}} w.activate(id) assert(joined=='home')");
        CHECK(!e && !n_errors,"Wi-Fi selection survives scan reorder by identity: %s",e?e:errors);
        e=badge_script_load(sh_,"Wi-Fi visible changes",
            "local w=use 'wifi' local c=use 'chrome' "
            "local net={status='offline',networks={},nearby={{ssid='test',rssi=-64,open=true}}} "
            "sys=function(op) if op=='wifi' then return net end return true end "
            "w.open() assert(w.draw(true)) local id,g=c.hit(90,60) "
            "net={status='offline',networks={},nearby={{ssid='test',rssi=-65,open=true}}} "
            "after(600,function() assert(not w.draw(false)) "
            "net={status='offline',networks={},nearby={{ssid='test',rssi=-75,open=true}}} end) "
            "after(1200,function() assert(w.draw(false)) local id2,g2=c.hit(90,60) "
            "assert(id==id2 and g==g2) net={status='offline',networks={},nearby={}} end) "
            "after(1800,function() assert(w.draw(false) and not c.hit(90,60)) w.close() end)");
        run(sh_,1900);
        CHECK(!e && !n_errors,"Wi-Fi redraws only visible signal changes and removals; identities stay stable: %s",e?e:errors);
        panel_text[0]=0;
        e = badge_script_load(sh_, "network stages",
            "local s=use 'settings' local net={status='joining'} "
            "sys=function() return net end "
            "local G=use 'gestures' local L=G.unlinked(now()) local function link(st,why) local n=sys('wifi') L=G.link(L,st,why,type(n)=='table' and n or {},now()) s.link(L) return L end "
            "assert(link('offline','no Wi-Fi').stage=='Joining Wi-Fi') "
            "net.waiting_ip=true s.open() s.draw(true) "
            "local c=use 'chrome' local id,g=c.hit(110,220) "
            "net={status='searching',problem='Wi-Fi join failed',retry_ms=1250} c.refresh() s.draw(false) "
            "local id2,g2=c.hit(110,220) assert(id=='retry' and id==id2 and g==g2)");
        CHECK(!e && !n_errors && strstr(panel_text,"Getting IP address") &&
              strstr(panel_text,"Wi-Fi join failed") && strstr(panel_text,"Next try in 2s"),
              "Wi-Fi diagnostics distinguish joining, DHCP and retry: %s",panel_text);
        panel_text[0]=0;
        e=badge_script_load(sh_,"saved network",
            "local w=use 'wifi' local c=use 'chrome' local op "
            "local net={status='connected',ssid='home',networks={'home','away'}} "
            "sys=function(k,n,p) if k=='wifi' then return net elseif k=='wifi_scan' then return true end op=k "
            "assert(n=='home') if k=='wifi_edit' then assert(p=='aaaaaaaa') net.edit='pending' end return true end "
            "w.open('saved') w.tap(90,15) w.tap(190,217) w.tap(190,217) w.tap(48,165) assert(not op) "
            "w.tap(90,155) for i=1,8 do w.activate('chara') end w.activate('submit') "
            "assert(op=='wifi_edit') after(800,function() assert(w.active()) net.edit='failed' end) "
            "after(1400,function() w.draw(true) assert(c.hit(200,219)=='submit') "
            "w.activate('back') w.tap(190,217) net.networks={'away'} w.tap(188,165) "
            "assert(op=='wifi_edit') net.networks={'home','away'} w.activate('net:home') "
            "w.tap(190,217) w.tap(188,165) assert(op=='wifi_forget') net.networks={'away'} end) "
            "after(2150,function() w.draw(true) assert(c.hit(40,18)=='net:away') w.close() end)");
        run(sh_,2300);
        CHECK(!e && !n_errors && strstr(panel_text,"Join failed") && !strstr(panel_text,"aaaaaaaa"),
              "edits verify even when already connected, forget rechecks identity: %s",errors);
        panel_text[0]=0;
        char manager_source[8192];
        if (read_fixture(LIB_DIR "/../../tests/fixtures/app_manager.lua", manager_source, sizeof manager_source)) {
            reset();
            e=fixture_load(sh_,"App manager",manager_source);
            CHECK(!e && !n_errors,"held grid, batch results and repeated confirmation taps: %s",e?e:errors);
        }
        panel_text[0]=0;
        if (read_fixture(LIB_DIR "/../../tests/fixtures/wifi_manager.lua", manager_source, sizeof manager_source)) {
            reset();
            e=badge_script_load(sh_,"Wi-Fi manager",manager_source);
            run(sh_,7100);
            CHECK(!e && !n_errors && strstr(logbuf,"wifi_manager_done"),
                  "Wi-Fi batch review, current network protection, reorder and write failure: %s",e?e:errors);
            CHECK(strstr(panel_text,"Connected") && strstr(panel_text,"Nearby") &&
                  strstr(panel_text,"Not seen"),"Saved Wi-Fi distinguishes link and visibility");
        }
        panel_text[0]=0;
        reset();
        e=badge_script_load(sh_,"question delivery",
            "local w=use 'widgets' local attempts=0 "
            "send=function(name,d) assert(name=='ask_answer' and d.picked[1]=='Red') "
            "attempts=attempts+1 return attempts>1 end "
            "w.open({kind='ask',question='Pick colors',options={'Red','Gold'},multi=true}) "
            "w.tap(1) w.tap('submit') w.draw(true) "
            "assert(not w.asking().answered and w.asking().checked[1]) "
            "w.tap('submit') w.draw(true) w.tap('submit') "
            "assert(w.asking().answered and attempts==2)");
        CHECK(!e && !n_errors && strstr(panel_text,"Send failed") && strstr(panel_text,"Answer sent"),
              "a refused popup answer remains selected until a deliberate retry: %s",e?e:errors);
        wifi_test = false;
        badge_script_free(sh_);
    }

    /* Countdown arcs and voice feedback share the production frame budget. */
    {
        badge_script_host_t hs=h;
        hs.mem_limit=BADGE_SCRIPT_SHELL_MEMORY;
        hs.frame_step_limit=60000;
        badge_script_t *clock=badge_script_new(&hs);
        reset();
        e=badge_script_load(clock,"countdown with voice",
            "local d=use 'display' local glow=d.halo() local left=1000 "
            "on('frame',function() d.compose(function() "
            "d.render('tea',function() d.stack{{'title','Tea'},{'ring',left/1000,tostring(left)}} end,true) "
            "glow(now()) gfx.present() end) left=left==1000 and 999 or left//2 end)");
        for(int i=0;i<12;i++) { clock_ms+=125; badge_script_frame(clock); }
        CHECK(!e && !n_errors,"countdown and voice glow fit 60000 instructions: %s",e?e:errors);
        badge_script_free(clock);
    }

    /* A stable offline condition cannot keep the shell awake, even with a small step budget. */
    {
        badge_script_host_t hs = h;
        hs.sys = sy;
        hs.mem_limit = BADGE_SCRIPT_SHELL_MEMORY;
        hs.step_limit = 200000;
        badge_script_t *idle = badge_script_new(&hs);
        size_t len;
        char *code = lb("shell", &len, NULL);
        reset();
        sysbuf[0]=0;
        e=badge_script_load(idle,"shell",code);
        free(code);
        for (int i=0;i<19;i++) {
            badge_script_event(idle,"link","[\"offline\",\"no Wi-Fi\"]");
            run(idle,2000);
            badge_script_frame(idle);
        }
        CHECK(!e && !n_errors && strstr(sysbuf,"sensors[false,false]") && strstr(sysbuf,"frame_rate[0]"),
              "repeated offline status permits rest: %s",errors);
        sysbuf[0]=0;
        for (int i=0;i<3;i++) {
            badge_script_event(idle,"link","[\"connecting\",\"tiny-device-os.vercel.app\"]"); run(idle,100);
            badge_script_event(idle,"phase","[\"idle\"]"); run(idle,100);
            badge_script_event(idle,"link","[\"online\",\"tiny-device-os.vercel.app\"]"); run(idle,100);
            badge_script_frame(idle);
            badge_script_event(idle,"link","[\"offline\",\"connection lost\"]"); run(idle,100);
            badge_script_frame(idle);
        }
        CHECK(!n_errors && !strstr(sysbuf,"sensors[true,true]") && !strstr(sysbuf,"backlight[60]") &&
              !strstr(sysbuf,"frame_rate[5]"),"reconnect, recovery and idle phases leave standby asleep: %s",sysbuf);
        sysbuf[0]=0;
        press_at(idle,120,270,40);
        CHECK(strstr(sysbuf,"sensors[true,true]") && !strstr(sysbuf,"panel[0]"),
              "a real contact wakes the offline shell");
        badge_script_free(idle);
    }

    /* Connection feedback shares the halo, fits the frame budget and never
       takes the app's centre or touch target. Severity survives retries. */
    {
        badge_script_host_t hs=h;
        hs.sys=sy; hs.mem_limit=BADGE_SCRIPT_SHELL_MEMORY; hs.frame_step_limit=60000;
        badge_script_t *signal=badge_script_new(&hs);
        reset();
        e=badge_script_load(signal,"connection ring",
            "local c=use 'chrome' local s=use 'settings' "
            "local G=use 'gestures' local L=G.unlinked(now()) local function link(st,why) local n=sys('wifi') L=G.link(L,st,why,type(n)=='table' and n or {},now()) s.link(L) return L end "
            "link('online','cloud') assert(G.signal(L)==nil) "
            "assert(link('online','usb:tiny-device-os.vercel.app').stage=='Cloud via USB online') "
            "link('offline','connection lost') assert(G.signal(L)=='reconnecting') "
            "link('connecting','cloud') assert(G.signal(L)=='reconnecting') "
            "link('offline','Jarvis does not know this badge.') assert(G.signal(L)=='error') "
            "link('finding','cloud') assert(G.signal(L)=='error') "
            "link('online','cloud') assert(G.signal(L)==nil) "
            "link('connecting','cloud') assert(G.signal(L)=='reconnecting') "
            "link('pairing','approval') assert(G.signal(L)=='error') "
            "local mode='reconnecting' on('mode',function(v) mode=v end) "
            "on('frame',function() c.compose(function() "
            "gfx.clear(0) gfx.rect(110,110,20,20,0x00ff00) "
            "c.begin('app') c.target(100,100,40,40,'app') c.voice_ring(mode,now()) "
            "assert(c.hit(120,120)=='app') end) end)");
        clock_ms+=200; badge_script_frame(signal);
        uint16_t amber=whole_px[14*360+180];
        ring_preview("reconnecting");
        CHECK(!e && !n_errors && whole_px[180*360+180]==0x07e0,
              "amber ring preserves app centre and targets within budget: %s",e?e:errors);
        badge_script_event(signal,"mode","[\"error\"]"); run(signal,20); badge_script_frame(signal);
        uint16_t coral=whole_px[14*360+180];
        ring_preview("error");
        CHECK(!n_errors && whole_px[180*360+180]==0x07e0 &&
              ((amber>>5)&63)>((coral>>5)&63)+8 && (coral>>11)>(coral&31),
              "connection warning and error have distinct amber/coral palettes: %04x %04x %s",amber,coral,errors);
        for (int i=0;i<60;i++) {
            badge_script_event(signal,"mode",i%3==0 ? "[\"listening\"]" : i%3==1 ? "[\"error\"]" : "[\"reconnecting\"]");
            run(signal,20); clock_ms+=125; badge_script_frame(signal);
        }
        CHECK(!n_errors && whole_px[180*360+180]==0x07e0,
              "repeated status changes reuse ring buffers within the memory/frame budget: %s",errors);
        badge_script_free(signal);
    }

    /* Display-only names, measured collisions, and safe gaps in the grid. */
    {
        badge_script_host_t hs = h;
        hs.sys = sy;
        hs.mem_limit = BADGE_SCRIPT_SHELL_MEMORY;
        hs.step_limit = 200000;
        badge_script_t *sh_ = badge_script_new(&hs);
        reset();
        e = badge_script_load(sh_, "labels",
            "local c=use 'chrome' local a=use 'apps' local names={} "
            "local tile=c.tile c.tile=function(slot,id,p,r,name,big) "
            "names[id]=name tile(slot,id,p,r,name,big) end "
            "local real=sys sys=function(op,verb,id,...) "
            "if verb=='name' then return ({[3]='abcdefghijk-one',[4]='abcdefghijk-two',"
            "[5]='Cluster',[6]='Cluster'})[id] end "
            "if verb=='title' then return {id==1 and 'Draw a DB cluster' or 'Draw a glowing DB'} end "
            "assert(verb~='rename' and verb~='mark') return real(op,verb,id,...) end "
            "a.open(false) a.draw(true) "
            "assert(names[1]==c.fit('Draw a DB cluster',16,76) and names[1]~=names[2]) "
            "assert(names[3]~=names[4] and names[5]=='Cluster' and names[6]=='Cluster 6') "
            "assert(c.hit(40,110)==1 and c.hit(120,190)==5) "
            "assert(c.hit(79,117)==1 and c.hit(80,117)==2 and c.hit(160,118)==6) "
            "assert(c.hit(-9,135)==4 and c.hit(249,135)==6) "
            "a.tap(1,0) a.draw(true) "
            "assert(c.hit(120,220)==nil and c.hit(60,272)=='keep' and c.hit(180,272)=='trash') "
            "assert(c.hit(180,-23)=='clear') a.tap('clear',0) a.draw(true) "
            "assert(c.hit(180,-23)==nil and c.hit(120,220)=='close') "
            "assert(c.hit(120,265)=='close' and c.hit(120,201)==nil and c.hit(122,275)=='close' and not c.hit(120,300)) "
            "c.begin('single') c.pager(0,1,false,true) "
            "c.tile(0,1,false,false,'One') assert(c.hit(249,135)==nil and c.hit(80,75)==nil) "
            "assert(c.hit(274,227)=='close' and c.hit(272,227)=='close') "
            "c.begin('arrows') c.pager(0,2,false,true) "
            "assert(not c.hit(274,227) and c.hit(220,220)=='next') "
            "c.begin('test') c.pager(0,2,true) "
            "assert(c.hit(173,268)=='close' and c.hit(92,268)=='empty' and not c.hit(142,220)) "
            "assert(c.hit(18,224)==nil and c.hit(222,224)=='next' and c.hit(90,224)=='empty')");
        CHECK(!e && !n_errors, "grid label and control layout: %s %s",e ? e : "",errors);
        reset();
        e = badge_script_load(sh_, "Trash dialog",
            "local c=use 'chrome' local a=use 'apps' "
            "a.open(false) a.draw(true) a.tap(1,0) a.draw(true) "
            "local button=c.pill local drawn=0 "
            "c.pill=function(key,x,y,w,h,text,...) button(key,x,y,w,h,text,...) "
            "  if text=='Cancel' or text=='To Trash' then "
            "    drawn=drawn+1 assert(w==108 and h==44) "
            "    local id=text=='Cancel' and 'cancel' or 'confirm' "
            "    for row=y,y+h-1 do "
            "      assert(c.hit(x,row)==id and c.hit(x+w-1,row)==id) "
            "    end "
            "  end end "
            "a.tap('trash') a.draw(true) "
            "assert(c.hit(180,116)=='confirm' and c.hit(180,190)=='confirm') "
            "assert(c.hit(55,190)=='cancel' and not c.hit(120,155)) "
            "assert(c.hit(-8,153)=='cancel' and c.hit(247,165)=='confirm') "
            "assert(c.hit(57,153)=='cancel' and c.hit(66,170)=='cancel' and c.hit(194,165)=='confirm') "
            "for x=116,123 do assert(not c.hit(x,153)) end "
            "for y=206,272 do assert(not c.hit(180,y)) end "
            "a.tap('cancel') a.draw(true) a.tap(1,600) a.draw(true) "
            "a.tap('trash') a.draw(true) "
            "assert(c.hit(180,79)=='confirm' and c.hit(180,152)=='confirm') "
            "for y=161,239 do assert(not c.hit(180,y)) end "
            "assert(drawn==4)");
        CHECK(!e && !n_errors,"compact buttons have full touch coverage without overlapping Remove: %s %s",e ? e : "",errors);
        reset();
        e = badge_script_load(sh_, "Kept actions",
            "local c=use 'chrome' local a=use 'apps' local real=sys local active=1 "
            "sys=function(op,verb,id,...) "
            "if verb=='active' then return active "
            "elseif verb=='state' then return 1 end return real(op,verb,id,...) end "
            "local function tap(x,y) local id=c.hit(x,y) assert(id) a.tap(id,0) a.draw() end "
            "a.open(true) a.draw(true) a.tap(1,600) a.draw() "
            "assert(c.hit(186,223)=='trash' and c.hit(191,199)=='trash' and c.hit(120,125)=='run') "
            "tap(60,190) assert(c.hit(120,120)=='rename') "
            "local _,epoch=c.hit(120,120) active=0 a.draw() "
            "local id,new=c.hit(120,120) assert(new~=epoch and id=='inbox') "
            "tap(120,210) assert(c.hit(100,10)=='more') tap(100,10) tap(100,10) "
            "active=2 a.swipe(-80) a.draw() tap(60,190) "
            "assert(c.hit(120,120)=='rename') tap(100,10) tap(100,10) assert(a.is_grid())");
        CHECK(!e && !n_errors,"Kept navigation follows live session changes: %s %s",e ? e : "",errors);
        reset();
        e = badge_script_load(sh_, "full catalog",
            "local a=use 'apps' sys=function(op,verb) "
            "if verb=='count' then return 65 elseif verb=='title' then "
            "return {'AnExtraordinarilyLongID','hh ii jj kk ll mm nn oo','pp qq rr ss tt uu vv ww'} "
            "else return 0 end end "
            "local c=use 'chrome' on('frame',function() "
            "if not a.active() then a.open(false) end a.draw(false) "
            "if c.hit(40,80)==1 then print('full') end end)");
        for (int f=0; f<8; ++f) badge_script_frame(sh_);
        CHECK(!e && !n_errors && strstr(logbuf,"full"), "large catalog stays within frame budget: %s %s",e ? e : "",errors);
        badge_script_free(sh_);
    }

    /* No intermediate background may reach the display between halo frames. */
    {
        uint32_t saved_clock=clock_ms;
        badge_script_host_t hs=h;
        hs.sys=sy;
        hs.mem_limit=BADGE_SCRIPT_SHELL_MEMORY;
        badge_script_t *sh_=badge_script_new(&hs);
        reset();
        presents=0;
        e=badge_script_load(sh_,"composed frame",
            "local c=use 'display' local original=gfx.present "
            "c.compose(function(a) assert(a==42 and gfx.present==original) gfx.clear(0) gfx.present() "
            "c.compose(function() gfx.rect(1,1,2,2,0xffffff) gfx.present() end) end,42) "
            "assert(gfx.present==original) "
            "assert(not pcall(c.compose,function() gfx.clear(0) gfx.present() error('abort') end)) "
            "assert(gfx.present==original)");
        CHECK(!e && presents==1,"composition publishes once, restores on error: %s, %d",e ? e : "",presents);
        size_t n=0;
        char *code=lb("shell",&n,NULL);
        e=badge_script_load(sh_,"shell",code);
        free(code);
        badge_script_event(sh_,"link","[\"online\",\"\"]");
        for (int i=0;i<40;i++) { clock_ms+=125; badge_script_tick(sh_); badge_script_frame(sh_); }
        badge_script_event(sh_,"phase","[\"listening\"]");
        badge_script_tick(sh_);
        int bad_frames=0,missing_halo=0,wrong_direction=0,previous=-1,first=0,peak=0;
        int resting_width=0,full_width=0;
        for (int i=0;i<81;i++) {
            presents=0;
            clock_ms+=125;
            badge_script_frame(sh_);
            if (presents!=1) bad_frames++;
            if (!whole_px[20*360+180]) missing_halo++;
            uint16_t raw=whole_px[14*360+180];
            int green=(raw>>5)&63;
            if (!i) first=green;
            if (i==40) peak=green;
            if (!i || i==40) {
                int width=0;
                for (int y=0;y<45;y++) if (((whole_px[y*360+180]>>5)&63)>=6) width++;
                if (!i) full_width=width; else resting_width=width;
            }
            if (previous>=0 && ((i<=40 && green>previous) || (i>40 && green<previous))) wrong_direction++;
            previous=green;
        }
        CHECK(!e && !n_errors && !bad_frames && !missing_halo,
              "home plus wide halo is one complete frame for a full breath: bad=%d missing=%d %s",
              bad_frames,missing_halo,errors);
        CHECK(!wrong_direction && first>=2*peak && previous==first,
              "halo starts bright and breathes over ten seconds: first=%d dimmest=%d last=%d reversals=%d",
              first,peak,previous,wrong_direction);
        CHECK(full_width>=resting_width+8,
              "breath visibly spreads and retreats: resting=%d full=%d",resting_width,full_width);
        uint16_t top=whole_px[14*360+180],bottom=whole_px[345*360+180];
        uint16_t left=whole_px[180*360+14],right=whole_px[180*360+345];
        CHECK(top!=bottom && left!=right && top!=left && top!=right && bottom!=left && bottom!=right,
              "halo blends different colours around all four sides");
        CHECK(whole_px[344*360+179]==whole_px[344*360+180],
              "the two halo halves meet without a colour seam");
        badge_script_event(sh_,"phase","[\"idle\"]"); run(sh_,20);
        badge_script_event(sh_,"app","[{\"running\":true,\"screen\":true,\"touch\":true,\"frames\":true}]"); run(sh_,20);
        sysbuf[0]=0;
        badge_script_event(sh_,"link","[\"offline\",\"connection lost\"]"); run(sh_,20); badge_script_frame(sh_);
        CHECK(!n_errors && strstr(sysbuf,"layers[\"app+shell\"]") && whole_px[20*360+180]!=0xf81f &&
              whole_px[180*360+180]==0xf81f && !strstr(sysbuf,"home["),
              "connection ring overlays the running app with a transparent centre: %s",errors);
        sysbuf[0]=0;
        badge_script_event(sh_,"link","[\"online\",\"cloud\"]"); run(sh_,20); badge_script_frame(sh_);
        /* The simulation's catalog does not expose an active slot, so its
           online caption still occupies the overlay; the ring must be gone. */
        CHECK(!n_errors && whole_px[20*360+180]==0xf81f,
              "connection recovery removes the error ring: %s",errors);
        badge_script_free(sh_);
        clock_ms=saved_clock;
    }

    /* A forced budget error must unwind a composed frame, not swallow future presents. */
    {
        badge_script_t *guarded=badge_script_new(&h);
        reset();
        presents=0;
        e=badge_script_load(guarded,"frame recovery",
            "local d=use 'display' local original=gfx.present local first=true "
            "on('frame',function() if first then first=false "
            "d.compose(function() gfx.clear(0) gfx.present() while true do end end) "
            "else assert(gfx.present==original) gfx.clear(0x00ff00) gfx.present() end end)");
        badge_script_frame(guarded);
        CHECK(!e && n_errors==1 && presents==0,"interrupted composition publishes no partial frame");
        badge_script_frame(guarded);
        CHECK(n_errors==1 && presents==1 && whole_px[180*360+180]==0x07e0,
              "presentation recovers after frame budget exhaustion: %s",errors);
        reset(); presents=0;
        e=badge_script_load(guarded,"coroutine recovery",
            "local d=use 'display' local original=gfx.present local first=true "
            "on('frame',function() if first then first=false local co=coroutine.create(function() "
            "d.compose(function() gfx.clear(0) gfx.present() while true do end end) end) coroutine.resume(co) "
            "else assert(gfx.present==original) gfx.clear(0x00ff00) gfx.present() end end)");
        badge_script_frame(guarded);
        badge_script_frame(guarded);
        CHECK(!e && n_errors==1 && presents==1,"coroutine budget exhaustion also restores presentation: %s",errors);
        badge_script_free(guarded);
    }

    /* Vary where the hook fires, including the last instructions of cleanup. */
    {
        int lost=0;
        for (int n=1500;n<3100;n++) {
            badge_script_host_t hs=h; hs.frame_step_limit=5000;
            badge_script_t *scope=badge_script_new(&hs);
            reset(); presents=0;
            char code[700];
            snprintf(code,sizeof code,
                "local d=use 'display' local p=gfx.present local first=true "
                "on('frame',function() if first then first=false d.compose(function() "
                "gfx.clear(0) gfx.present() local x=0 for i=1,%d do x=x+i end end) "
                "else assert(gfx.present==p) gfx.clear(0) gfx.present() end end)",n);
            const char *err=badge_script_load(scope,"cleanup boundary",code);
            badge_script_frame(scope);
            int before=presents;
            badge_script_frame(scope);
            if (err || presents!=before+1) lost++;
            badge_script_free(scope);
        }
        CHECK(!lost,"all instruction-limit boundaries restore presentation: %d failures",lost);
    }

    /* the system shell (badge_scripts/lib/shell.lua): its rules, with sys() recorded */
    {
        badge_script_host_t hs = h;
        hs.sys = sy;
        hs.mem_limit = BADGE_SCRIPT_SHELL_MEMORY;
        badge_script_t *sh_ = badge_script_new(&hs);
        reset();
        sysbuf[0] = 0;
        size_t n = 0;
        lib_names[0] = 0;
        char *code = lb("shell", &n, NULL);
        e = badge_script_load(sh_, "shell", code);
        free(code);
        CHECK(!e, "shell.lua loads (with ui, gestures, chrome, facekit): %s", e ? e : "");
        /* Panels load on first open; the picker only in apps. */
        CHECK(!strstr(lib_names, ",apps") && !strstr(lib_names, ",settings") && !strstr(lib_names, ",wifi") &&
              !strstr(lib_names, ",widgets") && !strstr(lib_names, ",keyboard") && !strstr(lib_names, ",picker") &&
              strstr(lib_names, ",facekit"),
              "the shell starts without its panels or the picker: %s", lib_names);
        CHECK(strstr(sysbuf, "supports_updates") != NULL,
              "the shell declares Kept's update review at start, before Kept loads: %s", sysbuf);
        CHECK(badge_script_memory(sh_) < BADGE_SCRIPT_SHELL_MEMORY / 2,
              "the loaded shell leaves half of its memory free: %zu bytes used", badge_script_memory(sh_));
        badge_script_event(sh_, "link", "[\"online\",\"\"]");
        run(sh_, 30);
        presents = 0;
        for (int i = 0; i < 12; i++) { clock_ms += 33; badge_script_tick(sh_); badge_script_frame(sh_); }
        CHECK(presents >= 3 && strstr(sysbuf, "layers[\"shell\"]") && strstr(sent, "shell_started"),
              "the face draws and connection recovery does not animate a wake: %d presents, %s | %s", presents, sysbuf, sent);
        panel_test=true;
        badge_script_event(sh_, "phase", "[\"listening\"]");
        badge_script_event(sh_, "text", "[\"transcript\",\"Old request\"]");
        badge_script_event(sh_, "phase", "[\"thinking\"]");
        badge_script_event(sh_, "link", "[\"offline\",\"connection lost\"]");
        badge_script_event(sh_, "phase", "[\"idle\"]");
        panel_text[0]=0; run(sh_,40); badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Link lost"),"interrupted turn is visible: %s",panel_text);
        clock_ms+=9000; badge_script_frame(sh_);
        badge_script_event(sh_, "link", "[\"online\",\"usb:cloud\"]");
        badge_script_event(sh_, "phase", "[\"idle\"]");
        panel_text[0]=0; run(sh_,40); badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Ask again"),"reconnect offers retry without replay: %s",panel_text);
        badge_script_event(sh_, "phase", "[\"listening\"]");
        badge_script_event(sh_, "phase", "[\"thinking\"]");
        panel_text[0]=0; run(sh_,200); badge_script_frame(sh_);
        CHECK(!strstr(panel_text,"Old request") && !strstr(panel_text,"Ask again"),
              "new turn clears prior transcript and retry");
        badge_script_event(sh_, "phase", "[\"idle\"]");
        badge_script_event(sh_, "message", "[{\"widget\":{\"kind\":\"ask\",\"id\":8,\"question\":\"Ready?\",\"options\":[\"Yes\",\"No\"]}}]");
        run(sh_,40);
        badge_script_event(sh_, "link", "[\"offline\",\"connection lost\"]");
        panel_text[0]=0; run(sh_,40); badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Link lost") && !strstr(panel_text,"Ready?"),"offline cancels a pending question");
        badge_script_event(sh_, "voice_wake", "[false]");
        panel_text[0]=0; run(sh_,40); badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Offline") && !strstr(panel_text,"Connect Wi-Fi"),"offline voice avoids blaming Wi-Fi");
        clock_ms+=7100; badge_script_frame(sh_);
        panel_text[0]=0;
        badge_script_event(sh_, "link", "[\"offline\",\"no Wi-Fi\"]"); run(sh_,40);
        sysbuf[0]=0;
        press_at(sh_,120,270,40);
        press_at(sh_,120,-30,40);
        press_at(sh_,120,227,40);
        press_at(sh_,120,185,40);
        CHECK(!strstr(sysbuf,"panel[0]") && !strstr(sysbuf,"home["),"edge, dot and status taps do not navigate");
        open_connection(sh_);
        CHECK(strstr(panel_text,"no Wi-Fi") && strstr(panel_text,"Close"), "swipe then connection opens diagnostics offline");
        badge_script_event(sh_, "link", "[\"connecting\",\"tiny-device-os.vercel.app\"]"); run(sh_,40);
        badge_script_event(sh_, "link", "[\"pairing\",\"requested\"]"); run(sh_,40);
        badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Cloud: waiting for key") && !strstr(panel_text,"approval"), "request alone is not approval");
        badge_script_event(sh_, "link", "[\"pairing\",\"approval\"]"); run(sh_,1100);
        badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Cloud wants approval") && strstr(panel_text,"Request 1 / 1s") &&
              strstr(panel_text,"Test Net"), "approval wait and timer: %s",panel_text);
        panel_text[0]=0;
        badge_script_event(sh_, "link", "[\"offline\",\"pairing timed out\"]"); run(sh_,40);
        badge_script_event(sh_, "link", "[\"connecting\",\"tiny-device-os.vercel.app\"]"); run(sh_,40);
        badge_script_event(sh_, "link", "[\"pairing\",\"requested\"]"); run(sh_,40);
        badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Request 2") && strstr(panel_text,"pairing timed out"), "retry retains last failure");
        panel_text[0]=0;
        badge_script_event(sh_, "link", "[\"offline\",\"Jarvis does not know this badge\"]"); run(sh_,40);
        badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Badge not registered") && strstr(panel_text,"Pair again")
              && !strstr(sysbuf,"forget"), "key error has guidance and preserves the key");
        sysbuf[0]=0;
        press_at(sh_,160,165,40);
        press_at(sh_,160,165,40);
        CHECK(strstr(panel_text,"Reset pairing?") && !strstr(sysbuf,"forget"),
              "rejected registration opens confirmation and repeat tap preserves key");
        press_at(sh_,58,218,40);
        CHECK(!strstr(sysbuf,"forget"),"cancelling recovery keeps the rejected registration");
        panel_text[0]=0;
        badge_script_event(sh_, "link", "[\"offline\",\"no answer from Jarvis\"]"); run(sh_,40);
        badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Retry now"), "transport failure offers retry");
        press_at(sh_,120,220,40);
        CHECK(strstr(sysbuf,"retry[]") && !strstr(sysbuf,"forget") && strstr(panel_text,"Retry requested"),
              "manual retry preserves the identity: %s / %s",sysbuf,panel_text);
        press_at(sh_,180,220,40); /* Back to quick controls */
        press_at(sh_,200,220,40); /* Close quick controls */
        panel_test=false;
        badge_script_event(sh_, "link", "[\"online\",\"\"]"); run(sh_,40);
        /* Open, preview, return, remove with confirmation, restore, close. */
        const int taps[][2] = {{120,-30},{40,80},{60,190},{120,78},{120,120},{180,180},
                               {180,180},{180,137},{180,160},{40,80},{40,220},{120,220}};
        sysbuf[0] = 0;
        for (size_t t = 0; t < sizeof taps / sizeof *taps; ++t) {
            if(t==0) { open_inbox(sh_); continue; }
            for (int up = 0; up <= 1; ++up) {
                char ev[64];
                snprintf(ev, sizeof ev, "[\"%s\",%d,%d]", up ? "up" : "down", taps[t][0], taps[t][1]);
                finger(sh_, ev);
                run(sh_, t==1 && !up ? 550 : 40);
                badge_script_frame(sh_);
            }
            if (t == 5 || t == 6) CHECK(!strstr(sysbuf, "mark"), "remove requires confirmation");
        }
        CHECK(strstr(sysbuf,"catalog[\"preview\",1]") && strstr(sysbuf,"catalog[\"mark\",1,2]") &&
              strstr(sysbuf,"catalog[\"mark\",1,1]") && !strstr(sysbuf,"talk"), "app directory: %s", sysbuf);
        memset(marks_test,0,sizeof marks_test);
        /* The enlarged footer must not steal the bottom-edge dismiss gesture. */
        logbuf[0]=0;
        open_inbox(sh_);
        finger(sh_, "[\"down\",40,80]"); run(sh_,40);
        finger(sh_, "[\"up\",40,80]"); run(sh_,40);
        finger(sh_, "[\"down\",144,265]"); run(sh_,40);
        finger(sh_, "[\"up\",144,140]"); run(sh_,40);
        CHECK(!strstr(logbuf,"awaiting Trash confirmation") && !marks_test[1], "swipe dismisses safely");
        fail_once=7;
        /* Select across pages, confirm Trash, retry just the failed item. */
        const int batch[][3]={{120,-30,120},{40,80,40},{200,80,40},{40,80,40},
                              {145,242,174},{180,189,180},{180,160,180},{73,209,73},
                              {40,80,40},{120,80,120},{45,220,45},{120,220,120}};
        for(int t=0;t<12;t++) {
            if(t==0) { open_inbox(sh_); continue; }
            for(int up=0;up<=1;up++) {
                char ev[64];
                snprintf(ev,sizeof ev,"[\"%s\",%d,%d]",up?"up":"down",batch[t][up?2:0],batch[t][1]);
                finger(sh_, ev); run(sh_,40);
                for(int n=0;n<4;n++) badge_script_frame(sh_);
            }
            if(t==3) {
                /* Replay the missed footer taps from the badge. Cancel each time. */
                const int misses[][4]={{143,252,143,252},{144,265,144,263},
                                      {160,266,160,257},{147,253,147,253},
                                      {177,253,177,253},{144,266,144,266},
                                      {147,272,147,272},{157,251,157,251}};
                for(int m=0;m<8;m++) {
                    char ev[64];
                    logbuf[0]=0;
                    snprintf(ev,sizeof ev,"[\"down\",%d,%d]",misses[m][0],misses[m][1]);
                    finger(sh_, ev); run(sh_,40);
                    snprintf(ev,sizeof ev,"[\"up\",%d,%d]",misses[m][2],misses[m][3]);
                    finger(sh_, ev); run(sh_,40);
                    CHECK(strstr(logbuf,"awaiting Trash confirmation") && !marks_test[1],
                          "lower ring tap %d opens confirmation only",m);
                    finger(sh_, "[\"down\",50,160]"); run(sh_,40);
                    finger(sh_, "[\"up\",50,160]"); run(sh_,40);
                }
            }
            if(t==4) CHECK(!marks_test[1] && !marks_test[7], "batch removal needs confirmation");
            if(t==5) CHECK(marks_test[1]==2 && !marks_test[7], "partial failure");
            if(t==6) CHECK(marks_test[7]==2 && !marks_test[3], "retry across pages without selecting swipe");
        }
        CHECK(marks_test[2]==1 && marks_test[3]==1 && !marks_test[4], "batch keep");
        /* Two Trash entries, two Kept, three Inbox. An Inbox selection
           must survive cancelling, partial failure and retry in Trash. */
        /* Replay recorded touch misses on Empty Trash, not just its label centre.
           Each first tap must open confirmation; Cancel must preserve every app. */
        const int trash_misses[][2]={{56,245},{58,260},{60,263},{56,247},{54,268},
                                     {51,252},{51,245},{51,254},{58,254},{47,268}};
        open_inbox(sh_); press_at(sh_,200,20,40);
        for(int m=0;m<10;m++) {
            logbuf[0]=0;
            press_at(sh_,trash_misses[m][0],trash_misses[m][1],40);
            CHECK(strstr(logbuf,"awaiting Empty Trash confirmation"),"Empty Trash first tap %d is dispatched",m);
            press_at(sh_,trash_misses[m][0],trash_misses[m][1],40);
            logbuf[0]=0;
            press_at(sh_,50,160,40);
            CHECK(strstr(logbuf,"Apps: dialog\tconfirm") && marks_test[1]==2 && marks_test[7]==2,
                  "Empty Trash recorded tap %d opens confirmation on first tap without deletion: %s",m,logbuf);
        }
        press_at(sh_,193,225,40); /* Close before the next navigation scenario. */
        const int empty[][2]={{120,-30},{40,80},{200,20},{70,220},{70,220},
                              {45,160},{70,220},{180,160},{180,160},
                              {40,20},{50,220},{120,220}};
        fail_once=7;
        for(int t=0;t<12;t++) {
            if(t==0) { open_inbox(sh_); continue; }
            for(int up=0;up<=1;up++) {
                char ev[64];
                snprintf(ev,sizeof ev,"[\"%s\",%d,%d]",up?"up":"down",empty[t][0],empty[t][1]);
                finger(sh_, ev); run(sh_,40);
                for(int n=0;n<4;n++) badge_script_frame(sh_);
            }
            if(t==5) CHECK(marks_test[1]==2 && marks_test[7]==2, "double tap and cancel preserve Trash");
            if(t==7) CHECK(marks_test[1]==3 && marks_test[7]==2, "failed item stays in Trash");
            if(t==8) CHECK(marks_test[1]==3 && marks_test[7]==3 && marks_test[2]==1 &&
                           marks_test[3]==1 && !marks_test[4] && !marks_test[5] && !marks_test[6],
                           "retry deletes only Trash");
        }
        CHECK(marks_test[4]==1 && !marks_test[5], "Inbox selection survives emptying Trash");
        for(int i=1;i<=7;i++) marks_test[i]=1;
        sysbuf[0] = 0;
        finger_event(sh_,"down",120,270,350);
        finger_event(sh_,"move",120,125,20);
        finger_event(sh_,"up",120,125,180);
        finger(sh_, "[\"down\",40,80]"); run(sh_, 550);
        finger(sh_, "[\"up\",40,80]"); run(sh_, 20);
        badge_script_frame(sh_);
        CHECK(strstr(logbuf,"Apps: details") && !strstr(sysbuf,"\"run\""), "hold opens details");
        finger(sh_, "[\"down\",120,10]"); run(sh_, 20);
        finger(sh_, "[\"up\",120,10]"); run(sh_, 20);
        badge_script_frame(sh_);
        sysbuf[0]=0;
        finger(sh_, "[\"down\",216,220]"); run(sh_, 20);
        finger(sh_, "[\"up\",216,220]"); run(sh_, 20);
        CHECK(strstr(sysbuf,"catalog[\"icon_async\",7,0]") && !strstr(sysbuf,"\"run\""), "next button pages without launch");
        sysbuf[0]=0;
        finger(sh_, "[\"down\",24,220]"); run(sh_, 20);
        finger(sh_, "[\"up\",24,220]"); run(sh_, 20);
        CHECK(strstr(sysbuf,"catalog[\"icon_async\",1,0]"), "previous button returns to first page");
        finger(sh_, "[\"down\",200,80]"); run(sh_, 20);
        finger(sh_, "[\"up\",40,80]"); run(sh_, 20);
        CHECK(strstr(sysbuf,"catalog[\"icon_async\",7,0]") && !strstr(sysbuf,"\"run\""), "swipe pages without launch");
        finger(sh_, "[\"down\",40,80]"); run(sh_, 40);
        finger(sh_, "[\"up\",40,80]"); run(sh_, 40);
        badge_script_frame(sh_);
        CHECK(strstr(sysbuf,"catalog[\"run\",7]") && !strstr(sysbuf,"talk") &&
              !strstr(sysbuf,"app_touch"), "edge swipe and launch: %s", sysbuf);
        /* Holding the screen never starts voice input. */
        sysbuf[0] = 0;
        finger(sh_, "[\"down\",120,120]");
        run(sh_, 300);
        finger(sh_, "[\"up\",120,120]");
        run(sh_, 20);
        CHECK(!strstr(sysbuf, "talk["), "screen hold leaves microphone alone: %s", sysbuf);
        /* a tap whose release came late (the timer ran first) is not talk: the shell asks the kernel */
        sysbuf[0] = 0;
        snprintf(input_now, sizeof input_now, "{\"finger\":false,\"key\":false}");
        finger(sh_, "[\"down\",120,120]");
        run(sh_, 300);
        finger(sh_, "[\"up\",120,120]");
        run(sh_, 20);
        snprintf(input_now, sizeof input_now, "{\"finger\":true,\"key\":true}");
        CHECK(!strstr(sysbuf, "talk"), "a late timer does not take a lifted finger for a hold: %s", sysbuf);
        /* The kernel counts clicks. The shell only handles holds. */
        sysbuf[0] = 0;
        badge_script_event(sh_, "key", "[\"down\",0]"); run(sh_, 80);
        badge_script_event(sh_, "key", "[\"up\",80]"); run(sh_, 100);
        badge_script_event(sh_, "key", "[\"down\",0]"); run(sh_, 80);
        badge_script_event(sh_, "key", "[\"up\",80]"); run(sh_, 500);
        CHECK(!strstr(sysbuf, "home[]") && !strstr(sysbuf, "power") && !strstr(sysbuf, "talk"), "the key twice: home: %s", sysbuf);
        sysbuf[0] = 0;
        badge_script_event(sh_, "key", "[\"down\",0]"); run(sh_, 80);
        badge_script_event(sh_, "key", "[\"up\",80]"); run(sh_, 100);
        badge_script_event(sh_, "key", "[\"down\",0]"); run(sh_, 2100);
        CHECK(strstr(sysbuf, "talk[true]") && !strstr(sysbuf, "power") && !strstr(sysbuf, "home"), "second press held: talk: %s", sysbuf);
        badge_script_event(sh_, "key", "[\"up\",2100]"); run(sh_, 20);
        sysbuf[0] = 0;
        badge_script_event(sh_, "key", "[\"down\",0]"); run(sh_, 400);
        press_at(sh_,120,120,40);
        CHECK(!strstr(sysbuf,"talk[false]"),"screen release cannot stop a held physical key");
        badge_script_event(sh_, "key", "[\"up\",400]"); run(sh_, 20);
        CHECK(strstr(sysbuf, "talk[true]") && strstr(sysbuf, "talk[false]"), "the key held: talk: %s", sysbuf);
        sysbuf[0] = 0;
        badge_script_event(sh_, "key", "[\"down\",0]"); run(sh_, 80);
        badge_script_event(sh_, "key", "[\"up\",80]"); run(sh_, 500);
        CHECK(!strstr(sysbuf, "power"), "the key once: sleep: %s", sysbuf);
        /* A bottom pull moves the panel in pixels. It never stops the app. */
        sysbuf[0] = 0;
        finger(sh_, "[\"down\",120,270]"); run(sh_, 20);
        finger(sh_, "[\"move\",120,230]"); run(sh_, 20);
        finger(sh_, "[\"move\",121,200]"); run(sh_, 20);
        finger(sh_, "[\"up\",121,200]"); run(sh_, 300);
        badge_script_frame(sh_);
        CHECK(strstr(sysbuf,"panel[320]") && strstr(sysbuf,"panel[290]") && strstr(sysbuf,"panel[0]") &&
              !strstr(sysbuf,"home[") && !strstr(sysbuf,"talk"),"Kept tracks a bottom drag");
        press_at(sh_,120,220,40);
        /* an app that shows something and reads touch: its layer, and the finger on its square is its own */
        sysbuf[0] = 0;
        badge_script_event(sh_, "app", "[{\"running\":true,\"screen\":true,\"touch\":true,\"frames\":true}]");
        for (int i = 0; i < 3; i++) { clock_ms += 33; badge_script_tick(sh_); badge_script_frame(sh_); }
        finger(sh_, "[\"down\",50,60]"); run(sh_, 20);
        finger(sh_, "[\"move\",55,60]"); run(sh_, 400);
        finger(sh_, "[\"up\",55,60]"); run(sh_, 20);
        CHECK(strstr(sysbuf, "layers[\"app") && strstr(sysbuf, "app_touch[true,50,60]") && strstr(sysbuf, "app_touch[true,55,60]")
              && strstr(sysbuf, "app_touch[false,55,60]") && !strstr(sysbuf, "talk"),
              "the app's layer; a press on its square is its own (no talking): %s", sysbuf);
        sysbuf[0] = 0;
        finger(sh_, "[\"down\",120,-30]"); run(sh_, 300);   /* the ring above the square */
        finger(sh_, "[\"up\",120,-30]"); run(sh_, 20);
        CHECK(!strstr(sysbuf,"talk") && strstr(sysbuf,"app_touch[true,120,-30]") && strstr(sysbuf,"app_tap[\"tap\",120,-30]"),
              "a tap above the square is the touch app's own (it paints the whole screen), never the mic: %s", sysbuf);
        sysbuf[0] = 0;
        badge_script_event(sh_, "phase", "[\"speaking\"]");
        for (int i = 0; i < 3; i++) { clock_ms += 33; badge_script_tick(sh_); badge_script_frame(sh_); }
        badge_script_event(sh_, "phase", "[\"idle\"]");
        for (int i = 0; i < 3; i++) { clock_ms += 33; badge_script_tick(sh_); badge_script_frame(sh_); }
        CHECK(!strstr(sysbuf, "layers[\"shell\"]") && strstr(sysbuf, "layers[\"app+shell\"]") && strstr(sysbuf,"layers[\"app\"]"), "Jarvis speaking: ring over app, then clear: %s", sysbuf);
        sysbuf[0] = 0;
        finger(sh_, "[\"down\",30,40]"); run(sh_, 50);
        finger(sh_, "[\"up\",30,40]"); run(sh_, 20);
        CHECK(strstr(sysbuf, "app_tap[\"tap\",30,40]"), "a tap goes to the app's on(\"touch\"): %s", sysbuf);
        sysbuf[0]=0;
        press_at(sh_,180,40,40);
        CHECK(strstr(sysbuf,"app_tap[\"tap\",180,40]"),"rapid taps on separate buttons remain taps");
        press_at(sh_,185,41,40);
        CHECK(strstr(sysbuf,"app_tap[\"double_tap\",185,41]"),"nearby second tap is a double");
        sysbuf[0]=0;
        badge_script_finger(sh_,1,50,60); run(sh_,300);
        badge_script_finger(sh_,0,50,60); clock_ms+=450; run(sh_,10);
        CHECK(strstr(sysbuf,"app_tap[\"tap\",50,60]") && !strstr(sysbuf,"talk"),
              "delayed release uses physical press time and never opens mic");
        /* A question owns the screen and input, even above a running app. */
        sysbuf[0]=sent[0]=0;
        badge_script_event(sh_, "message", "[{\"widget\":{\"kind\":\"ask\",\"id\":9,\"question\":\"Ready?\",\"options\":[\"Yes\",\"No\"]}}]");
        run(sh_,50); badge_script_frame(sh_);
        press_at(sh_,120,220,50);
        CHECK(strstr(sent,"widget_closed") && strstr(sent,"cancel") && !strstr(sysbuf,"app_touch") &&
              strstr(sysbuf,"layers[\"app"),"cancel question returns to app: %s",sysbuf);
        sysbuf[0]=0;
        finger_event(sh_,"down",120,270,600);
        finger_event(sh_,"up",120,180,190);
        CHECK(strstr(sysbuf,"panel[270]") && !strstr(sysbuf,"talk") && !strstr(sysbuf,"home[") &&
              strstr(sysbuf,"app_touch[false,120,270,true]") && !strstr(sysbuf,"app_tap"),
              "a rim swipe: the app's press is cancelled once it is a pull; no tap, no mic: %s", sysbuf);
        /* Reverse while closing, then close from the top of Kept. */
        sysbuf[0]=0;
        finger_event(sh_,"down",40,80,30);
        finger_event(sh_,"move",40,210,30);
        finger_event(sh_,"up",40,150,180);
        CHECK(strstr(sysbuf,"panel[130]") && strstr(sysbuf,"panel[0]") &&
              !strstr(sysbuf,"panel[false]") && !strstr(sysbuf,"\"run\""),"cancel dismissal without launching");
        finger_event(sh_,"down",120,-20,30);
        finger_event(sh_,"up",120,120,180);
        CHECK(strstr(sysbuf,"panel[false]") && strstr(sysbuf,"layers[\"app"),"drag down returns to app");
        /* Pull controls down and retract without opening Inbox or tapping the app. */
        sysbuf[0]=0;
        finger_event(sh_,"down",120,-40,420);
        finger_event(sh_,"move",120,70,20);
        finger_event(sh_,"up",120,-39,180);
        CHECK(strstr(sysbuf,"panel[-250]") && strstr(sysbuf,"panel[false]") && strstr(sysbuf,"app_touch[false,120,-40,true]") &&
              !strstr(sysbuf,"app_tap") && !strstr(sysbuf,"talk"),"retract top pull to cancel: %s", sysbuf);
        panel_test=true; panel_text[0]=sysbuf[0]=0;
        finger_event(sh_,"down",120,-40,30);
        finger_event(sh_,"move",120,80,20);
        finger_event(sh_,"up",120,160,180);
        CHECK(strstr(panel_text,"Quick controls") && strstr(panel_text,"Battery") &&
              strstr(panel_text,"Brightness") && !strstr(sysbuf,"backlight[60]"),"release opens controls only");
        panel_text[0]=0;
        badge_script_event(sh_,"phase","[\"listening\"]");
        badge_script_tick(sh_);badge_script_frame(sh_);
        CHECK(strstr(panel_text,"Mic on") && whole_px[30*360+100]==0x0883,
              "panel voice status uses the reserved indicator without covering its heading");
        badge_script_event(sh_,"phase","[\"idle\"]");
        badge_script_tick(sh_);badge_script_frame(sh_);
        finger_event(sh_,"down",120,232,20);
        finger_event(sh_,"up",120,207,20);
        CHECK(speaker_percent==0,"rolling inside Mute does not dismiss the panel");
        press_at(sh_,120,218,20);
        finger_event(sh_,"down",157,218,20);
        finger_event(sh_,"move",159,218,20);
        finger_event(sh_,"up",157,218,20);
        CHECK(speaker_percent==0,"tiny gap excursion returning to Mute activates");
        finger_event(sh_,"down",157,218,20);
        finger_event(sh_,"up",159,218,20);
        CHECK(speaker_percent==70,"small release drift preserves captured Mute");
        press_at(sh_,120,218,20);
        press_at(sh_,120,218,20);
        finger_event(sh_,"down",120,200,20);
        finger_event(sh_,"move",120,188,20);
        finger_event(sh_,"up",120,200,20);
        CHECK(speaker_percent==0,"gap excursion can return to the captured button");
        press_at(sh_,120,218,20);
        finger_event(sh_,"down",120,218,20);
        finger_event(sh_,"move",180,218,20);
        finger_event(sh_,"up",120,218,20);
        CHECK(speaker_percent==70,"crossing Close cancels Mute even after returning");
        int before_quick=presents;
        run(sh_,1200); badge_script_frame(sh_);
        CHECK(presents==before_quick,"unchanged quick controls do no display work");
        battery_pct--;
        run(sh_,1200); badge_script_frame(sh_);
        CHECK(presents==before_quick+1 && presented[1]>=309,"only battery footer repainted");
        battery_pct++;
        press_at(sh_,42,159,40);
        CHECK(strstr(sysbuf,"backlight[20]"),"explicit preset changes brightness");
        press_at(sh_,120,219,40);
        CHECK(speaker_percent==0,"mute speaker from quick controls");
        press_at(sh_,197,79,40); press_at(sh_,110,170,40);
        CHECK(speaker_percent==70,"unmute restores previous level across panels");
        press_at(sh_,185,110,40); press_at(sh_,120,220,40);
        CHECK(speaker_percent==80 && !strstr(sysbuf,"talk[") && !strstr(sysbuf,"panel[false]"),
              "speaker adjustment and Back keep the app covered and leave the mic alone");
        finger_event(sh_,"down",180,215,40);
        finger_event(sh_,"up",180,60,180);
        CHECK(strstr(sysbuf,"panel[-155]") && strstr(sysbuf,"panel[false]") &&
              !strstr(sysbuf,"home["),"reverse controls to resume");
        /* At 100ms the visible mute row overlaps its resting target. */
        finger_event(sh_,"down",120,-40,20);
        finger_event(sh_,"up",120,160,100);
        press_at(sh_,120,212,20);
        CHECK(speaker_percent==0,"tap during final settling frames reaches visible mute");
        press_at(sh_,120,219,20);
        finger_event(sh_,"down",180,215,30);
        finger_event(sh_,"up",180,60,180);
        finger_event(sh_,"down",120,-40,20);
        finger_event(sh_,"up",120,160,10);
        press_at(sh_,120,212,30);
        CHECK(speaker_percent==80,"tap outside moving panel never reaches future mute button");
        run(sh_,160);badge_script_frame(sh_);
        finger_event(sh_,"down",180,215,30);
        finger_event(sh_,"up",180,60,180);
        panel_test=false;

        /* a widget (badge_show): drawn instead of the face; a tap closes it, and Jarvis is told */
        badge_script_event(sh_, "app", "[{\"running\":true,\"screen\":false,\"touch\":false,\"frames\":false}]");
        reset();
        badge_script_event(sh_, "message", "[{\"widget\":{\"kind\":\"card\",\"id\":7,\"title\":\"Tea\",\"text\":\"ready\"}}]");
        for (int i = 0; i < 3; i++) { clock_ms += 33; badge_script_tick(sh_); badge_script_frame(sh_); }
        finger(sh_, "[\"down\",120,120]"); run(sh_, 50);
        finger(sh_, "[\"up\",120,120]"); run(sh_, 20);
        CHECK(strstr(sent, "widget_closed={\"id\":7,\"why\":\"tap\"}") || strstr(sent, "widget_closed={\"why\":\"tap\",\"id\":7}"),
              "a card, closed by a tap: %s", sent);
        /* A countdown keeps running behind the grid without covering its live targets. */
        sent[0]=0;
        badge_script_event(sh_,"message","[{\"widget\":{\"kind\":\"countdown\",\"id\":8,\"seconds\":2}}]");
        run(sh_,40); badge_script_frame(sh_);
        open_inbox(sh_);
        drawn[0]=0;
        run(sh_,2050); badge_script_frame(sh_);
        CHECK(!drawn[0] && strstr(sent,"widget_done"),"timer finishes behind Apps");
        press_at(sh_,120,20,40); /* Kept */
        press_at(sh_,40,80,550);
        press_at(sh_,45,188,40); /* More */
        press_at(sh_,90,145,40); /* Rename */
        press_at(sh_,40,90,40); press_at(sh_,60,90,40); press_at(sh_,200,220,40);
        for (int n=0;n<4;n++) badge_script_frame(sh_);
        CHECK(!strcmp(saved_label[1],"\"a\""),"rename saves the selected app only");
        press_at(sh_,120,10,40); press_at(sh_,122,275,40);
        press_at(sh_,120,120,40); /* dismiss timer */
        sysbuf[0]=0;
        open_connection(sh_); press_at(sh_,200,222,40);
        finger_event(sh_,"down",120,-40,30);
        finger_event(sh_,"up",120,160,180);
        press_at(sh_,40,218,40);   /* Settings */
        press_at(sh_,120,20,40);   /* Wi-Fi & Jarvis */
        press_at(sh_,120,20,40);   /* Jarvis */
        press_at(sh_,120,182,40);  /* Advanced */
        press_at(sh_,175,177,40);  /* Reset pairing */
        press_at(sh_,175,177,40);  /* Repeat the same press on the new screen. */
        CHECK(!strstr(sysbuf,"forget"),"repeating Reset pairing cannot erase the key");
        finger_event(sh_,"down",175,220,40);
        finger_event(sh_,"move",105,220,40);
        finger_event(sh_,"up",175,220,40);
        CHECK(!strstr(sysbuf,"forget"),"holding status or dragging out of Erase key preserves pairing");
        press_at(sh_,175,220,40);
        CHECK(strstr(sysbuf,"forget[]"),"only an explicit confirmation resets pairing");
        wifi_test=true;
        open_connection(sh_); press_at(sh_,30,220,40);
        sysbuf[0]=0;
        finger_event(sh_,"down",90,60,40);
        network_changed=true;
        run(sh_,1200); badge_script_frame(sh_);
        finger_event(sh_,"up",90,60,40);
        CHECK(!strstr(sysbuf,"wifi_join"),"network reorder during press never joins another SSID");
        press_at(sh_,90,60,40);
        CHECK(strstr(sysbuf,"wifi_join[\"other\""),"fresh tap joins the displayed SSID");
        wifi_test=network_changed=false;
        CHECK(n_errors == 0, "no shell errors: %s", errors);
        badge_script_free(sh_);
    }

    /* gfx takes fractional coordinates (rounded down); a frame that keeps failing is reported once */
    reset();
    e = badge_script_load(s, "frac", "gfx.rect(10.7, 20.2, 3.5, 2.9, '#ff0000') gfx.present()");
    CHECK(!e && shown_px[20 * 240 + 10] == 0xf800 && shown_px[20 * 240 + 13] == 0, "fractions are floored: %s %04x", e ? e : "", shown_px[20 * 240 + 10]);
    reset();
    e = badge_script_load(s, "badframe", "local k = 0 on('frame', function() k = k + 1 if k > 3 then return end oops() end)");
    for (int i = 0; i < 6; i++) { clock_ms += 16; badge_script_frame(s); }
    CHECK(!e && n_errors == 1, "a frame failing again and again: reported once (%d)", n_errors);
    reset();
    e = badge_script_load(s, "badframe2", "local k = 0 on('frame', function() k = k + 1 if k == 2 then return end oops() end)");
    for (int i = 0; i < 4; i++) { clock_ms += 16; badge_script_frame(s); }
    CHECK(!e && n_errors == 2, "after a frame that worked, a new failure is reported again (%d)", n_errors);

    /* the canvas: the square in the middle by default (gfx.clear also fills the ring), the whole round
       screen after gfx.canvas(360); text of any size */
    reset();
    e = badge_script_load(s, "canvas", "print('c', gfx.canvas()) gfx.clear('#0000ff') gfx.rect(0, 0, 2, 2, '#ff0000') gfx.present()");
    CHECK(!e && strstr(logbuf, "c\t240") && whole_px[0] == 0x001f && whole_px[60 * 360 + 60] == 0xf800 && shown_px[0] == 0xf800,
          "the square by default; clear fills the ring: %s %04x %04x", e ? e : "", whole_px[0], whole_px[60 * 360 + 60]);
    e = badge_script_load(s, "round", "gfx.canvas(360) gfx.clear('black') gfx.rect(0, 0, 2, 2, '#ff0000') gfx.rect(358, 358, 2, 2, '#00ff00') gfx.present()");
    CHECK(!e && whole_px[0] == 0xf800 && whole_px[359 * 360 + 359] == 0x07e0, "gfx.canvas(360): the whole screen: %s %04x %04x",
          e ? e : "", whole_px[0], whole_px[359 * 360 + 359]);
    e = badge_script_load(s, "badcanvas", "gfx.canvas(300)");
    CHECK(e && strstr(e, "360"), "a canvas is 360 or 240: %s", e ? e : "");
    e = badge_script_load(s, "bigtext", "print('w', gfx.text(0, 0, 'TEST', 'white', 120), gfx.text(0, 0, 'x', 'white', 999))");
    CHECK(!e && strstr(logbuf, "w\t240\t100"), "text of any size (8 to 200): %s %s", e ? e : "", logbuf);

    /* syntax error: nothing runs */
    reset();
    e = badge_script_load(s, "bad", "this is not lua");
    CHECK(e && (strstr(e, "syntax error") || strstr(e, "expected")), "syntax: %s", e ? e : "(none)");
    CHECK(!badge_script_running(s), "not running after a syntax error");

    /* runtime error at the top level */
    reset();
    e = badge_script_load(s, "boom", "error('nope')");
    CHECK(e && strstr(e, "nope"), "top-level error: %s", e ? e : "");

    reset();
    e = badge_script_load(s, "large turn", "local n=0 for i=1,2000000 do n=n+i end "
                          "assert(n==2000001000000 and perf().instructions>200)");
    CHECK(!e, "bounded computation above the old app budget completes: %s", e ? e : "");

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
    /* ... and in a handler: the badge carries on, the next event runs again */
    reset();
    e = badge_script_load(s, "slow", "n = 0 on('phase', function(p) n = n + 1 if p == 'spin' then while true do end end send('phase', {p, n}) end)");
    CHECK(!e, "slow load");
    badge_script_event(s, "phase", "[\"spin\"]");
    badge_script_event(s, "phase", "[\"idle\"]");
    run(s, 10);
    CHECK(n_errors == 1 && strstr(errors, "on phase") && strstr(errors, "too long"), "handler loop: %s", errors);
    CHECK(strstr(sent, "phase=[\"idle\",2]"), "next event still runs: %s", sent);

    /* memory */
    reset();
    e = badge_script_load(s, "mem", "local t = {} for i = 1, 1e7 do t[i] = ('x'):rep(100) .. i end");
    CHECK(e && strstr(e, "memory"), "memory bomb: %s", e ? e : "(none)");
    reset();
    e = badge_script_load(s, "mem2", "local s = ('x'):rep(10 * 1024 * 1024)");
    CHECK(e && strstr(e, "memory"), "huge string: %s", e ? e : "(none)");

    /* sandbox */
    reset();
    e = badge_script_load(s, "sb",
        "send('sb', {io = io == nil, os = os == nil, load = load == nil, require = require == nil, "
        "dofile = dofile == nil, debug = debug == nil, package = package == nil, dump = string.dump == nil, "
        "gc = collectgarbage == nil, math = math.floor(2.5), utf8 = utf8.len('héllo'), fmt = ('%05.1f'):format(3.14159)})");
    CHECK(!e, "sandbox load: %s", e ? e : "");
    CHECK(strstr(sent, "\"io\":true") && strstr(sent, "\"os\":true") && strstr(sent, "\"load\":true") &&
          strstr(sent, "\"require\":true") && strstr(sent, "\"debug\":true") && strstr(sent, "\"package\":true") &&
          strstr(sent, "\"dump\":true") && strstr(sent, "\"gc\":true") && strstr(sent, "\"math\":2") &&
          strstr(sent, "\"utf8\":5") && strstr(sent, "003.1"), "sandbox: %s", sent);
    reset();
    e = badge_script_load(s, "bc", "\x1bLua\x54\x00");
    CHECK(e && strstr(e, "binary"), "bytecode refused: %s", e ? e : "(none)");

    /* timers */
    reset();
    e = badge_script_load(s, "t", "n = 0 id = every(100, function() n = n + 1 if n == 3 then cancel(id) send('every', n) end end) "
                                  "after(250, function() send('after', now()) end)");
    CHECK(!e, "timers load");
    uint32_t t0 = clock_ms;
    run(s, 1000);
    char want[64];
    snprintf(want, sizeof want, "after=%u;", (unsigned)(t0 + 250));
    CHECK(strstr(sent, "every=3;") && strstr(sent, want), "timers: %s (want %s)", sent, want);
    CHECK(!strstr(sent, "every=4"), "cancelled");
    reset();
    e = badge_script_load(s, "tf", "n = 0 every(50, function() n = n + 1 send('n', n) error('boom') end) "
                                   "every(50, function() if n > 0 then send('other', 1) end end)");
    run(s, 500);
    CHECK(!e && n_errors == 1 && strstr(sent, "n=1;") && !strstr(sent, "n=2;") && strstr(sent, "other=1;") &&
          badge_script_running(s), "a failing every() stops, once, the others go on: %d %s", n_errors, sent);

    /* events with JSON arguments, messages */
    reset();
    e = badge_script_load(s, "ev", "on('message', function(d) send('echo', {n = d.n * 2, list = d.list, name = d.who.name}) end) "
                                   "on('text', function(k, t) send('text', k .. ':' .. t) end)");
    badge_script_event(s, "message", "[{\"n\": 21, \"list\": [1, 2, 3], \"who\": {\"name\": \"Jarvis\"}}]");
    badge_script_event(s, "text", "[\"reply\", \"hello\"]");
    run(s, 10);
    CHECK(strstr(sent, "echo={") && strstr(sent, "\"n\":42") && strstr(sent, "\"list\":[1,2,3]") && strstr(sent, "\"name\":\"Jarvis\""),
          "message: %s", sent);
    CHECK(strstr(sent, "text=\"reply:hello\""), "text: %s", sent);

    /* An app with nothing left to animate returns false from on('frame'): no Lua runs until its next
       other callback (a touch, finger, gesture, message or timer); then frames resume. */
    reset();
    e = badge_script_load(s, "idle", "n=0 on('frame',function() n=n+1 if n>=3 then return false end end) "
                                    "on('message',function() print('frames', n) end)");
    CHECK(!e, "idle frames load: %s", e ? e : "");
    for (int i = 0; i < 6; i++) badge_script_frame(s);      /* the third returns false: the rest are skipped */
    badge_script_event(s, "message", "[1]"); badge_script_tick(s);
    for (int i = 0; i < 4; i++) badge_script_frame(s);      /* resumed: one runs, returns false again */
    badge_script_event(s, "message", "[2]"); badge_script_tick(s);
    CHECK(strstr(logbuf, "frames\t3\n") && strstr(logbuf, "frames\t4\n"),
          "frames pause after one returns false and resume on the next callback: %s", logbuf);

    /* the script's line is taken back when it goes; there is no light() (no side lighting) and no face():
       a face is something an app draws, like any picture */
    reset();
    e = badge_script_load(s, "fl", "show('hi', 0) print('light', light, 'face', face)");
    CHECK(!e && !strncmp(shown, "hi|", 3) && strstr(logbuf, "light\tnil\tface\tnil"), "a line, no light() or face(): %s %s", shown, logbuf);
    e = badge_script_load(s, "other", "x = 1");
    CHECK(!strncmp(shown, "(none)", 6), "released on reload: %s", shown);

    /* removing the script */
    e = badge_script_load(s, "fl", "show('bye', 0)");
    e = badge_script_load(s, NULL, "");
    CHECK(!e && !badge_script_running(s) && !strncmp(shown, "(none)", 6), "unload");

    /* too large */
    char *big = malloc(BADGE_SCRIPT_MAX_CODE + 10);
    memset(big, ' ', BADGE_SCRIPT_MAX_CODE + 9);
    big[BADGE_SCRIPT_MAX_CODE + 9] = 0;
    e = badge_script_load(s, "big", big);
    CHECK(e && strstr(e, "too large"), "too large: %s", e ? e : "");
    free(big);

    /* the event queue holds 16 */
    reset();
    badge_script_load(s, "q", "n = 0 on('phase', function() n = n + 1 end) on('link', function() send('n', n) end)");
    for (int i = 0; i < 30; i++) badge_script_event(s, "phase", "[\"x\"]");
    run(s, 10);
    badge_script_event(s, "link", "[\"online\", \"\"]");
    run(s, 10);
    CHECK(strstr(sent, "n=15;"), "queue cap (16 incl. start): %s", sent);

    reset();
    badge_script_load(s,"tap queue","on('touch',function(k,x,y) print(k..' '..x..' '..y) end)");
    for (int i=0;i<16;i++) badge_script_event(s,"phase",NULL);
    CHECK(badge_script_tap(s,true,80,120),"reserve app tap behind messages");
    run(s,10);
    CHECK(strstr(logbuf,"double_tap 80 120"),"queued app tap reaches Lua with position");

    reset();
    badge_script_load(s,"burst",
        "local n=0 on('finger',function(k) if k=='up' then n=n+1 end end) "
        "on('key',function(k) if k=='up' then print('received '..n) end end)");
    for (int i=0;i<16;i++) badge_script_event(s,"phase",NULL);
    CHECK(!badge_script_event(s,"app",NULL),"full message queue asks sender to retry");
    badge_script_key(s,true,0);
    for (int i=0;i<7;i++) {
        badge_script_finger(s,1,40,80);
        badge_script_finger(s,0,40,80);
    }
    badge_script_key(s,false,50);
    run(s,10);
    CHECK(strstr(logbuf,"received 7"),"all seven taps and key release survive a full message queue");

    reset();
    badge_script_load(s,"input",
        "local peak=0 on('finger',function(k,x,y) peak=math.max(peak,y) "
        "if k~='move' then print(k..y..'/'..peak) end end) "
        "on('key',function(k,ms) print('key'..k..ms) end)");
    for (int i=0;i<16;i++) badge_script_event(s,"phase",NULL);
    badge_script_key(s,true,0);
    badge_script_finger(s,1,120,0);
    for (int i=1;i<=96;i++) badge_script_finger(s,2,120,i);
    for (int i=95;i>=40;i--) badge_script_finger(s,2,120,i);
    badge_script_finger(s,0,120,40);
    badge_script_key(s,false,350);
    run(s,10);
    CHECK(strstr(logbuf,"up40/96") && strstr(logbuf,"keyup350"),
          "reversed swipe keeps peak and both releases behind full queue: %s",logbuf);
    reset();
    badge_script_finger(s,1,0,0);
    for (int i=0;i<96;i++) badge_script_finger(s,2,i%2,i);
    badge_script_finger(s,0,0,0);
    run(s,10);
    CHECK(badge_script_input_losses(s)>0 && strstr(logbuf,"cancel") && !strstr(logbuf,"up"),"overflow cancels instead of tapping: %s",logbuf);
    badge_script_finger(s,1,0,1);
    badge_script_finger(s,0,0,1);
    run(s,10);
    CHECK(strstr(logbuf,"up1/96"),"next press works after cancellation");

    /* a backtracking pattern runs in C, where the count hook does not: its steps count too */
    reset();
    e = badge_script_load(s, "pat", "local s = ('a'):rep(3000) return s:find('.-.-.-.-b')");
    CHECK(e && strstr(e, "too long") && strstr(e, "pattern"), "pattern stopped: %s", e ? e : "(none)");

    /* nested C calls stop at the C-call limit with an error, not a stack overflow */
    reset();
    e = badge_script_load(s, "cs", "local function f(n) local ok, m = pcall(f, n + 1) return ok and m or n end "
                                   "local d = f(1) local g = 0 "
                                   "local function h(x) g = g + 1 return (string.gsub('a', 'a', h)) end "
                                   "local ok, m = pcall(h, 1) send('cs', {d = d, ok = ok, m = tostring(m):match('stack overflow') ~= nil})");
    CHECK(!e && strstr(sent, "\"ok\":false") && strstr(sent, "\"m\":true"), "C stack: %s %s", e ? e : "", sent);

    /* an event when the script's memory is full: an error for that event, the badge carries on */
    reset();
    e = badge_script_load(s, "full", "t = {} on('message', function(d) send('got', #d) end) "
                                     "on('link', function() t = nil send('freed', 1) end) "
                                     "pcall(function() for i = 1, 1e7 do t[i] = ('x'):rep(200) .. i end end)");
    CHECK(!e, "full load: %s", e ? e : "");
    char big_arg[6000] = "[\"";
    memset(big_arg + 2, 'y', 5000);
    strcpy(big_arg + 5002, "\"]");
    badge_script_event(s, "message", big_arg);
    badge_script_event(s, "link", "[\"online\", \"\"]");
    badge_script_event(s, "message", "[\"abc\"]");
    run(s, 10);
    CHECK(n_errors >= 1 && strstr(errors, "on message") && strstr(errors, "memory") && strstr(sent, "freed=1;")
          && strstr(sent, "got=3;"), "memory full: %s / %s", errors, sent);

    /* send(): what JSON cannot hold becomes null, no Lua error (no leak), valid UTF-8, a size cap */
    reset();
    e = badge_script_load(s, "js", "local t = {} local c = t for i = 1, 20 do c.x = {} c = c.x end "
                                   "local cyc = {} cyc.me = cyc "
                                   "send('deep', t) send('cyc', cyc) send('fn', {f = print, n = 1}) "
                                   "send('utf', '\\xff\\xfeok \\xe4\\xbd\\xa0') send('key', {['\\xff'] = 1, [2.5] = 2}) "
                                   "send('big', ('x'):rep(20000))");
    CHECK(e && strstr(e, "too large"), "big send refused: %s", e ? e : "(none)");
    CHECK(strstr(sent, "deep={\"x\":{\"x\":{\"x\":{\"x\":{\"x\":{\"x\":{\"x\":{\"x\":null}}}}}}}}")
          && strstr(sent, "cyc={\"me\":{\"me\":") && strstr(sent, "fn={") && strstr(sent, "\"n\":1")
          && strstr(sent, "utf=\"??ok \xe4\xbd\xa0\"") && strstr(sent, "\"?\":1") && strstr(sent, "\"2.5\":2"),
          "json: %s", sent);
    reset();
    e = badge_script_load(s, "e8", "error('bad \\xff byte')");
    CHECK(e && strstr(errors, "bad ? byte"), "error text is valid UTF-8: %s", errors);

    /* send(): 20 at once, then 10 a second; false when refused */
    reset();
    e = badge_script_load(s, "rate", "local n = 0 for i = 1, 30 do if send('r', i) then n = n + 1 end end "
                                     "after(1000, function() local m = 0 for i = 1, 30 do if send('s', i) then m = m + 1 end end "
                                     "print('rate', n, m) end)");
    run(s, 1010);
    CHECK(!e && strstr(logbuf, "rate\t20\t10"), "rate: %s", logbuf);
    reset();
    send_refuses = true;
    e = badge_script_load(s, "refused", "print('queued', send('x', 1))");
    send_refuses = false;
    CHECK(!e && strstr(logbuf, "queued\tfalse"), "host refuses: %s", logbuf);

    /* a delay too long for the 32-bit clock is clamped, not wrapped to "now" */
    reset();
    e = badge_script_load(s, "far", "after(1e12, function() send('fired', 1) end)");
    run(s, 200);
    CHECK(!e && !strstr(sent, "fired"), "far timer: %s", sent);

    /* Real board complexity, using the badge's production call/frame budgets. */
    {
        badge_script_host_t hs=h;
        hs.step_limit=BADGE_SCRIPT_STEP_LIMIT; hs.frame_step_limit=BADGE_SCRIPT_FRAME_STEPS;
        badge_script_t *board=badge_script_new(&hs);
        char code[14000];
        FILE *f=fopen(LIB_DIR "/../../tests/fixtures/xiangqi_board.lua","rb");
        size_t n=f ? fread(code,1,sizeof(code)-128,f) : 0;
        if(f) fclose(f);
        code[n]=0;
        strcat(code,"\non('frame',function() paint() print('board_budget',perf().instructions,perf().draw_pixels) end)");
        reset(); presents=0;
        e=badge_script_load(board,"xiangqi",code);
        CHECK(n && !e && presents==1,"Chinese chess: 32 labelled pieces and board exceed 64 commands: %s",e?e:"");
        if(!e) {
            uint16_t before=whole_px[76*360+76];
            badge_script_tap(board,false,72,72); badge_script_tick(board);
            CHECK(whole_px[76*360+76]!=before,"chess tap selects a piece on first event");
            reset(); presents=0; badge_script_frame(board);
            CHECK(!n_errors && presents==1,"chess full redraw fits 60000 instructions: %s",errors);
            printf("chess benchmark: %s",logbuf);
            ring_preview("xiangqi-native");
        }
        badge_script_free(board);
        board=badge_script_new(&hs);
        f=fopen(LIB_DIR "/../../tests/fixtures/xiangqi.lua","rb");
        n=f ? fread(code,1,sizeof(code)-3000,f) : 0;
        if(f) fclose(f);
        code[n]=0;
        strcat(code,
            "\non('message',function(step) "
            "if step==1 then assert(selected==12 and turn==1) "
            "elseif step==2 then assert(pieces[12].row==4 and selected==nil and turn==2 and #history==1) "
            "elseif step==3 then assert(pieces[28].row==5 and turn==1 and #history==2) "
            "elseif step==4 then assert(pieces[12].row==5 and not pieces[28].alive and turn==2 and #history==3) "
            "elseif step==5 then assert(pieces[12].row==4 and pieces[28].alive and turn==1 and #history==2) "
            "elseif step==6 then assert(pieces[12].row==4 and turn==1 and selected==12 and #history==2) "
            "elseif step==7 then "
            "assert(not legal(1,0,6)) assert(legal(2,0,2)) assert(not legal(2,3,1)) "
            "assert(legal(3,4,2)) assert(not legal(3,4,6)) assert(legal(4,4,1)) "
            "assert(not legal(4,2,1)) assert(not legal(5,4,3)) "
            "assert(legal(10,1,9)) assert(not legal(10,1,7)) "
            "pieces[14].alive=false pieces[30].alive=false assert(checked(1) and checked(2)) "
            "end end)");
        reset(); presents=0;
        e=badge_script_load(board,"playable xiangqi",code);
        CHECK(n && !e && presents==1,"interactive chess loads within production limits: %s",e?e:"");
        if(!e) {
            uint16_t before=whole_px[136*360+82];
            badge_script_tap(board,false,18,73); badge_script_tick(board);
            badge_script_event(board,"message","[1]"); badge_script_tick(board);
            CHECK(!n_errors && whole_px[136*360+82]!=before,"chess selection paints on first tap: %s",errors);
            badge_script_tap(board,true,18,91); badge_script_tick(board);
            badge_script_event(board,"message","[2]"); badge_script_tick(board);
            CHECK(!n_errors && whole_px[136*360+82]==0xf6d4,"rapid second contact moves and erases the old piece: %s",errors);
            badge_script_tap(board,false,18,127); badge_script_tick(board);
            badge_script_tap(board,true,18,109); badge_script_tick(board);
            badge_script_event(board,"message","[3]"); badge_script_tick(board);
            badge_script_tap(board,false,18,91); badge_script_tick(board);
            badge_script_tap(board,true,18,109); badge_script_tick(board);
            badge_script_event(board,"message","[4]"); badge_script_tick(board);
            CHECK(!n_errors,"alternating turns and capture change the actual board state: %s",errors);
            badge_script_tap(board,false,120,222); badge_script_tick(board);
            badge_script_event(board,"message","[5]"); badge_script_tick(board);
            badge_script_tap(board,false,18,91); badge_script_tick(board);
            badge_script_tap(board,true,18,73); badge_script_tick(board);
            badge_script_event(board,"message","[6]"); badge_script_tick(board);
            CHECK(!n_errors,"undo restores captured piece; illegal backward pawn move preserves turn and board: %s",errors);
            badge_script_event(board,"message","[7]"); badge_script_tick(board);
            CHECK(!n_errors,"piece movement, blocking, cannon screens, palace and facing generals: %s",errors);
        }
        badge_script_free(board);
        board=badge_script_new(&hs);
        reset(); presents=0;
        e=badge_script_load(board,"circles","local a={} for i=1,32 do a[i]={'circle',120,120,160,'cyan',false} end draw(a)");
        CHECK(!e && presents==1,"32 large rings fit production startup budget: %s",e?e:"");
        badge_script_free(board);
    }

    reset();
    e=badge_script_load(s,"native pixels",
        "gfx.clear(0) gfx.circle(50,50,12,0xff0000,true) "
        "gfx.circle(85,50,12,0x00ff00,false,3) gfx.line(10,90,100,90,0x0000ff,3) "
        "gfx.arc(140,50,12,0,90,0xffffff,3) gfx.roundrect(10,110,40,25,0x00ffff,8) gfx.present()");
    CHECK(!e && shown_px[50*240+50]==0xf800 && shown_px[50*240+62]==0xf800 &&
          shown_px[50*240+63]==0 && shown_px[50*240+85]==0 && shown_px[50*240+96]==0x07e0 &&
          shown_px[90*240+60]==0x001f && shown_px[92*240+60]==0 &&
          shown_px[50*240+152]==0xffff && shown_px[62*240+140]==0xffff && shown_px[38*240+140]==0 &&
          shown_px[110*240+10]==0 && shown_px[120*240+20]==0x07ff,
          "native shapes: disc, inward ring, line, clockwise arc and rounded corners: %s",e?e:"");
    e=badge_script_load(s,"clipped shapes",
        "gfx.clear(0) gfx.circle(-1000000,-1000000,1000000,'red',true) "
        "gfx.line(-1e300,100,1e300,100,0x00ff00,1) "
        "gfx.arc(50,50,12,270,90,'white',3) gfx.roundrect(-1000000,-1000000,10,10,'red',100) "
        "assert(not pcall(gfx.arc,0,0,10,0/0,90,'red')) gfx.present()");
    CHECK(!e && shown_px[100*240+120]==0x07e0 && shown_px[50*240+62]==0xffff &&
          shown_px[50*240+38]==0,"huge offscreen coordinates clip; wrapped arc uses correct half: %s",e?e:"");
    e=badge_script_load(s,"draw work",
        "pcall(function() for i=1,100 do gfx.clear(0) end end) print('escaped_work_limit')");
    CHECK(e && strstr(e,"graphics work limit") && !strstr(logbuf,"escaped_work_limit"),
          "native pixel work cannot bypass limits through pcall: %s",e?e:"");
    e=badge_script_load(s,"coroutine work",
        "local co=coroutine.create(function() for i=1,100 do gfx.clear(0) end end) "
        "coroutine.resume(co) print('escaped_coroutine_work')");
    CHECK(e && strstr(e,"graphics work limit") && !strstr(logbuf,"escaped_coroutine_work"),
          "native work errors unwind the correct coroutine: %s",e?e:"");
    reset();
    e=badge_script_load(s,"fresh frame budget",
        "on('frame',function() for i=1,10 do gfx.clear(0) end gfx.present() end)");
    for(int i=0;i<3;i++) badge_script_frame(s);
    CHECK(!e && !n_errors,"native work budget resets for each callback: %s",errors);

    /* the screen: text, a picture, given back when the script goes */
    reset();
    e = badge_script_load(s, "scr", "show('Hi \\xff', 2000, 'cyan') draw({{'fill', 'black'}, {'circle', 120, 120, 50, '#ff0000', true}, "
                                    "{'text', 60, 200, 'ok', 'white'}, {'line', 0, 0, 239, 239, 'green', 3}})");
    CHECK(!e && !strcmp(shown, "Hi ?|2000|64d2ff"), "show: %s %s", e ? e : "", shown);
    CHECK(shown_px[150 * 240 + 120] == 0xf800 && shown_px[120 * 240 + 175] == 0 && shown_px[10 * 240 + 10] == 0x362b
          && shown_px[10 * 240 + 30] == 0 && presented[2] == 360,
          "draw (Lua, with gfx): a red disc, a green line, black around: %04x %04x %04x", shown_px[150 * 240 + 120],
          shown_px[10 * 240 + 10], shown_px[10 * 240 + 30]);
    badge_script_load(s, "x", "x = 1");
    CHECK(!strcmp(drawn, "(none)") && !strncmp(shown, "(none)", 6), "given back: %s / %s", drawn, shown);
    reset();
    e = badge_script_load(s, "badshape", "draw({{'star', 1, 2}})");
    CHECK(e && strstr(e, "kind is fill"), "bad shape: %s", e ? e : "");
    e = badge_script_load(s, "badcolor", "draw({{'circle', 1, 2, 3, 'mauve'}})");
    CHECK(e && strstr(e, "colour"), "bad colour: %s", e ? e : "");
    reset();
    e = badge_script_load(s, "show2", "show('two args', 0) show(42)");
    CHECK(!e && !strcmp(shown, "42|3000|ffffff"), "show with fewer arguments: %s %s", e ? e : "", shown);
    e = badge_script_load(s, "badcolor2", "show('x', 100, 'mauve')");
    CHECK(e && strstr(e, "colour"), "bad show colour: %s", e ? e : "");

    /* sound and the battery */
    reset();
    e = badge_script_load(s, "snd", "print(tone(440, 200), battery()) melody({{523, 100}, {0, 50}, {659, 100, 30}})");
    CHECK(!e && strstr(logbuf, "true\t73") && !strcmp(sounded, "[[523,100,60],[0,50,60],[659,100,30]]"), "sound: %s / %s", logbuf, sounded);
    e = badge_script_load(s, "snd2", "tone(20, 100)");
    CHECK(e && strstr(e, "freq"), "tone range: %s", e ? e : "");
    e = badge_script_load(s, "snd3", "local n = {} for i = 1, 20 do n[i] = {440, 500} end melody(n)");
    CHECK(e && strstr(e, "8 s"), "melody length: %s", e ? e : "");

    /* requests to Jarvis: the wrappers, answers, errors, timeouts, the 8 waiting */
    reset();
    e = badge_script_load(s, "calls",
        "say('hello') ask('why?', function(a, err) send('asked', {a = a, err = err}) end) "
        "jarvis('time_now', {}, function(r) send('tool', r) end) "
        "clock(function(t, err) send('clock', {t = t, err = err}) end) remember('k', {1, 2}) "
        "recall('k', function(v) send('recall', v) end)");
    CHECK(!e && strstr(called, ":say:{\"text\":\"hello\"}") && strstr(called, ":ask:{\"prompt\":\"why?\"}") &&
          strstr(called, ":tool:{") && strstr(called, "\"name\":\"time_now\"") &&
          strstr(called, ":clock:") && strstr(called, ":remember:{") && strstr(called, "\"value\":[1,2]") &&
          strstr(called, ":recall:{\"key\":\"k\"}"),
          "calls: %s %s", e ? e : "", called);
    int first = last_call_id - 5;              /* say, ask, tool, clock, remember, recall */
    badge_script_reply(s, first + 1, true, "\"because\"");
    badge_script_reply(s, first + 2, true, "{\"ok\":true,\"result\":{\"mood\":\"happy\"}}");
    badge_script_reply(s, first + 5, true, "[1,2]");
    badge_script_reply(s, 9999, true, "1");                           /* nobody waits: ignored */
    run(s, 10);
    CHECK(strstr(sent, "asked={\"a\":\"because\"}") && strstr(sent, "tool={") && strstr(sent, "\"result\":{\"mood\":\"happy\"}") &&
          strstr(sent, "recall=[1,2]"), "answers: %s", sent);
    run(s, 61000);
    CHECK(strstr(sent, "clock={\"err\":\"timeout\"}"), "timeout after a minute: %s", sent);
    reset();
    e = badge_script_load(s, "many", "local n = 0 for i = 1, 12 do if ask('q', function() end) then n = n + 1 end end print('waiting', n)");
    CHECK(!e && strstr(logbuf, "waiting\t8"), "8 at most: %s", logbuf);
    reset();
    e = badge_script_load(s, "err", "ask('q', function(a, err) send('e', err) end)");
    badge_script_reply(s, last_call_id, false, "\"the model is busy\"");
    run(s, 10);
    CHECK(strstr(sent, "e=\"the model is busy\""), "an error answer: %s", sent);
    reset();
    calls_ok = 0;
    e = badge_script_load(s, "off", "print('sent', say('x'))");
    calls_ok = 1;
    CHECK(!e && strstr(logbuf, "sent\tfalse"), "offline: %s", logbuf);
    reset();
    e = badge_script_load(s, "hidden", "print(_call == nil)");
    CHECK(!e && strstr(logbuf, "true"), "_call is not left to scripts: %s", logbuf);

    /* commands: new tools for Jarvis, run when Jarvis calls them */
    reset();
    e = badge_script_load(s, "cmd",
        "command('pomodoro', 'Start a 25 minute focus timer', function(d) return {started = true, note = d} end) "
        "command('fail', 'Always fails', function() error('broken on purpose') end) "
        "on('link', function(st) send('link', st) end)");
    CHECK(!e && strstr(called, ":commands:{\"list\":[") && strstr(called, "\"name\":\"pomodoro\"") &&
          strstr(called, "Start a 25 minute focus timer"), "commands sent: %s %s", e ? e : "", called);
    reset();
    badge_script_event(s, "link", "[\"online\",\"\"]");
    badge_script_event(s, "_invoke", "[77,\"pomodoro\",\"until lunch\"]");
    badge_script_event(s, "_invoke", "[78,\"fail\",null]");
    badge_script_event(s, "_invoke", "[79,\"nothing\",null]");
    run(s, 10);
    CHECK(strstr(called, ":commands:") && strstr(sent, "link=\"online\""), "online again: sent again, the script's own handler too: %s / %s", called, sent);
    CHECK(strstr(called, ":result:{") && strstr(called, "\"id\":77") && strstr(called, "\"started\":true") &&
          strstr(called, "\"note\":\"until lunch\"") && strstr(called, "broken on purpose") && strstr(called, "no such command: nothing"),
          "invoked: %s", called);
    reset();
    e = badge_script_load(s, "badcmd", "command('Bad Name', 'x', function() end)");
    CHECK(e && strstr(e, "command name"), "bad command name: %s", e ? e : "");
    e = badge_script_load(s, "toomany", "for i = 1, 9 do command('c' .. i, 'x', function() end) end");
    CHECK(e && strstr(e, "8 commands"), "8 at most: %s", e ? e : "");

    /* the rest of the wrappers, brightness and the microphone level */
    reset();
    e = badge_script_load(s, "more", "fetch('https://example.com/x', function() end) tell('what time is it?') "
                                     "brightness(150) print('mic', mic_level())");
    CHECK(!e && strstr(called, ":fetch:{\"url\":\"https://example.com/x\"}") && strstr(called, ":turn:{\"text\":\"what time is it?\"}") &&
          bright == 100 && strstr(logbuf, "mic\t42"), "fetch/tell/brightness/mic: %s %d %s", called, bright, logbuf);
    badge_script_load(s, NULL, "");
    CHECK(bright == -1, "brightness given back: %d", bright);

    /* draw text: a size and an alignment */
    reset();
    e = badge_script_load(s, "text", "draw({{'text', 120, 98, '1:05', 'orange', 32, 'center'}, {'text', 10, 10, 'a', 'white', 16, 'sideways'}})");
    CHECK(!e && text_x == 10, "text size and align (an unknown align is left): %s %d", e ? e : "", text_x);

    /* use(): libraries kept on the badge */
    reset();
    lib_loads = 0;
    e = badge_script_load(s, "uses", "local g = use 'greet' local again = use 'greet' local t = use 'two' "
                                     "print(g.hi('you'), again == g, t.g == g, counter, use 'plain', plain_ran)");
    CHECK(!e && strstr(logbuf, "hi you\ttrue\ttrue\t1\ttrue\ttrue\n") && lib_loads == 3,
          "use: runs a library once, returns its value (true if none), libraries use libraries: %s %s %d", e ? e : "",
          logbuf, lib_loads);
    e = badge_script_load(s, "nolib", "use 'nothing'");
    CHECK(e && strstr(e, "no library nothing"), "a missing library: %s", e ? e : "");
    e = badge_script_load(s, "badname", "use '../x'");
    CHECK(e && strstr(e, "library name"), "a bad name: %s", e ? e : "");
    e = badge_script_load(s, "cycle", "use 'loopa'");
    CHECK(e && strstr(e, "uses itself"), "a cycle is an error, not a loop: %s", e ? e : "");
    e = badge_script_load(s, "broken", "use 'broken'");
    CHECK(e && strstr(e, "lib:broken:1"), "a library's syntax error names it: %s", e ? e : "");
    e = badge_script_load(s, "fails", "local ok, err = pcall(use, 'fails') print(ok, err) use 'fails'");
    CHECK(e && strstr(e, "lib:fails:?: lib failed") && strstr(logbuf, "false"), "a library's error, caught or not (libraries load without line numbers): %s", e ? e : "");
    e = badge_script_load(s, "spin", "pcall(use, 'spin')");
    CHECK(e && strstr(e, "too long"), "a library that loops cannot be caught and resumed: %s", e ? e : "");
    reset();
    e = badge_script_load(s, "fresh", "print(counter, use('greet') ~= nil, counter)");
    CHECK(!e && strstr(logbuf, "nil\ttrue\t1"), "a new program starts with no library loaded: %s", logbuf);


    /* memory: the default limit, and the next program starts with it again
       (apps, readfile, gfx.load / image / video, sound and video are gone: Lua scripts only) */
    reset();
    e = badge_script_load(s, "memdef", "big = ('x'):rep(400 * 1024)");
    CHECK(e && strstr(e, "memory"), "400 KB is over the default 256 KB: %s", e ? e : "(none)");
    e = badge_script_load(s, "memback", "big = ('x'):rep(100 * 1024) print('fits')");
    CHECK(!e && strstr(logbuf, "fits"), "100 KB fits: %s", e ? e : logbuf);
    e = badge_script_load(s, "noapps", "print(app, readfile, sound, video, gfx.image, gfx.load, gfx.video)");
    CHECK(!e && strstr(logbuf, "nil\tnil\tnil\tnil\tnil\tnil\tnil"), "no app functions any more: %s", logbuf);

    /* gfx: a frame buffer the script draws into and presents */
    reset();
    presents = 0;
    e = badge_script_load(s, "gfx", "gfx.clear('black') gfx.present() "
                                    "gfx.rect(10, 20, 5, 4, 0xff0000) gfx.present() "
                                    "gfx.rect(-5, -5, 10, 10, 'white') gfx.rect(300, 0, 5, 5, 'red') gfx.present() "
                                    "gfx.present()");
    CHECK(!e && presents == 3 && presented[0] == 60 && presented[1] == 60 && presented[2] == 65 && presented[3] == 65,
          "present shows only what changed, clipped; nothing to show is nothing: %s %d [%d %d %d %d]", e ? e : "",
          presents, presented[0], presented[1], presented[2], presented[3]);
    CHECK(shown_px[20 * 240 + 10] == 0xf800 && shown_px[23 * 240 + 14] == 0xf800 && shown_px[24 * 240 + 14] == 0 &&
          shown_px[0] == 0xffff, "pixels: red is 0xf800 in RGB565: %04x %04x", shown_px[20 * 240 + 10], shown_px[0]);
    {   /* an app VM (one_picture): a callback that presents a scene and then its view shows only the
           view, once; the screen never sees the scene the view replaces */
        badge_script_host_t ho = h;
        ho.one_picture = true;
        badge_script_t *one = badge_script_new(&ho);
        reset(); presents = 0;
        e = badge_script_load(one, "one picture", "local function update(c) gfx.clear(0xff0000) gfx.present() "
                                                  "gfx.clear(c) gfx.present() end update(0x0000ff) "
                                                  "on('message', function() update(0x00ff00) end)");
        const int at_load = presents;
        const uint16_t loaded = shown_px[120 * 240 + 120];
        badge_script_event(one, "message", "[1]"); badge_script_tick(one);
        CHECK(!e && at_load == 1 && loaded == 0x001f && presents == 2 && shown_px[120 * 240 + 120] == 0x07e0,
              "an app's callback publishes one picture, its last: %s %d %04x %d %04x", e ? e : "", at_load, loaded,
              presents, shown_px[120 * 240 + 120]);
        e = badge_script_load(one, "one picture, let go", "on('message', function() gfx.clear(0xff0000) gfx.present() "
                                                          "gfx.release() end)");
        presents = 0;
        badge_script_event(one, "message", "[1]"); badge_script_tick(one);
        CHECK(!e && presents == 0, "a picture waiting when the app lets go of the screen is not shown after: %s %d",
              e ? e : "", presents);
        badge_script_free(one);
    }
    e = badge_script_load(s, "px", "gfx.pixels(238, 0, 4, 1, string.char(0x1f, 0, 0xe0, 7, 0, 0xf8, 0xff, 0xff)) gfx.present()");
    CHECK(!e && shown_px[238] == 0x001f && shown_px[239] == 0x07e0 && presented[2] == 360,
          "gfx.pixels: little endian, clipped at the edge: %s %04x %04x", e ? e : "", shown_px[238], shown_px[239]);
    e = badge_script_load(s, "pxbad", "gfx.pixels(0, 0, 4, 1, 'xx')");
    CHECK(e && strstr(e, "w * h pixels"), "gfx.pixels checks the size: %s", e ? e : "");
    e=badge_script_load(s,"indexed","gfx.clear(0) local p=string.pack('<I2I2',0xf800,0x07e0) "
        "gfx.indexed(-1,0,3,2,string.char(0,1,0,1,0,1),p) gfx.present()");
    CHECK(!e && shown_px[0]==0x07e0 && shown_px[1]==0xf800 && shown_px[240]==0xf800 && shown_px[241]==0x07e0,
          "indexed sprites preserve row stride when clipped: %s",e ? e : "");
    e=badge_script_load(s,"indexed mirrored","gfx.clear(0) local p=string.pack('<I2I2',0xf800,0x07e0) "
        "gfx.indexed(-1,0,3,2,string.char(0,1,1,1,0,0),p,true) gfx.present()");
    CHECK(!e && shown_px[0]==0x07e0 && shown_px[1]==0xf800 && shown_px[240]==0xf800 && shown_px[241]==0x07e0,
          "a mirrored sprite draws each row right to left, clipped as the plain one (the halo's left half): %s",e ? e : "");
    e=badge_script_load(s,"indexed validation","local p=string.pack('<I2I2',0xf800,0x07e0) "
        "gfx.clear(0) assert(not pcall(gfx.indexed,0,0,2,1,string.char(1,2),p)) "
        "assert(not pcall(gfx.indexed,0,0,2,1,'x',p)) "
        "assert(not pcall(gfx.indexed,0,0,1,1,'x','')) "
        "assert(not pcall(gfx.indexed,0,0,1,1,'x','123')) "
        "assert(not pcall(gfx.indexed,0,0,1,1,'x',string.rep('0',514))) gfx.present()");
    CHECK(!e && shown_px[0]==0 && shown_px[1]==0,"invalid indexed data never partially paints: %s",e ? e : "");
    reset();
    e=badge_script_load(s,"shared halo","local d=use 'display' local halo=d.halo{period=12000,colors={0x99ddff,0xffbbdd}} "
        "on('frame',function() d.compose(function() gfx.canvas(360) gfx.clear(0) "
        "gfx.rect(170,170,20,20,0x00ff00) gfx.present() halo(now()) "
        "assert(gfx.canvas()==360) gfx.present() end) end)");
    presents=0;
    for (int i=0;i<5;i++) { clock_ms+=125; badge_script_frame(s); }
    CHECK(!e && !n_errors && presents==5 && whole_px[180*360+180]==0x07e0,
          "public halo fits an app VM, preserves its canvas and centre, and presents once: %s %s",e ? e : "",errors);
    e=badge_script_load(s,"halo options","local d=use 'display' "
        "for _,period in ipairs{0,3999,math.huge,0/0} do assert(not pcall(d.halo,{period=period})) end "
        "for _,color in ipairs{'red',-1,0.5,0x1000000} do assert(not pcall(d.halo,{colors={color,0}})) end "
        "assert(not pcall(d.halo,{colors='blue'})) "
        "assert(pcall(d.halo,{colors={16711680.0,255.0}})) "
        "local glow=d.halo() assert(not pcall(glow,now(),{0,-1})) "
        "assert(not pcall(glow,now(),'red')) glow(now(),{0xff0000,0xffffff}) glow(now()) "
        "local original=gfx.present local co=coroutine.create(function() "
        "d.compose(function() coroutine.yield() end) end) "
        "assert(not coroutine.resume(co) and gfx.present==original)");
    CHECK(!e,"halo rejects invalid options and composed frames cannot escape through yield: %s",e ? e : "");
    e = badge_script_load(s, "txt", "print(gfx.text(120, 10, 'abcd', 'cyan', 16, 'center'))");
    CHECK(!e && text_x == 104 && strstr(logbuf, "\t32") == NULL && strstr(logbuf, "[txt] 32"), "gfx.text centred on x (width 32): %d %s", text_x, logbuf);
    e = badge_script_load(s, "badcol", "gfx.rect(0, 0, 1, 1, 'nocolour')");
    CHECK(e && strstr(e, "a colour"), "a bad colour: %s", e ? e : "");

    /* frames: on("frame") every frame with dt; the latest touch; a frame's own instruction budget */
    reset();
    clock_ms = 100000;
    e = badge_script_load(s, "frames",
        "on('frame', function(dt, n) local d, x, y = touch() "
        "  if d then gfx.rect(x, y, 2, 2, 'green') gfx.present() end print('f', n, dt, d) end)");
    CHECK(!e && badge_script_wants_frames(s), "a script with on('frame') wants frames");
    badge_script_frame(s);
    clock_ms += 16;
    badge_script_touch(s, true, 50, 60, clock_ms, false);
    clock_ms += 5;
    badge_script_frame(s);
    CHECK(strstr(logbuf, "f\t1\t0\tfalse") && strstr(logbuf, "f\t2\t21\ttrue") && shown_px[60 * 240 + 50] != 0 && shown_px[59 * 240 + 50] == 0,
          "frames: n and dt; the touch read in the next frame and drawn: %s", logbuf);
    clock_ms += 4000;                      /* paused (Jarvis had the screen): dt 0, then normal again */
    badge_script_frame(s);
    clock_ms += 16;
    badge_script_frame(s);
    CHECK(strstr(logbuf, "f\t3\t0\t") && strstr(logbuf, "f\t4\t16\t"), "after a pause dt is 0, not the gap: %s", logbuf);
    e = badge_script_load(s, "perfq", "print(perf().frames)");
    reset();
    e = badge_script_load(s, "spin", "local k = 0 on('frame', function() k = k + 1 if k == 2 then while true do end end "
                                     "gfx.rect(0, 0, 1, 1, 'red') gfx.present() end) "
                                     "on('message', function() local p = perf() send('perf', p) end)");
    clock_ms += 16;
    badge_script_touch(s, true, 1, 1, clock_ms, false);
    clock_ms += 7;
    for (int i = 0; i < 3; i++) {
        us_step = i == 0 ? 2500 : 0;
        badge_script_frame(s);
        us_step = 0;
        clock_ms += 16;
    }
    badge_script_shown(s, 12000);
    badge_script_event(s, "message", "[1]");
    run(s, 1);
    CHECK(strstr(errors, "frame: ") && strstr(errors, "too long") && strstr(sent, "\"frames\":3") && strstr(sent, "\"over\":1") &&
          strstr(sent, "\"touch_ms\":7") && strstr(sent, "\"screen_ms\":12") && strstr(sent, "\"max_lua_ms\":2.5"),
          "a frame over its budget fails alone (the next runs); perf: frames, over, touch to present, present to screen, "
          "Lua time: %s | %s", errors, sent);
    CHECK(!badge_script_load(s, "none", "x = 1") && !badge_script_wants_frames(s), "no on('frame'): no frames wanted");

    /* the IMU, and gestures as events */
    reset();
    e = badge_script_load(s, "imu", "local p, r, y, gx, gy, gz, ax, ay, az, still = imu() print(p, y, gz, az, still) "
                                    "on('gesture', function(g) print('gesture', g) end)");
    badge_script_event(s, "gesture", "[\"shake\"]");
    run(s, 1);
    imu_ok = false;
    badge_script_load(s, "noimu", "print('no imu', imu())");
    imu_ok = true;
    CHECK(!e && strstr(logbuf, "10.5\t30.0\t3.0\t0.99000000953674\ttrue") && strstr(logbuf, "gesture\tshake") &&
          strstr(logbuf, "no imu\tnil"), "imu() and gestures: %s", logbuf);

    /* release, and a new script gives the screen back */
    reset();
    e = badge_script_load(s, "rel", "gfx.rect(0, 0, 1, 1, 'red') gfx.present() gfx.release()");
    CHECK(!e && strstr(drawn, "(none)"), "gfx.release gives the screen back: %s", drawn);
    e = badge_script_load(s, "rel2", "gfx.rect(0, 0, 1, 1, 'red') gfx.present()");
    drawn[0] = 0;
    badge_script_load(s, NULL, "");
    CHECK(strstr(drawn, "(none)"), "the screen is given back when the script goes: %s", drawn);

    /* the shell's gestures (badge_scripts/lib/gestures.lua, the old C detectors' cases): held
       tilts and tips from the usual grip, face down, a table is not a gesture, shakes on any axis */
    reset();
    e = fixture_load(s, "gestures",
        "local G = use 'gestures'\n"
        "local d, t, got, fails = G.new(), 1000, '', {}\n"
        "local function check(ok, name) if not ok then fails[#fails + 1] = name .. ' [' .. got .. ']' end end\n"
        "local function run(ms, p, r, n, still)\n"
        "  for _ = 1, ms // 10 do coroutine.yield()\n"
        "    t = t + 10\n"
        "    local h = d:hold(p, r, n, still, 0.01, t)\n"
        "    if h then got = got .. h .. ' ' end\n"
        "  end\n"
        "end\n"
        "run(2000, -15, 3, -0.2, true) check(got == '', 'usual grip')\n"
        "run(1500, -15, -27, -0.2, true) check(got == 'tilt_left ', 'tilt_left once') got = ''\n"
        "run(3000, -15, -27, -0.2, true) check(got == '', 'held on')\n"
        "run(500, -15, 3, -0.2, true) run(300, 15, 3, 0.2, true) run(500, -15, 3, -0.2, true) check(got == '', 'quick tip')\n"
        "run(600, 15, 3, 0.2, true) check(got == 'tip_forward ', 'tip_forward') got = ''\n"
        "run(20000, 15, 3, 0.2, true) run(1000, -15, 3, -0.2, true) check(got == '', 'long hold')\n"
        "run(600, -45, 3, -0.7, true) check(got == 'tip_back ', 'tip_back') got = ''\n"
        "run(1000, -15, 3, -0.2, true) run(600, -15, 28, -0.2, true) check(got == 'tilt_right ', 'tilt_right') got = ''\n"
        "run(1000, -15, 3, -0.2, true) run(400, -88, 3, -0.98, true) run(1000, -15, 3, -0.2, true) check(got == '', 'brief face down')\n"
        "run(800, -88, 3, -0.98, true) check(got == 'face_down ', 'face_down') got = ''\n"
        "run(5000, -88, 3, -0.98, true) check(got == '', 'face down once')\n"
        "run(1000, -15, 3, -0.2, true) run(3000, 88, 0, 0.99, true) check(got == '', 'face up on a table')\n"
        "run(1000, -15, 3, -0.2, true) run(600, -15, -27, -0.2, true) run(800, -88, 3, -0.98, true)\n"
        "check(got == 'tilt_left face_down ', 'tilt then face down')\n"
        "d, got = G.new(), ''\n"
        "run(3000, 88, 0, 0.99, true) run(600, 60, 40, 0.4, false) check(got == '' and not d.based, 'no grip yet')\n"
        "run(1000, -10, 0, -0.1, true) check(d.based and math.abs(d.bp + 10) < 0.5, 'the grip')\n"
        "for axis = 1, 3 do\n"
        "  local g, n, now = G.new(), 0, 10000\n"
        "  for i = 0, 59 do\n"
        "    local w = {0, 0, 0}\n"
        "    w[axis] = 200 * math.sin(2 * math.pi * 5 * i * 0.01)\n"
        "    now = now + 10\n"
        "    if g:shake(w, now) then n = n + 1 end\n"
        "  end\n"
        "  check(n == 1, 'a shake about axis ' .. axis .. ': ' .. n)\n"
        "end\n"
        "local g, n, now = G.new(), 0, 10000\n"
        "for i = 0, 99 do\n"
        "  now = now + 10\n"
        "  if g:shake({0, 0, 150 * math.sin(2 * math.pi * i * 0.01)}, now) then n = n + 1 end\n"
        "end\n"
        "check(n == 0, 'a turn there and back')\n"
        "print('gestures', #fails, table.concat(fails, '; '))\n");
    CHECK(!e && strstr(logbuf, "gestures\t0\t"), "gestures.lua: %s %s", e ? e : "", logbuf);

    /* the motion library (badge_scripts/lib/motion.lua): the pose from where the script started, a
       steering value, the badge's gestures as motion events, and stillness */
    reset();
    float start[10] = {5, -3, 170, 0, 0, 0, 0, 1, 0, 1};       /* upright-ish: ay = 1 g */
    memcpy(imu_v, start, sizeof start);
    e = badge_script_load(s, "motion",
        "local motion = use 'motion'\n"
        "motion.on('tilt', function(d) print('tilt', d) end)\n"
        "motion.on('tip', function(d) print('tip', d) end)\n"
        "motion.on('shake', function() print('shaken') end)\n"
        "motion.on('face_down', function() print('face down') end)\n"
        "motion.on('still', function(sec) print('still for', sec) end, 2)\n"
        "on('gesture', function(g) print('own', g) end)\n"
        "on('message', function(m) local p = motion.pose()\n"
        "  print(string.format('pose %.0f %.0f %.0f %s %s', p.tilt, p.tip, p.turn, tostring(p.still), tostring(p.face_down)))\n"
        "  print(string.format('steer %.2f %.2f %.2f', motion.steer(), motion.steer('tip', 20), motion.steer('turn')))\n"
        "  if m == 'center' then motion.center() print('centered') end end)\n");
    CHECK(!e, "motion: loads: %s", e ? e : "");
    imu_v[0] = 15, imu_v[1] = -18, imu_v[2] = -175;              /* tipped 10, tilted left 15, turned 15 across 180 */
    badge_script_event(s, "message", "[\"x\"]");
    run(s, 20);
    CHECK(strstr(logbuf, "pose -15 10 15 true false"), "motion.pose: tilt, tip, turn from the start pose: %s", logbuf);
    CHECK(strstr(logbuf, "steer -0.46 0.46 0.46"), "motion.steer: -1..1 with a dead zone: %s", logbuf);
    badge_script_event(s, "message", "[\"center\"]");
    badge_script_event(s, "message", "[\"x\"]");
    run(s, 20);
    CHECK(strstr(logbuf, "centered") && strstr(logbuf, "pose 0 0 0 true false") && strstr(logbuf, "steer 0.00 0.00 0.00"),
          "motion.center: the pose now is the middle: %s", logbuf);
    imu_v[8] = -0.98f;                                              /* the screen to the floor */
    logbuf[0] = 0;
    badge_script_event(s, "message", "[\"x\"]");
    run(s, 20);
    CHECK(strstr(logbuf, "true true"), "motion.pose: face_down from the accelerometer: %s", logbuf);
    imu_v[8] = 0;
    logbuf[0] = 0;
    badge_script_event(s, "gesture", "[\"tilt_left\"]");
    badge_script_event(s, "gesture", "[\"tip_back\"]");
    badge_script_event(s, "gesture", "[\"shake\"]");
    badge_script_event(s, "gesture", "[\"face_down\"]");
    run(s, 20);
    CHECK(strstr(logbuf, "tilt\tleft") && strstr(logbuf, "tip\tback") && strstr(logbuf, "shaken") && strstr(logbuf, "face down")
          && strstr(logbuf, "own\ttilt_left") && strstr(logbuf, "own\tshake"),
          "motion.on: gestures as motion events, and the script's own on('gesture') still gets them: %s", logbuf);
    logbuf[0] = 0;
    run(s, 2500);                                                    /* still (imu_v[9] = 1) for 2.5 s */
    CHECK(strstr(logbuf, "still for\t2"), "motion.on('still'): after 2 s without moving: %s", logbuf);
    logbuf[0] = 0;
    run(s, 2000);
    CHECK(!strstr(logbuf, "still for"), "... once, until it moves: %s", logbuf);
    imu_v[9] = 0;
    run(s, 500);
    imu_v[9] = 1;
    run(s, 2500);
    CHECK(strstr(logbuf, "still for"), "... and again after it moved: %s", logbuf);
    e = badge_script_load(s, "bad", "local motion = use 'motion' motion.on('nod', function() end)");
    CHECK(e && strstr(e, "motion.on"), "motion.on: an unknown event is an error: %s", e ? e : "(none)");
    e = badge_script_load(s, "bad2", "local motion = use 'motion' motion.steer('roll')");
    CHECK(e && strstr(e, "motion.steer"), "motion.steer: an unknown axis is an error: %s", e ? e : "(none)");
    imu_ok = false;
    e = badge_script_load(s, "noimu", "local motion = use 'motion' print('avail', motion.available(), motion.pose(), motion.steer())");
    CHECK(!e && strstr(logbuf, "avail\tfalse\tnil\t0"), "no IMU: unavailable, no pose, no steering: %s", logbuf);
    imu_ok = true;

    badge_script_free(s);
    printf("badge_script: %d/%d checks passed\n", checks - fails, checks);
    return fails ? 1 : 0;
}
