/*
 * The badge's Jarvis client on a PC, for tests: the real jv_client / jv_ws code, a fake
 * microphone (silence, or a WAV while "the finger is down") and a fake speaker that counts samples.
 * Prints one event per line on stdout: LINK <state> <detail> / PHASE <p> / AUDIO <samples> /
 * FACE <mood> / TEXT <kind> <text> / HEARD <samples sent> / GESTURE <name> / TALK on|off /
 * SHELL <event> <args> (what the kernel hands the system shell) / SCREEN ... / ACTION <what>.
 * JV_SHAKE_AT=<ms>: the badge is shaken then (the shell's gestures.lua sees it).
 * JV_MOVES=<ms>:<move>,...: the wearer tilts, tips, turns it face down or shakes it then (see imu()).
 * JV_CLAPS=<ms>,...: a clap then (the microphone level apps read jumps).
 * JV_IDLE_CLOSE_MS=<ms>: the link rests after this long unused, as a Cloud link does after 2 min;
 *   JV_CHECKIN_MS=<ms>: a resting link looks in this often (15 min on the badge).
 * JV_TALK_AT=<ms>: with a WAV, the press comes this long after first coming online (600).
 * JV_HOME_AT=<ms>: the wearer goes home then (script_home: the power key double-pressed).
 *   badge_sim <discovery addr> <discovery port> <wav or -> <seconds to run>
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "jv_client.h"
#include "kernel_abi.h"
#include "jv_port.h"
#include "pose.h"
#include "lua_runtime.h"
#include "text.h"

static jv_client_t *client;
static volatile int online, talk_done;
static volatile uint32_t online_at;
static long audio_samples;
static int16_t *wav;
static size_t wav_n;

static void on_link(jv_link_t l, const char *d, void *u)
{
    static const char *N[] = {"FINDING", "PAIRING", "CONNECTING", "ONLINE", "OFFLINE"};
    printf("LINK %s %s\n", N[l], d);
    fflush(stdout);
    static const char *L[] = {"finding", "pairing", "connecting", "online", "offline"};
    char a[160];
    snprintf(a, sizeof a, "[\"%s\",\"%.100s\"]", L[l], strchr(d, '"') ? "" : d);
    script_event("link", a);
    if (l == JV_OFFLINE && !strcmp(d, "unregistered") && getenv("JV_AUTO_FORGET")) {
        jv_client_forget(client);            /* the wearer holding the dot */
    }
    if (l == JV_ONLINE && !online) {
        online_at = jv_now_ms();
        online = 1;
    }
}
static void on_phase(const char *p, bool listen, void *u)
{
    printf("PHASE %s%s\n", p, listen ? " listen" : "");
    fflush(stdout);
    char a[64];
    snprintf(a, sizeof a, "[\"%s\"]", p);
    script_event("phase", a);
}
static void on_audio(const int16_t *pcm, size_t n, void *u) { audio_samples += (long)n; }
static jv_client_t *s_client;
static void on_term(int sig) { (void)sig; if (s_client) jv_client_stop(s_client); }
static void on_flush(void *u) { printf("FLUSH\n"); fflush(stdout); }
static void on_text(const char *k, const char *t, void *u) { printf("TEXT %s %s\n", k, t); fflush(stdout); }

/* The speaker and battery for the script: printed. */
static bool sim_sound(const char *notes)
{
    printf("SOUND %s\n", notes);
    fflush(stdout);
    return true;
}
static int sim_battery(void) { return 64; }
static atomic_int sim_light=60;
static atomic_bool journey_held;
static void sim_brightness(int p) { sim_light=p; printf("BRIGHTNESS %d\n", p); fflush(stdout); }
/* The microphone level apps read: 42; JV_CLAPS=<ms>,...: a clap then (90 for 150 ms). */
static uint32_t sim_t0;
static int sim_mic(void)
{
    const char *c = getenv("JV_CLAPS");
    uint32_t t = jv_now_ms() - sim_t0;
    for (; c && *c; c = strchr(c, ',') ? strchr(c, ',') + 1 : NULL) {
        uint32_t at = (uint32_t)atoi(c);
        if (t >= at && t < at + 150) return 90;
    }
    return 42;
}

