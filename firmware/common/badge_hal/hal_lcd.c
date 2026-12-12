/* Modified by Sugarat: see SUGARAT_TEMPLATE.md for source changes. */
/*
 * 谷仓共创计划 · 谷仓 SDGOODS 开放平台基础工程
 * 平台层（板级支持包 BSP）
 * https://github.com/SDGOODS/SDGOODS-ESP32S3
 *
 * Copyright (c) 2026 深圳希德创新网络有限公司 (SDGOODS)
 * 「谷仓共创计划」与「谷仓 SDGOODS 开放平台」项目、谷仓次元屏（谷仓电子徽章）设备，
 *   以及本基础代码的著作权与相关权利，均归深圳希德创新网络有限公司所有。
 * SPDX-License-Identifier: Apache-2.0
 *
 * 本文件属于平台层，以 Apache-2.0 发布：可自由商用、可闭源分发，
 * 只需保留本声明并携带 NOTICE 文件。详见 LICENSING.md。
 */

#include "badge_hal.h"
#include <stdatomic.h>
#include <string.h>

#include "esp_log.h"
#include "esp_heap_caps.h"
#include "esp_memory_utils.h"
#include "soc/soc_caps.h"
#if CONFIG_SPIRAM && SOC_CACHE_WRITEBACK_SUPPORTED
#include "esp_cache.h"
#endif
#include "sdkconfig.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_lcd_panel_io.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "esp_timer.h"
#include "esp_sleep.h"
#include "esp_pm.h"

static const char *TAG = "lcd";

static esp_lcd_panel_handle_t s_panel;
static SemaphoreHandle_t s_panel_mutex;
static SemaphoreHandle_t s_spi_color_done_sem;   /* counting: one token per finished transfer */
static ledc_channel_config_t s_ledc_ch;
static bool s_backlight_ready;
static uint8_t s_backlight_pct;
static int64_t s_last_nomem_warn_us;

/* A band's transfer finishes in under a millisecond; this is a fault threshold. */
#define LCD_BAND_DONE_TIMEOUT_MS   200

/* The flush band: internal DMA memory taken at the first flush and kept. PSRAM is outside the S3's
 * DMA window, so a transfer from PSRAM makes spi_master allocate an internal bounce buffer (~4 KB,
 * see LCD_SPI_MAX_TRANSFER_SIZE) for every chunk in flight. While Wi-Fi and TLS fragment the internal
 * heap, those allocations fail and the frame would be lost. Copied band by band into this buffer,
 * a frame needs no allocation at all.
 * Each band is its own draw_bitmap with its own window commands: on this QSPI panel (no DC pin) every
 * CS assertion starts a new command frame, so one frame cannot be continued across tx_color calls.
 * That costs more per frame than one direct transfer, so bands are used only when the heap cannot
 * serve the direct path (direct_path_ok). The size steps down when 8 KB is not available: smaller
 * bands only mean more of them. */
#define LCD_FLUSH_BAND_BYTES   8192
static uint8_t *s_band;
static size_t s_band_bytes;
static bool s_band_alloc_tried;

/* ST77916 TEON emits one vertical blank pulse per refresh. Align isolated
   full-screen changes to its rising edge. Mask the interrupt between writes
   so a static screen never wakes the CPU on every refresh. */
#define LCD_TE_AREA_MIN_PX      ((LCD_WIDTH * LCD_HEIGHT) * 4 / 5)
#define LCD_TE_WAIT_MS          40
#define LCD_TE_DEAD_STRIKES     4
#define LCD_TE_STATIC_GAP_US    150000

static bool s_te_gpio_ready, s_te_dead;
static int64_t s_te_last_big_us;
static atomic_uint s_te_waits, s_te_timeouts; /* read by the kernel diagnostics */
static uint32_t s_te_strikes;
static SemaphoreHandle_t s_te_edge;
#if CONFIG_PM_ENABLE
static esp_pm_lock_handle_t s_te_awake;
#endif

