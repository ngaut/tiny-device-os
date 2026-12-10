/* User programs live in writable appdata. Only shell libraries are linked. */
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
static atomic_bool update_ui;
static bool updates[APP_LOCAL_LIMIT + 1];
static bool reserved[APP_LOCAL_LIMIT + 1];
static void generated_key(int slot, char key[16]) { snprintf(key,16,".jarvis-%02u",(unsigned)slot); }

bool app_catalog_generated(int slot)
{
    return slot > 0 && slot <= APP_LOCAL_LIMIT && generated[slot];
}

/* Values 0..3 are persistent. Run is only a queued action. */
enum { INBOX, KEPT, TRASH, DELETED, RUN_APP, RENAME, STOP_TO_TRASH, UPDATE, DISCARD_UPDATE, JOB_STRIDE };
#ifdef ESP_PLATFORM
static const char *const folders[] = {"Inbox", "Kept", "Trash", "Deleted"};
#endif
/* The last slot represents the single server app already in the badge's store.
   Its metadata is namespaced so an identical local source stays independent. */
#define SLOTS (APP_SAVED_SLOT + 1)
#define NAME_LIMIT 16

static atomic_int marks[SLOTS], pending_mark;
static char names[SLOTS][NAME_LIMIT + 1], pending_name[NAME_LIMIT + 1];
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

void app_catalog_ui_loading(void) { update_ui=false; }

bool app_catalog_busy(void) { return pending_mark > 0; }
bool app_catalog_saved_kept(void) { return marks[APP_SAVED_SLOT] == KEPT; }

static const char *identity(int i) { return i == APP_SAVED_SLOT ? remote_id : catalog[i].id; }
#ifdef ESP_PLATFORM
static void name_key(const char *id, char key[65])
{
    char buf[80];
    snprintf(buf, sizeof buf, "name:%s", id);
    jv_sha256_text(buf, strlen(buf), key);
}

static bool persist(const char *key, const void *bytes, size_t n)
{
    char *data = NULL;
    size_t len;
    bool ok = app_data_store_save(key, bytes, n) && app_data_store_load(key, &data, &len) && len == n &&
              !memcmp(data, bytes, n);
    free(data);
    return ok;
}
#endif

/* A slot's name; the saved Jarvis app also keeps its folder as one byte under its id (writable
   slots keep theirs in NVS: folder_record). */
static int read_metadata(const char *id, char *name, int folder, bool saved)
{
    name[0] = 0;
#ifdef ESP_PLATFORM
    char *data = NULL, key[65];
    size_t len;
    if (saved && app_data_store_load(id, &data, &len)) {
        if (len == 1 && (unsigned char)data[0] <= DELETED) folder = data[0];
        free(data);
    }
    name_key(id, key);
    if (app_data_store_load(key, &data, &len)) {
        if (len <= NAME_LIMIT) {
            memcpy(name, data, len);
            name[len] = 0;
        }
        free(data);
    }
#else
    (void)id;
    (void)saved;
#endif
    return folder;
}

#ifdef ESP_PLATFORM
/* Folder changes are tiny. A single NVS entry avoids rewriting the FAT and
   its directory on every tap. Include the source identity in the key. */
static bool folder_record(int i, const char *id, uint8_t *value, bool save)
{
    nvs_handle_t h;
    if (nvs_open("lua_folder", save ? NVS_READWRITE : NVS_READONLY, &h) != ESP_OK) return false;
    char key[16];
    snprintf(key, sizeof key, "%02x%.13s", (unsigned)i & 255, id);
    if (save && !value) {
        hal_flash_window(1);
        esp_err_t err = nvs_erase_key(h, key);
        bool erased = err == ESP_ERR_NVS_NOT_FOUND || (err == ESP_OK && nvs_commit(h) == ESP_OK);
        hal_flash_window_end();
        nvs_close(h);
        return erased;
    }
    bool ok = true;
    if (save) {
        hal_flash_window(1);
        ok = nvs_set_u8(h, key, *value) == ESP_OK && nvs_commit(h) == ESP_OK;
        hal_flash_window_end();
    }
    uint8_t readback;
    ok = ok && nvs_get_u8(h, key, &readback) == ESP_OK && readback <= TRASH && (!save || *value == readback);
    if (ok) *value = readback;
    nvs_close(h);
    return ok;
}