/* The IMU at 100 Hz (device frame: x right, y up, z out of the screen; deg/s and g): held upright
   and still; JV_SHAKE_AT=<ms>: shaken then (the wrist twisting it +-200 deg/s, 100 ms each way,
   three times), for the shell's gestures.lua.
   JV_MOVES=<ms>:<move>,...: the wearer moves it then, as the sensor would report it: the gyro turns
   at a rate and the accelerometer's "up" turns with it (du/dt = -w x u), so the real pose fusion
   (pose_sample) has to follow. Moves: tilt_left / tilt_right (the top to the holder's left / right),
   tip_forward / tip_back (the top away from / towards the holder): 40 deg over 0.4 s, held 0.6 s,
   back over 0.4 s; face_down: the top towards the holder until the screen faces the floor (0.6 s),
   held 0.8 s, back; shake: three twists as JV_SHAKE_AT. */
#define MOVES_MAX 16
static struct { uint32_t at; char name[16]; } sim_moves[MOVES_MAX];
static int sim_move_n;
static void parse_moves(void)
{
    const char *s = getenv("JV_MOVES");
    while (s && *s && sim_move_n < MOVES_MAX) {
        char name[16] = "";
        unsigned at = 0;
        if (sscanf(s, "%u:%15[a-z_]", &at, name) == 2) {
            sim_moves[sim_move_n].at = at;
            snprintf(sim_moves[sim_move_n++].name, sizeof sim_moves[0].name, "%s", name);
        }
        s = strchr(s, ',');
        if (s) s++;
    }
}
/* The turn rate (deg/s, device frame) a move asks for t ms after it starts. */
static void move_rate(const char *name, uint32_t t, float w[3])
{
    w[0] = w[1] = w[2] = 0;
    if (!strcmp(name, "shake")) {
        if (t < 300) w[1] = (t / 100) % 2 ? -200.0f : 200.0f;
        return;
    }
    bool face = !strcmp(name, "face_down");
    uint32_t turn = face ? 600 : 400, hold = face ? 800 : 600;
    float rate = (face ? 90.0f : 40.0f) * 1000.0f / turn, sign = t < turn ? 1 : t >= turn + hold && t < 2 * turn + hold ? -1 : 0;
    if (!sign) return;
    if (!strcmp(name, "tilt_left")) w[2] = sign * rate;          /* about z: the top towards -x */
    else if (!strcmp(name, "tilt_right")) w[2] = -sign * rate;
    else if (!strcmp(name, "tip_forward")) w[0] = -sign * rate;   /* about x: the top towards -z */
    else if (!strcmp(name, "tip_back") || face) w[0] = sign * rate;
}
static void *imu(void *arg)
{
    const char *shake = getenv("JV_SHAKE_AT");
    uint32_t t0 = jv_now_ms(), at = shake ? (uint32_t)atoi(shake) : UINT32_MAX;
    float up[3] = {0, 1, 0};                         /* where up is, as the device sees it */
    parse_moves();
    for (;;) {
        uint32_t t = jv_now_ms() - t0;
        float w[3] = {0, 0, 0};
        if (t >= at && t < at + 300) w[1] = ((t - at) / 100) % 2 ? -200.0f : 200.0f;
        for (int i = 0; i < sim_move_n; i++)
            if (t >= sim_moves[i].at && t < sim_moves[i].at + 3000) {
                float m[3];
                move_rate(sim_moves[i].name, t - sim_moves[i].at, m);
                for (int k = 0; k < 3; k++) w[k] += m[k];
            }
        const float dt = 0.01f, r = dt * 0.01745329252f;
        float c[3] = {w[1] * up[2] - w[2] * up[1], w[2] * up[0] - w[0] * up[2], w[0] * up[1] - w[1] * up[0]};
        float n = 0;
        for (int k = 0; k < 3; k++) up[k] -= c[k] * r, n += up[k] * up[k];
        n = sqrtf(n);
        for (int k = 0; k < 3; k++) up[k] /= n;
        bool moving = w[0] != 0 || w[1] != 0 || w[2] != 0;
        if (!moving && fabsf(up[1]) > 0.999f) up[0] = 0, up[1] = up[1] > 0 ? 1 : -1, up[2] = 0;   /* (no drift when back) */
        pose_sample(w, up, dt, !moving, jv_now_ms());
        usleep(10000);
    }
    return NULL;
}

