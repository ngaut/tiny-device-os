/* The badge's board: see badge_hal.h. From the SDGOODS BSP (Apache-2.0): sdgoods_input.c,
   sdgoods_power.c, sdgoods_nvs.c, sdgoods_hw_info.c and the launcher's app_sdk.c, without LVGL. */
#include "badge_hal.h"
#include "touch_irq.h"

#include <errno.h>
#include <stdio.h>
#include <sys/stat.h>

#include "driver/gpio.h"
#include "driver/rtc_io.h"
#include "driver/i2c.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_partition.h"
#include "esp_sleep.h"
#include "esp_timer.h"
#include "esp_vfs_fat.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include <stdatomic.h>
#include "nvs.h"
#include "nvs_flash.h"

static const char *TAG = "hal";

/* ------------------------------------------------------------------ power */
void hal_power_latch(void)
{
    gpio_config_t io = {
        .pin_bit_mask = 1ULL << BOARD_BAT_CONTROL_GPIO,
        .mode = GPIO_MODE_OUTPUT,
    };
    gpio_config(&io);
    gpio_set_level(BOARD_BAT_CONTROL_GPIO, BOARD_BAT_CONTROL_LATCH_LEVEL);
    /* Release the single-click sleep hold after restoring the latch level. */
    gpio_deep_sleep_hold_dis();
    gpio_hold_dis(BOARD_BAT_CONTROL_GPIO);
    if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_EXT0)
        ESP_LOGI(TAG, "woke by power key");
}

/* Normal idle uses GPIO wake for touch and key. Neither GPIO wake nor a
   timer from light sleep should survive a deliberate sleep/shutdown. */
static void sleep_until_key(void)
{
    ESP_ERROR_CHECK(gpio_wakeup_disable(BOARD_KEY_GPIO));
    ESP_ERROR_CHECK(rtc_gpio_pullup_en(BOARD_KEY_GPIO));  /* active low */
    ESP_ERROR_CHECK(rtc_gpio_pulldown_dis(BOARD_KEY_GPIO));
    ESP_ERROR_CHECK(esp_sleep_disable_wakeup_source(ESP_SLEEP_WAKEUP_ALL));
    ESP_ERROR_CHECK(esp_sleep_enable_ext0_wakeup(BOARD_KEY_GPIO, BOARD_KEY_ACTIVE_LEVEL));
    esp_deep_sleep_start();
}

static void disable_touch(void)
{
    ESP_ERROR_CHECK(gpio_intr_disable(BOARD_TOUCH_GPIO_INT));
    ESP_ERROR_CHECK(gpio_wakeup_disable(BOARD_TOUCH_GPIO_INT));
    if (BOARD_TOUCH_GPIO_RST >= 0) {
        /* Hold the CST816 in reset even if USB continues powering the board. */
        ESP_ERROR_CHECK(rtc_gpio_init(BOARD_TOUCH_GPIO_RST));
        ESP_ERROR_CHECK(rtc_gpio_set_level(BOARD_TOUCH_GPIO_RST, 0));
        ESP_ERROR_CHECK(rtc_gpio_set_direction(BOARD_TOUCH_GPIO_RST, RTC_GPIO_MODE_OUTPUT_ONLY));
        ESP_ERROR_CHECK(rtc_gpio_hold_en(BOARD_TOUCH_GPIO_RST));
    }
}

void hal_deep_sleep(void)
{
    ESP_LOGI(TAG, "deep sleep (the power key wakes it)");
    disable_touch();
    hal_lcd_set_backlight(0);
    gpio_hold_en(BOARD_BAT_CONTROL_GPIO);
    gpio_deep_sleep_hold_en();
    sleep_until_key();
}

void hal_power_off(void)
{
    ESP_LOGI(TAG, "power off: touch disabled, key-only wake on USB");
    disable_touch();
    hal_lcd_set_backlight(0);
    vTaskDelay(pdMS_TO_TICKS(200));
    /* Releasing the latch cuts the battery; on USB power (or with the key still held, which
       overrides the latch) the badge stays on: then deep sleep, so it at least stops drawing power. */
    gpio_set_level(BOARD_BAT_CONTROL_GPIO, BOARD_BAT_CONTROL_LATCH_LEVEL ? 0 : 1);
    vTaskDelay(pdMS_TO_TICKS(300));
    sleep_until_key();
}

/* ------------------------------------------------------------------ the I2C bus and flash writes */
#define FLASH_GRACE_MS 40
#define TOUCH_SLOW_US 20000
#define TOUCH_SLOW_STEP_MS 20
#define TOUCH_SLOW_MAX_MS 300

static portMUX_TYPE s_window_mux = portMUX_INITIALIZER_UNLOCKED;
static int64_t s_quiet_until, s_writes;
static unsigned s_tail_ms;
static uint32_t s_slow_run;

