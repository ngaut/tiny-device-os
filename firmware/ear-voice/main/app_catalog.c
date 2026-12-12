/* The app records: user programs in writable appdata, and the saved Jarvis app. A record is its
   code, id and title, where it came from (a USB import, a signed Jarvis app, the saved Jarvis app),
   and three fields the shell sets: kept (the wearer accepted it: it may run, Jarvis may read and update
   it, and it cannot be deleted until it is not kept), its name (the wearer's, also shown to Jarvis) and
   a tag only the shell reads (library.lua: Inbox, Kept and Trash are its folders). Only shell
   libraries are linked. */
#include "app_catalog.h"
#include "app_preview.h"
#include "app_source_store.h"
#include "app_state.h"
#include "thumbnail.h"
#include "jv_crypto.h"
#include "cJSON.h"
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef ESP_PLATFORM
#include "app_data_store.h"
#include "badge_hal.h"
#include "nvs.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
static TaskHandle_t catalog_task;
#endif
static app_catalog_host_t host;
static app_source_t catalog[APP_LOCAL_LIMIT + 1];
static int app_count;
/* Signed Jarvis records and USB imports share the directory, never their authority.
   The ID, title and Lua body are committed together in one private record. */
static bool generated[APP_LOCAL_LIMIT + 1];
static char digests[APP_LOCAL_LIMIT + 1][65];
static bool updates[APP_LOCAL_LIMIT + 1];
static bool reserved[APP_LOCAL_LIMIT + 1];
static void generated_key(int slot, char key[16]) { snprintf(key,16,".jarvis-%02u",(unsigned)slot); }

bool app_catalog_generated(int slot)
{
    return slot > 0 && slot <= APP_LOCAL_LIMIT && generated[slot];
}

/* The jobs the storage worker runs, one at a time: pending_mark = slot * JOB_STRIDE + job. */
enum { RUN_APP = 1, STOP_APP, FILE_APP, DELETE_APP, UPDATE, DISCARD_UPDATE, JOB_STRIDE };
/* The last slot represents the single server app already in the badge's store.
   Its metadata is namespaced so an identical local source stays independent. */
#define SLOTS (APP_SAVED_SLOT + 1)
#define NAME_LIMIT 16
#define TAG_LIMIT 8

static atomic_int pending_mark;
static bool kept[SLOTS], pending_kept;
static char names[SLOTS][NAME_LIMIT + 1], pending_name[NAME_LIMIT + 1];
static char tags[SLOTS][TAG_LIMIT + 1], pending_tag[TAG_LIMIT + 1];
static char remote_id[65], *remote_code;
/* A Kept app's next version for the UPDATE job (switch_lock): the owner's USB
   version applies directly; NULL takes the version staged from the network. */
static char *usb_version;
static unsigned revision, queued_revision;

const char *app_catalog_source(int i)
{
    if (i == APP_SAVED_SLOT) return remote_code;
    return i > 0 && i <= app_count ? catalog[i].code : NULL;
}

bool app_catalog_busy(void) { return pending_mark > 0; }
bool app_catalog_saved_kept(void) { return kept[APP_SAVED_SLOT]; }

static const char *identity(int i) { return i == APP_SAVED_SLOT ? remote_id : catalog[i].id; }
#ifdef ESP_PLATFORM
static bool persist(const char *key, const void *bytes, size_t n)
{
    char *data = NULL;
    size_t len;
    bool ok = app_data_store_save(key, bytes, n) && app_data_store_load(key, &data, &len) && len == n &&
              !memcmp(data, bytes, n);
    free(data);
    return ok;
}

/* A record's fields (kept, name, tag) in one NVS entry under its slot and id: a tap rewrites a few
   bytes, never the FAT. Blob: kept (0/1), the name's length, the name, the tag. save with fields NULL:
   remove it. */
static void meta_key(int i, const char *id, char key[16])
{
    snprintf(key, 16, "%02x%.13s", (unsigned)i & 255, id);
}