#endif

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
        if (generated[i] && marks[i]==KEPT && !strcmp(digest,digests[i])) return i;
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
        if (!generated[i] || marks[i]!=KEPT) continue;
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
    if (!update_ui) return "Install the updated Kept UI to review app updates.";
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
            marks[i]=read_metadata(identity(i),names[i],KEPT,false);
#ifdef ESP_PLATFORM
            uint8_t state;
            if (folder_record(i,identity(i),&state,false)) marks[i]=state;
#endif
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
        if (generated[i] && marks[i]==KEPT && !strcmp(id,identity(i))) { slot=i; break; }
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
    if (fresh) { marks[slot]=KEPT; names[slot][0]=0; }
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
        marks[i] = DELETED;
        if (!app_source_read(i, &catalog[i])) {
            if (!app_source_missing(i)) {
                damaged++;
                jv_log("catalog: cannot read %d", i);
            }
            continue;
        }
        app_count = i;
        marks[i] = read_metadata(identity(i), names[i], INBOX, false);
        uint8_t state;
        if (folder_record(i, identity(i), &state, false)) marks[i] = state;
        count++;
        jv_log("catalog: writable %d %.12s %s", i, identity(i), folders[marks[i]]);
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
            marks[slot]=INBOX;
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
    uint8_t inbox = INBOX;
    if (app_state_erase(slot) && folder_record(slot, id, &inbox, true) && app_source_import(slot, &src, &file)) {
        jv_lock(host.vm_lock);
        catalog[slot] = file;
        names[slot][0] = 0;
        marks[slot] = INBOX;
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
   also applies staged versions: the same slot, title, folder, name and store,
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
            result = marks[i] == KEPT ? i : APP_REPLACE_ELSEWHERE;
            slot = -1;
            break;
        }
        if (!strcmp(catalog[i].id, old_id) && marks[i] == KEPT) slot = i;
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
    char id[65] = "", name[NAME_LIMIT + 1] = "";
    int folder = DELETED;
    if (copy) {
        char key[80];
        snprintf(key, sizeof key, "saved:%s", digest);
        jv_sha256_text(key, strlen(key), id);
        folder = read_metadata(id, name, KEPT, true);
    }
    jv_lock(host.vm_lock);
    char *previous = remote_code;
    remote_code = copy;
    strcpy(remote_id, id);
    strcpy(names[APP_SAVED_SLOT], name);
    marks[APP_SAVED_SLOT] = folder;
    app_preview_forget(APP_SAVED_SLOT);
    ++revision;
    jv_unlock(host.vm_lock);
    free(previous);
    if (copy) jv_log("catalog: saved Jarvis %.12s state=%d", digest, folder);
}

static bool move_to(int i, int folder)
{
#ifdef ESP_PLATFORM
    uint8_t mark = folder;
    bool ok = i == APP_SAVED_SLOT ? persist(identity(i), &mark, 1) : folder_record(i, identity(i), &mark, true);
    jv_log("catalog: app %d -> %s: %s", i, folders[folder], ok ? "verified" : "save failed");
    if (!ok) return false;
#endif
    marks[i] = folder;
    return true;
}

bool app_catalog_keep_saved(void)
{
    return remote_code && (app_catalog_saved_kept() || move_to(APP_SAVED_SLOT, KEPT));
}

static bool delete_trashed(int i)
{
    if (marks[i] != TRASH) return false;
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
#ifdef ESP_PLATFORM
        folder_record(i,identity(i),NULL,true);
#endif
    } else {
#ifdef ESP_PLATFORM
        if (!app_source_delete(i)) return false;
        if (!folder_record(i, identity(i), NULL, true)) jv_log("catalog: stale folder metadata %d", i);
#else
        return false;
#endif
    }

    /* Only discard metadata after source absence is confirmed. */
#ifdef ESP_PLATFORM
    char key[65];
    name_key(identity(i), key);
    if (!app_data_store_missing(key) && !app_data_store_delete(key)) jv_log("catalog: stale name %d", i);
    if (i == APP_SAVED_SLOT && !app_data_store_missing(identity(i)) && !app_data_store_delete(identity(i)))
        jv_log("catalog: stale saved-app folder");
#endif
    jv_lock(host.vm_lock);
    names[i][0] = 0;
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
    marks[i] = DELETED;
    jv_unlock(host.vm_lock);
    jv_log("catalog: app %d -> Deleted: verified", i);
    return true;
}