/* What the kernel's hooks do on the badge: printed here. */
static void sim_gesture(const char *name)
{
    printf("GESTURE %s\n", name);
    fflush(stdout);
    jv_client_gesture(client, name);
}
static void sim_talk(bool on)
{
    printf("TALK %s\n", on ? "on" : "off");
    fflush(stdout);
    jv_client_talk(client, on);
}
static void sim_forget(void) { printf("FORGET\n"); fflush(stdout); jv_client_forget(client); }

/* Wi-Fi as wifi.c keeps it: the networks Jarvis sends, the setup hotspot the shell turns on. */
static char sim_net[33];
static bool sim_setup;
static bool sim_on_wifi(const char *ssid, const char *password, const char *forget, void *user)
{
    if (forget && forget[0]) {
        printf("WIFI forget %s\n", forget);
        if (!strcmp(sim_net, forget)) sim_net[0] = 0;
    } else {
        printf("WIFI set %s %zu\n", ssid, strlen(password));
        snprintf(sim_net, sizeof sim_net, "%s", ssid);
    }
    fflush(stdout);
    return true;
}
static bool sim_scanned;
static char sim_jarvis[64];          /* the simulator talks to the local test Jarvis */
static bool sim_jarvis_host(const char *host)
{
    printf("JARVIS host [%s]\n", host);
    fflush(stdout);
    snprintf(sim_jarvis, sizeof sim_jarvis, "%s", host);
    return true;
}
static size_t sim_wifi_state(char *out, size_t n)
{
    return (size_t)snprintf(out, n, "{\"status\":\"%s\",\"jarvis\":\"%s\",\"cloud\":\"tiny-device-os.vercel.app\",%s%s%s"
                            "\"networks\":[%s%s%s],\"scanning\":false,\"nearby\":%s%s}",
                            sim_net[0] ? "connected" : "off", sim_jarvis, sim_net[0] ? "\"ssid\":\"" : "", sim_net, sim_net[0] ? "\"," : "",
                            sim_net[0] ? "\"" : "", sim_net, sim_net[0] ? "\"" : "",
                            sim_scanned ? "[{\"ssid\":\"Home net\",\"rssi\":-48,\"open\":false},"
                                          "{\"ssid\":\"Cafe\",\"rssi\":-70,\"open\":true}]" : "[]",
                            sim_setup ? ",\"setup\":{\"name\":\"Badge-5151\",\"password\":\"12345678\",\"url\":\"http://192.168.4.1\"}" : "");
}
static void sim_wifi_scan(void) { printf("WIFI scan\n"); fflush(stdout); sim_scanned = true; }
static bool sim_wifi_join(const char *ssid, const char *password)
{
    printf("WIFI join %s [%s]\n", ssid, password);       /* (a test network's: printed so the test sees it) */
    fflush(stdout);
    snprintf(sim_net, sizeof sim_net, "%s", ssid);
    return true;
}
static bool sim_wifi_forget(const char *ssid) { return sim_on_wifi("", "", ssid, NULL); }
static void sim_wifi_setup(bool on)
{
    if (on != sim_setup) printf("WIFI setup %s\n", on ? "on" : "off");
    sim_setup = on;
    fflush(stdout);
}
static void sim_shell_event(const char *event, const char *args)
{
    if (!strcmp(event, "finger") || !strcmp(event, "key")) return;     /* (the input printed as it goes in) */
    printf("SHELL %s %s\n", event, args ? args : "");
    fflush(stdout);
}

/* The kernel's loop, as kernel.c runs it on the badge: frames, actions, the screen put together. The
   screen printed: SCREEN <layers> x0 y0 x1 y1 <the probe pixel, RGB565> (on the whole 360 x 360
   screen; JV_PROBE="x,y", default the middle). Input (tests): JV_TAPS="1500,4000" or "1500@120:86,..." (a short tap, on the square;
   through the shell when it runs, else straight to the app's on("touch")); JV_KEYS="1000:100,1300:100"
   (the power key pressed at ms for ms); JV_HOME_AT=<ms> (home, as the kernel does it). */