static void te_isr(void *arg)
{
    BaseType_t wake = pdFALSE;
    xSemaphoreGiveFromISR(s_te_edge, &wake);
    if (wake) portYIELD_FROM_ISR();
}

static void te_gpio_init(void)
{
    if (s_te_gpio_ready) return;
    const gpio_num_t pin = BOARD_LCD_SPI_IO_TE;
    gpio_config_t cfg = {.pin_bit_mask = 1ULL << pin, .mode = GPIO_MODE_INPUT,
                         .pull_up_en = GPIO_PULLUP_ENABLE, .intr_type = GPIO_INTR_DISABLE};
    if (!s_te_edge) s_te_edge = xSemaphoreCreateBinary();
    esp_err_t err = s_te_edge ? gpio_config(&cfg) : ESP_ERR_NO_MEM;
    if (err == ESP_OK) err = hal_gpio_interrupts();
#if CONFIG_PM_ENABLE
    if (err == ESP_OK && !s_te_awake)
        err = esp_pm_lock_create(ESP_PM_NO_LIGHT_SLEEP, 0, "lcd_te", &s_te_awake);
#endif
    if (err == ESP_OK) err = gpio_isr_handler_add(pin, te_isr, NULL);
    if (err == ESP_OK) err = gpio_intr_disable(pin);
    if (err == ESP_OK) err = gpio_set_intr_type(pin, GPIO_INTR_POSEDGE);
    s_te_gpio_ready = err == ESP_OK;
    if (!s_te_gpio_ready) ESP_LOGE(TAG, "TE init: %s", esp_err_to_name(err));
}

static bool te_wait_edge(void)
{
    const gpio_num_t pin = BOARD_LCD_SPI_IO_TE;
#if CONFIG_PM_ENABLE
    esp_pm_lock_acquire(s_te_awake);
#endif
    xSemaphoreTake(s_te_edge, 0);
    bool ok = gpio_intr_enable(pin) == ESP_OK &&
              xSemaphoreTake(s_te_edge, pdMS_TO_TICKS(LCD_TE_WAIT_MS) + 1) == pdTRUE;
    gpio_intr_disable(pin);
#if CONFIG_PM_ENABLE
    esp_pm_lock_release(s_te_awake);
#endif
    return ok;
}

static void te_align_if_big(int x1, int y1, int x2, int y2)
{
    if ((int64_t)(x2 - x1) * (int64_t)(y2 - y1) < (int64_t)LCD_TE_AREA_MIN_PX) {
        return;
    }
    const int64_t now = esp_timer_get_time();
    const bool isolated = (s_te_last_big_us == 0) ||
                          (now - s_te_last_big_us > (int64_t)LCD_TE_STATIC_GAP_US);
    s_te_last_big_us = now;

    if (s_te_dead || !isolated) return;
    te_gpio_init();
    if (!s_te_gpio_ready) {
        s_te_dead = true;
        return;
    }
    s_te_waits++;
    if (te_wait_edge()) {
        s_te_strikes = 0;
        if (s_te_waits - s_te_timeouts == 1)
            ESP_LOGI(TAG, "Refresh signal received on GPIO %d", BOARD_LCD_SPI_IO_TE);
    } else {
        s_te_timeouts++;
        if (++s_te_strikes >= LCD_TE_DEAD_STRIKES) {
            s_te_dead = true;
            ESP_LOGW(TAG, "No refresh signal on GPIO %d for %u waits",
                     BOARD_LCD_SPI_IO_TE, (unsigned)s_te_strikes);
        }
    }
}

void hal_lcd_te_stats(uint32_t *waits, uint32_t *timeouts)
{
    *waits = s_te_waits;
    *timeouts = s_te_timeouts;
}

/* One transfer, waited for. The caller holds s_panel_mutex.
 * Stale tokens are drained before the transfer is queued: drained after, this transfer's own token
 * could be taken and the wait would run to its timeout. Waiting for completion keeps one transfer in
 * flight, so a full-screen flush never exhausts the DMA descriptor pool. */
