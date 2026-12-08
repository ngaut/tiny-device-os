#pragma once
#include "esp_vfs_fat.h"

/* A failed mount may initialize wear-levelling metadata on otherwise erased
   flash. Check the logical volume, including its last sector, before formatting. */
esp_err_t badge_appdata_mount(const char *base, const char *label, wl_handle_t *handle);
