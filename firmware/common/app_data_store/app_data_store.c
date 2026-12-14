/* The badge's files (app_data_store.h). From the SDGOODS reference store (Apache-2.0), without its
   demo boot counter. SPDX-License-Identifier: Apache-2.0 */
#include "app_data_store.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "esp_heap_caps.h"
#include "esp_rom_crc.h"
#include "esp_log.h"
#include "badge_hal.h"
#ifdef ESP_PLATFORM
#include "esp_vfs_fat.h"
#endif

static const char *TAG = "app_data";
static char s_dir[64];               /* /appdata/<project>, "" without appdata */

const char *app_data_store_dir(void) { return s_dir; }

#define ADS_MAGIC   0x31534441u   /* "ADS1" */
#define ADS_HEADER  12            /* magic, length, CRC-32 (little endian) */
#define ADS_MAX     (256 * 1024)

static bool s_opened, s_open_ok;

bool app_data_store_unavailable(void)
{
    return !app_data_store_open() && hal_appdata_available();
}

bool app_data_store_open(void)
{
    if (s_opened) {
        return s_open_ok;
    }
    s_opened = true;
    if (!hal_appdata_available()) {
        ESP_LOGI(TAG, "no appdata partition: files go to NVS");
        return false;
    }
    const size_t int_before = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
    s_open_ok = hal_appdata_dir(s_dir, sizeof s_dir) == ESP_OK;
    if (!s_open_ok) s_dir[0] = 0;
    ESP_LOGI(TAG, "appdata %s; the mount took %d bytes of internal RAM", s_open_ok ? s_dir : "unavailable",
             (int)int_before - (int)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
    return s_open_ok;
}

static bool path_of(const char *name, const char *suffix, char *out, size_t size)
{
    if (!s_dir[0] || !name || !name[0] || strchr(name, '/')) {
        return false;
    }
    /* FAT allows 64 characters. Reserve g..v followed by 63 hex digits
       for temporary catalog records, encoding the first nibble losslessly.
       Final names and the recovery path for ordinary files stay unchanged. */
    static const char hex[] = "0123456789abcdef";
    if (strlen(name) == 64 && strspn(name + 1, hex) == 63) {
        const char *digit = strchr(hex, name[0]);
        if (!digit) return false;
        if (*suffix) {
            int n = snprintf(out, size, "%s/%c%s", s_dir, 'g' + (int)(digit - hex), name + 1);
            return n > 0 && (size_t)n < size;
        }
    }
    int n = snprintf(out, size, "%s/%s%s", s_dir, name, suffix);
    return n > 0 && (size_t)n < size;
}

static void put32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static bool write_all(int fd, const void *data, size_t len)
{
    const uint8_t *p = data;
    while (len) {
        ssize_t w = write(fd, p, len);
        if (w <= 0) {
            return false;
        }
        p += w;
        len -= (size_t)w;
    }
    return true;
}

/* Compare both the encoded header (including its CRC) and every payload
   byte before replacing the old file, with constant verification memory. */
static bool matches_record(const char *path, const uint8_t header[ADS_HEADER],
                           const uint8_t *bytes, size_t len)
{
    int fd = open(path, O_RDONLY);
    if (fd < 0) return false;
    uint8_t block[512];
    struct stat st;
    bool ok = fstat(fd, &st) == 0 && st.st_size == (off_t)(ADS_HEADER + len) &&
              read(fd, block, ADS_HEADER) == ADS_HEADER && !memcmp(block, header, ADS_HEADER);
    while (ok && len) {
        size_t want = len < sizeof block ? len : sizeof block;
        ssize_t got = read(fd, block, want);
        ok = got > 0 && !memcmp(block, bytes, (size_t)got);
        if (ok) {
            bytes += got;
            len -= (size_t)got;
        }
    }
    close(fd);
    return ok;
}

long long app_data_store_free(void)
{
#ifdef ESP_PLATFORM
    char base[32];
    const char *slash = s_dir[0] ? strchr(s_dir + 1, '/') : NULL;      /* "/appdata/<project>": "/appdata" */
    size_t n = slash ? (size_t)(slash - s_dir) : 0;
    if (!n || n >= sizeof base) return -1;
    memcpy(base, s_dir, n), base[n] = 0;
    uint64_t total = 0, free_bytes = 0;
    return esp_vfs_fat_info(base, &total, &free_bytes) == ESP_OK ? (long long)free_bytes : -1;
#else
    return -1;
#endif
}

bool app_data_store_save(const char *name, const void *data, size_t len)
{
    char path[112], tmp[112];
    if (!app_data_store_open() || !path_of(name, "", path, sizeof path) || !path_of(name, ".new", tmp, sizeof tmp) ||
        len > ADS_MAX) {
        return false;
    }
    /* Erases and wear-levelling: about 45 ms a 4 KB sector, plus the FAT and the directory. */
    int window = 200 + (int)(len / 64);
    hal_flash_window(window);
    bool ok;
    if (len == 0) {
        ok = (unlink(tmp) == 0 || errno == ENOENT) &&
             (unlink(path) == 0 || errno == ENOENT);
    } else {
        /* If a restart left only the staging file, protect it before O_TRUNC.
           Otherwise a failed retry destroys the last recoverable version. */
        struct stat st;
        if (stat(path, &st) < 0 &&
            (errno != ENOENT || (rename(tmp, path) != 0 && errno != ENOENT))) {
            hal_flash_window_end();
            return false;
        }
        uint8_t head[ADS_HEADER];
        put32(head, ADS_MAGIC);
        put32(head + 4, (uint32_t)len);
        put32(head + 8, esp_rom_crc32_le(0, data, len));
        int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, 0666);
        ok = fd >= 0 && write_all(fd, head, sizeof head) && write_all(fd, data, len) && fsync(fd) == 0;
        if (fd >= 0) {
            ok = close(fd) == 0 && ok;
        }
        /* Verify before discarding the prior file. A valid staging file is
           the committed record once the old path disappears, even if FAT
           cannot rename it until the next write. */
        ok = ok && matches_record(tmp, head, data, len);
        if (ok) ok=unlink(path)==0 || errno==ENOENT;
        if (!ok) {                                 /* (say why: a full partition looked like damage) */
            ESP_LOGW(TAG, "'%s' (%u bytes) not saved: %s; %lld bytes free", name, (unsigned)len, strerror(errno),
                     app_data_store_free());
            unlink(tmp);
        }
        else if (rename(tmp,path)!=0)
            ESP_LOGW(TAG,"'%s' kept at recovery path",name);
    }
    hal_flash_window_end();
    if (!ok) {
        ESP_LOGW(TAG, "save '%s' (%u bytes) failed: errno %d", name, (unsigned)len, errno);
    }
    return ok;
}

