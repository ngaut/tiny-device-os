#include "appdata_mount.h"

#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>

#include "esp_log.h"

static bool erased_volume(wl_handle_t handle)
{
    const size_t size = wl_size(handle);
    const size_t block = 4096;
    if (!size) return false;
    uint8_t *buf = malloc(block);
    if (!buf) return false;
    bool erased = true;
    for (size_t off = 0; erased && off < size; off += block) {
        size_t len = size - off < block ? size - off : block;
        erased = wl_read(handle, off, buf, len) == ESP_OK;
        for (size_t i = 0; erased && i < len; ++i) erased = buf[i] == 0xff;
    }
    free(buf);
    return erased;
}

esp_err_t badge_appdata_mount(const char *base, const char *label, wl_handle_t *handle)
{
    esp_vfs_fat_mount_config_t config = {.max_files = 8, .allocation_unit_size = 4096};
    *handle = WL_INVALID_HANDLE;
    esp_err_t err = esp_vfs_fat_spiflash_mount_rw_wl(base, label, &config, handle);
    if (err == ESP_OK || *handle == WL_INVALID_HANDLE) return err;

    /* ESP-IDF 5.5 leaves its WL handle open when mounting FAT fails. */
    bool blank = err == ESP_FAIL && erased_volume(*handle);
    esp_err_t close_err = wl_unmount(*handle);
    *handle = WL_INVALID_HANDLE;
    if (close_err != ESP_OK) return close_err;
    if (!blank) return err;

    ESP_LOGI("appdata", "Initializing filesystem on erased app storage");
    config.format_if_mount_failed = true;
    err = esp_vfs_fat_spiflash_mount_rw_wl(base, label, &config, handle);
    if (err != ESP_OK && *handle != WL_INVALID_HANDLE) {
        wl_unmount(*handle);
        *handle = WL_INVALID_HANDLE;
    }
    return err;
}