static esp_err_t draw_one_locked(int x1, int y1, int x2, int y2, const void *color_data)
{
    esp_err_t err = ESP_FAIL;
    while (xSemaphoreTake(s_spi_color_done_sem, 0) == pdTRUE) {
    }
    for (int i = 0; i < 12; i++) {
        err = esp_lcd_panel_draw_bitmap(s_panel, x1, y1, x2, y2, color_data);
        if (err == ESP_OK) {
            if (xSemaphoreTake(s_spi_color_done_sem, pdMS_TO_TICKS(LCD_BAND_DONE_TIMEOUT_MS)) != pdTRUE)
                ESP_LOGW(TAG, "draw_bitmap done sem timeout x:%d y:%d", x1, y1);
            break;
        }
        if (err == ESP_ERR_NO_MEM) {       /* no bounce buffer now: let queued transfers finish */
            const int64_t now = esp_timer_get_time();
            if (now - s_last_nomem_warn_us > 250000) {
                s_last_nomem_warn_us = now;
                ESP_LOGW(TAG, "draw_bitmap NO_MEM retry (bounce alloc tight) dma_largest=%u free=%u",
                         (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL),
                         (unsigned)heap_caps_get_free_size(MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL));
            }
            vTaskDelay(pdMS_TO_TICKS(5));
            continue;
        }
        ESP_LOGW(TAG, "draw_bitmap retry %d x:%d y:%d w:%d h:%d err=0x%x",
                 i, x1, y1, x2 - x1, y2 - y1, err);
        vTaskDelay(pdMS_TO_TICKS(2));
    }
    return err;
}

#include "st77916_vendor_init.inc"

static bool on_color_done(esp_lcd_panel_io_handle_t io, esp_lcd_panel_io_event_data_t *edata, void *ctx)
{
    (void)io;
    (void)edata;
    (void)ctx;
    BaseType_t hp = pdFALSE;
    xSemaphoreGiveFromISR(s_spi_color_done_sem, &hp);
    /* esp_lcd discards this callback's return value: yield here, or the waiting task runs only at the
       next interrupt or tick. */
    if (hp == pdTRUE && xPortInIsrContext()) {
        portYIELD_FROM_ISR();
    }
    return hp == pdTRUE;
}

static void apply_vendor_madctl(void)
{
    esp_err_t err = esp_lcd_panel_st77916_set_madctl(s_panel, BOARD_ST77916_VENDOR_MADCTL);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "MADCTL 0x%02x: %s", BOARD_ST77916_VENDOR_MADCTL, esp_err_to_name(err));
    }
}

/* The flush band, tried once (at the first flush, while the heap is healthiest). The caller holds
   s_panel_mutex. */
