/* User programs live in writable appdata. Only shell libraries are linked. */
#include "app_catalog.h"
#include "app_preview.h"
#include "app_source_store.h"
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
/* Values 0..3 are persistent. Run is only a queued action. */
enum { INBOX, KEPT, TRASH, DELETED, RUN_APP, RENAME, STOP_TO_TRASH, JOB_STRIDE };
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
static unsigned revision, queued_revision;

const char *app_catalog_source(int i)
{
    if (i == APP_SAVED_SLOT) return remote_code;
    return i > 0 && i <= app_count ? catalog[i].code : NULL;
}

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

static int read_metadata(const char *id, char *name, int folder)
{
    name[0] = 0;
#ifdef ESP_PLATFORM
    char *data = NULL, key[65];
    size_t len;
    if (app_data_store_load(id, &data, &len)) {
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
        marks[i] = read_metadata(identity(i), names[i], INBOX);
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
        } else if (slot < 0 && app_source_missing(i))
            slot = i;
    }
    if (slot < 0) goto done;
    cJSON *array = cJSON_CreateStringArray(&title, 1);
    char *json = cJSON_PrintUnformatted(array);
    cJSON_Delete(array);
    if (!json) goto done;
    app_source_t src = {id, json, code}, file;
    uint8_t inbox = INBOX;
    if (folder_record(slot, id, &inbox, true) && app_source_import(slot, &src, &file)) {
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
        folder = read_metadata(id, name, KEPT);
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
    if (i == APP_SAVED_SLOT) {
#ifdef ESP_PLATFORM
        /* Keep automatic sync parked even after deleting the saved source. */
        if (!persist("app-parked", "1", 1)) return false;
#endif
        if (!jv_script_store_save("")) return false;
        host.saved_deleted();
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
    if (!app_data_store_missing(identity(i)) && !app_data_store_delete(identity(i)))
        jv_log("catalog: stale legacy folder %d", i);
#endif
    jv_lock(host.vm_lock);
    names[i][0] = 0;
    app_preview_forget(i);
    if (i == APP_SAVED_SLOT) {
        free(remote_code);
        remote_code = NULL;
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

static bool commit_job(int i, int action)
{
    if (revision != queued_revision || !app_catalog_source(i)) return false;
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
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        uint32_t start = jv_now_ms();
        app_catalog_flush();
        jv_log("catalog: job %u ms", (unsigned)(jv_now_ms() - start));
        host.wake();
    }
}
#endif

void app_catalog_init(app_catalog_host_t hooks)
{
    host = hooks;
    read_directory();
#ifdef ESP_PLATFORM
    if (xTaskCreatePinnedToCore(catalog_worker, "catalog", 6144, NULL, 2, &catalog_task, 0) != pdPASS)
        jv_log("catalog: cannot start storage worker");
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
    if (!strcmp(op, "paused")) return json_bool(i == APP_SAVED_SLOT && host.paused());
    if (!strcmp(op, "preview")) return json_bool(app_preview_show(code));
    if (!strcmp(op, "cached")) return app_preview_cached(i, value, marked) ? json_bool(true) : NULL;
    if (!strcmp(op, "icon_async")) return json_bool(app_preview_tile(i, code, value, marked));
    return queue_job(op, i, value, name);
}