static bool meta_save(int i, const char *id, const bool *keep, const char *name, const char *tag)
{
    nvs_handle_t h;
    if (nvs_open("app_meta", NVS_READWRITE, &h) != ESP_OK) return false;
    char key[16];
    meta_key(i, id, key);
    hal_flash_window(1);
    bool ok;
    if (!keep) {
        esp_err_t err = nvs_erase_key(h, key);
        ok = err == ESP_ERR_NVS_NOT_FOUND || (err == ESP_OK && nvs_commit(h) == ESP_OK);
    } else {
        uint8_t blob[2 + NAME_LIMIT + TAG_LIMIT];
        size_t nl = strlen(name), tl = strlen(tag), n = 2 + nl + tl;
        blob[0] = *keep;
        blob[1] = (uint8_t)nl;
        memcpy(blob + 2, name, nl);
        memcpy(blob + 2 + nl, tag, tl);
        uint8_t back[sizeof blob];
        size_t got = sizeof back;
        ok = nvs_set_blob(h, key, blob, n) == ESP_OK && nvs_commit(h) == ESP_OK &&
             nvs_get_blob(h, key, back, &got) == ESP_OK && got == n && !memcmp(back, blob, n);
    }
    hal_flash_window_end();
    nvs_close(h);
    return ok;
}
#endif

/* Slot i's fields from flash, or the defaults: kept as `keep`, no name, no tag. */
static void meta_read(int i, const char *id, bool keep, bool *k, char name[NAME_LIMIT + 1], char tag[TAG_LIMIT + 1])
{
    *k = keep;
    name[0] = tag[0] = 0;
#ifdef ESP_PLATFORM
    nvs_handle_t h;
    if (nvs_open("app_meta", NVS_READONLY, &h) != ESP_OK) return;
    char key[16];
    meta_key(i, id, key);
    uint8_t blob[2 + NAME_LIMIT + TAG_LIMIT];
    size_t n = sizeof blob;
    if (nvs_get_blob(h, key, blob, &n) == ESP_OK && n >= 2 && blob[0] <= 1 && blob[1] <= NAME_LIMIT &&
        n - 2 - blob[1] <= TAG_LIMIT) {
        *k = blob[0];
        memcpy(name, blob + 2, blob[1]);
        name[blob[1]] = 0;
        memcpy(tag, blob + 2 + blob[1], n - 2 - blob[1]);
        tag[n - 2 - blob[1]] = 0;
    }
    nvs_close(h);
#else
    (void)i, (void)id;
#endif
}

static void meta_load(int i, const char *id, bool keep)       /* at startup, before Lua runs */
{
    meta_read(i, id, keep, &kept[i], names[i], tags[i]);
}

/* The signed source starts with a stable app ID and a single-line UTF-8 title. */
static bool generated_source(const char *code, app_source_t *src)
{
    const char *prefix = "-- jarvis-app ";
    if (strncmp(code, prefix, strlen(prefix))) return false;
    const char *id = code + strlen(prefix);
    if (strspn(id, "0123456789abcdef") != 32 || id[32] != ' ') return false;
    const char *title = id + 33, *end = strchr(title, '\n');
    if (!end || end == title || end-title > 96) return false;
    char name[97], key[48], digest[65];
    memcpy(name,title,end-title); name[end-title]=0;
    snprintf(key,sizeof key,"generated:%.32s",id);
    jv_sha256_text(key,strlen(key),digest);
    const char *names[] = {name};
    cJSON *array = cJSON_CreateStringArray(names,1);
    char *json = array ? cJSON_PrintUnformatted(array) : NULL;
    cJSON_Delete(array);
    if (!json) return false;
    size_t title_len=strlen(json)+1, len=strlen(code)+1;
    char *buf=jv_alloc_big(65+title_len+len);
    if (buf) {
        memcpy(buf,digest,65); memcpy(buf+65,json,title_len);
        memcpy(buf+65+title_len,code,len);
        *src=(app_source_t){buf,buf+65,buf+65+title_len};
    }
    free(json);
    return buf != NULL;
}

static void update_key(int slot, char key[16])
{
    snprintf(key,16,".update-%02u",(unsigned)slot);
}

static int kept_revision(const char *digest)
{
    if (strlen(digest)!=64) return 0;
    for (int i=1;i<=app_count;i++)
        if (generated[i] && kept[i] && !strcmp(digest,digests[i])) return i;
    return 0;
}