static void band_alloc_locked(void)
{
    if (s_band || s_band_alloc_tried) {
        return;
    }
    s_band_alloc_tried = true;
    static const size_t k_try[] = { LCD_FLUSH_BAND_BYTES, 4096, 2048, 1024 };
    for (size_t t = 0; t < sizeof(k_try) / sizeof(k_try[0]); t++) {
        s_band = heap_caps_aligned_alloc(32, k_try[t], MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
        if (s_band) {
            s_band_bytes = k_try[t];
            if (k_try[t] != LCD_FLUSH_BAND_BYTES) {
                ESP_LOGW(TAG, "flush band degraded: %u -> %u B (dma_largest=%u)",
                         (unsigned)LCD_FLUSH_BAND_BYTES, (unsigned)k_try[t],
                         (unsigned)heap_caps_get_largest_free_block(
                             MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL));
            }
            return;
        }
    }
    ESP_LOGW(TAG, "flush band alloc failed (down to 1024) -> fallback to direct draw");
}

/* The direct path (one transfer from PSRAM, its chunks pipelined through the transaction queue) is
   cheapest, but needs a bounce buffer per chunk in flight: LCD_SPI_TRANS_QUEUE_SZ x 4 KB of
   contiguous internal DMA memory. The largest free block decides, not the total free: a fragmented
   heap has plenty free in small pieces. */
static bool direct_path_ok(void)
{
    return heap_caps_get_largest_free_block(MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL)
           >= (size_t)(LCD_SPI_TRANS_QUEUE_SZ * 4096);
}

/* The frame copied band by band into s_band and sent from there. The caller holds s_panel_mutex. */
static esp_err_t flush_bands_locked(int x1, int y1, int x2, int y2, const void *src)
{
    const size_t row_bytes = (size_t)(x2 - x1) * 2u;
    int rows_per_band = (int)(s_band_bytes / row_bytes);
    if (rows_per_band < 1) {
        rows_per_band = 1;
    }
    esp_err_t err = ESP_OK;
    for (int y = y1; y < y2 && err == ESP_OK;) {
        const int rows = y2 - y < rows_per_band ? y2 - y : rows_per_band;
        memcpy(s_band, (const uint8_t *)src + (size_t)(y - y1) * row_bytes, (size_t)rows * row_bytes);
        err = draw_one_locked(x1, y, x2, y + rows, s_band);
        y += rows;
    }
    return err;
}

esp_err_t hal_lcd_draw_bitmap_safe(int x1, int y1, int x2, int y2, const void *color_data)
{
    if (!s_panel || !color_data) {
        return ESP_ERR_INVALID_ARG;
    }
    if (!s_panel_mutex) {
        s_panel_mutex = xSemaphoreCreateMutex();
    }
    if (xSemaphoreTake(s_panel_mutex, pdMS_TO_TICKS(2000)) != pdTRUE) {
        return ESP_ERR_TIMEOUT;
    }
    esp_err_t err;
    if (esp_ptr_external_ram(color_data)) {
        band_alloc_locked();
        const bool use_band = s_band && !direct_path_ok();
        if (!use_band) {
            /* The CPU's last writes may still be in the cache: write them back for the DMA. Before
               the TE wait, so the transfer starts right at the refresh edge. */
#if CONFIG_SPIRAM && SOC_CACHE_WRITEBACK_SUPPORTED
            const size_t bytes = (size_t)(x2 - x1) * (size_t)(y2 - y1) * sizeof(uint16_t);
            (void)esp_cache_msync((void *)color_data, bytes,
                                  ESP_CACHE_MSYNC_FLAG_DIR_C2M | ESP_CACHE_MSYNC_FLAG_UNALIGNED);
#endif
        }
        te_align_if_big(x1, y1, x2, y2);
        if (use_band) {
            err = flush_bands_locked(x1, y1, x2, y2, color_data);
        } else {
            err = draw_one_locked(x1, y1, x2, y2, color_data);
            if (err != ESP_OK && s_band) {   /* the heap fragmented after the check: send it in bands */
                ESP_LOGW(TAG, "direct path failed on fragmented heap -> band fallback");
                err = flush_bands_locked(x1, y1, x2, y2, color_data);
            }
        }
    } else {                                 /* internal RAM is in the DMA window: no copy, no msync */
        te_align_if_big(x1, y1, x2, y2);
        err = draw_one_locked(x1, y1, x2, y2, color_data);
    }
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "draw_bitmap FAILED x:%d y:%d w:%d h:%d err=0x%x ext=%d; internal DMA largest_free=%u free=%u",
                 x1, y1, x2 - x1, y2 - y1, err, (int)esp_ptr_external_ram(color_data),
                 (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL),
                 (unsigned)heap_caps_get_free_size(MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL));
    }
    xSemaphoreGive(s_panel_mutex);
    return err;
}

