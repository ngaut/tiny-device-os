/* Trusted USB releases use a private record outside library and app sync. */
#include "system_ui.h"
#include "kernel_abi.h"
#include "jv_crypto.h"
#include "jv_port.h"
#include <stdlib.h>
#include <string.h>
#ifdef ESP_PLATFORM
#include "app_data_store.h"
#endif

int ui_find(const system_ui_t *ui, const char *name)
{
    for (int i = 0; i < ui->count; i++)
        if (!strcmp(name, ui->name[i])) return i;
    return -1;
}

/* A library name (badge_script_name_ok): a-z first, then a-z, 0-9 and _, at most 24. */
static bool name_ok(const char *p, size_t n)
{
    if (n < 1 || n > 24 || p[0] < 'a' || p[0] > 'z') return false;
    for (size_t i = 0; i < n; i++)
        if (!((p[i] >= 'a' && p[i] <= 'z') || (p[i] >= '0' && p[i] <= '9') || p[i] == '_')) return false;
    return true;
}

/* "JUI1", then (name, Lua text) pairs, each NUL-terminated: distinct names, at most UI_FILES, one of
   them the shell. */
static bool ui_parse(system_ui_t *result, char *data, size_t len)
{
    if (len < 5 || len > UI_BYTES || memcmp(data, "JUI1", 5)) return false;
    system_ui_t ui = {.data = data};
    const char *p = data + 5, *end = data + len;
    while (p < end) {
        if (ui.count == UI_FILES) return false;
        const char *stop = memchr(p, 0, end-p);
        if (!stop || !name_ok(p, stop-p) || ui_find(&ui, p) >= 0) return false;
        ui.name[ui.count] = p;
        p = stop + 1;
        const char *next = p < end ? memchr(p, 0, end-p) : NULL;
        if (!next || next == p || next-p > KABI_LIMIT_FILE_BYTES || *p == 27) return false;
        ui.code[ui.count++] = p;
        p = next + 1;
    }
    if (ui_find(&ui, "shell") < 0) return false;
    *result = ui;
    return true;
}

uint8_t ui_install(const char *digest, const char *data, size_t len, ui_swap_fn swap)
{
    if (!len || len > UI_BYTES) return 255;
    char hash[65];
    jv_sha256_text(data, len, hash);
    if (strcmp(hash, digest)) return 255;
    bool recover = len == sizeof UI_RECOVER && !memcmp(data, UI_RECOVER, len);
    system_ui_t candidate = {0};
    if (!recover) {
        char *copy = jv_alloc_big(len);
        if (!copy) return 255;
        memcpy(copy, data, len);
        if (!ui_parse(&candidate, copy, len)) { free(copy); return 255; }
    }
    uint8_t result = swap(&candidate, recover);
    if (result == 1) {
#ifdef ESP_PLATFORM
        bool saved = recover ? app_data_store_delete("system-ui") :
                               app_data_store_save("system-ui", data, len);
#else
        bool saved = jv_file_save(".system-ui", data, recover ? 0 : len);
#endif
        if (saved) {
            result = recover ? 2 : 1;
        } else {
            result = 254;
            if (swap(&candidate, true) != 1) jv_log("system UI: rollback failed, restart badge");
        }
    }
    free(candidate.data);
    return result;
}

void ui_restore(system_ui_t *ui)
{
    char *data = NULL;
    size_t len = 0;
#ifdef ESP_PLATFORM
    bool found = app_data_store_load("system-ui", &data, &len);
#else
    bool found = jv_file_load(".system-ui", &data, &len);
#endif
    if (found && ui_parse(ui, data, len)) {
        char hash[65];
        jv_sha256_text(data, len, hash);
        jv_log("system UI: writable %.12s", hash);
    } else {
        free(data);
        jv_log("system UI: recovery");
    }
}