bool hal_i2c_quiet(void)
{
    portENTER_CRITICAL(&s_window_mux);
    bool quiet = s_writes || esp_timer_get_time() < s_quiet_until;
    portEXIT_CRITICAL(&s_window_mux);
    return quiet;
}

/* Pair every begin/end. An estimate cannot describe an actual erase:
   it can both expire during a write and mask taps after a short one. */
void hal_flash_window(int ms)
{
    portENTER_CRITICAL(&s_window_mux);
    s_writes++;
    if (ms > 1) s_tail_ms=FLASH_GRACE_MS;
    portEXIT_CRITICAL(&s_window_mux);
}

void hal_flash_window_end(void)
{
    portENTER_CRITICAL(&s_window_mux);
    if (s_writes && !--s_writes) {
        int64_t until=esp_timer_get_time()+s_tail_ms*1000;
        if (until>s_quiet_until) s_quiet_until=until;
        s_tail_ms=0;
    }
    portEXIT_CRITICAL(&s_window_mux);
}

esp_err_t hal_i2c_init(void)
{
    i2c_config_t conf = {
        .mode = I2C_MODE_MASTER,
        .sda_io_num = BOARD_I2C_SDA,
        .scl_io_num = BOARD_I2C_SCL,
        .sda_pullup_en = GPIO_PULLUP_ENABLE,
        .scl_pullup_en = GPIO_PULLUP_ENABLE,
        .master.clk_speed = BOARD_I2C_FREQ_HZ,
    };
    esp_err_t err = i2c_param_config((i2c_port_t)BOARD_I2C_PORT, &conf);
    if (err != ESP_OK) return err;
    err = i2c_driver_install((i2c_port_t)BOARD_I2C_PORT, conf.mode, 0, 0, 0);
    return err == ESP_ERR_INVALID_STATE ? ESP_OK : err;
}

/* ------------------------------------------------------------------ touch (CST816) */
#define CST816_ADDR 0x15
#define CST816_REG_DATA 0x02
#define CST816_RST_LOW_MS 11
#define CST816_TRON_MS 50
#define CST816_RD_TIMEOUT_MS 90        /* above a flash write's worst stall (~80 ms) */

esp_err_t hal_touch_init(void)
{
    if (BOARD_TOUCH_GPIO_RST >= 0) {
        ESP_ERROR_CHECK(rtc_gpio_hold_dis(BOARD_TOUCH_GPIO_RST));
        ESP_ERROR_CHECK(rtc_gpio_deinit(BOARD_TOUCH_GPIO_RST));
        gpio_config_t io = {
            .pin_bit_mask = 1ULL << (unsigned)BOARD_TOUCH_GPIO_RST,
            .mode = GPIO_MODE_OUTPUT,
            .pull_up_en = GPIO_PULLUP_ENABLE,
        };
        gpio_config(&io);
        gpio_set_level(BOARD_TOUCH_GPIO_RST, 0);
        vTaskDelay(pdMS_TO_TICKS(CST816_RST_LOW_MS));
        gpio_set_level(BOARD_TOUCH_GPIO_RST, 1);
        vTaskDelay(pdMS_TO_TICKS(CST816_TRON_MS));
    }
    return ESP_OK;
}

bool hal_touch_read(bool *down, int *x, int *y)
{
    /* The quiet check comes before the first transaction: one sent into a flash write stalls. */
    if (hal_i2c_quiet()) return false;
    uint8_t reg = CST816_REG_DATA, buf[5] = {0};
    int64_t t0 = esp_timer_get_time();
    esp_err_t rd = i2c_master_write_read_device((i2c_port_t)BOARD_I2C_PORT, CST816_ADDR, &reg, 1, buf, sizeof buf,
                                                pdMS_TO_TICKS(CST816_RD_TIMEOUT_MS));
    int32_t cost = (int32_t)(esp_timer_get_time() - t0);
    if (cost >= TOUCH_SLOW_US) {               /* a slow bus: back off (for writes without a window) */
        if (s_slow_run < 1000) s_slow_run++;
        int32_t backoff = (int32_t)s_slow_run * TOUCH_SLOW_STEP_MS;
        portENTER_CRITICAL(&s_window_mux);
        int64_t until=esp_timer_get_time()+1000*(backoff > TOUCH_SLOW_MAX_MS ? TOUCH_SLOW_MAX_MS : backoff);
        if (until>s_quiet_until) s_quiet_until=until;
        portEXIT_CRITICAL(&s_window_mux);
        ESP_LOGW(TAG, "touch: slow read %d us (backing off)", (int)cost);
    } else {
        s_slow_run = 0;
    }
    if (rd != ESP_OK) return false;
    if ((buf[0] & 0x0f) == 0) {
        *down = false;
        return true;
    }
    int raw_x = (buf[1] & 0x0f) << 8 | buf[2], raw_y = (buf[3] & 0x0f) << 8 | buf[4];
    int sx = raw_y, sy = HAL_SCREEN - 1 - raw_x;    /* the panel's orientation */
    *x = sx < 0 ? 0 : sx >= HAL_SCREEN ? HAL_SCREEN - 1 : sx;
    *y = sy < 0 ? 0 : sy >= HAL_SCREEN ? HAL_SCREEN - 1 : sy;
    *down = true;
    return true;
}

