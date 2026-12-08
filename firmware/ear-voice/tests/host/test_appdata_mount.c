#include "appdata_mount.h"
#include <assert.h>
#include <string.h>

static uint8_t volume[8193];
static bool mounted, formatted, unreadable;
static int handles, reads;
esp_err_t esp_vfs_fat_spiflash_mount_rw_wl(const char *base, const char *label,
        const esp_vfs_fat_mount_config_t *cfg, wl_handle_t *h)
{
    assert(!handles++);
    *h = 0;
    if (cfg->format_if_mount_failed) { formatted = true; mounted = true; }
    return mounted ? ESP_OK : ESP_FAIL;
}
size_t wl_size(wl_handle_t h) { return sizeof volume; }
esp_err_t wl_unmount(wl_handle_t h) { assert(handles-- == 1); return ESP_OK; }
esp_err_t wl_read(wl_handle_t h, size_t off, void *data, size_t len)
{
    ++reads;
    assert(off + len <= sizeof volume);
    if (unreadable && off) return ESP_FAIL;
    memcpy(data, volume + off, len);
    return ESP_OK;
}
int main(void)
{
    wl_handle_t handle;
    memset(volume, 0xff, sizeof volume);
    volume[sizeof volume-1] = 0;
    assert(badge_appdata_mount("/appdata","appdata",&handle) != ESP_OK);
    assert(!formatted && !handles);
    volume[sizeof volume-1] = 0xff;
    unreadable = true;
    assert(badge_appdata_mount("/appdata","appdata",&handle) != ESP_OK);
    assert(!formatted && !handles);
    unreadable = false;
    assert(badge_appdata_mount("/appdata","appdata",&handle) == ESP_OK && formatted);
    wl_unmount(handle);
    formatted = false;
    reads = 0;
    assert(badge_appdata_mount("/appdata","appdata",&handle) == ESP_OK);
    assert(!formatted && !reads);
    return 0;
}