enum load_result { UNREADABLE, LOADED, NO_MEMORY };

static enum load_result load_path(const char *path, char **data, size_t *len)
{
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        return UNREADABLE;
    }
    uint8_t head[ADS_HEADER];
    struct stat st;
    bool ok = fstat(fd, &st) == 0 && read(fd, head, sizeof head) == (ssize_t)sizeof head &&
              get32(head) == ADS_MAGIC && get32(head + 4) <= ADS_MAX &&
              (off_t)(ADS_HEADER + get32(head + 4)) == st.st_size;
    size_t n = ok ? get32(head + 4) : 0;
    char *b = ok ? heap_caps_malloc(n + 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) : NULL;
    if (ok && !b) {
        close(fd);
        ESP_LOGW(TAG, "insufficient PSRAM to read %u bytes", (unsigned)n);
        return NO_MEMORY;
    }
    size_t got = 0;
    while (b && got < n) {
        ssize_t r = read(fd, b + got, n - got);
        if (r <= 0) {
            break;
        }
        got += (size_t)r;
    }
    close(fd);
    ok = b && got == n && esp_rom_crc32_le(0, (const uint8_t *)b, n) == get32(head + 8);
    if (!ok) {
        free(b);
        ESP_LOGW(TAG, "'%s' is damaged (header or CRC): ignored", path);
        return UNREADABLE;
    }
    b[n] = 0;
    *data = b;
    *len = n;
    return LOADED;
}

bool app_data_store_load(const char *name, char **data, size_t *len)
{
    char path[112], tmp[112];
    *data = NULL;
    *len = 0;
    if (!app_data_store_open() || !path_of(name, "", path, sizeof path) || !path_of(name, ".new", tmp, sizeof tmp)) {
        return false;
    }
    /* "<name>.new" too: a restart between unlink and rename in save() leaves only that one. */
    enum load_result result = load_path(path, data, len);
    return result == LOADED || (result == UNREADABLE && load_path(tmp, data, len) == LOADED);
}

bool app_data_store_missing(const char *name)
{
    char path[112];
    struct stat st;
    return app_data_store_open() &&
           path_of(name, "", path, sizeof path) && stat(path, &st) < 0 && errno == ENOENT &&
           path_of(name, ".new", path, sizeof path) && stat(path, &st) < 0 && errno == ENOENT;
}

bool app_data_store_delete(const char *name)
{
    return app_data_store_save(name, NULL, 0) && app_data_store_missing(name);
}