cJSON *app_catalog_revision_json(const char *digest, const char **error)
{
    int slot = kept_revision(digest);
    if (!slot) return NULL;
    /* The reply outlives switch_lock. Give it one owned PSRAM snapshot. */
    cJSON *value = cJSON_CreateString(catalog[slot].code);
    if (!value) *error = "Insufficient memory to read app source.";
    return value;
}

cJSON *app_catalog_kept_json(void)
{
    cJSON *apps=cJSON_CreateArray();
    if (!apps) return NULL;
    for (int i=1;i<=app_count;i++) {
        if (!generated[i] || !kept[i]) continue;
        cJSON *item=cJSON_CreateObject();
        cJSON *names_json=cJSON_Parse(catalog[i].title_json);
        const char *title=cJSON_GetStringValue(cJSON_GetArrayItem(names_json,0));
        bool ok=item && title && cJSON_AddStringToObject(item,"title",*names[i] ? names[i] : title) &&
            cJSON_AddStringToObject(item,"revision",digests[i]) && cJSON_AddItemToArray(apps,item);
        cJSON_Delete(names_json);
        if (!ok) {
            cJSON_Delete(item);
            cJSON_Delete(apps);
            return NULL;
        }
    }
    return apps;
}

/* The immutable 32-byte ID immediately follows the header prefix. */
static bool same_app(int slot, const char *code)
{
    size_t prefix=strlen("-- jarvis-app ")+32+1;
    return !strncmp(code,catalog[slot].code,prefix);
}

static char *read_update(int slot)
{
    char key[16], *record=NULL;
    size_t n;
    update_key(slot,key);
    if (!jv_file_load(key,&record,&n)) return NULL;
    if (n>65 && !memchr(record,0,n) && record[64]=='\n' &&
        !memcmp(record,digests[slot],64) && same_app(slot,record+65)) return record;
    free(record);
    return NULL;
}

const char *app_catalog_stage(const char *digest, const char *code)
{
    int slot=kept_revision(digest);
    if (!slot || !same_app(slot,code)) return "App revision changed or is no longer in Kept.";
    if (app_catalog_busy()) return "App directory is busy.";
    if (!strcmp(catalog[slot].code,code)) return "This revision is already installed.";
    if (updates[slot]) {
        char *record=read_update(slot);
        bool same=record && !strcmp(record+65,code);
        free(record);
        return same ? NULL : "Apply or discard the waiting update in Kept first.";
    }
    size_t n=strlen(code);
    char key[16], *record=jv_alloc_big(66+n);
    if (!record) return "No memory for update.";
    memcpy(record,digest,64);
    record[64]='\n';
    memcpy(record+65,code,n+1);
    update_key(slot,key);
    bool saved=jv_file_save(key,record,65+n);
    free(record);
    if (!saved) return "Could not save update.";
    jv_lock(host.vm_lock);
    updates[slot]=true;
    revision++;
    jv_unlock(host.vm_lock);
    return NULL;
}

static void read_generated(void)
{
    for (int i=1;i<=APP_LOCAL_LIMIT;i++) {
        char key[16], *record=NULL;
        size_t n=0;
        generated_key(i,key);
        if (!jv_file_load(key,&record,&n)) {
            reserved[i]=!jv_file_missing(key);
            continue;
        }
        reserved[i]=true;
        if (!catalog[i].id && !memchr(record,0,n) && generated_source(record,&catalog[i])) {
            generated[i]=true;
            jv_sha256_text(record,n,digests[i]);
            char *update=read_update(i);
            updates[i]=update!=NULL;
            free(update);
            if (i>app_count) app_count=i;
            meta_load(i,identity(i),true);
        }
        free(record);
    }
}

void app_catalog_remember_launch(int slot)
{
    const char *id = app_catalog_generated(slot) ? identity(slot) : "";
    char *old=NULL;
    size_t len=0;
    bool same=jv_file_load(".launch",&old,&len) ? len==strlen(id) && !memcmp(old,id,len) : !*id && jv_file_missing(".launch");
    free(old);
    if (!same && !jv_file_save(".launch",id,strlen(id))) jv_log("catalog: could not save startup selection");
}

