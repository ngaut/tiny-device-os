/* One CRC-protected record per source. Missing slots stay vacant: deleting
   one entry never changes another app's number, hash, name or pending job. */
#include "app_source_store.h"
#include "app_catalog.h"
#include "app_data_store.h"
#include "jv_crypto.h"
#include "jv_port.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static bool lua_path(int slot, char key[16])
{
    if (slot < 1 || slot > APP_LOCAL_LIMIT) return false;
    snprintf(key, 16, "lua-%02u", (unsigned)slot);
    return true;
}

/* Format: SHA256 NUL title (JSON array) NUL source. The loader owns one
   allocation, freed via id. No allocation for empty slots. */
bool app_source_read(int slot, app_source_t *file)
{
    char key[16], digest[65], *buf;
    size_t n;
    if (!lua_path(slot, key)) return false;
    if (!app_data_store_load(key, &buf, &n)) return false;
    if (n < 69 || buf[64] || buf[65] != '[') goto invalid;
    char *end = memchr(buf + 65, 0, n - 65);
    if (!end || end[-1] != ']' || end - buf > 2048) goto invalid;
    char *code = end + 1;
    size_t len = n - (size_t)(code - buf);
    if (!len || len > KABI_LIMIT_SCRIPT_CODE || memchr(code, 0, len)) goto invalid;
    jv_sha256_text(code, len, digest);
    if (memcmp(digest, buf, 65)) goto invalid;
    *file = (app_source_t){buf, buf + 65, code};
    return true;
invalid:
    free(buf);
    return false;
}

bool app_source_delete(int slot)
{
    char key[16];
    if (!lua_path(slot, key)) return false;
    return app_data_store_delete(key);
}

/* Only an explicit USB request may import sources.
   Restarting an interrupted import must never overwrite an existing file.
   The owner's replace overwrites one Kept slot: one atomic rename. */
static bool store(int slot, const app_source_t *src, app_source_t *out, bool overwrite)
{
    char key[16], digest[65];
    if (!lua_path(slot, key)) return false;
    size_t t = strlen(src->title_json) + 1, len = strlen(src->code);
    if (strlen(src->id) != 64 || !len || len > KABI_LIMIT_SCRIPT_CODE || t < 3 || t > 1984 ||
        src->title_json[0] != '[' || src->title_json[t - 2] != ']')
        return false;
    jv_sha256_text(src->code, len, digest);
    if (strcmp(src->id, digest)) return false;
    if (overwrite || app_data_store_missing(key)) {
        size_t n = 65 + t + len;
        char *buf = jv_alloc_big(n);
        if (!buf) return false;
        memcpy(buf, src->id, 65);
        memcpy(buf + 65, src->title_json, t);
        memcpy(buf + 65 + t, src->code, len);
        bool ok = app_data_store_save(key, buf, n);
        free(buf);
        if (!ok) return false;
    }
    app_source_t check;
    if (!app_source_read(slot, &check)) return false;
    bool same = !strcmp(check.id, src->id) && !strcmp(check.title_json, src->title_json);
    if (same)
        *out = check;
    else
        app_source_release(&check);
    return same;
}

bool app_source_import(int slot, const app_source_t *src, app_source_t *out)
{
    return store(slot, src, out, false);
}

bool app_source_replace(int slot, const app_source_t *src, app_source_t *out)
{
    return store(slot, src, out, true);
}

bool app_source_missing(int slot)
{
    char key[16];
    if (!lua_path(slot, key)) return false;
    return app_data_store_missing(key);
}

void app_source_release(app_source_t *src)
{
    free((void *)src->id);
    *src = (app_source_t){0};
}
