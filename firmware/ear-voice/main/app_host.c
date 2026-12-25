/* Which app runs (app_host.h): the catalog's host (launch, stop, a Kept app's new version),
   Jarvis's installs (new@, edit@, reset) and the Jarvis app that starts at boot, with its crash
   pause. The Lua states and their loading are lua_runtime.c's. */
#include "app_host.h"
#include "app_catalog.h"
#include "app_state.h"
#include "jv_crypto.h"
#include "jv_ws.h"
#include "lua_runtime.h"
#include "cJSON.h"
#include "kernel_abi.h"
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static jv_client_t *s_client;
static jv_mutex_t *app_switch;                  /* one app change at a time */
static atomic_int local_app, generated_app;     /* the running app: a USB app's slot, or a Jarvis app's */
static char s_paused[65];       /* the Jarvis app whose launch at boot is paused (its hash), or "" */

static bool launch_slot(int index);
static bool stop_app(void);
static void activity(const char *code, const char *note);

int app_host_active(void)
{
    int local = local_app;
    return local ? local : generated_app;
}
bool app_host_local(void) { return local_app != 0; }
bool app_host_jarvis(void) { return local_app == 0 && generated_app != 0; }
static const char *paused_app(void) { return s_paused; }

static const char *try_version(int slot, const char *code);
static const char *check_version(const char *code);
static void version_launched(int slot);

static void hash_of(const char *code, char hex[65])
{
    hex[0] = 0;
    if (code && *code) jv_sha256_text(code, strlen(code), hex);
}

static void set_hash(const char *code)
{
    char hex[65];
    hash_of(code, hex);
    if (s_client) jv_client_script_hash(s_client, hex);
}

/* A launch retires the startup pause, even one a previous version left for another app. */
static bool clear_pause(void)
{
    char previous[65]={0}, empty[65]={0};
    if ((!jv_script_pause(previous,false) || previous[0]) && !jv_script_pause(empty,true)) return false;
    s_paused[0]=0;
    return true;
}

/* Publish activity separately from storage. Only the kernel writes this state. */
static void activity(const char *code, const char *note)
{
    if (!s_client) return;
    char hash[65], value[128];
    hash_of(code,hash);
    jv_client_script_note(s_client,note);
    snprintf(value,sizeof value,"{\"hash\":\"%s\",\"note\":\"%s\"}",hash,note ? note : "");
    jv_client_state(s_client,"activity",value);
    jv_client_script_hash(s_client,hash);  /* release calls after the identity update */
}

/* Jarvis's direct installs: a new Kept app (new@), an edit of the open one (edit@), or back Home
   (reset@, or reset from the admin). Each names the open app's hash, so Jarvis changes what the wearer
   sees. A Jarvis app starts with its "-- jarvis-app <id> <title>" line (app_catalog.c). A Kept app's
   staged version is the catalog's (install_version). */
static const char *install_remote(const char *name, const char *code)
{
    if (!runtime_ready()) return "no script runtime";
    bool create=!strncmp(name,"new@",4), edit=!strncmp(name,"edit@",5);
    bool reset=!strncmp(name,"reset@",6) || !strcmp(name,"reset");
    if (!create && !edit && !reset) return "Unknown app request.";
    if (reset && *code) return "A reset must have an empty body.";
    if (!reset && strncmp(code,"-- jarvis-app ",14)) return "A Jarvis app starts with its -- jarvis-app line.";
    int previous=app_host_active();
    if (strchr(name,'@')) {
        char current[65];
        hash_of(app_catalog_source(previous),current);
        if (strcmp(strchr(name,'@')+1,current) || (edit && !generated_app))
            return "App changed. Open the intended app and try again.";
    }
    if (reset) {
        if (!stop_app()) return "Could not stop app";
        app_catalog_remember_launch(0);
        return NULL;
    }
    static char err[KABI_LIMIT_ERROR_TEXT];
    /* A Jarvis app replaces a running local app: it stays in Kept, and its store (written as it
       changed) comes back when it runs again. */
    int previous_local=local_app;
    local_app=0;
    const char *e = runtime_load_app(create ? APP_STATE_NEW : previous, name, code);
    if (!e) {
        int slot=app_catalog_save_generated(edit ? previous : 0,code);
        if (slot) {
            generated_app=slot;
            app_catalog_remember_launch(slot);
            activity(code,"generated");
            return NULL;
        }
        /* Say which: a full Kept, a full partition, or something else ("check badge storage" for all) */
        static char why[200];
        long long room = jv_file_free();
        if (!edit && !app_catalog_room())
            snprintf(why, sizeof why, "Kept is full (%d apps, Trash included). Empty Trash or remove apps, then try again.",
                     APP_LOCAL_LIMIT);
        else if (room >= 0 && room < (long long)strlen(code) + 16384)
            snprintf(why, sizeof why, "The badge's storage is full (%lld KB free). Empty Trash or remove apps, then try again.",
                     room / 1024);
        else snprintf(why, sizeof why, "Could not save kept app. Check badge storage.");
        e = why;
    }
    snprintf(err,sizeof err,"%s",e);
    const char *old = app_catalog_source(previous);
    local_app=previous_local;
    if (local_app) jv_script_running(false);
    if (previous && old) {
        if (runtime_load_app(previous,previous_local ? "local" : "kept",old)) {
            runtime_home();
            generated_app=local_app=0;
            activity("","parked");
        } else if (previous_local) activity(old,"local app");
        else set_hash(old);
    } else {
        runtime_home();
        set_hash("");
    }
    return err;
}