int app_catalog_startup_generated(void)
{
    char *id=NULL;
    size_t len;
    if (!jv_file_load(".launch",&id,&len)) return jv_file_missing(".launch") ? 0 : -1;
    int slot=-1; /* Deleted, parked, damaged or moved to Trash: boot Home. */
    for (int i=1;i<=app_count;i++) {
        if (generated[i] && kept[i] && !strcmp(id,identity(i))) { slot=i; break; }
    }
    free(id);
    return slot;
}

/* After the record is saved: the slot's new version. Takes src. */
static void publish_generated(int slot, app_source_t *src, const char *code, bool fresh)
{
    char update[16];
    update_key(slot,update);
    jv_lock(host.vm_lock);
    const char *old=catalog[slot].id;
    catalog[slot]=*src;
    reserved[slot]=true;
    generated[slot]=true;
    jv_sha256_text(code,strlen(code),digests[slot]);
    updates[slot]=false;           /* a staged version names the old one as its base */
    if (fresh) { kept[slot]=true; names[slot][0]=tags[slot][0]=0; }
    if (slot>app_count) app_count=slot;
    app_preview_forget(slot);
    revision++;
    jv_unlock(host.vm_lock);
    free((void *)old);
    if (!jv_file_missing(update) && !jv_file_save(update,NULL,0)) jv_log("catalog: stale update %d",slot);
}

/* Caller holds switch_lock. Publish only after the atomic store succeeds.
   Jarvis's direct installs: a new app (target 0) or an edit of the running one. */
int app_catalog_save_generated(int target, const char *code)
{
    app_source_t src={0};
    if (app_catalog_busy() || !generated_source(code,&src)) return 0;
    int slot=0;
    for (int i=1;i<=APP_LOCAL_LIMIT;i++) {
        if (catalog[i].id && !strcmp(catalog[i].id,src.id)) {
            if (i!=target || !generated[i]) goto done;
            slot=i;
            break;
        }
        if (!target && !slot && !catalog[i].id && !reserved[i]
#ifdef ESP_PLATFORM
            && app_source_missing(i)
#endif
        ) slot=i;
    }
    if (!slot || (target && target!=slot)) goto done;
    char key[16];
    generated_key(slot,key);
    if (!jv_file_save(key,code,strlen(code))) goto done;
    publish_generated(slot,&src,code,!target);
    if (!target) app_state_adopt(slot);   /* the new app's store, never a stale one */
    return slot;
done:
    free((void *)src.id);
    return 0;
}

static void read_directory(void)
{
#ifdef ESP_PLATFORM
    hal_nvs_ensure();
    if (!app_data_store_open()) return;
    int count = 0, damaged = 0;
    for (int i = 1; i <= APP_LOCAL_LIMIT; i++) {
        if (!app_source_read(i, &catalog[i])) {
            if (!app_source_missing(i)) {
                damaged++;
                jv_log("catalog: cannot read %d", i);
            }
            continue;
        }
        app_count = i;
        meta_load(i, identity(i), false);
        count++;
        jv_log("catalog: writable %d %.12s%s", i, identity(i), kept[i] ? " kept" : "");
    }
    jv_log("catalog: %d writable, %d unreadable", count, damaged);
#elif defined(JV_TEST_TRANSPORT)
    /* Interactive host tests have no NVS or USB importer. Load sequential
       local fixtures from the test's private directory. */
    if (getenv("JV_JOURNEY_IO")) {
        static char ids[APP_LOCAL_LIMIT][65];
        for (int slot=1; slot<=APP_LOCAL_LIMIT; slot++) {
            char path[16], *code=NULL;
            size_t n=0;
            snprintf(path,sizeof path,".peer%d",slot);
            if (!jv_file_load(path,&code,&n)) break;
            jv_sha256_text(code,n,ids[slot-1]);
            catalog[slot]=(app_source_t){ids[slot-1],"[\"Peer\"]",code};
            kept[slot]=false;
            app_count=slot;
        }
    }
#endif
}

#ifdef ESP_PLATFORM
/* Only USB calls this, from an internal stack. It cannot run an app, touch
   a system file or replace an occupied slot. Updates arrive for review. */