static atomic_bool repaint_pending;
static void screen_ready(void) { repaint_pending = true; }

static bool sim_wake_ready(void) { return getenv("JV_WAKE_READY") != NULL; }

static void *screen(void *arg)
{
    static const char *const LAYERS[] = {"shell", "app", "app+shell"};
    static uint16_t scratch[360 * 360], mirror[360 * 360];
    uint16_t *out = scratch;
    const char *taps = getenv("JV_TAPS"), *keys = getenv("JV_KEYS"), *home = getenv("JV_HOME_AT");
    /* Explicit gestures: ms:state:x:y, where 1=down, 2=move, 0=up. */
    const char *fingers = getenv("JV_FINGERS");
    const char *update = getenv("JV_LIBRARY_AT");
    const char *ui_update = getenv("JV_UI_UPDATE_AT");
    const char *standby = getenv("JV_STANDBY_AT"), *voice_wake = getenv("JV_WAKE_AT");
    unsigned voice_started=0, voice_phase=0;
    bool held = false;
    const char *probe = getenv("JV_PROBE");
    int px = probe ? atoi(probe) : 180, py = probe && strchr(probe, ',') ? atoi(strchr(probe, ',') + 1) : 180;
    uint32_t t0 = jv_now_ms(), up_at = 0, key_up_at = 0, key_down_at = 0;
    int tx = 0, ty = 0;
    int screens = 0;
    uint32_t next_transfer = 0;
    unsigned delay = getenv("JV_DISPLAY_MS") ? atoi(getenv("JV_DISPLAY_MS")) : 0;
    uint16_t *inflight = delay ? malloc(sizeof scratch) : NULL;
    size_t bytes = 0;
    script_set_wake(NULL, screen_ready);
    for (;;) {
        uint32_t t = jv_now_ms() - t0;
        if (standby && t >= (uint32_t)atoi(standby)) {
            standby=NULL;
            printf("STANDBY\n");
            script_shell_event("standby", "[]");
        }
        if (voice_wake && t >= (uint32_t)atoi(voice_wake)) {
            voice_wake=NULL;
            printf("VOICE_WAKE\n");
            script_shell_event("voice_wake", "[true]");
            if (getenv("JV_VOICE_PHASES")) {
                voice_started=t; voice_phase=1;
                script_event("link", "[\"online\",\"test\"]");
                script_event("phase", "[\"listening\"]");
            }
        }
        if (voice_phase && voice_phase<=3 && t>=voice_started+700*voice_phase) {
            const char *states[]={"[\"thinking\"]", "[\"speaking\"]", "[\"idle\"]"};
            printf("VOICE_PHASE %u\n",voice_phase);
            script_event("phase",states[voice_phase-1]);
            voice_phase++;
        }
        if (update && t >= (uint32_t)atoi(update)) {
            update = NULL;
            const char *error = script_on_file("probe","return 1",8,NULL);
            if (error) fprintf(stderr,"library update failed: %s\n",error);
        }
        if (ui_update && t >= (uint32_t)atoi(ui_update)) {
            ui_update=NULL;
            char *data=NULL;size_t n=0;
            const char *hash=getenv("JV_UI_UPDATE_HASH");
            unsigned result=hash && jv_file_load(".update",&data,&n) ? script_install_ui(hash,data,n) : 0;
            free(data);printf("UI_UPDATE %u\n",result);fflush(stdout);
        }
        if (home && t >= (uint32_t)atoi(home)) {
            home = NULL;
            printf("HOME\n");
            script_home();
        }
        if (up_at && t >= up_at) {
            up_at = 0;
            script_finger(0, tx, ty);
        }
        while (taps && *taps && t >= (uint32_t)atoi(taps)) {
            tx = 120, ty = 120;
            const char *at = strchr(taps, '@'), *comma = strchr(taps, ',');
            if (at && (!comma || at < comma)) sscanf(at + 1, "%d:%d", &tx, &ty);
            printf("TAP %d %d\n", tx, ty);
            if (script_shell_running()) {
                script_finger(1, tx, ty);
                up_at = t + 60;
            } else {
                char a[48];
                snprintf(a, sizeof a, "[\"tap\",%d,%d]", tx, ty);
                script_app_event("touch", a);
            }
            taps = comma;
            if (taps) taps++;
        }
        if (key_up_at && t >= key_up_at) {
            script_key(false, key_up_at - key_down_at);
            printf("KEY up %u\n", (unsigned)(key_up_at - key_down_at));
            key_up_at = 0;
        }
        if (!key_up_at && keys && *keys && t >= (uint32_t)atoi(keys)) {
            const char *colon = strchr(keys, ':'), *comma = strchr(keys, ',');
            key_down_at = t;
            key_up_at = t + (colon ? (uint32_t)atoi(colon + 1) : 100);
            printf("KEY down\n");
            script_key(true, 0);
            keys = comma ? comma + 1 : NULL;
        }
        while (fingers && t >= (uint32_t)atoi(fingers)) {
            int ms, state, x, y;
            if (sscanf(fingers, "%d:%d:%d:%d", &ms, &state, &x, &y) != 4) break;
            printf("FINGER %d\n", ms);
            held = state != 0;
            script_finger(state, x, y);
            fingers = strchr(fingers, ',');
            if (fingers) ++fingers;
        }
        script_input_now(journey_held || held || up_at != 0, key_up_at != 0);
        const char *a;
        while ((a = script_take_action())) {
            printf("ACTION %s\n", a);
            if (!strcmp(a, "home")) script_home();
        }
        if (!script_shell_running())            /* safe mode's choice of layers (kernel.c) */
            script_layers(script_app_screen() ? SCRIPT_LAYERS_APP : SCRIPT_LAYERS_SHELL);
        script_tick();
        script_frame();
        int r[SCRIPT_RECTS][4];
        if (bytes && t >= next_transfer) {
            if (memcmp(inflight, out, bytes)) abort(); /* pixels changed during DMA */
            script_transfer_done(&out);
            bytes = 0;
        }
        int n;
        if (!bytes && atomic_exchange(&repaint_pending, false) && (n = script_compose(&out, r))) {
            next_transfer = t + delay;
            size_t total = 0;
            const uint16_t *o = out;
            for (int k = 0; k < n; k++) {                /* each rectangle, one after another in out */
                total += (size_t)(r[k][2] - r[k][0]) * (r[k][3] - r[k][1]);
                for (int y = r[k][1]; y < r[k][3]; y++)
                    for (int x = r[k][0]; x < r[k][2]; x++) mirror[y * 360 + x] = *o++;
            }
            if (delay) {
                bytes = total * sizeof *out;
                memcpy(inflight, out, bytes);
            }
            uint16_t v = mirror[py * 360 + px];
            for (int k = 0; k < n; k++)
                if (screens++ < 400)
                    printf("SCREEN %s %d %d %d %d %04x\n", LAYERS[script_layers_now()], r[k][0], r[k][1], r[k][2], r[k][3],
                           (uint16_t)(v >> 8 | v << 8));
            if (!delay) script_transfer_done(&out);
        }
        fflush(stdout);
        usleep(20000);
    }
    return NULL;
}