/* A Kept app's new version (app_catalog install_version, switch_lock held):
   started as the slot's app before it is stored. On an error the catalog
   restarts the previous app on its stored code. */
static const char *try_version(int slot, const char *code)
{
    bool generated = app_catalog_generated(slot);
    local_app = generated ? 0 : slot;
    generated_app = generated ? slot : 0;
    if (local_app) jv_script_running(false);
    const char *e = runtime_load_app(slot, generated ? "update" : "local", code);
    return e || generated ? e : runtime_watch_startup();
}

static const char *check_version(const char *code)
{
    return runtime_check("check", code);
}

static void version_launched(int slot)
{
    bool generated = app_catalog_generated(slot);
    if (generated) app_catalog_remember_launch(slot);
    activity(app_catalog_source(slot), generated ? "generated" : "local app");
}

/* Valid UTF-8 with no NUL: text JSON can carry. */
static bool utf8_text(const unsigned char *s, size_t n)
{
    for (size_t i = 0; i < n;) {
        unsigned c = s[i], more = c < 0x80 ? 0 : (c & 0xE0) == 0xC0 ? 1 : (c & 0xF0) == 0xE0 ? 2 : (c & 0xF8) == 0xF0 ? 3 : 9;
        if (!c || more == 9 || (more && c < 0xC2) || i + more >= n + (more ? 0 : 1)) return false;
        for (unsigned j = 1; j <= more; j++) if ((s[i + j] & 0xC0) != 0x80) return false;
        i += more + 1;
    }
    return true;
}

/* What a Kept app keeps (its store), for Jarvis to answer from (data@<id>): {key: value}. A value that
   is not text says so rather than send bytes JSON cannot carry. */
static cJSON *app_data_json(const char *id, const char **error)
{
    int slot = app_catalog_kept_slot(id);
    if (!slot) { *error = "That app is not in Kept."; return NULL; }
    char *b = jv_alloc_big(KABI_LIMIT_APP_STORE);
    int n = b ? app_state_copy(slot, b) : -1;
    cJSON *o = n >= 0 ? cJSON_CreateObject() : NULL;
    if (!o) { free(b); *error = n < 0 && b ? "The app's data could not be read." : "Insufficient memory."; return NULL; }
    const char *k, *v;
    size_t kl, vl;
    for (size_t at = 0; (at = app_state_entry(b, (size_t)n, at, &k, &kl, &v, &vl));) {
        char key[KABI_LIMIT_APP_STORE_KEY + 1], *value = malloc(vl + 1);
        if (!value) break;
        memcpy(key, k, kl), key[kl] = 0;
        memcpy(value, v, vl), value[vl] = 0;
        cJSON *s = cJSON_CreateString(utf8_text((const unsigned char *)value, vl) ? value : "(not text)");
        if (s) cJSON_AddItemToObject(o, key, s);
        free(value);
    }
    free(b);
    return o;
}

/* What the running app shows now, for Jarvis to look at what it wrote (screen): {w, h, rgb565: the
   app's layer at half size, base64}. Read on Jarvis's signed request only, only the app's layer, and
   only of a Jarvis app: a local app (USB, Inbox) is the wearer's own, and Jarvis gets nothing of it. */
static cJSON *app_screen_json(const char **error)
{
    enum { BYTES = SCRIPT_PICTURE * SCRIPT_PICTURE * 2 };
    if (local_app) { *error = "A local app is on the screen: Jarvis does not look at it."; return NULL; }
    uint8_t *pixels = jv_alloc_big(BYTES);
    char *text = pixels ? jv_alloc_big((BYTES + 2) / 3 * 4 + 1) : NULL;
    cJSON *o = NULL;
    if (!text) *error = "Insufficient memory.";
    else if (!script_app_picture(pixels)) *error = "No app is on the screen.";
    else {
        jv_base64(pixels, BYTES, text);
        o = cJSON_CreateObject();
        if (!o || !cJSON_AddNumberToObject(o, "w", SCRIPT_PICTURE) || !cJSON_AddNumberToObject(o, "h", SCRIPT_PICTURE) ||
            !cJSON_AddStringToObject(o, "rgb565", text)) {
            cJSON_Delete(o);
            o = NULL;
            *error = "Insufficient memory.";
        }
    }
    free(text);
    free(pixels);
    return o;
}