int app_catalog_import(const char *id, const char *title, const char *code)
{
    if (!catalog_task || !app_data_store_open()) return -1;
    char digest[65];
    jv_sha256_text(code, strlen(code), digest);
    if (strcmp(id, digest)) return -1;
    jv_lock(host.switch_lock);
    int slot = -1, result = -1;
    if (pending_mark > 0) goto done;
    for (int i = 1; i <= APP_LOCAL_LIMIT; i++) {
        if (catalog[i].id) {
            if (!strcmp(id, catalog[i].id)) {
                result = i;
                goto done;
            }
        } else if (slot < 0 && !reserved[i] && app_source_missing(i))
            slot = i;
    }
    if (slot < 0) goto done;
    cJSON *array = cJSON_CreateStringArray(&title, 1);
    char *json = cJSON_PrintUnformatted(array);
    cJSON_Delete(array);
    if (!json) goto done;
    app_source_t src = {id, json, code}, file;
    bool no = false;
    if (app_state_erase(slot) && meta_save(slot, id, &no, "", "") && app_source_import(slot, &src, &file)) {
        jv_lock(host.vm_lock);
        catalog[slot] = file;
        names[slot][0] = tags[slot][0] = 0;
        kept[slot] = false;
        if (slot > app_count) app_count = slot;
        revision++;
        jv_unlock(host.vm_lock);
        result = slot;
        jv_log("catalog: imported %d %.12s", slot, id);
    }
    free(json);
done:
    jv_unlock(host.switch_lock);
    return result;
}

/* Only the owner's USB channel calls this (it already installs the whole UI).
   A new version of a Kept USB app, applied directly by the one UPDATE job that
   also applies staged versions: the same slot, title, fields and store,
   and the new code running if the old was. Takes code. */
int app_catalog_replace(const char *old_id, const char *id, char *code)
{
    char digest[65];
    jv_sha256_text(code, strlen(code), digest);
    if (!catalog_task || !app_data_store_open() || strcmp(id, digest) || strlen(old_id) != 64) {
        free(code);
        return APP_REPLACE_FAILED;
    }
    jv_lock(host.switch_lock);
    int slot = 0, result = APP_REPLACE_MISSING, idle = pending_mark;
    for (int i = 1; i <= app_count; i++) {
        if (!catalog[i].id || generated[i]) continue;
        if (!strcmp(catalog[i].id, id)) {
            /* A retry after success, or a copy already elsewhere: never two slots with one identity. */
            result = kept[i] ? i : APP_REPLACE_ELSEWHERE;
            slot = -1;
            break;
        }
        if (!strcmp(catalog[i].id, old_id) && kept[i]) slot = i;
    }
    if (slot > 0) {
        result = APP_REPLACE_BUSY;
        if (idle <= 0 && atomic_compare_exchange_strong(&pending_mark, &idle, slot * JOB_STRIDE + UPDATE)) {
            usb_version = code;
            code = NULL;
            queued_revision = revision;
        } else slot = 0;
    }
    jv_unlock(host.switch_lock);
    free(code);
    if (slot <= 0) return result;
    xTaskNotifyGive(catalog_task);
    /* The worker takes switch_lock for the whole job. Stopping and relaunching
       a large app takes a few seconds; the host waits up to 20. */
    for (int waited = 0; pending_mark == slot * JOB_STRIDE + UPDATE && waited < 18000; waited += 50)
        jv_sleep_ms(50);
    jv_lock(host.switch_lock);
    result = pending_mark == slot * JOB_STRIDE + UPDATE ? APP_REPLACE_BUSY :
             catalog[slot].id && !strcmp(catalog[slot].id, id) ? slot : APP_REPLACE_FAILED;
    free(usb_version);
    usb_version = NULL;
    jv_unlock(host.switch_lock);
    return result;
}
#endif

/* Read flash before taking the Lua mutex. Publish the complete entry
   together so neither a preview nor a queued action sees a partial update. */
void app_catalog_set_saved(char *copy, const char *digest)
{
    char id[65] = "", name[NAME_LIMIT + 1] = "", tag[TAG_LIMIT + 1] = "";
    bool keep = false;
    if (copy) {
        char key[80];
        snprintf(key, sizeof key, "saved:%s", digest);
        jv_sha256_text(key, strlen(key), id);
        meta_read(APP_SAVED_SLOT, id, true, &keep, name, tag);
    }
    jv_lock(host.vm_lock);
    char *previous = remote_code;
    remote_code = copy;
    strcpy(remote_id, id);
    kept[APP_SAVED_SLOT] = keep;
    strcpy(names[APP_SAVED_SLOT], name);
    strcpy(tags[APP_SAVED_SLOT], tag);
    app_preview_forget(APP_SAVED_SLOT);
    ++revision;
    jv_unlock(host.vm_lock);
    free(previous);
    if (copy) jv_log("catalog: saved Jarvis %.12s%s", digest, kept[APP_SAVED_SLOT] ? " kept" : "");
}