static void *mic(void *arg)
{
    int16_t block[256];                       /* 16 ms at 16 kHz, like the badge */
    size_t pos = 0;
    int talking = 0;
    const uint32_t talk_at = getenv("JV_TALK_AT") ? (uint32_t)atoi(getenv("JV_TALK_AT")) : 600;
    for (;;) {
        memset(block, 0, sizeof block);
        /* press 0.6 s (JV_TALK_AT ms) after first coming online, so the pre-roll has real microphone history */
        if (online && wav && !talk_done && jv_now_ms() - online_at > talk_at) {
            if (!talking) {
                jv_client_talk(client, true);
                talking = 1;
            }
            size_t k = wav_n - pos < 256 ? wav_n - pos : 256;
            memcpy(block, wav + pos, k * 2);
            pos += k;
            if (pos >= wav_n) {
                jv_client_talk(client, false);
                talk_done = 1;
                printf("HEARD %zu\n", wav_n);
                fflush(stdout);
            }
        }
        /* A distinctive live-mic tail lets transport tests prove that release
           seals audio even when the network is still draining older samples. */
        if (talk_done && getenv("JV_MARK_AFTER_STOP"))
            for (size_t i=0; i<256; i++) block[i]=-1234;
        jv_client_mic(client, block, 256);
        usleep(16000);
    }
    return NULL;
}