cJSON *script_kept_read(const char *operation, const char **error, void *user)
{
    if (!strcmp(operation,"screen")) return app_screen_json(error);     /* (pixels: no catalog to hold) */
    jv_lock(app_switch);
    bool listing=!strcmp(operation,"catalog") || !strcmp(operation,"tiles");
    cJSON *code=!strcmp(operation,"catalog") ? app_catalog_kept_json() :
               !strcmp(operation,"tiles") ? app_catalog_tiles_json() :
               !strncmp(operation,"source@",7) ? app_catalog_revision_json(operation+7,error) :
               !strncmp(operation,"data@",5) ? app_data_json(operation+5,error) : NULL;
    if (!code && !*error && listing) *error="Insufficient memory to read Kept.";
    jv_unlock(app_switch);
    return code;
}

const char *script_on_script(const char *name, const char *code, void *user)
{
    jv_lock(app_switch);
    const char *err;
    if (!strncmp(name,"stage@",6)) {
        err = runtime_check("edit", code);
        if (!err) err = app_catalog_stage(name+6,code);
    } else if (!strncmp(name,"trash@",6)) {
        err = app_catalog_trash(name+6);           /* Jarvis moves a Kept app to Trash (asked or agreed) */
    } else if (!strncmp(name,"open@",5)) {
        /* Jarvis opens a Kept app the wearer named ("open my habits"): as a tap on its tile would. */
        int slot = app_catalog_kept_slot(name+5);
        err = !slot ? "That app is not in Kept." : !launch_slot(slot) ? "The app could not start." : NULL;
    } else {
        /* Only an explicit app request (its @hash names the active app) replaces a local app. */
        bool request = !strncmp(name,"new@",4) || !strncmp(name,"edit@",5);
        err = local_app && !request ? "Local app active. Go Home on the badge first." : install_remote(name, code);
    }
    jv_unlock(app_switch);
    return err;
}

/* A local selection is session-only. Never overwrite the server app in flash.
   Block app RPCs before loading, including calls made by the start handler. */
static bool launch_slot(int index)
{
    int previous = app_host_active();
    const char *code = app_catalog_source(index);
    if (!code) return false;

    bool generated=app_catalog_generated(index);
    local_app = generated ? 0 : index;
    generated_app = generated ? index : 0;
    if (local_app) jv_script_running(false);
    if (!runtime_load_app(index, local_app ? "local" : "kept", code) && (local_app || clear_pause())) {
        if (generated) app_catalog_remember_launch(index);
        activity(code, generated ? "generated" : "local app");
        return true;
    }
    generated_app=app_catalog_generated(previous) ? previous : 0;
    local_app = generated_app ? 0 : previous;
    const char *old = previous ? app_catalog_source(previous) : "";
    if (runtime_load_app(previous, "previous", old)) {
        runtime_home();
        local_app = generated_app = 0;
        activity("", "parked");
    } else set_hash(old);
    return false;
}

/* Caller holds app_switch. Stopping a session does not erase its source. */
static bool stop_app(void)
{
    const char *err = runtime_home();
    if (err) {
        jv_log("script: stop: %s", err);
        return false;
    }
    local_app = generated_app = 0;
    activity("", "parked");
    return true;
}

void script_home(void)
{
    if (!runtime_ready()) return;
    jv_lock(app_switch);
    if (stop_app()) script_shell_event(KABI_EVENT_NAVIGATION,"[\"home\"]");
    jv_unlock(app_switch);
}

bool app_host_init(jv_client_t *client)
{
    s_client = client;
    app_switch = jv_mutex_new();
    return app_switch != NULL;
}

void app_host_open(void)
{
    app_catalog_init((app_catalog_host_t){
        .vm_lock = runtime_vm_lock(), .switch_lock = app_switch, .active = app_host_active,
        .paused = paused_app, .run = launch_slot, .try_version = try_version, .check = check_version,
        .launched = version_launched, .stop = stop_app, .wake = runtime_wake,
    });
}

/* The Jarvis app that ran last starts again, unless it crashed the badge or its start was paused. */
void app_host_boot(void)
{
    int startup=app_catalog_startup_generated();
    if (!startup) return;
    const char *code=startup>0 ? app_catalog_source(startup) : NULL;
    char hash[65], paused[65]={0};
    hash_of(code,hash);
    if (code && jv_script_crashed()) jv_script_pause(hash,true);
    bool held=code && (!jv_script_pause(paused,false) || !strcmp(hash,paused));
    if (held) strcpy(s_paused,hash);
    if (!code || held || !launch_slot(startup)) jv_client_script_note(s_client,"parked");
}
