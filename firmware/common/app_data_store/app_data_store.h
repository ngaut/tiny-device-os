/*
 * The badge's files: in its directory of the "appdata" FAT partition (/appdata/<project name>).
 *
 * app_data_store_open(): mount appdata (idempotent) and make the directory; writes nothing. false:
 *   partition absent or mount failed. Only absent partitions allow NVS fallback.
 * app_data_store_save(name, data, len): replace the file atomically: written to "<name>.new" with a
 *   header (magic, length, CRC-32) and fsync'd, then renamed over "<name>", inside the HAL's flash
 *   window. len 0 removes it. POSIX I/O, so no 4 KB stdio buffer in internal RAM.
 * app_data_store_load(name, &data, &len): the file's bytes with a trailing NUL in PSRAM; free() them.
 *   Returns false for absent or damaged files and when PSRAM cannot hold the result.
 * app_data_store_dir(): the directory, "" before open() or without appdata.
 *
 * From the SDGOODS reference store (Apache-2.0). SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

bool app_data_store_open(void);
/* A partition exists but could not be mounted. Its contents are unknown. */
bool app_data_store_unavailable(void);
/* True only when both the live and recovery paths are definitely absent. */
bool app_data_store_missing(const char *name);
bool app_data_store_delete(const char *name);
bool app_data_store_save(const char *name, const void *data, size_t len);
bool app_data_store_load(const char *name, char **data, size_t *len);
const char *app_data_store_dir(void);
/* Free bytes on the appdata partition, or -1 when unknown (no partition, or a host build). */
long long app_data_store_free(void);

#ifdef __cplusplus
}
#endif