/* ------------------------------------------------------------------ the power key */
void hal_key_init(void)
{
    ESP_ERROR_CHECK(rtc_gpio_deinit(BOARD_KEY_GPIO));
    gpio_config_t io = {
        .pin_bit_mask = 1ULL << (unsigned)BOARD_KEY_GPIO,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    gpio_config(&io);
    /* Woken from deep sleep by the key: it is still down. Wait for it, or that press would count. */
    if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_EXT0) {
        for (int guard = 0; gpio_get_level(BOARD_KEY_GPIO) == BOARD_KEY_ACTIVE_LEVEL && guard < 6000; guard++)
            vTaskDelay(pdMS_TO_TICKS(5));
    }
}

bool hal_key_down(void) { return gpio_get_level(BOARD_KEY_GPIO) == BOARD_KEY_ACTIVE_LEVEL; }

/* ------------------------------------------------------------------ input that wakes */
/* Level interrupts (light sleep wakes only on a level): each one disables itself when it fires, so a
   held key or a long touch pulse does not fire again and again; hal_input_rearm() enables it once its
   line is back high. */
static void (*s_input_wake)(void);

static atomic_uint s_touch_pending;

static void input_isr(void *arg)
{
    if ((gpio_num_t)(intptr_t)arg == BOARD_TOUCH_GPIO_INT) touch_irq_record(&s_touch_pending);
    gpio_intr_disable((gpio_num_t)(intptr_t)arg);
    if (s_input_wake) s_input_wake();
}

esp_err_t hal_gpio_interrupts(void)
{
    static bool installed;              /* only called from the startup task */
    if (installed) return ESP_OK;
    esp_err_t err = gpio_install_isr_service(0);
    installed = err == ESP_OK || err == ESP_ERR_INVALID_STATE;
    return installed ? ESP_OK : err;
}

void hal_input_irq(void (*wake)(void))
{
    s_input_wake = wake;
    gpio_config_t io = {
        .pin_bit_mask = 1ULL << (unsigned)BOARD_TOUCH_GPIO_INT,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .intr_type = GPIO_INTR_LOW_LEVEL,
    };
    gpio_config(&io);
    gpio_set_intr_type(BOARD_KEY_GPIO, GPIO_INTR_LOW_LEVEL);
    esp_err_t e = hal_gpio_interrupts();
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "no GPIO interrupts: %s", esp_err_to_name(e));
        return;
    }
    gpio_isr_handler_add(BOARD_TOUCH_GPIO_INT, input_isr, (void *)(intptr_t)BOARD_TOUCH_GPIO_INT);
    gpio_isr_handler_add(BOARD_KEY_GPIO, input_isr, (void *)(intptr_t)BOARD_KEY_GPIO);
    gpio_wakeup_enable(BOARD_TOUCH_GPIO_INT, GPIO_INTR_LOW_LEVEL);
    gpio_wakeup_enable(BOARD_KEY_GPIO, GPIO_INTR_LOW_LEVEL);
    esp_sleep_enable_gpio_wakeup();
}

void hal_input_rearm(void)
{
    if (gpio_get_level(BOARD_TOUCH_GPIO_INT)) gpio_intr_enable(BOARD_TOUCH_GPIO_INT);
    if (gpio_get_level(BOARD_KEY_GPIO) != BOARD_KEY_ACTIVE_LEVEL) gpio_intr_enable(BOARD_KEY_GPIO);
}

bool hal_touch_irq_take(void)
{
    return touch_irq_take(&s_touch_pending, gpio_get_level(BOARD_TOUCH_GPIO_INT) == 0);
}

/* ------------------------------------------------------------------ storage */
static bool s_nvs_ok;

void hal_nvs_ensure(void)
{
    if (s_nvs_ok) return;
    esp_err_t err = nvs_flash_init();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "nvs_flash_init: %s (settings will not persist)", esp_err_to_name(err));
        return;
    }
    s_nvs_ok = true;
}

#define APPDATA_BASE "/appdata"
#define APPDATA_LABEL "appdata"
static wl_handle_t s_wl = WL_INVALID_HANDLE;
static SemaphoreHandle_t s_appdata_mu;