/* Slot i's fields, written and read back before they change here. */
static bool file_app(int i, bool keep, const char *name, const char *tag)
{
#ifdef ESP_PLATFORM
    bool ok = meta_save(i, identity(i), &keep, name, tag);
    jv_log("catalog: app %d%s: %s", i, keep ? " kept" : "", ok ? "verified" : "save failed");
    if (!ok) return false;
#endif
    jv_lock(host.vm_lock);
    kept[i] = keep;
    snprintf(names[i], sizeof names[i], "%s", name);
    snprintf(tags[i], sizeof tags[i], "%s", tag);
    jv_unlock(host.vm_lock);
    return true;
}

bool app_catalog_keep_saved(void)
{
    return remote_code && (app_catalog_saved_kept() ||
                           file_app(APP_SAVED_SLOT, true, names[APP_SAVED_SLOT], ""));
}

/* Only a record that is not kept (the shell takes it out of Kept first). */
static bool delete_app(int i)
{
    if (kept[i]) return false;
    /* The store goes first: a slot never hands an old app's data to a new one. */
    if (i != APP_SAVED_SLOT && !app_state_erase(i)) return false;
    if (i == APP_SAVED_SLOT) {
#ifdef ESP_PLATFORM
        /* Keep automatic sync parked even after deleting the saved source. */
        if (!persist("app-parked", "1", 1)) return false;
#endif
        if (!jv_script_store_save("")) return false;
        host.saved_deleted();
    } else if (app_catalog_generated(i)) {
        char key[16];
        update_key(i,key);
        if (!jv_file_missing(key) && !jv_file_save(key,NULL,0)) return false;
        generated_key(i,key);
        if (!jv_file_save(key,NULL,0) || !jv_file_missing(key)) return false;
    } else {
#ifdef ESP_PLATFORM
        if (!app_source_delete(i)) return false;
#else
        return false;
#endif
    }

    /* Only discard the fields after source absence is confirmed. */
#ifdef ESP_PLATFORM
    if (!meta_save(i, identity(i), NULL, NULL, NULL)) jv_log("catalog: stale fields %d", i);
#endif
    jv_lock(host.vm_lock);
    names[i][0] = tags[i][0] = 0;
    app_preview_forget(i);
    if (i == APP_SAVED_SLOT) {
        free(remote_code);
        remote_code = NULL;
    }
    else if (app_catalog_generated(i)) {
        generated[i]=false;
        reserved[i]=false;
        free((void *)catalog[i].id);
        catalog[i]=(app_source_t){0};
    }
#ifdef ESP_PLATFORM
    else
        app_source_release(&catalog[i]);
#endif
    kept[i] = false;
    jv_unlock(host.vm_lock);
    jv_log("catalog: app %d deleted: verified", i);
    return true;
}

#ifdef ESP_PLATFORM
/* Write the new source over slot i, then move its fields to the new
   identity. Records for the new identity are written first: an interruption
   leaves either the old app with its records or the new one with its own. */
static bool replace_source(int i, const char *id, const char *code)
{
    const char *old_id = catalog[i].id;
    bool keep = true;
    if (!meta_save(i, id, &keep, names[i], tags[i])) return false;
    app_source_t src = {id, catalog[i].title_json, code}, file;
    if (!app_source_replace(i, &src, &file)) return false;
    if (!meta_save(i, old_id, NULL, NULL, NULL)) jv_log("catalog: stale fields %d", i);
    jv_lock(host.vm_lock);
    app_source_t old = catalog[i];
    catalog[i] = file;
    app_preview_forget(i);
    revision++;
    jv_unlock(host.vm_lock);
    app_source_release(&old);
    jv_log("catalog: replaced %d with %.12s", i, id);
    return true;
}
#endif

