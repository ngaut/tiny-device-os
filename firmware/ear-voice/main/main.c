/*
 * The badge's kernel: start the hardware, the links to Jarvis and the two Lua states, then run the
 * kernel's loop (kernel.c). Everything the wearer sees and every decision about a press is the
 * system shell's (Lua, from Jarvis: badge_scripts/lib/shell.lua); see abi/kernel.toml.
 *
 * Built on the SDGOODS badge platform (Apache-2.0): the panel, touch and power code are in
 * firmware/common/badge_hal. SPDX-License-Identifier: Apache-2.0
 */
#include <stdlib.h>
#include "esp_pm.h"
#include "esp_sleep.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "badge_hal.h"
#include "cJSON.h"
#include "jv_port.h"
#include "imu.h"
#include "kernel.h"
#include "kernel_abi.h"
#include "lua_runtime.h"
#include "text.h"
#include "sugarat_audio.h"
#include "sugarat_battery.h"
#include "usb_link.h"
#include "voice.h"
#include "wifi.h"

/* The text renderer's glyph cache: one lock for the tasks that draw text. */
static jv_mutex_t *text_mu;
static void text_lock(void) { jv_lock(text_mu); }
static void text_unlock(void) { jv_unlock(text_mu); }

static const char *TAG = "main";

void app_main(void)
{
    cJSON_Hooks hooks = {.malloc_fn = jv_alloc_big, .free_fn = free};
    cJSON_InitHooks(&hooks);   /* JSON strings can own whole scripts. Install before starting any producer. */
    hal_power_latch();                 /* on battery: keep the power on (hal_power_off lets it go) */
#if CONFIG_PM_POWER_DOWN_CPU_IN_LIGHT_SLEEP
    /* The S3 needs aligned internal RAM to retain CPU state. Reserve it before the
       display, audio and radio split that heap. Enable automatic sleep after boot. */
    esp_err_t retention = esp_sleep_cpu_retention_init();
#endif
    esp_log_level_set("gpio", ESP_LOG_WARN);
    esp_log_level_set("i2c", ESP_LOG_ERROR);
    ESP_LOGI(TAG, "the badge kernel, interface %d (abi/kernel.toml)", KABI_VERSION);

    hal_lcd_init_panel();              /* black, the backlight off until the first picture */
    hal_key_init();
    ESP_ERROR_CHECK(hal_i2c_init());
    ESP_ERROR_CHECK(hal_touch_init());
    if (imu_start() != ESP_OK) ESP_LOGW(TAG, "no IMU: imu() is nil, no gestures");   /* (the bus is up) */

    /* Audio after the display: the I2S buffers take internal RAM, and the panel's SPI bounce
       buffers need an internal DMA block first (hal_lcd.h). */
    sugarat_audio_config_t audio = sugarat_audio_default_config();
    ESP_ERROR_CHECK(sugarat_audio_init(&audio));
    sugarat_battery_start(NULL);

    text_mu = jv_mutex_new();
    text_init(jv_realloc_slow, text_lock, text_unlock);
    script_set_font(text_square, text_has);
    usb_link_start();                  /* Jarvis over the cable, when the Mac's bridge runs */
    wifi_start();                      /* and over Wi-Fi, when Jarvis set a network */
    esp_err_t err = voice_start();     /* the client, the shell and the kept app */
    if (err != ESP_OK) ESP_LOGE(TAG, "voice: %s", esp_err_to_name(err));
    /* Power management: the CPUs scale between 80 and 240 MHz with the load, and the chip sleeps (light
       sleep) whenever every task waits: between the Wi-Fi beacons, the frames and the presses (touch and
       the key wake it). Not with the USB cable in (CONFIG_USJ_NO_AUTO_LS_ON_CONNECTION: the console and
       the bridge need it awake). Busy drivers (audio, the panel, Wi-Fi in a turn) hold it awake. */
    esp_pm_config_t pm = {.max_freq_mhz = 240, .min_freq_mhz = 80, .light_sleep_enable = true};
    err = esp_pm_configure(&pm);
    if (err != ESP_OK) ESP_LOGW(TAG, "no power management: %s", esp_err_to_name(err));
#if CONFIG_PM_POWER_DOWN_CPU_IN_LIGHT_SLEEP
    ESP_LOGI(TAG, "CPU sleep retention reservation: %s", esp_err_to_name(retention));
#endif
    kernel_run();
}
