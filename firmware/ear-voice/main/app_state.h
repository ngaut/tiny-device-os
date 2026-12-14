#pragma once
/* An app's own store (store.get / store.set in Lua): a storage primitive only.
   The shell has one too, ".state-shell", read at start: what it keeps (its settings) is its own.
   The running app's entries live in RAM; only the storage worker writes them,
   to ".state-NN" (one file per catalog slot). A slot keeps one app, through
   reboots and in-place updates (USB replace, applied updates and Jarvis edits),
   so the slot is the store's identity: the store is erased before the app is
   deleted from Trash, and an app new to a slot starts with an empty one.
   Format: entries of key length (1 byte), value length (2 bytes, little
   endian), key, value; KABI_LIMIT_APP_STORE bytes in all. */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum { APP_STATE_NONE = 0, APP_STATE_NEW = -1 };

/* kick: wake the storage worker (NULL: it polls app_state_flush). */
void app_state_init(void (*kick)(void));
/* Before loading an app (app switch lock held): read slot's store, or NONE
   (no store: Home) or NEW (an app not yet saved: RAM only).
   Reads, never writes, unless an older write is still pending (rare). */
void app_state_prepare(int slot);
/* The script task, as the app VM is replaced: switch to what prepare read.
   Memory only. A load without a prepare gets no store. */
void app_state_activate(void);
/* A NEW app was saved to slot: its entries go to slot's file (or remove a stale one). */
void app_state_adopt(int slot);
/* App switch lock held, the app not running: remove slot's file. False: it is still there. */
bool app_state_erase(int slot);
/* Storage worker only: write what changed. Returns ms until a waiting write is due, 0: none. */
uint32_t app_state_flush(void);

/* A copy of slot's entries (the format above) into dst (KABI_LIMIT_APP_STORE bytes): the running
   app's from memory, a switched-away app's not yet written, else its file. Its length, or -1 (none,
   unreadable). For Jarvis reading what an app keeps (data@, app_host.c). */
int app_state_copy(int slot, char *dst);
/* Entry at of n: its key and value (not terminated). Returns the next offset, or 0 at the end. */
size_t app_state_entry(const char *b, size_t n, size_t at, const char **key, size_t *klen,
                       const char **value, size_t *vlen);

/* The app VM's hooks (badge_script store_get / store_set). Memory only. */
int app_state_get(const char *key, char *out, size_t cap);
int app_state_set(const char *key, const char *value, size_t len);
/* The shell VM's: the same, in the shell's store. */
int app_state_shell_get(const char *key, char *out, size_t cap);
int app_state_shell_set(const char *key, const char *value, size_t len);
