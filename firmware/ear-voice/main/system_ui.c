/* Trusted USB releases use a private record outside library and app sync. */
#include "system_ui.h"
#include "jv_crypto.h"
#include "jv_port.h"
#include <stdlib.h>
#include <string.h>
#ifdef ESP_PLATFORM
#include "app_data_store.h"
#endif

static const char *const ui_names[] = {
    "apps", "chrome", "display", "keyboard", "settings", "shell", "widgets", "wifi",
    "facekit", "gestures", "sfx", "ui"
};
_Static_assert(sizeof ui_names / sizeof *ui_names == UI_COUNT, "update UI schema");

int ui_index(const char *name)
{
    for (size_t i = 0; i < UI_COUNT; i++)
        if (!strcmp(name, ui_names[i])) return (int)i;
    return -1;
}

const char *ui_name(int index) { return index>=0 && index<UI_COUNT ? ui_names[index] : NULL; }

/* NUL-separated version, then ordered (name, Lua text) pairs. */
static bool ui_parse(system_ui_t *result, char *data, size_t len)
{
    if (len < 5 || len > UI_BYTES || memcmp(data, "JUI1", 5)) return false;
    system_ui_t ui = {.data = data};
    const char *p = data + 5, *end = data + len;
    for (size_t i = 0; i < UI_COUNT; i++) {
        size_t n = strlen(ui_names[i]) + 1;
        if ((size_t)(end-p) <= n || memcmp(p, ui_names[i], n)) return false;
        p += n;
        const char *next = memchr(p, 0, end-p);
        if (!next || next == p || next-p > 65536 || *p == 27) return false;
        ui.code[i] = p;
        p = next + 1;
    }
    if (p != end) return false;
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