static void backlight_init(void)
{
    if (s_backlight_ready) {
        return;
    }
    /* The always-on RC_FAST clock (about 17.5 MHz), kept on in light sleep: the backlight stays lit while
       the chip sleeps (on the APB clock it would go dark, or flicker as the clock scales). 10 bits at
       5 kHz fit that clock. */
    ledc_timer_config_t timer = {
        .duty_resolution = LEDC_ResolutionRatio,
        .freq_hz = 5000,
        .speed_mode = LEDC_LS_MODE,
        .timer_num = LEDC_HS_TIMER,
        .clk_cfg = LEDC_USE_RC_FAST_CLK,
    };
    ESP_ERROR_CHECK(ledc_timer_config(&timer));
    esp_sleep_pd_config(ESP_PD_DOMAIN_RC_FAST, ESP_PD_OPTION_ON);

    s_ledc_ch.gpio_num = BOARD_LCD_GPIO_BACKLIGHT;
    s_ledc_ch.speed_mode = LEDC_LS_MODE;
    s_ledc_ch.channel = LEDC_HS_CH0_CHANNEL;
    s_ledc_ch.intr_type = LEDC_INTR_DISABLE;
    s_ledc_ch.timer_sel = LEDC_HS_TIMER;
    s_ledc_ch.duty = 0;
    s_ledc_ch.hpoint = 0;
#if defined(BOARD_LCD_BACKLIGHT_LEDC_INVERT) && BOARD_LCD_BACKLIGHT_LEDC_INVERT
    s_ledc_ch.flags.output_invert = 1;
#endif
    ESP_ERROR_CHECK(ledc_channel_config(&s_ledc_ch));
    s_backlight_ready = true;
}

void hal_lcd_set_backlight(uint8_t light)
{
    if (!s_backlight_ready) {
        backlight_init();
    }
    if (light > 100) {
        light = 100;
    }
    s_backlight_pct = light;
    uint32_t duty = (LEDC_MAX_Duty * light) / 100;
    ESP_ERROR_CHECK(ledc_set_duty(s_ledc_ch.speed_mode, s_ledc_ch.channel, duty));
    ESP_ERROR_CHECK(ledc_update_duty(s_ledc_ch.speed_mode, s_ledc_ch.channel));
}

uint8_t hal_lcd_get_backlight(void)
{
    return s_backlight_pct;
}

static void lcd_pow_on(void)
{
#if BOARD_LCD_POW_EN_GPIO >= 0
    gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << BOARD_LCD_POW_EN_GPIO,
        .mode = GPIO_MODE_OUTPUT,
    };
    gpio_config(&cfg);
    gpio_set_level(BOARD_LCD_POW_EN_GPIO, 0);
    vTaskDelay(pdMS_TO_TICKS(10));
#endif
}

static void lcd_hw_reset(void)
{
    gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << BOARD_LCD_GPIO_RST,
        .mode = GPIO_MODE_OUTPUT,
    };
    gpio_config(&cfg);
    gpio_set_level(BOARD_LCD_GPIO_RST, 0);
    vTaskDelay(pdMS_TO_TICKS(10));
    gpio_set_level(BOARD_LCD_GPIO_RST, 1);
    vTaskDelay(pdMS_TO_TICKS(50));
}

