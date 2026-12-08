#pragma once

#include <stdbool.h>

typedef struct {
    const char *id, *title_json, *code;
} app_source_t;

/* On success read/import return one verified allocation, owned by the caller.
   All other fields point into id. Missing excludes damaged or unreadable files. */
bool app_source_read(int slot, app_source_t *out);
bool app_source_import(int slot, const app_source_t *src, app_source_t *out);
bool app_source_replace(int slot, const app_source_t *src, app_source_t *out);
bool app_source_missing(int slot);
bool app_source_delete(int slot);
void app_source_release(app_source_t *source);