/* The one way a Kept app gets a new version, from the network (staged, applied
   from Kept: open) or from the owner over USB (direct). A version that will run
   (open, or the app is running) starts first, the old one still stored; one that
   will not is compiled. Only then is it written, records before the swap. Any
   failure leaves the old version stored and the previous app running. */
static bool install_version(int i, const char *code, bool open)
{
    if (!kept[i]) return false;
    char id[65];
    jv_sha256_text(code, strlen(code), id);
    app_source_t src = {0};
    if (generated[i]) {
        if (!same_app(i, code) || !generated_source(code, &src)) return false;
    } else {
        /* Content-addressed: never two slots with one identity. */
        for (int j = 1; j <= app_count; j++)
            if (j != i && catalog[j].id && !strcmp(catalog[j].id, id)) return false;
    }
    int previous = host.active();
    bool launch = open || previous == i;
    const char *err = launch ? host.try_version(i, code) : host.check(code);
    bool ok = !err;
    if (ok && generated[i]) {
        char key[16];
        generated_key(i, key);
        ok = jv_file_save(key, code, strlen(code));
        if (ok) {
            publish_generated(i, &src, code, false);
            src.id = NULL;
        }
    }
#ifdef ESP_PLATFORM
    else if (ok) ok = replace_source(i, id, code);
#else
    else if (ok) ok = false;    /* the simulator has no writable USB apps */
#endif
    free((void *)src.id);
    if (err) jv_log("catalog: version for %d refused: %s", i, err);
    if (!ok && launch) {
        /* The previous app on its stored code (for i: the old version). */
        if (previous > 0) host.run(previous);
        else host.stop();
    } else if (ok && launch) host.launched(i);
    jv_log("catalog: app %d new version %s", i, ok ? "installed" : "refused");
    return ok;
}

static bool commit_job(int i, int action)
{
    if (revision != queued_revision || !app_catalog_source(i)) return false;
    if (action == UPDATE) {
        if (usb_version) {
            /* This job's: never left for a later Kept apply to pick up. */
            char *version = usb_version;
            usb_version = NULL;
            bool ok = !generated[i] && install_version(i, version, false);
            free(version);
            return ok;
        }
        if (!kept[i] || !updates[i]) return false;
        char *record = read_update(i);
        bool ok = record && install_version(i, record + 65, true);
        free(record);
        return ok;
    }
    if (action == DISCARD_UPDATE) {
        if (!kept[i] || !updates[i]) return false;
        char key[16];
        update_key(i, key);
        if (!jv_file_save(key, NULL, 0)) return false;
        jv_lock(host.vm_lock);
        updates[i] = false;
        revision++;
        jv_unlock(host.vm_lock);
        return true;
    }
    /* Rechecked under switch_lock: a running app is kept, and is never deleted. */
    if (action == RUN_APP) return kept[i] && host.run(i);
    if (action == STOP_APP) return host.active() == i && host.stop();
    if (action == FILE_APP) return (pending_kept || host.active() != i) && file_app(i, pending_kept, pending_name, pending_tag);
    if (action == DELETE_APP) return host.active() != i && delete_app(i);
    return false;
}

void app_catalog_flush(void)
{
#ifndef ESP_PLATFORM
    app_state_flush();
#endif
    int job = pending_mark;
    if (job <= 0) return;
    jv_lock(host.switch_lock);
    pending_mark = commit_job(job / JOB_STRIDE, job % JOB_STRIDE) ? 0 : -1;
    jv_unlock(host.switch_lock);
}

#ifdef ESP_PLATFORM
/* Internal stack required for flash access. Never wait for a file write or
   for a Lua load on the task that consumes touchscreen interrupts. */
static void catalog_worker(void *arg)
{
    (void)arg;
    for (;;) {
        /* App stores: written as they change, at most once a second each. */
        uint32_t due = app_state_flush();
        ulTaskNotifyTake(pdTRUE, due ? pdMS_TO_TICKS(due) : portMAX_DELAY);
        if (pending_mark <= 0) continue;
        uint32_t start = jv_now_ms();
        app_catalog_flush();
        jv_log("catalog: job %u ms", (unsigned)(jv_now_ms() - start));
        host.wake();
    }
}

static void kick_worker(void)
{
    if (catalog_task) xTaskNotifyGive(catalog_task);
}
#endif