#ifdef ESP_PLATFORM
/* Write the new source over slot i, then move its folder and name to the new
   identity. Records for the new identity are written first: an interruption
   leaves either the old app with its records or the new one with its own. */
static bool replace_source(int i, const char *id, const char *code)
{
    const char *old_id = catalog[i].id;
    char key[65], old_key[65];
    uint8_t kept = KEPT;
    name_key(id, key);
    name_key(old_id, old_key);
    if (!folder_record(i, id, &kept, true) || (names[i][0] && !persist(key, names[i], strlen(names[i]))))
        return false;
    app_source_t src = {id, catalog[i].title_json, code}, file;
    if (!app_source_replace(i, &src, &file)) return false;
    if (!folder_record(i, old_id, NULL, true)) jv_log("catalog: stale folder metadata %d", i);
    if (names[i][0] && !app_data_store_missing(old_key) && !app_data_store_delete(old_key))
        jv_log("catalog: stale name %d", i);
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
    if (marks[i] != KEPT) return false;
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
        if (marks[i] != KEPT || !updates[i]) return false;
        char *record = read_update(i);
        bool ok = record && install_version(i, record + 65, true);
        free(record);
        return ok;
    }
    if (action == DISCARD_UPDATE) {
        if (marks[i] != KEPT || !updates[i]) return false;
        char key[16];
        update_key(i, key);
        if (!jv_file_save(key, NULL, 0)) return false;
        jv_lock(host.vm_lock);
        updates[i] = false;
        revision++;
        jv_unlock(host.vm_lock);
        return true;
    }
    if (action == RUN_APP) return marks[i] == KEPT && host.run(i);
    if (action == STOP_TO_TRASH) {
        /* Recheck under switch_lock. Never stop a replacement app. */
        if (marks[i] != KEPT || host.active() != i || !host.stop()) return false;
        return move_to(i, TRASH);
    }
    if (action == RENAME) {
#ifdef ESP_PLATFORM
        char key[65];
        name_key(identity(i), key);
        if (!persist(key, pending_name, strlen(pending_name))) return false;
#endif
        jv_lock(host.vm_lock);
        strcpy(names[i], pending_name);
        jv_unlock(host.vm_lock);
        return true;
    }
    if (host.active() == i) return false;
    if (action == DELETED) return delete_trashed(i);
    return action >= INBOX && action <= TRASH && move_to(i, action);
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

static char *queue_job(const char *op, int i, int value, const char *name)
{
    if (app_catalog_busy() || marks[i] == DELETED) return NULL;
    if (!strcmp(op, "run") && marks[i] == KEPT)
        value = RUN_APP;
    else if ((!strcmp(op,"apply") || !strcmp(op,"discard")) && marks[i]==KEPT && app_catalog_generated(i) && updates[i])
        value = !strcmp(op,"apply") ? UPDATE : DISCARD_UPDATE;
    else if (!strcmp(op, "stop_trash") && marks[i] == KEPT && host.active() == i)
        value = STOP_TO_TRASH;
    else if (!strcmp(op, "rename") && name && *name && strlen(name) <= NAME_LIMIT) {
        strcpy(pending_name, name);
        value = RENAME;
    } else if (strcmp(op, "mark") || host.active() == i || value < INBOX || value > DELETED ||
               (value == DELETED && marks[i] != TRASH))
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

char *app_catalog_op(const char *op, int i, int value, const char *name, bool marked)
{
    if (!strcmp(op,"supports_updates")) { update_ui=true; return NULL; }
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
    if (!strcmp(op, "state")) return json_number(code ? marks[i] : DELETED);
    if (!code) return NULL;

    if (!strcmp(op, "title"))
        return strdup(i == APP_SAVED_SLOT ? "[\"Saved Jarvis app\"]" : catalog[i].title_json);
    if (!strcmp(op, "id")) return catalog_string(identity(i));
    if (!strcmp(op, "name")) return catalog_string(names[i]);
    if (!strcmp(op,"update")) return json_bool(app_catalog_generated(i) && updates[i]);
    if (!strcmp(op, "paused")) return json_bool(i == APP_SAVED_SLOT && host.paused());
    if (!strcmp(op, "preview")) return json_bool(app_preview_show(code));
    if (!strcmp(op, "cached")) return app_preview_cached(i, value, marked) ? json_bool(true) : NULL;
    if (!strcmp(op, "icon_async")) return json_bool(app_preview_tile(i, code, value, marked));
    return queue_job(op, i, value, name);
}
