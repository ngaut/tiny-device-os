#pragma once
/* Which app runs (app_host.c): the catalog's host, Jarvis's installs and the app that starts at boot.
   lua_runtime.c's script_on_script, script_kept_read and script_home (lua_runtime.h) are here too. */
#include "jv_client.h"
#include "jv_port.h"
#include <stdbool.h>

bool app_host_init(jv_client_t *client);  /* its lock; first, in script_init */
void app_host_open(void);                 /* the catalog, once the Lua states exist */
void app_host_boot(void);                 /* the Jarvis app that ran last starts again */
int app_host_active(void);                /* the running app's slot, or 0 */
bool app_host_local(void);                /* a USB app runs: it may not reach Jarvis */
bool app_host_jarvis(void);               /* a Jarvis app runs */

/* lua_runtime.c's side, for app_host.c only. */
const char *runtime_load_app(int slot, const char *name, const char *code);   /* with slot's store */
const char *runtime_home(void);                                               /* no app */
const char *runtime_check(const char *name, const char *code);               /* compile only */
const char *runtime_watch_startup(void);  /* a USB app's early timers and frames, before it is stored */
bool runtime_ready(void);                  /* the app's Lua state exists */
jv_mutex_t *runtime_vm_lock(void);
void runtime_wake(void);