void app_catalog_init(app_catalog_host_t hooks)
{
    host = hooks;
    read_directory();
    read_generated();
#ifdef ESP_PLATFORM
    app_state_init(kick_worker);
    if (xTaskCreatePinnedToCore(catalog_worker, "catalog", 6144, NULL, 2, &catalog_task, 0) != pdPASS)
        jv_log("catalog: cannot start storage worker");
#else
    app_state_init(NULL);
#endif
}

static char *catalog_string(const char *s)
{
    cJSON *j = cJSON_CreateString(s);
    char *out = cJSON_PrintUnformatted(j);
    cJSON_Delete(j);
    return out;
}

static char *json_number(int n)
{
    char buf[16];
    snprintf(buf, sizeof buf, "%d", n);
    return strdup(buf);
}

static char *json_bool(bool value) { return strdup(value ? "true" : "false"); }

/* A job for slot i (the worker runs it): run, stop, file (kept, name, tag), delete, apply or discard
   its staged version. Refused here when it cannot hold; the worker checks again. */
static char *queue_job(const char *op, int i, int value, const char *name, const char *tag)
{
    if (app_catalog_busy()) return NULL;
    bool active = host.active() == i;
    if (!strcmp(op, "run") && kept[i])
        value = RUN_APP;
    else if ((!strcmp(op,"apply") || !strcmp(op,"discard")) && kept[i] && app_catalog_generated(i) && updates[i])
        value = !strcmp(op,"apply") ? UPDATE : DISCARD_UPDATE;
    else if (!strcmp(op, "stop") && active)
        value = STOP_APP;
    else if (!strcmp(op, "file") && (value == 1 || value == 0) && (value || !active) &&
             name && strlen(name) <= NAME_LIMIT && tag && strlen(tag) <= TAG_LIMIT) {
        pending_kept = value;
        strcpy(pending_name, name);
        strcpy(pending_tag, tag);
        value = FILE_APP;
    } else if (!strcmp(op, "delete") && !kept[i] && !active)
        value = DELETE_APP;
    else
        return NULL;

    queued_revision = revision;
    pending_mark = i * JOB_STRIDE + value;
#ifdef ESP_PLATFORM
    if (catalog_task)
        xTaskNotifyGive(catalog_task);
    else
        pending_mark = -1;
#else
    host.wake();
#endif
    return json_bool(true);
}

int app_catalog_slot(int index)
{
    if (index == app_count + 1 && remote_code) return APP_SAVED_SLOT;
    return index >= 1 && index <= app_count ? index : 0;
}

char *app_catalog_op(const char *op, int i, int value, const char *name, const char *tag)
{
    if (!strcmp(op, "count")) return json_number(app_count + (remote_code != NULL));
    if (!strcmp(op, "revision")) return json_number(revision);
    if (!strcmp(op, "pending")) return json_number(pending_mark);
    if (!strcmp(op, "active")) {
        int active = host.active();
        return json_number(active == APP_SAVED_SLOT ? app_count + 1 : active);
    }

    if (i == app_count + 1 && remote_code) i = APP_SAVED_SLOT;
    if (i < 1 || (i > app_count && !(i == APP_SAVED_SLOT && remote_code))) return NULL;
    const char *code = app_catalog_source(i);
    if (!strcmp(op, "exists")) return json_bool(code != NULL);
    if (!code) return NULL;

    if (!strcmp(op, "title"))
        return strdup(i == APP_SAVED_SLOT ? "[\"Saved Jarvis app\"]" : catalog[i].title_json);
    if (!strcmp(op, "id")) return catalog_string(identity(i));
    if (!strcmp(op, "name")) return catalog_string(names[i]);
    if (!strcmp(op, "tag")) return catalog_string(tags[i]);
    if (!strcmp(op, "kept")) return json_bool(kept[i]);
    if (!strcmp(op, "source")) return catalog_string(i == APP_SAVED_SLOT ? "saved" : generated[i] ? "jarvis" : "usb");
    if (!strcmp(op,"update")) return json_bool(app_catalog_generated(i) && updates[i]);
    if (!strcmp(op, "paused")) return json_bool(i == APP_SAVED_SLOT && host.paused());
    if (!strcmp(op, "preview")) return json_bool(app_preview_show(code) != 0);
    return queue_job(op, i, value, name, tag);
}