bool hal_appdata_available(void)
{
    return esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_FAT, APPDATA_LABEL) != NULL;
}

esp_err_t hal_appdata_dir(char *out, size_t out_len)
{
    if (!s_appdata_mu) s_appdata_mu = xSemaphoreCreateMutex();
    xSemaphoreTake(s_appdata_mu, portMAX_DELAY);
    esp_err_t r = ESP_OK;
    if (s_wl == WL_INVALID_HANDLE) {
        esp_vfs_fat_mount_config_t cfg = {
            .format_if_mount_failed = false,      /* keep what is there */
            .max_files = 8,
            .allocation_unit_size = 4096,
        };
        r = esp_vfs_fat_spiflash_mount_rw_wl(APPDATA_BASE, APPDATA_LABEL, &cfg, &s_wl);
        if (r != ESP_OK) {
            s_wl = WL_INVALID_HANDLE;
            ESP_LOGW(TAG, "appdata: %s", esp_err_to_name(r));
        }
    }
    xSemaphoreGive(s_appdata_mu);
    if (r != ESP_OK) return r;
    const esp_app_desc_t *d = esp_app_get_description();      /* the same directory as before */
    int n = snprintf(out, out_len, "%s/%s", APPDATA_BASE, d ? d->project_name : "badge");
    if (n < 0 || (size_t)n >= out_len) return ESP_ERR_INVALID_SIZE;
    if (mkdir(out, 0777) != 0 && errno != EEXIST) return ESP_FAIL;
    return ESP_OK;
}

/* ------------------------------------------------------------------ battery */
static adc_oneshot_unit_handle_t s_adc;
static adc_cali_handle_t s_cali;
static bool s_cali_ok;

float hal_battery_v(void)
{
    if (!s_adc) {
        adc_oneshot_unit_init_cfg_t unit = {.unit_id = ADC_UNIT_1};
        if (adc_oneshot_new_unit(&unit, &s_adc) != ESP_OK) {
            s_adc = NULL;
            return 0;
        }
        adc_oneshot_chan_cfg_t ch = {.atten = ADC_ATTEN_DB_12, .bitwidth = ADC_BITWIDTH_DEFAULT};
        if (adc_oneshot_config_channel(s_adc, ADC_CHANNEL_7, &ch) != ESP_OK) {
            adc_oneshot_del_unit(s_adc);
            s_adc = NULL;
            return 0;
        }
#if ADC_CALI_SCHEME_CURVE_FITTING_SUPPORTED
        adc_cali_curve_fitting_config_t cali = {.unit_id = ADC_UNIT_1, .chan = ADC_CHANNEL_7,
                                                .atten = ADC_ATTEN_DB_12, .bitwidth = ADC_BITWIDTH_DEFAULT};
        s_cali_ok = adc_cali_create_scheme_curve_fitting(&cali, &s_cali) == ESP_OK;
#endif
    }
    int raw = 0, mv = 0;
    if (adc_oneshot_read(s_adc, ADC_CHANNEL_7, &raw) != ESP_OK) return 0;
    if (!s_cali_ok || adc_cali_raw_to_voltage(s_cali, raw, &mv) != ESP_OK) mv = raw * 3300 / 4095;
    return (float)mv * 3.f / 1000.f;           /* a 1:3 divider */
}

/* ------------------------------------------------------------------ the speaker's volume */
static atomic_int s_volume = -1;
static atomic_int s_before_mute = 30;

int hal_volume_before_mute(void) { return s_before_mute; }

int hal_volume(void)
{
    if (s_volume >= 0) return s_volume;
    s_volume = 80;
    hal_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open("badge", NVS_READONLY, &h) == ESP_OK) {
        uint8_t v;
        if (nvs_get_u8(h, "volume", &v) == ESP_OK && v <= 100) s_volume = v;
        if (nvs_get_u8(h, "before_mute", &v) == ESP_OK && v > 0 && v <= 100) s_before_mute = v;
        nvs_close(h);
    }
    return s_volume;
}

void hal_set_volume(int percent)
{
    percent = percent < 0 ? 0 : percent > 100 ? 100 : percent;
    if (!percent && s_volume > 0) s_before_mute = s_volume;
    s_volume = percent;
    hal_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open("badge", NVS_READWRITE, &h) != ESP_OK) return;
    hal_flash_window(150);
    esp_err_t err = nvs_set_u8(h, "volume", (uint8_t)percent);
    if (err == ESP_OK && !percent) err = nvs_set_u8(h, "before_mute", (uint8_t)s_before_mute);
    if (err == ESP_OK) err = nvs_commit(h);
    if (err != ESP_OK) ESP_LOGW(TAG, "Could not save speaker level");
    hal_flash_window_end();
    nvs_close(h);
}