static int lcd_qspi_bus_init(void)
{
#if CONFIG_IDF_TARGET_ESP32S3
    const int pins[] = {
        BOARD_LCD_SPI_IO_SCK, BOARD_LCD_SPI_IO_DATA0, BOARD_LCD_SPI_IO_DATA1,
        BOARD_LCD_SPI_IO_DATA2, BOARD_LCD_SPI_IO_DATA3, BOARD_LCD_SPI_IO_CS,
    };
    for (size_t i = 0; i < sizeof(pins) / sizeof(pins[0]); i++) {
        if (pins[i] >= 0) {
            gpio_reset_pin((gpio_num_t)pins[i]);
        }
    }
#endif

    spi_bus_config_t bus = {
        .data0_io_num = BOARD_LCD_SPI_IO_DATA0,
        .data1_io_num = BOARD_LCD_SPI_IO_DATA1,
        .sclk_io_num = BOARD_LCD_SPI_IO_SCK,
        .data2_io_num = BOARD_LCD_SPI_IO_DATA2,
        .data3_io_num = BOARD_LCD_SPI_IO_DATA3,
        .data4_io_num = -1,
        .data5_io_num = -1,
        .data6_io_num = -1,
        .data7_io_num = -1,
        .max_transfer_sz = LCD_SPI_MAX_TRANSFER_SIZE,
        .flags = SPICOMMON_BUSFLAG_MASTER,
    };
    if (spi_bus_initialize(LCD_SPI_HOST, &bus, SPI_DMA_CH_AUTO) != ESP_OK) {
        ESP_LOGE(TAG, "spi_bus_initialize failed");
        return 0;
    }

    esp_lcd_panel_io_spi_config_t io_cfg = {
        .cs_gpio_num = BOARD_LCD_SPI_IO_CS,
        .dc_gpio_num = -1,
        .spi_mode = LCD_SPI_MODE,
        .pclk_hz = BOARD_LCD_SPI_PCLK_HZ,
        .trans_queue_depth = LCD_SPI_TRANS_QUEUE_SZ,
        .lcd_cmd_bits = LCD_SPI_CMD_BITS,
        .lcd_param_bits = LCD_SPI_PARAM_BITS,
        .flags = {
            .quad_mode = 1,
        },
    };
    esp_lcd_panel_io_handle_t io = NULL;
    if (esp_lcd_new_panel_io_spi((esp_lcd_spi_bus_handle_t)LCD_SPI_HOST, &io_cfg, &io) != ESP_OK) {
        ESP_LOGE(TAG, "panel_io failed");
        return 0;
    }

    if (!s_spi_color_done_sem) s_spi_color_done_sem = xSemaphoreCreateCounting(8, 0);   /* see draw_one_locked */
    esp_lcd_panel_io_callbacks_t cbs = { .on_color_trans_done = on_color_done };
    (void)esp_lcd_panel_io_register_event_callbacks(io, &cbs, NULL);

    st77916_vendor_config_t vendor = {
        .init_cmds = vendor_specific_init_vendor,
        .init_cmds_size = sizeof(vendor_specific_init_vendor) / sizeof(vendor_specific_init_vendor[0]),
        .flags = {
            .use_qspi_interface = 1,
            .init_madctl_valid = 1,
        },
        .init_madctl = BOARD_ST77916_VENDOR_MADCTL,
    };
    esp_lcd_panel_dev_config_t panel_cfg = {
        .reset_gpio_num = BOARD_LCD_GPIO_RST,
        .rgb_ele_order = BOARD_LCD_RGB_ORDER_BGR ? LCD_RGB_ELEMENT_ORDER_BGR : LCD_RGB_ELEMENT_ORDER_RGB,
        .bits_per_pixel = LCD_COLOR_BITS,
        .vendor_config = &vendor,
    };
    if (esp_lcd_new_panel_st77916(io, &panel_cfg, &s_panel) != ESP_OK) {
        ESP_LOGE(TAG, "new_panel_st77916 failed");
        return 0;
    }

    if (esp_lcd_panel_reset(s_panel) != ESP_OK ||
        esp_lcd_panel_init(s_panel) != ESP_OK) return 0;
    apply_vendor_madctl();
    esp_lcd_panel_disp_on_off(s_panel, true);
    return 1;
}

static void lcd_clear_black(void)
{
    const size_t pixels = (size_t)LCD_WIDTH * LCD_HEIGHT;
    uint16_t *buf = heap_caps_malloc(pixels * sizeof(uint16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_DMA);
    if (!buf) {
        return;
    }
    for (size_t i = 0; i < pixels; i++) {
        buf[i] = 0;
    }
#if CONFIG_SPIRAM && SOC_CACHE_WRITEBACK_SUPPORTED
    (void)esp_cache_msync(buf, pixels * sizeof(uint16_t),
                          ESP_CACHE_MSYNC_FLAG_DIR_C2M | ESP_CACHE_MSYNC_FLAG_UNALIGNED);
#endif
    (void)hal_lcd_draw_bitmap_safe(0, 0, LCD_WIDTH, LCD_HEIGHT, buf);
    heap_caps_free(buf);
}

void hal_lcd_init_panel(void)
{
    lcd_pow_on();
    lcd_hw_reset();
    if (!lcd_qspi_bus_init()) {
        ESP_LOGE(TAG, "LCD init failed");
        return;
    }
    lcd_clear_black();
    backlight_init();
    hal_lcd_set_backlight(0);
}
