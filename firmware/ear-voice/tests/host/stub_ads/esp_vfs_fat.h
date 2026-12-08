#pragma once
#include "esp_stubs.h"
typedef int wl_handle_t;
#define WL_INVALID_HANDLE (-1)
typedef struct {
    bool format_if_mount_failed;
    int max_files;
    size_t allocation_unit_size;
} esp_vfs_fat_mount_config_t;
esp_err_t esp_vfs_fat_spiflash_mount_rw_wl(const char *, const char *, const esp_vfs_fat_mount_config_t *, wl_handle_t *);
esp_err_t wl_read(wl_handle_t handle, size_t offset, void *dest, size_t size);
esp_err_t wl_unmount(wl_handle_t handle);
size_t wl_size(wl_handle_t handle);
