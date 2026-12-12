/* app_state.c on the host: an app's store across switches, writes, limits and deletion; the shell's. */
#include "app_state.h"
#include "jv_port.h"
#include "kernel_abi.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int fails, checks, kicks;
#define CHECK(c, ...) do { checks++; if (!(c)) { fails++; printf("FAIL %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)
static void kick(void) { kicks++; }

static void run(int slot) { app_state_prepare(slot); app_state_activate(); }
static void drain(void) { for (int i = 0; i < 40 && app_state_flush(); i++) jv_sleep_ms(50); }
static bool file_has(const char *name, const char *needle)
{
    char *d = NULL;
    size_t n = 0;
    bool ok = jv_file_load(name, &d, &n) && memmem(d, n, needle, strlen(needle));
    free(d);
    return ok;
}
static const char *shell_get(const char *k)
{
    static char v[KABI_LIMIT_APP_STORE + 1];
    int n = app_state_shell_get(k, v, KABI_LIMIT_APP_STORE);
    if (n < 0) return NULL;
    v[n] = 0;
    return v;
}
static const char *get(const char *k)
{
    static char v[KABI_LIMIT_APP_STORE + 1];
    int n = app_state_get(k, v, KABI_LIMIT_APP_STORE);
    if (n < 0) return NULL;
    v[n] = 0;
    return v;
}

int main(void)
{
    char dir[] = "/tmp/app_state_XXXXXX";
    if (!mkdtemp(dir)) return 2;
    setenv("JV_FILES_DIR", dir, 1);
    jv_file_save(".state-shell", "\x06\x02\x00volume30", 11);   /* kept by an earlier boot */
    app_state_init(kick);

    /* The shell's store: read at start, there with no app, written like an app's. */
    CHECK(shell_get("volume") && !strcmp(shell_get("volume"), "30"), "the shell's store read at start");
    CHECK(app_state_shell_set("light", "100", 3) == 0 && !strcmp(shell_get("light"), "100"), "shell set then get");
    drain();
    CHECK(file_has(".state-shell", "light100") && file_has(".state-shell", "volume30"), "the worker wrote the shell's store");

    CHECK(app_state_set("a", "1", 1) == 2 && !get("a"), "before any app: no store");
    run(3);
    CHECK(!get("move") && app_state_set("move", "e2e4", 4) == 0 && !strcmp(get("move"), "e2e4"), "set then get");
    drain();
    CHECK(file_has(".state-03", "e2e4"), "the worker wrote slot 3");

    /* The second write within a second waits; the app keeps reading its newest value.
       (After a full gap the first write goes at once, then the next one waits.) */
    jv_sleep_ms(1100);
    app_state_set("move", "d2d4", 4);
    CHECK(app_state_flush() == 0 && file_has(".state-03", "d2d4"), "after a quiet second: written at once");
    app_state_set("move", "e7e5", 4);
    uint32_t due = app_state_flush();
    CHECK(due > 0 && due <= 1000 && file_has(".state-03", "d2d4") && !strcmp(get("move"), "e7e5"), "throttled write: %u", due);
    int before = kicks;
    CHECK(app_state_set("move", "e7e5", 4) == 0 && kicks == before, "an unchanged value is no write");

    /* Switching away before the write: the old app's change goes out, and comes back if it returns first. */
    run(APP_STATE_NONE);
    CHECK(app_state_set("x", "y", 1) == 2 && !get("move"), "Home has no store");
    run(3);
    CHECK(!strcmp(get("move"), "e7e5"), "taken back unwritten: %s", get("move") ? get("move") : "nil");
    run(5);
    CHECK(!get("move"), "another app sees nothing of slot 3's");
    drain();
    CHECK(file_has(".state-03", "e7e5") && jv_file_missing(".state-05"), "slot 3 written after the switch; 5 has nothing");

    /* Relaunching the same app (an in-place update) keeps the store in RAM. */
    app_state_set("level", "2", 1);
    run(5);
    CHECK(!strcmp(get("level"), "2"), "same slot again: kept");

    /* Limits: the whole store, removal, binary values. */
    static char big[KABI_LIMIT_APP_STORE];
    memset(big, 'z', sizeof big);
    CHECK(app_state_set("big", big, KABI_LIMIT_APP_STORE - 9 - 6) == 0, "fills to the limit (level: 9 bytes, big: 6 + value)");
    CHECK(app_state_set("more", "1", 1) == 1, "full");
    CHECK(app_state_set("big", NULL, 0) == 0 && !get("big") && app_state_set("more", "a\0b", 3) == 0 &&
          app_state_get("more", big, sizeof big) == 3 && !memcmp(big, "a\0b", 3), "removed, then binary value");
    drain();

    /* A new app runs from RAM until it has a slot; adopting writes over a stale file. */
    jv_file_save(".state-07", "\x01\x01\x00kv", 5);
    run(APP_STATE_NEW);
    CHECK(!get("k") && app_state_set("fresh", "1", 1) == 0, "a new app starts empty");
    drain();
    CHECK(file_has(".state-07", "kv"), "nothing written before it is saved");
    app_state_adopt(7);
    drain();
    CHECK(file_has(".state-07", "fresh") && !file_has(".state-07", "kv"), "adopted: its own store replaces the stale one");
    run(APP_STATE_NEW);
    app_state_adopt(8);
    drain();
    CHECK(jv_file_missing(".state-08"), "an empty new app leaves no file");

    /* Adopting a slot while another app runs (a create that failed to start): the stale store goes. */
    jv_file_save(".state-09", "\x01\x01\x00kv", 5);
    run(5);
    app_state_adopt(9);
    CHECK(jv_file_missing(".state-09") && !strcmp(get("level"), "2"), "stale store erased, the running app's kept");

    /* Unreadable: never overwritten; erase on delete. */
    jv_file_save(".state-04", "\x05garbage", 8);
    run(4);
    CHECK(app_state_set("a", "b", 1) == 2 && !get("a"), "damaged store: unavailable");
    drain();
    CHECK(file_has(".state-04", "garbage"), "damaged store kept for inspection");
    run(APP_STATE_NONE);
    CHECK(app_state_erase(4) && app_state_erase(3) && jv_file_missing(".state-03") && app_state_erase(11), "erased");
    run(3);
    CHECK(!get("move"), "a deleted app's store is gone");
    CHECK(!strcmp(shell_get("light"), "100") && !get("light"), "the shell's store is apart from the apps'");

    printf("app_state: %d/%d checks passed\n", checks - fails, checks);
    return fails != 0;
}
