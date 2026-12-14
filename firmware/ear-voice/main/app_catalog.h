#pragma once
#include "jv_port.h"
struct cJSON;

/* Record slots 1..APP_LOCAL_LIMIT: the shell's catalog index is the slot. */
enum { APP_LOCAL_LIMIT = 64 };

/* Storage jobs hold switch_lock and may call run, which waits for Lua.
   Never take switch_lock on the Lua task. Lua owns the view of the directory
   while holding vm_lock. Writers take it only to publish changes. */
typedef struct {
    jv_mutex_t *vm_lock, *switch_lock;
    int (*active)(void);
    const char *(*paused)(void);   /* the hash of the Jarvis app whose launch at boot is paused, or "" */
    bool (*run)(int slot);
    /* A Kept app's new version (switch_lock held): try_version starts it as slot's
       app (an error: not running); check compiles it; launched: it is stored and running. */
    const char *(*try_version)(int slot, const char *code);
    const char *(*check)(const char *code);
    void (*launched)(int slot);
    bool (*stop)(void);    /* switch_lock held. Leave the manager open. */
    void (*wake)(void);
} app_catalog_host_t;

void app_catalog_init(app_catalog_host_t host);
bool app_catalog_busy(void);
bool app_catalog_generated(int slot);
int app_catalog_startup_generated(void);
void app_catalog_remember_launch(int slot);
bool app_catalog_room(void);   /* a slot is free for a new app (Kept and Trash share them) */
int app_catalog_kept_slot(const char *id);
struct cJSON *app_catalog_tiles_json(void);
const char *app_catalog_trash(const char *id);  /* the Kept Jarvis app at that revision, or 0 */
int app_catalog_save_generated(int target, const char *code);
/* switch_lock held. Only signed Kept apps participate in Cloud edits. */
struct cJSON *app_catalog_kept_json(void);
struct cJSON *app_catalog_revision_json(const char *digest, const char **error);
const char *app_catalog_stage(const char *digest, const char *code);
/* Lua task only (the shell's rt.sys('catalog', op, slot, value, name, tag)): a record's facts
   (count, revision, pending, active, exists, kept, name, tag, source, title, id, update, paused,
   preview) or a job (run, stop, file, delete, apply, discard). The caller owns the returned JSON. */
char *app_catalog_op(const char *op, int slot, int value, const char *name, const char *tag);
/* The storage slot of the shell's catalog index, or 0. */
int app_catalog_slot(int index);

/* Borrow source only at startup or while holding switch_lock or vm_lock. */
const char *app_catalog_source(int slot);

#ifdef ESP_PLATFORM
int app_catalog_import(const char *id, const char *title, const char *code);
/* Returns the slot (1..64) or one of these. Takes ownership of code. */
enum { APP_REPLACE_BUSY = -2, APP_REPLACE_MISSING = -3, APP_REPLACE_ELSEWHERE = -4, APP_REPLACE_FAILED = -1 };
int app_catalog_replace(const char *old_id, const char *id, char *code);
#endif
/* Storage worker only (simulator: kernel loop). */
void app_catalog_flush(void);