#include "journey_io.h"

/* The text renderer's glyph cache: one lock for the tasks that draw text. */
static jv_mutex_t *text_mu;
static void text_lock(void) { jv_lock(text_mu); }
static void text_unlock(void) { jv_unlock(text_mu); }

static void *journey_network(void *arg)
{
    jv_client_run(client);
    return NULL;
}

int main(int argc, char **argv)
{
    if (argc < 5) return 2;
    if (strcmp(argv[3], "-") != 0) {
        FILE *f = fopen(argv[3], "rb");
        if (!f) return 3;
        fseek(f, 0, SEEK_END);
        long sz = ftell(f) - 44;
        fseek(f, 44, SEEK_SET);
        wav = malloc((size_t)sz);
        wav_n = fread(wav, 1, (size_t)sz, f) / 2;
        fclose(f);
    }
    jv_config_t cfg = {
        .node = KABI_NODE, .fw = "sim", .caps_json = "[\"battery\"]",
        .discovery_addr = argv[1], .discovery_port = (uint16_t)atoi(argv[2]), .preroll_ms = 300,
        .idle_close_ms = getenv("JV_IDLE_CLOSE_MS") ? (uint32_t)atoi(getenv("JV_IDLE_CLOSE_MS")) : 0,
        .checkin_ms = getenv("JV_CHECKIN_MS") ? (uint32_t)atoi(getenv("JV_CHECKIN_MS")) : 0,
        .on_link = on_link, .on_phase = on_phase, .on_audio = on_audio, .on_flush = on_flush,
        .on_text = on_text,
        .kept_read = script_kept_read, .on_script = script_on_script, .on_script_msg = script_on_message, .on_shell_msg = script_on_shell_message,
        .on_script_reply = script_on_reply, .on_script_invoke = script_on_invoke,
        .on_file = script_on_file, .on_wifi = sim_on_wifi, .managed_file = script_managed_file,
    };
    client = jv_client_new(&cfg);
    script_hooks_t hooks = {.sound = sim_sound, .battery = sim_battery, .brightness = sim_brightness,
                            .mic_level = sim_mic, .talk = sim_talk, .wake_ready = sim_wake_ready, .gesture = sim_gesture, .forget = sim_forget,
                            .shell_event = sim_shell_event, .wifi_state = sim_wifi_state, .wifi_setup = sim_wifi_setup,
                            .wifi_scan = sim_wifi_scan, .wifi_join = sim_wifi_join, .wifi_forget = sim_wifi_forget,
                            .jarvis_host = sim_jarvis_host};
    script_set_hooks(&hooks);
    text_mu = jv_mutex_new();
    text_init(jv_realloc_slow, text_lock, text_unlock);
    script_set_font(text_square, text_has);
    sim_t0 = jv_now_ms();
    pose_init();
    script_init(client);
    const char *ui_hash = getenv("JV_TEST_UI_HASH");
    if (ui_hash) {
        char *data = NULL;
        size_t n = 0;
        if (!jv_file_load(".update", &data, &n)) return 2;
        printf("UI_RESULT %u\n", script_install_ui(ui_hash, data, n));
        free(data);
    }
    jv_client_state(client, "battery", "64");
    pthread_t t;
    pthread_create(&t, NULL, mic, NULL);
    pthread_create(&t, NULL, screen, NULL);
    pthread_create(&t, NULL, imu, NULL);
    if (getenv("JV_JOURNEY_IO")) {
        bool connected=!strcmp(getenv("JV_JOURNEY_IO"),"network");
        if (connected && pthread_create(&t,NULL,journey_network,NULL)) return 2;
        return journey_loop(connected);
    }
    /* SIGTERM ends the run early, the same way its time running out does (tests stop it once they
       have what they need instead of waiting out a fixed lifetime). */
    s_client = client;
    signal(SIGTERM, on_term);
    jv_client_run_for(client, (uint32_t)atoi(argv[4]) * 1000);
    printf("AUDIO %ld\n", audio_samples);
    printf("END\n");
    fflush(stdout);
    return 0;
}
